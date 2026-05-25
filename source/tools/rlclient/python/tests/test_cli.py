import json
import socket
import threading
from types import SimpleNamespace

from zero_ad.brain import BotBrain, BrainConfig
from zero_ad.supervisor import (
    ApiDirectiveSupervisor,
    HeuristicPacketSupervisor,
    OpenCodeDirectiveSupervisor,
    StaticDirectiveSupervisor,
    StrategyDirective,
    ValidatingSupervisor,
    build_strategy_messages,
    build_opencode_planner_prompt,
    parse_strategy_directive,
    sanitize_directive,
    validate_directive,
)
from zero_ad.cli import (
    bot_turn_plan,
    center_position,
    closest_entity_to_position,
    create_supervisor,
    fetch_live_state,
    is_combat_unit,
    is_worker,
    live_overview,
    list_entities,
    preferred_attack_target,
    resource_type_matches,
    run_live_bot_loop,
    run_live_bot_turn,
    state_summary,
    wait_for_server,
)


class DummyState:
    def __init__(self, data):
        self.data = data

    def units(self, owner=None, type=None):
        entities = list(self.data["entities"].values())
        result = []
        for entity in entities:
            if owner is not None and entity.get("owner") != owner:
                continue
            if type is not None and type not in entity.get("template", ""):
                continue
            result.append(DummyEntity(entity))
        return result


class DummyEntity:
    def __init__(self, data):
        self.data = data

    def id(self):
        return self.data["id"]

    def type(self):
        return self.data["template"]

    def owner(self):
        return self.data["owner"]

    def position(self):
        return self.data.get("position")


def test_state_summary_counts_entities_and_templates():
    state = DummyState({
        "mapSize": 256,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b"},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b"},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre"},
            "4": {"id": 4, "owner": 2, "template": "units/athen/infantry_slinger_b"},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree"},
        },
        "events": {
            "Attacked": [{"source": 4, "target": 1}],
            "Create": [],
        },
    })

    summary = state_summary(state, 1)

    assert summary["mapSize"] == 256
    assert summary["entityCount"] == 5
    assert summary["owners"] == {0: 1, 1: 3, 2: 1}
    assert summary["player"]["entityCount"] == 3
    assert summary["player"]["topTemplates"][0] == {
        "template": "units/spart/infantry_spearman_b",
        "count": 2,
    }
    assert summary["events"] == {"Attacked": 1}


def test_state_summary_is_json_serializable():
    state = DummyState({
        "mapSize": 128,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/female_citizen"},
        },
        "events": {},
    })

    json.dumps(state_summary(state, 1))


def test_list_entities_filters_and_limits():
    state = DummyState({
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/female_citizen", "position": [10, 20]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "hitpoints": 100},
            "3": {"id": 3, "owner": 2, "template": "units/athen/infantry_slinger_b"},
        },
    })

    entities = list_entities(state, owner=1, type_contains="units/spart", limit=1)

    assert len(entities) == 1
    assert entities[0]["owner"] == 1
    assert "units/spart" in entities[0]["template"]


def test_wait_for_server_detects_open_port():
    server = socket.socket()
    try:
        server.bind(("127.0.0.1", 0))
    except PermissionError:
        server.close()
        return
    server.listen(1)
    port = server.getsockname()[1]

    accepted = []

    def accept_once():
        conn, _ = server.accept()
        accepted.append(True)
        conn.close()
        server.close()

    thread = threading.Thread(target=accept_once, daemon=True)
    thread.start()

    wait_for_server(f"http://127.0.0.1:{port}", 1.0)
    thread.join(timeout=1.0)

    assert accepted


class DummyGame:
    def __init__(self, state):
        self.state = state
        self.calls = []

    def step(self, actions=None):
        self.calls.append(actions)
        return self.state


class CountingSupervisor:
    name = "counting"

    def __init__(self):
        self.calls = 0

    def review(self, planner_packet, goal_snapshot, memory_snapshot):
        self.calls += 1
        return None


def test_fetch_live_state_uses_noop_step():
    state = DummyState({"mapSize": 128, "entities": {}, "events": {}})
    game = DummyGame(state)

    result = fetch_live_state(game)

    assert result is state
    assert game.calls == [[]]


