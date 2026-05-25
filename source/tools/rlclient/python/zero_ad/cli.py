import argparse
import json
import math
import os
import socket
import time
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

from . import actions
from .brain import BotBrain, BrainConfig
from .environment import ZeroAD
from .supervisor import (
    ApiDirectiveSupervisor,
    HeuristicPacketSupervisor,
    NullSupervisor,
    OpenCodeDirectiveSupervisor,
    ValidatingSupervisor,
)
from .world_state import observe_world, overview_from_world

DEFAULT_OMLX_BASE_URL = os.environ.get(
    "ZERO_AD_OMLX_BASE_URL",
    "http://127.0.0.1:8000/v1",
)
DEFAULT_OMLX_CHAT_URL = os.environ.get(
    "ZERO_AD_OMLX_CHAT_URL",
    f"{DEFAULT_OMLX_BASE_URL.rstrip('/')}/chat/completions",
)


def parse_args():
    parser = argparse.ArgumentParser(
        prog="zero-ad-agent",
        description="Operator CLI for controlling a 0 A.D. RL interface instance.",
    )
    parser.add_argument(
        "--url",
        default="http://localhost:6000",
        help="Base URL of the RL interface server.",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON responses.",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    reset_parser = subparsers.add_parser("reset", help="Reset the game with a scenario JSON file.")
    reset_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    reset_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    reset_parser.add_argument("--save-replay", action="store_true", help="Save a replay for the reset game.")
    reset_parser.add_argument(
        "--summary",
        action="store_true",
        help="Print a compact summary instead of the full state.",
    )

    state_parser = subparsers.add_parser("state", help="Load a scenario and print the resulting state.")
    state_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    state_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    state_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    state_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )

    step_parser = subparsers.add_parser("step", help="Load a scenario, optionally apply actions, and step once.")
    step_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    step_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    step_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    step_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )
    step_parser.add_argument(
        "--action-json",
        action="append",
        default=[],
        help="Raw action JSON to submit. Can be provided multiple times.",
    )

    live_state_parser = subparsers.add_parser(
        "live-state",
        help="Fetch the current state from a running game without resetting it.",
    )
    live_state_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_state_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    live_state_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )

    live_step_parser = subparsers.add_parser(
        "live-step",
        help="Advance a running game once, optionally submitting raw action JSON.",
    )
    live_step_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_step_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    live_step_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )
    live_step_parser.add_argument(
        "--action-json",
        action="append",
        default=[],
        help="Raw action JSON to submit. Can be provided multiple times.",
    )

    entities_parser = subparsers.add_parser(
        "entities",
        help="Load a scenario and list matching entities for quick inspection.",
    )
    entities_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    entities_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    entities_parser.add_argument("--owner", type=int, help="Filter by owner ID.")
    entities_parser.add_argument(
        "--type-contains",
        help="Filter templates by substring match.",
    )
    entities_parser.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Maximum number of entities to print.",
    )

    live_entities_parser = subparsers.add_parser(
        "live-entities",
        help="List matching entities from a running game without resetting it.",
    )
    live_entities_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_entities_parser.add_argument("--owner", type=int, help="Filter by owner ID.")
    live_entities_parser.add_argument(
        "--type-contains",
        help="Filter templates by substring match.",
    )
    live_entities_parser.add_argument(
        "--limit",
        type=int,
        default=25,
        help="Maximum number of entities to print.",
    )

    live_overview_parser = subparsers.add_parser(
        "live-overview",
        help="Print a richer tactical/economic summary for the current running match.",
    )
    live_overview_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")

    action_parser = subparsers.add_parser("action", help="Load a scenario, build an action, and step once.")
    action_parser.add_argument("scenario", help="Path to a scenario JSON file.")
    action_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    action_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    action_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )
    add_action_subparsers(action_parser)

    live_action_parser = subparsers.add_parser(
        "live-action",
        help="Build an action from the current running game state and step once without resetting.",
    )
    live_action_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_action_parser.add_argument(
        "--summary",
        action="store_true",
        default=True,
        help="Print a compact summary instead of the full state.",
    )
    live_action_parser.add_argument(
        "--full",
        action="store_true",
        help="Print the full raw state JSON.",
    )
    add_action_subparsers(live_action_parser)

    live_auto_attack_parser = subparsers.add_parser(
        "live-auto-attack",
        help="Select friendly combat units and attack the nearest visible enemy unit.",
    )
    live_auto_attack_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_auto_attack_parser.add_argument(
        "--max-units",
        type=int,
        default=8,
        help="Maximum number of friendly combat units to include.",
    )
    live_auto_attack_parser.add_argument(
        "--enemy-owner",
        type=int,
        default=None,
        help="Restrict target selection to a specific enemy owner.",
    )

    live_auto_gather_parser = subparsers.add_parser(
        "live-auto-gather",
        help="Assign friendly workers to the nearest matching resource.",
    )
    live_auto_gather_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_auto_gather_parser.add_argument(
        "--resource",
        choices=["tree", "fruit", "stone", "metal"],
        default="tree",
        help="Resource type to gather.",
    )
    live_auto_gather_parser.add_argument(
        "--max-workers",
        type=int,
        default=3,
        help="Maximum number of workers to assign.",
    )
    live_auto_gather_parser.add_argument(
        "--include-busy",
        action="store_true",
        help="Include workers even if they already have orders.",
    )

    live_auto_train_parser = subparsers.add_parser(
        "live-auto-train",
        help="Queue units from likely trainer structures in the running match.",
    )
    live_auto_train_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_auto_train_parser.add_argument(
        "--template",
        default="units/spart/infantry_spearman_b",
        help="Unit template to train.",
    )
    live_auto_train_parser.add_argument(
        "--count",
        type=int,
        default=1,
        help="How many units to queue at each selected trainer.",
    )
    live_auto_train_parser.add_argument(
        "--max-trainers",
        type=int,
        default=1,
        help="Maximum number of trainer structures to use.",
    )

    live_bot_turn_parser = subparsers.add_parser(
        "live-bot-turn",
        help="Run one simple economic and military decision turn against the live match.",
    )
    live_bot_turn_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_bot_turn_parser.add_argument(
        "--gather-resource",
        choices=["tree", "fruit", "stone", "metal"],
        default="tree",
        help="Preferred resource for idle workers.",
    )
    live_bot_turn_parser.add_argument(
        "--max-workers",
        type=int,
        default=3,
        help="Maximum number of idle workers to task in one turn.",
    )
    live_bot_turn_parser.add_argument(
        "--train-template",
        default="units/spart/infantry_spearman_b",
        help="Unit template to queue when training is warranted.",
    )
    live_bot_turn_parser.add_argument(
        "--desired-combat",
        type=int,
        default=6,
        help="Desired combat-unit count before the bot stops auto-training.",
    )
    live_bot_turn_parser.add_argument(
        "--attack-threshold",
        type=int,
        default=4,
        help="Minimum combat-unit count before the bot auto-attacks.",
    )
    add_supervisor_args(live_bot_turn_parser)
    live_bot_loop_parser = subparsers.add_parser(
        "live-bot-loop",
        help="Run several simple bot turns in sequence against the live match.",
    )
    live_bot_loop_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    live_bot_loop_parser.add_argument(
        "--turns",
        type=int,
        default=10,
        help="Maximum number of bot turns to run.",
    )
    live_bot_loop_parser.add_argument(
        "--gather-resource",
        choices=["tree", "fruit", "stone", "metal"],
        default="tree",
        help="Preferred resource for idle workers.",
    )
    live_bot_loop_parser.add_argument(
        "--max-workers",
        type=int,
        default=3,
        help="Maximum number of idle workers to task in one turn.",
    )
    live_bot_loop_parser.add_argument(
        "--train-template",
        default="units/spart/infantry_spearman_b",
        help="Unit template to queue when training is warranted.",
    )
    live_bot_loop_parser.add_argument(
        "--desired-combat",
        type=int,
        default=6,
        help="Desired combat-unit count before the bot stops auto-training.",
    )
    live_bot_loop_parser.add_argument(
        "--attack-threshold",
        type=int,
        default=4,
        help="Minimum combat-unit count before the bot auto-attacks.",
    )
    live_bot_loop_parser.add_argument(
        "--stop-when-enemy-gone",
        action="store_true",
        help="Stop early once no visible enemy units remain.",
    )
    live_bot_loop_parser.add_argument(
        "--stop-when-idle",
        action="store_true",
        help="Stop early if a turn produces no actions.",
    )
    live_bot_loop_parser.add_argument(
        "--supervisor-every",
        type=int,
        default=1,
        help="Only run the configured supervisor every N turns. Deterministic execution still runs every turn.",
    )
    live_bot_loop_parser.add_argument(
        "--idle-advance-steps",
        type=int,
        default=0,
        help="After a turn with no actions, advance the simulation this many extra empty steps.",
    )
    live_bot_loop_parser.add_argument(
        "--log-jsonl",
        help="Optional path to append one JSON log record per bot turn.",
    )
    add_supervisor_args(live_bot_loop_parser)

    subparsers.add_parser("sample-scenario", help="Print the built-in sample Arcadia scenario path.")

    smoke_parser = subparsers.add_parser(
        "smoke",
        help="Wait for a live RL server, reset a scenario, and run a small action probe.",
    )
    smoke_parser.add_argument(
        "--scenario",
        default=str(sample_scenario_path()),
        help="Path to a scenario JSON file. Defaults to the bundled Arcadia sample.",
    )
    smoke_parser.add_argument("--player-id", type=int, default=1, help="Viewed/controlled player ID.")
    smoke_parser.add_argument(
        "--wait-seconds",
        type=float,
        default=15.0,
        help="How long to wait for the RL server to accept connections.",
    )

    return parser.parse_args()


