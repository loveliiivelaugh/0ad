# 0 A.D. Agentic AI Checkpoint Report

## Scope

This checkpoint captures the current state of the local 0 A.D. agentic AI
workstream on macOS. The project has moved from a source-only checkout to a
locally runnable headless game binary with a deterministic RTS bot and a safe
frontier-model supervision layer.

## What We Started With

- a GitHub source checkout of 0 A.D.
- no ready-to-run local `pyrogenesis` binary in the repo
- an existing simulation command layer already used by the GUI and built-in AI
- an existing RL interface plus Python client that could be extended rather
  than replaced

## What We Have Now

- a locally runnable Mac-native `pyrogenesis` binary at
  `binaries/system/pyrogenesis`
- a repo-local Python RL/agent environment at
  `source/tools/rlclient/python/.venv`
- a thin live-ops CLI for agent control in
  `source/tools/rlclient/python/zero_ad/cli.py`
- a deterministic RTS brain with explicit world-state extraction, memory,
  planning, and control logic
- a frontier-model supervisor seam that safely converts planner packets into
  bounded strategy directives
- successful live headless match runs against the local RL server
- successful remote strategy supervision through the `oMLX` OpenAI-compatible
  API using `gemma-3n-E4B-it-4bit`

## Major Accomplishments

### 1. Native Mac Build Bring-Up

The repo had to be repaired to build cleanly on a modern Mac toolchain. The
main repair surface was:

- `libraries/osx/build-osx-libs.sh`
- `libraries/source/spidermonkey/patch.sh`
- `build/premake/premake5/contrib/zlib/zutil.h`

Representative fixes included:

- SDK and compiler compatibility patches across old third-party dependencies
- download/source URL repairs for stale upstream archives
- local CMake and `pkg-config` shims to keep the build self-contained
- SpiderMonkey Darwin and Clang compatibility fixes

### 2. Live RL Control Surface

Instead of inventing a new backend, the work reused the existing RL interface
and built a thin operator layer on top:

- `source/tools/rlclient/python/zero_ad/cli.py`
- `source/tools/rlclient/python/README.md`

This added:

- scenario reset and state inspection
- live entity discovery
- action helpers for movement, combat, gathering, construction, and training
- autonomous loop execution and JSONL logging

### 3. Deterministic RTS Brain

The current deterministic bot architecture is centered in:

- `source/tools/rlclient/python/zero_ad/world_state.py`
- `source/tools/rlclient/python/zero_ad/memory.py`
- `source/tools/rlclient/python/zero_ad/brain.py`

Key subsystems now present:

- derived world facts
- persistent control and memory state
- economy and structure progression
- combat pressure and defense
- pending civic build tracking
- attack commitment tracking
- first-pass squad roles

### 4. Frontier Model Supervision

The supervisor layer in `source/tools/rlclient/python/zero_ad/supervisor.py`
lets a frontier model shape strategy without directly issuing gameplay actions.

Current model contract:

- brain emits a bounded `plannerPacket`
- supervisor returns a bounded `StrategyDirective`
- directive is validated and sanitized
- deterministic brain remains sole owner of low-level unit commands

### 5. Verified Live Match Operation

The local binary has been run headless with RL enabled, and the bot has been
verified in live match loops with real actions and observation feedback.

Recent live traces have confirmed:

- house/storehouse/barracks build progression
- calmer action dedupe behavior
- attack pressure with stalled-commitment detection
- safe model supervision through `oMLX`

## Current Bot Capabilities

The bot can currently:

- inspect and summarize live game state
- gather resources
- train units
- build houses, storehouses, and barracks
- reclaim busy workers for urgent civic growth
- retreat workers under threat
- regroup when outnumbered or unhealthy
- maintain attack pressure
- detect stalled attack commitments
- reissue or redirect pressure after a stall
- split combat control conceptually into `main-force` and `home-guard`

## Current Verification State

Focused Python-side test coverage is green:

- `52 passed in 0.11s`

The main focused suite lives in:

- `source/tools/rlclient/python/tests/test_cli.py`

## Known Gaps

- live RL observation still does not always surface completed or in-progress
  civic structures the way an ideal bot would want
- split-squad behavior is implemented and tested, but recent live traces did
  not naturally trigger a `home-guard` branch
- strategy is still short-horizon compared to a full competitive RTS AI
- shared visual ally play with a human partner is not yet the main runtime path

## Recommended Next Steps

1. Add economy role splitting for builders, harvesters, and recovery workers.
2. Add richer squad doctrine for escort, reserve, raid, and main-force roles.
3. Add longer-horizon strategic milestones and match outcome logging.
4. Add a more direct visual or multiplayer ally workflow for human plus AI play.
