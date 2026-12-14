"""What the bot remembers: knowledge that survives between runs (maps, enemies,
conversations) and the journal of a single run."""

import json
import os
import time


def _load(path, default):
    try:
        with open(path) as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def _save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as stream:
        json.dump(data, stream, indent=1, sort_keys=True)
    os.replace(tmp, path)


def map_key(map_file):
    """One name for a map. The game calls it X.MAP on the first visit and
    X.SAV on later ones (the copy it keeps of a map already seen)."""
    return os.path.splitext(str(map_file))[0].upper() + ".MAP"


class World:
    """Maps seen so far: their rooms, doors, exits and who lives there."""

    def __init__(self, path):
        self.path = path
        self.data = _load(path, {"maps": {}})
        # Files written before the two names of a map were told to be one.
        merged = {}
        for name in sorted(self.data["maps"], key=lambda name: (map_key(name) != name, name)):
            entry = self.data["maps"][name]
            kept = merged.setdefault(map_key(name), entry)
            if kept is entry:
                continue
            for level_name, level in entry.get("levels", {}).items():
                old = kept["levels"].get(level_name)
                if old is None:
                    kept["levels"][level_name] = level
                    continue
                for area_id, area in level.get("areas", {}).items():
                    if area_id in old["areas"]:
                        old["areas"][area_id]["visited"] = old["areas"][area_id].get("visited") or area.get("visited", False)
                    elif area["alias"] not in [other["alias"] for other in old["areas"].values()]:
                        old["areas"][area_id] = area
                old["people"] = sorted(set(old.get("people", [])) | set(level.get("people", [])))[:40]
                old["visits"] = old.get("visits", 0) + level.get("visits", 0)
        self.data["maps"] = merged

    def save(self):
        _save(self.path, self.data)

    def _level(self, map_file, level):
        entry = self.data["maps"].setdefault(map_key(map_file), {"name": "", "town": "", "levels": {}})
        return entry["levels"].setdefault(str(level), {"areas": {}, "exits": [], "people": [], "visits": 0})

    def alias(self, map_file, level, area_id):
        """Short stable name (A, B, C...) of an area of a map."""
        areas = self._level(map_file, level)["areas"]
        if area_id not in areas:
            index = len(areas)
            name = ""
            while True:
                name = chr(ord("A") + index % 26) + name
                index = index // 26 - 1
                if index < 0:
                    break
            areas[area_id] = {"alias": name, "size": 0, "visited": False}
        return areas[area_id]["alias"]

    def update(self, obs):
        if not obs.get("in_game") or obs["mode"] not in ("map", "combat"):
            return
        game_map = obs["map"]
        entry = self.data["maps"].setdefault(map_key(game_map["file"]), {"name": "", "town": "", "levels": {}})
        entry["name"] = game_map.get("name", "")
        entry["town"] = game_map.get("town", "")
        level = self._level(game_map["file"], game_map["level"])

        exits = []
        for area in obs.get("areas", []):
            alias = self.alias(game_map["file"], game_map["level"], area["id"])
            record = level["areas"][area["id"]]
            record["size"] = area["size"]
            if area.get("here"):
                record["visited"] = True
            for exit_info in area.get("exits", []):
                exits.append({"to": exit_info["to"], "area": alias, "tile": exit_info["tile"]})
        doors = []
        for obj in obs.get("objects", []):
            if obj["kind"] == "door":
                sides = [self.alias(game_map["file"], game_map["level"], side) for side in obj.get("connects", []) if side]
                doors.append({"name": obj["name"], "between": sides, "locked": bool(obj.get("locked"))})
            elif obj["kind"] in ("stairs", "ladder_up", "ladder_down", "elevator") and obj.get("leads_to"):
                # (A way whose end the game's data does not tell is known
                # only once it has been used: see `learn_way`.)
                exits.append({"to": obj["leads_to"], "area": self.alias(game_map["file"], game_map["level"], obj.get("area")) if obj.get("area") else "?", "tile": obj["tile"], "via": obj["name"]})
        level["exits"] = exits
        level["doors"] = doors
        people = set(level.get("people", []))
        for critter in obs.get("critters", []):
            if not critter.get("dead") and critter.get("can_talk"):
                people.add(critter["name"])
        level["people"] = sorted(people)[:40]

    # ----- ways found by using them

    def _ways(self, map_file):
        entry = self.data["maps"].setdefault(map_key(map_file), {"name": "", "town": "", "levels": {}})
        return entry.setdefault("ways", {})

    def learn_way(self, map_file, level, tile, via, to_file, to_level, to_name):
        """The thing at this spot, when used, took the character to another
        map or level. Kept by the spot, not by the thing's number: numbers
        change from game to game and even within one."""
        known = self._ways(map_file).setdefault("%s|%s" % (level, tile), {})
        known.update({"via": via, "to": map_key(to_file), "to_level": to_level, "to_name": to_name or ""})
        known.pop("said", None)

    def learn_said(self, map_file, level, tile, via, text):
        """The thing at this spot, when used or when something was used on
        it, took the character nowhere, and the game said something about
        it. The latest word replaces the one before."""
        known = self._ways(map_file).setdefault("%s|%s" % (level, tile), {})
        known["via"] = via
        known["said"] = str(text)[:160]

    def way(self, map_file, level, tile):
        entry = self.data["maps"].get(map_key(map_file)) or {}
        return (entry.get("ways") or {}).get("%s|%s" % (level, tile))

    @staticmethod
    def _way_target(here_file, known):
        if known["to"] == map_key(here_file):
            return "level %s of this map" % known["to_level"]
        base = os.path.splitext(known["to"])[0]
        return "%s level %s" % ("%s (%s)" % (known["to_name"], base) if known.get("to_name") else base, known["to_level"])

    def way_text(self, map_file, level, tile):
        """What is known of the thing at this spot, for the list of objects."""
        known = self.way(map_file, level, tile)
        if not known:
            return None
        parts = []
        if known.get("to"):
            parts.append("LEADS TO %s (you went this way before)" % self._way_target(map_file, known))
        if known.get("said"):
            parts.append("last time the game said of it: \"%s\"" % known["said"])
        return "; ".join(parts) or None

    def note_visit(self, obs):
        if obs.get("in_game"):
            self._level(obs["map"]["file"], obs["map"]["level"])["visits"] += 1

    def render(self, current_file=None, limit=14):
        lines = []
        current_file = map_key(current_file) if current_file else None
        names = sorted(self.data["maps"], key=lambda name: (name != current_file, name))
        for map_file in names[:limit]:
            entry = self.data["maps"][map_file]
            for level_name in sorted(entry["levels"]):
                level = entry["levels"][level_name]
                text = "%s \"%s\"%s level %s: %d areas" % (map_file, entry.get("name", ""), " [%s]" % entry["town"] if entry.get("town") else "", level_name, len(level["areas"]))
                targets = sorted(set(exit_info["to"] for exit_info in level.get("exits", [])))
                if targets:
                    text += "; leads to: " + ", ".join(targets)
                ways = ["%s -> %s" % (known.get("via", "?"), self._way_target(map_file, known))
                        for spot, known in sorted((entry.get("ways") or {}).items()) if spot.split("|")[0] == level_name and known.get("to")]
                if ways:
                    text += "; ways you have used: " + ", ".join(ways)
                locked = [door["name"] for door in level.get("doors", []) if door.get("locked")]
                if locked:
                    text += "; locked doors: " + ", ".join(sorted(set(locked)))
                if level.get("people"):
                    text += "; people: " + ", ".join(level["people"][:12])
                lines.append(text)
        return lines


class Bestiary:
    """What fights taught the bot about each kind of enemy."""

    def __init__(self, path):
        self.path = path
        self.data = _load(path, {})
        self.recent_attackers = []

    def save(self):
        _save(self.path, self.data)

    def _entry(self, name):
        return self.data.setdefault(name, {"fights": 0, "killed_by_you": 0, "attacks_on_you": 0, "hits_on_you": 0, "damage_to_you": 0,
                                           "max_hit_on_you": 0, "your_attacks": 0, "your_hits": 0, "your_damage": 0, "killed_you": 0, "max_hp": 0})

    def record_events(self, events):
        for event in events:
            if event.get("type") == "attack":
                if event.get("attacker_is_you") and event.get("defender") and not event.get("defender_is_you"):
                    entry = self._entry(event["defender"])
                    entry["your_attacks"] += 1
                    if event.get("hit"):
                        entry["your_hits"] += 1
                        entry["your_damage"] += event.get("damage", 0)
                    if event.get("killed"):
                        entry["killed_by_you"] += 1
                    entry["max_hp"] = max(entry["max_hp"], event.get("defender_max_hp", 0))
                elif event.get("defender_is_you") and event.get("attacker") and not event.get("attacker_is_you"):
                    entry = self._entry(event["attacker"])
                    entry["attacks_on_you"] += 1
                    if event.get("hit"):
                        entry["hits_on_you"] += 1
                        entry["damage_to_you"] += event.get("damage", 0)
                        entry["max_hit_on_you"] = max(entry["max_hit_on_you"], event.get("damage", 0))
                    entry["max_hp"] = max(entry["max_hp"], event.get("attacker_max_hp", 0))
                    self.recent_attackers = (self.recent_attackers + [event["attacker"]])[-6:]
            elif event.get("type") == "player_died":
                for name in set(self.recent_attackers):
                    self._entry(name)["killed_you"] += 1
                self.recent_attackers = []

    def record_fight(self, names):
        for name in set(names):
            self._entry(name)["fights"] += 1

    def verdict(self, name):
        entry = self.data.get(name)
        if not entry or (entry["fights"] == 0 and entry["attacks_on_you"] == 0 and entry["your_attacks"] == 0):
            return None
        text = "%s: %d fights, you killed %d" % (name, entry["fights"], entry["killed_by_you"])
        if entry["attacks_on_you"]:
            text += "; it hit you %d of %d times, %.1f damage per hit, worst hit %d" % (
                entry["hits_on_you"], entry["attacks_on_you"], entry["damage_to_you"] / max(1, entry["hits_on_you"]), entry["max_hit_on_you"])
        if entry["your_attacks"]:
            text += "; you hit it %d of %d times" % (entry["your_hits"], entry["your_attacks"])
        if entry["killed_you"]:
            text += "; IT KILLED YOU %d time(s) - DANGEROUS" % entry["killed_you"]
        elif entry["killed_by_you"] >= 2 and entry["damage_to_you"] <= entry["killed_by_you"] * 4:
            text += " - not dangerous so far"
        return text

    def render(self, names):
        lines = []
        for name in sorted(set(names)):
            verdict = self.verdict(name)
            if verdict:
                lines.append(verdict)
        return lines


