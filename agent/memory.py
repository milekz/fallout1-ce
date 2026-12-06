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


class World:
    """Maps seen so far: their rooms, doors, exits and who lives there."""

    def __init__(self, path):
        self.path = path
        self.data = _load(path, {"maps": {}})

    def save(self):
        _save(self.path, self.data)

    def _level(self, map_file, level):
        entry = self.data["maps"].setdefault(map_file, {"name": "", "town": "", "levels": {}})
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
        entry = self.data["maps"].setdefault(game_map["file"], {"name": "", "town": "", "levels": {}})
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
            elif obj["kind"] in ("stairs", "ladder_up", "ladder_down", "elevator"):
                exits.append({"to": obj.get("leads_to", obj["kind"]), "area": self.alias(game_map["file"], game_map["level"], obj.get("area")) if obj.get("area") else "?", "tile": obj["tile"], "via": obj["name"]})
        level["exits"] = exits
        level["doors"] = doors
        people = set(level.get("people", []))
        for critter in obs.get("critters", []):
            if not critter.get("dead") and critter.get("can_talk"):
                people.add(critter["name"])
        level["people"] = sorted(people)[:40]

    def note_visit(self, obs):
        if obs.get("in_game"):
            self._level(obs["map"]["file"], obs["map"]["level"])["visits"] += 1

    def render(self, current_file=None, limit=14):
        lines = []
        names = sorted(self.data["maps"], key=lambda name: (name != current_file, name))
        for map_file in names[:limit]:
            entry = self.data["maps"][map_file]
            for level_name in sorted(entry["levels"]):
                level = entry["levels"][level_name]
                text = "%s \"%s\"%s level %s: %d areas" % (map_file, entry.get("name", ""), " [%s]" % entry["town"] if entry.get("town") else "", level_name, len(level["areas"]))
                targets = sorted(set(exit_info["to"] for exit_info in level.get("exits", [])))
                if targets:
                    text += "; leads to: " + ", ".join(targets)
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


class Knowledge:
    """Offline knowledge built by knowledge_build.py from the game's scripts."""

    def __init__(self, path, maps_path=None):
        self.dialogs = _load(path, {})
        self.maps = _load(maps_path, {}) if maps_path else {}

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

    def option_effects(self, script, proc):
        """What the script behind a dialog option may do, as one line."""
        if not proc:
            return None
        base = os.path.splitext(os.path.basename(script.replace("\\", "/")))[0].lower()
        entry = self.dialogs.get(base, {}).get(proc.lower())
        if not entry:
            return None
        parts = []
        if entry.get("effects"):
            parts.append("may: " + ", ".join(entry["effects"][:6]))
        if entry.get("says"):
            parts.append("they answer: \"%s\"" % entry["says"][:110])
        return "; ".join(parts) or None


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

    def annotate(self, dialog, knowledge=None):
        for option in dialog.get("options", []):
            notes = []
            if knowledge is not None:
                static = knowledge.option_effects(dialog.get("script", ""), option.get("leads_to"))
                if static:
                    notes.append("script: " + static)
            seen = self.data.get(self._key(dialog, option))
            if seen:
                notes.append("picked %dx before, result: %s" % (seen["count"], "; ".join(seen["effects"][:5]) or "nothing visible"))
            if notes:
                option["known"] = " | ".join(notes)

    def record(self, dialog, option, effects, reply):
        entry = self.data.setdefault(self._key(dialog, option), {"count": 0, "effects": [], "text": option.get("text", "")[:120]})
        entry["count"] += 1
        merged = list(entry["effects"])
        for effect in effects:
            if effect not in merged and not effect.startswith("screen changed"):
                merged.append(effect)
        if reply:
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