def sample_scenario_path():
    return Path(__file__).resolve().parent.parent / "samples" / "arcadia.json"


def add_action_subparsers(parser):
    action_subparsers = parser.add_subparsers(dest="action_type", required=True)

    walk_parser = action_subparsers.add_parser("walk", help="Order units to walk to a point.")
    walk_parser.add_argument("--unit", type=int, action="append", required=True, help="Unit entity ID.")
    walk_parser.add_argument("--x", type=float, required=True, help="Target X position.")
    walk_parser.add_argument("--z", type=float, required=True, help="Target Z position.")

    attack_parser = action_subparsers.add_parser("attack", help="Order units to attack a target.")
    attack_parser.add_argument("--unit", type=int, action="append", required=True, help="Unit entity ID.")
    attack_parser.add_argument("--target", type=int, required=True, help="Target entity ID.")

    gather_parser = action_subparsers.add_parser("gather", help="Order units to gather from a target.")
    gather_parser.add_argument("--unit", type=int, action="append", required=True, help="Unit entity ID.")
    gather_parser.add_argument("--target", type=int, required=True, help="Target entity ID.")

    construct_parser = action_subparsers.add_parser("construct", help="Order units to construct a template.")
    construct_parser.add_argument("--unit", type=int, action="append", required=True, help="Builder entity ID.")
    construct_parser.add_argument("--template", required=True, help="Template name to construct.")
    construct_parser.add_argument("--x", type=float, required=True, help="Target X position.")
    construct_parser.add_argument("--z", type=float, required=True, help="Target Z position.")

    train_parser = action_subparsers.add_parser("train", help="Order structures to train a unit template.")
    train_parser.add_argument("--entity", type=int, action="append", required=True, help="Trainer entity ID.")
    train_parser.add_argument("--template", required=True, help="Template name to train.")
    train_parser.add_argument("--count", type=int, default=1, help="Number of units to train.")

    chat_parser = action_subparsers.add_parser("chat", help="Send an AI chat message.")
    chat_parser.add_argument("--message", required=True, help="Chat message.")


