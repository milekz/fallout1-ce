"""What a player does without thinking, done by code: the best armor on, and
after a fight that was won the best weapon back in hand and loaded, and the
dead searched. (Skill books and healing are in medic.py.)"""

import combat


def _quiet(obs):
    """On the map, no fight, nobody hostile in sight."""
    if not obs.get("in_game") or obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
        return False
    return not any(critter.get("hostile") and not critter.get("dead") for critter in obs.get("critters", []))


def armor_rating(item):
    """How much an armor protects from ordinary damage, as one number:
    harder to hit, a share of each hit taken off, and points taken off."""
    return item.get("ac", 0) + item.get("dr", 0) + 5 * item.get("dt", 0)


def dress(bridge, obs, cfg, log):
    """Puts on the best armor the character carries. Returns what was done."""
    if not (cfg.get("habits") or {}).get("wear_best_armor", True) or not _quiet(obs):
        return []
    armors = [item for item in obs["player"].get("inventory", []) if item.get("type") == "armor"]
    if not armors:
        return []
    worn = next((item for item in armors if item.get("equipped") == "armor"), None)
    best = max(armors, key=lambda item: (armor_rating(item), item.get("value", 0)))
    if worn is not None and armor_rating(best) <= armor_rating(worn):
        return []
    before = obs["player"].get("ac", 0)
    answer = bridge.call("equip", item=best["pid"])
    log("    nawyki: equip item=%d%s" % (best["pid"], "" if answer.get("ok") else " (nieudane: %s)" % answer.get("error")))
    if not answer.get("ok"):
        return []
    after = bridge.observe(map=False)
    return ["put on %s instead of %s (armor class %d -> %d)" % (best["name"], worn["name"] if worn else "nothing", before, after["player"].get("ac", before))]


def rearm(bridge, obs, cfg, log):
    """The best weapon back in hand, and loaded. Returns what was done."""
    done = []
    player = obs["player"]
    holding = (player.get("attack") or {}).get("with", "unarmed")
    # The next fight most likely starts at a distance.
    # (Never a grenade: what explodes is taken in hand for one throw, by the
    # combat code, when the enemy is far enough.)
    options = combat.scored_weapons(player, True, float((cfg.get("combat") or {}).get("ranged_bias", 1.6)), nearest=0)
    best = max(options, key=lambda option: option["score"])
    if best["pid"] is not None and best["name"] != holding:
        answer = bridge.call("equip", item=best["pid"])
        log("    nawyki: equip item=%d%s" % (best["pid"], "" if answer.get("ok") else " (nieudane: %s)" % answer.get("error")))
        if answer.get("ok"):
            done.append("%s back in hand" % best["name"])
            player = bridge.observe(map=False)["player"]
            holding = (player.get("attack") or {}).get("with", "unarmed")

    gun = next((item for item in player.get("inventory", []) if item["name"] == holding and (item.get("weapon") or {}).get("ammo_max")), None)
    if gun is not None:
        weapon = gun["weapon"]
        spare = any(item.get("type") == "ammo" and item.get("caliber") == weapon.get("caliber") for item in player["inventory"])
        if weapon.get("ammo", 0) < weapon["ammo_max"] and spare:
            answer = bridge.call("reload")
            log("    nawyki: reload%s" % ("" if answer.get("ok") else " (nieudane: %s)" % answer.get("error")))
            if answer.get("ok"):
                loaded = next((item["weapon"].get("ammo", 0) for item in bridge.observe(map=False)["player"]["inventory"]
                               if item["name"] == holding and item.get("weapon")), weapon.get("ammo", 0))
                done.append("%s reloaded (%d of %d)" % (holding, loaded, weapon["ammo_max"]))
    return done


def search_bodies(bridge, obs, cfg, search, log):
    """Takes what the dead nearby carry. `search(body_id)` walks up to a body
    and empties it, returning (ok, text). Returns what was done."""
    settings = cfg.get("habits") or {}
    radius = int(settings.get("loot_radius", 20))
    bodies = sorted((critter for critter in obs.get("critters", [])
                     if critter.get("dead") and critter.get("items") and not critter.get("party_member") and critter["dist"] <= radius),
                    key=lambda critter: critter["dist"])
    done = []
    for body in bodies[:int(settings.get("loot_bodies", 6))]:
        ok, text = search(body["id"])
        log("    nawyki: search #%d %s -> %s" % (body["id"], body["name"], text[:160]))
        if ok and "take:" in text:
            done.append("searched %s: took %s" % (body["name"], text.split("take:", 1)[1].strip().rstrip(".")[:120]))
        if not _quiet(bridge.observe(map=False)):
            break  # something new is going on
    return done


def after_fight(bridge, obs, cfg, search, log):
    """Once a fight is won and nobody hostile is in sight."""
    settings = cfg.get("habits") or {}
    if not _quiet(obs):
        return []
    done = []
    if settings.get("rearm_after_fight", True):
        done += rearm(bridge, obs, cfg, log)
    if settings.get("loot_after_fight", True):
        done += search_bodies(bridge, obs, cfg, search, log)
    return done