class Lessons:
    """Conclusions the strategist drew from what happened, kept so that the
    next fight, and the next game, starts from them.

    A lesson is one sentence plus the things it is about ("topics": kinds of
    creatures, a town, or "general"). Saying the same thing again does not add
    a line; it counts as a confirmation."""

    def __init__(self, path, limit=60, per_topic=3, per_run=20):
        self.path = path
        self.limit = limit
        self.per_topic = per_topic  # lessons kept about one kind of creature
        self.per_run = per_run      # lessons one game may hold: a game that flounders writes a lot, and most of it wrong
        self.items = _load(path, [])
        if not isinstance(self.items, list):
            self.items = []

    def save(self):
        _save(self.path, self.items)

    @staticmethod
    def _words(text):
        return set(word for word in "".join(ch.lower() if ch.isalnum() else " " for ch in text).split() if len(word) > 2)

    def _same(self, a, b):
        first, second = self._words(a), self._words(b)
        if not first or not second:
            return a.strip().lower() == b.strip().lower()
        return len(first & second) / float(len(first | second)) >= 0.7

    def add(self, texts, topics, run="", day="", creatures=(), death=False):
        """Adds lessons; returns the ones that were new. `creatures` are the
        enemies a lesson from a fight is about. `death`: the lesson was drawn
        right after the character died - it is the last to make room."""
        fresh = []
        topics = sorted(set(str(topic).lower() for topic in topics if topic))
        creatures = sorted(set(str(name).lower() for name in creatures if name))
        for text in texts if isinstance(texts, list) else []:
            text = " ".join(str(text).split())[:300]
            if len(text) < 8:
                continue
            known = next((item for item in self.items if self._same(item["text"], text)), None)
            if known is not None:
                known["confirmed"] = known.get("confirmed", 0) + 1
                known["topics"] = sorted(set(known.get("topics", [])) | set(topics))
                if death:
                    known["death"] = True
                continue
            self.items.append({"text": text, "topics": topics or ["general"], "run": run, "day": day, "confirmed": 0})
            if death:
                self.items[-1]["death"] = True
            fresh.append(text)
            # The same thing said in other words would pile up: about one
            # kind of creature only the newest few are kept, the confirmed
            # ones first.
            for creature in creatures:
                def about():
                    return [index for index, item in enumerate(self.items) if creature in item.get("topics", []) and "fight" in item.get("topics", [])]
                while len(about()) > self.per_topic:
                    del self.items[min(about(), key=lambda index: (bool(self.items[index].get("death")), self.items[index].get("confirmed", 0), index))]
        # A lesson with an author ("by": written after the causes of a stop
        # were looked into and measured) is never thrown out. Of the others
        # one game holds only so many - its own oldest unconfirmed ones make
        # room for its new ones, not what earlier games learned: 35 lessons
        # from 200 decisions of one game in trouble once pushed out half the
        # memory. Then, over the limit, the oldest unconfirmed ones go.
        # What a death taught goes last of all: "do not roll the same gamble
        # in the place that killed you" was written after the second death
        # in one town and pushed out within 300 decisions by eighteen
        # lessons about empty rooms - and the third death there followed.
        def loose(of_run=None):
            return [index for index, item in enumerate(self.items) if not item.get("by") and (of_run is None or item.get("run") == of_run)]

        def drop(candidates):
            del self.items[min(candidates, key=lambda index: (bool(self.items[index].get("death")), self.items[index].get("confirmed", 0), index))]

        while run and self.per_run and len(loose(run)) > self.per_run:
            drop(loose(run))
        while len(self.items) > self.limit and loose():
            drop(loose())
        return fresh

    def relevant(self, topics, limit=12):
        """Lessons about what is in front of the player now, then general
        ones, newest first."""
        wanted = set(str(topic).lower() for topic in topics if topic)
        measured, about, general, other = [], [], [], []
        for item in reversed(self.items):
            item_topics = set(item.get("topics", []))
            line = item["text"] + (" (confirmed %d times)" % item["confirmed"] if item.get("confirmed") else "")
            if item.get("by") and (item_topics & wanted or "general" in item_topics):
                # Measured, not guessed: first, whatever else has been written since.
                measured.append("[%s] %s" % (item["by"], line))
            elif item_topics & wanted:
                about.append(line)
            elif "general" in item_topics:
                general.append(line)
            else:
                other.append(line)
        return (measured + about + general + other)[:limit]


def hexes(tile, other):
    """Hexes between two tiles of a map (the rule of combat.hexes: the grid
    is 200 hexes wide and its even columns sit half a hex lower)."""
    def cube(number):
        column, row = number % 200, number // 200
        return column, row - (column + (column & 1)) // 2
    (q1, r1), (q2, r2) = cube(tile), cube(other)
    return max(abs(q1 - q2), abs(r1 - r2), abs((q1 + r1) - (q2 + r2)))