def add_supervisor_args(parser):
    parser.add_argument(
        "--supervisor",
        choices=["none", "heuristic", "opencode", "api", "omlx"],
        default="none",
        help="High-level strategy supervisor to use above the deterministic brain.",
    )
    parser.add_argument(
        "--supervisor-model",
        default="openai/gpt-5.4-mini-fast",
        help="Model to use when the selected supervisor needs a frontier model.",
    )
    parser.add_argument(
        "--supervisor-api-url",
        default=os.environ.get("ZERO_AD_SUPERVISOR_API_URL", "http://127.0.0.1:11434/api/generate"),
        help="API endpoint to use when --supervisor=api.",
    )
    parser.add_argument(
        "--supervisor-api-format",
        choices=["auto", "openai", "ollama-chat", "ollama-generate"],
        default=os.environ.get("ZERO_AD_SUPERVISOR_API_FORMAT", "auto"),
        help="Protocol to use when --supervisor=api.",
    )
    parser.add_argument(
        "--supervisor-api-token",
        default=os.environ.get("ZERO_AD_SUPERVISOR_API_TOKEN"),
        help="Optional bearer token for --supervisor=api.",
    )
    parser.add_argument(
        "--supervisor-omlx-url",
        default=os.environ.get("ZERO_AD_OMLX_CHAT_URL", DEFAULT_OMLX_CHAT_URL),
        help="OpenAI-compatible oMLX chat-completions endpoint to use when --supervisor=omlx.",
    )
    parser.add_argument(
        "--supervisor-omlx-token",
        default=os.environ.get("ZERO_AD_OMLX_API_KEY"),
        help="Optional API key for --supervisor=omlx. Falls back to --supervisor-api-token if omitted.",
    )


