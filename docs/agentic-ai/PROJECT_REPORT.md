# 0 A.D. Agentic AI Project Report

## Executive Summary

This project started with the open-source 0 A.D. source tree and evolved into a
working local RTS agent stack on macOS. The work required both systems-level
bring-up and AI-control architecture:

- repair and build the game natively on a modern Mac
- discover and reuse the existing command/RL seams already present in 0 A.D.
- build a live CLI control surface
- design a deterministic RTS brain
- add a frontier-model supervisor layer that is constrained and safe
- verify the system in live headless matches

The result is not just “an LLM playing a game.” It is the beginning of a
hybrid RTS agent architecture where deterministic code owns execution and a
frontier model can safely shape strategy.

## Phase 1: Repo Inspection and Feasibility

Early code inspection established that 0 A.D. already had the right seams for
agent control.

Important findings:

- authoritative command dispatch exists in
  `binaries/data/mods/public/simulation/helpers/Commands.js`
- the game already routes GUI and AI behavior into a consistent simulation
  action layer
- the engine already exposes an RL interface in `source/rlinterface`
- a Python RL client already exists in `source/tools/rlclient/python`

This changed the plan immediately. The shortest path was not to invent a new
backend protocol. The shortest path was to:

1. build the game locally
2. extend the existing RL client
3. wrap it in a Codex-friendly CLI

## Phase 2: Native macOS Build Repair

The local checkout did not begin in a runnable state. The main blocker was not
missing game logic, but missing local compiled outputs and a modernized
dependency/bootstrap path for macOS.

The dependency build had to be repaired across multiple layers:

- `zlib`
- `SDL2`
- `Boost`
- `libpng`
- `wxWidgets`
- `libvorbis`
- `gnutls`
- `SpiderMonkey`
- supporting build helpers like `cmake` and `pkg-config`

Key repair surfaces:

- `libraries/osx/build-osx-libs.sh`
- `libraries/source/spidermonkey/patch.sh`
- `build/premake/premake5/contrib/zlib/zutil.h`

Key outcomes:

- stale source/archive URLs were replaced or worked around
- old Apple SDK incompatibilities were patched
- local helper tooling was added under `.local-cmake` and `.local-bin`
- bundled JavaScript engine build issues were fixed enough to proceed

This phase produced the critical runtime artifact:

- `binaries/system/pyrogenesis`

That was the transition from source tree to live executable.

## Phase 3: Live Agent Bridge

With a working engine path, the next step was turning the RL client into an
operator-friendly control bridge.

Main files:

- `source/tools/rlclient/python/zero_ad/cli.py`
- `source/tools/rlclient/python/README.md`

The CLI made it possible to:

- query live state
- list controllable entities
- issue common actions
- run smoke checks
- run repeated bot turns
- log live loops to JSONL

At this point, the project had moved from “source is inspectable” to “the game
can be driven by an external agent.”

## Phase 4: Deterministic Brain Architecture

The first versions of the live CLI contained direct heuristics, but that was
only a bridge stage. The architecture was then refactored into a real
deterministic RTS engine:

- `world_state.py`
  - normalize raw RL state into stable game facts
- `memory.py`
  - hold persistent goals, control state, recent orders, and commitments
- `brain.py`
  - observe, plan, and emit deterministic game actions

That separation mirrors the larger design principle from other autonomy work:

- observation should be explicit
- memory should be explicit
- goals should be explicit
- strategy should not be hidden inside prompts

This made the bot understandable, testable, and extensible.

## Phase 5: Safe Frontier Model Supervision

Once the deterministic brain was in place, the frontier model was added as a
strategy supervisor rather than a direct controller.

Main file:

- `source/tools/rlclient/python/zero_ad/supervisor.py`

Design:

- deterministic brain emits a bounded `plannerPacket`
- a supervisor returns a bounded `StrategyDirective`
- directives are validated and sanitized
- accepted directives update strategy state only
- the deterministic brain still emits all actual unit/build/train orders

This keeps the model in the role it is best suited for:

- strategic revision
- prioritization
- adaptive planning

and keeps it out of the role it is worst suited for:

- frame-by-frame reliable RTS execution

## Phase 6: Remote Model Integration

The project then moved from theoretical supervision to real live strategy
supervision.

Two important model-adapter paths were explored:

- `opencode`
- `oMLX` via an OpenAI-compatible API

The successful live path became `oMLX` with the Gemma model:

- API served over the user’s tailnet-exposed Mac mini
- bot supervisor wired through the API adapter
- strategy directives accepted through the same validator pipeline

That means the current system already supports a live hybrid:

- local deterministic RTS runtime
- remote frontier-model strategic supervision

## Phase 7: Bot Capability Expansion

The bot’s behavior then matured incrementally through many small, tested steps.

Highlights:

### Economy and Civic Growth

- gather logic
- structure progression
- builder reassignment for urgent civic goals
- pending civic build tracking
- behavior-aware cleanup of stale build intents

### Defensive Behavior

- worker retreat logic
- local threat detection
- regroup conditions based on force ratio and health

### Pressure and Combat Stability

- attack-order dedupe
- attack commitment tracking
- stalled-attack detection
- attack refresh and redirect logic

### Unit Role Separation

- first-pass `main-force`
- first-pass `home-guard`

This is important because the bot is no longer just “issuing actions.” It is
maintaining internal control structure over the match.

## Phase 8: Live Verification

The system has been run repeatedly in live headless matches using:

- local `pyrogenesis`
- local RL interface on `127.0.0.1:6000`
- remote `oMLX` model supervision

Live verification has already demonstrated:

- construction progression
- training and attack pressure
- calmer order cadence
- stalled-pressure detection
- structured supervisor influence

JSONL traces in `/private/tmp` have been used repeatedly to inspect behavior
over time.

## Phase 9: Testing and Reliability

A repo-local virtualenv was created at:

- `source/tools/rlclient/python/.venv`

The focused Python test suite now covers the deterministic control layer and is
green. That provides an important safety net for continuing the work without
regressing behavior each time the brain grows.

## Current State

At this checkpoint, the project has successfully achieved:

- local Mac-native 0 A.D. runtime bring-up from source
- live RL-driven control of the running game
- deterministic RTS bot architecture
- safe frontier-model supervision
- repeated live match verification

This is a solid foundation for the intended long-term direction:

- the frontier model as strategist and planner
- the deterministic engine as execution owner
- the game runtime as the shared environment for both bot development and
  future ally play

## Strategic Interpretation

The biggest success so far is not any single feature. It is the fact that the
work is now layered correctly:

- engine/runtime layer
- RL/CLI bridge layer
- deterministic brain layer
- model-supervision layer

That layering means future capabilities can be added without collapsing the
system into ad hoc prompt logic.

## Recommended Forward Direction

The strongest next development tracks are:

1. explicit economy role splitting
2. richer multi-squad military doctrine
3. longer-horizon match planning and win-condition reasoning
4. shared human-plus-AI ally workflow beyond headless-only iteration