class Knowledge:
    """Offline knowledge built by knowledge_build.py from the game's scripts."""

    def __init__(self, path, maps_path=None, things_path=None, guards_path=None, tasks_path=None, locks_path=None):
        self.dialogs = _load(path, {})
        self.maps = _load(maps_path, {}) if maps_path else {}
        self.things = _load(things_path, {}) if things_path else {}
        self.guards = _load(guards_path, {}) if guards_path else {}
        self.tasks = _load(tasks_path, {}) if tasks_path else {}
        self.locks = _load(locks_path, {}) if locks_path else {}
        self._levels = None

    # ---- what a locked thing opens to (locks.json)

    def lock_note(self, obs, thing, player=None):
        """What a LOCKED thing opens to, by its script: the thing that is
        used by hand first (a tape with a code on it - and whether it is in
        the bag or lies on this level), a skill with the roll and the
        character's chance at it now, an item used on it. None for a thing
        that is not locked or that the files say nothing of. A base was
        left as 'impossible to enter' with its door's code in the bag: the
        tape was loot, and one failed roll of the lockpick read as a lock
        that cannot be picked."""
        entry = ((self.locks or {}).get("things") or {}).get(self._script(thing.get("script")))
        if not entry or not thing.get("locked"):
            return None
        bag = (player or {}).get("inventory") or []
        parts = []
        # The way with no roll first.
        for way in sorted(entry.get("ways") or [], key=lambda way: {"flag": 0, "item": 1, "skill": 2}.get(way.get("how"), 3)):
            if way.get("how") == "flag":
                hands = [source for source in way.get("set_by") or [] if source.get("how") == "used by hand"]
                names = set(source["script"] for source in hands)
                carried = next((item for item in bag if self._script(item.get("script")) in names), None)
                lying = next((obj for obj in obs.get("objects") or [] if obj.get("kind") == "item" and self._script(obj.get("script")) in names), None)
                opens = "use(id=%d) on this then opens it with no roll%s" % (thing["id"], " (\"%s\")" % way["says"] if way.get("says") else "")
                if carried is not None:
                    source = next(source for source in hands if source["script"] == self._script(carried.get("script")))
                    parts.append("what the %s IN YOUR BAG tells when it is used by hand: use_item(pid=%d) first%s, and %s" % (
                        carried.get("name", "thing"), carried.get("pid", 0), " - it says \"%s\"" % source["says"] if source.get("says") else "", opens))
                elif lying is not None:
                    parts.append("what #%d %s, lying %d hexes %s on this level, tells when it is used by hand: pick it up, use_item it, and %s" % (
                        lying["id"], lying["name"], lying.get("dist", 0), lying.get("dir", "?"), opens))
                elif hands:
                    parts.append("what a thing tells when it is used by hand (%s%s) - it is not in your bag; with it, %s" % (
                        hands[0].get("what") or hands[0]["script"], ": \"%s\"" % hands[0]["says"] if hands[0].get("says") else "", opens))
                for source in way.get("set_by") or []:
                    if source.get("how") != "used by hand":
                        parts.append("what %s (\"%s\") sets by %s%s; after it, %s" % (
                            source["script"], source.get("what", ""), source.get("how", "its script"), ", on the line \"%s\"" % source["line"] if source.get("line") else "", opens))
            elif way.get("how") == "skill":
                chance = roll_chance({"kind": "skill", "name": way["skill"], "mod": way.get("mod", 0)}, player)
                parts.append("the %s skill used on it: a roll at %+d%s" % (way["skill"], way.get("mod", 0), "" if chance is None else ", your chance now %d%% a try" % min(95, chance)))
            elif way.get("how") == "item":
                chance = roll_chance({"kind": "skill", "name": way["skill"], "mod": way.get("mod", 0)}, player)
                has = any(item.get("pid") == way.get("pid") for item in bag) if player else None
                parts.append("%s used on it (use_item_on): a %s roll at %+d%s - %s" % (
                    way.get("name", "an item"), way["skill"], way.get("mod", 0), "" if chance is None else ", %d%% a try" % min(95, chance),
                    "YOU CARRY IT" if has else "you carry none" if has is not None else "carried or not is not known"))
        if not parts:
            return None
        text = "THE GAME'S FILES - THIS LOCK%s OPENS TO: " % (" (\"%s\")" % entry["what"] if entry.get("what") else "") + "; ".join(
            "%s) %s" % ("abcdefgh"[index], part) for index, part in enumerate(parts[:6]))
        text += ". A try with a roll that fails is one roll that did not come up, not a lock that cannot be opened"
        alarm = entry.get("alarm")
        if alarm:
            text += " - BUT its script counts the tries that fail: past %d of them it sets the game's flag '%s'. Take the way with no roll when there is one" % (
                alarm.get("after", 0), alarm.get("flag", "?"))
        return text

    def answer_note(self, obs, thing, player=None, always=False):
        """What the script of a thing that is not a lock rolls for when a
        skill or an item is used on it, with the character's chance now:
        the emitter of a force field (Repair), a computer (Science). Said
        for things that stand about and for what is locked; a plain door or
        chest that is open to a hand says nothing."""
        entry = ((self.locks or {}).get("answers") or {}).get(self._script(thing.get("script")))
        if not entry or not (always or thing.get("kind") in ("scenery", "item") or thing.get("locked")):
            return None
        bag = (player or {}).get("inventory") or []
        parts = []
        for way in entry.get("ways") or []:
            chance = roll_chance({"kind": "skill", "name": way["skill"], "mod": way.get("mod", 0)}, player)
            odds = "" if chance is None else ", your chance now %d%% a try" % min(95, chance)
            if way.get("how") == "skill":
                parts.append("the %s skill used on it (use_skill): a roll at %+d%s" % (way["skill"], way.get("mod", 0), odds))
            elif way.get("pid") is not None:
                has = any(item.get("pid") == way["pid"] for item in bag) if player else None
                parts.append("%s used on it (use_item_on): a %s roll at %+d%s - %s" % (
                    way.get("name") or "an item", way["skill"], way.get("mod", 0), odds, "YOU CARRY IT" if has else "you carry none" if has is not None else "carried or not is not known"))
            else:
                parts.append("an item used on it (which one the files read so far do not name): a %s roll at %+d%s" % (way["skill"], way.get("mod", 0), odds))
        if not parts:
            return None
        return "THE GAME'S FILES - ITS SCRIPT%s ANSWERS: " % (" (\"%s\")" % entry["what"] if entry.get("what") else "") + "; ".join(parts[:5]) + \
            ". A try that fails is one roll, not proof that it does not work"

    def way_note(self, obs, thing):
        """Where a thing leads that a script moves - stairs into a cellar, a
        hole, a door of a base: the atlas has the map its script loads
        (knowledge/maps.json, "by a script"), and the game names the script
        the thing carries. Of nine staircases on one level eight led up a
        tower and one down to the last rooms of the game, and nothing told
        them apart."""
        script = self._script(thing.get("script"))
        game_map = obs.get("map") or {}
        if not script or not game_map.get("file"):
            return None
        here = self.levels().get((os.path.splitext(os.path.basename(str(game_map["file"])))[0].upper(), game_map.get("level")))
        for link in (here or {}).get("links") or []:
            if link.get("via") == "script" and link.get("by") == script:
                # (The script names the map; on which level of it the character lands it does not say.)
                return "THE GAME'S FILES: used, it takes the character to %s" % self.place_name(link["file"], 1).split(" level ")[0]
        return None

    # ---- what works what (locks.json, "works" and "hexes")

    WORKED_BY = {"use_p_proc": "used by hand (use)", "use_skill_on_p_proc": "when a skill is used on it", "use_obj_on_p_proc": "when an item is used on it",
                 "damage_p_proc": "when it is damaged or destroyed", "spatial_p_proc": "when the character steps on it"}

    def workers(self, obs, thing, by_hand=False):
        """The things and the living people of this level whose script does
        something to this thing (the game's files): [(the one that works
        it, what its script does, where in its script)]. `by_hand`: only
        things that do it when a hand is laid on them."""
        works = (self.locks or {}).get("works") or {}
        script = self._script(thing.get("script"))
        found = []
        if not script or not works:
            return found
        for other in (obs.get("objects") or []) + [critter for critter in obs.get("critters") or [] if not critter.get("dead") and not critter.get("party_member")]:
            if other is thing:
                continue
            for deed in works.get(self._script(other.get("script"))) or []:
                if script not in (deed.get("of") or []) or (by_hand and (deed.get("person") or deed.get("in") != "use_p_proc")):
                    continue
                if not any(one[0] is other for one in found):
                    found.append((other, deed.get("does", "works"), deed.get("in", "")))
        return found

    def hand_hexes(self, thing):
        """The hexes the script of a thing compares the character's place
        with when a hand is laid on it (the game's files), or []."""
        return list(((self.locks or {}).get("hexes") or {}).get(self._script(thing.get("script"))) or [])

    def works_note(self, obs, thing):
        """What the game's files say of a thing that works another thing of
        this level, or is worked by one: a bookcase whose script slides a
        wall away, the emitter whose end takes a force field with it. A
        wall that was a door answered 'locked' to a hand and 'no lock to
        pick' to the lockpicks, and the bookcase six hexes away that opens
        it was furniture."""
        works = (self.locks or {}).get("works") or {}
        script = self._script(thing.get("script"))
        if not script or not (self.locks or {}).get("works"):
            return None
        parts = []
        for deed in works.get(script) or []:
            if deed.get("person"):
                continue
            targets = [obj for obj in obs.get("objects") or [] if obj is not thing and self._script(obj.get("script")) in (deed.get("of") or [])]
            if targets:
                part = "%s, its script %s %s" % (self.WORKED_BY.get(deed.get("in"), "by itself, in its own time"), deed.get("does", "works"),
                                                 ", ".join("#%d %s" % (obj["id"], obj["name"]) for obj in targets[:3]))
                if part not in parts:
                    parts.append(part)
        if parts:
            parts = ["IT WORKS ANOTHER THING: " + "; ".join(parts) + " - when its script's own conditions hold (if a plain try does nothing, what its script "
                     "answers to comes first: see the rest of this line)"]
        by = self.workers(obs, thing)
        if by:
            parts.append("IT IS WORKED FROM ELSEWHERE: " + "; ".join(
                "the script of #%d %s %s it (%s)" % (other["id"], other.get("name", "?"), does,
                                                    "that person's own doing" if other.get("hp") is not None else self.WORKED_BY.get(where, "by itself, in its own time"))
                for other, does, where in by[:4]))
        spots = self.hand_hexes(thing)
        if spots and thing.get("kind") == "door":
            parts.append("to a hand its script looks at where the character stands: hex %s (go_to(tile=...) there, then use it); from anywhere else a hand gets "
                         "'locked' whatever the lock" % " or ".join(str(spot) for spot in spots[:4]))
        if not parts:
            return None
        return "THE GAME'S FILES: " + ". ".join(parts)

    # ---- what keeps itself as it is (locks.json, "holds" and "switches")

    WHEN = {"use_p_proc": "used by hand (use)", "use_obj_on_p_proc": "when an item is used on it (use_item_on)", "use_skill_on_p_proc": "when a skill is used on it",
            "talk_p_proc": "talked to", "damage_p_proc": "when it is damaged", "destroy_p_proc": "when it is destroyed", "spatial_p_proc": "when its ground is stepped on",
            "map_enter_p_proc": "when its map is entered", "timed_event_p_proc": "on a timer of its own", "critter_p_proc": "by itself", "combat_p_proc": "in a fight with it"}

    def watched_flags(self):
        """The variables of the game the things of `holds` go by, and the
        ones their switches read: the game is asked to tell these by value."""
        locks = self.locks or {}
        found = set()
        for kept in (locks.get("holds") or {}).values():
            for part in kept.values():
                found.update(rule[0] for kind in ("shown", "hidden") for rule in part.get(kind) or [])
                found.update(one for rule in part.get("sets") or [] for one in (rule[0], rule[2]))
        for number, entry in (locks.get("switches") or {}).items():
            found.add(int(number))
            found.update(need["flag"] for one in entry.get("by") or [] for need in one.get("needs") or [])
        return sorted(found)

    def answering_scripts(self):
        """The scripts of the things that answer a skill or an item used on
        them (locks.json, "answers"): the game is asked to list these."""
        return sorted(((self.locks or {}).get("answers") or {}).keys())

    def held_up(self, obs, thing):
        """The scripts of the things that keep themselves up and that this
        thing is, or works: [script]."""
        locks = self.locks or {}
        holds = locks.get("holds") or {}
        script = self._script(thing.get("script"))
        if not holds or not script:
            return []
        found = [script] if script in holds else []
        for deed in (locks.get("works") or {}).get(script) or []:
            found += [target for target in deed.get("of") or [] if target in holds and target not in found]
        return found

    def hold_note(self, obs, thing):
        """The short word for the line of a thing: what it switches is put
        back by that thing's own script while a variable of the game holds -
        and whether it holds now. The whole of it is in `hold_lines`."""
        locks = self.locks or {}
        held = self.held_up(obs, thing)
        if not held:
            return None
        values = obs.get("gvars") or {}
        script = self._script(thing.get("script"))
        for base in held:
            for number, value in ((locks.get("holds") or {})[base].get("update") or {}).get("shown") or []:
                now = values.get(str(number))
                what = "IT" if base == script else "WHAT IT SWITCHES"
                if now is None:
                    return ("THE GAME'S FILES: %s KEEPS ITSELF UP by its own script while game variable %d is %d (see WHAT KEEPS ITSELF UP ON THIS LEVEL)" % (what, number, value))
                if now == value:
                    return ("THE GAME'S FILES: %s KEEPS ITSELF UP - its own script puts it back the moment anything is used, while game variable %d is %d, AND IT "
                            "IS %d NOW: no skill and no item used here opens the way, whatever the game says of the try (see WHAT KEEPS ITSELF UP ON THIS LEVEL)" % (
                                what, number, value, now))
                return "THE GAME'S FILES: %s keeps itself up only while game variable %d is %d; it is %d now, so it is not held up" % (what, number, value, now)
        return None

    def hold_lines(self, obs, player=None):
        """The block of the page for things of this level that keep
        themselves as they are by their own scripts: under which value of a
        variable of the game they stand, what that value is now, and what
        the game's files give as the ways to change it - with where each
        stands and whether the character carries what it takes. A force
        field of an alarmed base answered a tool with "you temporarily
        disable the force field emitter" a hundred times and stood."""
        locks = self.locks or {}
        holds = locks.get("holds") or {}
        if not holds:
            return []
        values = obs.get("gvars") or {}
        names = locks.get("flag_names") or {}
        bag = (player or obs.get("player") or {}).get("inventory") or []

        def flag(number):
            name = names.get(str(number))
            return "game variable %d%s" % (number, " (%s in the game's list)" % name if name else "")

        def place(spots):
            return " or ".join(self.place_name(os.path.splitext(spot["file"])[0].upper(), spot["level"]) for spot in spots[:2])

        groups = {}   # (flag, value held at) -> [(the thing of the page, the script that keeps itself)]
        for thing in obs.get("objects") or []:
            for base in self.held_up(obs, thing):
                for number, value in (holds[base].get("update") or {}).get("shown") or []:
                    groups.setdefault((number, value), []).append((thing, base))
        lines = []
        for (number, value), members in sorted(groups.items()):
            down = sorted(set(low for _thing, base in members for one, low in (holds[base].get("update") or {}).get("hidden") or [] if one == number))
            now = values.get(str(number))
            things = []
            for thing, base in members:
                label = "#%d %s" % (thing["id"], thing.get("name", "thing"))
                if label not in things:
                    things.append(label)
            what = sorted(set((locks.get("what") or {}).get(base) or base for _thing, base in members))
            text = ("  - %s (worked from %s) %s put back by %s own script%s at the map's every look at itself - the game takes one right after ANY item or skill is used on "
                    "anything - for as long as %s is %d." % (", ".join(what[:3]), ", ".join(things[:4]), "is" if len(what) == 1 else "are",
                                                               "its" if len(what) == 1 else "their", "" if len(what) == 1 else "s", flag(number), value))
            if now is not None:
                text += (" IT IS %d NOW: every try on the emitter is undone in the same moment, and 'disabled' in the game's answer opens nothing." % now if now == value
                         else " It is %d now: nothing holds %s up." % (now, "it" if len(what) == 1 else "them"))
            if down:
                text += " %s only while it is %s." % ("It is down" if len(what) == 1 else "They are down", " or ".join(str(low) for low in down))
            lines.append(text)
            # Who changes that variable, by the game's files.
            ways = []
            for one in ((locks.get("switches") or {}).get(str(number)) or {}).get("by") or []:
                if one.get("person") or (down and not any(low in one.get("values") or [] for low in down)):
                    continue
                carried = next((item for item in bag if self._script(item.get("script")) == one["script"]), None)
                lying = next((obj for obj in obs.get("objects") or [] if obj.get("kind") == "item" and self._script(obj.get("script")) == one["script"]), None)
                how = " or ".join(self.WHEN.get(when, when) for when in one.get("when") or []) or "by its script"
                does = "flips it between %s" % " and ".join(str(low) for low in one["values"]) if len(one.get("values") or []) > 1 else "sets it to %s" % (one.get("values") or ["?"])[0]
                if carried is not None:
                    way = "the %s IN YOUR BAG - use_item(pid=%d) %s" % (carried.get("name", "item"), carried.get("pid", 0), does)
                    if len(one.get("values") or []) > 1 and now is not None:
                        # (A switch that flips: said by what the NEXT use would do, since a
                        # second use undoes the first - a game flipped it five times running.)
                        way += (" - ONE use now takes %s down; a second use would put %s back" % (("it", "it") if len(what) == 1 else ("them", "them")) if now == value
                                else " - %s down NOW: DO NOT use it again here, the next use would put %s back up" % (("it is", "it") if len(what) == 1 else ("they are", "them")))
                elif lying is not None:
                    way = "#%d %s lying %d hexes %s on this level (pick it up; use_item then %s)" % (lying["id"], lying["name"], lying.get("dist", 0), lying.get("dir", "?"), does)
                elif one.get("at"):
                    way = "the thing with the script '%s' (\"%s\") at %s, %s: it %s" % (one["script"], one.get("what", ""), place(one["at"]), how, does)
                elif not set(one.get("when") or []) - {"use_p_proc", "talk_p_proc"}:
                    way = "an item whose script is '%s' (\"%s\"), used from the bag with use_item: it %s - you carry none" % (one["script"], one.get("what", ""), does)
                else:
                    continue
                needs = []
                for need in one.get("needs") or []:
                    for source in need.get("set_by") or []:
                        if not source.get("at"):
                            continue   # a thing that stands on no map of the game
                        rolls = []
                        for roll in source.get("ways") or []:
                            chance = roll_chance({"kind": "skill", "name": roll["skill"], "mod": roll.get("mod", 0)}, player or obs.get("player"))
                            has = any(item.get("pid") == roll.get("pid") for item in bag) if roll.get("pid") is not None else None
                            rolls.append("%s: a %s roll at %+d%s%s" % (
                                "%s (pid %s) used on it" % (roll.get("name") or "an item", roll.get("pid")) if roll.get("how") == "item" else "the %s skill" % roll["skill"],
                                roll["skill"], roll.get("mod", 0), "" if chance is None else ", %d%% a try" % min(95, chance),
                                "" if has is None else " - you carry it" if has else " - you carry none"))
                        now_need = values.get(str(need["flag"]))
                        needs.append("%s%s, which the thing with the script '%s' (\"%s\") at %s sets %s%s" % (
                            flag(need["flag"]), "" if now_need is None else " [%d now]" % now_need, source["script"], source.get("what", ""), place(source["at"]),
                            self.WHEN.get(source.get("when"), "by its script"), " (%s)" % "; ".join(rolls) if rolls else ""))
                if needs:
                    way += "; its script reads " + " and ".join(needs[:3])
                ways.append(way)
            if ways:
                lines.append("    What changes %s, by the game's files: %s." % (flag(number), "; ".join("%s) %s" % ("abcdef"[index], way) for index, way in enumerate(ways[:5]))))
            # What sets it back.
            backs = sorted(set((rule[0], rule[1], rule[2], rule[3], label) for _thing, base in members for label in ("entry", "update")
                               for rule in (holds[base].get(label) or {}).get("sets") or [] if rule[0] == number and rule[1] == value))
            for _flag, _value, test, test_value, label in backs[:2]:
                now_test = values.get(str(test))
                lines.append("    %s while %s is %d%s, %s own script%s set%s %s back to %d: whatever switched it has to be used again then." % (
                    "Each time this map is entered" if label == "entry" else "At the map's every look at itself", flag(test), test_value,
                    "" if now_test is None else " [it is %d now]" % now_test, "its" if len(what) == 1 else "their", "" if len(what) == 1 else "s",
                    "s" if len(what) == 1 else "", flag(number), value))
        if lines:
            lines.insert(0, "WHAT KEEPS ITSELF UP ON THIS LEVEL (the game's files; the values are the game's own, now):")
        return lines

    def flip_back(self, obs, pid):
        """Whether using the carried item `pid` now would put back up
        things of this level that are down: its script flips a variable of
        the game (`switches`), things here keep themselves up while that
        variable has one value and are down at another (`holds`), and it
        has the down value now. Returns (variable, value now, what stands
        on this level by it) or None. A switch is said to flip when its
        script sets the variable to more than one value."""
        locks = self.locks or {}
        holds, values = locks.get("holds") or {}, obs.get("gvars") or {}
        item = next((one for one in (obs.get("player") or {}).get("inventory") or [] if one.get("pid") == pid), None)
        script = self._script((item or {}).get("script"))
        if not script or not holds or obs.get("mode") != "map":
            return None
        for number, entry in (locks.get("switches") or {}).items():
            if not any(one["script"] == script and len(one.get("values") or []) > 1 for one in entry.get("by") or []):
                continue
            now = values.get(str(number))
            up, down, names = set(), set(), []
            for thing in obs.get("objects") or []:
                for base in self.held_up(obs, thing):
                    update = holds[base].get("update") or {}
                    up.update(value for flag, value in update.get("shown") or [] if str(flag) == str(number))
                    down.update(value for flag, value in update.get("hidden") or [] if str(flag) == str(number))
                    name = (locks.get("what") or {}).get(base) or base
                    if name not in names:
                        names.append(name)
            # (Where some things of the level stand at the very value others fall at, nothing is said.)
            if now is not None and now in down and now not in up and names:
                return int(number), now, names
        return None

    def lock_risk(self, thing):
        """What the script of a thing can itself do when a skill or an item
        is used on it (the game's files): {"flags": [...], "does": [...]}."""
        return ((self.locks or {}).get("risks") or {}).get(self._script(thing.get("script"))) or {}

    def risk_note(self, thing):
        """The same in words, for the line of a thing, or None."""
        risk = self.lock_risk(thing)
        parts = []
        if "explosion" in (risk.get("does") or []):
            parts.append("set off an EXPLOSION (a trap: if its script answers to the Traps skill, that comes first)")
        if any(harm in (risk.get("does") or []) for harm in ("hurt", "poison", "radiation")):
            parts.append("hurt the one who works it")
        if "attack" in (risk.get("does") or []):
            parts.append("start an attack")
        for flag in risk.get("flags") or []:
            parts.append("set the game's flag '%s'%s" % (flag, " (everybody of that side becomes an enemy for good)" if flag.startswith("enemy_") else ""))
        if not parts:
            return None
        return "ITS SCRIPT CAN ALSO, when a skill or an item is used on it: " + "; ".join(parts[:5])

    # ---- who looks at what the character wears (guards.json, "looks")

    def looked_for(self, obs):
        """The kinds of thing (pids) that somebody alive on this level looks
        for on the character's body (the game's files)."""
        looks = (self.guards or {}).get("looks") or {}
        found = set()
        for critter in obs.get("critters") or []:
            if critter.get("dead") or critter.get("party_member"):
                continue
            for worn in (looks.get(self._script(critter.get("script"))) or {}).get("wears") or []:
                found.add(worn["pid"])
        return found

    def wear_lines(self, obs):
        """Lines for both models about the living people of this level whose
        script reads what the character WEARS (the game's files): which
        kind of thing, for whom it counts only when nobody walks with the
        character, who also asks about a weapon in the hands - and where
        that thing is now. The guards of the last rooms of the game take a
        figure in robes, alone, for one of their own; the robes lay in a
        companion's bag while the character walked past them in power
        armour with a companion and a pistol in hand."""
        looks = (self.guards or {}).get("looks") or {}
        if not looks or not obs.get("in_game") or obs.get("mode") != "map":
            return []
        kinds = {}
        for critter in obs.get("critters") or []:
            if critter.get("dead") or critter.get("party_member"):
                continue
            entry = looks.get(self._script(critter.get("script")))
            for worn in (entry or {}).get("wears") or []:
                kind = kinds.setdefault(worn["pid"], {"name": worn.get("name") or "item %d" % worn["pid"], "who": {}, "alone": {}, "hands": {}})
                name = critter.get("name", "somebody")
                kind["who"][name] = kind["who"].get(name, 0) + 1
                if entry.get("counts_alone"):
                    kind["alone"][name] = kind["alone"].get(name, 0) + 1
                if entry.get("hands"):
                    kind["hands"][name] = kind["hands"].get(name, 0) + 1
        if not kinds:
            return []

        def names(counted):
            return ", ".join("%s%s" % (name, " x%d" % count if count > 1 else "") for name, count in sorted(counted.items()))
        player = obs.get("player") or {}
        bag = player.get("inventory") or []
        worn_now = next((item for item in bag if item.get("equipped") == "armor"), None)
        # (Of the character's hands a script is shown only the one in use.)
        armed = [item["name"] for item in bag if item.get("equipped") == "%s_hand" % player.get("active_hand", "left") and item.get("type") == "weapon"]
        friends = [critter for critter in obs.get("critters") or [] if critter.get("party_member") and not critter.get("dead")]
        lines = ["WHO ON THIS LEVEL LOOKS AT WHAT YOU WEAR (the game's files: their scripts read what is WORN - the same thing in a bag does not count):"]
        for pid, kind in sorted(kinds.items()):
            text = "  %s (pid %d) is what %s look%s for." % (kind["name"], pid, names(kind["who"]), "s" if sum(kind["who"].values()) == 1 else "")
            if kind["alone"]:
                text += " To %s it counts ONLY WHEN NOBODY WALKS WITH YOU - %s." % (
                    "all of them" if kind["alone"] == kind["who"] else names(kind["alone"]),
                    "now %s do%s (order_companion(id, \"leave\") makes one leave the party and stay behind; a talk takes it back later, if its lines allow)" % (
                        ", ".join("#%d %s" % (friend["id"], friend["name"]) for friend in friends[:4]), "es" if len(friends) == 1 else "") if friends else "nobody does now")
            if kind["hands"]:
                text += " %s also ask%s whether a WEAPON is in the hand you use (the active one; the other hand is not shown to a script) - %s." % (
                    "All of them" if kind["hands"] == kind["who"] else names(kind["hands"]), "s" if sum(kind["hands"].values()) == 1 else "",
                    "now the %s is (holster_weapon() puts it away)" % armed[0] if armed else "none is now")
            if worn_now is not None and worn_now.get("pid") == pid:
                text += " YOU WEAR IT NOW."
            else:
                wearing = "You wear %s" % worn_now["name"] if worn_now is not None else "You wear nothing"
                keeper = next((friend for friend in friends if any(item.get("pid") == pid for item in friend.get("carries") or [])), None)
                body = next((critter for critter in obs.get("critters") or [] if critter.get("dead") and any(item.get("pid") == pid for item in critter.get("carries") or [])), None)
                if any(item.get("pid") == pid for item in bag):
                    text += " %s; the %s is IN YOUR BAG: equip(pid=%d) puts it on (what you wear now comes off, and its protection with it)." % (wearing, kind["name"], pid)
                elif keeper is not None:
                    # (A full bag takes nothing: said before the try, with what makes room.)
                    # (A full bag takes nothing: said before the try, with what makes room.)
                    weight = next((item.get("weight", 0) for item in keeper.get("carries") or [] if item.get("pid") == pid), 0)
                    room = player.get("carry_max", 10 ** 6) - player.get("carry_weight", 0)
                    text += " %s; your companion #%d %s carries the %s (take_item with qty 1 brings it over%s, equip(pid=%d) puts it on)." % (
                        wearing, keeper["id"], keeper["name"], kind["name"],
                        " - BUT it weighs %d lbs and your bag has room for %d: make room first - drop_item what you can spare, or give_item that companion "
                        "something (it has room for %d lbs more)" % (weight, max(0, room), max(0, keeper.get("carry_max", 0) - keeper.get("carry_weight", 0)))
                        if weight > room else "", pid)
                elif body is not None:
                    text += " %s; the body #%d %s on this level has the %s (search it)." % (wearing, body["id"], body["name"], kind["name"])
                else:
                    text += " %s; no %s in your bag, with a companion or on a body in sight." % (wearing, kind["name"])
            lines.append(text)
        lines.append("  What each of them does with a stranger is in their own notes and lines; the files say for sure only what they look at. A plan that walks "
                     "past them counts on all of it at once: the thing worn, the hands, who walks along.")
        return lines

    def key_lines(self, obs, player=None):
        """Lines about the things in the bag that open something: a script on
        an item belongs to that one item, and the game names it."""
        keys = (self.locks or {}).get("keys") or {}
        things = (self.locks or {}).get("things") or {}
        lines = []
        for item in (player or {}).get("inventory") or []:
            entry = keys.get(self._script(item.get("script")))
            if not entry:
                continue
            opened = []
            for base in entry.get("opens") or []:
                thing = things.get(base) or {}
                opened.append("%s%s" % (thing.get("what") or base, self._spot(thing.get("at")) if thing.get("at") else ""))
            lines.append("- %s: used by hand - use_item(pid=%d) - it tells what a lock opens to%s. The lock: %s. After the item has been used, use that thing by hand; no roll, no lockpick." % (
                item.get("name", "thing"), item.get("pid", 0), " (\"%s\")" % entry["says"] if entry.get("says") else "", "; ".join(opened) or "not known"))
        return lines

    # ---- how a task of the Pip-Boy can be finished (tasks.json)

    @staticmethod
    def _spot(at):
        """Where a thing or a person of a way stands, in a few words."""
        if not at:
            return " (it stands on no map of the atlas as the game begins: it may not be in the game as it is now)"
        first = at[0]
        base = os.path.splitext(str(first.get("file", "")))[0].upper()
        return " at %s: %s level %s" % (first.get("town") or first.get("name") or "?", base, first.get("level", 1))

    @staticmethod
    def _whom(way):
        return "%s%s" % (way.get("script", "?"), " (\"%s\")" % way["what"] if way.get("what") else "")

    def _task(self, text):
        """The entry of tasks.json for a task as the Pip-Boy words it."""
        return self.tasks.get(text) or self.tasks.get(str(text).strip())

    def task_lines(self, quests, player=None):
        """Lines for the one who plans: every way the game's scripts have of
        setting an OPEN task of the Pip-Boy done - by a conversation (how
        many lines, the Intelligence they ask for, the rolls on the way with
        the character's chance at them now, a thing to be shown and who
        hands it over), or by something that has to happen to a thing or a
        person. Read from the game's files: what the game allows, not what
        will work. A party that only counted fights 'gathered strength' for
        two thousand decisions before a task that has a way of words."""
        lines = []
        for quest in quests or []:
            if quest.get("completed"):
                continue
            entry = self._task(quest.get("text"))
            if not entry or not entry.get("ways"):
                continue
            lines.append("- %s" % quest["text"])
            # Ways of words that differ only in their last line are one way with a choice at its end.
            grouped = {}
            for way in entry["ways"]:
                if way.get("how") == "talk":
                    steps = way.get("steps") or []
                    key = (way["script"], json.dumps(steps[:-1] if steps and "say" in steps[-1] else steps, sort_keys=True))
                    grouped.setdefault(key, []).append(way)
            done = set()
            told = {}   # conversation -> ways already written out
            for way in entry["ways"]:
                where = self._spot(way.get("at"))
                if way.get("how") != "talk":
                    lines.append("    * IT IS DONE WHEN %s%s: %s%s%s" % (self._whom(way), where, way.get("when", "its script says so"),
                                                                     " (the %s skill)" % way["skill"] if way.get("skill") else "",
                                                                     self.count_words([way])))
                    continue
                steps = way.get("steps") or []
                key = (way["script"], json.dumps(steps[:-1] if steps and "say" in steps[-1] else steps, sort_keys=True))
                if key in done:
                    continue
                done.add(key)
                same = grouped[key]
                says = [step for step in steps if "say" in step]
                rolls = [step for step in steps if "roll" in step]
                shown = [step for step in steps if "carry" in step and step.get("must") == "have it"]
                # One conversation often has several endings that all set
                # the task done: the first is written out, and one more when
                # it shows a thing from the bag; the rest are counted.
                before = told.setdefault(way["script"], [])
                if before and not (shown and not any(earlier for earlier in before if earlier == "shown")):
                    before.append("more")
                    continue
                before.append("shown" if shown else "plain")
                text = "    * BY WORDS, no fight: the conversation with %s%s - %d line(s) to say" % (self._whom(way), where, len(says))
                wits = max([step.get("iq", 0) for step in says] or [0])
                if wits > 0:
                    have = ((player or {}).get("special") or {}).get(STAT_KEYS.get("Intelligence", "")) if player else None
                    text += " (the highest Intelligence a line asks for: %d%s)" % (wits, "" if have is None else "; yours is %d" % have)
                if rolls:
                    chances, parts = 1.0, []
                    for roll in rolls:
                        chance = roll_chance({"kind": roll.get("kind", "skill"), "name": roll["roll"], "mod": roll.get("mod", 0)}, player)
                        need = "must pass" if roll.get("must") == "pass" else "must FAIL"
                        if chance is None:
                            parts.append("%s %+d %s" % (roll["roll"], roll.get("mod", 0), need))
                            chances = None
                        else:
                            if roll.get("must") != "pass":
                                chance = 100 - chance
                            # The game lets no roll be surer than 95 in 100.
                            chance = min(95, chance) if roll.get("kind", "skill") == "skill" else chance
                            parts.append("%s %+d %s (your chance now %d%%)" % (roll["roll"], roll.get("mod", 0), need, chance))
                            chances = None if chances is None else chances * chance / 100.0
                    text += "; rolls on the way: %s%s" % (", ".join(parts), "" if chances is None or len(rolls) < 2 else " - all of them together about %d%%" % round(chances * 100))
                else:
                    text += "; no roll on the way"
                for step in shown:
                    carried = any(item.get("pid") == step.get("pid") for item in (player or {}).get("inventory", [])) if player else None
                    if step.get("for_line"):
                        # A line the script offers only with the thing in the bag: without it the way stops there.
                        text += "; its line \"%s\" is OFFERED ONLY when you carry %s%s%s (%s" % (
                            step["for_line"][:70], step["carry"], " or the game's flag '%s' is set" % step["or_flag"] if step.get("or_flag") else "",
                            "" if carried else " - without that the line never comes up and this way cannot be walked to its end",
                            "YOU CARRY IT" if carried else "you do NOT carry it" if carried is not None else "carried or not is not known")
                    else:
                        text += "; it asks for %s shown from the bag (%s" % (step["carry"], "YOU CARRY IT" if carried else "you do NOT carry it" if carried is not None else "carried or not is not known")
                    sources = ((entry.get("needs") or {}).get(step["carry"]) or {}).get("from") or []
                    if sources and not carried:
                        text += ": handed over by " + " or ".join(
                            "%s%s%s" % (self._whom(source), self._spot(source.get("at")), ", on the line \"%s\"" % source["line"] if source.get("line") else "") for source in sources[:2])
                    text += ")"
                for step in steps:
                    # (The task's own flag is left out: that the task is open is no news.)
                    if "flag" in step and step.get("for_line") and step["flag"] != entry.get("flag"):
                        text += "; its line \"%s\" is offered only while the game's flag '%s' %s %s" % (step["for_line"][:70], step["flag"], step.get("sign", "!="), step.get("value", 0))
                if len(same) > 1:
                    text += "; at its end one of %d lines finishes it, each marked in the conversation with what it does" % len(same)
                text += self.count_words(same)
                if way.get("skill_first"):
                    chance = roll_chance({"kind": "skill", "name": way["skill_first"], "mod": 0}, player)
                    text += ". Its script also answers the %s skill used on it, decided by a roll%s: where the conversation does not open, that is what opens it" % (
                        way["skill_first"], "" if chance is None else " (your chance now about %d%%)" % min(95, chance))
                if way.get("ends_with") and len(same) == 1:
                    text += ". It ends with: \"%s\"" % way["ends_with"][:90]
                lines.append(text + ". The lines of this way are marked in the conversation itself (ON THE WAY).")
            for script, before in told.items():
                if before.count("more"):
                    lines.append("    * (%d more ending(s) of the conversation with %s set the task done too; their lines are marked there as well)" % (before.count("more"), script))
        return lines

    def count_words(self, ways):
        """For the plan: the countdown the ways of one ending start, and how
        they differ in it."""
        counts = sorted((way["count"] for way in ways if way.get("count") is not None), reverse=True)
        if not counts:
            return ""
        text = (". IT STARTS A COUNTDOWN: %d seconds of game time to get out to the world map, then the place is destroyed with whoever is still inside "
                "(a lost game)" % counts[0])
        if len(counts) > 1 and counts[-1] != counts[0]:
            text += " - that is the line that leaves the most; the others leave %s%s" % (
                ", ".join(str(left) for left in counts[1:]), " (a line that leaves %d is the end of the game)" % counts[-1] if counts[-1] <= self.NO_TIME else "")
        return text + ". Have the way out known and the party ready BEFORE it: a rest, First Aid, the Doctor skill or a book do not fit into a countdown"

    def withheld(self, script, dialog, player=None, quests=None):
        """Lines the script has at this point of a conversation and does NOT
        offer now, where the game's files tell what it asks for before it
        offers them (a thing in the bag, a flag of the game): one line of
        text each. The point of the conversation is known by the lines that
        are offered. A way through the Master's talk stopped at a line that
        never came up, and nothing on the page said why."""
        nodes = self.dialogs.get(self._script(script)) or {}
        offered = [str(option.get("leads_to") or "").lower() for option in dialog.get("options", [])]
        plain = lambda text: " ".join(str(text or "").lstrip("* ").split())[:40]  # noqa: E731
        texts = [plain(option.get("text")) for option in dialog.get("options", [])]
        if not offered or not nodes:
            return []
        carried = set(item.get("pid") for item in (player or {}).get("inventory", [])) if player else None
        for node in nodes.values():
            has = node.get("options") or []
            if not any(option.get("needs") for option in has):
                continue
            leads = [str(option.get("leads_to") or "").lower() for option in has]
            if not all(target in leads for target in offered) or (node.get("says") and dialog.get("reply") and plain(node["says"]) != plain(dialog["reply"])):
                continue
            lines = []
            for option in has:
                target = str(option.get("leads_to") or "").lower()
                if not option.get("needs") or plain(option.get("text")) in texts:
                    continue
                asks = []
                for group in option["needs"]:
                    parts = []
                    for term in group:
                        if "carry" in term:
                            have = None if carried is None else term["carry"] in carried
                            parts.append("you %s %s%s" % ("do not carry" if term.get("not") else "carry", term.get("item") or "item %s" % term["carry"],
                                                          "" if have is None else " (you carry it)" if have else " (you do NOT carry it)"))
                        else:
                            parts.append("the game's flag '%s' %s %s" % (term.get("flag"), term.get("sign", "!="), term.get("value", 0)))
                    asks.append(" or ".join(parts))
                text = "\"%s\" - the script offers it only when %s" % ((option.get("text") or "...")[:90], "; and ".join(asks))
                way = self.on_the_way(script, target, quests)
                if way:
                    text += ". It is " + way
                lines.append(text)
            if lines:
                return lines
        return []

    def on_the_way(self, script, leads_to, quests):
        """A note for a line of a conversation that lies on a way to finish
        an open task (see `task_lines`), or None: which task, and for the
        line that finishes it what that line does."""
        base = self._script(script)
        target = str(leads_to or "").lower()
        if not base or not target or not self.tasks:
            return None
        for quest in quests or []:
            if quest.get("completed"):
                continue
            entry = self._task(quest.get("text"))
            for way in (entry or {}).get("ways") or []:
                if way.get("how") != "talk" or way.get("script") != base:
                    continue
                says = [step for step in way.get("steps") or [] if "say" in step]
                for index, step in enumerate(says):
                    if step.get("to") == target:
                        last = index == len(says) - 1
                        meaning = way.get("also_said_as") if last and way.get("also_said_as") else None
                        if last and way.get("count") is not None:
                            # Several lines end the task, each with another
                            # countdown: only the longest is a way.
                            most = max(other.get("count", 0) for other in entry["ways"] if other.get("how") == "talk" and other.get("script") == base)
                            if way["count"] < most:
                                return ("it sets '%s' done too, but NOT THIS ONE: it leaves a countdown of %d second(s) where another line here leaves %d%s" % (
                                    quest["text"], way["count"], most, ": this one is \"%s\"" % meaning if meaning else ""))
                        return "ON THE WAY that the game's files give to finish '%s' (line %d of %d%s)%s" % (
                            quest["text"], index + 1, len(says), ", the one that ends it" if last and not any("roll" in later for later in (way.get("steps") or [])[(way.get("steps") or []).index(step) + 1:]) else "",
                            ": this one is \"%s\"" % meaning if meaning else "")
        return None

    @staticmethod
    def _script(name):
        return os.path.splitext(os.path.basename(str(name or "").replace("\\", "/")))[0].lower()

    def watcher(self, obs, tile):
        """The living person on this level whose script watches the hex
        `tile` by itself (guards.json, from the game's files): (person, how
        near is too near, what is known of the script), or None. Whether
        the person looks that way just now is not asked - it turns, walks
        and comes back."""
        people = (self.guards or {}).get("people") or {}
        if tile is None or not people:
            return None
        for critter in obs.get("critters") or []:
            if critter.get("dead") or critter.get("party_member"):
                continue
            entry = people.get(self._script(critter.get("script")))
            if not entry:
                continue
            for spot, within in entry.get("ground") or []:
                if hexes(tile, spot) < within:
                    return critter, within, entry
        return None

    def listener(self, obs, thing):
        """The living person on this level whose script hears this thing: the
        thing's script raises a flag of the map when it is opened or touched,
        and the person's script reads that flag by itself and then talks or
        attacks - seen or not (the door of a man's quarters, his locker).
        (person, what is known of the script), or None."""
        flags = set(((self.guards or {}).get("things") or {}).get(self._script(thing.get("script")), []))
        people = (self.guards or {}).get("people") or {}
        if not flags or not people:
            return None
        for critter in obs.get("critters") or []:
            if critter.get("dead") or critter.get("party_member"):
                continue
            entry = people.get(self._script(critter.get("script")))
            if entry and flags & set(entry.get("hears") or []):
                return critter, entry
        return None

    def guard_text(self, entry):
        """What a person's script does to whoever it catches."""
        does = entry.get("does") or []
        text = "stops the character with a talk nobody asked for" if "talk" in does else "does not talk first"
        if "attack" in does:
            text += " and can attack at once"
        if entry.get("flags"):
            text += "; his script can then set the game's flag %s (%s)" % (
                ", ".join("'%s'" % flag for flag in entry["flags"]),
                "everybody of his side becomes an enemy for good" if any(flag.startswith("enemy_") for flag in entry["flags"]) else "it changes the game")
        return text

    def guard_note(self, obs, critter):
        """A warning on the line of a person who watches a piece of ground
        or listens for the things of this level, or None."""
        people = (self.guards or {}).get("people") or {}
        entry = people.get(self._script(critter.get("script"))) if not critter.get("party_member") and not critter.get("dead") else None
        if not entry:
            return None
        parts = []
        if entry.get("ground"):
            parts.append("watches the ground within %s by himself" % " and ".join("%d hexes of tile %d" % (within, spot) for spot, within in entry["ground"][:3]))
        rings = [thing for thing in obs.get("objects") or [] if set(((self.guards or {}).get("things") or {}).get(self._script(thing.get("script")), []))
                 & set(entry.get("hears") or [])]
        if rings:
            parts.append("hears it, seen or not, when %s of this level %s opened or touched" % (
                ", ".join("#%d %s" % (thing["id"], thing["name"]) for thing in rings[:5]), "is" if len(rings) == 1 else "are"))
        if not parts:
            return None
        return "THE GAME'S FILES: %s, and then %s - keep away from what is his (it is marked)" % (" and ".join(parts), self.guard_text(entry))

    def ground_note(self, obs, thing):
        """A warning on the line of a thing that stands on watched ground or
        that rings for somebody, or None."""
        found = self.watcher(obs, thing.get("tile"))
        if found is not None:
            critter, within, entry = found
            return "ON GROUND WATCHED BY %s (the game's files): whoever he sees within %d hexes of his things he %s. Do not go near it - walking up to it is enough" % (
                critter.get("name", "somebody"), within, self.guard_text(entry))
        heard = self.listener(obs, thing)
        if heard is None:
            return None
        critter, entry = heard
        if thing.get("kind") == "door":
            return ("ITS OPENING IS HEARD BY %s (the game's files), seen or not: he %s. Code does not open it on the way anywhere; open it yourself "
                    "only where you were let in" % (critter.get("name", "somebody"), self.guard_text(entry)))
        return "RINGS FOR %s WHEN TOUCHED (the game's files), seen or not: he %s. It is his, not loot - leave it" % (critter.get("name", "somebody"), self.guard_text(entry))

    # Where an exit of a level leads when it leaves the maps of a town: the
    # survey marks the world map and the town map (which has the world map
    # one key away) this way.
    OUTSIDE = ("*world", "*town")

    def levels(self):
        """Every level of every map of the atlas, by (FILE, level)."""
        if self._levels is None:
            self._levels = {}
            for entry in self.maps.values():
                base = os.path.splitext(str(entry.get("file", "")))[0].upper()
                many = len(entry.get("levels", [])) > 1
                for level in entry.get("levels", []):
                    self._levels[(base, level.get("level"))] = {"file": base, "level": level.get("level"), "name": entry.get("name", ""), "many": many,
                                                               "links": level.get("links") or []}
        return self._levels

    def place_name(self, base, level):
        """A level as the models know it: 'Brotherhood (BROHD12) level 2'."""
        known = self.levels().get((base, level)) or {}
        return "%s (%s)%s" % (known.get("name") or "map", base, " level %d" % level if known.get("many") or level > 1 else "")

    def way_out(self, map_file, level):
        """The shortest way from a level to the world map over the ways off
        a level the game's files tell (exit tiles, stairs, ladders, lifts with
        the floor each key rides to): a list of steps `{"via", "key", "file",
        "level"}`, the last of them the exit itself (file '*world' or
        '*town'). [] is never returned: a level with its own exit gives that
        one step. None when the atlas knows no way (or was built before the
        ways were surveyed)."""
        levels = self.levels()
        start = (os.path.splitext(os.path.basename(str(map_file)))[0].upper(), level)
        if start not in levels:
            return None
        came = {start: None}
        queue = [start]
        while queue:
            node = queue.pop(0)
            links = levels[node]["links"]
            for link in links:
                if link.get("file") in self.OUTSIDE:
                    steps = [dict(link)]
                    while came[node] is not None:
                        node, step = came[node]
                        steps.insert(0, step)
                    return steps
            for link in links:
                # Only the ways the map's own data and the table of lifts
                # give: a way a script makes (it names the map, not the
                # level it lands on) and a person who takes the character
                # somewhere are told in the atlas, not walked by this line.
                if link.get("via") in ("taken", "script") or not link.get("level"):
                    continue
                target = (link.get("file"), link.get("level"))
                if target in levels and target not in came:
                    came[target] = (node, dict(link))
                    queue.append(target)
        return None

    def thing(self, script):
        """What is known of the thing that runs `script` (the name the game
        gives for an object's script), or None."""
        if not script:
            return None
        return self.things.get(os.path.splitext(os.path.basename(str(script).replace("\\", "/")))[0].lower())

    # Procedures a person's script runs by itself, with nobody talking to it.
    UNASKED = ("critter_p_proc", "map_update_p_proc", "timed_event_p_proc")

    def taker_note(self, script, player=None):
        """A warning for a person whose script, by itself and without a word
        of conversation, takes away a thing the character carries right now
        (a man of the Brotherhood and the part of a suit of armour: carried
        past him it was lost, and the party thrown out). None otherwise."""
        if not script or not player:
            return None
        nodes = self.dialogs.get(os.path.splitext(os.path.basename(str(script).replace("\\", "/")))[0].lower()) or {}
        carried = set(item.get("name") for item in player.get("inventory") or [])
        mark = "an item changes hands (taken: "
        taken = []
        for name in self.UNASKED:
            for effect in (nodes.get(name) or {}).get("effects") or []:
                if effect.startswith(mark):
                    taken += [item.strip() for item in effect[len(mark):-1].split(",") if item.strip() in carried and item.strip() not in taken]
        if not taken:
            return None
        return "THE GAME'S FILES: takes %s from whoever carries it within his sight, with no talk first - keep out of his sight while it is in your bag" % ", ".join(taken)

    def carry_note(self, script, player=None):
        """A note for a person whose script, when it is met, looks whether
        the character carries a certain thing (a guard and a badge, a
        mechanic and a part): the thing, whether it is in the bag now, and
        in whose conversation it is handed over. None otherwise. A guard of
        the last stairs of the game asks for a badge that a man two rooms
        away gives for a polite word; nothing said the two belong together."""
        if not script:
            return None
        nodes = self.dialogs.get(self._script(script)) or {}
        mark = "depends on whether you carry: "
        wanted = []
        for name in ("start", "critter_p_proc", "talk_p_proc", "map_enter_p_proc"):
            for effect in (nodes.get(name) or {}).get("effects") or []:
                if effect.startswith(mark):
                    wanted += [item.strip() for item in effect[len(mark):].split(",") if item.strip() and item.strip() not in wanted]
        if not wanted:
            return None
        if getattr(self, "_givers", None) is None:
            self._givers = {}
            given = "an item changes hands (given: "
            for base, others in self.dialogs.items():
                for node in others.values():
                    for effect in (node or {}).get("effects") or []:
                        if effect.startswith(given):
                            for item in effect[len(given):-1].split(","):
                                if len(base) > 1 and base not in self._givers.setdefault(item.strip(), []):
                                    self._givers[item.strip()].append(base)
        carried = set(item.get("name") for item in (player or {}).get("inventory") or [])
        parts = []
        for item in wanted[:3]:
            text = "%s (%s" % (item, "YOU CARRY IT" if item in carried else "you do NOT carry it" if player else "carried or not is not known")
            givers = [base for base in self._givers.get(item, []) if base != self._script(script)]
            if givers and item not in carried:
                text += "; handed over in the conversation with %s" % " or ".join(givers[:3])
            parts.append(text + ")")
        return "THE GAME'S FILES: how this one meets you depends on whether you carry %s" % ", ".join(parts)

    def thing_note(self, script, player=None):
        """One line for a thing that makes an item when a skill is used on
        it (or a hand laid on it): what, how, what has to be done first and
        by whom, and what the game can answer. From the game's own files -
        what may happen, not what will."""
        entry = self.thing(script)
        if not entry or not entry.get("makes"):
            return None
        return thing_text(entry, player)

    def atlas(self, town, everything):
        """Lines describing the maps of the game: the current town in detail,
        the rest of the world (when `everything`) as one line per town."""
        by_town = {}
        for entry in self.maps.values():
            by_town.setdefault(entry.get("town") or "wilderness / special", []).append(entry)
        lines = []
        for name in sorted(by_town, key=lambda key: (key != town, key)):
            entries = sorted(by_town[name], key=lambda entry: entry["file"])
            if name == town:
                for entry in entries:
                    for level in entry.get("levels", []):
                        text = "%s \"%s\" level %d" % (entry["file"], entry.get("name", ""), level["level"])
                        links = level.get("exits", []) + level.get("passages", [])
                        if links:
                            text += " -> " + ", ".join(links)
                        if level.get("people"):
                            text += "; people: " + ", ".join(sorted(level["people"])[:14])
                        if level.get("creatures"):
                            text += "; creatures: " + ", ".join("%s x%d" % pair for pair in sorted(level["creatures"].items())[:8])
                        if level.get("locked_doors"):
                            text += "; %d locked doors" % level["locked_doors"]
                        if level.get("containers"):
                            text += "; %d containers" % level["containers"]
                        lines.append(text)
            elif everything:
                lines.append("%s: %s" % (name, ", ".join("%s \"%s\"" % (entry["file"], entry.get("name", "")) for entry in entries)))
        return lines

    def option_effects(self, script, proc, player=None):
        """What the script behind a dialog option may do, as one line. A line
        decided by a roll says so first: which skill or stat, the chance the
        character has right now, and what follows either way."""
        if not proc:
            return None
        base = os.path.splitext(os.path.basename(script.replace("\\", "/")))[0].lower()
        entry = self.dialogs.get(base, {}).get(proc.lower())
        if not entry:
            return None
        if entry.get("ends_game"):
            return ("THIS LINE ENDS THE GAME (the game's files: after it the script gives the game's own signal that it is over). "
                    "With the main tasks not done that is a LOST game and a save to load, never a way on")
        ahead = self.further_on(base, proc.lower())
        if entry.get("roll"):
            return roll_text(entry["roll"], player) + ("; " + ahead if ahead else "")
        parts = []
        effects = list(entry.get("effects") or [])
        if entry.get("count") is not None:
            # How many seconds a line leaves is the whole difference between
            # the endings of such a conversation (the Vats computer: 300,
            # 270, 60 and 1 - the last is the end of the game).
            parts.append(self.count_note(base, proc.lower(), entry["count"]))
            effects = [effect for effect in effects if not effect.startswith(("STARTS A COUNTDOWN", "THE GAME ENDS on this line (it starts"))]
        if effects:
            parts.append("may: " + ", ".join(effects[:6]))
        if entry.get("says"):
            parts.append(answer_text(entry))
        if ahead:
            parts.append(ahead)
        return "; ".join(parts) or None

    # A countdown of so few seconds is no countdown: the line ends the game.
    NO_TIME = 10

    def count_note(self, base, proc, seconds):
        """What a line that starts a countdown leaves, and how that stands
        beside the other lines of the same conversation that start one."""
        others = sorted((node["count"] for name, node in (self.dialogs.get(base) or {}).items()
                         if isinstance(node, dict) and node.get("count") is not None and name not in ("start", "..............")), reverse=True)
        most = others[0] if others else seconds
        if seconds <= self.NO_TIME:
            return ("THIS LINE ENDS THE GAME: it starts a countdown of %d second(s), and the place is destroyed with you inside - a LOST game and a "
                    "save to load, never a way on" % seconds)
        text = ("THIS LINE STARTS A COUNTDOWN: %d SECONDS of game time to walk out to the world map - when they run out the place is destroyed with "
                "whoever is still inside, a lost game" % seconds)
        if seconds < most:
            text += " (ANOTHER LINE HERE LEAVES %d SECONDS: take that one, not this)" % most
        elif len(others) > 1:
            text += " (the most any line here leaves; the others leave %s)" % ", ".join(str(left) for left in others if left != most or others.count(most) > 1)[:60]
        return text + ". Know the way out before you say it: nothing but walking fits into a countdown"

    # What is worth knowing of a line that lies further on in a conversation.
    AHEAD = ("sets ", "an item changes hands (given", "gives XP", "+", "takes radiation off you", "THE GAME ENDS", "STARTS A COUNTDOWN")

    def further_on(self, base, proc, depth=4, shown=2):
        """What the conversation can come to a few lines after this one: a
        task given (a variable of the game set), an item handed over,
        experience. The option notes look one line ahead; a task that takes
        three more lines to reach was passed by with "Thanks a lot, bye."
        Returns one piece of text, or None. A line shows in the game only
        when its conditions hold, so this is what may come, not what will."""
        nodes = self.dialogs.get(base, {})
        start = nodes.get(proc)
        if not start:
            return None
        known = set(start.get("effects") or [])
        seen = {proc}
        frontier = [(proc, [])]
        found = []
        for _ in range(depth):
            following = []
            for name, path in frontier:
                for option in (nodes.get(name) or {}).get("options", []):
                    target = (option.get("leads_to") or "").lower()
                    if not target or target in seen or target not in nodes:
                        continue
                    seen.add(target)
                    said = path + [option.get("text") or "..."]
                    gains = [effect for effect in nodes[target].get("effects") or []
                             if effect.startswith(self.AHEAD) and effect not in known]
                    if gains:
                        known.update(gains)
                        found.append((said, gains))
                    following.append((target, said))
            frontier = following
            if len(found) >= shown or not frontier:
                break
        if not found:
            return None
        texts = []
        for said, gains in found[:shown]:
            text = "%s, after %s" % (", ".join(gains[:3]), " > ".join("'%s'" % line[:60] for line in said))
            if texts and len("; ".join(texts + [text])) > 300:
                break
            texts.append(text)
        return "further on this may come: " + "; ".join(texts)