def create_supervisor(args):
    if args.supervisor == "none":
        return NullSupervisor()
    if args.supervisor == "heuristic":
        return ValidatingSupervisor(HeuristicPacketSupervisor())
    if args.supervisor == "opencode":
        return ValidatingSupervisor(OpenCodeDirectiveSupervisor(model=args.supervisor_model))
    if args.supervisor == "api":
        return ValidatingSupervisor(
            ApiDirectiveSupervisor(
                url=args.supervisor_api_url,
                model=args.supervisor_model,
                api_format=args.supervisor_api_format,
                token=args.supervisor_api_token,
            )
        )
    if args.supervisor == "omlx":
        return ValidatingSupervisor(
            ApiDirectiveSupervisor(
                url=getattr(args, "supervisor_omlx_url", None) or DEFAULT_OMLX_CHAT_URL,
                model=args.supervisor_model,
                api_format="openai",
                token=getattr(args, "supervisor_omlx_token", None) or args.supervisor_api_token,
            )
        )
    raise SystemExit(f"Unsupported supervisor: {args.supervisor}")


def load_scenario(path_str):
    return Path(path_str).read_text(encoding="utf-8")


def print_json(data, pretty=False):
    if pretty:
        print(json.dumps(data, indent=2, sort_keys=True))
    else:
        print(json.dumps(data, separators=(",", ":"), sort_keys=True))


def state_summary(state, player_id):
    entities = list(state.data["entities"].values())
    own_units = [entity for entity in entities if entity.get("owner") == player_id]
    by_owner = Counter(entity.get("owner") for entity in entities)
    own_templates = Counter(entity.get("template") for entity in own_units)

    top_templates = [
        {"template": template, "count": count}
        for template, count in own_templates.most_common(12)
    ]

    return {
        "mapSize": state.data.get("mapSize"),
        "entityCount": len(entities),
        "owners": dict(sorted(by_owner.items(), key=lambda item: item[0])),
        "player": {
            "id": player_id,
            "entityCount": len(own_units),
            "topTemplates": top_templates,
        },
        "events": {name: len(values) for name, values in state.data.get("events", {}).items() if values},
    }


def entity_summary(entity):
    summary = {
        "id": entity.get("id"),
        "owner": entity.get("owner"),
        "template": entity.get("template"),
    }

    if "position" in entity:
        summary["position"] = entity["position"]
    if "hitpoints" in entity:
        summary["hitpoints"] = entity["hitpoints"]
    if "unitAIState" in entity:
        summary["unitAIState"] = entity["unitAIState"]
    if "unitAIOrderData" in entity:
        summary["orderCount"] = len(entity["unitAIOrderData"])
    if "trainingQueue" in entity:
        summary["trainingQueueLength"] = len(entity["trainingQueue"])

    return summary


def entity_position(entity):
    return entity.data.get("position")


def distance_between_positions(left, right):
    return math.sqrt(sum((b - a) ** 2 for a, b in zip(left, right)))


def distance_between_entities(left, right):
    left_position = entity_position(left)
    right_position = entity_position(right)
    if not left_position or not right_position:
        return None
    return distance_between_positions(left_position, right_position)


def center_position(entities):
    positions = [entity_position(entity) for entity in entities if entity_position(entity)]
    if not positions:
        return None
    dimensions = len(positions[0])
    return [
        sum(position[index] for position in positions) / len(positions)
        for index in range(dimensions)
    ]


def closest_entity_to_position(entities, position):
    if not position:
        return None
    positioned = [entity for entity in entities if entity_position(entity)]
    if not positioned:
        return None
    return min(positioned, key=lambda entity: distance_between_positions(entity_position(entity), position))


def order_count(entity):
    return len(entity.data.get("unitAIOrderData", []))


def is_worker(unit):
    template = unit.type()
    return "female_citizen" in template or "support" in template


def is_combat_unit(unit):
    template = unit.type()
    return "unit" in template and not is_worker(unit)


def is_structure(unit):
    return "structures/" in unit.type()


def select_friendly_workers(state, player_id, include_busy=False):
    workers = [unit for unit in state.units(owner=player_id, type="unit") if is_worker(unit)]
    if not include_busy:
        workers = [unit for unit in workers if order_count(unit) == 0]
    return workers


def select_friendly_combat_units(state, player_id):
    return [unit for unit in state.units(owner=player_id, type="unit") if is_combat_unit(unit)]


def select_enemy_units(state, player_id, enemy_owner=None):
    enemy_units = [unit for unit in state.units(type="unit") if unit.owner() not in (0, player_id)]
    if enemy_owner is not None:
        enemy_units = [unit for unit in enemy_units if unit.owner() == enemy_owner]
    return enemy_units


def preferred_attack_target(enemy_units, focus_position):
    combat_units = [unit for unit in enemy_units if is_combat_unit(unit)]
    worker_units = [unit for unit in enemy_units if is_worker(unit)]

    for candidate_group in (combat_units, worker_units, enemy_units):
        target = closest_entity_to_position(candidate_group, focus_position)
        if target is not None:
            return target
    return None


