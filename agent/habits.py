"""What a player does without thinking, done by code: the best armor on,
after a fight that was won the best weapon back in hand and loaded and the
dead searched, and the night waited out before a town that is asleep.
(Skill books and healing are in medic.py.)"""

import combat
import medic
import render
import tools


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
    log("    habits: equip item=%d%s" % (best["pid"], "" if answer.get("ok") else " (failed: %s)" % answer.get("error")))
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
        log("    habits: equip item=%d%s" % (best["pid"], "" if answer.get("ok") else " (failed: %s)" % answer.get("error")))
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
            log("    habits: reload%s" % ("" if answer.get("ok") else " (failed: %s)" % answer.get("error")))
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
        log("    habits: search #%d %s -> %s" % (body["id"], body["name"], text[:160]))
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



def is_night(hour, settings):
    """(The game's own "rest until morning" ends at 06:00: a night that
    lasted longer than that here would be waited out a second time, for a
    whole day.)"""
    return hour >= int(settings.get("night_from", 1900)) or hour < min(600, int(settings.get("night_until", 600)))


def wait_for_morning(bridge, obs, cfg, log):
    """A town reached at night is asleep: its gate is shut, its shops are
    closed, nobody talks, and a guard who has said "come back in the
    morning" fights whoever walks on. A player waits for the morning, and so
    does code: on a map of a town where people live, when it is night and
    resting is possible. Returns what was done."""
    settings = cfg.get("habits") or {}
    if not settings.get("wait_for_morning", True) or not _quiet(obs):
        return []
    hour = obs["time"]["hour"]
    game_map = obs["map"]
    if not is_night(hour, settings) or not game_map.get("town") or not game_map.get("can_rest_here"):
        return []
    people = [critter for critter in obs.get("critters", []) if not critter.get("dead") and critter.get("can_talk") and not critter.get("party_member")]
    if not people:
        return []
    # With the water of Vault 13 all but gone there is no night to spare.
    left = render.water_hours(obs)
    if left is not None and left < 36:
        return []
    # On a countdown there is no night at all: the Cathedral above the
    # Master's lair is a town where people live, and the way out of his
    # 240 seconds leads through it.
    if medic.counted(obs) is not None:
        return []
    outcome = tools.rest({"until": "morning"}, {"bridge": bridge, "obs": obs})
    if not outcome.ok:
        log("    habits: no waiting for the morning here - %s" % outcome.text)
        return []
    return ["it was %s in a town where people live, and at night such a town is shut (gates, shops, nobody talks): waited for the morning - %s" % (
        render.clock(hour), outcome.text)]
