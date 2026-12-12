"""Combat is played by code, not by the model.

The model only asks for a fight and names the opponent. `estimate` answers
whether the fight is worth taking (chance to win against chance to die) and
`play_turn` plays one turn of the character."""

import random

STIMPAK_PIDS = (40, 144)  # stimpak, super stimpak
FLARE_PID = 79
LIT_FLARE_PID = 205
OPPOSITE = {"N": "S", "NE": "SW", "E": "W", "SE": "NW", "S": "N", "SW": "NE", "W": "E", "NW": "SE"}
COMPASS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]
# An aimed shot is harder to land but that much likelier to be a critical hit.
CRIT_BONUS = {"eyes": 60, "head": 40, "groin": 30, "arms": 30, "legs": 20, "torso": 0}
# For weighing a fight beforehand: what a critical hit adds to the damage, and
# the chance below which a shot is not aimed (the same numbers the fight
# itself uses by default: crit_value and aim_min_to_hit in the configuration).
CRIT_VALUE = 1.5
AIM_FLOOR = 0.5

# What the combat code remembers within one fight.
_fight = {"flares": set(), "sidesteps": 0, "swaps": 0, "flee": False, "good_turns": 0, "odds_turn": None, "odds_said": False, "melee_only": False,
          "dropped": 0, "no_return": False, "stand": False, "seen": None, "idle": 0, "quiet": 0, "stale": 0, "struck": False, "unreachable": set()}


_asked_for = {"next": False}


def fight_was_asked_for():
    """The fight about to start was asked for and passed the safety check."""
    _asked_for["next"] = True


def way_off(thing):
    """Whether a thing on the map is a way off its level: a ladder, stairs,
    an elevator (its door carries the name; the lift itself is a few steps
    behind it). An ordinary door is not: it leads into the next room."""
    kind = thing.get("kind")
    return kind in ("ladder_up", "ladder_down", "stairs", "elevator") or (kind == "door" and "elevator" in str(thing.get("name", "")).lower())


def new_fight(goal=None):
    """`goal`: where the character was walking when the fight broke out, when
    that is a way off the level ({"obj": id} or {"tile": tile}). The pilot
    chose it; a flight goes there first."""
    _fight["asked_for"] = _asked_for["next"]
    _asked_for["next"] = False
    _fight["goal"] = goal
    _fight["stand"] = False    # was cornered once: no more running with nowhere to run to
    _fight["no_return"] = False  # a flight that is not turned round whatever the odds say later
    _fight["flares"] = set()
    _fight["sidesteps"] = 0
    _fight["swaps"] = 0        # times the weapon was changed for a better one
    _fight["flee"] = False     # running for the way off the map
    _fight["fled_on_odds"] = False  # the flight began because the odds were bad (not because a town turned on the character)
    _fight["good_turns"] = 0   # turns in a row with good odds while running
    _fight["odds_turn"] = None  # the turn in which the odds were last weighed
    _fight["odds_said"] = False
    _fight["melee_only"] = False  # weak enemies: no ammunition spent on them
    _fight["dropped"] = 0      # attacks the game did not carry out
    _fight["through"] = {}     # doors on the way out: the direction each was come to from
    _fight["seen"] = None      # how the fight stood when the last turn of ours began
    _fight["idle"] = 0         # turns of ours in a row with nothing changed at all
    _fight["quiet"] = 0        # turns of ours in a row with no blow struck by anybody
    _fight["stale"] = 0        # how far the answer to that has gone: 1 calling the fight off, 2 leaving, 3 the pilot's
    _fight["struck"] = False   # an attack of ours was carried out in the turn before
    _fight["unreachable"] = set()  # enemies with no shot at them and no way to them


def fleeing():
    """Whether the fight in progress is one the code is running from."""
    return bool(_fight.get("flee"))


def _standing(obs, hostiles):
    """How a fight stands when a turn of ours begins: the hit points of
    everybody alive, and where the character and its enemies are."""
    blows = (obs["player"]["hp"], tuple(sorted((critter["id"], critter.get("hp")) for critter in obs.get("critters", []) if not critter.get("dead"))))
    place = (obs["player"].get("tile"), tuple(sorted((critter["id"], critter.get("tile"), critter.get("dist")) for critter in hostiles)))
    return blows, place


def _blow(before, now):
    """Whether somebody was hit, or went down, between two looks at a fight
    (hit points that went up are no blow: a stimpak, a rest)."""
    if now[0] < before[0]:
        return True
    current = dict(now[1])
    return any(key not in current or (hp is not None and current[key] is not None and current[key] < hp) for key, hp in before[1])


def _turn_begins(obs, hostiles, cfg):
    """Counts the turns of ours in a row in which nothing happened, and says
    how far the answer to that goes now: 0 the fight is alive, 1 try to call
    it off, 2 leave the map, 3 the code has no move left.

    A fight can stand still for ever: the last enemy far off, out of range,
    not coming, and no way to it. The code then ended its turn 640 times in a
    row (the Military Base, decision 4946). Nothing changing at all for a few
    turns, or nobody striking a blow for many, is such a fight."""
    blows, place = _standing(obs, hostiles)
    seen = _fight.get("seen")
    if seen is not None:
        _fight["quiet"] = 0 if _blow(seen[0], blows) else _fight.get("quiet", 0) + 1
        # A turn in which the character attacked and missed is no standstill.
        _fight["idle"] = _fight.get("idle", 0) + 1 if (blows, place) == seen and not _fight.get("struck") else 0
    _fight["seen"] = (blows, place)
    _fight["struck"] = False
    idle, quiet = _fight.get("idle", 0), _fight.get("quiet", 0)
    still = max(2, int(cfg.get("stalemate_turns", 4)))
    many = max(still + 1, int(cfg.get("quiet_turns", 20)))
    if quiet == 0:
        _fight["stale"] = 0  # blows again: the fight is fought as any other
        return 0
    stage = 0
    if idle >= 2 or quiet >= many:
        stage = 1
    if idle >= still or quiet >= many:
        stage = 2
    if (_fight.get("stale", 0) >= 2 and idle >= still) or quiet >= 2 * many:
        stage = 3  # leaving was tried and nothing changes all the same
    return stage


def stalled():
    """Whether the fight in progress stands still and the code has no move
    left in it: its turns are the pilot's then."""
    return _fight.get("stale", 0) >= 3


