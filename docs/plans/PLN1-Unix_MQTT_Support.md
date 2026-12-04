# Plan: MQTT and MQTTSwitch support on the UNIX port

Status: Not started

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
- [ ] Guard `machine` imports in `mpy_blox/mqtt/__init__.py`:
      unix fallback for `unique_id`, `WDT` only when available
- [ ] Guard `machine.unique_id` import in `mpy_blox/mqtt/hass/disco.py`
- [ ] Make the pin in `MQTTOnOffTogglable` optional (`pin_id=None` ->
      software state, still publishes ON/OFF); ESP32 behavior unchanged
- [ ] Remove `on_off_toggle.py` and `switch.py` from
      `ESP32_ONLY_PATTERNS` in the Makefile
- [ ] Build `make dist-unix` and `make dist-esp32`; verify wheel contents
      (switch/on_off_toggle in unix wheel, light stays out)
- [ ] Smoke-test imports with a unix micropython build
- [ ] Update README.md UNIX section if user-facing behavior changes

## Check-ins
- [ ] ESP32 regression check: existing MQTTSwitch users still work

## Decisions
- `unique_id` fallback on unix: derived from `os.uname()`
- `light.py` remains ESP32-only

## Open questions
- Guard `machine.reset` in `mqtt/update.py` too, or leave import-on-demand?
