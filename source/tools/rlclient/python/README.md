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
The `smoke` command waits for a live RL server, resets the sample scenario, and runs a tiny
connectivity probe against the real engine.

## Deterministic Brain Layout

The first deterministic RTS brain modules now live in `zero_ad` directly:

- `zero_ad/world_state.py`
  - derives stable world facts from raw RL state
- `zero_ad/memory.py`
  - holds explicit goal, economy target, squad, and memory state for the bot
- `zero_ad/brain.py`
  - chooses deterministic gather/train/attack actions from the observed world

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