def test_center_position_and_closest_entity():
    entities = [
        DummyEntity({"id": 1, "owner": 1, "template": "units/a", "position": [0, 0]}),
        DummyEntity({"id": 2, "owner": 1, "template": "units/b", "position": [2, 2]}),
    ]

    assert center_position(entities) == [1.0, 1.0]
    closest = closest_entity_to_position(entities, [1.6, 1.6])
    assert closest.data["id"] == 2


def test_role_helpers_and_resource_matchers():
    worker = DummyEntity({"id": 1, "owner": 1, "template": "units/spart/support_female_citizen"})
    soldier = DummyEntity({"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b"})
    tree = DummyEntity({"id": 3, "owner": 0, "template": "gaia/tree/carob"})
    berry = DummyEntity({"id": 4, "owner": 0, "template": "gaia/fruit/berry_01"})

    assert is_worker(worker)
    assert not is_worker(soldier)
    assert is_combat_unit(soldier)
    assert not is_combat_unit(worker)
    assert resource_type_matches(tree, "tree")
    assert resource_type_matches(berry, "fruit")


def test_live_overview_summarizes_roles():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": []},
            "4": {"id": 4, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [4, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [0, 4]},
        },
        "events": {},
    })

    overview = live_overview(state, 1)

    assert overview["player"]["workers"] == 1
    assert overview["player"]["combatUnits"] == 1
    assert overview["enemy"]["totalUnits"] == 1
    assert overview["nearestEnemy"]["id"] == 4
    assert overview["nearestTree"]["id"] == 5
    assert overview["resources"]["treeNodes"] == 1


def test_preferred_attack_target_prioritizes_combat():
    worker = DummyEntity({"id": 1, "owner": 2, "template": "units/gaul/support_female_citizen", "position": [1, 0]})
    soldier = DummyEntity({"id": 2, "owner": 2, "template": "units/gaul/infantry_swordsman_b", "position": [3, 0]})

    target = preferred_attack_target([worker, soldier], [0, 0])

    assert target.data["id"] == 2


def test_live_bot_turn_combines_gather_train_and_attack():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "7": {"id": 7, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": []},
            "8": {"id": 8, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    game = DummyGame(state)

    result = run_live_bot_turn(
        game,
        player_id=1,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=6,
        attack_threshold=4,
    )

    assert len(result["decisions"]) == 3
    assert [decision["type"] for decision in result["decisions"]] == ["retreat-workers", "train", "defend"]
    assert result["control"]["attackIntent"]["enabled"] is True
    assert result["plannerPacket"]["currentMode"] == "stabilize"
    assert len(game.calls) == 2
    assert len(game.calls[-1]) == 3


def test_bot_turn_plan_can_be_idle():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": [{"id": 99}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/house", "position": [10, 10]},
        },
        "events": {},
    })

    actions, decisions = bot_turn_plan(
        state,
        player_id=1,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=1,
        attack_threshold=5,
    )

    assert actions == []
    assert decisions == []


def test_bot_turn_plan_skips_busy_combat_and_queued_trainers():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": [{"target": 8}]},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": [{"target": 8}]},
            "5": {"id": 5, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": [{"target": 8}]},
            "6": {"id": 6, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": [{"id": 99}]},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "8": {"id": 8, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })

    actions, decisions = bot_turn_plan(
        state,
        player_id=1,
        gather_resource="tree",
        max_workers=1,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=6,
        attack_threshold=4,
    )

    assert len(actions) == 1
    assert [decision["type"] for decision in decisions] == ["gather"]


def test_live_bot_loop_stops_on_idle_turn():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": [{"id": 99}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/house", "position": [10, 10]},
        },
        "events": {},
    })
    game = DummyGame(state)

    result = run_live_bot_loop(
        game,
        player_id=1,
        turns=5,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=1,
        attack_threshold=5,
        stop_when_idle=True,
    )

    assert result["completedTurns"] == 1
    assert result["stoppedReason"] == "idle-turn"
    assert len(game.calls) == 1


def test_live_bot_loop_only_reviews_supervisor_on_cadence():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": [{"id": 99}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/house", "position": [10, 10]},
        },
        "events": {},
    })
    game = DummyGame(state)
    supervisor = CountingSupervisor()

    result = run_live_bot_loop(
        game,
        player_id=1,
        turns=4,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=1,
        attack_threshold=5,
        supervisor=supervisor,
        supervisor_every=2,
    )

    assert supervisor.calls == 2
    assert result["supervisorEvery"] == 2
    assert [turn["supervisor"]["reviewed"] for turn in result["turns"]] == [True, False, True, False]
    assert result["turns"][1]["supervisor"]["skippedReason"] == "cadence:2"