def still_stalled(obs):
    """Called while the pilot plays a fight the code gave up: once somebody
    is hit again the fight is alive, and the code's once more."""
    if not stalled():
        return False
    hostiles = [critter for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")]
    seen = _fight.get("seen")
    if seen is not None and _blow(seen[0], _standing(obs, hostiles)[0]):
        _fight["stale"] = 0
        _fight["idle"] = 0
        _fight["quiet"] = 0
        _fight["seen"] = None
        _fight["flee"] = False
        return False
    return True


def hexes(tile, other):
    """Hexes between two tiles of a map. The grid is 200 hexes wide and its
    even columns sit half a hex lower than the odd ones."""
    def cube(number):
        column, row = number % 200, number // 200
        return column, row - (column + (column & 1)) // 2
    (q1, r1), (q2, r2) = cube(tile), cube(other)
    return max(abs(q1 - q2), abs(r1 - r2), abs((q1 + r1) - (q2 + r2)))


def fight_group(obs, firsts, cfg=None):
    """Everybody who would be in a fight that starts with `firsts`: they
    themselves and whoever on their side notices it. The game's own rule:
    when somebody is hit, every creature within five hexes for each point of
    its Perception that is turned that way takes part - walls do not count,
    and which way a rat is turned changes by the minute, so the five hexes
    are what is counted. One rule for the list of easy fights, for the check
    before a fight that is asked for and for the odds during a fight: counted
    three ways, a pair of mole rats was offered as free experience while the
    fight itself was against five. Returns (firsts alive, the others)."""
    spare = int((cfg or {}).get("fight_join_radius", 12)) * 2  # for a game that does not say how far a creature notices
    firsts = [critter for critter in firsts if not critter.get("dead")]
    ids = set(critter["id"] for critter in firsts)
    sides = set(critter.get("team") for critter in firsts if critter.get("team") is not None)
    others = []
    for critter in obs.get("critters", []):
        if critter["id"] in ids or critter.get("dead") or critter.get("party_member") or critter.get("team") not in sides:
            continue
        far = critter["pe"] * 5 if critter.get("pe") else spare
        if any(first.get("team") == critter.get("team") and hexes(critter["tile"], first["tile"]) <= far for first in firsts):
            others.append(critter)
    return firsts, others


# Where known enemies are, kept current by the game loop. ENEMY_PLACES: a map
# and the names of those on it who attacked on sight before (the run's list,
# people.py) or beat a party there (the book of lost fights, strength.py).
# ENEMY_TOWNS: the strongholds - every map of them is the enemy's, whoever it
# is that attacks.
ENEMY_PLACES = {}
ENEMY_TOWNS = set()


def known_enemies_here(obs, hostiles=None):
    """True when those who attack here are known enemies and not the people
    of a town that has turned on the character: anybody in a stronghold; on
    another map only those known by name as enemies there (in a town with
    one building of thugs the police are still the police)."""
    game_map = obs.get("map") or {}
    if game_map.get("town") and game_map.get("town") in ENEMY_TOWNS:
        return True
    names = ENEMY_PLACES.get(str(game_map.get("file", "")).rsplit(".", 1)[0].upper())
    if names is None:
        return False
    return hostiles is None or all(critter.get("name") in names for critter in hostiles if critter.get("can_talk"))


def town_turned_on(obs, hostiles):
    """True when the people of a town have turned on the character: somebody
    who can be talked to is hostile, and others who can be talked to stand
    about. Only on the map of a town: there the guards arrive, and the odds
    do not count them. A gang met on the road can be talked to as well, and
    those of it that have not swung yet are not hostile yet - but nobody
    comes to its help, and the odds count all of it."""
    if not (obs.get("map") or {}).get("town"):
        return False
    return any(critter.get("can_talk") for critter in hostiles) and any(
        critter.get("can_talk") and not critter.get("hostile") and not critter.get("dead") and not critter.get("party_member")
        for critter in obs.get("critters", []))


def ammo_rounds(item):
    """The rounds in an ammunition item: all its boxes together (the count
    of the item is boxes; every box but the one on top is full)."""
    if "rounds_total" in item:
        return item["rounds_total"]
    return item.get("qty", 1) * max(1, item.get("rounds", 1))


def rounds_for(player, pid):
    """Rounds the character has for a gun, in it and spare; None for a
    weapon that needs none."""
    gun = next((item for item in player.get("inventory", []) if item["pid"] == pid and item.get("weapon")), None)
    if gun is None or not gun["weapon"].get("ammo_max"):
        return None
    weapon = gun["weapon"]
    return weapon.get("ammo", 0) + sum(ammo_rounds(item) for item in player.get("inventory", [])
                                       if item.get("type") == "ammo" and item.get("caliber") == weapon.get("caliber"))


def _attacks_per_turn(ap, cost):
    return max(1, ap // cost) if cost > 0 else 1


# The kinds of damage in the game's order: armour stops each differently.
DAMAGE_KINDS = ("normal", "laser", "fire", "plasma", "electrical", "emp", "explosion")


def soak_of(record, kind):
    """What the armour and hide of `record` (the player or a critter of an
    observation) take off one hit of that kind: (points, percent)."""
    soak = record.get("soak") or {}
    index = DAMAGE_KINDS.index(kind) if kind in DAMAGE_KINDS else 0
    points, share = soak.get("dt") or [], soak.get("dr") or []
    return (points[index] if index < len(points) else 0, share[index] if index < len(share) else 0)


def through(damage, soak, percent=100):
    """One hit - one round of a burst - after armour, as the game counts it
    (compute_damage): the points come off first, then the share of the rest.
    Every round of a burst is stopped on its own, which is why a minigun is
    nothing to heavy armour and death to a bare skin."""
    damage = int(damage) * percent // 100 - soak[0]
    if damage <= 0:
        return 0
    return damage - damage * soak[1] // 100


def rounds_landed(rounds, chance, rng):
    """How many rounds of one attack land on the one it is aimed at. A single
    shot lands or not. Of a burst a third goes at the target: half of those
    are rolled one by one, the rest land one after another until one misses
    (compute_spray, shoot_along_path)."""
    if rounds <= 1:
        return 1 if rng.random() < chance else 0
    centre = max(1, rounds // 3)
    hits = sum(1 for _round in range(max(1, centre // 2)) if rng.random() < chance)
    left = centre - hits
    while left > 0 and rng.random() < chance:
        hits += 1
        left -= 1
    return hits


def mean_through(low, high, soaks):
    """The mean of one hit of low..high points after armour, over the
    opponents whose armour is given (no armour known: the plain mean)."""
    if not soaks:
        return (low + high) / 2.0
    high = max(low, high)
    total = 0.0
    for soak in soaks:
        total += sum(through(points, soak) for points in range(low, high + 1)) / float(high - low + 1)
    return total / len(soaks)


def weapon_options(player, against=None):
    """Every way the character can attack, with a rough damage rating.
    `against` are the opponents (critters of an observation): with them the
    rating counts what gets through their armour, so that a weapon whose
    every round their hide stops is not the one picked."""
    melee_bonus = player.get("melee_damage", 0)
    ap = player.get("ap_max", 6)
    finesse = 30 if "Finesse" in (player.get("traits") or []) else 0
    options = []

    unarmed = player["skills"].get("unarmed", 0)
    options.append({"pid": None, "name": "bare hands", "ranged": False, "range": 1, "ap": 3, "low": 1, "high": 1 + melee_bonus, "kind": "normal",
                    "dmg": (1 + 1 + melee_bonus) / 2.0, "skill": unarmed, "usable": True})

    for item in player.get("inventory", []):
        weapon = item.get("weapon")
        if item.get("type") != "weapon" or not weapon or item["pid"] in (FLARE_PID, LIT_FLARE_PID):
            continue
        ranged = weapon.get("range", 1) > 2
        dmg_max = weapon.get("dmg_max", 0) + (0 if ranged else melee_bonus)
        usable = True
        if "ammo_max" in weapon and weapon.get("ammo", 0) <= 0:
            caliber = weapon.get("caliber")
            usable = any(other.get("type") == "ammo" and other.get("caliber") == caliber for other in player["inventory"])
        if weapon.get("min_st", 0) > player["special"]["ST"] + 2:
            usable = False
        bonus = player.get("ranged_bonus", 0) if ranged else 0
        options.append({"pid": item["pid"], "name": item["name"], "ranged": ranged, "range": weapon.get("range", 1),
                        "ap": max(1, weapon.get("ap", 3)), "dmg": (weapon.get("dmg_min", 0) + dmg_max) / 2.0 + bonus,
                        "low": weapon.get("dmg_min", 0) + bonus, "high": max(weapon.get("dmg_min", 0), dmg_max) + bonus, "kind": weapon.get("dmg_kind", "normal"),
                        "skill": weapon.get("skill_level", 0), "usable": usable, "equipped": item.get("equipped"), "blast": weapon.get("blast", 0),
                        "burst": weapon.get("burst_rounds", 0) if weapon.get("ammo", 0) > 0 else 0, "burst_rounds": weapon.get("burst_rounds", 0),
                        "burst_ap": max(1, weapon.get("ap2" if weapon.get("burst_mode") == "secondary" else "ap", 6))})
    for option in options:
        chance = min(95, max(5, option["skill"])) / 100.0
        # What one hit is worth: the plain mean, or with the opponents known
        # what their armour lets through.
        soaks = [(points, min(90, share + finesse)) for points, share in (soak_of(critter, option["kind"]) for critter in against or [])]
        option["lands"] = mean_through(option["low"], option["high"], soaks)
        option["rating"] = option["lands"] * chance * _attacks_per_turn(ap, option["ap"])
        # A burst puts about a third of its rounds on the target.
        if option.get("burst") and option["burst_ap"] <= ap:
            burst = option["lands"] * chance * max(1, option["burst"] // 3) * _attacks_per_turn(ap, option["burst_ap"])
            option["rating"] = max(option["rating"], burst)
    return options


def scored_weapons(player, enemies_far, ranged_bias=1.6, nearest=None, against=None):
    """The usable ways to attack, each with a score for the situation.
    `nearest` is the distance to the nearest enemy: what explodes is left out
    when that enemy stands inside the blast or a hex from its edge (a throw
    that misses lands somewhere near), because the blast does not tell the
    thrower from the target. `against`: see weapon_options."""
    options = [option for option in weapon_options(player, against) if option["usable"]]
    if nearest is not None:
        options = [option for option in options if not option.get("blast") or nearest > option["blast"] + 1]
    for option in options:
        option["score"] = option["rating"] * (ranged_bias if option["ranged"] and enemies_far else 1.0)
    return options


def best_weapon(player, enemies_far, ranged_bias=1.6, nearest=None, against=None):
    return max(scored_weapons(player, enemies_far, ranged_bias, nearest, against), key=lambda option: option["score"])


def easy_fights(obs, cfg, limit=6):
    """Fights on this map that cost next to nothing: free experience.

    Looks at creatures that belong to nobody (those already hostile, and
    animals and monsters that are not on the side of anybody one can talk to),
    weighs a fight against each with whoever would join it, and returns those
    the character is almost sure to win unhurt."""
    if not obs.get("in_game") or obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
        return []
    alive = [critter for critter in obs.get("critters", []) if not critter.get("dead") and not critter.get("party_member")]
    neighbours = set(critter.get("team") for critter in alive if critter.get("can_talk") and not critter.get("hostile"))
    # Where people live an animal is somebody's (cattle, a dog) even when the
    # game puts it on a side of its own: only what already attacks counts.
    lived_in = bool(neighbours)
    need_win = float(cfg.get("easy_win", 0.9))
    max_death = float(cfg.get("easy_death", 0.03))
    found = []
    counted = set()
    for critter in sorted(alive, key=lambda critter: critter["dist"]):
        if critter["id"] in counted:
            continue
        if not critter.get("hostile") and (lived_in or critter.get("can_talk") or critter.get("team") in neighbours):
            continue  # somebody's neighbour, guard or animal: not for the taking
        firsts, others = fight_group(obs, [critter], cfg)
        group = firsts + others
        counted.update(other["id"] for other in group)
        win, death, _weapon = estimate(obs, group, trials=120)
        if win >= need_win and death <= max_death:
            found.append({"id": critter["id"], "name": critter["name"], "dist": critter["dist"], "dir": critter.get("dir", "?"), "count": len(group),
                          "names": sorted(set(other["name"] for other in group)), "hp": sum(other.get("hp", 0) for other in group),
                          "xp": sum(other.get("xp", 0) for other in group), "win": win, "death": death})
        if len(found) >= limit:
            break
    return found


def road_problems(obs, cfg):
    """What makes the character unfit for a journey, as short phrases. On the
    road fights come uninvited, and the safety check cannot refuse them."""
    settings = cfg.get("road") or {}
    if not settings.get("enabled", True) or not obs.get("in_game"):
        return []
    player = obs["player"]
    inventory = player.get("inventory", [])
    problems = []

    stimpaks = sum(item["qty"] for item in inventory if item["pid"] in STIMPAK_PIDS)
    wanted = int(settings.get("min_stimpaks", 2))
    if stimpaks < wanted:
        problems.append("%s (have at least %d)" % ("no stimpaks" if stimpaks == 0 else "only %d stimpak%s" % (stimpaks, "" if stimpaks == 1 else "s"), wanted))

    guns = [item for item in inventory if item.get("type") == "weapon" and (item.get("weapon") or {}).get("ammo_max")
            and (item["weapon"].get("range", 1) > 2) and item["weapon"].get("min_st", 0) <= player["special"]["ST"] + 2]
    if not guns:
        problems.append("no gun")
    else:
        def rounds(gun):
            return rounds_for(player, gun["pid"]) or 0
        best = max(guns, key=rounds)
        if rounds(best) < int(settings.get("min_rounds", 12)):
            problems.append("only %d round%s for the %s (have at least %d)" % (rounds(best), "" if rounds(best) == 1 else "s", best["name"], int(settings.get("min_rounds", 12))))

    if player["hp"] < player["max_hp"] * float(settings.get("min_hp_share", 0.7)):
        problems.append("hurt: %d of %d hit points (heal or rest first)" % (player["hp"], player["max_hp"]))
    return problems


def flee_step(bridge, hostiles, steps_left, act):
    """One turn of running away. Where to: the way off the level the pilot
    was walking to when the fight broke out, else the nearest way off that
    does not lead through the enemy - a way out of the map, a ladder, stairs,
    an elevator. Ways the floor leads to come first: the nearest ladder as
    the crow flies may stand behind a wall. With none in reach, simply away
    from the nearest enemy; but a character that was cornered once in this
    fight does not run blind again: on a level without a way out that is
    running in circles while the enemy bites, and what was needed was the
    gun. Returns False when there was nowhere to go, or when the character
    did not get a step further."""
    nearest = min(hostiles, key=lambda critter: critter["dist"])
    away = OPPOSITE.get(nearest.get("dir"), "N")
    reach = max(2, steps_left)
    full = bridge.observe(max_objects=400)  # with the map this time: the ways off the level are listed there
    things = full.get("objects", [])
    start = (full.get("player") or {}).get("tile")

    def behind_enemy(way):
        return bool(way.get("dir") == nearest.get("dir") and way.get("dist", 0) > nearest["dist"])

    # Which part of the map a way lies in: 0 the part the character stands in,
    # 1 a part a door leads to, 2 none the floor is known to lead to.
    here = full.get("area")
    joined = set(area.get("id") for area in full.get("areas", []))

    def floor(area):
        if not here or area == here:
            return 0
        return 1 if area and area in joined else 2

    def stepped(answer):
        """Whether an order to move was carried out: accepted, and the
        character stands somewhere else (or the screen is another one: a
        lift, the next map). An order that is accepted and moves nothing is
        no flight - the enemy bites and the turn is gone."""
        if not answer.get("ok"):
            return False
        if answer.get("timeout"):
            return True  # still walking
        now = bridge.observe(map=False)
        if now.get("mode") != "combat" or not (now.get("combat") or {}).get("active"):
            return True
        return (now.get("player") or {}).get("tile") != start

    ways = []
    goal = _fight.get("goal") or {}
    wanted = next((thing for thing in things if thing["id"] == goal.get("obj")), None) if goal.get("obj") is not None else None
    if wanted is not None and floor(wanted.get("area")) == 2:
        wanted = None  # the pilot's goal lies where no floor leads: it is tried with the rest, last
    if wanted is not None:
        ways.append({"obj": wanted["id"], "thing": wanted, "dir": wanted.get("dir"), "dist": wanted.get("dist", 0)})
    elif goal.get("tile") is not None:
        ways.append({"tile": goal["tile"]})
    others = []
    for area in full.get("areas", []):
        for exit_info in area.get("exits", []):
            others.append({"tile": exit_info["tile"], "dir": exit_info.get("dir"), "dist": exit_info["dist"], "floor": floor(area.get("id"))})
    for thing in things:
        if way_off(thing) and thing is not wanted:
            others.append({"obj": thing["id"], "thing": thing, "dir": thing.get("dir"), "dist": thing.get("dist", 0), "floor": floor(thing.get("area"))})
    # A way behind the enemy is a last resort, and one no floor leads to comes after every other.
    ways += sorted(others, key=lambda way: (way["floor"], behind_enemy(way), way["dist"]))

    towards = away
    doors = _fight.setdefault("through", {})
    for index, way in enumerate(ways[:5]):
        thing = way.get("thing")
        if thing is not None and thing.get("kind") == "door" and thing.get("dist", 99) > 1 and thing.get("dir") in COMPASS:
            doors[thing["id"]] = thing["dir"]  # the side it is come to from: the lift is on the far one
        if thing is not None and thing.get("dist", 99) <= 1:
            # There: through the door (the lift is behind it), up or down the ladder.
            if thing.get("kind") == "door":
                opened = False
                if not thing.get("open"):
                    if not act("use", obj=thing["id"]).get("ok"):
                        continue
                    opened = True
                # Opening it may have taken the last action points: then the
                # step through it is next turn's.
                through = doors.get(thing["id"]) or (thing.get("dir") if thing.get("dir") in COMPASS else away)
                if stepped(act("move_dir", dir=through, dist=max(3, reach))) or opened:
                    return True
                continue
            if act("use", obj=thing["id"]).get("ok"):
                return True
            continue
        if stepped(act("move_to", **({"obj": way["obj"]} if "obj" in way else {"tile": way["tile"]}))):
            return True
        if index == 0:
            towards = way.get("dir") or away
    if _fight.get("stand"):
        return False
    # No way plotted (a crowd in the doorway, walls): any step that takes the
    # character nearer the way off or further from the enemy is better than none.
    tried = []
    first = COMPASS.index(towards) if towards in COMPASS else 0
    for turn in (0, 1, -1, 2, -2):
        tried.append(COMPASS[(first + turn) % 8])
    if away not in tried:
        tried.append(away)
    for direction in tried:
        if direction == nearest.get("dir") and nearest["dist"] <= 2:
            continue  # not into the arms of the nearest enemy
        if stepped(act("move_dir", dir=direction, dist=reach)):
            return True
    return False


def attack_plans(player, target, ap, cfg):
    """Every way to attack `target` with the weapon in hand right now, as
    dicts with the expected damage this turn (in units of one hit's damage)."""
    crit = player.get("critical_chance", 0)
    crit_value = float(cfg.get("crit_value", 1.5))
    aim_floor = int(cfg.get("aim_min_to_hit", 50))
    attack = player.get("attack") or {}
    one_hit = (attack.get("dmg_min", 1) + attack.get("dmg_max", 1)) / 2.0
    modes = dict((mode["mode"], mode) for mode in player.get("attack_modes") or [])
    plans = []

    for name, numbers in sorted((target.get("modes") or {}).items()):
        mode = modes.get(name)
        if mode is None or numbers.get("shot") != "ok":
            continue
        # Never throw away the weapon in hand: throwing is for the things
        # whose only use it is (grenades, flares), i.e. their primary mode.
        if mode["kind"] == "throw" and name == "secondary":
            continue
        cost = max(1, mode.get("ap", 3))
        if cost > ap:
            continue
        to_hit = numbers.get("to_hit", 0)
        chance = min(95, max(0, to_hit)) / 100.0

        if mode["kind"] == "burst":
            if cfg.get("burst", "auto") == "never" or numbers.get("burst_also_hits"):
                continue  # switched off, or a companion or a bystander would be hit
            rounds = min(mode.get("rounds", 1), mode.get("ammo", 0))
            if rounds <= 0:
                continue
            also = numbers.get("burst_enemies", 0)
            # A third of the burst goes at the target itself. Not worth the
            # ammo on something a single shot is likely to finish.
            if not also and target.get("hp", 0) <= one_hit * 1.5 and "primary" in modes and name != "primary":
                continue
            value = (ap // cost) * max(1, rounds // 3) * chance * (1 + 0.5 * also)
            plans.append({"value": value, "mode": name, "aim": None, "to_hit": to_hit, "cost": cost, "kind": "burst"})
            continue

        plans.append({"value": (ap // cost) * chance * (1 + crit / 100.0 * crit_value), "mode": name, "aim": None,
                      "to_hit": to_hit, "cost": cost, "kind": mode["kind"]})
        if mode.get("can_aim") and cfg.get("aimed_shots", True) and ap >= cost + 1:
            for spot, spot_hit in sorted((numbers.get("aimed") or {}).items()):
                if spot == "torso" or spot_hit < aim_floor:
                    continue
                crit_chance = min(100, crit + CRIT_BONUS.get(spot, 0)) / 100.0
                value = (ap // (cost + 1)) * min(95, spot_hit) / 100.0 * (1 + crit_chance * crit_value)
                plans.append({"value": value, "mode": name, "aim": spot, "to_hit": spot_hit, "cost": cost + 1, "kind": mode["kind"]})
    return plans


def choose_attack(player, target, ap, cfg, melee_adjacent=False):
    """The best of `attack_plans`, or None when no shot is good enough."""
    plans = attack_plans(player, target, ap, cfg)
    good = [plan for plan in plans if plan["to_hit"] >= int(cfg.get("min_to_hit", 35))]
    if not good and melee_adjacent:
        good = [plan for plan in plans if plan["aim"] is None]
    if not good:
        return None
    return max(good, key=lambda plan: (round(plan["value"], 3), -plan["cost"], plan["aim"] is None))


def hand_to_hand(obs, opponents, trials=150):
    """Whether the fight is as good as won by the character's own hands, so
    that no ammunition need go into it: weighed for the character alone,
    without its companions, and never against anybody who shoots. Weighed
    with the companions, their guns won the fight in the count while the
    character's fists did nothing through the enemy's armour, and the
    character put its gun away in front of seven armed raiders.
    Returns (win, death, weapon) or None when it is no such fight."""
    if any((critter.get("threat") or {}).get("range", 1) > 2 for critter in opponents):
        return None
    alone = dict(obs, critters=[critter for critter in obs.get("critters", []) if not critter.get("party_member")])
    return estimate(alone, opponents, trials=trials, melee_only=True)


def companions(obs, radius=15):
    """Living companions close enough to join a fight."""
    return [critter for critter in obs.get("critters", [])
            if critter.get("party_member") and not critter.get("dead") and not critter.get("knocked_out") and critter["dist"] <= radius]


def companion_arms(critter):
    """What a companion will fight with, as the game says it: the weapon in
    its hand, or - with empty hands - the one the game's own choice would
    have it draw (the bridge asks the game for both).

    Not the best thing in its bag: a companion keeps what it holds, and with
    empty hands it draws only what it can use - its body has to have the
    moves for such a weapon and its skill has to be high enough. Katja,
    handed a Laser Rifle and a Plasma Pistol, went on stabbing with her
    knife; counted with the rifle, a fight against four guards read 77% and
    was really an even one, and the party walked into it."""
    threat = critter.get("threat") or {}
    return {"name": critter.get("weapon", "bare hands"), "dmg": (threat.get("dmg_min", 1), max(threat.get("dmg_min", 1), threat.get("dmg_max", 2))),
            "ap": max(1, threat.get("ap_cost", 3)), "ranged": threat.get("range", 1) > 2, "kind": threat.get("kind", "normal")}


def companion_weapons(critter):
    """What the game says about the weapons a companion carries: (those it
    could fight with, those it cannot and why, the one it would draw with
    empty hands). Each a list of items of `carries`, the last one item or
    None. All None when the game does not say (an older build of it)."""
    if "weapons_it_can_use" not in critter:
        return None, None, None
    carried = [item for item in critter.get("carries", []) if item.get("type") == "weapon"]
    fits = set(critter.get("weapons_it_can_use") or [])
    why = critter.get("weapons_it_cannot_use") or {}
    can, cannot, seen = [], [], set()
    for item in carried:
        if item["pid"] in seen:
            continue
        seen.add(item["pid"])
        if item["pid"] in fits:
            can.append(item)
        else:
            cannot.append((item, why.get(str(item["pid"]), "")))
    draws = next((item for item in carried if item["pid"] == critter.get("would_draw")), None)
    return can, cannot, draws


def estimate(obs, opponents, rounds=40, trials=400, seed=None, melee_only=False):
    """Monte Carlo guess of how a fight against `opponents` would end.

    Returns (chance_to_win, chance_to_die, weapon). It is a rough model:
    every enemy closes in within a round, the character keeps using its best
    weapon and drinks stimpaks when badly hurt, companions fight along and
    draw their share of the enemy's attacks. With `melee_only` the fight is
    weighed as fought hand to hand, with no ammunition spent.

    Armour is counted the way the game counts it, on both sides: every hit
    and every round of a burst loses the points and the share that the armour
    of the one hit stops for that kind of damage. Weighed without it, the
    best armour of the game changed nothing in the odds, and a minigun was
    one small hit a turn instead of the burst that killed a companion with
    218 points.

    Whom the enemy goes for is the game's own rule too (ai_danger_source,
    combatai_check_retaliation): the one it was set on - the character - and
    after that whoever has hit it, if that one rates higher (armour class
    plus the most its weapon can do) than the one it is on. Weighed with the
    enemy's attacks shared out evenly over the party, seven raiders against
    a party of four were "win 100%, death 0%"; in the game eight of their
    first nine hits landed on the character, and it died three times."""
    rng = random.Random(seed)
    player = obs["player"]
    friends = companions(obs)
    far = any(critter["dist"] > 2 for critter in opponents)
    if melee_only:
        weapon = max((option for option in scored_weapons(player, False, nearest=0, against=opponents) if not option["ranged"]), key=lambda option: option["score"])
    else:
        # Weighed without what explodes: a grenade is one throw, not one a
        # turn, and the enemy does not keep its distance.
        weapon = best_weapon(player, far, nearest=0, against=opponents)
    finesse = 30 if "Finesse" in (player.get("traits") or []) else 0
    you_rate = player.get("ac", 0) + weapon.get("high", 0)
    ap = player.get("ap_max", 6)
    stimpaks = sum(item["qty"] for item in player.get("inventory", []) if item["pid"] in STIMPAK_PIDS)
    # The fight is weighed the way it will be fought (see attack_plans): a
    # gun that fires bursts fires them, and a shot is aimed at the eyes or
    # the head when the skill carries it, for the critical hits. Weighed as
    # plain single shots, a character with a submachine gun and a hundred
    # rounds was given no chance against three ghouls it beat six times out
    # of six. What the gun has to fire is counted: no rounds, no shots.
    gun = weapon["ranged"] and weapon.get("pid") is not None and not weapon.get("blast")
    rounds_have = rounds_for(player, weapon["pid"]) if gun else None
    burst_rounds = weapon.get("burst_rounds", 0) if gun else 0
    crit = player.get("critical_chance", 0)
    aims = [(60, CRIT_BONUS["eyes"]), (40, CRIT_BONUS["head"])] if gun else []

    wins = deaths = 0
    for _ in range(trials):
        hp = player["hp"]
        heals = stimpaks
        rounds_left = rounds_have
        foes = []
        for critter in opponents:
            threat = critter.get("threat") or {}
            # Hit chance measured now can be wrecked by distance or darkness;
            # in the fight itself the range closes, so do not go below skill/2.
            to_hit = max(critter.get("to_hit", 0), weapon["skill"] // 2 if not weapon["ranged"] else min(weapon["skill"], 60))
            # An aimed shot: harder to land, likelier to be a critical hit;
            # taken when it promises more than the plain one.
            plain = min(95, max(5, to_hit)) / 100.0
            aimed = None
            for penalty, bonus in aims:
                chance = min(95, max(critter.get("to_hit", 0), weapon["skill"] - 15) - penalty) / 100.0
                crit_chance = min(100, crit + bonus) / 100.0
                if chance >= AIM_FLOOR and chance * (1 + crit_chance * CRIT_VALUE) > plain * (1 + crit / 100.0 * CRIT_VALUE) * 1.05:
                    aimed = (chance, crit_chance)
                    break
            kind = threat.get("kind", "normal")
            mine = soak_of(critter, weapon["kind"])
            foes.append({"hp": critter["hp"], "to_hit": plain, "aimed": aimed,
                         "hits_you": min(95, max(5, threat.get("to_hit_you", 50))) / 100.0,
                         "dmg": (threat.get("dmg_min", 1), max(threat.get("dmg_min", 1), threat.get("dmg_max", 2))),
                         "attacks": _attacks_per_turn(critter.get("ap_max", 5), max(1, threat.get("ap_cost", 3))),
                         "arrives": 0 if (threat.get("range", 1) > 2 or critter["dist"] <= 2) else max(1, critter["dist"] // max(1, critter.get("ap_max", 5))),
                         # Its armour against the character's weapon and against each companion's; its own
                         # weapon: the kind of damage, the rounds of a burst, the difficulty chosen.
                         "soak": (mine[0], min(90, mine[1] + finesse)), "record": critter, "kind": kind, "percent": threat.get("percent", 100),
                         "burst": threat.get("burst", 0), "burst2": threat.get("burst2", 0), "on_you": soak_of(player, kind),
                         "on": None,  # whom it goes for: None is the character, else one of the companions below
                         # A critical hit: its own chance and a tenth of the margin the hit is made by (roll_check).
                         "crit": min(95.0, threat.get("crit", 5) + min(95, max(5, threat.get("to_hit_you", 50))) / 20.0) / 100.0})
        allies = []
        for critter in friends:
            arms = companion_arms(critter)
            allies.append({"hp": critter["hp"], "dmg": arms["dmg"], "attacks": _attacks_per_turn(critter.get("ap_max", 5), arms["ap"]), "ranged": arms["ranged"],
                           "kind": arms.get("kind", "normal"), "record": critter, "rate": critter.get("ac", 0) + arms["dmg"][1]})
        outcome = None
        for round_index in range(rounds):
            points = ap
            if hp < player["max_hp"] * 0.35 and heals > 0:
                hp = min(player["max_hp"], hp + rng.randint(10, 20))
                heals -= 1
                points -= 2
            while foes:
                target = min(foes, key=lambda foe: foe["hp"])
                if not weapon["ranged"] and target["arrives"] > round_index:
                    break
                if rounds_left is not None and rounds_left <= 0:
                    break  # the gun is empty
                burst = (burst_rounds and points >= weapon.get("burst_ap", 6) and (rounds_left is None or rounds_left >= burst_rounds)
                         and (len(foes) > 1 or target["hp"] > weapon["dmg"] * 1.5))
                if burst:
                    # About a third of a burst lands on the target.
                    points -= weapon["burst_ap"]
                    rounds_left -= burst_rounds
                    for _hit in range(max(1, burst_rounds // 3)):
                        if rng.random() < target["to_hit"]:
                            target["hp"] -= through(rng.randint(weapon["low"], weapon["high"]), target["soak"])
                            if target["on"] is not None and you_rate > target["on"]["rate"]:
                                target["on"] = None
                else:
                    cost = weapon["ap"] + (1 if target["aimed"] else 0)
                    if points < cost:
                        break
                    points -= cost
                    if rounds_left is not None:
                        rounds_left -= 1
                    chance, crit_chance = target["aimed"] or (target["to_hit"], crit / 100.0)
                    if rng.random() < chance:
                        damage = rng.randint(weapon["low"], weapon["high"])
                        if rng.random() < crit_chance:
                            damage *= 1 + CRIT_VALUE
                        target["hp"] -= through(damage, target["soak"])
                        if target["on"] is not None and you_rate > target["on"]["rate"]:
                            target["on"] = None
                if target["hp"] <= 0:
                    foes.remove(target)
            # Companions: their skill is not known, call it an even chance.
            for ally in allies:
                for _attack in range(ally["attacks"]):
                    reachable = [foe for foe in foes if ally["ranged"] or foe["arrives"] <= round_index]
                    if not reachable:
                        break
                    target = min(reachable, key=lambda foe: foe["hp"])
                    if rng.random() < 0.5:
                        target["hp"] -= through(rng.randint(ally["dmg"][0], ally["dmg"][1]), soak_of(target["record"], ally["kind"]))
                        # It turns on the companion only when that one rates higher than the one it is on.
                        if ally["rate"] > (you_rate if target["on"] is None else target["on"]["rate"]):
                            target["on"] = ally
                        if target["hp"] <= 0:
                            foes.remove(target)
            if not foes:
                outcome = "win"
                break
            for foe in foes:
                if foe["arrives"] > round_index:
                    continue
                # Each enemy stays on the one it is set on: the character,
                # unless a companion that rates higher has hit it (and lives).
                if foe["on"] is not None and foe["on"]["hp"] <= 0:
                    foe["on"] = None
                stops = foe["on_you"] if foe["on"] is None else soak_of(foe["on"]["record"], foe["kind"])
                for attack in range(foe["attacks"]):
                    # A weapon that only bursts fires a burst every time; one
                    # that can do both does it about every other turn.
                    fired = foe["burst"] or (foe["burst2"] if attack == 0 and foe["burst2"] and rng.random() < 0.5 else 1)
                    landed = rounds_landed(fired, foe["hits_you"], rng)
                    if not landed:
                        continue
                    # A critical hit on the body (the game's table for hits on
                    # the character): half as much again, one time in ten
                    # twice; and 55 times in a hundred past the armour, every
                    # round of the burst with it.
                    worth, soaked = 1.0, stops
                    if rng.random() < foe["crit"]:
                        worth = 2.0 if rng.random() < 0.1 else 1.5
                        if rng.random() < 0.55:
                            soaked = (0, 0)
                    damage = sum(through(int(rng.randint(foe["dmg"][0], foe["dmg"][1]) * worth), soaked, foe["percent"]) for _round in range(landed))
                    if not damage:
                        continue
                    if foe["on"] is None:
                        hp -= damage
                    else:
                        foe["on"]["hp"] -= damage
                allies = [ally for ally in allies if ally["hp"] > 0]
            if hp <= 0:
                outcome = "death"
                break
        if outcome == "win":
            wins += 1
        elif outcome == "death":
            deaths += 1
    return wins / float(trials), deaths / float(trials), weapon


def play_turn(bridge, cfg, log):
    """Plays the character's turn. Returns a list of what was done."""
    done = []
    min_to_hit = int(cfg.get("min_to_hit", 35))
    heal_below = float(cfg.get("heal_below", 0.4))
    moved_without_gain = 0
    cornered = False  # tried to run this turn and could not

    for _step in range(16):
        obs = bridge.observe(map=False)
        combat = obs.get("combat") or {}
        if obs["mode"] != "combat" or not combat.get("active") or obs.get("human"):
            break  # the fight is over, or a person has taken the game over

        player = obs["player"]
        ap = combat.get("ap", 0)
        steps_left = ap + combat.get("free_move", 0)
        hostiles = [critter for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")]

        def act(cmd, **args):
            answer = bridge.call(cmd, **args)
            text = cmd + (" " + " ".join("%s=%s" % pair for pair in sorted(args.items())) if args else "")
            done.append(text + (" -> " + "; ".join(answer.get("messages", [])) if answer.get("messages") else "") + ("" if answer.get("ok") else " (FAILED: %s)" % answer.get("error")))
            log("    combat: " + done[-1])
            return answer

        if _step == 0:
            # A fight that stands still is not sat out for ever.
            stage = _turn_begins(obs, hostiles, cfg)
            if stage >= 1:
                if _fight.get("stale", 0) < 1:
                    _fight["stale"] = 1
                    log("    combat: nothing changes in this fight (%d turns) - trying to call it off" % max(_fight["idle"], _fight["quiet"]))
                act("end_combat")
                check = bridge.observe(map=False)
                if check["mode"] != "combat" or not (check.get("combat") or {}).get("active"):
                    done.append("nothing changed in the fight for %d turns (the enemy out of reach and not coming): it was called off" % max(_fight["idle"], _fight["quiet"]))
                    break
            if stage >= 3:
                if _fight.get("stale", 0) < 3:
                    _fight["stale"] = 3
                    text = ("the fight stands still (%d turns without a blow): calling it off and leaving were tried and changed nothing. "
                            "The code has no move left here - the turns of this fight are the pilot's (attack, go_to, end_turn, end_combat, load_game)" % _fight["quiet"])
                    log("    combat: " + text)
                    done.append(text)
                break  # the turn is not ended: it is the pilot's
            if stage >= 2 and hostiles and _fight.get("stale", 0) < 2:
                _fight["stale"] = 2
                _fight["idle"] = 0
                if not _fight["flee"]:
                    _fight["flee"] = True
                    _fight["no_return"] = True  # never turn back in this one
                    _fight["stand"] = False
                    text = "nothing changes in this fight and the game does not let it be called off: leaving by the way off the map"
                    log("    combat: " + text)
                    done.append(text)

        if not hostiles:
            # Nobody left to fight: try to end combat, otherwise pass.
            act("end_combat")
            check = bridge.observe(map=False)
            if check["mode"] == "combat" and check["combat"].get("active"):
                act("end_turn")
            break

        # 1. Stay alive.
        stimpak = next((item for item in player["inventory"] if item["pid"] in STIMPAK_PIDS), None)
        if stimpak and player["hp"] <= player["max_hp"] * heal_below and ap >= 2:
            act("use_item", item=stimpak["pid"])
            continue

        # 2. A fight more likely lost than won is not fought: the odds are
        # weighed at the start of every turn of ours, from the first one on
        # (an ambush is not asked for, so nothing has checked it before), and
        # when they are bad the character runs for the way off the map.
        if cfg.get("flee", True) and _fight["odds_turn"] != combat.get("turn"):
            _fight["odds_turn"] = combat.get("turn")
            # Whoever is on the side of an enemy and notices the fight will
            # join, even if it has not turned on the character yet.
            _firsts, joining = fight_group(obs, hostiles, cfg)
            win, death, _weapon = estimate(obs, hostiles + joining, trials=200)
            # A fight with the people of a town that nobody asked for (they
            # caught the character at something) is not weighed at all: the
            # guards arrive, and they kill. Out, at once.
            townsfolk = town_turned_on(obs, hostiles)
            if townsfolk and known_enemies_here(obs, hostiles):
                # Known enemies are no town that turns on the character:
                # they were never at peace with it. A fight with them is
                # weighed like any other - fought when the odds are good,
                # run from when they are bad (the character ran from the
                # sentries of the Military Base at win 96% while the
                # Paladins beside it killed them - and, before the places
                # where a party was beaten counted as the enemy's, once more
                # at win 98% while its companions did the fighting).
                townsfolk = False
            if townsfolk and not _fight.get("asked_for") and cfg.get("flee_from_towns", True) and not _fight["flee"]:
                _fight["flee"] = True
                _fight["no_return"] = True  # never turn back in this one
                log("    combat: the people of the town attack - not fighting them, running for the way off the map")
                done.append("the people of the town attacked: not fighting them, running for the way off the map")
            if not _fight["odds_said"]:
                _fight["odds_said"] = True
                log("    combat: the odds: win %d%%, death %d%% (enemies: %d%s)" % (
                    round(win * 100), round(death * 100), len(hostiles), ", %d more likely to join" % len(joining) if joining else ""))
                # Weak enemies are not worth ammunition: when the fight is as
                # good as won hand to hand, the gun stays out of it.
                by_hand = None
                if cfg.get("save_ammo", True) and any(option["ranged"] for option in weapon_options(player) if option["usable"] and option["pid"] is not None):
                    by_hand = hand_to_hand(obs, hostiles + joining)
                if by_hand is not None:
                    hand_win, hand_death, hand_weapon = by_hand
                    if hand_win >= float(cfg.get("save_ammo_win", 0.95)) and hand_death <= float(cfg.get("save_ammo_death", 0.02)):
                        _fight["melee_only"] = True
                        log("    combat: a weak opponent - no shooting, %s is enough (win %d%%, death %d%%)" % (
                            hand_weapon["name"], round(hand_win * 100), round(hand_death * 100)))
            elif _fight["melee_only"] and player["hp"] < player["max_hp"] * 0.6:
                _fight["melee_only"] = False
                log("    combat: it is getting dangerous - the gun is back in use")
            if _fight["flee"]:
                # Once running, turn round only for a clearly better fight,
                # and one that looks so two turns in a row: who is counted
                # changes as enemies drop out of sight and come back. Some
                # flights are not turned round at all.
                good = win >= float(cfg.get("flee_return_win", 0.7)) and win > death
                _fight["good_turns"] = _fight["good_turns"] + 1 if good else 0
                if _fight["good_turns"] >= 2 and not _fight["no_return"]:
                    _fight["flee"] = False
                    log("    combat: the odds got better (win %d%%, death %d%%) - no more running" % (round(win * 100), round(death * 100)))
            elif death > win and death >= float(cfg.get("flee_death_chance", 0.5)):
                _fight["flee"] = True
                _fight["fled_on_odds"] = True
                _fight["good_turns"] = 0
                log("    combat: running for the way off the map (win %d%%, death %d%%)" % (round(win * 100), round(death * 100)))
                done.append("the odds were bad (win %d%%, death %d%%): running for the way off the map" % (round(win * 100), round(death * 100)))

        if _fight["flee"] and steps_left > 0 and not cornered:
            # Nobody near any more: the fight may simply be called off.
            if min(critter["dist"] for critter in hostiles) >= 12:
                act("end_combat")
                check = bridge.observe(map=False)
                if check["mode"] != "combat" or not check["combat"].get("active"):
                    break
            if flee_step(bridge, hostiles, steps_left, act):
                check = bridge.observe(map=False)
                if check["mode"] == "combat" and check["combat"].get("active"):
                    act("end_turn")
                break
            # Nowhere to run: fight on this turn, and from now on run only
            # where there is somewhere to run to.
            cornered = True
            if not _fight.get("stand"):
                _fight["stand"] = True
                log("    combat: nowhere to run - standing and fighting")

        # 3. Pick a target: the one most likely to go down, closest first.
        def worth(critter):
            return (critter.get("shot") != "ok", critter["id"] in _fight.get("unreachable", ()), -critter.get("to_hit", 0), critter["hp"], critter["dist"])

        target = sorted(hostiles, key=worth)[0]
        shot = target.get("shot", "ok")
        attack = player.get("attack") or {}
        holding = attack.get("with", "unarmed")
        cost = max(1, attack.get("ap_cost", 3))
        melee = attack.get("range", 1) <= 2

        # 4. Shooting into the dark: light a flare and throw it at the target.
        flare = next((item for item in player["inventory"] if item["pid"] == FLARE_PID), None)
        lit = next((item for item in player["inventory"] if item["pid"] == LIT_FLARE_PID), None)
        if (cfg.get("use_flares", True) and not melee and shot in ("ok", "not_enough_ap") and target.get("to_hit", 0) < min_to_hit
                and target.get("light", 100) < int(cfg.get("dark_below", 45)) and target["id"] not in _fight["flares"] and (flare or lit)):
            if lit is None:
                if ap >= 2 and act("use_item", item=FLARE_PID).get("ok"):
                    continue
            elif holding != lit["name"]:
                if ap >= 2 and act("equip", item=LIT_FLARE_PID).get("ok"):
                    continue
            elif ap >= cost:
                _fight["flares"].add(target["id"])
                if act("attack", obj=target["id"]).get("ok"):
                    continue
            if ap < 2:
                # Not enough action points this turn; the flare waits for the next.
                act("end_turn")
                break

        # 5. Right weapon in hand. Changing it costs action points, so it is
        # changed only when what is held cannot be used, or for a clear gain,
        # and not back and forth: an enemy stepping away or closing in is no
        # reason to swap a knife for a pistol and back every turn.
        far = all(critter["dist"] > 2 for critter in hostiles)
        options = scored_weapons(player, far, float(cfg.get("ranged_bias", 1.6)), nearest=min(critter["dist"] for critter in hostiles), against=hostiles)
        if _fight["melee_only"]:
            options = [option for option in options if not option["ranged"]] or options
        weapon = max(options, key=lambda option: option["score"])
        wanted = weapon["name"] if weapon["pid"] is not None else "unarmed"
        if wanted != holding and ap >= 2 + weapon["ap"]:
            current = next((option for option in options if (option["name"] if option["pid"] is not None else "unarmed") == holding), None)
            useless = current is None or shot == "no_ammo"
            # The change itself takes two action points out of this turn: the
            # new weapon is worth what it does in the rest of this turn and
            # in the next, against what the one in hand does in both. Rated
            # by its full turns alone, a grenade was drawn at the start of a
            # fight, not thrown, and the gun drawn again the turn after.
            full = _attacks_per_turn(player.get("ap_max", ap), weapon["ap"])
            worth = weapon["score"] * (max(0, ap - 2) // weapon["ap"] + full) / float(2 * full)
            clear_gain = (current is not None and worth >= current["score"] * float(cfg.get("weapon_switch_gain", 1.2))
                          and _fight["swaps"] < int(cfg.get("weapon_switches", 2)))
            if useless or clear_gain:
                answer = act("unequip") if weapon["pid"] is None else act("equip", item=weapon["pid"])
                if answer.get("ok"):
                    if not useless:
                        _fight["swaps"] += 1
                    continue

        if shot == "no_ammo":
            if act("reload").get("ok"):
                continue
            if act("unequip").get("ok"):
                continue
            act("end_turn")
            break

        # 6. A companion stands in the line of fire: step aside.
        if target.get("blocked_by_ally") and steps_left > 0 and _fight["sidesteps"] < 3:
            side = ["NE", "SE", "NW", "SW", "E", "W"][_fight["sidesteps"] % 6]
            _fight["sidesteps"] += 1
            if act("move_dir", dir=side, dist=1).get("ok"):
                continue

        # What explodes is not set off with the target inside the blast,
        # whatever it took to get it into the hand.
        held = next((option for option in weapon_options(player) if option["name"] == holding), None)
        if held and held.get("blast") and min(critter["dist"] for critter in hostiles) <= held["blast"] + 1:
            answer = act("unequip") if ap >= 2 else None
            if answer is not None and answer.get("ok"):
                continue
            act("end_turn")
            break

        # 7. Attack when the shot is good enough: plain, aimed at a body
        # part, or a burst, whichever promises the most damage this turn.
        plan = None
        if target.get("modes"):
            plan = choose_attack(player, target, ap, cfg, melee_adjacent=melee and target["dist"] <= 1)
        elif shot == "ok" and ap >= cost and (target.get("to_hit", 0) >= min_to_hit or (melee and target["dist"] <= 1)):
            plan = {"mode": None, "aim": None}
        if plan is not None:
            how = {}
            if plan.get("mode"):
                how["mode"] = plan["mode"]
            if plan.get("aim"):
                how["aim"] = plan["aim"]
            answer = act("attack", obj=target["id"], **how)
            if not answer.get("ok"):
                # An attack the game will not carry out is not tried turn
                # after turn while the enemy bites: the second time, out.
                if "dropped the attack" in answer.get("error", ""):
                    _fight["dropped"] += 1
                    if _fight["dropped"] >= 2 and not _fight["flee"]:
                        _fight["flee"] = True
                        _fight["no_return"] = True  # never turn back in this one
                        log("    combat: the game does not carry out the attacks - running for the way off the map")
                        done.append("the game does not carry out the attacks: running for the way off the map")
                        continue
                act("end_turn")
                break
            _fight["dropped"] = 0
            _fight["struck"] = True
            continue

        # 8. No good shot: get closer if that can help, otherwise hold fire.
        closing = ("ok", "out_of_range", "aim_blocked", "not_enough_ap") if melee else ("ok", "out_of_range", "aim_blocked")
        if steps_left > 0 and target["dist"] > 1 and shot in closing and moved_without_gain < 2:
            order = {"obj": target["id"]}
            if not melee:
                # With a gun or a grenade in hand the walk is no further than
                # leaves the shot it is made for, and never up to the enemy:
                # a walk takes every action point, at none the turn is over,
                # and the character stood among seven raiders with a grenade
                # in its hand and no shot fired (three deaths in a row).
                spare = steps_left - cost
                need = target["dist"] - max(1, attack.get("range", 1)) if shot == "out_of_range" else 2
                # Too far for a shot this turn whatever is kept back for it:
                # then nothing is kept back, the whole turn is walked.
                steps = min(steps_left if shot == "out_of_range" and need > spare else spare, max(1, need), target["dist"] - 3)
                if steps <= 0:
                    act("end_turn")
                    break
                order["steps"] = steps
            before = target["dist"]
            answer = act("move_to", **order)
            if not answer.get("ok") and "steps" in order and "no short way" in str(answer.get("error")) and target["dist"] - steps_left >= 3:
                # A game older than the walk of a few steps along the long way
                # round: the whole turn is walked then, while that still ends
                # well short of the enemy.
                del order["steps"]
                answer = act("move_to", **order)
            if answer.get("ok"):
                after = next((critter["dist"] for critter in bridge.observe(map=False).get("critters", []) if critter["id"] == target["id"]), before)
                moved_without_gain = moved_without_gain + 1 if after >= before else 0
                continue
            if target["id"] not in _fight["unreachable"] and any(critter["id"] not in _fight["unreachable"] and critter["id"] != target["id"] for critter in hostiles):
                # No shot at this one and no way to it: the others first.
                _fight["unreachable"].add(target["id"])
                continue
            _fight["unreachable"].add(target["id"])

        act("end_turn")
        break
    else:
        if not bridge.observe(map=False).get("human"):
            bridge.call("end_turn")

    return done
