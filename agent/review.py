"""The long look: every hundred decisions the plan itself is judged, by numbers.

The strategist is asked every few decisions, sees the last sixty actions in
short and remembers nothing in between. Two alarms watch for a team that has
stopped moving: fifteen decisions with no progress at all, eighty with no
gain at all. Neither sees a team that is busy and gains a little all the
time while the thing it plays for comes no nearer: one game circled between
towns for nine hundred decisions that way, a rat fight here and a talk there
keeping both alarms quiet.

So every hundred decisions code draws up what the hundred brought, in
numbers it has counted itself - levels, armour, weapons, tasks taken and
finished, companions, deaths, days of the game, where the decisions went,
what failed, and how the odds against the places that have beaten a party
moved - and the model is asked to judge the hundred as a whole and to put
the plan right. What it concluded is shown to the strategist until the next
look. The numbers are code's, not the model's own account of itself: a model
asked how it has been doing finds that it has been doing well.
"""

import combat
import marches

DEFAULTS = {
    "enabled": True,
    "every": 100,     # decisions between two looks
    "retry_after": 20,  # decisions before a look that could not be taken is tried again
}


def settings(cfg):
    merged = dict(DEFAULTS)
    given = (cfg or {}).get("review")
    if isinstance(given, dict):
        merged.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
    return merged


def book(state):
    kept = state.setdefault("review", {})
    kept.setdefault("tally", {"places": {}, "tools": {}, "failed": 0, "fights": 0, "lost": 0, "loads": 0})
    return kept


def snapshot(obs, state, before=None):
    """What the party is at this moment, as far as it can be counted."""
    player = obs["player"]
    arms = [option for option in combat.weapon_options(player) if option["usable"] and option["pid"] is not None and not option.get("blast")]
    friends = sorted(critter["name"] for critter in combat.companions(obs, radius=99)) if obs.get("mode") == "map" else list((before or {}).get("friends") or [])
    return {"step": state.get("step", 0), "date": (obs.get("time") or {}).get("date", ""), "day": (obs.get("time") or {}).get("days_played", 0),
            "level": player.get("level", 1), "xp": player.get("xp", 0), "next": player.get("next_level_xp", 0), "max_hp": player.get("max_hp", 0),
            "caps": player.get("caps", 0), "armor": player.get("armor") or "none", "weapon": max(arms, key=lambda option: option["rating"])["name"] if arms else "bare hands",
            "stimpaks": sum(item["qty"] for item in player.get("inventory", []) if item["pid"] in combat.STIMPAK_PIDS), "friends": friends,
            "quests": dict(("%s: %s" % (quest.get("location", "?"), quest.get("text", "?")), bool(quest.get("completed"))) for quest in obs.get("quests") or []),
            "deaths": sum(len(steps) for steps in (state.get("deaths") or {}).values()),
            "odds": dict((key, [place.get("place", key), place.get("win", 0)]) for key, place in ((state.get("strength") or {}).get("places") or {}).items()),
            "stops": len(state.get("stops") or []), "changes": len(state.get("route_changes") or [])}


def where(obs, town):
    """The name the count of decisions files a place under: its town, else
    the road, else what the map calls itself (the farm of a quest)."""
    if town:
        return town
    if not obs.get("in_game"):
        return "menus"
    if obs.get("mode") == "worldmap":
        return "the road"
    game_map = obs.get("map") or {}
    return "the road" if marches.on_the_road(game_map) else (game_map.get("name") or "the road")


def decision(state, where, tool, ok):
    """One decision of the pilot's: where it was made, with what tool, whether it worked."""
    tally = book(state)["tally"]
    tally["places"][where] = tally["places"].get(where, 0) + 1
    tally["tools"][tool] = tally["tools"].get(tool, 0) + 1
    if not ok:
        tally["failed"] += 1
    if tool == "load_game" and ok:
        tally["loads"] += 1


def fight(state, lost):
    tally = book(state)["tally"]
    tally["fights"] += 1
    if lost:
        tally["lost"] += 1


def due(state, cfg, obs):
    """Whether it is time for the long look. The first call only marks where the count starts."""
    options = settings(cfg)
    if not options["enabled"] or not obs.get("in_game") or obs.get("mode") not in ("map", "worldmap", "townmap") or (obs.get("combat") or {}).get("active"):
        return False
    kept = book(state)
    if not kept.get("mark"):
        kept["mark"] = snapshot(obs, state)
        return False
    return state.get("step", 0) - kept["mark"]["step"] >= max(10, int(options["every"])) and state.get("step", 0) >= kept.get("not_before", 0)


def put_off(state, cfg):
    """The look could not be taken (no answer): tried again a little later."""
    book(state)["not_before"] = state.get("step", 0) + int(settings(cfg)["retry_after"])


def _many(counts, limit=6):
    return ", ".join("%s %d" % (name, count) for name, count in sorted(counts.items(), key=lambda pair: -pair[1])[:limit])


