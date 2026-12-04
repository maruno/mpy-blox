# Mpy-BLOX — AGENTS.md

## Project

Mpy-BLOX is a MicroPython framework ("building blox") for ESP32-based IoT
devices, mostly home automation. The full description lives in `README.md` —
read it first. In short:

* Library only: use `mpy_blox` (or parts of it) from your own `main.py`.
* App managed: the framework provides `main.py` and runs an asyncio loop; the
  user entrypoint is `async def user_main()` in module `user_main`.
* Config comes from `settings.json` plus a provisioned, NVS-stored secure
  config (`provision.json`, auto-deleted after use).
* MQTT OTA update channel (`mpypi/channels/{update.channel}`) for fast
  over-the-air updates of wheels and src files.
* Limited UNIX-port support: `make dist-unix` builds a UNIX wheel, `mpy_blox/unix/`
  holds UNIX-only modules (e.g. `async_process`).

License: MPL-2.0 (`LICENSE-MPL-2.0`). This is an open source project — never
commit personal notes, device credentials, or local config.

## Plan-based workflow

Work happens from plans, not from chat. `docs/plans/` holds committed plans
named `PLN<N>-<Title_Case_slug>.md` (N = 1, 2, 3, …; the active plan is the
highest N):

```markdown
# Plan: <title>

Status: Not started | In progress | Finished

## Goal
## Context   <!-- links to README.md sections, modules, related plans -->
## Steps     <!-- checkbox list, checked off as work lands -->
## Check-ins <!-- human review points: work pauses at each until reviewed -->
## Decisions
## Open questions
```

Working rules:

1. Before changing code, read `README.md`, the modules the task touches, and
   the active plan (latest `docs/plans/PLN<N>-*.md`).
2. If the requested work has no plan yet, write the next plan file first,
   commit it, then implement from it. Parallel tracks each get their own PLN
   number.
3. Work through the plan item by item, checking steps off as they land. If
   scope changes, update the plan in the same commit as the change.
4. Commit plans and code to git; keep `README.md` in sync in the same commit
   as behavior changes. Never let the README drift from the code.
5. `Status:` stays exactly one of `Not started` / `In progress` / `Finished`.
   Use `- [ ]` / `- [~]` / `- [x]` checkbox states; `- [x]` on a check-in only
   after human review. Check-in state lives only in the plan file, never in
   commit messages.
6. Plans are public: this repo is open source, so a committed plan describes
   framework work only, written generically — no device names, IPs,
   credentials, or `user_main` content. Device-specific app work (the
   git-ignored `settings.json*` / `provision.json*` / `user_main*.py`
   files) is planned outside the repo, not in a committed PLN file.

## Repo conventions

- MicroPython **v1.22** source level, **mpy6** bytecode. ESP32 wheels are
  byte-compiled with `mpy-cross -march=xtensawin`; UNIX wheels with
  `mpy-cross -march=$(UNIX_MARCH)` (default `x64`).
- Python packaging via poetry (`pyproject.toml`); the `Makefile` is the
  device interface: `make dist-esp32` / `make dist-unix` build wheels,
  `deploy-lib` / `deploy-app` / `deploy-user` install via `mpremote`
  (`DEVICE=COM4` to pick a board), `provision` / `unprovision` manage secure
  config, `repl` / `mounted-repl` open a REPL. On WSL2 the Makefile uses
  `mpremote.exe` automatically.
- Platform split is maintained by the `ESP32_ONLY_PATTERNS` /
  `UNIX_ONLY_PATTERNS` lists in the `Makefile` — when adding a module under
  `mpy_blox/`, decide which platform(s) it belongs to and update the lists.
- `settings.json`, `provision.json`, `user_main.py` and their
  `*.<device>` variants are git-ignored local device config — never commit
  them, and never read a real `provision.json` (it holds secrets).
- Minimal diffs, match existing module style, read files before editing.
- Markdown prose wraps at 80 columns; unbreakable tokens (URLs, tables, code
  blocks) may exceed it.
- Commit messages follow the existing style: `Component.path: Short summary`
  (see `git log`).

## Agent boundaries

- The agent builds (`make dist-esp32`, `make dist-unix`, `poetry build`) but
  does not touch hardware. Deploying, provisioning, purging or resetting a
  device (`deploy-*`, `provision`, `unprovision`, `purge-*`, `repl`) happens
  only with the user's explicit go-ahead for that step.
- Any operation that touches an actual device — even read-only inspection
  over SSH, e.g. running `micropython -c ...`, `ps` or reading runtime state
  on an OpenWrt/UNIX host or an ESP32 board — must be proposed first with
  the exact command and its purpose, and the agent waits for the user's
  explicit approval before running it. Each device port differs, so never
  assume a check is harmless; ask. Local builds and local unix-micropython
  runs on the dev machine are fine without asking.
  A scoped standing approval also counts as explicit approval: e.g. "you
  may explore linksys read-only, change nothing" pre-approves read-only
  commands on that device without asking again per command. Anything
  outside the stated scope (writes, deploys, resets, other devices) still
  needs its own approval.
- When a plan step needs a runtime test on a device, hand it to the user with
  the exact command and what to look for.
