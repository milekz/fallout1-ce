"""Turns a bridge observation into the text the models read, and compares two
observations to tell what an action changed."""
import math

SKILL_ORDER = ["small_guns", "big_guns", "energy_weapons", "unarmed", "melee_weapons", "throwing", "first_aid", "doctor",
               "sneak", "lockpick", "steal", "traps", "science", "repair", "speech", "barter", "gambling", "outdoorsman"]

MAP_LEGEND = "@ you, # wall/obstacle, . floor, + closed door, / open door, E exit, c critter, H hostile, x corpse, C container, i item, > stairs/ladder/elevator, * usable object"

CONTROLS = {
    "inventory": "This is the inventory screen. Close it with close_screen.",
    "pipboy": "This is the Pip-Boy. Close it with close_screen.",
    "automap": "This is the automap. Close it with close_screen.",
    "options": "This is the options menu. Close it with close_screen.",
    "skilldex": "This is the skilldex. Close it with close_screen.",
    "character_editor": "This is the character screen. Close it with press_key 'enter' (done) or close_screen.",
    "loadsave": "This is the save/load screen. press_key up/down picks a slot, 'enter' confirms, 'escape' cancels.",
    "message_box": "A message box is open. confirm (Enter/Yes) or cancel (Escape/No).",
    "death": "The character is dead. press_key 'escape' to continue to the main menu.",
    "credits": "press_key 'escape' to leave.",
    "endgame": "press_key 'escape' to continue.",
    "quantity": "A quantity picker is open. press_key 'enter' accepts.",
    "loot": "This is a container screen. close_screen closes it.",
    "steal": "Pick what to take (or plant), one kind of item per move, or close_screen to step away. If you are caught the owner usually attacks.",
    "use_item_on": "Pick-an-item screen. close_screen cancels.",
    "elevator": "Elevator panel: press_key '1'..'4' picks a floor, 'escape' cancels.",
}


# The lift was reached with the enemy a step behind: the panel is open and the
# fight is not over. Closing the panel is walking back into it.
LIFT_IN_A_FIGHT = ("A FIGHT IS STILL ON: the enemies stand right outside this lift, and the panel opened in the middle of it. 'escape' puts the character "
                   "back among them, in their reach. Pick a floor NOW with press_key - any other floor takes the character out of the fight - and heal "
                   "there, not here.")


# A lift has no button on the map: the panel comes up when the character
# stands in the car. The models used the door over and over (it only opens and
# shuts) and looked for a panel among the objects.
LIFT_DOOR = (", THE LIFT: use(id=%d) does it all - walks there, opens the door, steps into the car - and the panel with the floors comes up "
             "(screen 'elevator', where press_key picks the floor). Nothing else on the map works a lift")


def lift_floors_text(floors, out=None):
    """Where the floors of a lift lead, by the game's own table of lifts.
    `out` is the floor that is the way to the world map, when known."""
    parts = []
    for floor in floors:
        if floor.get("here"):
            parts.append("'%s' is this floor" % floor["key"])
        else:
            parts.append("'%s' -> %s%s" % (floor["key"], floor["to"], " (THE WAY OUT to the world map)" if out is not None and floor["key"] == out else ""))
    return "; ".join(parts)


def _out_key(obs, atlas, floors):
    """The key of the floor a lift is to be ridden to for the world map, or
    None: the first step of the way out, when that step is this lift."""
    game_map = obs.get("map") or {}
    steps = atlas.way_out(game_map.get("file"), game_map.get("level")) if atlas is not None and game_map.get("file") else None
    if not steps or steps[0].get("via") != "lift":
        return None
    first = steps[0]
    return next((floor["key"] for floor in floors if floor["key"] == first.get("key") and floor.get("file") == first.get("file")
                 and floor.get("level") == first.get("level") and not floor.get("here")), None)


def lift_panel(obs, atlas=None):
    """The panel of a lift, as the game shows it: its floors, where each of
    them leads and where the car stands."""
    panel = obs.get("elevator") or {}
    keys = panel.get("keys") or []
    if not keys:
        return CONTROLS["elevator"]
    here = panel.get("here")
    others = [key for key in keys if key != here]
    floors = panel.get("floors") or []
    if floors:
        # The game's table of lifts tells where each key rides to: the way
        # out of a bunker was looked for along the walls of a level whose
        # only way off was a key of this panel.
        return ("Lift panel. WHERE EACH KEY RIDES TO (the game's own table): %s. press_key %s rides there; 'escape' closes the panel and leaves "
                "the character in the car on this floor, having gone nowhere." % (
                    lift_floors_text(floors, _out_key(obs, atlas, floors)), " or ".join("'%s'" % key for key in others) if others else "a floor"))
    return "Lift panel: this lift has the floors %s%s. press_key %s rides there; 'escape' closes the panel and leaves the character in the car%s." % (
        ", ".join("'%s'" % key for key in keys),
        " and the car stands at '%s' now" % here if here else "",
        " or ".join("'%s'" % key for key in others) if others else "a floor",
        " on this floor" if here else "")


def way_out_text(obs, atlas):
    """One line for the map screen: the way from this level to the world
    map over the ways off a level that the game's files tell, when the level
    has no exit tile of its own to it. A level of a bunker has none - its
    way out is a floor of a lift - and the models walked its walls for an
    exit tile that is not there, visit after visit."""
    game_map = obs.get("map") or {}
    if atlas is None or not game_map.get("file"):
        return None
    steps = atlas.way_out(game_map["file"], game_map.get("level"))
    if not steps or len(steps) < 2:
        return None  # not known, or the exit is on this very level: the AREAS lines give its tile
    parts = []
    for index, step in enumerate(steps):
        there = "" if index == 0 else "there "
        if step.get("file") in atlas.OUTSIDE:
            parts.append("%sthe EXIT tile to %s (the AREAS lines of that map give its tile)" % (there, "the world map" if step["file"] == "*world" else "the town map / world map"))
            break
        target = atlas.place_name(step["file"], step["level"])
        via = step.get("via")
        if via == "lift":
            door = None
            if index == 0:
                doors = [obj for obj in obs.get("objects", []) if any(
                    floor.get("key") == step.get("key") and floor.get("file") == step["file"] and floor.get("level") == step["level"] and not floor.get("here")
                    for floor in obj.get("lift_floors") or [])]
                door = min(doors, key=lambda obj: obj.get("dist", 0)) if doors else None
            if door is not None:
                parts.append("the lift behind door #%d (%d hexes %s): use(id=%d), then press_key '%s' -> %s" % (
                    door["id"], door.get("dist", 0), door.get("dir", "?"), door["id"], step["key"], target))
            else:
                parts.append("%sthe lift that has the floor '%s': use its door, then press_key '%s' -> %s" % (there, step["key"], step["key"], target))
        elif via == "exit":
            tile = None
            if index == 0:
                tile = next((exit_info["tile"] for area in obs.get("areas", []) for exit_info in area.get("exits", [])
                             if _base(exit_info.get("to_file") or "") == step["file"]), None)
            parts.append("%sthe EXIT tile to %s%s" % (there, target, ": go_to(tile=%d)" % tile if tile is not None else ""))
        else:
            parts.append("%sthe %s to %s" % (there, "stairs" if via == "stairs" else "ladder", target))
    return ("THE WAY OUT TO THE WORLD MAP from this level, by the game's files (this level has NO exit tile of its own to it - do not look for one "
            "along its walls): " + "; ".join("%d) %s" % (number + 1, part) for number, part in enumerate(parts)) + ".")


