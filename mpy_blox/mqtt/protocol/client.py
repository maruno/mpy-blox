# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

from micropython import const

import asyncio
import logging
from asyncio import TimeoutError, wait_for
from collections import deque

from mpy_blox.future import Future
from mpy_blox.mqtt.protocol import (decode_VBI,
                                    decode_control_packet_type,
                                    encode_control_packet_fixed_header,
                                    encode_string)
from mpy_blox.mqtt.protocol.const import (
    CLEAN_FLAG, CONNACK, CONNECT, DISCONNECT, PASSWORD_FLAG,
    PINGREQ, PINGRESP, PUBLISH,
    REASON_GRANTED_QOS_0, REASON_GRANTED_QOS_1, REASON_GRANTED_QOS_2,
    REASON_SUCCESS, SUBACK, SUBSCRIBE, USERNAME_FLAG,
    WILL_FLAG, WILL_RETAIN_FLAG) 
from mpy_blox.mqtt.protocol.exc import (ErrorWithMQTTReason,
                                        MQTTConnectionRefused,
                                        MQTTNotConnected)
from mpy_blox.mqtt.protocol.message import MQTTMessage


logger = logging.getLogger('mqtt_proto')

# TODO Tune this with properties and max receive size etc.
MAX_MSGS_WAITING = const(10)
SYSTEM_ACK_TIMEOUT = const(10)


