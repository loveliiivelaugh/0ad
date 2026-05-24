import json
import socket
import threading

from zero_ad.brain import BotBrain, BrainConfig
from zero_ad.cli import (
    bot_turn_plan,
    center_position,
    closest_entity_to_position,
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

    def type(self):
        return self.data["template"]

    def owner(self):
        return self.data["owner"]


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
    server.bind(("127.0.0.1", 0))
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
    assert [decision["type"] for decision in result["decisions"]] == ["gather", "train", "attack"]
    assert result["control"]["attackIntent"]["enabled"] is True
    assert result["plannerPacket"]["currentMode"] == "attack"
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

    assert decision.goal["current_mode"] == "attack"
    assert decision.memory["turn_index"] == 1
    assert len(decision.decisions) == 3
    assert decision.overview["player"]["workers"] == 1
    assert decision.control["squads"][0]["role"] == "attack"
    assert decision.planner_packet["economyTargets"]["wood"] >= 3
    assert "low-level actions must stay deterministic" in decision.planner_packet["hardConstraints"]
