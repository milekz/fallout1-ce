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
          "dropped": 0}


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
    _fight["good_turns"] = 0   # turns in a row with good odds while running
    _fight["odds_turn"] = None  # the turn in which the odds were last weighed
    _fight["odds_said"] = False
    _fight["melee_only"] = False  # weak enemies: no ammunition spent on them
    _fight["dropped"] = 0      # attacks the game did not carry out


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


def weapon_options(player):
    """Every way the character can attack, with a rough damage rating."""
    melee_bonus = player.get("melee_damage", 0)
    ap = player.get("ap_max", 6)
    options = []

    unarmed = player["skills"].get("unarmed", 0)
    options.append({"pid": None, "name": "bare hands", "ranged": False, "range": 1, "ap": 3,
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
        options.append({"pid": item["pid"], "name": item["name"], "ranged": ranged, "range": weapon.get("range", 1),
                        "ap": max(1, weapon.get("ap", 3)), "dmg": (weapon.get("dmg_min", 0) + dmg_max) / 2.0,
                        "skill": weapon.get("skill_level", 0), "usable": usable, "equipped": item.get("equipped"), "blast": weapon.get("blast", 0),
                        "burst": weapon.get("burst_rounds", 0) if weapon.get("ammo", 0) > 0 else 0, "burst_rounds": weapon.get("burst_rounds", 0),
                        "burst_ap": max(1, weapon.get("ap2" if weapon.get("burst_mode") == "secondary" else "ap", 6))})
    for option in options:
        chance = min(95, max(5, option["skill"])) / 100.0
        option["rating"] = option["dmg"] * chance * _attacks_per_turn(ap, option["ap"])
        # A burst puts about a third of its rounds on the target.
        if option.get("burst") and option["burst_ap"] <= ap:
            burst = option["dmg"] * chance * max(1, option["burst"] // 3) * _attacks_per_turn(ap, option["burst_ap"])
            option["rating"] = max(option["rating"], burst)
    return options


def scored_weapons(player, enemies_far, ranged_bias=1.6, nearest=None):
    """The usable ways to attack, each with a score for the situation.
    `nearest` is the distance to the nearest enemy: what explodes is left out
    when that enemy stands inside the blast or a hex from its edge (a throw
    that misses lands somewhere near), because the blast does not tell the
    thrower from the target."""
    options = [option for option in weapon_options(player) if option["usable"]]
    if nearest is not None:
        options = [option for option in options if not option.get("blast") or nearest > option["blast"] + 1]
    for option in options:
        option["score"] = option["rating"] * (ranged_bias if option["ranged"] and enemies_far else 1.0)
    return options


def best_weapon(player, enemies_far, ranged_bias=1.6, nearest=None):
    return max(scored_weapons(player, enemies_far, ranged_bias, nearest), key=lambda option: option["score"])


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
    radius = int(cfg.get("fight_join_radius", 12))
    need_win = float(cfg.get("easy_win", 0.9))
    max_death = float(cfg.get("easy_death", 0.03))
    found = []
    counted = set()
    for critter in sorted(alive, key=lambda critter: critter["dist"]):
        if critter["id"] in counted:
            continue
        if not critter.get("hostile") and (lived_in or critter.get("can_talk") or critter.get("team") in neighbours):
            continue  # somebody's neighbour, guard or animal: not for the taking
        group = [other for other in alive if other.get("team") == critter.get("team")
                 and (other["id"] == critter["id"] or abs(other["dist"] - critter["dist"]) <= radius and other["dist"] <= critter["dist"] + radius)]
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
    an elevator. With none in reach, simply away from the nearest enemy; but
    a character that was cornered once in this fight does not run blind
    again: on a level without a way out that is running in circles while the
    enemy bites, and what was needed was the gun. Returns False when there
    was nowhere to go."""
    nearest = min(hostiles, key=lambda critter: critter["dist"])
    away = OPPOSITE.get(nearest.get("dir"), "N")
    reach = max(2, steps_left)
    full = bridge.observe(max_objects=400)  # with the map this time: the ways off the level are listed there
    things = full.get("objects", [])

    def behind_enemy(way):
        return bool(way.get("dir") == nearest.get("dir") and way.get("dist", 0) > nearest["dist"])

    ways = []
    goal = _fight.get("goal") or {}
    wanted = next((thing for thing in things if thing["id"] == goal.get("obj")), None) if goal.get("obj") is not None else None
    if wanted is not None:
        ways.append({"obj": wanted["id"], "thing": wanted, "dir": wanted.get("dir"), "dist": wanted.get("dist", 0)})
    elif goal.get("tile") is not None:
        ways.append({"tile": goal["tile"]})
    exits = [exit_info for area in full.get("areas", []) for exit_info in area.get("exits", [])]
    # A way behind the enemy is a last resort.
    for exit_info in sorted(exits, key=lambda exit_info: (behind_enemy(exit_info), exit_info["dist"])):
        ways.append({"tile": exit_info["tile"], "dir": exit_info.get("dir"), "dist": exit_info["dist"]})
    for thing in sorted((thing for thing in things if way_off(thing) and thing is not wanted), key=lambda thing: (behind_enemy(thing), thing.get("dist", 0))):
        ways.append({"obj": thing["id"], "thing": thing, "dir": thing.get("dir"), "dist": thing.get("dist", 0)})

    towards = away
    for index, way in enumerate(ways[:4]):
        thing = way.get("thing")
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
                if act("move_dir", dir=thing.get("dir") or away, dist=max(3, reach)).get("ok") or opened:
                    return True
                continue
            if act("use", obj=thing["id"]).get("ok"):
                return True
            continue
        if act("move_to", **({"obj": way["obj"]} if "obj" in way else {"tile": way["tile"]})).get("ok"):
            return True
        if index == 0:
            towards = way.get("dir") or away
    if _fight.get("stand"):
        return False
    # No way plotted (a crowd in the doorway, walls): any step that takes the
    # character nearer the way off or further from the enemy is better than none.
    tried = []
    start = COMPASS.index(towards) if towards in COMPASS else 0
    for turn in (0, 1, -1, 2, -2):
        tried.append(COMPASS[(start + turn) % 8])
    if away not in tried:
        tried.append(away)
    for direction in tried:
        if direction == nearest.get("dir") and nearest["dist"] <= 2:
            continue  # not into the arms of the nearest enemy
        if act("move_dir", dir=direction, dist=reach).get("ok"):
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


def companions(obs, radius=15):
    """Living companions close enough to join a fight."""
    return [critter for critter in obs.get("critters", [])
            if critter.get("party_member") and not critter.get("dead") and not critter.get("knocked_out") and critter["dist"] <= radius]


def companion_arms(critter):
    """What a companion will fight with: what it holds, or the best weapon it
    carries (it draws one when a fight starts)."""
    threat = critter.get("threat") or {}
    best = {"name": critter.get("weapon", "bare hands"), "dmg": (threat.get("dmg_min", 1), max(threat.get("dmg_min", 1), threat.get("dmg_max", 2))),
            "ap": max(1, threat.get("ap_cost", 3)), "ranged": threat.get("range", 1) > 2}
    calibers = set(item.get("caliber") for item in critter.get("carries", []) if item.get("type") == "ammo")
    for item in critter.get("carries", []):
        weapon = item.get("weapon")
        if item.get("type") != "weapon" or not weapon:
            continue
        if "ammo_max" in weapon and weapon.get("ammo", 0) <= 0 and weapon.get("caliber") not in calibers:
            continue
        if weapon.get("dmg_min", 0) + weapon.get("dmg_max", 0) > best["dmg"][0] + best["dmg"][1]:
            best = {"name": item["name"], "dmg": (weapon.get("dmg_min", 0), max(weapon.get("dmg_min", 0), weapon.get("dmg_max", 1))),
                    "ap": max(1, weapon.get("ap", 4)), "ranged": weapon.get("range", 1) > 2}
    return best


def estimate(obs, opponents, rounds=40, trials=400, seed=None, melee_only=False):
    """Monte Carlo guess of how a fight against `opponents` would end.

    Returns (chance_to_win, chance_to_die, weapon). It is a rough model:
    every enemy closes in within a round, the character keeps using its best
    weapon and drinks stimpaks when badly hurt, companions fight along and
    draw their share of the enemy's attacks. With `melee_only` the fight is
    weighed as fought hand to hand, with no ammunition spent."""
    rng = random.Random(seed)
    player = obs["player"]
    friends = companions(obs)
    far = any(critter["dist"] > 2 for critter in opponents)
    if melee_only:
        weapon = max((option for option in scored_weapons(player, False, nearest=0) if not option["ranged"]), key=lambda option: option["score"])
    else:
        # Weighed without what explodes: a grenade is one throw, not one a
        # turn, and the enemy does not keep its distance.
        weapon = best_weapon(player, far, nearest=0)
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
            foes.append({"hp": critter["hp"], "to_hit": plain, "aimed": aimed,
                         "hits_you": min(95, max(5, threat.get("to_hit_you", 50))) / 100.0,
                         "dmg": (threat.get("dmg_min", 1), max(threat.get("dmg_min", 1), threat.get("dmg_max", 2))),
                         "attacks": _attacks_per_turn(critter.get("ap_max", 5), max(1, threat.get("ap_cost", 3))),
                         "arrives": 0 if (threat.get("range", 1) > 2 or critter["dist"] <= 2) else max(1, critter["dist"] // max(1, critter.get("ap_max", 5)))})
        allies = []
        for critter in friends:
            arms = companion_arms(critter)
            allies.append({"hp": critter["hp"], "dmg": arms["dmg"], "attacks": _attacks_per_turn(critter.get("ap_max", 5), arms["ap"]), "ranged": arms["ranged"]})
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
                            target["hp"] -= max(1, int(round(rng.uniform(0.5, 1.5) * weapon["dmg"])))
                else:
                    cost = weapon["ap"] + (1 if target["aimed"] else 0)
                    if points < cost:
                        break
                    points -= cost
                    if rounds_left is not None:
                        rounds_left -= 1
                    chance, crit_chance = target["aimed"] or (target["to_hit"], crit / 100.0)
                    if rng.random() < chance:
                        damage = rng.uniform(0.5, 1.5) * weapon["dmg"]
                        if rng.random() < crit_chance:
                            damage *= 1 + CRIT_VALUE
                        target["hp"] -= max(1, int(round(damage)))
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
                        target["hp"] -= rng.randint(ally["dmg"][0], ally["dmg"][1])
                        if target["hp"] <= 0:
                            foes.remove(target)
            if not foes:
                outcome = "win"
                break
            for foe in foes:
                if foe["arrives"] > round_index:
                    continue
                # Each enemy picks somebody on our side and stays on them this round.
                victim = rng.randrange(len(allies) + 1)
                for _attack in range(foe["attacks"]):
                    if rng.random() >= foe["hits_you"]:
                        continue
                    damage = rng.randint(foe["dmg"][0], foe["dmg"][1])
                    if victim >= len(allies):
                        hp -= damage
                    else:
                        allies[victim]["hp"] -= damage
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
            # Whoever is on the side of an enemy and stands near will join,
            # even if it has not turned on the character yet.
            sides = set(critter.get("team") for critter in hostiles if critter.get("team") is not None)
            near = int(cfg.get("fight_join_radius", 12)) * 2
            joining = [critter for critter in obs.get("critters", [])
                       if not critter.get("hostile") and not critter.get("dead") and not critter.get("party_member")
                       and critter.get("team") in sides and critter["dist"] <= near]
            win, death, _weapon = estimate(obs, hostiles + joining, trials=200)
            # A fight with the people of a town that nobody asked for (they
            # caught the character at something) is not weighed at all: the
            # guards arrive, and they kill. Out, at once.
            townsfolk = any(critter.get("can_talk") for critter in hostiles) and any(
                critter.get("can_talk") and not critter.get("hostile") and not critter.get("dead") and not critter.get("party_member")
                for critter in obs.get("critters", []))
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
                if cfg.get("save_ammo", True) and any(option["ranged"] for option in weapon_options(player) if option["usable"] and option["pid"] is not None):
                    hand_win, hand_death, hand_weapon = estimate(obs, hostiles + joining, trials=150, melee_only=True)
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
            return (critter.get("shot") != "ok", -critter.get("to_hit", 0), critter["hp"], critter["dist"])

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
        options = scored_weapons(player, far, float(cfg.get("ranged_bias", 1.6)), nearest=min(critter["dist"] for critter in hostiles))
        if _fight["melee_only"]:
            options = [option for option in options if not option["ranged"]] or options
        weapon = max(options, key=lambda option: option["score"])
        wanted = weapon["name"] if weapon["pid"] is not None else "unarmed"
        if wanted != holding and ap >= 2 + weapon["ap"]:
            current = next((option for option in options if (option["name"] if option["pid"] is not None else "unarmed") == holding), None)
            useless = current is None or shot == "no_ammo"
            clear_gain = (current is not None and weapon["score"] >= current["score"] * float(cfg.get("weapon_switch_gain", 1.2))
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
            continue

        # 8. No good shot: get closer if that can help, otherwise hold fire.
        closing = ("ok", "out_of_range", "aim_blocked", "not_enough_ap") if melee else ("ok", "out_of_range", "aim_blocked")
        if steps_left > 0 and target["dist"] > 1 and shot in closing and moved_without_gain < 2:
            before = target["dist"]
            if act("move_to", obj=target["id"]).get("ok"):
                after = next((critter["dist"] for critter in bridge.observe(map=False).get("critters", []) if critter["id"] == target["id"]), before)
                moved_without_gain = moved_without_gain + 1 if after >= before else 0
                continue

        act("end_turn")
        break
    else:
        if not bridge.observe(map=False).get("human"):
            bridge.call("end_turn")

    return done