def test_live_bot_loop_advances_idle_steps_between_turns():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": [{"id": 99}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/house", "position": [10, 10]},
        },
        "events": {},
    })
    game = DummyGame(state)

    result = run_live_bot_loop(
        game,
        player_id=1,
        turns=1,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=1,
        attack_threshold=5,
        idle_advance_steps=3,
    )

    assert len(game.calls) == 4
    assert game.calls == [[], [], [], []]
    assert result["turns"][0]["idleAdvanceStepsApplied"] == 3


def test_live_bot_loop_writes_jsonl_trace(tmp_path):
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": [{"target": 8}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [1, 1], "trainingQueue": [{"id": 99}]},
        },
        "events": {},
    })
    game = DummyGame(state)
    log_path = tmp_path / "bot-loop.jsonl"

    result = run_live_bot_loop(
        game,
        player_id=1,
        turns=2,
        gather_resource="tree",
        max_workers=2,
        train_template="units/spart/infantry_spearman_b",
        desired_combat=1,
        attack_threshold=5,
        log_jsonl=str(log_path),
    )

    lines = log_path.read_text(encoding="utf-8").strip().splitlines()

    assert result["logPath"] == str(log_path)
    assert len(lines) == 2
    first = json.loads(lines[0])
    assert first["turn"] == 1
    assert "summary" in first


def test_bot_brain_tracks_goal_and_memory():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": []},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "8": {"id": 8, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=6, attack_threshold=4))

    decision = brain.plan(state)

    assert decision.goal["current_mode"] == "stabilize"
    assert decision.memory["turn_index"] == 1
    assert len(decision.decisions) == 3
    assert decision.overview["player"]["workers"] == 1
    assert decision.control["squads"][0]["role"] == "defend"
    assert decision.planner_packet["economyTargets"]["wood"] >= 3
    assert "low-level actions must stay deterministic" in decision.planner_packet["hardConstraints"]
    assert decision.supervisor["applied"] is False


def test_bot_brain_constructs_house_before_gathering_with_spare_workers():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [4, 4], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert [item["type"] for item in decision.decisions] == ["construct", "gather"]
    assert decision.decisions[0]["template"] == "structures/spart/house"
    assert decision.memory["last_construct_template"] == "structures/spart/house"
    assert decision.planner_packet["structureSummary"]["desiredHouses"] == 1


def test_bot_brain_does_not_reissue_same_house_construct_immediately():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [4, 4], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(state)
    second = brain.plan(state)

    assert [item["type"] for item in first.decisions] == ["construct", "gather"]
    assert [item["type"] for item in second.decisions] == ["gather"]


