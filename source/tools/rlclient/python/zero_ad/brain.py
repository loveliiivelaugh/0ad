from __future__ import annotations

from dataclasses import dataclass
import math

from . import actions
from .memory import AttackIntent, BrainMemory, GoalState, SquadAssignment
from .supervisor import NullSupervisor, ValidatingSupervisor
from .world_state import (
    center_position,
    closest_entity_to_position,
    entity_summary,
    observe_world,
    order_count,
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
    max_builders: int = 2
    defense_radius: int = 90
    worker_retreat_radius: int = 42
    regroup_health_threshold: float = 0.65
    gather_order_cooldown_turns: int = 2
    construct_order_cooldown_turns: int = 6
    pending_build_expiry_turns: int = 12
    attack_order_cooldown_turns: int = 3
    max_pending_house_builds: int = 1
    max_pending_storehouse_builds: int = 1
    max_pending_barracks_builds: int = 1
    pending_build_grace_turns: int = 2
    pending_build_position_tolerance: int = 24
    attack_progress_tolerance: int = 6
    attack_stale_turns: int = 2
    home_guard_size: int = 2
    min_main_force_size: int = 2


@dataclass
class BrainDecision:
    actions: list
    decisions: list[dict]
    goal: dict
    memory: dict
    overview: dict
    control: dict
    planner_packet: dict
    supervisor: dict
    reason: str | None = None


class BotBrain:
    def __init__(self, player_id, config=None, goal=None, memory=None, supervisor=None):
        self.player_id = player_id
        self.config = config or BrainConfig()
        self.goal = goal or GoalState()
        self.memory = memory or BrainMemory()
        self.supervisor = supervisor or NullSupervisor()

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
        if self._should_build_barracks(world):
            subgoals.append("place a barracks to expand military production")
        if self._should_build_storehouse(world):
            subgoals.append("place a storehouse near the active resource line")
        if self._should_build_house(world):
            subgoals.append("place another house near the civic centre")
        if self._defensive_target(world) is not None:
            subgoals.append("defend nearby workers and structures")
        if world.idle_workers:
            subgoals.append(f"assign idle workers to {self.config.gather_resource}")
        if len(world.combat_units) < self.config.desired_combat:
            subgoals.append(f"train toward {self.config.desired_combat} combat units")
        if len(world.combat_units) >= self.config.attack_threshold and world.enemy_units:
            subgoals.append("pressure visible enemy forces")

        if self._should_regroup(world):
            mode = "stabilize"
        elif self._defensive_target(world) is not None and world.combat_units:
            mode = "stabilize"
        elif len(world.combat_units) >= self.config.attack_threshold:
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

    def _desired_house_count(self, world):
        target_units = len(world.own_units) + len(world.own_structures)
        return max(1, math.ceil(max(target_units, 1) / 8))

    def _civic_centre_position(self, world):
        if not world.civic_centres:
            return None
        return world.civic_centres[0].position()

    def _health_ratio(self, unit):
        hitpoints = unit.data.get("hitpoints")
        max_hitpoints = unit.data.get("maxHitpoints")
        if not hitpoints or not max_hitpoints:
            return 1.0
        return hitpoints / max_hitpoints

    def _desired_storehouse_count(self, world):
        return 1 if len(world.workers) >= 3 else 0

    def _desired_barracks_count(self, world):
        return 1 if world.time_elapsed is not None and world.time_elapsed >= 5000 else 0

    def _near_position(self, entity, position, radius):
        entity_position = entity.position()
        if not entity_position or not position:
            return False
        return math.dist(entity_position, position) <= radius

    def _observed_structure_near_position(self, world, template, position):
        if not template or not position:
            return False
        tolerance = self.config.pending_build_position_tolerance
        observed = [
            unit
            for unit in world.houses + world.storehouses + world.barracks
            if unit.type() in {template, f"foundation|{template}"}
        ]
        return any(self._near_position(unit, position, tolerance) for unit in observed)

    def _pending_build_is_active(self, world, build):
        template = build.get("template")
        position = build.get("position")
        started_turn = build.get("started_turn", self.memory.turn_index)
        unit_ids = set(build.get("unit_ids", []))

        if self._observed_structure_near_position(world, template, position):
            return True

        if (self.memory.turn_index - started_turn) <= self.config.pending_build_grace_turns:
            return True

        builders = [unit for unit in world.workers if unit.id() in unit_ids]
        if not builders:
            return False

        tolerance = self.config.pending_build_position_tolerance
        if any(self._near_position(builder, position, tolerance) for builder in builders):
            return True

        active_builders = [builder for builder in builders if order_count(builder) > 0]
        if not active_builders:
            return False

        return any(self._near_position(builder, position, tolerance * 2) for builder in active_builders)

    def _prune_pending_builds(self, world):
        self.memory.pending_builds = [
            build
            for build in self.memory.pending_builds
            if (
                build.get("expires_turn", -1) >= self.memory.turn_index
                and self._pending_build_is_active(world, build)
            )
        ]

    def _pending_build_count(self, template):
        return sum(1 for build in self.memory.pending_builds if build.get("template") == template)

    def _effective_structure_count(self, observed_count, template):
        return observed_count + self._pending_build_count(template)

    def _pending_build_cap(self, template):
        if not template:
            return 0
        if "house" in template:
            return self.config.max_pending_house_builds
        if "storehouse" in template:
            return self.config.max_pending_storehouse_builds
        if "barracks" in template:
            return self.config.max_pending_barracks_builds
        return 1

    def _can_queue_pending_build(self, template, desired_count):
        if not template:
            return False
        pending_count = self._pending_build_count(template)
        pending_cap = min(max(desired_count, 0), self._pending_build_cap(template))
        return pending_count < pending_cap

    def _resource_focus_nodes(self, world):
        resource = self.config.gather_resource
        nodes = list(world.resource_nodes.get(resource, []))
        if nodes:
            return nodes
        for fallback in ("tree", "fruit", "stone", "metal"):
            nodes = list(world.resource_nodes.get(fallback, []))
            if nodes:
                return nodes
        return []

    def _should_build_storehouse(self, world):
        if not world.storehouse_template or not world.civic_centres or not world.workers:
            return False
        if world.time_elapsed is None or world.time_elapsed < 6000:
            return False
        desired_count = self._desired_storehouse_count(world)
        if self._effective_structure_count(len(world.storehouses), world.storehouse_template) >= desired_count:
            return False
        if not self._can_queue_pending_build(world.storehouse_template, desired_count):
            return False
        if self._has_recent_construct_order(world.storehouse_template):
            return False
        return bool(self._resource_focus_nodes(world))

    def _should_build_barracks(self, world):
        if not world.barracks_template or not world.civic_centres or not world.workers:
            return False
        desired_count = self._desired_barracks_count(world)
        if self._effective_structure_count(len(world.barracks), world.barracks_template) >= desired_count:
            return False
        if not self._can_queue_pending_build(world.barracks_template, desired_count):
            return False
        if self._effective_structure_count(len(world.houses), world.house_template) < 1:
            return False
        if self._has_recent_construct_order(world.barracks_template):
            return False
        return True

    def _next_barracks_position(self, world):
        if not world.civic_centres:
            return None
        civic_centre_position = world.civic_centres[0].position()
        if not civic_centre_position:
            return None
        offsets = [
            (40, 18),
            (-40, 18),
            (40, -18),
            (-40, -18),
        ]
        index = self._effective_structure_count(len(world.barracks), world.barracks_template) % len(offsets)
        offset_x, offset_z = offsets[index]
        return [civic_centre_position[0] + offset_x, civic_centre_position[1] + offset_z]

    def _next_storehouse_position(self, world):
        resource_nodes = self._resource_focus_nodes(world)
        if not resource_nodes or not world.civic_centres:
            return None
        civic_centre_position = world.civic_centres[0].position()
        focus_node = closest_entity_to_position(resource_nodes, civic_centre_position)
        if focus_node is None:
            return None
        resource_position = focus_node.position()
        if not resource_position:
            return None
        return [resource_position[0] + 8, resource_position[1] + 8]

    def _should_build_house(self, world):
        if not world.house_template or not world.civic_centres or not world.workers:
            return False
        desired_count = self._desired_house_count(world)
        if not self._can_queue_pending_build(world.house_template, desired_count):
            return False
        if self._has_recent_construct_order(world.house_template):
            return False
        return self._effective_structure_count(len(world.houses), world.house_template) < desired_count

    def _threatening_enemy_units(self, world):
        focus_points = []
        civic_centre_position = self._civic_centre_position(world)
        if civic_centre_position:
            focus_points.append(civic_centre_position)
        for worker in world.workers[:6]:
            position = worker.position()
            if position:
                focus_points.append(position)
        if not focus_points:
            return []

        threatened = []
        for enemy in world.enemy_units:
            enemy_position = enemy.position()
            if not enemy_position:
                continue
            if any(
                math.dist(enemy_position, focus_point) <= self.config.defense_radius
                for focus_point in focus_points
            ):
                threatened.append(enemy)
        return threatened

    def _defensive_target(self, world):
        threatened = self._threatening_enemy_units(world)
        if not threatened:
            return None
        return preferred_attack_target(
            threatened,
            self._civic_centre_position(world) or center_position(world.workers),
        )

    def _offense_enemy_units(self, world):
        threatened_ids = {enemy.id() for enemy in self._threatening_enemy_units(world)}
        offensive_targets = [enemy for enemy in world.enemy_units if enemy.id() not in threatened_ids]
        return offensive_targets or list(world.enemy_units)

    def _threatened_workers(self, world):
        threatened = []
        enemy_combat = list(world.enemy_combat_units) or list(world.enemy_units)
        for worker in world.workers:
            worker_position = worker.position()
            if not worker_position:
                continue
            nearby_enemy = closest_entity_to_position(enemy_combat, worker_position)
            if nearby_enemy is None or not nearby_enemy.position():
                continue
            if math.dist(worker_position, nearby_enemy.position()) <= self.config.worker_retreat_radius:
                threatened.append(worker)
        return threatened

    def _should_regroup(self, world):
        threatening_enemies = self._threatening_enemy_units(world)
        if not threatening_enemies or not world.combat_units:
            return False
        average_health = sum(self._health_ratio(unit) for unit in world.combat_units) / len(world.combat_units)
        return len(threatening_enemies) > len(world.combat_units) or average_health < self.config.regroup_health_threshold

    def _regroup_position(self, world):
        return self._civic_centre_position(world) or center_position(world.own_units)

    def _combat_units_by_home_distance(self, world):
        home_position = self._civic_centre_position(world) or center_position(world.own_units) or [0, 0]
        return sorted(
            world.combat_units,
            key=lambda unit: math.dist(unit.position() or home_position, home_position),
        )

    def _split_combat_squads(self, world):
        if not world.combat_units:
            return ([], [])
        defensive_target = self._defensive_target(world)
        if defensive_target is None or len(world.combat_units) <= self.config.min_main_force_size:
            return (list(world.combat_units), [])

        home_sorted = self._combat_units_by_home_distance(world)
        max_home_guard = max(0, len(home_sorted) - self.config.min_main_force_size)
        home_guard_size = min(self.config.home_guard_size, max_home_guard)
        home_guard_units = home_sorted[:home_guard_size]
        home_guard_ids = {unit.id() for unit in home_guard_units}
        main_force_units = [unit for unit in world.combat_units if unit.id() not in home_guard_ids]
        return (main_force_units, home_guard_units)

    def _next_house_position(self, world):
        if not world.civic_centres:
            return None
        civic_centre_position = world.civic_centres[0].position()
        if not civic_centre_position:
            return None
        offsets = [
            (28, 0),
            (0, 28),
            (-28, 0),
            (0, -28),
            (24, 24),
            (-24, 24),
            (-24, -24),
            (24, -24),
        ]
        index = self._effective_structure_count(len(world.houses), world.house_template) % len(offsets)
        offset_x, offset_z = offsets[index]
        return [civic_centre_position[0] + offset_x, civic_centre_position[1] + offset_z]

    def _enemy_by_id(self, world, entity_id):
        if entity_id is None:
            return None
        for enemy in world.enemy_units:
            if enemy.id() == entity_id:
                return enemy
        return None

    def _army_center(self, world):
        return center_position(world.combat_units) or center_position(world.own_units)

    def _attack_target_distance(self, world, target):
        if target is None:
            return None
        army_center = self._army_center(world)
        target_position = target.position()
        if not army_center or not target_position:
            return None
        return math.dist(army_center, target_position)

    def _update_attack_commitment(self, world):
        commitment = self.memory.attack_commitment
        target = self._enemy_by_id(world, self.memory.last_attack_target_id)
        if target is None:
            self.memory.attack_commitment.target_id = None
            self.memory.attack_commitment.target_template = None
            self.memory.attack_commitment.last_distance = None
            self.memory.attack_commitment.stalled_turns = 0
            self.memory.attack_commitment.status = "idle"
            return

        current_distance = self._attack_target_distance(world, target)
        previous_distance = commitment.last_distance if commitment.target_id == target.id() else None
        stalled_turns = 0
        status = "tracking"
        if current_distance is None:
            status = "unknown"
        elif previous_distance is None:
            status = "acquiring"
        elif current_distance <= self.config.attack_progress_tolerance:
            status = "engaged"
        elif current_distance + self.config.attack_progress_tolerance < previous_distance:
            status = "advancing"
        else:
            stalled_turns = commitment.stalled_turns + 1
            status = "stalled" if stalled_turns >= self.config.attack_stale_turns else "holding"

        self.memory.attack_commitment.target_id = target.id()
        self.memory.attack_commitment.target_template = target.type()
        self.memory.attack_commitment.last_distance = current_distance
        self.memory.attack_commitment.stalled_turns = stalled_turns
        self.memory.attack_commitment.status = status

    def _attack_commitment_is_stale(self):
        return (
            self.memory.attack_commitment.target_id is not None
            and self.memory.attack_commitment.stalled_turns >= self.config.attack_stale_turns
        )

    def _select_attack_target(self, world, army_center, enemy_units=None):
        candidate_enemies = enemy_units if enemy_units is not None else world.enemy_units
        current_target = self._enemy_by_id(world, self.memory.last_attack_target_id)
        if current_target is None or current_target not in candidate_enemies:
            return preferred_attack_target(candidate_enemies, army_center)

        if not self._attack_commitment_is_stale():
            return current_target

        alternatives = [enemy for enemy in candidate_enemies if enemy.id() != current_target.id()]
        alternative_target = preferred_attack_target(alternatives, army_center)
        current_distance = self._attack_target_distance(world, current_target)
        alternative_distance = self._attack_target_distance(world, alternative_target) if alternative_target else None
        if (
            alternative_target is not None
            and current_distance is not None
            and alternative_distance is not None
            and alternative_distance + self.config.attack_progress_tolerance < current_distance
        ):
            return alternative_target
        return current_target

    def _refresh_control_state(self, world, decisions):
        main_force_units, home_guard_units = self._split_combat_squads(world)
        target_id = None
        target_template = None
        status = "idle"
        home_guard_target_id = None
        home_guard_status = "idle" if home_guard_units else "empty"
        for decision in decisions:
            if decision["type"] in {"attack", "defend"} and decision.get("squad") == "main-force":
                target_id = decision["target"]["id"]
                target_template = decision["target"]["template"]
                status = "engaging"
                break
        for decision in decisions:
            if decision["type"] == "defend" and decision.get("squad") == "home-guard":
                home_guard_target_id = decision["target"]["id"]
                home_guard_status = "engaging"
                break
        if target_id is None and self.memory.last_attack_target_id is not None:
            target_id = self.memory.last_attack_target_id
            status = "pursuing"
        commitment_status = self.memory.attack_commitment.status
        if commitment_status == "stalled":
            status = "stalled"

        main_force = SquadAssignment(
            squad_id="main-force",
            role=(
                "regroup"
                if self._should_regroup(world)
                else ("attack" if len(main_force_units) >= self.config.attack_threshold else "defend")
            ),
            unit_ids=[unit.id() for unit in main_force_units],
            target_id=target_id,
            status=status if main_force_units else "empty",
        )
        defensive_target = self._defensive_target(world)
        home_guard = SquadAssignment(
            squad_id="home-guard",
            role="defend" if home_guard_units else "reserve",
            unit_ids=[unit.id() for unit in home_guard_units],
            target_id=home_guard_target_id or (defensive_target.id() if defensive_target is not None and home_guard_units else None),
            status=home_guard_status,
        )
        self.memory.squads = [main_force, home_guard] if home_guard_units else [main_force]
        self.memory.attack_intent = AttackIntent(
            enabled=bool(main_force_units) and (len(main_force_units) >= self.config.attack_threshold or defensive_target is not None),
            squad_id=main_force.squad_id if main_force_units else None,
            target_id=target_id,
            target_template=target_template,
            rationale=(
                "regroup"
                if self._should_regroup(world)
                else (
                    "defend-base"
                    if defensive_target is not None
                    else (
                        "attack-stalled"
                        if commitment_status == "stalled"
                        else ("combat-threshold-met" if len(world.combat_units) >= self.config.attack_threshold else "build-up-force")
                    )
                )
            ),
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
            "structureSummary": {
                "civicCentres": len(world.civic_centres),
                "houses": len(world.houses),
                "pendingHouses": self._pending_build_count(world.house_template),
                "pendingHouseCap": self._pending_build_cap(world.house_template),
                "desiredHouses": self._desired_house_count(world),
                "houseTemplate": world.house_template,
                "storehouses": len(world.storehouses),
                "pendingStorehouses": self._pending_build_count(world.storehouse_template),
                "pendingStorehouseCap": self._pending_build_cap(world.storehouse_template),
                "desiredStorehouses": self._desired_storehouse_count(world),
                "storehouseTemplate": world.storehouse_template,
                "barracks": len(world.barracks),
                "pendingBarracks": self._pending_build_count(world.barracks_template),
                "pendingBarracksCap": self._pending_build_cap(world.barracks_template),
                "desiredBarracks": self._desired_barracks_count(world),
                "barracksTemplate": world.barracks_template,
            },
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
            "attackSummary": {
                "targetId": self.memory.attack_commitment.target_id,
                "targetTemplate": self.memory.attack_commitment.target_template,
                "lastDistance": self.memory.attack_commitment.last_distance,
                "stalledTurns": self.memory.attack_commitment.stalled_turns,
                "status": self.memory.attack_commitment.status,
            },
            "allowedModes": ["gather", "train", "attack", "stabilize"],
            "hardConstraints": [
                "low-level actions must stay deterministic",
                "prefer idle units before reissuing active orders",
                "do not bypass trainer queue safety",
            ],
        }

    def _pullback_workers(self, world, decisions, action_list):
        threatened_workers = self._threatened_workers(world)
        retreat_position = self._civic_centre_position(world)
        if not threatened_workers or retreat_position is None:
            return []

        action_list.append(actions.walk(threatened_workers, retreat_position[0], retreat_position[1]))
        decisions.append({
            "type": "retreat-workers",
            "units": [unit.id() for unit in threatened_workers],
            "position": retreat_position,
        })
        return threatened_workers

    def _regroup_army(self, world, decisions, action_list):
        regroup_position = self._regroup_position(world)
        if regroup_position is None or not world.idle_combat_units:
            return False

        regroup_units = world.idle_combat_units[:8]
        action_list.append(actions.walk(regroup_units, regroup_position[0], regroup_position[1]))
        decisions.append({
            "type": "regroup",
            "units": [unit.id() for unit in regroup_units],
            "position": regroup_position,
        })
        return True

    def _should_reissue_attack(self, unit_ids, target_id, defensive=False):
        if not unit_ids or target_id is None:
            return False
        if not defensive and self._attack_commitment_is_stale():
            return True
        if self.memory.last_attack_target_id != target_id:
            return True
        if self.memory.last_attack_unit_ids != unit_ids:
            return True
        if self.memory.last_attack_turn is None:
            return True
        return (self.memory.turn_index - self.memory.last_attack_turn) >= self.config.attack_order_cooldown_turns

    def _remember_attack_order(self, unit_ids, target_id):
        self.memory.last_attack_target_id = target_id
        self.memory.last_attack_turn = self.memory.turn_index
        self.memory.last_attack_unit_ids = list(unit_ids)

    def _should_reissue_defend(self, unit_ids, target_id):
        if not unit_ids or target_id is None:
            return False
        if self.memory.last_defend_target_id != target_id:
            return True
        if self.memory.last_defend_unit_ids != unit_ids:
            return True
        if self.memory.last_defend_turn is None:
            return True
        return (self.memory.turn_index - self.memory.last_defend_turn) >= self.config.attack_order_cooldown_turns

    def _remember_defend_order(self, unit_ids, target_id):
        self.memory.last_defend_target_id = target_id
        self.memory.last_defend_turn = self.memory.turn_index
        self.memory.last_defend_unit_ids = list(unit_ids)

    def _has_recent_construct_order(self, template):
        if self.memory.last_construct_template != template:
            return False
        if self.memory.last_construct_turn is None:
            return False
        return (self.memory.turn_index - self.memory.last_construct_turn) <= self.config.construct_order_cooldown_turns

    def _remember_construct_order(self, unit_ids, template, position):
        self.memory.last_construct_template = template
        self.memory.last_construct_position = position
        self.memory.last_construct_turn = self.memory.turn_index
        self.memory.last_construct_unit_ids = list(unit_ids)
        self.memory.pending_builds.append({
            "template": template,
            "position": list(position),
            "unit_ids": list(unit_ids),
            "started_turn": self.memory.turn_index,
            "expires_turn": self.memory.turn_index + self.config.pending_build_expiry_turns,
        })

    def _should_reissue_gather(self, unit_ids, target_id):
        if not unit_ids or target_id is None:
            return False
        if self.memory.last_gather_target_id != target_id:
            return True
        if self.memory.last_gather_unit_ids != unit_ids:
            return True
        if self.memory.last_gather_turn is None:
            return True
        return (self.memory.turn_index - self.memory.last_gather_turn) >= self.config.gather_order_cooldown_turns

    def _remember_gather_order(self, unit_ids, target_id):
        self.memory.last_gather_target_id = target_id
        self.memory.last_gather_turn = self.memory.turn_index
        self.memory.last_gather_unit_ids = list(unit_ids)

    def _construction_workers(self, world, idle_workers, excluded_ids, max_builders, urgent=False):
        if idle_workers:
            return idle_workers[:max_builders]
        if not urgent:
            return []

        civic_centre_position = self._civic_centre_position(world)
        candidates = [
            worker
            for worker in world.workers
            if worker.id() not in excluded_ids
        ]
        if not candidates:
            return []

        def worker_priority(worker):
            position = worker.position() or civic_centre_position or [0, 0]
            distance = math.dist(position, civic_centre_position) if civic_centre_position and worker.position() else 0
            return (order_count(worker), distance, worker.id())

        candidates.sort(key=worker_priority)
        return candidates[:max_builders]

    def _apply_supervisor_directive(self, directive):
        if directive is None:
            self.memory.last_supervisor_directive = None
            return {"name": self.supervisor.name, "directive": None, "applied": False}

        if directive.gather_resource is not None:
            self.config.gather_resource = directive.gather_resource
        if directive.train_template is not None:
            self.config.train_template = directive.train_template
        if directive.desired_combat_units is not None:
            self.config.desired_combat = directive.desired_combat_units
        if directive.attack_threshold is not None:
            self.config.attack_threshold = directive.attack_threshold
        if directive.recommended_mode is not None:
            self.goal.current_mode = directive.recommended_mode
        if directive.priorities:
            self.goal.priorities = directive.priorities
        if directive.subgoals:
            self.goal.subgoals = directive.subgoals

        snapshot = directive.snapshot()
        self.memory.last_supervisor_directive = snapshot
        self.memory.remember_planner_note(
            f"supervisor {self.supervisor.name}: {directive.rationale or directive.recommended_mode or 'directive-applied'}"
        )
        return {"name": self.supervisor.name, "directive": snapshot, "applied": True}

    def _supervisor_status(self):
        validation = getattr(self.supervisor, "last_validation", None)
        return {
            "name": self.supervisor.name,
            "validation": validation.snapshot() if validation is not None else None,
        }

    def _control_snapshot(self):
        return {
            "squads": [squad.__dict__.copy() for squad in self.memory.squads],
            "attackIntent": self.memory.attack_intent.__dict__.copy(),
            "attackCommitment": self.memory.attack_commitment.__dict__.copy(),
        }

    def plan(self, state):
        world = self.observe(state)
        self.memory.turn_index += 1
        self._prune_pending_builds(world)
        self._update_attack_commitment(world)
        self._refresh_goal(world)
        planner_packet = self._planner_packet(world)
        directive = self.supervisor.review(planner_packet, self.goal.snapshot(), self.memory.snapshot())
        supervisor_result = self._apply_supervisor_directive(directive)
        supervisor_result.update(self._supervisor_status())
        validation = supervisor_result.get("validation") or {}
        if validation.get("accepted") is False:
            self.memory.recent_failures.append("supervisor-directive-rejected")
            self.memory.recent_failures = self.memory.recent_failures[-8:]
            self.memory.remember_planner_note(
                f"supervisor {self.supervisor.name}: rejected directive"
            )

        action_list = []
        decisions = []
        idle_workers = list(world.idle_workers)
        defensive_target = self._defensive_target(world)
        constructed_this_turn = False
        pulled_back_workers = self._pullback_workers(world, decisions, action_list)
        pulled_back_ids = {unit.id() for unit in pulled_back_workers}
        idle_workers = [worker for worker in idle_workers if worker.id() not in pulled_back_ids]
        assigned_builder_ids = set()

        if self._should_build_storehouse(world):
            build_position = self._next_storehouse_position(world)
            if build_position is not None:
                builders = self._construction_workers(
                    world,
                    idle_workers,
                    pulled_back_ids | assigned_builder_ids,
                    1,
                    urgent=True,
                )
                if builders:
                    builder_ids = [unit.id() for unit in builders]
                    action_list.append(
                        actions.construct(
                            builders,
                            world.storehouse_template,
                            build_position[0],
                            build_position[1],
                            autocontinue=True,
                        )
                    )
                    self._remember_construct_order(builder_ids, world.storehouse_template, build_position)
                    assigned_builder_ids.update(builder_ids)
                    idle_workers = [worker for worker in idle_workers if worker.id() not in assigned_builder_ids]
                    constructed_this_turn = True
                    decisions.append({
                        "type": "construct",
                        "template": world.storehouse_template,
                        "units": builder_ids,
                        "position": build_position,
                    })

        if not constructed_this_turn and self._should_build_barracks(world):
            build_position = self._next_barracks_position(world)
            if build_position is not None:
                builders = self._construction_workers(
                    world,
                    idle_workers,
                    pulled_back_ids | assigned_builder_ids,
                    self.config.max_builders,
                    urgent=True,
                )
                if builders:
                    builder_ids = [unit.id() for unit in builders]
                    action_list.append(
                        actions.construct(
                            builders,
                            world.barracks_template,
                            build_position[0],
                            build_position[1],
                            autocontinue=True,
                        )
                    )
                    self._remember_construct_order(builder_ids, world.barracks_template, build_position)
                    assigned_builder_ids.update(builder_ids)
                    idle_workers = [worker for worker in idle_workers if worker.id() not in assigned_builder_ids]
                    constructed_this_turn = True
                    decisions.append({
                        "type": "construct",
                        "template": world.barracks_template,
                        "units": builder_ids,
                        "position": build_position,
                    })

        if not constructed_this_turn and self._should_build_house(world):
            build_position = self._next_house_position(world)
            if build_position is not None:
                builders = self._construction_workers(
                    world,
                    idle_workers,
                    pulled_back_ids | assigned_builder_ids,
                    self.config.max_builders,
                    urgent=True,
                )
                if builders:
                    builder_ids = [unit.id() for unit in builders]
                    action_list.append(
                        actions.construct(
                            builders,
                            world.house_template,
                            build_position[0],
                            build_position[1],
                            autocontinue=True,
                        )
                    )
                    self._remember_construct_order(builder_ids, world.house_template, build_position)
                    assigned_builder_ids.update(builder_ids)
                    idle_workers = [worker for worker in idle_workers if worker.id() not in assigned_builder_ids]
                    constructed_this_turn = True
                    decisions.append({
                        "type": "construct",
                        "template": world.house_template,
                        "units": builder_ids,
                        "position": build_position,
                    })

        selected_workers = idle_workers[: self.config.max_workers]
        if selected_workers:
            worker_center = center_position(selected_workers)
            gather_target = closest_entity_to_position(world.resource_nodes[self.config.gather_resource], worker_center)
            worker_ids = [unit.id() for unit in selected_workers]
            if gather_target is not None and self._should_reissue_gather(worker_ids, gather_target.id()):
                action_list.append(actions.gather(selected_workers, gather_target))
                self._remember_gather_order(worker_ids, gather_target.id())
                decisions.append({
                    "type": "gather",
                    "resource": self.config.gather_resource,
                    "units": worker_ids,
                    "target": entity_summary(gather_target.data),
                })

        if len(world.combat_units) < self.config.desired_combat:
            trainers = [trainer for trainer in world.idle_trainers if "civil_centre" in trainer.type()][:1]
            if not trainers:
                trainers = world.idle_trainers[:1]
            if trainers:
                action_list.append(actions.train(trainers, self.config.train_template, 1))
                self.memory.last_train_template = self.config.train_template
                decisions.append({
                    "type": "train",
                    "template": self.config.train_template,
                    "trainers": [unit.id() for unit in trainers],
                })

        if defensive_target is not None and self._should_regroup(world):
            self._regroup_army(world, decisions, action_list)
        else:
            main_force_units, home_guard_units = self._split_combat_squads(world)
            main_force_ids = {unit.id() for unit in main_force_units}
            home_guard_ids = {unit.id() for unit in home_guard_units}
            idle_main_force = [unit for unit in world.idle_combat_units if unit.id() in main_force_ids]
            idle_home_guard = [unit for unit in world.idle_combat_units if unit.id() in home_guard_ids]

            if defensive_target is not None and idle_home_guard:
                selected_combat = idle_home_guard[: self.config.home_guard_size]
                unit_ids = [unit.id() for unit in selected_combat]
                if self._should_reissue_defend(unit_ids, defensive_target.id()):
                    action_list.append(actions.attack(selected_combat, defensive_target))
                    self._remember_defend_order(unit_ids, defensive_target.id())
                    decisions.append({
                        "type": "defend",
                        "squad": "home-guard",
                        "units": unit_ids,
                        "target": entity_summary(defensive_target.data),
                    })
            elif defensive_target is not None and idle_main_force and (len(main_force_units) < self.config.attack_threshold or not home_guard_units):
                selected_combat = idle_main_force[:8]
                unit_ids = [unit.id() for unit in selected_combat]
                if self._should_reissue_defend(unit_ids, defensive_target.id()):
                    action_list.append(actions.attack(selected_combat, defensive_target))
                    self._remember_defend_order(unit_ids, defensive_target.id())
                    decisions.append({
                        "type": "defend",
                        "squad": "main-force",
                        "units": unit_ids,
                        "target": entity_summary(defensive_target.data),
                    })

            if len(main_force_units) >= self.config.attack_threshold and idle_main_force and (defensive_target is None or home_guard_units):
                selected_combat = idle_main_force[:8]
                army_center = center_position(selected_combat)
                attack_target = self._select_attack_target(world, army_center, self._offense_enemy_units(world))
                if attack_target is not None:
                    unit_ids = [unit.id() for unit in selected_combat]
                    if self._should_reissue_attack(unit_ids, attack_target.id()):
                        action_list.append(actions.attack(selected_combat, attack_target))
                        self._remember_attack_order(unit_ids, attack_target.id())
                        decisions.append({
                            "type": "attack",
                            "squad": "main-force",
                            "units": unit_ids,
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
            planner_packet=planner_packet,
            supervisor=supervisor_result,
            reason=reason,
        )
