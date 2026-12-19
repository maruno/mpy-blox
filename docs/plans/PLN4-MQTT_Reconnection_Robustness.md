# Plan: MQTT reconnection robustness

Status: Finished

## Goal
Survive broker restarts and network drops without app restart. Today a
broker restart leaves every connected device with a dead TCP connection
that is never detected (no keepalive by default), never reconnected (no
supervisor), and publishes fail silently into the void. This plan adds
detection (keepalive + read-loop error handling), a reconnect supervisor
with backoff, re-subscription, and app hooks for re-publishing retained
state.

## Context
- `mpy_blox/mqtt/protocol/client.py` (`MQTT5Client`): `publish()` is
  bare `write()`+`drain()` with no error handling; `_read_loop()` has no
  exception handling around `readexactly()`; `_ping_loop()` logs
  "Keep Alive violated" after 3 failures with a `# TODO Error handling,
  reconnect?` and keeps looping on the dead connection;
  `_disconnect_received()` is `async def` but called without `await`
  from `_read_loop` — a silent no-op.
- `mpy_blox/mqtt/__init__.py` (`MQTTConnectionManager`): only sets
  `keep_alive_interval` from config when `wdt_timeout` is present;
  `consumers_by_topic` is tracked but never re-subscribed after a
  reconnect; `receive_loop` hangs forever on `msg_available` when the
  read loop dies; no connection-state tracking anywhere.
- `mpy_blox/mqtt/hass/disco.py`: HA discovery config and state are
  published once at `register()`; `disco_loop` re-publishes config every
  `DISCO_TIME` (3600s) but state is only pushed on change.
- Trigger: a broker restart left a connected device running but deaf
  and mute on MQTT until manual app restart. Log showed
  `Keep alive interval: None` and repeated publish failures.

## Steps

### 1. Always-on keepalive (detection)
- [x] `MQTTConnectionManager.__init__`: default `keep_alive_interval`
      (e.g. 60s) when neither `wdt_timeout` nor explicit
      `keep_alive_interval` is configured, so `_ping_loop` always runs
- [x] `MQTT5Client._ping_loop`: after N (3) consecutive ping timeouts,
      treat the connection as dead — clear `connected`, set
      `connection_lost`, cancel the read task, and exit (see step 2)
      instead of looping forever

### 2. Connection state + error propagation in `MQTT5Client`
- [x] Add two events with distinct roles:
      - `self.connected = asyncio.Event()` — set on CONNACK success,
        cleared on any disconnect path. Used for point-in-time checks
        (`connected.is_set()`) in `publish()`/`subscribe()`.
      - `self.connection_lost = asyncio.Event()` — **set** when the
        connection dies (read-loop error, ping failure, server
        DISCONNECT), **cleared** on successful `connect()`. This is the
        event the supervisor waits on: `wait()` blocks until it is
        *set*, i.e. until the connection is *lost*.
- [x] `_read_loop`: wrap the read in try/except for `EOFError`,
      `ConnectionResetError`, `OSError`; on catch: clear `connected`,
      set `connection_lost`, cancel ping task, and exit the loop cleanly
- [x] `_ping_loop`: on N (3) consecutive ping timeouts, same teardown
      as `_read_loop` error path — clear `connected`, set
      `connection_lost`, cancel read task, exit
- [x] Fix `_disconnect_received` not being awaited from `_read_loop`
      (make it a sync method that schedules the teardown, or await it)
- [x] `publish()` / `subscribe()`: check `connected.is_set()` first;
      raise `MQTTNotConnected` (new exception in `protocol/exc.py`)
      instead of failing with a raw socket error
- [x] `close()`: idempotent — safe to call when already closed

### 3. Reconnect supervisor in `MQTTConnectionManager`
- [x] Add `on_connect` / `on_disconnect` callback lists (apps register
      coroutine callbacks)
- [x] Supervise task: `await mqtt_client.connection_lost.wait()` —
      blocks until the connection is *lost* (event is set), then enters
      reconnect loop with exponential backoff (1s, 2s, 4s, ... capped
      at 60s), calling `mqtt_client.connect()` until it succeeds.
      `connect()` clears `connection_lost` on success.
- [x] On successful reconnect: re-subscribe every topic in
      `consumers_by_topic`, restart `receive_loop`, then fire all
      `on_connect` callbacks (apps re-publish retained state)
- [x] `publish()` during downtime: log a warning and drop (QoS 0
      semantics — transient events are lost by design); retained-state
      re-publish is the app's job via `on_connect`
- [x] `receive_loop`: keeps `async for msg in consume()`; `_teardown_connection()`
      pushes a `None` sentinel into the message deque, which `consume()`
      yields — `receive_loop` breaks on `None`. Client internals stay
      behind the `consume()` API boundary. `connect()` drains stale
      deque entries on reconnect so a leftover sentinel can't kill the
      new receive loop.
- [x] Deque methods: `appendleft`/`pop` → `append`/`popleft` — MicroPython
      minimal ROM level builds (e.g. Debian's) only ship `append`/`popleft`;
      full builds have all four. Both pairings are FIFO, zero behavior
      change. Fixes a latent portability bug in the original code.

### 4. Build, test, docs
- [x] Local unix-micropython smoke test: start a broker, connect, kill
      the broker, verify detection within one keepalive cycle, restart
      broker, verify auto-reconnect + re-subscribe + `on_connect` fires
- [x] `make dist-unix` + `make dist-esp32`, verify wheel contents
- [x] README: document `keep_alive_interval` config key, the reconnect
      behaviour, and the `on_connect`/`on_disconnect` app hooks

## Check-ins
- [x] API design (callbacks, `MQTTNotConnected`, backoff parameters)
      reviewed before implementation
- [x] Local broker-restart test reviewed before any device deploy

## Decisions
- Keepalive defaults to on (60s) — a device that never detects a dead
  connection is worse than the tiny bandwidth cost of a PINGREQ every
  20s (interval/3)
- QoS 0 publishes during downtime are dropped with a warning, not
  queued — queuing unboundedly on a constrained device is worse than
  losing transient events; retained state is re-published via
  `on_connect`
- Reconnect backoff is exponential with a cap, not fixed-interval —
  avoids hammering a broker that is down for an extended period
- `on_connect`/`on_disconnect` are plain coroutine callbacks on the
  manager, not a full pub/sub event system — minimal mechanism for the
  known use case (re-publish retained state, re-register HA discovery)

## Open questions
- Should `publish()` block until reconnected (with timeout) instead of
  dropping? For transient event publishing dropping is fine, but a
  future app might need guaranteed delivery. Defer until a concrete need.
- Does rmqttd persist retained messages across restarts? If not,
  `on_connect` re-publish of retained state is mandatory, not optional.
  (Verify against the live broker config.)