def test_house_foundation_counts_as_existing_structure_target():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [4, 4], "trainingQueue": []},
            "5": {"id": 5, "owner": 1, "template": "foundation|structures/spart/house", "position": [32, 4]},
            "6": {"id": 6, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert [item["type"] for item in decision.decisions] == ["gather"]
    assert decision.planner_packet["structureSummary"]["houses"] == 1


def test_bot_brain_builds_storehouse_first_when_missing():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert decision.decisions[0]["type"] == "construct"
    assert decision.decisions[0]["template"] == "structures/spart/storehouse"
    assert decision.planner_packet["structureSummary"]["desiredStorehouses"] == 1


def test_bot_brain_repurposes_busy_worker_for_missing_storehouse():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": [{"target": 9}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert decision.decisions[0]["type"] == "construct"
    assert decision.decisions[0]["template"] == "structures/spart/storehouse"
    assert len(decision.decisions[0]["units"]) == 1


def test_pending_build_intent_suppresses_duplicate_storehouse_attempt():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": [{"target": 9}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(state)
    second = brain.plan(state)

    assert first.decisions[0]["template"] == "structures/spart/storehouse"
    assert [item["type"] for item in second.decisions] == ["construct"]
    assert second.decisions[0]["template"] == "structures/spart/house"
    assert second.planner_packet["structureSummary"]["pendingStorehouses"] == 1


def test_pending_house_cap_prevents_duplicate_house_spam_when_foundations_are_missing():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": [{"target": 9}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(state)
    second = brain.plan(state)
    third = brain.plan(state)
    fourth = brain.plan(state)

    assert first.decisions[0]["template"] == "structures/spart/storehouse"
    assert second.decisions[0]["template"] == "structures/spart/house"
    assert third.decisions[0]["template"] == "structures/spart/barracks"
    assert all(
        decision.get("template") != "structures/spart/house"
        for decision in fourth.decisions
        if decision["type"] == "construct"
    )
    assert fourth.planner_packet["structureSummary"]["pendingHouses"] == 1
    assert fourth.planner_packet["structureSummary"]["pendingHouseCap"] == 1


def test_pending_build_is_cleared_when_builders_abandon_site():
    opening_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": [{"target": 9}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    abandoned_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 9000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [80, 80], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [82, 80], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [84, 80], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(opening_state)
    second = brain.plan(opening_state)
    third = brain.plan(opening_state)
    fourth = brain.plan(abandoned_state)
    fifth = brain.plan(abandoned_state)
    sixth = brain.plan(abandoned_state)

    assert first.decisions[0]["template"] == "structures/spart/storehouse"
    assert second.decisions[0]["template"] == "structures/spart/house"
    assert third.decisions[0]["template"] == "structures/spart/barracks"
    assert fourth.planner_packet["structureSummary"]["pendingStorehouses"] == 0
    assert fourth.decisions[0]["template"] == "structures/spart/storehouse"
    assert fifth.planner_packet["structureSummary"]["pendingHouses"] == 0
    assert sixth.planner_packet["structureSummary"]["pendingBarracks"] == 0


def test_observed_foundation_replaces_pending_build_intent():
    opening_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": [{"target": 9}]},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [2, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    foundation_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 9000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [80, 80], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [82, 80], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [84, 80], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
            "6": {"id": 6, "owner": 1, "template": "foundation|structures/spart/storehouse", "position": [48, 48]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [8, 8]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(opening_state)
    second = brain.plan(opening_state)
    third = brain.plan(opening_state)
    fourth = brain.plan(foundation_state)

    assert first.decisions[0]["template"] == "structures/spart/storehouse"
    assert fourth.planner_packet["structureSummary"]["storehouses"] == 1
    assert fourth.planner_packet["structureSummary"]["pendingStorehouses"] == 0
    assert all(
        decision.get("template") != "structures/spart/storehouse"
        for decision in fourth.decisions
        if decision["type"] == "construct"
    )


def test_bot_brain_does_not_reissue_same_gather_order_immediately():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": [{"id": 1}]},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/house", "position": [20, 20]},
            "4": {"id": 4, "owner": 0, "template": "gaia/tree/carob", "position": [30, 30]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    first = brain.plan(state)
    second = brain.plan(state)

    assert [item["type"] for item in first.decisions] == ["gather"]
    assert second.decisions == []


def test_bot_brain_builds_barracks_after_house_and_storehouse_phase():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/house", "position": [20, 20]},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/storehouse", "position": [30, 30]},
            "6": {"id": 6, "owner": 0, "template": "gaia/tree/carob", "position": [40, 40]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(max_workers=2, desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert decision.decisions[0]["type"] == "construct"
    assert decision.decisions[0]["template"] == "structures/spart/barracks"
    assert decision.planner_packet["structureSummary"]["desiredBarracks"] == 1


def test_bot_brain_defends_nearby_workers_before_attacking_far_targets():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [5, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [6, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/civil_centre", "position": [4, 4], "trainingQueue": []},
            "5": {"id": 5, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [18, 3], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 2, "template": "units/athen/support_female_citizen", "position": [160, 160], "unitAIOrderData": []},
            "7": {"id": 7, "owner": 0, "template": "gaia/tree/carob", "position": [0, 8]},
            "8": {"id": 8, "owner": 1, "template": "structures/spart/storehouse", "position": [8, 8]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [1, 6]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    decision = brain.plan(state)

    assert [item["type"] for item in decision.decisions] == ["retreat-workers", "defend"]
    assert decision.decisions[1]["target"]["id"] == 5
    assert decision.control["attackIntent"]["rationale"] == "defend-base"
    assert decision.control["squads"][0]["role"] == "attack"


def test_bot_brain_splits_home_guard_and_main_force_when_threatened():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [5, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [6, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [80, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [84, 0], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 1, "template": "structures/spart/civil_centre", "position": [4, 4], "trainingQueue": [{"id": 99}]},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [18, 3], "unitAIOrderData": []},
            "8": {"id": 8, "owner": 2, "template": "units/athen/support_female_citizen", "position": [160, 160], "unitAIOrderData": []},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [1, 6]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    decision = brain.plan(state)

    assert [item["type"] for item in decision.decisions] == ["retreat-workers", "defend", "attack"]
    assert decision.decisions[1]["squad"] == "home-guard"
    assert decision.decisions[2]["squad"] == "main-force"
    assert decision.decisions[1]["target"]["id"] == 7
    assert decision.decisions[2]["target"]["id"] == 8
    assert len(decision.control["squads"]) == 2
    assert decision.control["squads"][0]["squad_id"] == "main-force"
    assert decision.control["squads"][1]["squad_id"] == "home-guard"
    assert len(decision.control["squads"][1]["unit_ids"]) == 2


def test_bot_brain_pulls_back_threatened_workers():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [6, 6], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "structures/spart/civil_centre", "position": [0, 0], "trainingQueue": []},
            "3": {"id": 3, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [12, 8], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "structures/spart/storehouse", "position": [15, 15]},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/house", "position": [20, 20]},
            "6": {"id": 6, "owner": 0, "template": "gaia/tree/carob", "position": [30, 30]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=0, attack_threshold=99))

    decision = brain.plan(state)

    assert decision.decisions[0]["type"] == "retreat-workers"
    assert decision.decisions[0]["units"] == [1]
    assert decision.decisions[0]["position"] == [0, 0]


def test_bot_brain_regroups_when_outnumbered_near_base():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [8, 8], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [10, 8], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [0, 0], "trainingQueue": []},
            "4": {"id": 4, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [18, 4], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 2, "template": "units/athen/infantry_spearman_b", "position": [20, 2], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_archer_b", "position": [22, 3], "unitAIOrderData": []},
            "7": {"id": 7, "owner": 1, "template": "structures/spart/storehouse", "position": [16, 16]},
            "8": {"id": 8, "owner": 1, "template": "structures/spart/house", "position": [24, 24]},
            "9": {"id": 9, "owner": 0, "template": "gaia/tree/carob", "position": [30, 30]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    decision = brain.plan(state)

    assert [item["type"] for item in decision.decisions] == ["regroup"]
    assert decision.control["squads"][0]["role"] == "regroup"
    assert decision.control["attackIntent"]["rationale"] == "regroup"


def test_bot_brain_does_not_reissue_same_attack_every_turn():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": [{"id": 99}]},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    first = brain.plan(state)
    second = brain.plan(state)

    assert [item["type"] for item in first.decisions] == ["defend", "attack"]
    assert second.decisions == []
    assert second.memory["last_attack_target_id"] == 6


def test_bot_brain_reissues_attack_when_target_changes():
    first_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": [{"id": 99}]},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    second_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": [{"id": 99}]},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_spearman_b", "position": [7, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    first = brain.plan(first_state)
    second = brain.plan(second_state)

    assert [item["type"] for item in first.decisions] == ["defend", "attack"]
    assert [item["type"] for item in second.decisions] == ["defend", "attack"]
    assert second.decisions[0]["target"]["id"] == 7


def test_bot_brain_forces_attack_refresh_when_commitment_stalls():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [6, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [0, 10], "trainingQueue": [{"id": 99}]},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [140, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    first = brain.plan(state)
    second = brain.plan(state)
    third = brain.plan(state)
    fourth = brain.plan(state)

    assert [item["type"] for item in first.decisions] == ["attack"]
    assert second.decisions == []
    assert third.decisions == []
    assert [item["type"] for item in fourth.decisions] == ["attack"]
    assert fourth.control["attackCommitment"]["status"] == "stalled"
    assert fourth.control["attackIntent"]["rationale"] == "attack-stalled"


def test_bot_brain_redirects_stalled_attack_to_closer_target():
    first_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [6, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [0, 10], "trainingQueue": [{"id": 99}]},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [140, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    stalled_state = DummyState({
        "mapSize": 256,
        "timeElapsed": 42,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [6, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [0, 10], "trainingQueue": [{"id": 99}]},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [140, 0], "unitAIOrderData": []},
            "7": {"id": 7, "owner": 2, "template": "units/athen/support_female_citizen", "position": [100, 0], "unitAIOrderData": []},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=2, attack_threshold=2))

    first = brain.plan(first_state)
    second = brain.plan(stalled_state)
    third = brain.plan(stalled_state)
    fourth = brain.plan(stalled_state)

    assert [item["type"] for item in first.decisions] == ["attack"]
    assert second.decisions == []
    assert third.decisions == []
    assert [item["type"] for item in fourth.decisions] == ["attack"]
    assert fourth.decisions[0]["target"]["id"] == 7


def test_bot_brain_prefers_civic_centre_for_training_when_available():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "structures/spart/civil_centre", "position": [10, 10], "trainingQueue": []},
            "2": {"id": 2, "owner": 1, "template": "structures/spart/barracks", "position": [20, 20], "trainingQueue": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": [{"target": 9}]},
            "4": {"id": 4, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(1, config=BrainConfig(desired_combat=3, attack_threshold=99))

    decision = brain.plan(state)

    train_decision = next(item for item in decision.decisions if item["type"] == "train")
    assert train_decision["trainers"] == [1]


def test_bot_brain_applies_supervisor_directive():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/cavalry_javelineer_b", "position": [3, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_archer_b", "position": [4, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "6": {"id": 6, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": []},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "8": {"id": 8, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    directive = StrategyDirective(
        source="test",
        recommended_mode="gather",
        gather_resource="stone",
        desired_combat_units=8,
        attack_threshold=5,
        priorities=["secure stone income", "prepare stronger army"],
        subgoals=["shift idle workers to stone", "delay attack until larger force"],
        rationale="midgame pivot",
    )
    brain = BotBrain(
        1,
        config=BrainConfig(),
        supervisor=StaticDirectiveSupervisor(directive),
    )

    decision = brain.plan(state)

    assert decision.supervisor["applied"] is True
    assert decision.goal["current_mode"] == "gather"
    assert decision.goal["economy_targets"]["stone"] >= 1
    assert decision.planner_packet["missionPhase"] == "midgame"
    assert decision.memory["last_supervisor_directive"]["source"] == "test"


def test_validate_directive_rejects_invalid_thresholds():
    directive = StrategyDirective(
        source="test",
        recommended_mode="attack",
        desired_combat_units=3,
        attack_threshold=5,
    )

    result = validate_directive(directive)

    assert result.accepted is False
    assert "attack_threshold cannot exceed desired_combat_units" in result.errors


def test_sanitize_directive_clamps_thresholds():
    directive = StrategyDirective(
        source="test",
        recommended_mode="attack",
        desired_combat_units=3,
        attack_threshold=5,
        priorities=[str(index) for index in range(10)],
        subgoals=[str(index) for index in range(10)],
    )

    sanitized = sanitize_directive(directive)

    assert sanitized is not None
    assert sanitized.attack_threshold == 3
    assert len(sanitized.priorities) == 8
    assert len(sanitized.subgoals) == 8


def test_sanitize_directive_coerces_numeric_strings():
    directive = StrategyDirective(
        source="test",
        desired_combat_units="6",
        attack_threshold="4",
    )

    sanitized = sanitize_directive(directive)

    assert sanitized.desired_combat_units == 6
    assert sanitized.attack_threshold == 4


def test_validating_supervisor_sanitizes_near_miss_directive():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": []},
            "4": {"id": 4, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 0, "template": "gaia/tree/carob", "position": [0, 5]},
        },
        "events": {},
    })
    bad_directive = StrategyDirective(
        source="bad-test",
        recommended_mode="attack",
        desired_combat_units=2,
        attack_threshold=5,
    )
    brain = BotBrain(
        1,
        config=BrainConfig(),
        supervisor=ValidatingSupervisor(StaticDirectiveSupervisor(bad_directive)),
    )

    decision = brain.plan(state)

    assert decision.supervisor["applied"] is True
    assert decision.supervisor["validation"]["accepted"] is True
    assert decision.supervisor["directive"]["attack_threshold"] == 2
    assert "supervisor-directive-rejected" not in decision.memory["recent_failures"]
    assert decision.memory["last_supervisor_directive"]["attack_threshold"] == 2


def test_heuristic_supervisor_emits_dynamic_directive():
    state = DummyState({
        "mapSize": 256,
        "timeElapsed": 7000,
        "entities": {
            "1": {"id": 1, "owner": 1, "template": "units/spart/support_female_citizen", "position": [0, 0], "unitAIOrderData": []},
            "2": {"id": 2, "owner": 1, "template": "units/spart/support_female_citizen", "position": [1, 0], "unitAIOrderData": []},
            "3": {"id": 3, "owner": 1, "template": "units/spart/infantry_spearman_b", "position": [2, 0], "unitAIOrderData": []},
            "4": {"id": 4, "owner": 1, "template": "units/spart/infantry_spearman_e", "position": [5, 0], "unitAIOrderData": []},
            "5": {"id": 5, "owner": 1, "template": "structures/spart/civil_centre", "position": [2, 2], "trainingQueue": []},
            "6": {"id": 6, "owner": 2, "template": "units/athen/infantry_slinger_b", "position": [10, 0], "unitAIOrderData": []},
            "7": {"id": 7, "owner": 2, "template": "units/athen/infantry_spearman_b", "position": [11, 0], "unitAIOrderData": []},
            "8": {"id": 8, "owner": 0, "template": "gaia/stone/rock_granite", "position": [0, 5]},
        },
        "events": {},
    })
    brain = BotBrain(
        1,
        config=BrainConfig(desired_combat=6, attack_threshold=4),
        supervisor=ValidatingSupervisor(HeuristicPacketSupervisor()),
    )

    decision = brain.plan(state)

    assert decision.supervisor["applied"] is True
    assert decision.supervisor["validation"]["accepted"] is True
    assert decision.memory["last_supervisor_directive"]["source"] == "heuristic-packet"


def test_parse_strategy_directive_handles_json():
    directive = parse_strategy_directive(
        '{"source":"opencode","recommended_mode":"train","gather_resource":null,"train_template":"units/spart/infantry_spearman_b","desired_combat_units":8,"attack_threshold":5,"priorities":["grow army"],"subgoals":["keep queue active"],"rationale":"pressure later"}'
    )

    assert directive is not None
    assert directive.source == "opencode"
    assert directive.recommended_mode == "train"
    assert directive.desired_combat_units == 8


def test_build_opencode_planner_prompt_includes_packets():
    planner_packet = {"currentMode": "attack", "playerSummary": {"idleWorkers": 1}}
    goal_snapshot = {"active_goal": "pressure enemy"}
    memory_snapshot = {"recent_decisions": [{"type": "attack"}]}

    prompt = build_opencode_planner_prompt(planner_packet, goal_snapshot, memory_snapshot)

    assert "deterministic 0 A.D. agent" in prompt
    assert '"currentMode": "attack"' in prompt
    assert '"active_goal": "pressure enemy"' in prompt


def test_build_strategy_messages_wrap_prompt():
    messages = build_strategy_messages(
        {"currentMode": "attack"},
        {"active_goal": "pressure enemy"},
        {"recent_decisions": [{"type": "attack"}]},
    )

    assert len(messages) == 2
    assert messages[0]["role"] == "system"
    assert "Return only valid JSON strategy directives" in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "Planner packet:" in messages[1]["content"]


def test_opencode_supervisor_uses_runner_output():
    raw = '{"source":"opencode","recommended_mode":"gather","gather_resource":"stone","desired_combat_units":8,"attack_threshold":5,"priorities":["secure stone"],"subgoals":["assign idle workers"],"rationale":"midgame materials"}'
    supervisor = OpenCodeDirectiveSupervisor(
        model="openai/gpt-5.4-mini-fast",
        runner=lambda prompt: raw,
    )

    directive = supervisor.review(
        {"currentMode": "attack"},
        {"active_goal": "pressure enemy"},
        {"recent_decisions": []},
    )

    assert directive is not None
    assert directive.source == "opencode"
    assert directive.gather_resource == "stone"


def test_parse_strategy_directive_handles_openai_envelope():
    directive = parse_strategy_directive(
        json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"source":"api","recommended_mode":"attack","attack_threshold":5,"desired_combat_units":7,"priorities":["pressure"],"subgoals":["move out"],"rationale":"window"}'
                        }
                    }
                ]
            }
        )
    )

    assert directive is not None
    assert directive.source == "api"
    assert directive.recommended_mode == "attack"
    assert directive.attack_threshold == 5


