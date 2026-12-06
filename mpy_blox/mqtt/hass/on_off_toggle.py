# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

import asyncio
from logging import getLogger

try:
    from machine import Pin
except ImportError:
    # UNIX port: no Pin, state is kept in software only
    Pin = None

from mpy_blox.mqtt.hass.disco import MQTTMutableDiscoverable


logger = getLogger('mqtt_hass')


class MQTTOnOffTogglable(MQTTMutableDiscoverable):
    def __init__(self, name, pin_id, mqtt_connection,
                 discovery_prefix = 'homeassistant'):
        super().__init__(name,
                         mqtt_connection,
                         discovery_prefix=discovery_prefix)
        if Pin is not None and pin_id is not None:
            self.pin = Pin(pin_id, Pin.OUT)
            self.pin.value(False)
        else:
            # No hardware pin (UNIX port or pin_id=None): software state
            self.pin = None
            self._state = False
        self.duration_reset_task = None
        # Pushed notification for state changes; waiters clear it
        self.state_changed = asyncio.Event()

    def _is_on(self):
        if self.pin is not None:
            return self.pin.value()
        return self._state

    @property
    def app_state(self):
        return 'ON' if self._is_on() else 'OFF'

    def _turn_on(self):
        if self.pin is not None:
            self.pin.value(True)
        else:
            self._state = True

    def turn_on(self):
        logger.info("%s Turning on", self)
        self._turn_on()
        self.state_changed.set()
        asyncio.create_task(self.publish_state())

    def _turn_off(self):
        if self.pin is not None:
            self.pin.value(False)
        else:
            self._state = False

    def turn_off(self):
        logger.info("%s Turning off", self)
        self._turn_off()
        self.state_changed.set()
        asyncio.create_task(self.publish_state())

    def toggle(self):
        logger.info("%s Toggling", self)
        if not self._is_on():
            self.turn_on()
        else:
            self.turn_off()

    async def reset_after_duration(self, duration):
        logger.info("%s Duration set: %ss", self, duration)
        await asyncio.sleep(duration)

        logger.info("%s Duration expired", self)
        self.turn_off()
        await self.publish_state()

    @staticmethod
    def get_unified_command(payload):
        raise NotImplementedError

    async def handle_msg(self, msg):
        cmd = self.get_unified_command(msg.payload)
        if 'state' in cmd:
            state_cmd = cmd['state']
            if state_cmd == 'ON':
                self.turn_on()
            elif state_cmd == 'OFF':
                self.turn_off()
            elif state_cmd == 'TOGGLE':
                self.toggle()

        # Reset duration task and create new one if requested
        if self.duration_reset_task:
            self.duration_reset_task.cancel()
            self.duration_reset_task = None

        if 'duration' in cmd and self._is_on():
            self.duration_reset_task = asyncio.create_task(
                self.reset_after_duration(cmd['duration']))

    async def register(self):
        await super().register()
        await self.publish_state()