def resource_type_matches(entity, resource):
    template = entity.type()
    resource_patterns = {
        "tree": ("tree",),
        "fruit": ("fruit", "berry"),
        "stone": ("stone",),
        "metal": ("metal", "ore"),
    }
    return any(pattern in template for pattern in resource_patterns[resource])


def select_resources(state, resource):
    return [unit for unit in state.units(owner=0) if resource_type_matches(unit, resource)]


def trainer_candidates(state, player_id):
    structures = [unit for unit in state.units(owner=player_id) if is_structure(unit)]
    return [unit for unit in structures if "trainingQueue" in unit.data]


def idle_trainer_candidates(state, player_id):
    return [unit for unit in trainer_candidates(state, player_id) if len(unit.data.get("trainingQueue", [])) == 0]


def live_overview(state, player_id):
    world = observe_world(state, player_id)
    overview = overview_from_world(world)
    overview["enemy"]["owners"] = dict(sorted(Counter(unit.owner() for unit in world.enemy_units).items()))
    return overview


def entity_from_id(state, entity_id):
    entity = state.unit(entity_id)
    if entity is None:
        raise SystemExit(f"Entity {entity_id} was not found in the current scenario state.")
    return entity


def build_action(action_args, state):
    if action_args.action_type == "walk":
        units = [entity_from_id(state, unit_id) for unit_id in action_args.unit]
        return actions.walk(units, action_args.x, action_args.z)
    if action_args.action_type == "attack":
        units = [entity_from_id(state, unit_id) for unit_id in action_args.unit]
        target = entity_from_id(state, action_args.target)
        return actions.attack(units, target)
    if action_args.action_type == "gather":
        units = [entity_from_id(state, unit_id) for unit_id in action_args.unit]
        target = entity_from_id(state, action_args.target)
        return actions.gather(units, target)
    if action_args.action_type == "construct":
        units = [entity_from_id(state, unit_id) for unit_id in action_args.unit]
        return actions.construct(units, action_args.template, action_args.x, action_args.z)
    if action_args.action_type == "train":
        entities = [entity_from_id(state, entity_id) for entity_id in action_args.entity]
        return actions.train(entities, action_args.template, action_args.count)
    if action_args.action_type == "chat":
        return actions.chat(action_args.message)
    raise SystemExit(f"Unsupported action type: {action_args.action_type}")


def emit_state(state, player_id, summary, full, pretty):
    if full:
        print_json(state.data, pretty=pretty)
        return
    if summary:
        print_json(state_summary(state, player_id), pretty=pretty)
        return
    print_json(state.data, pretty=pretty)


def wait_for_server(url, wait_seconds):
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    deadline = time.time() + wait_seconds
    last_error = None

    while time.time() < deadline:
        try:
            with socket.create_connection((host, port), timeout=1.0):
                return
        except OSError as err:
            last_error = err
            time.sleep(0.25)

    message = f"Timed out waiting for RL server at {host}:{port} after {wait_seconds:.1f}s."
    if last_error:
        message += f" Last error: {last_error}"
    raise SystemExit(message)


def run_smoke(game, scenario, player_id):
    state = game.reset(scenario, player_id=player_id)
    own_infantry = state.units(owner=player_id, type="infantry")
    enemy_units = state.units(type="unit")
    enemy_units = [unit for unit in enemy_units if unit.owner() not in (0, player_id)]

    probe = {
        "initial": state_summary(state, player_id),
        "sampleEntities": [entity_summary(unit.data) for unit in own_infantry[:5]],
        "steps": [],
    }

    state = game.step([actions.chat("zero-ad-agent smoke test connected")])
    probe["steps"].append({
        "action": "chat",
        "summary": state_summary(state, player_id),
    })

    state = game.step([actions.reveal_map()])
    probe["steps"].append({
        "action": "reveal-map",
        "summary": state_summary(state, player_id),
    })

    if own_infantry and enemy_units:
        selected = own_infantry[: min(5, len(own_infantry))]
        target = enemy_units[0]
        state = game.step([actions.attack(selected, target)])
        probe["steps"].append({
            "action": "attack",
            "target": target.id(),
            "units": [unit.id() for unit in selected],
            "summary": state_summary(state, player_id),
        })
    else:
        probe["steps"].append({
            "action": "attack-skipped",
            "reason": "No matching friendly infantry or enemy unit was found in the scenario state.",
        })

    return probe


def fetch_live_state(game):
    return game.step([])