def test_parse_strategy_directive_handles_ollama_generate_envelope():
    directive = parse_strategy_directive(
        json.dumps(
            {
                "response": '{"source":"api","recommended_mode":"gather","gather_resource":"metal","desired_combat_units":8,"attack_threshold":5,"priorities":["secure metal"],"subgoals":["shift workers"],"rationale":"materials"}'
            }
        )
    )

    assert directive is not None
    assert directive.source == "api"
    assert directive.gather_resource == "metal"


def test_api_supervisor_uses_ollama_generate_payload():
    seen = {}

    def runner(payload):
        seen["payload"] = payload
        return json.dumps(
            {
                "response": '{"source":"api","recommended_mode":"gather","gather_resource":"stone","desired_combat_units":8,"attack_threshold":5,"priorities":["secure stone"],"subgoals":["assign idle workers"],"rationale":"midgame materials"}'
            }
        )

    supervisor = ApiDirectiveSupervisor(
        url="http://127.0.0.1:11434/api/generate",
        model="gemma3:4b",
        runner=runner,
    )

    directive = supervisor.review(
        {"currentMode": "attack"},
        {"active_goal": "pressure enemy"},
        {"recent_decisions": []},
    )

    assert seen["payload"]["model"] == "gemma3:4b"
    assert seen["payload"]["stream"] is False
    assert seen["payload"]["format"] == "json"
    assert "prompt" in seen["payload"]
    assert directive is not None
    assert directive.source == "api:ollama-generate:gemma3:4b"
    assert directive.gather_resource == "stone"


