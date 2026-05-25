# Developer Handoff Guide

## Purpose

This guide is for the next developer who needs to continue the local 0 A.D.
agentic AI work on macOS without rediscovering the project structure from
scratch.

## What Exists Today

### Local Runtime

- Mac-native game binary:
  - `binaries/system/pyrogenesis`
- repo-local helper tooling:
  - `.local-cmake`
  - `.local-bin/pkg-config`

### Python Agent Environment

- Python client root:
  - `source/tools/rlclient/python`
- local venv:
  - `source/tools/rlclient/python/.venv`

### Main Bot Code

- CLI and live control surface:
  - `source/tools/rlclient/python/zero_ad/cli.py`
- world-state extraction:
  - `source/tools/rlclient/python/zero_ad/world_state.py`
- persistent control state:
  - `source/tools/rlclient/python/zero_ad/memory.py`
- deterministic bot brain:
  - `source/tools/rlclient/python/zero_ad/brain.py`
- strategy supervisor layer:
  - `source/tools/rlclient/python/zero_ad/supervisor.py`

### Focused Test Surface

- `source/tools/rlclient/python/tests/test_cli.py`

## Quick Mental Model

Think of the stack in four layers:

1. `pyrogenesis`
   - the real game runtime
2. RL client / CLI
   - the bridge into live state and actions
3. deterministic brain
   - reliable execution logic
4. model supervisor
   - bounded strategy guidance

Do not collapse layers 3 and 4 together. The entire project direction depends
on keeping deterministic low-level control separate from model-planned strategy.

## How To Start the Environment

### 1. Activate the Python Environment

```bash
cd /Users/michael/Projects/0ad
source source/tools/rlclient/python/.venv/bin/activate
export PYTHONPATH=/Users/michael/Projects/0ad/source/tools/rlclient/python
```

### 2. Start the Game Headless with RL Enabled

```bash
/Users/michael/Projects/0ad/binaries/system/pyrogenesis \
  -mod=public \
  -autostart=scenarios/arcadia \
  -autostart-player=1 \
  -autostart-nonvisual \
  --rl-interface=127.0.0.1:6000
```

### 3. If Using Remote `oMLX` Supervision

```bash
export ZERO_AD_OMLX_CHAT_URL="https://your-omlx-host.example/v1/chat/completions"
export ZERO_AD_OMLX_API_KEY="..."
```

### 4. Run a Live Bot Turn

```bash
/usr/bin/python3 -m zero_ad.cli --pretty live-bot-turn \
  --supervisor omlx \
  --supervisor-model gemma-3n-E4B-it-4bit
```

### 5. Run a Short Autonomous Loop

```bash
/usr/bin/python3 -m zero_ad.cli --pretty live-bot-loop \
  --turns 6 \
  --supervisor omlx \
  --supervisor-model gemma-3n-E4B-it-4bit \
  --supervisor-every 2 \
  --idle-advance-steps 1 \
  --log-jsonl /private/tmp/zero-ad-bot-loop.jsonl
```

## How To Run Tests

Focused suite:

```bash
cd /Users/michael/Projects/0ad
source source/tools/rlclient/python/.venv/bin/activate
export PYTHONPATH=/Users/michael/Projects/0ad/source/tools/rlclient/python
pytest source/tools/rlclient/python/tests/test_cli.py -q
```

The focused suite is the fastest confidence loop when editing the bot brain.

## What the Bot Already Does

The current bot can:

- inspect live state
- gather resources
- train units
- build houses, storehouses, and barracks
- reassign workers for urgent civic growth
- retreat workers under threat
- regroup under poor combat conditions
- apply attack-order dedupe
- track pending civic builds even when RL observations lag
- clear stale pending builds when builders abandon them
- track stalled attacks
- refresh or redirect attack pressure
- split combat behavior into `main-force` and `home-guard`

## Important Recent Design Decisions

### Deterministic Execution Is the Source of Truth

The model must not directly drive unit commands. It can only influence bounded
strategy state through `StrategyDirective`.

### Planner Packet Is the Model Interface

If you want to improve strategy supervision, work through the planner packet and
directive validator, not around them.

### Pending Civic Builds Are Partly Synthetic

The RL state does not always reflect live foundations or recent civic actions as
reliably as we would like, so the bot maintains its own pending build intent
state. Be careful not to remove that layer casually.

### Attack Commitment Is Explicit

Attack pressure is not only target selection now. The bot tracks whether it is
actually advancing, holding, or stalled. If combat behavior looks odd, inspect
`attackCommitment` in loop output first.

## What To Look At First When Something Breaks

### If the Game Will Not Start

Check:

- `binaries/system/pyrogenesis`
- local dependency/bootstrap changes in `libraries/osx/build-osx-libs.sh`
- helper tooling under `.local-cmake` and `.local-bin`

### If RL Commands Stop Working

Check:

- that `pyrogenesis` is running with `--rl-interface=127.0.0.1:6000`
- live CLI commands like `live-state` or `live-bot-turn`
- whether the failure is local socket access, match startup, or action schema

### If the Bot Regresses Behaviorally

Check:

- `source/tools/rlclient/python/tests/test_cli.py`
- loop JSONL traces in `/private/tmp`
- `plannerPacket`
- `memory`
- `control`

These three payloads are usually enough to explain why the brain acted the way
it did.

## Recommended Next Work Areas

If you are picking this up fresh, these are the strongest next expansions:

1. economy role splitting
   - dedicated builders
   - harvest groups by resource
   - recovery workers for interrupted civic growth
2. richer military doctrine
   - reserve squads
   - raiders
   - escorts
   - better home-guard activation in live matches
3. longer-horizon strategy
   - explicit midgame tech/build milestones
   - match outcome and replay logging
4. human-plus-AI ally workflow
   - easier visual/shared match operation instead of headless-only iteration

## Practical Advice

- Keep using the focused test suite as the main development loop.
- Prefer additive deterministic state over hidden heuristics.
- Treat live JSONL traces as first-class debugging artifacts.
- If you improve strategy, improve the planner packet and validator too.
- If you improve execution, keep it deterministic and inspectable.