def run_live_auto_attack(game, player_id, max_units=8, enemy_owner=None):
    state = fetch_live_state(game)
    combat_units = select_friendly_combat_units(state, player_id)
    selected = combat_units[:max_units]
    if not selected:
        raise SystemExit("No friendly combat units are available for auto-attack.")

    focus_position = center_position(selected)
    enemy_units = select_enemy_units(state, player_id, enemy_owner=enemy_owner)
    target = preferred_attack_target(enemy_units, focus_position)
    if target is None:
        raise SystemExit("No visible enemy unit was found for auto-attack.")

    result_state = game.step([actions.attack(selected, target)])
    return {
        "selectedUnits": [entity_summary(unit.data) for unit in selected],
        "target": entity_summary(target.data),
        "distanceToTarget": distance_between_positions(focus_position, entity_position(target)),
        "summary": state_summary(result_state, player_id),
    }


def run_live_auto_gather(game, player_id, resource, max_workers=3, include_busy=False):
    state = fetch_live_state(game)
    workers = select_friendly_workers(state, player_id, include_busy=include_busy)
    selected = workers[:max_workers]
    if not selected:
        raise SystemExit("No matching friendly workers are available for auto-gather.")

    focus_position = center_position(selected)
    resources = select_resources(state, resource)
    target = closest_entity_to_position(resources, focus_position)
    if target is None:
        raise SystemExit(f"No visible {resource} resource was found for auto-gather.")

    result_state = game.step([actions.gather(selected, target)])
    return {
        "resource": resource,
        "selectedWorkers": [entity_summary(unit.data) for unit in selected],
        "target": entity_summary(target.data),
        "distanceToTarget": distance_between_positions(focus_position, entity_position(target)),
        "summary": state_summary(result_state, player_id),
    }


def run_live_auto_train(game, player_id, template, count, max_trainers):
    state = fetch_live_state(game)
    trainers = trainer_candidates(state, player_id)[:max_trainers]
    if not trainers:
        raise SystemExit("No trainer structures are available for auto-train.")

    result_state = game.step([actions.train(trainers, template, count)])
    return {
        "trainers": [entity_summary(unit.data) for unit in trainers],
        "template": template,
        "countPerTrainer": count,
        "summary": state_summary(result_state, player_id),
    }


def bot_turn_plan(
    state,
    player_id,
    gather_resource,
    max_workers,
    train_template,
    desired_combat,
    attack_threshold,
):
    decisions = []
    action_list = []

    workers = select_friendly_workers(state, player_id, include_busy=False)
    selected_workers = workers[:max_workers]
    if selected_workers:
        worker_center = center_position(selected_workers)
        gather_target = closest_entity_to_position(select_resources(state, gather_resource), worker_center)
        if gather_target is not None:
            action_list.append(actions.gather(selected_workers, gather_target))
            decisions.append({
                "type": "gather",
                "resource": gather_resource,
                "units": [unit.id() for unit in selected_workers],
                "target": entity_summary(gather_target.data),
            })

    combat_units = select_friendly_combat_units(state, player_id)
    if len(combat_units) < desired_combat:
        trainers = idle_trainer_candidates(state, player_id)[:1]
        if trainers:
            action_list.append(actions.train(trainers, train_template, 1))
            decisions.append({
                "type": "train",
                "template": train_template,
                "trainers": [unit.id() for unit in trainers],
            })

    idle_combat_units = [unit for unit in combat_units if order_count(unit) == 0]
    if len(combat_units) >= attack_threshold and idle_combat_units:
        selected_combat = idle_combat_units[:8]
        army_center = center_position(selected_combat)
        enemy_units = select_enemy_units(state, player_id)
        attack_target = preferred_attack_target(enemy_units, army_center)
        if attack_target is not None:
            action_list.append(actions.attack(selected_combat, attack_target))
            decisions.append({
                "type": "attack",
                "units": [unit.id() for unit in selected_combat],
                "target": entity_summary(attack_target.data),
            })

    return action_list, decisions


def run_live_bot_turn(
    game,
    player_id,
    gather_resource,
    max_workers,
    train_template,
    desired_combat,
    attack_threshold,
    supervisor=None,
):
    state = fetch_live_state(game)
    brain = BotBrain(
        player_id,
        config=BrainConfig(
            gather_resource=gather_resource,
            max_workers=max_workers,
            train_template=train_template,
            desired_combat=desired_combat,
            attack_threshold=attack_threshold,
        ),
        supervisor=supervisor,
    )
    decision = brain.plan(state)

    if not decision.actions:
        return {
            "decisions": [],
            "goal": decision.goal,
            "memory": decision.memory,
            "overview": decision.overview,
            "control": decision.control,
            "plannerPacket": decision.planner_packet,
            "supervisor": decision.supervisor,
            "reason": decision.reason,
            "summary": state_summary(state, player_id),
        }

    result_state = game.step(decision.actions)
    return {
        "decisions": decision.decisions,
        "goal": decision.goal,
        "memory": decision.memory,
        "overview": decision.overview,
        "control": decision.control,
        "plannerPacket": decision.planner_packet,
        "supervisor": decision.supervisor,
        "summary": state_summary(result_state, player_id),
    }


