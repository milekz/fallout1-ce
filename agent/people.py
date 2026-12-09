"""Who is on the character's side and who is not: two lists kept by code for
the whole game, because the models remember nothing between calls.

ENEMIES are people (not animals) of a place who attacked the character or a
companion and were left alive: the character died, ran, or left the map. In
this game that does not pass with time: they attack on sight on every later
visit. The list tells both models to keep out of their map, and the way in is
refused once.

FRIENDS are the companions and the people a conversation brought something
from: a task, a reward, experience, a gift, healing. They are the ones to go
back to, and never to attack or rob.

Both lists belong to the saved game: when an older save is loaded, what
happened after it is forgotten here too.
"""

import os
import re

DEFAULTS = {
    "enabled": True,
    "warn_again_after": 12,   # the way to an enemy's map is refused once; the same order within this many decisions goes through
    "on_sight_within": 3,     # attacked this soon after arriving on a map, unprovoked: they attack on sight whatever the character does
    "after_talk_within": 3,   # a fight this soon after a talk with the attacker was made by the talk: taken back with a loaded save, every time
    "friends_shown": 14,
    "enemies_shown": 10,
}

# Maps of random encounters in the wilderness: whoever attacks there is gone
# for good once the character has left, so nobody there is kept as an enemy.
NOWHERE = re.compile(r"^((DESERT|MOUNTN|COAST|CITY)\d+|COLATRUK|FSAUSER|TARDIS|TALKCOW|USEDCAR)$")

# Effects of a line said in a conversation that make the other side a friend.
GAINS = (("NEW QUEST", "gave you a task"), ("QUEST DONE", "rewarded a finished task"), ("XP +", "experience"), ("gained ", "a gift"))


def _base(map_file):
    return os.path.splitext(str(map_file))[0].upper()


def _on_a_map(obs):
    return bool(obs and obs.get("in_game") and obs.get("map") and obs.get("mode") in ("map", "combat"))


def _place(obs):
    """What is needed to name where the character is."""
    game_map = obs["map"]
    base = _base(game_map.get("file", "?"))
    name = game_map.get("name") or base
    return {"place": "%s/%s" % (base, game_map.get("level", 0)), "map": base, "map_index": game_map.get("index"),
            "where": "%s (%s)" % (name, base) if base.lower() != name.lower() else name, "town": game_map.get("town")}