def way_off(obj):
    """A way off the level: stairs, a ladder, a lift."""
    return obj.get("kind") in PASSAGES or (obj.get("kind") == "door" and bool(obj.get("lift")))


def ammo_rounds(item):
    """The rounds in an ammunition item: all its boxes together."""
    if "rounds_total" in item:
        return item["rounds_total"]
    return item.get("qty", 1) * max(1, item.get("rounds", 1))


def clock(hour):
    return "%02d:%02d" % (hour // 100, hour % 100)


def water_hours(obs):
    """Game hours until Vault 13 runs dry and the game ends with it; None
    when no such clock is running (the Water Chip is back, or this is not
    the game). The count drops by one at every midnight, and the midnight
    that makes it zero is the end."""
    days = obs.get("vault_water_days_left")
    hour = (obs.get("time") or {}).get("hour")
    if days is None or hour is None:
        return None
    return max(0.0, (days - 1) * 24 + 24 - (hour // 100 + (hour % 100) / 60.0))


def trip_hours(obs, town=None, x=None, y=None):
    """Game hours a walk across the world map takes from where the party
    stands: to a town as the game itself counts it (a town of the `travel`
    list), to a point at least this long (open desert all the way). None
    when the game did not say."""
    travel = obs.get("travel") or {}
    if town is not None:
        return next((entry.get("hours") for entry in travel.get("towns", []) if entry.get("index") == town.get("index")), None)
    if x is None or y is None or not travel.get("steps_per_day"):
        return None
    return max(abs(x - travel.get("x", x)), abs(y - travel.get("y", y))) * 24.0 / travel["steps_per_day"]


COMPASS = ("east", "south-east", "south", "south-west", "west", "north-west", "north", "north-east")


def compass(dx, dy):
    """Which way a point lies that is `dx` to the east and `dy` to the south
    of here, in words; '' for the spot itself."""
    if not dx and not dy:
        return ""
    return COMPASS[int(round(math.atan2(dy, dx) / (math.pi / 4))) % 8]


def travel_line(obs):
    """How far every town on the map is, in days, which way it lies, and
    what the water of Vault 13 has to say about going there. None when there
    is nothing to tell."""
    travel = obs.get("travel") or {}
    towns = [town for town in travel.get("towns", []) if town.get("known")]
    if not towns:
        return None
    left = water_hours(obs)
    parts = []
    marks = set()
    for town in towns:
        there, home = town.get("hours", 0), town.get("hours_to_vault13", 0)
        way = compass(town["x"] - travel["x"], town["y"] - travel["y"]) if "x" in town and "x" in travel else ""
        if there <= 0:
            text = "%s you are here" % town["name"]
        else:
            text = "%s %.1f%s" % (town["name"], there / 24.0, " " + way if way else "")
        if home > 0:
            text += " (%.1f)" % (home / 24.0)
        if left is not None and there > 0 and there >= left:
            text += " TOO FAR"
            marks.add("TOO FAR: the water of Vault 13 ends before you get there, and the game with it.")
        elif left is not None and home > 0 and there + home >= left:
            text += " NO WAY BACK"
            marks.add("NO WAY BACK: you get there, but not from there to Vault 13 before the water ends.")
        parts.append(text)
    return "TRAVEL TIME on foot from where you are, in days%s (in brackets: from that town on to Vault 13): %s%s" % (
        ", and which way the town lies" if any("x" in town for town in towns) and "x" in travel else "",
        " | ".join(parts), "".join(". " + mark[:-1] for mark in sorted(marks, reverse=True)))


def _weapon_text(item, melee_damage):
    weapon = item.get("weapon") or {}
    dmg_max = weapon.get("dmg_max", 0)
    if weapon.get("range", 1) <= 2:
        dmg_max += melee_damage
    text = "%d-%d dmg, range %d, %d AP, %s %d%%" % (weapon.get("dmg_min", 0), dmg_max, weapon.get("range", 1), weapon.get("ap", 0),
                                                 weapon.get("skill", "?"), weapon.get("skill_level", 0))
    if "ammo_max" in weapon:
        text += ", ammo %d/%d" % (weapon.get("ammo", 0), weapon["ammo_max"])
    return text


def _span(minutes):
    minutes = max(0, int(minutes))
    if minutes >= 2 * 24 * 60:
        return "%d days" % round(minutes / (24 * 60.0))
    if minutes >= 120:
        return "%d hours" % round(minutes / 60.0)
    if minutes >= 60:
        return "1 h %d min" % (minutes - 60)
    return "%d min" % minutes


RADAWAY_TAKES = 150
PLACE_DOSE = 5


def radioactive_place(player, within=None):
    """Whether the game has dosed the character on this map from the place
    itself (the touch of a glowing ghoul in a fight is not a place); with
    `within`, only if the last dose is no older than that many game minutes."""
    dose = (player.get("rad") or {}).get("dose") or {}
    if within is not None and dose.get("minutes_ago", 0) > within:
        return False
    return bool(dose.get("here")) and not dose.get("in_fight") and dose.get("size", 0) >= PLACE_DOSE


def radiation_lines(player):
    """What the game does with the radiation count, as far as it concerns the
    character now. All of it is read from the game (the bridge's `rad`):
    nothing here is a guess. Two games of models took the fall of the count on
    a trip for a cure by travel (it was RadAway taken earlier) and died of
    the sickness three times."""
    rad = player.get("rad")
    count = player.get("radiation", 0)
    if not rad:
        return []
    # A radioactive place doses by the minute: a dose long past is no sign.
    hot = radioactive_place(player, within=15)
    if not (count or hot or rad.get("strikes") or rad.get("in_force")):
        return []

    levels = rad.get("levels") or []
    resistance = rad.get("resistance", 0)
    carried = {"radaway": 0, "rad-x": 0}
    for item in player.get("inventory", []):
        name = item.get("name", "").lower().replace(" ", "")
        for key in carried:
            if key.replace("-", "") in name.replace("-", ""):
                carried[key] += item.get("qty", 1)

    def taken(level):
        parts = ["%s -%d" % (key, value) for key, value in (level.get("takes") or {}).items()]
        return ", ".join(parts)

    def fate(value):
        level = None
        for entry in levels:
            if value >= entry["from"]:
                level = entry
        if level is None:
            return None, "nothing comes of it (under 100)"
        if level.get("kills"):
            return level, "DEATH (%s would fall under 1)" % level.get("by", "a main stat")
        return level, "a week with " + taken(level)

    lines = []
    head = "RADIATION: count %d, resistance %d%%." % (count, resistance)
    off = rad.get("coming_off", 0)
    if off:
        head += " RadAway already taken is still at work: %d more comes off within %s, leaving %d." % (off, _span(rad.get("coming_off_minutes", 0)), max(0, count - off))
    lines.append(head)

    strikes = rad.get("strikes")
    if strikes:
        if strikes.get("kills"):
            lines.append("  !! RADIATION SICKNESS STRIKES IN ABOUT %s AND KILLS. The game decided it at midnight; no medicine, rest or travel stops it now. "
                         "Only a save made before the dose does: load_game (back=1 for an older one) now saves the walk to the grave." % _span(strikes.get("in_minutes", 0)).upper())
        else:
            level = levels[strikes["level"] - 2] if 2 <= strikes.get("level", 0) <= len(levels) + 1 else None
            lines.append("  ! Radiation sickness strikes in about %s%s. Nothing stops it now; it lasts a week." % (
                _span(strikes.get("in_minutes", 0)), (": " + taken(level)) if level and taken(level) else ""))

    if rad.get("look_due"):
        to_midnight = rad.get("minutes_to_midnight", 0)
        then = count - off if off and rad.get("coming_off_minutes", 0) <= to_midnight else count
        level, what = fate(then)
        text = "  ! A dose has come since the game last looked: the count at midnight (in %s) decides. As things stand it will be %d then: %s." % (_span(to_midnight), then, what)
        kills_from = rad.get("kills_from") or 0
        if level is not None and not level.get("kills"):
            milder = [entry for entry in levels if entry["from"] < level["from"]]
            text += " Under %d it would be %s." % (level["from"], ("only " + taken(milder[-1])) if milder else "nothing")
        if level is not None and level.get("kills") and kills_from:
            need = -(-(then - (kills_from - 1)) // RADAWAY_TAKES)
            if carried["radaway"] >= need and to_midnight >= 240:
                text += " %d RadAway taken now bring it under %d in time (on a map code takes them by itself)." % (need, kills_from)
            else:
                text += (" To live it must be under %d by midnight: that is %d RadAway taken at least 4 hours before, and you carry %d. "
                         "If they cannot be had in time, load a save made before the dose (load_game): after midnight nothing stops the sickness." % (kills_from, need, carried["radaway"]))
        lines.append(text)

    in_force = rad.get("in_force")
    if in_force:
        lines.append("  Radiation sickness is in force (it took points off the main stats): they come back in %s." % _span(in_force.get("over_in_minutes", 0)))

    if hot:
        dose = rad.get("dose") or {}
        text = "  THIS PLACE IS RADIOACTIVE: the last dose came %s ago (size %d, your resistance lets %d%% through)." % (
            _span(dose.get("minutes_ago", 0)), dose.get("size", 0), max(0, 100 - resistance))
        if resistance >= 100:
            text += " Rad-X protects you in full%s." % (" for another %s" % _span(rad["shield_minutes"]) if rad.get("shield_minutes") else "")
        else:
            text += " Every minute of game time here adds to the count: no resting, waiting or slow skills here (code does none), and the shortest way to what you came for."
            if not carried["rad-x"]:
                text += " You carry no Rad-X."
        lines.append(text)

    scale = " | ".join("from %d: %s" % (entry["from"], "DEATH" if entry.get("kills") else (taken(entry) or "nothing")) for entry in levels)
    lines.append("  How it works: the count never falls with time, rest or travel - it is taken off by RadAway, %d a dose (25 at once, 50 after 2 hours, 75 after 4), or by a doctor who treats radiation. "
                 "The game looks at the count only at a midnight that follows a new dose, and the sickness comes 4 to 18 hours later. For this character, at worst, for a week: %s. "
                 "Two Rad-X are full protection for 24 hours (code takes them at the first dose of a radioactive place)." % (RADAWAY_TAKES, scale))
    return lines


def render_player(player, full=True):
    lines = []
    head = "YOU: %s, level %d, HP %d/%d, AC %d, AP %d, XP %d/%d" % (
        player["name"], player["level"], player["hp"], player["max_hp"], player["ac"], player["ap_max"], player["xp"], player["next_level_xp"])
    if player.get("poison"):
        head += ", POISONED %d" % player["poison"]
    if player.get("radiation"):
        head += ", RADIATION %d" % player["radiation"]
    if player.get("injuries"):
        head += ", " + ", ".join(player["injuries"])
    if player.get("sneaking"):
        head += ", sneaking"
    if player.get("stealth_on"):
        head += ", STEALTH BOY ON (the game halves the distance you are seen from, while it stays on and in a hand; a charge lasts a minute)"
    lines.append(head)
    special = player["special"]
    lines.append("SPECIAL: " + " ".join("%s %d" % (key, special[key]) for key in ("ST", "PE", "EN", "CH", "IN", "AG", "LK")))
    skills = player["skills"]
    lines.append("SKILLS: " + ", ".join("%s %d" % (name, skills[name]) for name in SKILL_ORDER if name in skills))
    lines.extend(radiation_lines(player))
    if not full:
        return lines

    def hand(name):
        value = player.get(name)
        return value if value else "empty"

    active = player.get("active_hand", "left")
    attack = player.get("attack") or {}
    lines.append("HANDS: left=%s, right=%s, active=%s | ARMOR: %s | attack now: %s, %d-%d dmg, range %d, %d AP" % (
        hand("left_hand"), hand("right_hand"), active, player.get("armor") or "none",
        attack.get("with", "?"), attack.get("dmg_min", 0), attack.get("dmg_max", 0), attack.get("range", 1), attack.get("ap_cost", 0)))
    modes = player.get("attack_modes") or []
    if len(modes) > 1 or any(mode.get("can_aim") for mode in modes):
        parts = []
        for mode in modes:
            text = "%s = %s, %d AP, range %d" % (mode["mode"], mode["kind"], mode.get("ap", 0), mode.get("range", 1))
            if mode["kind"] == "burst":
                text += ", %d rounds a burst" % mode.get("rounds", 0)
            text += ", can be aimed (+1 AP)" if mode.get("can_aim") else ", cannot be aimed"
            parts.append(text)
        lines.append("ATTACK MODES of the weapon in hand: " + "; ".join(parts))
    lines.append("CAPS: %d | WEIGHT: %d/%d" % (player.get("caps", 0), player.get("carry_weight", 0), player.get("carry_max", 0)))

    items = []
    for item in player.get("inventory", []):
        text = "%s x%d (pid %d, %s" % (item["name"], item["qty"], item["pid"], item.get("type", "?"))
        if item.get("type") == "ammo":
            # The count of an ammunition item is boxes; read as rounds it
            # makes a full bag look like the last few shots.
            text = "%s: %d rounds in %d box%s (pid %d, ammo" % (item["name"], ammo_rounds(item), item["qty"], "" if item["qty"] == 1 else "es", item["pid"])
        if item.get("type") == "weapon":
            text += ": " + _weapon_text(item, player.get("melee_damage", 0))
        if item.get("equipped"):
            text += ", in " + item["equipped"].replace("_", " ")
        if item.get("charges") is not None:
            # A thing that works on a charge: a Stealth Boy, a Geiger counter.
            text += ", %s, %d charge%s left" % ("SWITCHED ON" if item.get("on") else "off: use_item switches it on", item["charges"], "" if item["charges"] == 1 else "s")
        items.append(text + ")")
    lines.append("INVENTORY: " + ("; ".join(items) if items else "empty"))
    return lines


def _carried_text(critter):
    items = []
    for item in critter.get("carries", []):
        text = "%s x%d (pid %d" % (item["name"], item["qty"], item["pid"])
        weapon = item.get("weapon") or {}
        if "ammo_max" in weapon:
            text += ", ammo %d/%d" % (weapon.get("ammo", 0), weapon["ammo_max"])
        if item.get("equipped"):
            text += ", in hand" if item["equipped"] != "armor" else ", worn"
        items.append(text + ")")
    return "; ".join(items) if items else "nothing"


def companion_weapons_text(critter, player=None):
    """What the game says about the weapons in a companion's bag, in a few
    words: which of them it cannot fight with at all, what it would draw if
    its hands were empty, and which of the character's own weapons would
    make it stronger. Empty when the game does not say."""
    import combat
    can, cannot, draws = combat.companion_weapons(critter)
    if can is None:
        return ""
    text = ""
    arms = combat.companion_arms(critter)
    fits = set(critter.get("weapons_of_yours_it_can_use") or [])
    better = []
    for item in (player or {}).get("inventory", []):
        weapon = item.get("weapon") or {}
        if item.get("pid") in fits and weapon.get("dmg_max") is not None and item["name"] not in better \
                and weapon.get("dmg_min", 0) + weapon["dmg_max"] > (arms["dmg"][0] + arms["dmg"][1]) * 1.15:
            better.append(item["name"])
    if better:
        text += "; of YOUR weapons it could use, and they hit harder: %s" % ", ".join(better[:4])
    if cannot:
        text += "; CANNOT use the %s it carries (cargo for a trader)" % ", ".join(item["name"] for item, _why in cannot[:6])
    held = critter.get("holds")
    if held is not None and draws is not None and draws["pid"] != held:
        # Of all it carries the game would have it draw another weapon than
        # the one it holds - but it keeps what it holds.
        weapon = draws.get("weapon") or {}
        text += "; with empty hands it would draw %s (%d-%d)" % (draws["name"], weapon.get("dmg_min", 0), weapon.get("dmg_max", 0))
    return text


def _companion_line(critter, player=None):
    import combat
    arms = combat.companion_arms(critter)
    text = "#%d %s HP %d/%d, %d hexes %s | fights with %s (%d-%d dmg)" % (
        critter["id"], critter["name"], critter["hp"], critter["max_hp"], critter["dist"], critter["dir"],
        arms["name"], arms["dmg"][0], arms["dmg"][1])
    text += companion_weapons_text(critter, player)
    if critter.get("armor"):
        text += ", wears " + critter["armor"]
    if critter.get("carry_max") is not None:
        text += ", room for %d lbs more" % max(0, critter["carry_max"] - critter.get("carry_weight", 0))
    if critter.get("knocked_out"):
        text += " [knocked out]"
    if critter["hp"] < critter["max_hp"] * 0.5:
        text += " [BADLY HURT: heal with use_skill first_aid/doctor or use_item_on a stimpak]"
    return text + " | carries: " + _carried_text(critter)


def _combat_detail(critter):
    """Hit chances for every attack mode and body part (when the model fights)."""
    parts = []
    for name, numbers in sorted((critter.get("modes") or {}).items()):
        text = "%s %d%%" % (name, max(0, numbers.get("to_hit", 0)))
        if numbers.get("shot") and numbers["shot"] != "ok":
            text += " (%s)" % numbers["shot"].replace("_", " ")
        aimed = numbers.get("aimed") or {}
        if aimed:
            text += " [aimed: " + ", ".join("%s %d%%" % (spot, max(0, aimed[spot])) for spot in ("eyes", "head", "groin", "arms", "legs") if spot in aimed) + "]"
        if "burst_enemies" in numbers:
            also = numbers.get("burst_also_hits") or []
            text += " [burst also hits %d more enemies%s]" % (numbers["burst_enemies"], "; WOULD HIT " + ", ".join(also) if also else "")
        parts.append(text)
    return "; ".join(parts)


def _critter_line(critter, area_alias, combat, detail=False, note=None):
    told = note(critter) if note and not critter.get("dead") else None
    if told:
        return _critter_line(critter, area_alias, combat, detail) + " | " + told
    if critter.get("dead"):
        return "#%d %s (dead, %d items to search), %d hexes %s%s" % (
            critter["id"], critter["name"], critter.get("items", 0), critter["dist"], critter["dir"], area_alias(critter.get("area")))
    tags = []
    if critter.get("party_member"):
        tags.append("your companion")
    if combat:
        tags.append("HOSTILE" if critter.get("hostile") else "not fighting")
    if critter.get("knocked_out"):
        tags.append("knocked out")
    if critter.get("can_talk") and not combat:
        # The Overseer in his chair, a prisoner behind bars: the game lets the
        # player talk from a few hexes away, and the talk tool walks there.
        tags.append("can talk: from a few hexes away, no floor leads next to them" if critter.get("talk_area") and not critter.get("area") else "can talk")
    threat = critter.get("threat") or {}
    text = "#%d %s HP %d/%d, %d hexes %s%s" % (critter["id"], critter["name"], critter["hp"], critter["max_hp"],
                                             critter["dist"], critter["dir"], area_alias(critter.get("area") or critter.get("talk_area")))
    if tags:
        text += " [" + ", ".join(tags) + "]"
    text += " | your hit chance %d%%" % max(0, critter.get("to_hit", 0))
    if critter.get("shot") and critter["shot"] != "ok":
        text += " (%s)" % critter["shot"].replace("_", " ")
    if critter.get("blocked_by"):
        text += ", line of fire blocked by %s" % critter["blocked_by"]
    if detail and critter.get("hostile") and critter.get("modes"):
        text += " | " + _combat_detail(critter)
    text += " | it: %s, hits you %d%% for %d-%d" % (critter.get("weapon", "unarmed"), threat.get("to_hit_you", 0),
                                                  threat.get("dmg_min", 0), threat.get("dmg_max", 0))
    return text


# Heavier than this an "item" is furniture: nobody carries it away.
FURNITURE_LBS = 300


PASSAGES = ("stairs", "ladder_up", "ladder_down", "elevator")


def _base(map_file):
    return str(map_file).split(".")[0].upper()


def _exit_target(exit_info, here_file, seen):
    """Where an exit leads, with what the models need to judge it: a town
    map that has nothing to choose from, a part of the town not seen yet."""
    target = exit_info["to"]
    if exit_info.get("to_map") == -1 and "town_entrances" in exit_info:
        listed = [_base(name) for name in exit_info.get("town_entrance_maps", [])]
        others = [name for name in listed if name != _base(here_file)]
        if others:
            return "the town map (it lists the entrances %s) or the world map" % ", ".join(listed)
        return "the town map, which lists ONLY the entrance of this very map (no other part of the town can be chosen there), or the world map"
    if exit_info.get("to_file") and seen is not None and not any(str(place).startswith(_base(exit_info["to_file"]) + "/") for place in seen):
        target += ", NOT VISITED YET in this game"
    return target


def _object_line(obj, area_alias, learned=None, note=None, ground=None, lock=None):
    opens = lock(obj) if lock else None
    if opens:
        # A locked thing whose script tells what it opens to (see
        # knowledge/locks.json).
        return _object_line(obj, area_alias, learned, note, ground) + " - " + opens
    watched = ground(obj) if ground and not way_off(obj) else None
    if watched:
        # It stands where somebody's script watches by itself (see
        # knowledge/guards.json): said last, where it is read.
        return _object_line(obj, area_alias, learned, note) + " - " + watched
    kind = obj["kind"]
    told = note(obj) if note else None
    if told:
        # A thing the game's files know something about: what a skill used
        # on it may bring (see knowledge/things.json).
        return "#%d %s (%s), %d hexes %s%s - THE GAME'S FILES: %s" % (obj["id"], obj["name"], kind.replace("_", " "), obj["dist"], obj["dir"], area_alias(obj.get("area")), told)
    if kind == "item" and obj.get("weight", 0) >= FURNITURE_LBS:
        return "#%d %s (furniture: it cannot be picked up, searched or used), %d hexes %s%s" % (obj["id"], obj["name"], obj["dist"], obj["dir"], area_alias(obj.get("area")))
    # A ladder is named by the way it goes: "ladder up" was read as a way
    # down more than once.
    text = "#%d %s (%s" % (obj["id"], obj["name"], {"ladder_up": "goes UP, not down", "ladder_down": "goes DOWN, not up"}.get(kind, kind.replace("_", " ")))
    if kind == "door":
        text += ", open" if obj.get("open") else ", closed"
        if obj.get("locked"):
            text += ", LOCKED"
        if obj.get("lift"):
            text += LIFT_DOOR % obj["id"]
            if obj.get("lift_floors"):
                text += ". ITS FLOORS, by the game's own table: " + lift_floors_text(obj["lift_floors"])
    elif kind == "container":
        text += ", LOCKED" if obj.get("locked") else ""
        text += ", %d items inside" % obj.get("items", 0)
        if obj.get("script") and obj.get("watchers"):
            text += ", WATCHED by %s: somebody's, do not touch" % obj.get("watcher_name", "its owner")
    # Where a way leads: what using it showed counts for more than what its
    # data says, and a ladder that has told nothing yet is said to be unknown.
    known = learned(obj) if learned else None
    if known:
        text += ", " + known
    elif obj.get("leads_to"):
        text += ", leads to " + obj["leads_to"]
    elif kind in PASSAGES:
        text += ", where it leads is not known until it is used"
    text += "), %d hexes %s%s" % (obj["dist"], obj["dir"], area_alias(obj.get("area")))
    return text


def render(obs, world=None, opts=None):
    """The whole situation as text."""
    opts = opts or {}
    mode = obs["mode"]
    lines = ["SCREEN: " + mode.replace("_", " ")]

    def area_alias(area_id):
        if not area_id or world is None or "map" not in obs:
            return ""
        return ", area " + world.alias(obs["map"]["file"], obs["map"]["level"], area_id)

    def learned(obj):
        if world is None or "map" not in obs or obj.get("tile") is None:
            return None
        return world.way_text(obs["map"]["file"], obs["map"]["level"], obj["tile"])

    if obs.get("in_game"):
        game_map = obs["map"]
        when = obs["time"]
        lines.append("PLACE: %s (%s), level %d%s | DATE: %s %s, day %d of the journey" % (
            game_map.get("name", "?"), game_map["file"], game_map["level"],
            ", town: " + game_map["town"] if game_map.get("town") else "", when["date"], clock(when["hour"]), when["days_played"] + 1))
        if "vault_water_days_left" in obs:
            left = water_hours(obs)
            lines.append("VAULT 13 WATER: %d days left%s" % (
                obs["vault_water_days_left"],
                "" if left is None else ": the game is over at midnight %.1f days (%d hours) from now, wherever you are then" % (left / 24.0, left)))
        count = obs.get("countdown") or {}
        if isinstance(count.get("seconds_left"), int):
            # The game's own count, as its scripts keep it. It is game time:
            # what a person at the keyboard feels as "a few clicks" can be
            # half an hour of it.
            lines.append("COUNTDOWN: %d SECONDS OF GAME TIME LEFT before %s is destroyed with you inside - the game ends there and then, a lost game. "
                         "It is game time, not decisions: walking, doors, lifts and stairs cost seconds and a turn of a fight 5, but First Aid costs 1800, "
                         "the Doctor skill 3600, a rest or a book hours (none of these is done now: code does none and refuses them). Stimpaks cost "
                         "nothing. No talks that can be skipped, no looting, no detours, no saving: the shortest way out to the world map, now." % (
                             count["seconds_left"], count.get("place") or "this place"))
        distances = travel_line(obs)
        if distances:
            lines.append(distances)
        lines += render_player(obs["player"])
        quests = obs.get("quests") or []
        if quests:
            lines.append("QUESTS: " + "; ".join("[%s] %s%s" % (q["location"], q["text"], " (done)" if q["completed"] else "") for q in quests))
    elif "player" in obs:
        lines += render_player(obs["player"], full=False)

    if mode in ("map", "combat") and obs.get("in_game"):
        combat = obs["combat"]
        if combat.get("active"):
            lines.append("COMBAT: your turn, AP %d (+%d move only), turn %d" % (combat.get("ap", 0), combat.get("free_move", 0), combat.get("turn", 0)))

        here = obs.get("area")
        area_lines = []
        for area in obs.get("areas", []):
            alias = world.alias(obs["map"]["file"], obs["map"]["level"], area["id"]) if world else area["id"]
            text = "%s%s: %d hexes" % (alias, " (YOU ARE HERE)" if area.get("here") else ", %d hexes %s, tile %d" % (area.get("dist", 0), area.get("dir", "?"), area["tile"]), area["size"])
            if area.get("doors"):
                text += ", doors " + ", ".join("#%d" % door for door in area["doors"])
            for index, exit_info in enumerate(area.get("exits", [])):
                text += " | EXIT to %s: tile %d, %d hexes %s" % (
                    _exit_target(exit_info, obs["map"]["file"], opts.get("seen_maps")), exit_info["tile"], exit_info["dist"], exit_info["dir"])
            area_lines.append(text)
        if area_lines:
            lines.append("AREAS OF THIS MAP (rooms joined by doors):")
            lines += ["  " + text for text in area_lines]
        way_out = way_out_text(obs, opts.get("atlas")) if not combat.get("active") else None
        if way_out:
            lines.append(way_out)

        critters = obs.get("critters", [])
        limit = int(opts.get("max_critters", 14))
        friends = [c for c in critters if c.get("party_member") and not c.get("dead")]
        if friends:
            lines.append("YOUR COMPANIONS (they follow you and fight on their own; give_item / take_item move things between you; to make one wait, leave or change tactics, talk to it):")
            lines += ["  " + _companion_line(c, obs.get("player")) for c in friends]
        if opts.get("wear_lines") and not combat.get("active"):
            lines += opts["wear_lines"]
        if opts.get("hold_lines") and not combat.get("active"):
            lines += opts["hold_lines"]
        if critters:
            lines.append("CRITTERS (nearest first, %d in total):" % len(critters))
            lines += ["  " + _critter_line(c, area_alias, combat.get("active"), opts.get("combat_detail", False), opts.get("critter_note")) for c in critters[:limit]]
            # Somebody who takes a thing the character carries is worth
            # knowing about however far down the list he stands.
            takers = [c for c in critters[limit:] if opts.get("critter_note") and not c.get("dead") and opts["critter_note"](c)]
            if takers:
                lines.append("PEOPLE TO KEEP AWAY FROM, farther than that list reaches:")
                lines += ["  " + _critter_line(c, area_alias, combat.get("active"), False, opts["critter_note"]) for c in takers]
        else:
            lines.append("CRITTERS: none in sight")

        objects = obs.get("objects", [])
        limit = int(opts.get("max_objects", 24))
        if objects:
            lines.append("OBJECTS (nearest first, %d in total):" % len(objects))
            note = opts.get("thing_note")
            ground = opts.get("ground_note")
            lock = opts.get("lock_note")
            lines += ["  " + _object_line(o, area_alias, learned, note, ground, lock) for o in objects[:limit]]
            # A lock the files tell about is worth knowing however far it is.
            locked = [o for o in objects[limit:] if lock and not way_off(o) and lock(o)][:6]
            if locked:
                lines.append("THINGS ON THIS LEVEL THE GAME'S FILES TELL HOW TO OPEN OR WORK, farther than that list reaches:")
                lines += ["  " + _object_line(o, area_alias, learned, note, ground, lock) for o in locked]
            # The list is cut, and a way off the level is worth knowing about
            # however far it is: a lift at the other end of a vault level was
            # never seen in the list, and the level read as a dead end.
            far = [o for o in objects[limit:] if way_off(o)]
            if far:
                lines.append("WAYS OFF THIS LEVEL farther than that list reaches:")
                lines += ["  " + _object_line(o, area_alias, learned, None, None, lock) for o in far]
            # So is what is somebody's: a thing on ground a person's script
            # watches, a locker or a door that rings for its owner.
            owned = [o for o in objects[limit:] if ground and not way_off(o) and ground(o)][:8]
            if owned:
                lines.append("THINGS ON THIS LEVEL THAT ARE SOMEBODY'S (the game's files), farther than that list reaches:")
                lines += ["  " + _object_line(o, area_alias, learned, note, ground) for o in owned]
            # So is a thing that makes an item when a skill is used on it.
            things = [o for o in objects[limit:] if note and note(o)]
            if things:
                lines.append("THINGS ON THIS LEVEL A SKILL GETS SOMETHING FROM, farther than that list reaches:")
                lines += ["  " + _object_line(o, area_alias, learned, note) for o in things]

        opened = obs.get("open") or {}
        if opened:
            lines.append("FREE HEXES IN A STRAIGHT LINE: " + ", ".join("%s %d" % (key, opened[key]) for key in ("NW", "NE", "E", "SE", "SW", "W") if key in opened))

        if opts.get("ascii_map", True) and obs.get("ascii_map"):
            lines.append("MAP AROUND YOU, north is up (%s):" % MAP_LEGEND)
            lines += [line.rstrip() for line in obs["ascii_map"]]

    dialog = obs.get("dialog")
    if dialog and mode == "dialog":
        lines.append("CONVERSATION WITH: %s%s" % (dialog.get("npc", "?"), {
            True: " - this person TRADES: the barter tool opens the trade from here", False: " - this person does not trade (barter will not open)"}.get(dialog.get("trades"), "")))
        if dialog.get("last_choice_reaction"):
            lines.append("Their reaction to your last line: %s" % dialog["last_choice_reaction"])
        lines.append("THEY SAY: " + dialog.get("reply", "").strip())
        lines.append("YOUR OPTIONS:")
        for option in dialog.get("options", []):
            text = "  %d. %s" % (option["n"], option["text"].lstrip("* ").strip())
            extra = []
            if option.get("requires_iq"):
                iq = option["requires_iq"]
                extra.append("requires Intelligence %s %d" % (">=" if iq > 0 else "<=", abs(iq)))
            if option.get("reaction"):
                extra.append("they will take it as: " + option["reaction"])
            if option.get("known"):
                extra.append(option["known"])
            if extra:
                text += "   [" + "; ".join(extra) + "]"
            lines.append(text)
        for option in dialog.get("unavailable", []):
            iq = option.get("requires_iq", 0)
            lines.append("  (not available to you, requires Intelligence %s %d: %s)" % (">=" if iq > 0 else "<=", abs(iq), option["text"].strip()))
        if dialog.get("withheld"):
            lines.append("A LINE THE SCRIPT HAS HERE AND DOES NOT OFFER YOU NOW (the game's files):")
            lines += ["  " + text for text in dialog["withheld"]]
            lines.append("  No other line here stands in for it: get what it asks for first, and end this talk without anger.")

    barter = obs.get("barter")
    if barter and mode == "barter":
        lines.append("TRADING WITH: %s. You have %d caps. Prices below already include your Barter skill; what you give counts at its listed value." % (
            barter.get("merchant", "?"), barter.get("your_caps", 0)))
        lines.append("THEIR GOODS:")
        for item in barter.get("goods", []):
            text = "  %s x%d (pid %d, %s) price %d each" % (item["name"], item["qty"], item["pid"], item.get("type", "?"), item.get("price", 0))
            if item.get("type") == "weapon":
                text += " [" + _weapon_text(item, 0) + "]"
            elif "ac" in item:
                text += " [armor class %d]" % item["ac"]
            lines.append(text)
        lines.append("YOUR GOODS (value each): " + "; ".join("%s x%d (pid %d) %d%s" % (
            item["name"], item["qty"], item["pid"], item.get("value", 0), ", in use" if item.get("equipped") else "") for item in obs["player"].get("inventory", [])))

    pockets = obs.get("steal")
    if pockets and mode == "loot":
        lines.append("PICKING THE POCKETS OF: %s (#%d). Your Steal skill: %d%%. %s" % (
            pockets.get("target", "?"), pockets.get("target_id", 0), pockets.get("your_skill", 0),
            "It is your companion: nothing here can fail." if pockets.get("party_member") else
            ("You stand IN FRONT of them, which adds 25 points of risk to every item." if pockets.get("from_front") else "You stand behind them.")))
        lines.append("THEIR ITEMS (what they hold in their hands or wear cannot be taken):")
        for item in pockets.get("their_items", []):
            lines.append("  %s x%d (pid %d, %s, value %d each) - chance of being caught: %d%%" % (
                item["name"], item["qty"], item["pid"], item.get("type", "?"), item.get("value", 0), item.get("caught_chance", 0)))
        if not pockets.get("their_items"):
            lines.append("  nothing")
        mine = pockets.get("your_items", [])
        lines.append("YOUR ITEMS (to plant): " + ("; ".join("%s x%d (pid %d, caught %d%%)" % (item["name"], item["qty"], item["pid"], item.get("caught_chance", 0)) for item in mine) or "nothing"))
        lines.append(CONTROLS["steal"])

    worldmap = obs.get("worldmap")
    if worldmap and mode == "worldmap":
        lines.append("WORLD MAP: you are at x=%d y=%d (the map is 1400 wide, 1500 tall; x grows east, y grows south), terrain %s%s%s" % (
            worldmap["x"], worldmap["y"], worldmap.get("terrain", "?"),
            ", at " + worldmap["town_here"] if worldmap.get("town_here") else "",
            (", travelling" + (" round the sea (the game walks straight lines only; code walks the corners) to x=%d y=%d" % (
                worldmap["round_the_sea_to"]["x"], worldmap["round_the_sea_to"]["y"]) if worldmap.get("round_the_sea_to") else ""))
            if worldmap.get("moving") else ", standing still"))
        lines.append("TOWNS (travel_to accepts a town name or x,y):")
        for town in worldmap.get("towns", []):
            dx = town["x"] - worldmap["x"]
            dy = town["y"] - worldmap["y"]
            hours = trip_hours(obs, town=town)
            way = compass(dx, dy)
            lines.append("  %s at x=%d y=%d (%s%d east, %s%d south%s)%s%s" % (
                town["name"], town["x"], town["y"], "+" if dx >= 0 else "", dx, "+" if dy >= 0 else "", dy, ": to the " + way if way else "",
                "" if hours is None else ", %.1f days on foot" % (hours / 24.0), " - marked on your map" if town["known"] else " - not on your map yet"))

    townmap = obs.get("townmap")
    if townmap and mode == "townmap":
        lines.append("TOWN MAP of %s. Entrances you know:" % townmap.get("town", "?"))
        for entrance in townmap.get("entrances", []):
            lines.append("  %d. %s (%s)" % (entrance["n"], entrance["name"], entrance["map"]))
        lines.append("Only entrances already walked into are listed. Any other part of the town is reached on foot, through an EXIT of one of its maps.")

    box = obs.get("message_box")
    if box:
        lines.append("MESSAGE BOX: %s %s" % (box.get("title", ""), " ".join(box.get("body", []))))

    if mode == "elevator":
        lines.append(lift_panel(obs, opts.get("atlas")))
    elif mode in CONTROLS and not (mode == "loot" and obs.get("steal")):
        lines.append(CONTROLS[mode])
    if mode == "elevator" and obs.get("in_game") and (obs.get("combat") or {}).get("active"):
        lines.append(LIFT_IN_A_FIGHT)

    return "\n".join(lines)


def effects(prev, cur, gvar_names=None):
    """What changed between two observations, as short sentences."""
    out = []
    if prev is None:
        return out

    if prev["mode"] != cur["mode"]:
        out.append("screen changed: %s -> %s" % (prev["mode"], cur["mode"]))

    a = prev.get("player") if prev.get("in_game") else None
    b = cur.get("player") if cur.get("in_game") else None
    if a and b:
        if a["hp"] != b["hp"]:
            out.append("HP %d -> %d" % (a["hp"], b["hp"]))
        if a["xp"] != b["xp"]:
            out.append("XP %+d (now %d)" % (b["xp"] - a["xp"], b["xp"]))
        if a["level"] != b["level"]:
            out.append("LEVEL UP: now level %d" % b["level"])
        for key, label in (("caps", "caps"), ("karma", "karma"), ("reputation", "reputation"), ("poison", "poison"), ("radiation", "radiation"), ("max_hp", "max HP")):
            if a.get(key, 0) != b.get(key, 0):
                text = "%s %+d (now %d)" % (label, b.get(key, 0) - a.get(key, 0), b.get(key, 0))
                # The count never falls by itself: a fall is RadAway taken
                # earlier, or a cure just given (a doctor, a script), or a
                # loaded save - never the trip or the time.
                if key == "radiation" and b.get(key, 0) < a.get(key, 0) and (cur.get("time") or {}).get("ticks", 0) >= (prev.get("time") or {}).get("ticks", 0):
                    fell = a.get(key, 0) - b.get(key, 0)
                    due = (a.get("rad") or {}).get("coming_off", 0) - (b.get("rad") or {}).get("coming_off", 0)
                    if due >= fell:
                        text += ": that is the RadAway taken earlier doing its work, not the time or the road"
                    else:
                        text += ": a cure given just now (what was done or said here), not the time or the road"
                out.append(text)
        for name in SKILL_ORDER:
            if a["skills"].get(name) != b["skills"].get(name):
                out.append("skill %s %d -> %d" % (name, a["skills"].get(name, 0), b["skills"].get(name, 0)))
        for key in a["special"]:
            if a["special"][key] != b["special"].get(key):
                out.append("%s %d -> %d" % (key, a["special"][key], b["special"].get(key, 0)))

        # While somebody's pockets are open the game puts aside what the
        # character holds and wears: that is not a loss, and not a gain after.
        aside = (prev["mode"] == "loot") != (cur["mode"] == "loot")

        def bag(player):
            counts = {}
            for item in player.get("inventory", []):
                if aside and item.get("equipped"):
                    continue
                counts[item["name"]] = counts.get(item["name"], 0) + item["qty"]
            return counts

        before, after = bag(a), bag(b)
        for name in sorted(set(before) | set(after)):
            delta = after.get(name, 0) - before.get(name, 0)
            if delta > 0:
                out.append("gained %dx %s" % (delta, name))
            elif delta < 0:
                out.append("lost %dx %s" % (-delta, name))
        for key in ("left_hand", "right_hand", "armor"):
            if a.get(key) != b.get(key) and not aside:
                out.append("%s: %s -> %s" % (key.replace("_", " "), a.get(key) or "empty", b.get(key) or "empty"))
        if a.get("injuries") != b.get("injuries"):
            out.append("injuries now: %s" % (", ".join(b.get("injuries") or []) or "none"))

    if prev.get("in_game") and cur.get("in_game"):
        if prev["map"]["file"] != cur["map"]["file"] or prev["map"]["level"] != cur["map"]["level"]:
            out.append("moved to %s (%s) level %d" % (cur["map"].get("name", "?"), cur["map"]["file"], cur["map"]["level"]))
        elif a and b and a.get("tile") != b.get("tile"):
            out.append("you moved (tile %d -> %d)" % (a["tile"], b["tile"]))
        if prev["combat"].get("active") != cur["combat"].get("active"):
            out.append("COMBAT STARTED" if cur["combat"].get("active") else "combat is over")
        old_quests = dict(((q["location"], q["text"]), q["completed"]) for q in prev.get("quests") or [])
        for quest in cur.get("quests") or []:
            key = (quest["location"], quest["text"])
            if key not in old_quests:
                out.append("NEW QUEST: [%s] %s" % key)
            elif quest["completed"] and not old_quests[key]:
                out.append("QUEST DONE: [%s] %s" % key)
        hours = (cur["time"]["ticks"] - prev["time"]["ticks"]) / 36000.0
        if hours >= 0.25:
            out.append("%.1f hours of game time passed" % hours)
        for index, old, new in cur.get("gvar_changes") or []:
            name = (gvar_names or {}).get(index, "GVAR_%d" % index)
            if name == "GVAR_VAULT_WATER":
                continue
            out.append("game flag %s: %d -> %d" % (name, old, new))
        if cur.get("dialog") and prev.get("dialog") and "npc_reaction" in cur["dialog"] and "npc_reaction" in prev["dialog"]:
            if cur["dialog"]["npc_reaction"] != prev["dialog"]["npc_reaction"]:
                out.append("their attitude towards you: %d -> %d" % (prev["dialog"]["npc_reaction"], cur["dialog"]["npc_reaction"]))

    return out
