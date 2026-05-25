import zero_ad
import json
import math
from os import path

game = zero_ad.ZeroAD('http://localhost:6000')
scriptdir = path.dirname(path.realpath(__file__))
with open(path.join(scriptdir, '..', 'samples', 'arcadia.json'), 'r') as f:
    config = f.read()

def dist (p1, p2):
    return math.sqrt(sum((math.pow(x2 - x1, 2) for (x1, x2) in zip(p1, p2))))

def center(units):
    sum_position = map(sum, zip(*map(lambda u: u.position(), units)))
    return [x/len(units) for x in sum_position]

def closest(units, position):
    dists = (dist(unit.position(), position) for unit in units)
    index = 0
    min_dist = next(dists)
    for (i, d) in enumerate(dists):
        if d < min_dist:
            index = i
            min_dist = d

    return units[index]


def step_until(condition, state, max_steps=400):
    for _ in range(max_steps):
        if condition(state):
            return state
        state = game.step()
    raise AssertionError(f"Condition was not met within {max_steps} steps")

def test_construct():
    state = game.reset(config)
    female_citizens = state.units(owner=1, type='female_citizen')
    house_tpl = 'structures/spart/house'
    house_count = len(state.units(owner=1, type=house_tpl))
    x = 680
    z = 640
    build_house = zero_ad.actions.construct(female_citizens, house_tpl, x, z, autocontinue=True)
    # Check that they start building the house
    state = game.step([build_house])
    state = step_until(lambda current_state: len(current_state.units(owner=1, type=house_tpl)) > house_count, state)

def test_gather():
    state = game.reset(config)
    female_citizen = state.units(owner=1, type='female_citizen')[0]
    trees = state.units(owner=0, type='tree')
    nearby_tree = closest(state.units(owner=0, type='tree'), female_citizen.position())

    collect_wood = zero_ad.actions.gather([female_citizen], nearby_tree)
    state = game.step([collect_wood])
    unit_state = state.unit(female_citizen.id()).data
    assert len(unit_state.get('unitAIOrderData', [])) > 0
    assert unit_state['unitAIOrderData'][0]['target'] == nearby_tree.id()

def test_train():
    state = game.reset(config)
    civic_centers = state.units(owner=1, type="civil_centre")
    spearman_type = 'units/spart/infantry_spearman_b'
    spearman_count = len(state.units(owner=1, type=spearman_type))
    train_spearmen = zero_ad.actions.train(civic_centers, spearman_type)

    state = game.step([train_spearmen])
    state = step_until(lambda current_state: len(current_state.units(owner=1, type=spearman_type)) > spearman_count, state)

def test_walk():
    state = game.reset(config)
    female_citizens = state.units(owner=1, type='female_citizen')
    x = 680
    z = 640
    initial_distance = dist(center(female_citizens), [x, z])

    walk = zero_ad.actions.walk(female_citizens, x, z)
    state = game.step([walk])
    state = step_until(
        lambda current_state: dist(center(current_state.units(owner=1, type='female_citizen')), [x, z]) < initial_distance,
        state,
    )

def test_attack():
    state = game.reset(config)
    unit = state.units(owner=1, type='cavalry')[0]
    target = state.units(owner=2, type='female_citizen')[0]
    initial_health_target = target.health()
    initial_health_unit = unit.health()

    state = game.step([zero_ad.actions.reveal_map()])

    attack = zero_ad.actions.attack([unit], target)
    state = game.step([attack])
    state = step_until(
        lambda current_state: (
            current_state.unit(target.id()).health() < initial_health_target
            or current_state.unit(unit.id()).health() < initial_health_unit
        ),
        state,
    )

def test_chat():
    state = game.reset(config)
    chat = zero_ad.actions.chat('hello world!!')
    state = game.step([chat])
