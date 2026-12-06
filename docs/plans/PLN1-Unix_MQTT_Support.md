# Plan: MQTT and MQTTSwitch support on the UNIX port

Status: In progress

## Goal
Make the MQTT client and the hardware-independent Home Assistant
discoverable modules — including `MQTTSwitch` — importable and usable on
the UNIX micropython port, so UNIX apps can expose MQTT controls.

## Context
- README.md "UNIX platform" section; `make dist-unix` / `ESP32_ONLY_PATTERNS`
  in the Makefile.
- Blockers found on the unix port (its `machine` module has no `WDT`,
  `unique_id` or `Pin`):
  - `mpy_blox/mqtt/__init__.py` imports `machine.WDT, unique_id`
    (`WDT` only used when `mqtt.wdt_timeout` is configured)
  - `mpy_blox/mqtt/hass/disco.py` imports `machine.unique_id` (used for
    the HASS `device_id`); all other hass modules (sensor, number, text,
    button, binary_sensor, tag_scanner, device_trigger_event) are clean
    and already ship in the unix wheel
  - `mpy_blox/mqtt/hass/on_off_toggle.py` / `switch.py` use `machine.Pin`
    and are excluded from the unix wheel via `ESP32_ONLY_PATTERNS`
- `mqtt/hass/light.py` stays ESP32-only (`machine.PWM`, `esp32.NVS`).
- Latent, out of scope: `mpy_blox/time.py` does module-level
  `machine.RTC()` (pulled in by `log_handlers/formatter.py`).

## Steps
- [x] Guard `machine` imports in `mpy_blox/mqtt/__init__.py`:
      `WDT` optional; `unique_id`/`uname` via new `mpy_blox.util` helpers
- [x] Guard `machine.unique_id` import in `mpy_blox/mqtt/hass/disco.py`
      (same util helpers)
- [x] Make the pin in `MQTTOnOffTogglable` optional (`pin_id=None` ->
      software state, still publishes ON/OFF); ESP32 behavior unchanged
- [x] Push state changes via `state_changed` asyncio.Event on the
      togglable (set in `turn_on`/`turn_off`), so apps can
      `await event.wait()` instead of polling `app_state`
- [x] Remove `on_off_toggle.py` and `switch.py` from
      `ESP32_ONLY_PATTERNS` in the Makefile
- [x] Build `make dist-unix` and `make dist-esp32`; verify wheel contents
      (switch/on_off_toggle in unix wheel, light stays out)
- [x] Smoke-test imports with a unix micropython build
- [x] Move `mqtt/update.py` to `ESP32_ONLY_PATTERNS` — OTA update is
      ESP32-only (`machine.reset`, update channel only registered by the
      full app); the unix wheel no longer ships it
- [x] Update README.md UNIX section

## Check-ins
- [ ] ESP32 regression check: existing MQTTSwitch users still work

## Decisions
- `unique_id` fallback chain in `mpy_blox.util`: `machine.unique_id()` ->
  `os.uname()` sysname+nodename -> first NIC MAC -> per-boot boot_id
  (minimal UNIX builds like OpenWrt lack both `machine.unique_id` and
  `os.uname`)
- `light.py` remains ESP32-only
- `mqtt/update.py` is ESP32-only (moved to `ESP32_ONLY_PATTERNS`): unix
  OTA is unsupported — `machine.reset` does not exist there and the
  limited unix core never registers an update channel
