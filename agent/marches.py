"""Short marches: the road through country where an ambush was lost.

On the world map the game rolls for an ambush when a full day of unbroken
walking is done, with the table of encounters of the place the party stands
on then, and it counts the day anew each time the world map is entered. A
party that camps before the day is out (steps down onto the ground it stands
on and comes back) is never rolled for.

Fights on the road are wanted where they can be won: they pay experience and
loot. So nothing changes until one is lost, by a death or by a flight on bad
odds. The country that fight was drawn from is remembered, and from then on
code walks it in short marches: the bridge halts the party one step short of
the day's roll there, and a camp starts the day anew.
"""

DEFAULTS = {
    "enabled": True,
    "camps_per_order": 8,   # camps made within one travel order before the pilot is asked again
}


# The maps a meeting on the road is fought on, by the name the game gives
# them. A map with no town of its own is not yet the road: the farm of a
# quest (HUBMIS1, "Hub") has none either, and three deaths there put the
# country round the Hub on the list of roads to shun.
ROAD_MAPS = ("Desert", "Coast", "City Ruins", "Mountains", "Mountain", "Cavern", "Caves")


def on_the_road(game_map):
    """Whether a map is one of the road's: no town, a table of encounters, and a name of open country."""
    game_map = game_map or {}
    return not game_map.get("town") and game_map.get("encounter_table") is not None and game_map.get("name") in ROAD_MAPS


def settings(cfg):
    merged = dict(DEFAULTS)
    given = (cfg or {}).get("marches")
    if isinstance(given, dict):
        merged.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
    return merged


def book(state):
    kept = state.setdefault("marches", {})
    kept.setdefault("shun", [])   # {"table", "why", "near", "step"}: country not to be caught in again
    return kept


def shunned(state, cfg=None):
    """The tables of encounters whose country is walked in short marches."""
    if state is None or not settings(cfg)["enabled"]:
        return []
    return sorted(set(int(entry["table"]) for entry in book(state)["shun"]))


def fight_started(state, obs):
    """Remembers where a fight on the road began: the table its ambush was
    drawn from is on the map of the place, and gone once the party is dead."""
    game_map = obs.get("map") or {}
    kept = book(state)
    kept["fight"] = None
    if not on_the_road(game_map):
        return
    towns = [town for town in (obs.get("travel") or {}).get("towns", []) if town.get("hours") is not None]
    kept["fight"] = {"table": int(game_map["encounter_table"]), "map": game_map.get("file"), "step": state.get("step", 0),
                     "near": min(towns, key=lambda town: town["hours"])["name"] if towns else "",
                     "enemies": sorted(set(critter["name"] for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")))[:4]}


def fight_over(state, cfg, died, fled_on_odds):
    """A fight has ended. When it was a fight on the road and it was lost,
    the country it was drawn from is shunned from now on. Returns a line
    about it, or None."""
    kept = book(state)
    fight, kept["fight"] = kept.get("fight"), None
    if not fight or not settings(cfg)["enabled"] or not (died or fled_on_odds):
        return None
    if any(int(entry["table"]) == fight["table"] for entry in kept["shun"]):
        return None
    near = fight.get("near") or ""
    why = "%s by %s" % ("a death" if died else "a flight on bad odds", ", ".join(fight.get("enemies") or []) or "an ambush")
    kept["shun"].append({"table": fight["table"], "why": why, "near": near, "step": state.get("step", 0)})
    return "the ambush on the road was lost (%s): from now on code walks that country%s in short marches and is not caught there again" % (
        why, " (near %s)" % near if near else "")


def text(state, cfg=None):
    """What the models are told about it, or None."""
    if state is None or not settings(cfg)["enabled"]:
        return None
    entries = book(state)["shun"]
    if not entries:
        return None
    where = "; ".join("%s%s" % (("near %s: " % entry["near"]) if entry.get("near") else "", entry.get("why", "an ambush lost")) for entry in entries[-4:])
    return ("ROAD: in country where an ambush was lost (%s) code walks in short marches - a camp before each full day of walking is done - "
            "and meets nobody there: the game rolls for an ambush only once a full day of unbroken walking is done. "
            "travel_to does it by itself; elsewhere the road is walked as before and its fights are fought." % where)


def camp(bridge):
    """Down onto the ground the party stands on and back to the world map.
    Returns (ok, what was in the way)."""
    answer = bridge.call("enter")
    if not answer.get("ok"):
        return False, "the party could not step down from the world map (%s)" % answer.get("error", "?")
    for _ in range(3):
        obs = bridge.observe()
        if obs.get("mode") == "worldmap":
            return True, ""
        if obs.get("mode") != "map" or (obs.get("map") or {}).get("town"):
            return False, "the camp did not go as planned: the screen is '%s'" % obs.get("mode")
        company = [critter["name"] for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")]
        if company:
            return False, "somebody hostile is at the camp: %s" % ", ".join(sorted(set(company))[:4])
        exits = [way for area in obs.get("areas", []) for way in area.get("exits", []) if way.get("to") == "world map"]
        if not exits:
            return False, "no way back to the world map is in sight from the camp"
        bridge.call("move_to", tile=min(exits, key=lambda way: way.get("hexes", way.get("dist", 0)))["tile"], max_ms=60000)
    obs = bridge.observe(map=False)
    return obs.get("mode") == "worldmap", "" if obs.get("mode") == "worldmap" else "the party did not get back to the world map from the camp"


def walk(bridge, order, state, cfg):
    """Gives a travel order (the arguments of the bridge's `travel`) and
    makes the camps it calls for. Returns (the bridge's last answer, camps
    made, a note for the pilot or '')."""
    tables = shunned(state, cfg)
    if tables:
        order = dict(order, shun=",".join(str(table) for table in tables))
    answer = bridge.call("travel", **order)
    camps = 0
    limit = int(settings(cfg)["camps_per_order"])
    while tables and answer.get("ok"):
        obs = bridge.observe(map=False)
        if obs.get("mode") != "worldmap" or not (obs.get("worldmap") or {}).get("camp_due"):
            break
        if camps >= limit:
            return answer, camps, "%d camp(s) made on the way; the walk is not over - give the order again" % camps
        ok, trouble = camp(bridge)
        if not ok:
            return answer, camps, "walking in short marches: %s" % trouble
        camps += 1
        answer = bridge.call("travel", **order)
    return answer, camps, ("walked in short marches through country where an ambush was lost: %d camp(s), nobody met" % camps) if camps else ""
