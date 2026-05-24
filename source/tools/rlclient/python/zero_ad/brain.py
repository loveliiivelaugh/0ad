from __future__ import annotations

from dataclasses import dataclass

from . import actions
from .memory import AttackIntent, BrainMemory, GoalState, SquadAssignment
from .world_state import (
    center_position,
    closest_entity_to_position,
    entity_summary,
    observe_world,
    overview_from_world,
    preferred_attack_target,
)


@dataclass
class BrainConfig:
    gather_resource: str = "tree"
    max_workers: int = 3
    train_template: str = "units/spart/infantry_spearman_b"
    desired_combat: int = 6
    attack_threshold: int = 4


@dataclass
class BrainDecision:
    actions: list
    decisions: list[dict]
    goal: dict
    memory: dict
    overview: dict
    control: dict
    planner_packet: dict
    reason: str | None = None


class BotBrain:
    def __init__(self, player_id, config=None, goal=None, memory=None):
        self.player_id = player_id
        self.config = config or BrainConfig()
        self.goal = goal or GoalState()
        self.memory = memory or BrainMemory()

    def observe(self, state):
        return observe_world(state, self.player_id)

    def _refresh_targets(self, world):
        if world.time_elapsed is None or world.time_elapsed < 6000:
            self.goal.economy_targets.wood = max(self.config.max_workers, 3)
            self.goal.economy_targets.food = 1
            self.goal.economy_targets.stone = 0
            self.goal.economy_targets.metal = 0
        else:
            self.goal.economy_targets.wood = 2
            self.goal.economy_targets.food = 1
            self.goal.economy_targets.stone = 1
            self.goal.economy_targets.metal = 1

        self.goal.military_targets.train_template = self.config.train_template
        self.goal.military_targets.desired_combat_units = self.config.desired_combat
        self.goal.military_targets.attack_threshold = self.config.attack_threshold

    def _refresh_goal(self, world):
        self._refresh_targets(world)
        subgoals = []
        if world.idle_workers:
            subgoals.append(f"assign idle workers to {self.config.gather_resource}")
        if len(world.combat_units) < self.config.desired_combat:
            subgoals.append(f"train toward {self.config.desired_combat} combat units")
        if len(world.combat_units) >= self.config.attack_threshold and world.enemy_units:
            subgoals.append("pressure visible enemy forces")

        if len(world.combat_units) >= self.config.attack_threshold:
            mode = "attack"
        elif world.idle_workers:
            mode = "gather"
        elif len(world.combat_units) < self.config.desired_combat:
            mode = "train"
        else:
            mode = "stabilize"

        self.goal.current_mode = mode
        self.goal.mission_phase = "opening" if world.time_elapsed is None or world.time_elapsed < 6000 else "midgame"
        self.goal.subgoals = subgoals
        self.memory.last_mode = mode

    def _refresh_control_state(self, world, decisions):
        target_id = None
        target_template = None
        status = "idle"
        for decision in decisions:
            if decision["type"] == "attack":
                target_id = decision["target"]["id"]
                target_template = decision["target"]["template"]
                status = "engaging"
                break
        if target_id is None and self.memory.last_attack_target_id is not None:
            target_id = self.memory.last_attack_target_id
            status = "pursuing"

        main_force = SquadAssignment(
            squad_id="main-force",
            role="attack" if len(world.combat_units) >= self.config.attack_threshold else "defend",
            unit_ids=[unit.id() for unit in world.combat_units],
            target_id=target_id,
            status=status if world.combat_units else "empty",
        )
        self.memory.squads = [main_force]
        self.memory.attack_intent = AttackIntent(
            enabled=len(world.combat_units) >= self.config.attack_threshold,
            squad_id=main_force.squad_id if world.combat_units else None,
            target_id=target_id,
            target_template=target_template,
            rationale="combat-threshold-met" if len(world.combat_units) >= self.config.attack_threshold else "build-up-force",
        )

    def _planner_packet(self, world):
        return {
            "trigger": "regular-turn",
            "playerId": self.player_id,
            "missionPhase": self.goal.mission_phase,
            "currentMode": self.goal.current_mode,
            "activeGoal": self.goal.active_goal,
            "subgoals": list(self.goal.subgoals),
            "priorities": list(self.goal.priorities),
            "economyTargets": self.goal.economy_targets.__dict__.copy(),
            "militaryTargets": self.goal.military_targets.__dict__.copy(),
            "recentFailures": list(self.memory.recent_failures[-4:]),
            "recentDecisions": list(self.memory.recent_decisions[-4:]),
            "enemySummary": {
                "totalUnits": len(world.enemy_units),
                "combatUnits": len(world.enemy_combat_units),
                "workerUnits": len(world.enemy_workers),
            },
            "playerSummary": {
                "workers": len(world.workers),
                "idleWorkers": len(world.idle_workers),
                "combatUnits": len(world.combat_units),
                "idleCombatUnits": len(world.idle_combat_units),
                "idleTrainers": len(world.idle_trainers),
            },
            "allowedModes": ["gather", "train", "attack", "stabilize"],
            "hardConstraints": [
                "low-level actions must stay deterministic",
                "prefer idle units before reissuing active orders",
                "do not bypass trainer queue safety",
            ],
        }

    def _control_snapshot(self):
        return {
            "squads": [squad.__dict__.copy() for squad in self.memory.squads],
            "attackIntent": self.memory.attack_intent.__dict__.copy(),
        }

    def plan(self, state):
        world = self.observe(state)
        self.memory.turn_index += 1
        self._refresh_goal(world)

        action_list = []
        decisions = []

        selected_workers = world.idle_workers[: self.config.max_workers]
        if selected_workers:
            worker_center = center_position(selected_workers)
            gather_target = closest_entity_to_position(world.resource_nodes[self.config.gather_resource], worker_center)
            if gather_target is not None:
                action_list.append(actions.gather(selected_workers, gather_target))
                self.memory.last_gather_target_id = gather_target.id()
                decisions.append({
                    "type": "gather",
                    "resource": self.config.gather_resource,
                    "units": [unit.id() for unit in selected_workers],
                    "target": entity_summary(gather_target.data),
                })

        if len(world.combat_units) < self.config.desired_combat:
            trainers = world.idle_trainers[:1]
            if trainers:
                action_list.append(actions.train(trainers, self.config.train_template, 1))
                self.memory.last_train_template = self.config.train_template
                decisions.append({
                    "type": "train",
                    "template": self.config.train_template,
                    "trainers": [unit.id() for unit in trainers],
                })

        if len(world.combat_units) >= self.config.attack_threshold and world.idle_combat_units:
            selected_combat = world.idle_combat_units[:8]
            army_center = center_position(selected_combat)
            attack_target = preferred_attack_target(world.enemy_units, army_center)
            if attack_target is not None:
                action_list.append(actions.attack(selected_combat, attack_target))
                self.memory.last_attack_target_id = attack_target.id()
                decisions.append({
                    "type": "attack",
                    "units": [unit.id() for unit in selected_combat],
                    "target": entity_summary(attack_target.data),
                })

        self._refresh_control_state(world, decisions)
        self.memory.remember_decisions(decisions)
        self.memory.remember_planner_note(
            f"turn {self.memory.turn_index}: mode={self.goal.current_mode} decisions={len(decisions)}"
        )

        reason = None
        if not action_list:
            reason = "No gather, train, or attack action was warranted from the current live state."

        return BrainDecision(
            actions=action_list,
            decisions=decisions,
            goal=self.goal.snapshot(),
            memory=self.memory.snapshot(),
            overview=overview_from_world(world),
            control=self._control_snapshot(),
            planner_packet=self._planner_packet(world),
            reason=reason,
        )
