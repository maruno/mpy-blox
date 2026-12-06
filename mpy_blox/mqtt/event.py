# This Source Code Form is subject to the terms of the Mozilla Public
# License, v. 2.0. If a copy of the MPL was not distributed with this
# file, You can obtain one at https://mozilla.org/MPL/2.0/.

from logging import getLogger

from mpy_blox.mqtt.protocol.message import MQTTMessage


logger = getLogger('mqtt_event')


class MQTTEventPublisher:
    """Publishes named, unretained events under a base topic.

    fire('needle_drop', {...}) with base topic 'turntable' publishes to
    'turntable/needle_drop'. Payloads are JSON-encoded when they are not
    already str/bytes.
    """

    def __init__(self, mqtt_connection, base_topic):
        self.mqtt_conn = mqtt_connection
        self.base_topic = base_topic

    def __str__(self):
        return '<MQTTEventPublisher base={}>'.format(self.base_topic)

    async def fire(self, event, payload=None):
        topic = '{}/{}'.format(self.base_topic, event)
        if payload is None:
            payload = ''
        logger.info("Publishing event %s", topic)
        await self.mqtt_conn.publish(MQTTMessage(topic, payload))
