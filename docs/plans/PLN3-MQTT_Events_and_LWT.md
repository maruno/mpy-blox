# Plan: MQTT event publisher + Last Will (LWT) support

Status: Finished

## Goal
Give apps two generic MQTT primitives the inconvenience-player contract
needs: plain named event publishing (`<base>/<event>`, unretained) and
MQTT Last Will, so a device can advertise online/offline through a
retained status topic with an LWT.

## Context
- `mpy_blox/mqtt/__init__.py` (`MQTTConnectionManager.publish`),
  `mpy_blox/mqtt/protocol/message.py` (`MQTTMessage`).
- `mpy_blox/mqtt/protocol/client.py` `_connect()`: Will flags and Will
  payload are TODOs — no LWT support today.
- `mpy_blox/mqtt/hass/device_trigger_event.py` is HA-discovery-only; this
  plan adds the plain-MQTT counterpart (both share only
  `MQTTConnectionManager.publish` / `MQTTMessage`).
- README UNIX-port / MQTT section.

## Steps
- [x] `MQTT5Client.__init__` accepts optional `will` (topic, payload, qos,
      retain); `_connect()` sets the Will flag/QoS/retain connect bits and
      appends Will properties (empty) + Will topic/payload to CONNECT
- [x] New module `mpy_blox/mqtt/event.py`: `MQTTEventPublisher(mqtt_conn,
      base_topic)` with `async fire(event, payload=None)` publishing
      `MQTTMessage('{base}/{event}', payload)` (JSON-encoded when not
      str/bytes), QoS 0, unretained
- [x] Local unix-micropython smoke tests: CONNECT contains the Will fields
      and the broker delivers the LWT on ungraceful close; event
      topic/payload encoding
- [x] `make dist-unix` + `make dist-esp32`, verify wheel contents; README
      snippet for both features

## Check-ins
- [x] API + CONNECT encoding reviewed before private PLN2 builds on it

## Decisions
- Events are unretained, QoS 0 — transient by design; retained state
  (now-playing, status) is a separate concern
- Minimal MQTT5 Will: topic + payload + QoS + retain, empty Will
  properties (no will-delay / message-expiry initially)
- rmqttd quirk (verified against the live broker): the empty Will
  Properties length byte must be written AFTER the Client Identifier in
  the CONNECT payload; the spec's variable-header position is rejected
  with CONNACK 0x88
- Base topic is a plain constructor argument (e.g. `turntable` -> topics
  `turntable/<event>`); no global config default

## Open questions
- None
