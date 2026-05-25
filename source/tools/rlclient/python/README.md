# 0 AD Python Client
This directory contains `zero_ad`, a python client for 0 AD which enables users to control the environment headlessly.

## Installation
`zero_ad` can be installed with `pip` by running the following from the current directory:
```
pip install .
```

Development dependencies can be installed with `pip install -r requirements-dev.txt`. Tests are using pytest and can be run with `python -m pytest`.

## Basic Usage
If there is not a running instance of 0 AD, first start 0 AD with the RL interface enabled:
```
pyrogenesis -mod=public -autostart="scenarios/arcadia" -autostart-player=1 -autostart-nonvisual --rl-interface=127.0.0.1:6000
```

Next, the python client can be connected with:
```
import zero_ad
from zero_ad import ZeroAD

game = ZeroAD('http://localhost:6000')
```

A map can be loaded with:

```
with open('./samples/arcadia.json', 'r') as f:
    arcadia_config = f.read()

state = game.reset(arcadia_config)
```

where `./samples/arcadia.json` is the path to a game configuration JSON (included in the first line of the commands.txt file in a game replay directory) and `state` contains the initial game state for the given map. The game engine can be stepped (optionally applying actions at each step) with:

```
state = game.step()
```

For example, enemy units could be attacked with:

```
my_units = state.units(owner=1)
enemy_units = state.units(owner=2)
actions = [zero_ad.actions.attack(my_units, enemy_units[0])]
state = game.step(actions)
```

For a more thorough example, check out samples/simple-example.py!

## CLI Usage
The package also includes a small operator CLI that gives agents and humans a stable
command surface for manual control and smoke tests.

After installing the package, you can use:

```
zero-ad-agent sample-scenario
zero-ad-agent --pretty state ./samples/arcadia.json
zero-ad-agent --pretty entities ./samples/arcadia.json --owner 1 --type-contains infantry
zero-ad-agent --pretty action ./samples/arcadia.json chat --message "hello from the cli"
zero-ad-agent --pretty action ./samples/arcadia.json walk --unit 54 --x 680 --z 640
zero-ad-agent --pretty step ./samples/arcadia.json --action-json '{"type":"reveal-map","enable":true}'
zero-ad-agent --pretty live-state
zero-ad-agent --pretty live-overview
zero-ad-agent --pretty live-entities --owner 1 --type-contains infantry
zero-ad-agent --pretty live-action chat --message "hello from the live match"
zero-ad-agent --pretty live-auto-gather --resource tree
zero-ad-agent --pretty live-auto-train --template units/spart/infantry_spearman_b
zero-ad-agent --pretty live-auto-attack
zero-ad-agent --pretty live-bot-turn
zero-ad-agent --pretty live-bot-loop --turns 10 --stop-when-idle
zero-ad-agent --pretty live-bot-loop --turns 50 --supervisor omlx --supervisor-model gemma-3n-E4B-it-4bit --supervisor-every 4 --idle-advance-steps 3 --log-jsonl ./bot-loop.jsonl
zero-ad-agent smoke
```

The `state`, `step`, and `action` commands reset the given scenario and print either a compact
summary or the full raw state JSON.
The `live-state`, `live-entities`, `live-step`, and `live-action` commands operate on the
currently running match without resetting it.
The `live-overview`, `live-auto-gather`, `live-auto-train`, and `live-auto-attack` commands add
thin tactical helpers on top of the raw action layer so an agent can make useful RTS moves faster.
`live-bot-turn` bundles those helpers into one simple RTS turn so the agent can begin acting like
an actual bot instead of a sequence of manual one-off commands.
`live-bot-loop` repeats those turns, advances the simulation through quiet moments, and can stop
early once it runs out of work or clears visible enemies.
It also now supports longer autonomous runs:

- `--supervisor-every N`
  - only re-asks the configured supervisor every N turns while the deterministic brain keeps executing every turn
- `--idle-advance-steps N`
  - after a no-action turn, advances the live match N extra empty steps so production, movement, and combat can keep unfolding
- `--log-jsonl PATH`
  - appends one JSON record per turn so we can replay, inspect, and tune the bot's decisions after a match

The `smoke` command waits for a live RL server, resets the sample scenario, and runs a tiny
connectivity probe against the real engine.

## Deterministic Brain Layout

The first deterministic RTS brain modules now live in `zero_ad` directly:

- `zero_ad/world_state.py`
  - derives stable world facts from raw RL state
- `zero_ad/memory.py`
  - holds explicit goal, economy target, squad, and memory state for the bot
- `zero_ad/brain.py`
  - chooses deterministic construct/gather/train/attack actions from the observed world

The intended long-term split is:

- deterministic brain owns execution, safety, and repeatable control
- a frontier model can later revise goals, priorities, and strategy without directly replacing the low-level decision loop

Current live bot responses also include:

- `goal`
  - the current deterministic mission state and explicit economy/military targets
- `control`
  - current squad assignment and attack intent
- `plannerPacket`
  - a compact, bounded planning brief suitable for a higher-level model supervisor

## Supervisor Seam

The deterministic brain now also has a planner-supervisor interface:

- `zero_ad/supervisor.py`
  - `StrategyDirective`
  - `BrainSupervisor`
  - `NullSupervisor`
  - `StaticDirectiveSupervisor`
  - `HeuristicPacketSupervisor`
  - `OpenCodeDirectiveSupervisor`
  - `ApiDirectiveSupervisor`
  - `ValidatingSupervisor`

The intended contract is:

- the brain emits `plannerPacket`
- a supervisor may return a bounded `StrategyDirective`
- validation rejects unsafe or malformed directives before they can affect control state
- the brain merges that directive into goal/config state
- low-level execution still remains deterministic

The intended first frontier-model path is:

- build `plannerPacket` from the deterministic brain
- send that packet to `OpenCodeDirectiveSupervisor`
- parse the returned JSON into a `StrategyDirective`
- validate it
- merge only accepted strategy updates back into the deterministic brain

The live CLI can now swap between deterministic-only and model-backed supervisors:

```
zero-ad-agent --pretty live-bot-turn --supervisor heuristic
zero-ad-agent --pretty live-bot-turn --supervisor opencode --supervisor-model openai/gpt-5.4-mini-fast
zero-ad-agent --pretty live-bot-turn --supervisor api --supervisor-model gemma3:4b --supervisor-api-url http://127.0.0.1:11434/api/generate
zero-ad-agent --pretty live-bot-turn --supervisor omlx --supervisor-model gemma-3n-E4B-it-4bit
```

`--supervisor api` is generic enough to talk to:

- Ollama-style `/api/generate`
- Ollama-style `/api/chat`
- OpenAI-compatible `/v1/chat/completions`

The API-backed supervisor still only proposes bounded `StrategyDirective` JSON. It does not get gameplay tools, and low-level RTS actions remain deterministic inside the brain.

For a remote tailnet-served `oMLX` instance, point the preset at the OpenAI-compatible chat endpoint and pass the API key via env:

```
export ZERO_AD_OMLX_CHAT_URL=https://your-omlx-host.example/v1/chat/completions
export ZERO_AD_OMLX_API_KEY=your-omlx-api-key
zero-ad-agent --pretty live-bot-turn --supervisor omlx --supervisor-model gemma-3n-E4B-it-4bit
```

The live bot can now also:

- place houses automatically near its civic centre when it falls behind its simple structure target
- place a storehouse near its active resource line once the economy matures a bit
- switch into a local defense posture when enemy units threaten workers or the civic centre

That gives the deterministic brain its first real base-expansion and home-defense behaviors instead of only gather/train/attack reactions.
