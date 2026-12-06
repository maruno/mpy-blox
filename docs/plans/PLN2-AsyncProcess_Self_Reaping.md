# Plan: AsyncProcess self-reaping, `running`, safe close

Status: In progress

## Goal
Make `mpy_blox.unix.async_process.AsyncProcess` track child liveness
itself, so apps can use `while proc.running:` instead of relying on
pipe EOF, and make `close()` concurrency-safe.

## Context
- `mpy_blox/unix/async_process.py`; README "asyncio subprocess support".
- Original problem: liveness was only observable via pipe EOF
  (`read()` -> `b''`); the only reaper was `close()`'s own
  `waitpid(WNOHANG)` loop, so concurrent `close()` calls could hang
  (loser spins on `ECHILD` forever) and unread children were never
  noticed.

## Steps
- [x] Spawn a background reaper task in `__init__` that polls
      `waitpid(WNOHANG)` and sets `exit_code` (negative = signal) when
      the child exits; add `running` property (`exit_code is None`)
- [x] Rework `close()`: if reaped, return cached `exit_code`; else
      close pipes, `SIGTERM`, keep 10s `SIGKILL` escalation, then await
      the reaper task — idempotent and safe under concurrent calls
- [x] ~~PR_SET_PDEATHSIG via fork/exec~~ — REVERTED: no fork allowed,
      spawn stays on `posix_spawnp`; PDEATHSIG dropped (no `signal`
      module on minimal unix builds, so parent-side handlers are out too)
- [x] Local smoke tests on unix micropython: normal exit code (0),
      SIGTERM via close (-15, idempotent), external SIGKILL (-9),
      concurrent close() calls (all -15, no hang), exec failure raises
      OSError (posix_spawn errno)
- [x] Build `make dist-unix`, verify wheel; update README snippet to
      show `while proc.running:`
- [x] Private PLN1: turntable `_monitor` switched to `while proc.running:`

## Check-ins
- [ ] Runtime test on linksys after deploy (user runs device commands)

## Decisions
- Reaper polls every 50ms (WNOHANG), no dedicated signalfd
- No fork/exec: spawn stays `posix_spawnp` (PDEATHSIG reverted); orphan
  protection on parent death is out of scope for now