def thing_text(entry, player=None, place=False):
    """The words for one entry of things.json (see knowledge_build.things)."""
    ways = []
    for skill in entry.get("skills") or []:
        level = ((player or {}).get("skills") or {}).get(skill.replace(" ", "_"))
        ways.append("the %s skill used on it%s" % (skill.capitalize(), " (yours: %d%%)" % level if level is not None else ""))
    if "hand" in (entry.get("ways") or []):
        ways.append("a hand laid on it (use)")
    made = " and ".join(sorted(set(item["item"] for item in entry["makes"])))
    text = "%s makes %s (it lands %s)" % (" or ".join(ways) or "using it", made, entry["makes"][0].get("lands", "by it"))
    if entry.get("roll"):
        text += " when a roll of the skill passes"
    if entry.get("xp"):
        text += ", +%d XP" % entry["xp"]
    first = []
    for step in (entry.get("first") or [])[:2]:
        words = "%s's conversation" % step["who"].split("~")[0].capitalize()
        if step.get("line"):
            words += ", the line '%s'" % step["line"][:60]
        deeds = (["takes " + ", ".join(step["takes"])] if step.get("takes") else []) + (["gives " + ", ".join(step["gives"])] if step.get("gives") else [])
        if deeds:
            words += " (%s)" % "; ".join(deeds)
        first.append(words)
    if first:
        text += ". FIRST, or it does nothing: " + "; or ".join(first)
    for need in (entry.get("compares_skill") or [])[:2]:
        text += ". It compares your %s with %d" % (need["skill"].capitalize(), need["against"])
    if entry.get("roll") and entry.get("compares_skill"):
        text += ". A failed roll may shut it until the skill is that high: code saves before the try, load_game takes a failed one back"
    elif entry.get("roll"):
        text += ". A roll that fails may cost something: code saves before the try"
    says = [line for line in entry.get("says") or [] if line != "That does nothing." and "experience points" not in line][:4]
    if says:
        text += ". It can say: " + " / ".join("\"%s\"" % line[:90] for line in says)
    if place and entry.get("at"):
        text = "%s (%s) - %s" % (entry.get("thing", "a thing"), "; ".join("%s, %s level %d" % (spot.get("town") or spot.get("name") or "?", os.path.splitext(spot["file"])[0], spot["level"])
                                                                              for spot in entry["at"][:2]), text)
    return text