def test_api_supervisor_uses_openai_chat_payload():
    seen = {}

    def runner(payload):
        seen["payload"] = payload
        return json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": '{"source":"api","recommended_mode":"train","train_template":"units/spart/infantry_spearman_b","desired_combat_units":8,"attack_threshold":5,"priorities":["build army"],"subgoals":["keep queue active"],"rationale":"stabilize first"}'
                        }
                    }
                ]
            }
        )

    supervisor = ApiDirectiveSupervisor(
        url="http://m4.local:11434/v1/chat/completions",
        model="gemma3:4b",
        api_format="openai",
        runner=runner,
    )

    directive = supervisor.review(
        {"currentMode": "gather"},
        {"active_goal": "stabilize"},
        {"recent_decisions": []},
    )

    assert seen["payload"]["model"] == "gemma3:4b"
    assert seen["payload"]["temperature"] == 0
    assert len(seen["payload"]["messages"]) == 2
    assert directive is not None
    assert directive.source == "api:openai:gemma3:4b"
    assert directive.recommended_mode == "train"


def test_create_supervisor_variants():
    args = SimpleNamespace(
        supervisor_model="openai/gpt-5.4-mini-fast",
        supervisor_api_url="http://127.0.0.1:11434/api/generate",
        supervisor_api_format="auto",
        supervisor_api_token=None,
        supervisor_omlx_url="http://127.0.0.1:8000/v1/chat/completions",
        supervisor_omlx_token=None,
    )
    none_supervisor = create_supervisor(SimpleNamespace(supervisor="none", **args.__dict__))
    heuristic_supervisor = create_supervisor(SimpleNamespace(supervisor="heuristic", **args.__dict__))
    opencode_supervisor = create_supervisor(SimpleNamespace(supervisor="opencode", **args.__dict__))
    api_supervisor = create_supervisor(SimpleNamespace(supervisor="api", **args.__dict__))
    omlx_supervisor = create_supervisor(SimpleNamespace(supervisor="omlx", **args.__dict__))

    assert none_supervisor.name == "none"
    assert heuristic_supervisor.name.startswith("validated:heuristic-packet")
    assert opencode_supervisor.name.startswith("validated:opencode:openai/gpt-5.4-mini-fast")
    assert api_supervisor.name.startswith("validated:api:ollama-generate:openai/gpt-5.4-mini-fast")
    assert omlx_supervisor.name.startswith("validated:api:openai:openai/gpt-5.4-mini-fast")
