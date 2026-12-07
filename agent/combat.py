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

# What the combat code remembers within one fight.
_fight = {"flares": set(), "sidesteps": 0, "swaps": 0, "flee": False, "good_turns": 0, "odds_turn": None, "odds_said": False, "melee_only": False,
          "dropped": 0}


_asked_for = {"next": False}


def fight_was_asked_for():
    """The fight about to start was asked for and passed the safety check."""
    _asked_for["next"] = True


def new_fight():
    _fight["asked_for"] = _asked_for["next"]
    _asked_for["next"] = False
    _fight["flares"] = set()
    _fight["sidesteps"] = 0
    _fight["swaps"] = 0        # times the weapon was changed for a better one
    _fight["flee"] = False     # running for the way off the map
    _fight["good_turns"] = 0   # turns in a row with good odds while running
    _fight["odds_turn"] = None  # the turn in which the odds were last weighed
    _fight["odds_said"] = False
    _fight["melee_only"] = False  # weak enemies: no ammunition spent on them
    _fight["dropped"] = 0      # attacks the game did not carry out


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
                        "burst": weapon.get("burst_rounds", 0) if weapon.get("ammo", 0) > 0 else 0,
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
            weapon = gun["weapon"]
            spare = sum(item.get("qty", 1) * max(1, item.get("rounds", 1)) for item in inventory
                        if item.get("type") == "ammo" and item.get("caliber") == weapon.get("caliber"))
            return weapon.get("ammo", 0) + spare
        best = max(guns, key=rounds)
        if rounds(best) < int(settings.get("min_rounds", 12)):
            problems.append("only %d round%s for the %s (have at least %d)" % (rounds(best), "" if rounds(best) == 1 else "s", best["name"], int(settings.get("min_rounds", 12))))

    if player["hp"] < player["max_hp"] * float(settings.get("min_hp_share", 0.7)):
        problems.append("hurt: %d of %d hit points (heal or rest first)" % (player["hp"], player["max_hp"]))
    return problems


def flee_step(bridge, hostiles, steps_left, act):
    """One turn of running away: to the nearest way off the map that does not
    lead through the enemy, else simply away from the nearest enemy. Returns
    False when there was nowhere to go."""
    nearest = min(hostiles, key=lambda critter: critter["dist"])
    away = OPPOSITE.get(nearest.get("dir"), "N")
    reach = max(2, steps_left)
    full = bridge.observe()  # with the map this time: the exits are listed there
    exits = [exit_info for area in full.get("areas", []) for exit_info in area.get("exits", [])]
    towards = away
    if exits:
        # An exit behind the enemy is a last resort.
        goal = min(exits, key=lambda exit_info: (exit_info.get("dir") == nearest.get("dir") and exit_info["dist"] > nearest["dist"], exit_info["dist"]))
        if act("move_to", tile=goal["tile"]).get("ok"):
            return True
        towards = goal.get("dir") or away
    # No way plotted (a crowd in the doorway, walls): any step that takes the
    # character nearer the exit or further from the enemy is better than none.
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

    wins = deaths = 0
    for _ in range(trials):
        hp = player["hp"]
        heals = stimpaks
        foes = []
        for critter in opponents:
            threat = critter.get("threat") or {}
            # Hit chance measured now can be wrecked by distance or darkness;
            # in the fight itself the range closes, so do not go below skill/2.
            to_hit = max(critter.get("to_hit", 0), weapon["skill"] // 2 if not weapon["ranged"] else min(weapon["skill"], 60))
            foes.append({"hp": critter["hp"], "to_hit": min(95, max(5, to_hit)) / 100.0,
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
            while points >= weapon["ap"] and foes:
                points -= weapon["ap"]
                target = min(foes, key=lambda foe: foe["hp"])
                if not weapon["ranged"] and target["arrives"] > round_index:
                    break
                if rng.random() < target["to_hit"]:
                    target["hp"] -= max(1, int(round(rng.uniform(0.5, 1.5) * weapon["dmg"])))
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
                _fight["good_turns"] = -10 ** 6  # never turn back in this one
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
                # changes as enemies drop out of sight and come back.
                good = win >= float(cfg.get("flee_return_win", 0.7)) and win > death
                _fight["good_turns"] = _fight["good_turns"] + 1 if good else 0
                if _fight["good_turns"] >= 2:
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
            cornered = True  # nowhere to run: fight on this turn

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
                        _fight["good_turns"] = -10 ** 6  # never turn back in this one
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