def static_roll(notes):
    """Whether the note from the scripts (the first of `notes`) is one of a
    line decided by a roll."""
    return bool(notes) and notes[0].startswith("script: DECIDED BY A HIDDEN ROLL")


STAT_KEYS = {"Strength": "ST", "Perception": "PE", "Endurance": "EN", "Charisma": "CH", "Intelligence": "IN", "Agility": "AG", "Luck": "LK"}


def answer_text(branch):
    """'they answer in anger "...", and the talk ends there'."""
    text = "they answer%s: \"%s\"" % ({"bad": " in anger", "good": " kindly"}.get(branch.get("mood"), ""), branch["says"][:110])
    if branch.get("ends"):
        text += " and the talk ends there"
    return text


def roll_chance(roll, player):
    """The character's chance at a roll a script makes, in percent, or None
    when the modifier or the character's value is not known. A skill passes
    when a roll of 1-100 is not above skill + modifier, a stat when a roll of
    1-10 is not above stat + modifier."""
    if roll.get("mod") is None or not player:
        return None
    if roll["kind"] == "skill":
        level = (player.get("skills") or {}).get(roll["name"].replace(" ", "_"))
        return None if level is None else max(0, min(100, level + roll["mod"]))
    level = (player.get("special") or {}).get(STAT_KEYS.get(roll["name"], ""))
    return None if level is None else max(0, min(10, level + roll["mod"])) * 10