def ledger(state, obs):
    """The hundred in numbers. Returns (lines, the snapshot of now)."""
    kept = book(state)
    then, tally = kept["mark"], kept["tally"]
    now = snapshot(obs, state, then)
    count = now["step"] - then["step"]
    lines = ["THE LAST %d DECISIONS IN NUMBERS (decisions %d to %d; %s to %s: %d day(s) of the game) - counted by code:" % (
        count, then["step"] + 1, now["step"], then["date"] or "?", now["date"] or "?", max(0, now["day"] - then["day"]))]
    grown = "level %d -> %d" % (then["level"], now["level"]) if now["level"] != then["level"] else "level %d, no new level" % now["level"]
    lines.append("  - %s; experience %+d (now %d, the next level at %d); hit points %d -> %d" % (grown, now["xp"] - then["xp"], now["xp"], now["next"], then["max_hp"], now["max_hp"]))

    def changed(label, key):
        return "%s: %s" % (label, now[key]) + (" (no change)" if now[key] == then[key] else " (was %s)" % then[key])

    lines.append("  - %s; %s; caps %d -> %d; stimpaks %d -> %d" % (changed("armour worn", "armor"), changed("best weapon carried", "weapon"),
                                                                 then["caps"], now["caps"], then["stimpaks"], now["stimpaks"]))
    gone = [name for name in then["friends"] if name not in now["friends"]]
    come = [name for name in now["friends"] if name not in then["friends"]]
    lines.append("  - companions: %s%s%s" % (", ".join(now["friends"]) or "none", "; LOST: " + ", ".join(gone) if gone else "", "; joined: " + ", ".join(come) if come else ""))
    taken = [name for name in now["quests"] if name not in then["quests"]]
    done = [name for name, finished in now["quests"].items() if finished and not then["quests"].get(name)]
    lines.append("  - tasks finished: %s; tasks taken: %s; still open: %d" % ("; ".join(done[:5]) or "none", "; ".join(name for name in taken[:5] if name not in done) or "none",
                                                                     sum(1 for finished in now["quests"].values() if not finished)))
    lines.append("  - fights %d (%d lost or run from); deaths %d; saves loaded %d" % (tally["fights"], tally["lost"], now["deaths"] - then["deaths"], tally["loads"]))
    lines.append("  - where the decisions went: %s" % (_many(tally["places"]) or "nowhere"))
    lines.append("  - what was done: %s; failed or refused: %d of %d" % (_many(tally["tools"], 8) or "nothing", tally["failed"], sum(tally["tools"].values())))
    stops = (state.get("stops") or [])[max(0, then["stops"] - 1):]
    if stops:
        lines.append("  - stops of the route: " + "; ".join("%s (%d decisions; came for: %s%s)" % (
            stop.get("town", "?"), max(1, stop.get("step_out", now["step"]) - max(stop.get("step_in", 0), then["step"])), str(stop.get("came_for") or "?")[:90],
            "; brought: " + str(stop["outcome"])[:110] if stop.get("outcome") else "") for stop in stops[-5:]))
    lines.append("  - the route was changed %d time(s)" % (now["changes"] - then["changes"]))
    moved = []
    for key, (place, win) in sorted(now["odds"].items()):
        before = (then["odds"].get(key) or [place, None])[1]
        moved.append("%s win %s%d%%" % (place, "%d%% -> " % round(before * 100) if before is not None else "", round(win * 100)))
    if moved:
        lines.append("  - the odds against what has beaten a party (STRENGTH): " + "; ".join(moved))
    return lines, now


def reason(lines):
    """What the model is asked."""
    return ("THE LONG LOOK. Every hundred decisions the plan itself is judged - by what the hundred brought, not by how busy the team was.\n" + "\n".join(lines) +
            "\nJudge the hundred as a whole. In the assessment (four to six sentences this time) say what of it paid - levels, armour, weapons, tasks finished, "
            "odds that rose - and what was time lost: walks that brought nothing, a thing looked for that cannot be had, the same try made again and again, "
            "decisions spent where nothing was to be gained. Say whether at this pace the party gets fit for the strongholds, and name the one thing that would move "
            "the odds most now. Then put the plan and the notes right by it: drop what did not pay, put first what moves the odds, and write into notes the "
            "conclusions that must outlast this answer. Change the course in \"route\" only if these numbers show that the course itself is wrong, and say which "
            "number in \"change\". The advice is, as always, the next concrete steps.")


def taken(state, now, assessment, model):
    """The look was taken: its conclusion is kept, and the count starts anew."""
    kept = book(state)
    kept["last"] = {"step": now["step"], "from": kept["mark"]["step"] + 1, "assessment": str(assessment or "")[:900], "model": model}
    kept["mark"] = now
    kept["tally"] = {"places": {}, "tools": {}, "failed": 0, "fights": 0, "lost": 0, "loads": 0}
    kept.pop("not_before", None)


def text(state, cfg):
    """What the strategist is shown between two looks, or None."""
    if not settings(cfg)["enabled"]:
        return None
    kept = (state or {}).get("review") or {}
    last = kept.get("last")
    if not last or not last.get("assessment"):
        return None
    every = max(10, int(settings(cfg)["every"]))
    return ("THE LONG LOOK at decisions %d to %d (taken %d decision(s) ago; the next at decision %d) found: %s\n"
            "  Your plan stands on it: do not go back to what it found to be time lost." % (
                last["from"], last["step"], state.get("step", 0) - last["step"], kept.get("mark", last)["step"] + every, last["assessment"]))