def run_live_bot_loop(
    game,
    player_id,
    turns,
    gather_resource,
    max_workers,
    train_template,
    desired_combat,
    attack_threshold,
    stop_when_enemy_gone=False,
    stop_when_idle=False,
    supervisor=None,
    supervisor_every=1,
    idle_advance_steps=0,
    log_jsonl=None,
):
    turn_results = []
    final_state = None
    supervisor_every = max(1, supervisor_every)
    idle_advance_steps = max(0, idle_advance_steps)
    brain = BotBrain(
        player_id,
        config=BrainConfig(
            gather_resource=gather_resource,
            max_workers=max_workers,
            train_template=train_template,
            desired_combat=desired_combat,
            attack_threshold=attack_threshold,
        ),
        supervisor=supervisor,
    )
    configured_supervisor = supervisor or NullSupervisor()
    log_path = Path(log_jsonl).expanduser() if log_jsonl else None
    if log_path is not None:
        log_path.parent.mkdir(parents=True, exist_ok=True)

    for turn_index in range(1, turns + 1):
        state = fetch_live_state(game)
        supervisor_reviewed = configured_supervisor.name != "none" and ((turn_index - 1) % supervisor_every == 0)
        brain.supervisor = configured_supervisor if supervisor_reviewed else NullSupervisor()
        decision = brain.plan(state)
        supervisor_result = dict(decision.supervisor)
        if configured_supervisor.name != "none":
            supervisor_result["configuredName"] = configured_supervisor.name
            supervisor_result["reviewed"] = supervisor_reviewed
            if not supervisor_reviewed:
                supervisor_result["name"] = configured_supervisor.name
                supervisor_result["skippedReason"] = f"cadence:{supervisor_every}"

        if decision.actions:
            final_state = game.step(decision.actions)
        else:
            final_state = state
            for _ in range(idle_advance_steps):
                final_state = game.step([])

        enemy_units_remaining = len(select_enemy_units(final_state, player_id))
        turn_result = {
            "turn": turn_index,
            "decisionCount": len(decision.decisions),
            "decisions": decision.decisions,
            "goal": decision.goal,
            "memory": decision.memory,
            "control": decision.control,
            "plannerPacket": decision.planner_packet,
            "supervisor": supervisor_result,
            "idleAdvanceStepsApplied": idle_advance_steps if not decision.actions else 0,
            "enemyUnitsRemaining": enemy_units_remaining,
            "summary": state_summary(final_state, player_id),
        }
        turn_results.append(turn_result)
        if log_path is not None:
            with log_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(turn_result, sort_keys=True))
                handle.write("\n")

        if stop_when_enemy_gone and enemy_units_remaining == 0:
            return {
                "completedTurns": turn_index,
                "stoppedReason": "enemy-gone",
                "turns": turn_results,
                "supervisorEvery": supervisor_every,
                "logPath": str(log_path) if log_path is not None else None,
                "finalOverview": live_overview(final_state, player_id),
            }
        if stop_when_idle and not decision.actions:
            return {
                "completedTurns": turn_index,
                "stoppedReason": "idle-turn",
                "turns": turn_results,
                "supervisorEvery": supervisor_every,
                "logPath": str(log_path) if log_path is not None else None,
                "finalOverview": live_overview(final_state, player_id),
            }

    return {
        "completedTurns": turns,
        "stoppedReason": "max-turns",
        "turns": turn_results,
        "supervisorEvery": supervisor_every,
        "logPath": str(log_path) if log_path is not None else None,
        "finalOverview": live_overview(final_state, player_id) if final_state is not None else None,
    }


def list_entities(state, owner=None, type_contains=None, limit=25):
    entities = list(state.data["entities"].values())
    if owner is not None:
        entities = [entity for entity in entities if entity.get("owner") == owner]
    if type_contains:
        entities = [
            entity
            for entity in entities
            if type_contains in entity.get("template", "")
        ]

    entities.sort(key=lambda entity: (entity.get("owner", -1), entity.get("template", ""), entity.get("id", 0)))
    return [entity_summary(entity) for entity in entities[:limit]]