def item_text(roll, player=None):
    """A line whose answer depends on an item in the bag: which item, whether
    the character carries it now, and what follows either way."""
    carried = None
    if player is not None and roll.get("pid") is not None:
        carried = any(item.get("pid") == roll["pid"] for item in player.get("inventory", []))
    text = "DECIDED BY WHAT YOU CARRY: %s%s" % (roll["name"], "" if carried is None else " - YOU HAVE IT" if carried else " - you do NOT have it now")

    def branch(side):
        parts = []
        if side.get("says"):
            parts.append(answer_text(side))
        if side.get("effects"):
            parts.append("may: " + ", ".join(side["effects"][:4]))
        return "; ".join(parts) or "what follows is not known"

    return "%s. With it - %s. Without it - %s" % (text, branch(roll.get("pass") or {}), branch(roll.get("fail") or {}))


def roll_text(roll, player=None):
    if roll.get("kind") == "item":
        return item_text(roll, player)
    what = "%s%s" % (roll["name"].capitalize() if roll["kind"] == "skill" else roll["name"], " skill" if roll["kind"] == "skill" else "")
    how = "" if not roll.get("mod") else " at %+d" % roll["mod"]
    if roll.get("mod") is None:
        how = " (modifier not known)"
    chance = roll_chance(roll, player)
    text = "DECIDED BY A HIDDEN ROLL of your %s%s%s" % (what, how, ": %d%% chance now" % chance if chance is not None else "")

    def branch(side):
        parts = []
        if side.get("says"):
            parts.append(answer_text(side))
        if side.get("effects"):
            parts.append("may: " + ", ".join(side["effects"][:4]))
        return "; ".join(parts) or "what follows is not known"

    return "%s. If it passes - %s. If it fails - %s" % (text, branch(roll.get("pass") or {}), branch(roll.get("fail") or {}))


