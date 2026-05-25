from __future__ import annotations

import math
from dataclasses import dataclass


def entity_position(entity):
    return entity.data.get("position")


def distance_between_positions(left, right):
    return math.sqrt(sum((b - a) ** 2 for a, b in zip(left, right)))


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


def infer_player_civ(entities):
    for entity in entities:
        template = entity.type()
        parts = template.split("/")
        if len(parts) >= 3 and parts[0] in {"units", "structures"}:
            return parts[1]
    return None


def house_template_for_civ(civ):
    if not civ:
        return None
    return f"structures/{civ}/house"


def storehouse_template_for_civ(civ):
    if not civ:
        return None
    return f"structures/{civ}/storehouse"


def barracks_template_for_civ(civ):
    if not civ:
        return None
    return f"structures/{civ}/barracks"


def matches_template_or_foundation(entity, template):
    if not template:
        return False
    entity_template = entity.type()
    return entity_template == template or entity_template == f"foundation|{template}"


def resource_type_matches(entity, resource):
    template = entity.type()
    resource_patterns = {
        "tree": ("tree",),
        "fruit": ("fruit", "berry"),
        "stone": ("stone",),
        "metal": ("metal", "ore"),
    }
    return any(pattern in template for pattern in resource_patterns[resource])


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
    if "maxHitpoints" in entity:
        summary["maxHitpoints"] = entity["maxHitpoints"]
    if "unitAIState" in entity:
        summary["unitAIState"] = entity["unitAIState"]
    if "unitAIOrderData" in entity:
        summary["orderCount"] = len(entity["unitAIOrderData"])
    if "trainingQueue" in entity:
        summary["trainingQueueLength"] = len(entity["trainingQueue"])
    return summary


@dataclass
class WorldFacts:
    player_id: int
    raw_state: object
    time_elapsed: int | None
    map_size: int | None
    own_units: list
    own_structures: list
    workers: list
    idle_workers: list
    combat_units: list
    idle_combat_units: list
    trainers: list
    idle_trainers: list
    enemy_units: list
    enemy_workers: list
    enemy_combat_units: list
    civic_centres: list
    houses: list
    storehouses: list
    barracks: list
    player_civ: str | None
    house_template: str | None
    storehouse_template: str | None
    barracks_template: str | None
    resource_nodes: dict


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


def observe_world(state, player_id):
    own_units = state.units(owner=player_id, type="unit")
    own_structures = [unit for unit in state.units(owner=player_id) if is_structure(unit)]
    workers = [unit for unit in own_units if is_worker(unit)]
    idle_workers = [unit for unit in workers if order_count(unit) == 0]
    combat_units = [unit for unit in own_units if is_combat_unit(unit)]
    idle_combat_units = [unit for unit in combat_units if order_count(unit) == 0]
    trainers = [unit for unit in own_structures if "trainingQueue" in unit.data]
    idle_trainers = [unit for unit in trainers if len(unit.data.get("trainingQueue", [])) == 0]
    enemy_units = select_enemy_units(state, player_id)
    enemy_workers = [unit for unit in enemy_units if is_worker(unit)]
    enemy_combat_units = [unit for unit in enemy_units if is_combat_unit(unit)]
    civic_centres = state.units(owner=player_id, type="civil_centre")
    player_civ = infer_player_civ(civic_centres or own_units or own_structures)
    house_template = house_template_for_civ(player_civ)
    storehouse_template = storehouse_template_for_civ(player_civ)
    barracks_template = barracks_template_for_civ(player_civ)
    owned_entities = state.units(owner=player_id)
    houses = [unit for unit in owned_entities if matches_template_or_foundation(unit, house_template)]
    storehouses = [unit for unit in owned_entities if matches_template_or_foundation(unit, storehouse_template)]
    barracks = [unit for unit in owned_entities if matches_template_or_foundation(unit, barracks_template)]
    resource_nodes = {
        "tree": [unit for unit in state.units(owner=0) if resource_type_matches(unit, "tree")],
        "fruit": [unit for unit in state.units(owner=0) if resource_type_matches(unit, "fruit")],
        "stone": [unit for unit in state.units(owner=0) if resource_type_matches(unit, "stone")],
        "metal": [unit for unit in state.units(owner=0) if resource_type_matches(unit, "metal")],
    }
    return WorldFacts(
        player_id=player_id,
        raw_state=state,
        time_elapsed=state.data.get("timeElapsed"),
        map_size=state.data.get("mapSize"),
        own_units=own_units,
        own_structures=own_structures,
        workers=workers,
        idle_workers=idle_workers,
        combat_units=combat_units,
        idle_combat_units=idle_combat_units,
        trainers=trainers,
        idle_trainers=idle_trainers,
        enemy_units=enemy_units,
        enemy_workers=enemy_workers,
        enemy_combat_units=enemy_combat_units,
        civic_centres=civic_centres,
        houses=houses,
        storehouses=storehouses,
        barracks=barracks,
        player_civ=player_civ,
        house_template=house_template,
        storehouse_template=storehouse_template,
        barracks_template=barracks_template,
        resource_nodes=resource_nodes,
    )


def overview_from_world(world):
    focus_position = (
        center_position(world.combat_units)
        or center_position(world.own_units)
        or (entity_position(world.civic_centres[0]) if world.civic_centres else None)
    )
    nearest_enemy = closest_entity_to_position(world.enemy_units, focus_position)
    nearest_tree = closest_entity_to_position(world.resource_nodes["tree"], focus_position)
    return {
        "timeElapsed": world.time_elapsed,
        "mapSize": world.map_size,
        "player": {
            "id": world.player_id,
            "workers": len(world.workers),
            "idleWorkers": len(world.idle_workers),
            "combatUnits": len(world.combat_units),
            "idleCombatUnits": len(world.idle_combat_units),
            "structures": len(world.own_structures),
            "civicCentres": len(world.civic_centres),
            "houses": len(world.houses),
            "storehouses": len(world.storehouses),
            "barracks": len(world.barracks),
        },
        "resources": {
            "treeNodes": len(world.resource_nodes["tree"]),
            "fruitNodes": len(world.resource_nodes["fruit"]),
            "stoneNodes": len(world.resource_nodes["stone"]),
            "metalNodes": len(world.resource_nodes["metal"]),
        },
        "enemy": {
            "totalUnits": len(world.enemy_units),
            "workers": len(world.enemy_workers),
            "combatUnits": len(world.enemy_combat_units),
        },
        "nearestEnemy": entity_summary(nearest_enemy.data) if nearest_enemy else None,
        "nearestEnemyDistance": (
            distance_between_positions(focus_position, entity_position(nearest_enemy))
            if focus_position and nearest_enemy and entity_position(nearest_enemy)
            else None
        ),
        "nearestTree": entity_summary(nearest_tree.data) if nearest_tree else None,
    }