def main():
    args = parse_args()

    if args.command == "sample-scenario":
        print(sample_scenario_path())
        return

    game = ZeroAD(args.url)

    if args.command == "reset":
        scenario = load_scenario(args.scenario)
        state = game.reset(scenario, save_replay=args.save_replay, player_id=args.player_id)
        emit_state(state, args.player_id, summary=args.summary, full=False, pretty=args.pretty)
        return

    if args.command == "state":
        scenario = load_scenario(args.scenario)
        state = game.reset(scenario, player_id=args.player_id)
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "live-state":
        state = fetch_live_state(game)
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "step":
        scenario = load_scenario(args.scenario)
        game.reset(scenario, player_id=args.player_id)
        raw_actions = [json.loads(action_json) for action_json in args.action_json]
        state = game.step(raw_actions)
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "live-step":
        raw_actions = [json.loads(action_json) for action_json in args.action_json]
        state = game.step(raw_actions)
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "entities":
        scenario = load_scenario(args.scenario)
        state = game.reset(scenario, player_id=args.player_id)
        print_json(
            {
                "count": len(
                    list_entities(
                        state,
                        owner=args.owner,
                        type_contains=args.type_contains,
                        limit=10**9,
                    )
                ),
                "entities": list_entities(
                    state,
                    owner=args.owner,
                    type_contains=args.type_contains,
                    limit=args.limit,
                ),
            },
            pretty=args.pretty,
        )
        return

    if args.command == "live-entities":
        state = fetch_live_state(game)
        print_json(
            {
                "count": len(
                    list_entities(
                        state,
                        owner=args.owner,
                        type_contains=args.type_contains,
                        limit=10**9,
                    )
                ),
                "entities": list_entities(
                    state,
                    owner=args.owner,
                    type_contains=args.type_contains,
                    limit=args.limit,
                ),
            },
            pretty=args.pretty,
        )
        return

    if args.command == "live-overview":
        state = fetch_live_state(game)
        print_json(live_overview(state, args.player_id), pretty=args.pretty)
        return

    if args.command == "smoke":
        wait_for_server(args.url, args.wait_seconds)
        scenario = load_scenario(args.scenario)
        print_json(run_smoke(game, scenario, args.player_id), pretty=True)
        return

    if args.command == "action":
        scenario = load_scenario(args.scenario)
        state = game.reset(scenario, player_id=args.player_id)
        action = build_action(args, state)
        state = game.step([action])
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "live-action":
        state = fetch_live_state(game)
        action = build_action(args, state)
        state = game.step([action])
        emit_state(state, args.player_id, summary=not args.full, full=args.full, pretty=args.pretty)
        return

    if args.command == "live-auto-attack":
        print_json(
            run_live_auto_attack(
                game,
                args.player_id,
                max_units=args.max_units,
                enemy_owner=args.enemy_owner,
            ),
            pretty=args.pretty,
        )
        return

    if args.command == "live-auto-gather":
        print_json(
            run_live_auto_gather(
                game,
                args.player_id,
                resource=args.resource,
                max_workers=args.max_workers,
                include_busy=args.include_busy,
            ),
            pretty=args.pretty,
        )
        return

    if args.command == "live-auto-train":
        print_json(
            run_live_auto_train(
                game,
                args.player_id,
                template=args.template,
                count=args.count,
                max_trainers=args.max_trainers,
            ),
            pretty=args.pretty,
        )
        return

    if args.command == "live-bot-turn":
        supervisor = create_supervisor(args)
        print_json(
            run_live_bot_turn(
                game,
                args.player_id,
                gather_resource=args.gather_resource,
                max_workers=args.max_workers,
                train_template=args.train_template,
                desired_combat=args.desired_combat,
                attack_threshold=args.attack_threshold,
                supervisor=supervisor,
            ),
            pretty=args.pretty,
        )
        return

    if args.command == "live-bot-loop":
        supervisor = create_supervisor(args)
        print_json(
            run_live_bot_loop(
                game,
                args.player_id,
                turns=args.turns,
                gather_resource=args.gather_resource,
                max_workers=args.max_workers,
                train_template=args.train_template,
                desired_combat=args.desired_combat,
                attack_threshold=args.attack_threshold,
                stop_when_enemy_gone=args.stop_when_enemy_gone,
                stop_when_idle=args.stop_when_idle,
                supervisor=supervisor,
                supervisor_every=args.supervisor_every,
                idle_advance_steps=args.idle_advance_steps,
                log_jsonl=args.log_jsonl,
            ),
            pretty=args.pretty,
        )
        return

    raise SystemExit(f"Unhandled command: {args.command}")


if __name__ == "__main__":
    main()