class MQTT5Client:
    def __init__(self, server, port, client_id,
                 ssl=False, ssl_params=None,
                 username=None, password=None,
                 keep_alive_interval=None,
                 will=None,
                 on_pong=None):
        self.server = server
        self.port = port
        self.client_id = client_id
        self.ssl = ssl
        self.ssl_params=ssl_params
        self.username = username
        self.password = password
        self.keep_alive_interval = keep_alive_interval
        # Last Will: dict with topic, payload and optional qos (0-2) and
        # retain (bool), sent by the broker if we disconnect ungracefully
        self.will = will
        self.on_pong = on_pong

        # Communication helpers
        self.connection = None
        self.read_task = None
        self.ping_task = None
        self.ping_success = asyncio.Event()
        self.packet_futures = {}

        # Connection state:
        # - connected: set on CONNACK, cleared on any disconnect path.
        #   Used for point-in-time checks in publish()/subscribe().
        # - connection_lost: SET when the connection dies, CLEARED on
        #   successful connect(). The reconnect supervisor waits on this.
        self.connected = asyncio.Event()
        self.connection_lost = asyncio.Event()

        # Message storage
        self.msg_available = asyncio.Event()
        self.msg_deque = deque(tuple(), MAX_MSGS_WAITING)

    @property
    def next_packet_id(self):
        try:
            return max(self.packet_futures.keys()) + 1
        except ValueError:
            return 1  # No packet id's in use yet and 0 is reserved for CONNECT

    async def connect(self):
        # Close any previous connection first — after a ping-timeout
        # teardown the old TCP socket may still be open
        if self.connection:
            try:
                reader, writer = self.connection
                reader.close()
                writer.close()
            except Exception:
                pass
            self.connection = None

        # TODO Though convenient, not compatible with CPython Protocol
        self.connection = await asyncio.open_connection(self.server,
                                                        self.port,
                                                        self.ssl)
        self.read_task = asyncio.create_task(self._read_loop())
        try:
            await self._connect()
        except Exception:
            # Clean up the half-open connection on CONNACK failure/timeout
            self.read_task.cancel()
            reader, writer = self.connection
            reader.close()
            writer.close()
            self.connection = None
            raise

        self.connected.set()
        self.connection_lost.clear()
        # Drop any stale messages or None sentinels from the previous
        # connection — the new receive_loop starts with a clean slate
        while self.msg_deque:
            self.msg_deque.popleft()
        self.msg_available.clear()

        logger.info("Keep alive interval: %s", self.keep_alive_interval)
        if self.keep_alive_interval:
            logger.info("Creating task for ping")
            self.ping_task = asyncio.create_task(self._ping_loop())

    async def __aenter__(self):
        await self.connect()
        return self

    async def _ping_loop(self):
        _, writer = self.connection
        write = writer.write
        drain = writer.drain
        sleep = asyncio.sleep
        ping_wait = self.ping_success.wait
        ping_clear = self.ping_success.clear

        interval = self.keep_alive_interval / 3
        ping_attempt = 0
        logger.info("Starting ping loop")
        try:
            while True:
                if not ping_attempt:
                    await sleep(interval)

                write(encode_control_packet_fixed_header(PINGREQ, 0))
                await drain()
                logger.info("PINGREQ send")

                try:
                    await wait_for(ping_wait(), SYSTEM_ACK_TIMEOUT)
                    logger.info("Received PINGRESP")
                    ping_attempt = 0
                    if self.on_pong:
                        self.on_pong()
                except TimeoutError:
                    logger.warning("Ping timed out")
                    ping_attempt += 1

                if ping_attempt > 3:
                    logger.error("MQTT Keep Alive violated, connection lost")
                    break

                ping_clear()
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Ping loop error: %s", e)

        # Teardown on any non-cancellation exit: the connection is dead
        self._teardown_connection()
        if self.read_task:
            self.read_task.cancel()

    async def _read_loop(self):
        readexactly = self.connection[0].readexactly
        ping_set = self.ping_success.set
        publish_received = self._publish_received
        suback_received = self._suback_received

        try:
            while True:
                # Read control packet type to switch
                header = (await readexactly(1))[0]
                control_packet_type = decode_control_packet_type(header)
                logger.debug("Start receiving control packet %s",
                             control_packet_type)

                # Read control packet remaining length VBI
                length_vbi_idx = 0
                length_vbi_buffer = bytearray(4)  # MQTT limits to at most 4 bytes
                length_vbi_buffer[0] = (await readexactly(1))[0]
                while length_vbi_buffer[length_vbi_idx] & 128:
                    length_vbi_idx += 1
                    length_vbi_buffer[length_vbi_idx] = (await readexactly(1))[0]

                    if length_vbi_idx > 3:
                        raise OverflowError(
                            "Malformed Variable Byte Integer in control packet")

                remaining_length = decode_VBI(length_vbi_buffer)
                logger.debug("Reading %s remaining length",
                             remaining_length)
                control_packet_data = memoryview(
                    await readexactly(remaining_length))

                try:
                    if control_packet_type == PINGRESP:
                        ping_set()
                        continue
                    if control_packet_type == PUBLISH:
                        publish_received(header, control_packet_data)
                        continue
                    if control_packet_type == CONNACK:
                        self._connack_received(control_packet_data)
                        continue
                    if control_packet_type == SUBACK:
                        suback_received(control_packet_data)
                        continue
                    if control_packet_type == DISCONNECT:
                        self._disconnect_received(control_packet_data)
                        continue
                except Exception as e:
                    logger.exception("Failed parsing/handling control packet",
                                      exc_info=e)

                logger.warning("Unknown MQTT control packet type %s",
                                control_packet_type)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.warning("Connection lost in read loop: %s", e)

        # Teardown on any non-cancellation exit: the connection is dead.
        # Also wake up msg_available so receive_loop can notice and exit.
        self._teardown_connection()
        if self.ping_task:
            self.ping_task.cancel()

    def _teardown_connection(self):
        """Common state teardown when the connection dies. Called from
        _read_loop and _ping_loop on error/timeout, and from close().

        Pushes a None sentinel into the message deque so consume()
        yields it and receive_loop can exit cleanly. Guarded against
        double-teardown (e.g. both read and ping loop failing)."""
        if self.connection_lost.is_set():
            return  # Already torn down
        self.connected.clear()
        self.connection_lost.set()
        self.msg_deque.append(None)  # Sentinel for consume()
        self.msg_available.set()

    async def _connect(self, clean=True):
        _, writer = self.connection
        write = writer.write

        logger.info("Connecting to MQTT clean=%s", clean)

        # Calculate remaining length
        remaining_length = 11  # Mandatory fields variable header
        # TODO += Properties length

        client_id = encode_string(self.client_id)
        remaining_length += len(client_id)

        will = self.will
        will_topic = None
        will_payload = None
        if will:
            # Empty Will properties + Will topic + Will payload
            remaining_length += 1
            will_topic = encode_string(will['topic'])
            remaining_length += len(will_topic)
            will_payload = will['payload']
            if isinstance(will_payload, str):
                will_payload = will_payload.encode()
            will_payload = len(will_payload).to_bytes(2, 'big') + will_payload
            remaining_length += len(will_payload)

        username = None
        if self.username:
            username = encode_string(self.username)
            remaining_length += len(username)

        password = None
        if self.password:
            password = encode_string(self.password)
            remaining_length += len(password)

        # Send CONNECT control packet
        write(encode_control_packet_fixed_header(CONNECT, remaining_length))

        # CONNECT variable header: protocol name + version (5)
        write(encode_string('MQTT') + b'\x05')

        # CONNECT variable header: flags
        connect_flags = 0
        if clean:
            connect_flags |= CLEAN_FLAG
        if self.username:
            connect_flags |= USERNAME_FLAG
        if self.password:
            connect_flags |= PASSWORD_FLAG
        if will:
            connect_flags |= WILL_FLAG
            connect_flags |= (will.get('qos', 0) << 3) & 0x18  # Will QoS bits
            if will.get('retain'):
                connect_flags |= WILL_RETAIN_FLAG
        write(bytes((connect_flags,)))

        # CONNECT variable header: keep alive
        keep_alive = self.keep_alive_interval or 0
        write(keep_alive.to_bytes(2, 'big'))

        # TODO CONNECT properties
        write(b'\x00')  # No properties / 0 length

        # CONNECT payload
        write(client_id)

        if will:
            # Will properties length byte goes after the client identifier
            # (this is what rmqttd expects; the MQTT 5.0 spec puts it in the
            # variable header, which rmqttd rejects with 0x88)
            write(b'\x00')  # Empty Will properties / 0 length
            write(will_topic)
            write(will_payload)

        if username:
            write(username)
        if password:
            write(password)

        # Future packet ID 0 is reserved for CONNECT
        self.packet_futures[0] = future = Future()

        await writer.drain()

        # Wait for CONNACK to be received, setting future
        session_present = await wait_for(future, SYSTEM_ACK_TIMEOUT)
        if not clean and not session_present:
            logger.warning("Session was lost")

    def _disconnect_received(self, disconnect_data):
        reason_code = disconnect_data[1]
        logger.info("Received server-side DISCONNECT reason=%s", reason_code)
        # The broker will close the TCP connection after DISCONNECT; the
        # read loop's next readexactly() will raise EOFError and trigger
        # teardown there. Set the state now so waiters are notified
        # immediately.
        self._teardown_connection()
        if self.ping_task:
            self.ping_task.cancel()

    def _connack_received(self, connack_data):
        future = self.packet_futures[0]  # packet ID 0 reserved for CONNECT
        reason_code = connack_data[1]
        logger.info("Received CONNACK reason=%s", reason_code)
        if reason_code != REASON_SUCCESS:
            logger.error("Server refused CONNECT")
            future.set_exception(MQTTConnectionRefused(reason_code))
        else:
            session_present = bool(connack_data[0])
            future.set_result(session_present)

        # TODO propertiestopic, msg, retained

        del self.packet_futures[0]  # packet ID 0 reserved for CONNECT

    async def subscribe(self, topic_filter):
        if not self.connected.is_set():
            raise MQTTNotConnected(
                "Cannot subscribe to {}: not connected".format(topic_filter))

        _, writer = self.connection
        write = writer.write
        
        # Calculate variable remaining length
        remaining_length = 4  # Mandatory fields variable header + 1 per filter
        # TODO += Properties length
        topic_filter = encode_string(topic_filter)
        remaining_length += len(topic_filter)

        # Send SUBSCRIBE control packet
        write(encode_control_packet_fixed_header(SUBSCRIBE, remaining_length))

        # SUBSCRIBE variable header: packet identifier
        packet_id = self.next_packet_id
        self.packet_futures[packet_id] = future = Future()
        write(packet_id.to_bytes(2, 'big'))

        # TODO SUBSCRIBE properties
        write(b'\x00')  # No properties / 0 length
        # TODO Subscription identifier property (optional)

        # SUBSCRIBE payload
        write(topic_filter)
        write(b'\x00')  # Subscription options

        await writer.drain()

        # Wait for SUBACK to be received
        await wait_for(future, SYSTEM_ACK_TIMEOUT)

    def _suback_received(self, suback_data):
        packet_id = int.from_bytes(suback_data[:2], 'big')
        try:
            future = self.packet_futures[packet_id]
        except KeyError:
            logger.warning("Unknown packet id %s received", packet_id)
            return

        # TODO properties

        reason_code = suback_data[-1]
        logger.info("Received SUBACK reason=%s", reason_code)
        if reason_code in (REASON_GRANTED_QOS_0,
                           REASON_GRANTED_QOS_1,
                           REASON_GRANTED_QOS_2):
            future.set_result(reason_code)
        else:
            future.set_exception(ErrorWithMQTTReason(reason_code))

        del self.packet_futures[packet_id]

    async def unsubscribe(self, topic_filter):
        logger.warning("Unsubscribe not implemented yet")

    async def publish(self, msg: MQTTMessage):
        if not self.connected.is_set():
            raise MQTTNotConnected(
                "Cannot publish to {}: not connected".format(msg.topic))

        _, writer = self.connection

        logger.info("Publishing %s", msg)
        writer.write(msg.to_packed())
        await writer.drain()

        # TODO Non-QOS 0

    def _publish_received(self, header, publish_data):
        # Decode msg using MQTTMessage class and let it await processing
        msg = MQTTMessage.from_packed(header, publish_data)
        logger.info("Received message %s", msg)

        self.msg_deque.append(msg)
        self.msg_available.set()

    def consume(self):
        """Async generator yielding received messages. Yields None as a
        sentinel when the connection is lost — callers should break the
        loop on None."""
        event = self.msg_available
        msg_deque = self.msg_deque
        class AsyncMsgGenerator:
            def __aiter__(self):
                return self

            async def __anext__(self):
                await event.wait()
                msg = msg_deque.popleft()
                if not msg_deque:
                    event.clear()

                return msg

        return AsyncMsgGenerator()


    async def close(self, self_initiated=True):
        if self_initiated:
            pass # TODO Be kind to server, send DISCONNECT

        self._teardown_connection()

        if self.ping_task:
            self.ping_task.cancel()
            self.ping_task = None
        if self.read_task:
            self.read_task.cancel()
            self.read_task = None

        # Close connection (idempotent: safe if already closed)
        if self.connection:
            reader, writer = self.connection
            reader.close()
            writer.close()
            try:
                await asyncio.gather(reader.wait_closed(),
                                     writer.wait_closed())
            except Exception:
                pass
            self.connection = None

    async def __aexit__(self, exc_type, exc, tb):
        await self.close()

        return exc is None