class People:
    def __init__(self, cfg, state, log, record):
        settings = dict(DEFAULTS)
        given = cfg.get("people")
        if isinstance(given, dict):
            settings.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
        self.settings = settings
        self.on = bool(settings["enabled"])
        self.state = state
        self.log = log
        self.record = record
        book = state.setdefault("people", {})
        book.setdefault("friends", [])
        book.setdefault("enemies", [])
        book.setdefault("warned", {})   # map -> decision at which the way in was last refused
        book.setdefault("dropped", [])  # [place, name] of enemies taken back by loading an older save
        self.arrival = None             # (place, decision) of the latest arrival on a map
        self.arrival_before = None      # and of the one before
        self.attackers = set()          # names of those who attacked the character or a companion in the fight going on
        self.snap = None                # the people seen at the latest look at a map
        self.snap_before = None         # and at the look before it

    @property
    def friends(self):
        return self.state["people"]["friends"]

    @property
    def enemies(self):
        return self.state["people"]["enemies"]

    # ----- what is seen and heard

    @staticmethod
    def _snapshot(obs):
        snap = _place(obs)
        groups = {}
        for critter in obs.get("critters", []):
            if critter.get("can_talk") and not critter.get("dead") and not critter.get("party_member"):
                key = (critter["name"], critter.get("team"))
                groups[key] = groups.get(key, 0) + 1
        snap["groups"] = groups
        snap["companions"] = set(critter["name"] for critter in obs.get("critters", []) if critter.get("party_member") and not critter.get("dead"))
        return snap

    def observe(self, before, obs, effects, events):
        """Called once for every look at the game, with what the last action
        changed and what the game reported about attacks."""
        if not self.on:
            return
        with_you = set(entry["name"] for entry in self.friends if entry.get("kind") == "companion")
        for snap in (self.snap, self.snap_before):
            if snap:
                with_you |= snap["companions"]
        for event in events or []:
            if event.get("type") != "attack" or event.get("attacker_is_you") or not event.get("attacker"):
                continue
            if event.get("defender_is_you") or event.get("defender") in with_you:
                if event["attacker"] not in with_you:
                    self.attackers.add(event["attacker"])
        # Who was spoken with last, and when: a fight that follows a talk at
        # once was made by the talk (see `fight_over`).
        if obs and obs.get("mode") == "dialog" and (obs.get("dialog") or {}).get("npc"):
            self.state["people"]["last_talk"] = [obs["dialog"]["npc"], self.state["step"]]
        self._friends_from(before, obs, effects)
        if _on_a_map(obs):
            self.snap_before, self.snap = self.snap, self._snapshot(obs)
            if self.arrival is None or self.arrival[0] != self.snap["place"]:
                self.arrival_before, self.arrival = self.arrival, (self.snap["place"], self.state["step"])
            if obs["mode"] == "map" and not obs["combat"].get("active"):
                self._strike_off_the_dead(obs)

    # ----- enemies

    def fight_over(self, obs, died=False, fled=False, asked=False):
        """A fight has ended. Those who attacked and are still there to do it
        again are enemies from now on: when the character died, when it ran,
        when it left their map. A fight that ended in peace on the spot, or
        with all of them dead, leaves nobody on the list.

        An enemy made by something the character did is taken back when a
        save from before it is loaded. One that attacked unprovoked, right
        after the character arrived, attacks on sight in any case and stays;
        so does one that turns up again after having been taken back.

        Not so a fight that follows a talk with the attacker at once: the
        talk made it, however often it has happened. Such a person (a guard
        who stops everybody and whose lines are rolls of a skill) does not
        attack on sight after a loaded save; he asks again. He and those who
        fight at his side are taken back with the save like anybody else."""
        attackers, self.attackers = self.attackers, set()
        if not self.on or not attackers:
            return
        # Where it happened, and whether the character is still there.
        if _on_a_map(obs) and self.snap is not None and self.snap_before is not None and self.snap_before["place"] != self.snap["place"]:
            then, left = self.snap_before, True   # this look is at another map: the fight was on the one before
        else:
            then = self.snap                      # the same map, or no map at all (the death screen, a menu)
            here = _place(obs)["place"] if (obs and obs.get("in_game") and obs.get("map")) else None
            left = then is not None and here is not None and here != then["place"]
        if then is None or not then.get("town") or NOWHERE.match(then["map"]):
            return
        if not (died or left or fled):
            return
        arrived = next((pair[1] for pair in (self.arrival, self.arrival_before) if pair and pair[0] == then["place"]), None)
        on_sight = not asked and arrived is not None and self.state["step"] - arrived <= int(self.settings["on_sight_within"])
        talk = self.state["people"].get("last_talk") or [None, -99]
        talked = talk[0] if self.state["step"] - talk[1] <= int(self.settings["after_talk_within"]) and talk[0] in attackers else None
        talk_teams = set(team for (name, team) in then["groups"] if name == talked) if talked else set()
        for (name, team), count in sorted(then["groups"].items(), key=lambda item: str(item[0])):
            if name not in attackers:
                continue
            by_talk = talked is not None and (name == talked or team in talk_teams)
            entry = next((entry for entry in self.enemies if entry["place"] == then["place"] and entry["name"] == name and entry.get("team") == team), None)
            again = [then["place"], name] in self.state["people"]["dropped"]
            if entry is not None:
                entry["count"] = count
                entry["sticky"] = bool(entry.get("sticky") or (on_sight and not by_talk))
                continue
            entry = dict((key, then[key]) for key in ("place", "map", "map_index", "where", "town"))
            how = "attacked you after your talk with %s went wrong" % talked if by_talk else "attacked you on sight" if on_sight else "attacked you"
            entry.update({"name": name, "team": team, "count": count, "step": self.state["step"], "sticky": bool((on_sight or again) and not by_talk),
                          "how": how + (" and killed you" if died else ", you ran" if fled or left else "")})
            self.enemies.append(entry)
            del self.enemies[:-40]
            # Whoever fights the character is no friend any more.
            for friend in [friend for friend in self.friends if friend["name"] == name and friend.get("map") == then["map"] and friend.get("kind") != "companion"]:
                self.friends.remove(friend)
            self.log("ENEMY: %s%s (%s) - %s" % (name, " x%d" % count if count > 1 else "", then["where"],
                                               "after a talk that went wrong: taken back when a save from before it is loaded" if by_talk else "attacks on sight from now on"))
            self.record({"type": "enemy", "step": self.state["step"], "name": name, "team": team, "count": count, "place": then["place"], "where": then["where"]})

    def _strike_off_the_dead(self, obs):
        """Enemies of this map of whom nobody is left alive are forgotten."""
        here = _place(obs)["place"]
        for entry in [entry for entry in self.enemies if entry["place"] == here]:
            alive = sum(1 for critter in obs.get("critters", [])
                        if critter["name"] == entry["name"] and critter.get("team") == entry.get("team") and not critter.get("dead"))
            if alive:
                entry["count"] = alive
            else:
                self.enemies.remove(entry)
                self.log("ENEMY BEATEN: %s (%s) - none of them is alive, crossed off the list" % (entry["name"], entry["where"]))
                self.record({"type": "enemy_gone", "step": self.state["step"], "name": entry["name"], "place": here})

    def enemies_here(self, obs):
        if not self.on or not _on_a_map(obs):
            return []
        here = _place(obs)["place"]
        return [entry for entry in self.enemies if entry["place"] == here]

    def enemies_at(self, map_index):
        """Enemies on the map with that number (as the ways out name it)."""
        return [entry for entry in self.enemies if self.on and map_index is not None and entry.get("map_index") == map_index]

    def way_in(self, map_index=None, map_base=None):
        """Why the way to that map is not taken, or None. It is said once;
        the same order given again soon after is carried out."""
        if not self.on:
            return None
        there = [entry for entry in self.enemies
                 if (map_index is not None and entry.get("map_index") == map_index) or (map_base is not None and entry.get("map") == _base(map_base))]
        if not there:
            return None
        warned = self.state["people"]["warned"]
        if self.state["step"] - warned.get(there[0]["map"], -10 ** 6) <= int(self.settings["warn_again_after"]):
            return None
        warned[there[0]["map"]] = self.state["step"]
        who = ", ".join("%s%s" % (entry["name"], " x%d" % entry["count"] if entry.get("count", 1) > 1 else "") for entry in there)
        return ("NOT DONE (code): that way leads to %s, where %s attack you on sight (since decision %d). Nothing was forgiven with time: walking in is "
                "how the character dies. Go somewhere else. Only if what the plan needs can be reached no other way and you accept the risk, give the "
                "same order again." % (there[0]["where"], who, min(entry["step"] for entry in there)))

    # ----- friends

    def befriend(self, name, obs, why, kind="helper"):
        if not self.on or not name or not obs.get("in_game") or not obs.get("map"):
            return
        spot = _place(obs)
        if any(entry["name"] == name and entry["map"] == spot["map"] for entry in self.enemies):
            return
        entry = next((entry for entry in self.friends if entry["name"] == name and (kind == "companion" or entry.get("map") == spot["map"])), None)
        if entry is None:
            entry = dict((key, spot[key]) for key in ("place", "map", "where", "town"))
            entry.update({"name": name, "kind": kind, "step": self.state["step"], "why": []})
            self.friends.append(entry)
            del self.friends[:-60]
            self.log("FRIEND: %s (%s) - %s" % (name, spot["where"], why))
            self.record({"type": "friend", "step": self.state["step"], "name": name, "kind": kind, "place": spot["place"], "where": spot["where"], "why": why})
        if kind == "companion":
            entry["kind"] = "companion"
        elif why not in [reason[0] for reason in entry["why"]]:
            entry["why"] = (entry["why"] + [[why, self.state["step"]]])[-4:]

    def _friends_from(self, before, obs, effects):
        # A line said to somebody, and what came of it.
        if before and before.get("in_game") and before.get("mode") == "dialog" and before.get("dialog") and before.get("map"):
            name = before["dialog"].get("npc")
            paid = any(effect.startswith("lost ") for effect in effects)
            for effect in effects:
                for mark, what in GAINS:
                    if not effect.startswith(mark) or (mark == "gained " and paid):
                        continue
                    detail = effect.split(" (")[0] if mark == "XP +" else effect[len(mark):].lstrip(": ").strip()
                    self.befriend(name, before, ("%s: %s" % (what, detail))[:110])
            for effect in effects:
                if effect.startswith("HP ") and " -> " in effect:
                    try:
                        low, high = [int(part) for part in effect[3:].split(" -> ")]
                    except ValueError:
                        continue
                    if high > low:
                        self.befriend(name, before, "healed you (%d hit points)" % (high - low))
        # Whoever travels with the character, and what became of them.
        if not _on_a_map(obs):
            return
        where = _place(obs)["where"]
        alive = set(critter["name"] for critter in obs.get("critters", []) if critter.get("party_member") and not critter.get("dead"))
        lying = set(critter["name"] for critter in obs.get("critters", []) if critter.get("dead"))
        standing = set(critter["name"] for critter in obs.get("critters", []) if not critter.get("dead"))
        for name in sorted(alive):
            self.befriend(name, obs, "travels with you", kind="companion")
        for entry in self.friends:
            if entry.get("kind") == "companion":
                if entry["name"] in alive:
                    entry["status"] = "with you"
                    entry["seen"] = [where, self.state["step"]]
                elif entry["name"] in lying and entry["name"] not in standing:
                    if entry.get("status") != "dead":
                        self.log("FRIEND IS DEAD: %s (%s)" % (entry["name"], where))
                        self.record({"type": "friend_dead", "step": self.state["step"], "name": entry["name"], "where": where})
                        entry["seen"] = [where, self.state["step"]]
                    entry["status"] = "dead"
                elif entry.get("status", "with you") == "with you":
                    entry["status"] = "not with you"
            elif entry.get("map") == _base(obs["map"].get("file", "")) and entry["name"] in lying and entry["name"] not in standing:
                entry["status"] = "dead"

    # ----- the saved game

    def forget_after(self, step):
        """An older save was loaded: what happened after it did not happen."""
        book = self.state["people"]
        for kind, word in (("friends", "friends"), ("enemies", "enemies")):
            gone = [entry for entry in book[kind] if entry["step"] > step and not entry.get("sticky")]
            for entry in gone:
                book[kind].remove(entry)
                if kind == "enemies":
                    book["dropped"] = (book["dropped"] + [[entry["place"], entry["name"]]])[-40:]
            if gone:
                self.log("LIST OF PEOPLE: the save of step %d was loaded - crossing off %s: %s" % (step, word, ", ".join(entry["name"] for entry in gone)))
        for entry in book["friends"]:
            entry["why"] = [reason for reason in entry.get("why", []) if reason[1] <= step]
            # What was seen of a companion after the save is not known any more.
            if entry.get("seen") and entry["seen"][1] > step:
                entry.pop("seen", None)
                entry["status"] = "with you"
        book["warned"] = {}
        self.attackers = set()
        self.snap = self.snap_before = None
        self.arrival = self.arrival_before = None

    # ----- what the models are shown

    def text(self, obs):
        if not self.on or (not self.friends and not self.enemies):
            return None
        spot = _place(obs) if obs.get("in_game") and obs.get("map") else {"place": None, "town": None}
        step = self.state["step"]
        lines = ["PEOPLE (kept by code for this whole game; you have no other memory of them)"]
        enemies = sorted(self.enemies, key=lambda entry: (entry["place"] != spot["place"], entry.get("town") != spot["town"], -entry["step"]))
        enemies = enemies[:int(self.settings["enemies_shown"])]
        if enemies:
            lines.append("ENEMIES - they attack on sight, and nothing is forgiven with time. KEEP OUT of their map until you can clearly beat them:")
            for entry in enemies:
                lines.append("  - %s%s at %s, level %s: %s (%d decision(s) ago)%s" % (
                    entry["name"], " x%d" % entry["count"] if entry.get("count", 1) > 1 else "", entry["where"], entry["place"].rsplit("/", 1)[-1],
                    entry.get("how", "attacked you"), step - entry["step"], " <== THIS MAP" if entry["place"] == spot["place"] else ""))
            if spot["place"] is not None and any(entry["place"] == spot["place"] for entry in enemies) and obs.get("mode") == "map":
                lines.append("  !!! YOU ARE ON THEIR MAP. Do nothing else here: leave by the nearest EXIT that lies away from them, before they see you.")
        friends = sorted(self.friends, key=lambda entry: (entry.get("status") == "dead", entry.get("kind") != "companion", entry.get("town") != spot["town"], -entry["step"]))
        friends = friends[:int(self.settings["friends_shown"])]
        if friends:
            lines.append("FRIENDS - on your side. Never attack or rob them; go back to them to report a task, for help, for more work:")
            for entry in friends:
                if entry.get("kind") == "companion":
                    status = entry.get("status", "with you")
                    seen = entry.get("seen")
                    extra = " (last seen at %s, %d decision(s) ago)" % (seen[0], step - seen[1]) if seen and status != "with you" else ""
                    lines.append("  - %s, companion: %s%s" % (entry["name"], status if status == "with you" else status.upper(), extra))
                else:
                    lines.append("  - %s at %s%s: %s" % (entry["name"], entry["where"], " (DEAD)" if entry.get("status") == "dead" else "", "; ".join(reason[0] for reason in entry["why"]) or "spoke for you"))
        return "\n".join(lines) if len(lines) > 1 else None
