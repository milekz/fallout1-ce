"""Things the party does not need: where they go.

Throwing a thing away is throwing money away. A thing the character has no
use for goes, in this order:

1. to a companion it makes stronger (a better weapon than the one it fights
   with, ammunition for that weapon, stimpaks), or who has room to carry it
   to a trader;
2. to a trader: sold;
3. on the ground - only then, and the place is written down, so that the
   thing is fetched and sold when the party passes by with room in the bag.

The order is kept by code: `drop_item` is refused the first time, with what
the first two ways offer here and now; the same order again leaves the thing
on the ground and writes the place down (THINGS LEFT BEHIND).
"""

import os

import combat

DEFAULTS = {"enabled": True, "ask_again_within": 30, "shown": 8}


def settings(cfg):
    return dict(DEFAULTS, **((cfg or {}).get("spare") or {}))


def book(state):
    """What was left on the ground, and what was asked about not long ago."""
    kept = state.setdefault("left_behind", {})
    kept.setdefault("things", [])
    kept.setdefault("asked", {})
    return kept


def _place(obs):
    game_map = obs.get("map") or {}
    base = os.path.splitext(str(game_map.get("file", "")))[0].upper()
    return base, int(game_map.get("level", 0) or 0)


def _where(entry):
    name = entry.get("town") or entry.get("map_name") or entry["map"]
    text = "%s (%s)" % (name, entry["map"]) if name.upper() != entry["map"] else entry["map"]
    return "%s level %d, tile %s" % (text, entry["level"], entry["tile"])


def room(critter):
    """How many pounds more a companion can be given, or None when the game
    does not say."""
    if critter.get("carry_max") is None:
        return None
    return max(0, int(critter["carry_max"]) - int(critter.get("carry_weight", 0)))


def takers(obs, item):
    """The companions a thing can go to, best first: (critter, why). One it
    makes stronger comes before one that only carries it."""
    found = []
    weight = int(item.get("weight", 0) or 0)
    for critter in obs.get("critters", []):
        if not critter.get("party_member") or critter.get("dead"):
            continue
        free = room(critter)
        if free is not None and free < weight:
            continue
        gain = None
        unfit = False
        arms = combat.companion_arms(critter)
        weapon = item.get("weapon") or {}
        if weapon and weapon.get("dmg_max") is not None:
            # What a companion fights with is the game's choice, not ours: it
            # keeps what it holds, and it never draws what it cannot use. A
            # weapon makes it stronger only when the game says it can use it
            # (a Laser Rifle handed to one who fights with knives was counted
            # as her weapon, and she went on with the knife).
            fits = critter.get("weapons_of_yours_it_can_use")
            now = sum(arms.get("dmg") or (0, 0)) / 2.0
            new = (weapon.get("dmg_min", 0) + weapon["dmg_max"]) / 2.0
            if new > now * 1.15 and (fits is None or item.get("pid") in fits):
                gain = "it can use it, and it hits harder than the %s it fights with%s" % (
                    arms.get("name", "weapon"), " - but it keeps that in its hand: see YOUR COMPANIONS for what it would draw" if critter.get("holds") is not None else "")
            elif fits is not None and item.get("pid") not in fits:
                unfit = True
        elif item.get("type") == "ammo" or item.get("caliber") is not None:
            held = next((thing for thing in critter.get("carries", []) if thing.get("equipped") and (thing.get("weapon") or {}).get("caliber") is not None), None)
            if held is not None and held["weapon"]["caliber"] == item.get("caliber"):
                gain = "it is ammunition for the %s it fights with" % held["name"]
        elif item.get("pid") in combat.STIMPAK_PIDS and not any(thing.get("pid") in combat.STIMPAK_PIDS for thing in critter.get("carries", [])):
            gain = "it carries no stimpak"
        why = gain or ("it has room for %d lbs more" % free if free is not None else "it can carry it to a trader")
        if unfit:
            why += " - only to carry: it cannot fight with it"
        found.append((0 if gain else 1, -(free or 0), critter, why))
    found.sort(key=lambda entry: entry[:2])
    return [(critter, why) for _rank, _free, critter, why in found]


def traders(state, obs):
    """The traders worth naming: those of the town the party is in first."""
    town = ((obs.get("map") or {}).get("town") or "").lower()
    seen = list((state.get("traders") or {}).values())
    here = [entry for entry in seen if str(entry.get("town", "")).lower() == town and town]
    if here:
        return "here in %s: %s" % (here[0].get("town"), ", ".join(sorted(set(str(entry.get("name")) for entry in here))[:4]))
    towns = sorted(set(str(entry.get("town")) for entry in seen if entry.get("town")))
    if towns:
        return "the traders of " + ", ".join(towns[:5])
    return ""