class DialogMemory:
    """What each dialog line did when it was picked before."""

    def __init__(self, path):
        self.path = path
        self.data = _load(path, {})

    def save(self):
        _save(self.path, self.data)

    @staticmethod
    def _key(dialog, option):
        return "%s|%s|%s|%s" % (os.path.basename(dialog.get("script", "")).lower(), dialog.get("reply_msg"), option.get("msg"), option.get("text", "")[:40])

    def annotate(self, dialog, knowledge=None, player=None, quests=None):
        for option in dialog.get("options", []):
            notes = []
            if knowledge is not None:
                static = knowledge.option_effects(dialog.get("script", ""), option.get("leads_to"), player)
                if static:
                    notes.append("script: " + static)
                # A line that lies on a way to finish an open task.
                way = knowledge.on_the_way(dialog.get("script", ""), option.get("leads_to"), quests)
                if way:
                    notes.insert(0, way)
            seen = self.data.get(self._key(dialog, option))
            if seen:
                notes.append(self.seen_text(seen, rolled=bool(static_roll(notes))))
            if notes:
                option["known"] = " | ".join(notes)
        if knowledge is not None:
            held = knowledge.withheld(dialog.get("script", ""), dialog, player, quests)
            if held:
                dialog["withheld"] = held

    @staticmethod
    def seen_text(seen, rolled=False):
        """What picking this line brought before. A line that was answered in
        more than one way is shown with every answer and how often it came:
        its outcome is not fixed. Nor is the outcome of a line the script
        decides by a roll, however alike its answers were so far: two
        failures in a row are two rolls that did not come up, and read as
        'this line fails' they send the models to a line with worse odds."""
        answers = dict(seen.get("answers") or {})
        other = [effect for effect in seen["effects"] if not effect.startswith("they answered")]
        if rolled and not answers:
            last = next((effect[len("they answered: "):] for effect in seen["effects"] if effect.startswith("they answered: ")), None)
            if last:
                answers[last] = seen["count"]
        if len(answers) > 1 or (rolled and answers):
            told = "; ".join("%dx they answered: %s" % (count, reply) for reply, count in sorted(answers.items(), key=lambda pair: -pair[1])[:4])
            head = "each time a new roll, which says nothing about the next one" if rolled else "NOT always with the same outcome"
            return "picked %dx before, %s: %s%s" % (seen["count"], head, told, "; also: " + "; ".join(other[:4]) if other else "")
        return "picked %dx before, result: %s" % (seen["count"], "; ".join(seen["effects"][:5]) or "nothing visible")

    def record(self, dialog, option, effects, reply):
        entry = self.data.setdefault(self._key(dialog, option), {"count": 0, "effects": [], "text": option.get("text", "")[:120]})
        entry["count"] += 1
        merged = list(entry["effects"])
        for effect in effects:
            # The roll behind a line is told every time it is made; what is
            # kept is what the line brought.
            if effect not in merged and not effect.startswith(("screen changed", "HIDDEN ROLL")):
                merged.append(effect)
        if reply:
            # Every answer this line ever got, with how often: a line decided
            # by a roll is answered now one way, now the other.
            answers = entry.setdefault("answers", {})
            for old in merged:
                if old.startswith("they answered: ") and not answers:
                    answers[old[len("they answered: "):]] = max(1, entry["count"] - 1)
            answers[reply[:120]] = answers.get(reply[:120], 0) + 1
            merged = [effect for effect in merged if not effect.startswith("they answered")]
            merged.append("they answered: " + reply[:120])
        entry["effects"] = merged[:8]


class Journal:
    """Everything that happened in one run."""

    def __init__(self, run_dir):
        self.run_dir = run_dir
        os.makedirs(run_dir, exist_ok=True)
        self.jsonl = open(os.path.join(run_dir, "journal.jsonl"), "a", buffering=1)
        self.text = open(os.path.join(run_dir, "decisions.log"), "a", buffering=1)

    def record(self, entry):
        entry = dict(entry)
        entry["wall_time"] = time.strftime("%Y-%m-%d %H:%M:%S")
        self.jsonl.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def say(self, line):
        self.text.write(line + "\n")

    def close(self):
        self.jsonl.close()
        self.text.close()
