# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import json
import asyncio
from logging import getLogger
from binascii import hexlify

try:
    from machine import WDT
except ImportError:
    # UNIX port has no WDT
    WDT = None

from mpy_blox.util import uname, unique_id
from mpy_blox.config import config
from mpy_blox.mqtt.protocol.client import MQTT5Client
from mpy_blox.mqtt.protocol.message import MQTTMessage


logger = getLogger('mqtt')


class MQTTConnectionManager:
    _connections = {}
    def __init__(self, name):
        self.consumers_by_topic = {}
        self.name = name
        self.receive_task = None
        self.supervise_task = None
        self.on_connect_callbacks = []
        self.on_disconnect_callbacks = []

        config_key = 'mqtt'
        if name != 'default':
            config_key += '_{}'.format(name)

        try:
            self.wdt_timeout = int(config[config_key].pop('wdt_timeout'))
            config[config_key]['keep_alive_interval'] = int(
                self.wdt_timeout / 1000)
        except KeyError:
            self.wdt_timeout = None
            # Default keepalive so dead connections are always detected,
            # even when neither wdt_timeout nor keep_alive_interval is set
            if 'keep_alive_interval' not in config[config_key]:
                config[config_key]['keep_alive_interval'] = 60

        mqtt_cfg = {}
        mqtt_cfg.update(config[config_key])

        # Optional Last Will, e.g. {"topic": "turntable/status",
        # "payload": "offline", "retain": true}
        will = mqtt_cfg.pop('will', None)

        self.mqtt_client = MQTT5Client(
            client_id=self.client_id,
            password=config[config_key + '.password'],
            will=will,
            **mqtt_cfg)

    @classmethod
    def get_connection(cls, name=None):
        _connections = cls._connections
        name = name or 'default'
        if name not in _connections:
            _connections[name] = cls(name)

        return _connections[name]

    def __str__(self):
        return '<MQTTConnectionManager {}>'.format(self.name)

    @property
    def client_id(self):
        return '{}-{}'.format(uname().sysname,
                              hexlify(unique_id()).decode())

    def add_on_connect(self, callback):
        """Register a coroutine callback fired after each successful
        (re)connect. Use this to re-publish retained state."""
        self.on_connect_callbacks.append(callback)

    def add_on_disconnect(self, callback):
        """Register a coroutine callback fired when the connection is
        lost, before reconnect attempts begin."""
        self.on_disconnect_callbacks.append(callback)

    async def subscribe(self, topic, consumer):
        logger.info("Subscribing to %s", topic)
        consumers_by_topic = self.consumers_by_topic
        try:
            topic_consumers = consumers_by_topic[topic]
        except KeyError:
            topic_consumers = consumers_by_topic[topic] = set()

        subscribed = bool(topic_consumers)
        topic_consumers.add(consumer)
        if not subscribed and self.mqtt_client.connected.is_set():
            await self.mqtt_client.subscribe(topic)
        # If not connected, the supervisor re-subscribes on reconnect

    async def unsubscribe(self, topic, consumer):
        topic_consumers = self.consumers_by_topic.get(topic, set())
        topic_consumers.discard(consumer)
        if not topic_consumers:
            await self.mqtt_client.unsubscribe(topic)

    async def publish(self, msg: MQTTMessage):
        if not self.mqtt_client.connected.is_set():
            logger.warning("%s Dropping publish to %s: not connected",
                           self, msg.topic)
            return
        await self.mqtt_client.publish(msg)

    async def receive_loop(self):
        async for msg in self.mqtt_client.consume():
            if msg is None:
                # Sentinel: connection lost, supervisor will restart us
                logger.info("%s Receive loop exiting: connection lost", self)
                break

            topic = msg.topic
            topic_consumers = self.consumers_by_topic.get(topic, set())
            if not topic_consumers:
                # TODO Rebuild to topic filter
                logger.warning("%s Skipping message from unknown topic %s",
                               self, topic)
                continue

            # Notify all subscribed consumers of message
            logger.info("Processing message %s", msg)
            async def handle_message(msg, consumer):
                try:
                    await consumer.handle_msg(msg)
                except Exception as e:
                    logger.exception(
                        "Processing MQTT message %s to consumer %s failed",
                        msg, consumer, exc_info=e)

            await asyncio.gather(*[handle_message(msg, consumer)
                                   for consumer in topic_consumers],
                                 return_exceptions=True)

    async def connect(self):
        await self.mqtt_client.connect()
        logger.info("%s Connected", self)
        self.receive_task = asyncio.create_task(self.receive_loop())
        self.supervise_task = asyncio.create_task(self._supervise())
        asyncio.create_task(self._delay_wdt_start())

    async def _fire_callbacks(self, callbacks, label):
        """Run coroutine callbacks concurrently, logging any failures."""
        async def run(cb):
            try:
                await cb()
            except Exception:
                logger.exception("%s callback failed", label)
        await asyncio.gather(*[run(cb) for cb in callbacks])

    async def _supervise(self):
        """Reconnect supervisor: waits for connection loss, then
        reconnects with exponential backoff, re-subscribes all topics,
        restarts receive_loop, and fires on_connect callbacks."""
        while True:
            await self.mqtt_client.connection_lost.wait()
            logger.warning("%s Connection lost, starting reconnect", self)

            await self._fire_callbacks(self.on_disconnect_callbacks,
                                       "on_disconnect")

            backoff = 1
            while True:
                try:
                    await self.mqtt_client.connect()
                    logger.info("%s Reconnected", self)
                    break
                except Exception as e:
                    logger.warning("%s Reconnect failed: %s, retrying in %ds",
                                   self, e, backoff)
                    await asyncio.sleep(backoff)
                    backoff = min(backoff * 2, 60)

            # Re-subscribe all tracked topics concurrently
            async def resub(topic):
                try:
                    await self.mqtt_client.subscribe(topic)
                except Exception:
                    logger.exception("Re-subscribe to %s failed", topic)
            await asyncio.gather(*[resub(t) for t in self.consumers_by_topic])

            # Restart receive loop
            if self.receive_task:
                self.receive_task.cancel()
            self.receive_task = asyncio.create_task(self.receive_loop())

            # Fire on_connect callbacks (apps re-publish retained state)
            await self._fire_callbacks(self.on_connect_callbacks, "on_connect")

    async def _delay_wdt_start(self):
        if not self.wdt_timeout or WDT is None:
            return

        logger.info("%s WDT timeout configured, will activate in 1 cycle",
                    self)
        await asyncio.sleep_ms(self.wdt_timeout)

        logger.warning("%s WDT timeout activating!", self)
        wdt = WDT(timeout=self.wdt_timeout)
        self.mqtt_client.on_pong = wdt.feed

    async def disconnect(self):
        if self.supervise_task:
            self.supervise_task.cancel()
            self.supervise_task = None

        receive_task = self.receive_task
        if receive_task is None:
            return # NO-OP, not connected?

        await self.mqtt_client.close()
        receive_task.cancel()
        self.receive_task = None


class MQTTConsumer:
    def __init__(self, mqtt_connection: MQTTConnectionManager) -> None:
        self.mqtt_conn = mqtt_connection

    async def handle_msg(self, msg: MQTTMessage):
        raise NotImplementedError

    async def subscribe(self, topic):
        await self.mqtt_conn.subscribe(topic, self)

    async def unsubscribe(self, topic):
        await self.mqtt_conn.unsubscribe(topic, self)