def ask(state, cfg, obs, item, qty):
    """Whether a thing may be left on the ground now: (yes, text). The first
    order for a thing is refused with what else can be done with it; the same
    order again, within a while, is carried out."""
    conf = settings(cfg)
    if not conf["enabled"]:
        return True, ""
    kept = book(state)
    key = str(item["pid"])
    step = int(state.get("step", 0))
    before = kept["asked"].get(key)
    if before is not None and step - int(before) <= int(conf["ask_again_within"]):
        del kept["asked"][key]
        return True, ""
    kept["asked"][key] = step
    name = item.get("name", "the item")
    worth = int(item.get("value", 0) or 0) * qty
    lines = ["NOT LEFT ON THE GROUND YET - throwing %dx %s away is throwing%s away. In this order:" % (qty, name, " about %d caps" % worth if worth else " money")]
    who = takers(obs, item)
    if who:
        lines.append("1) a companion: " + "; ".join("give_item to #%d %s (%s)" % (critter["id"], critter["name"], why) for critter, why in who[:3]) + ".")
    else:
        lines.append("1) a companion: none here has room for it.")
    shops = traders(state, obs)
    lines.append("2) a trader: sell it%s." % (" - " + shops if shops else " (no trader is known yet)"))
    lines.append("3) only if neither is at hand and the weight stops the party: call drop_item again - the thing is left here and the place written down, "
                 "to be fetched and sold later.")
    return False, " ".join(lines)


def dropped(state, obs, item, qty, tile):
    """Writes down what was left on the ground, and where."""
    kept = book(state)
    base, level = _place(obs)
    game_map = obs.get("map") or {}
    for entry in kept["things"]:
        if entry["pid"] == item["pid"] and entry["map"] == base and entry["level"] == level and entry["tile"] == tile:
            entry["qty"] += qty
            entry["step"] = int(state.get("step", 0))
            return entry
    entry = {"pid": item["pid"], "name": item.get("name", "?"), "qty": qty, "value": int(item.get("value", 0) or 0), "weight": int(item.get("weight", 0) or 0),
             "map": base, "map_name": game_map.get("name") or base, "town": game_map.get("town") or "", "level": level, "tile": tile,
             "step": int(state.get("step", 0)), "date": (obs.get("time") or {}).get("date", "")}
    kept["things"].append(entry)
    return entry


def picked_up(state, obs, thing):
    """A thing taken from the ground again is no longer left behind. `thing`
    is the object as the state listed it before it was picked up."""
    kept = book(state)
    base, level = _place(obs)
    for entry in kept["things"]:
        if entry["map"] != base or entry["level"] != level or entry["tile"] != thing.get("tile"):
            continue
        if thing.get("pid") not in (None, entry["pid"]) or (thing.get("pid") is None and thing.get("name") != entry["name"]):
            continue
        entry["qty"] -= max(1, int(thing.get("qty", 1) or 1))
        if entry["qty"] <= 0:
            kept["things"].remove(entry)
        return entry
    return None


def text(state, cfg, obs):
    """THINGS LEFT BEHIND, for both models: what lies where, nearest first."""
    conf = settings(cfg)
    things = book(state)["things"]
    if not conf["enabled"] or not things:
        return None
    base, level = _place(obs) if obs.get("in_game") else ("", 0)
    here_tile = (obs.get("player") or {}).get("tile")
    town = ((obs.get("map") or {}).get("town") or "").lower() if obs.get("in_game") else ""

    def rank(entry):
        if entry["map"] == base and entry["level"] == level:
            return 0
        return 1 if town and str(entry.get("town", "")).lower() == town else 2

    lines = []
    for entry in sorted(things, key=lambda entry: (rank(entry), -entry["step"]))[:int(conf["shown"])]:
        line = "- %dx %s" % (entry["qty"], entry["name"])
        if entry.get("value"):
            line += " (about %d caps)" % (entry["value"] * entry["qty"])
        line += " at " + _where(entry)
        if rank(entry) == 0 and here_tile is not None:
            line += " - ON THIS MAP, %d hexes from you" % combat.hexes(here_tile, entry["tile"])
        elif rank(entry) == 1:
            line += " - in this town"
        lines.append(line)
    more = len(things) - len(lines)
    return ("THINGS LEFT BEHIND (dropped to lighten the load; each is money: fetch it with pick_up when the party passes by with room in the bag, "
            "give it to a companion with room, or carry it to a trader):\n%s%s" % ("\n".join(lines), "\n- and %d more" % more if more > 0 else ""))
