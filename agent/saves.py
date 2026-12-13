"""Saved games, kept the way a person keeps them: a few slots used in turn,
written at moments worth coming back to, not after every action.

Code saves at milestones (a place seen for the first time, a quest done, a
new level), before something that may go badly (a doubtful fight, a theft)
and, failing all that, every now and then. The pilot may still ask for a save,
but not right after one was made. Loading takes the newest save or, when that
one leads straight back into trouble, an older one.

After a save has been loaded the way is being walked a second time, and what
lies behind was lost once already: from then on every place this line of play
has no save in is saved on arrival, soon after the load. Otherwise a death
beyond a hard passage (a guard passed on a lucky roll) throws the character
back in front of it again and again.
"""

import time

# How the reason of a save made for a place begins (see play.py).
PLACE_MARKS = ("first time at ", "back at ")

DEFAULTS = {
    "slots": [7, 8, 9],          # slots of the game used in turn, counted from 0 (the game shows them as 8, 9, 10)
    "min_gap_steps": 30,         # a milestone is saved only when the last save is at least this old
    "risky_gap_steps": 10,       # the same, for a save before a doubtful fight or a theft, and for a new place after a loaded save
    "every_steps": 80,           # with no other reason, save after this many decisions
    "model_min_gap_steps": 20,   # the pilot's own save_game is not repeated more often than this
    "fight_below": 0.8,          # a fight is doubtful when the chance of winning is below this
    "min_hp_share": 0.4,         # no milestone save while hurt worse than this
}


class Saves:
    def __init__(self, cfg, state, bridge, log, record):
        settings = dict(DEFAULTS)
        given = cfg.get("saves")
        if isinstance(given, dict):
            settings.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
        elif cfg.get("save_slot") is not None:
            # Older configuration: one slot, overwritten.
            settings["slots"] = [cfg["save_slot"]]
        slots = []
        for slot in settings["slots"] if isinstance(settings["slots"], list) else [settings["slots"]]:
            if isinstance(slot, int) and 0 <= slot <= 9 and slot not in slots:
                slots.append(slot)
        self.slots = slots or [9]
        self.settings = settings
        self.state = state
        self.bridge = bridge
        self.log = log
        self.record = record
        self.after_load = None  # called with the save's entry when a game has been loaded

        # A run made before the slots were used in turn kept one save and
        # only noted that it exists.
        if state.get("saved") and not state.get("saves"):
            state["saves"] = [{"slot": int(cfg.get("save_slot", 9)), "step": state.get("step", 0), "where": "?", "why": "end of an earlier run"}]
        state.setdefault("saves", [])

    # ----- what there is

    def newest(self):
        return self.state["saves"][0] if self.state["saves"] else None

    def since(self):
        """Decisions made since the game last stood where a save stands: since
        the last save was written or one was loaded, whichever is later (a
        huge number when there is no save). A save written in a line of play
        that was given up afterwards (an older one was loaded) says nothing
        about how much there is to lose now."""
        newest = self.newest()
        if not newest:
            return 10 ** 6
        return self.state["step"] - max(newest["step"], int(self.state.get("loaded_step", -1)))

    def replaying(self):
        """Whether a save was loaded and none written since: the way is being
        walked again."""
        newest = self.newest()
        return newest is not None and int(self.state.get("loaded_step", -1)) >= newest["step"]

    def next_slot(self):
        """A slot of ours that holds nothing yet, else the one with the oldest save."""
        used = [entry["slot"] for entry in self.state["saves"]]
        for slot in self.slots:
            if slot not in used:
                return slot
        for entry in reversed(self.state["saves"]):
            if entry["slot"] in self.slots:
                return entry["slot"]
        return self.slots[0]

    def describe(self):
        """One line for the models: what can be loaded."""
        saves = self.state["saves"]
        if not saves:
            return None
        parts = []
        for index, entry in enumerate(saves):
            age = self.state["step"] - entry["step"]
            parts.append("%s: %d action(s) ago at %s (%s)%s" % ("latest" if index == 0 else "back=%d" % index, age, entry.get("where", "?"), entry.get("why", "?"),
                                                        " - GIVEN UP: made further on, before an older save was loaded over it; do not load it" if entry.get("given_up") else ""))
        return "; ".join(parts)

    # ----- saving

    @staticmethod
    def _place(obs):
        if obs and obs.get("in_game"):
            hour = int(obs["time"].get("hour", 0))
            return "%s, %s %02d:%02d" % (obs["map"].get("name") or obs["map"].get("file", "?"), obs["time"].get("date", ""), hour // 100, hour % 100)
        return "?"

    @staticmethod
    def on_count(obs):
        """Why no save is made while the game counts a place down, or None
        when no count runs. A save made then carries the count: loaded, it
        has no more seconds on it than when it was made, and it would be the
        one every later load and every resume begins from. The save made
        before the count stays the one to come back to."""
        count = (obs or {}).get("countdown") or {}
        if not isinstance(count.get("seconds_left"), int):
            return None
        return ("NOT SAVED: the game is counting %s down (%d seconds left), and a save made now would carry that running count; "
                "the save made before it stays the one to load. Walk out first" % (count.get("place") or "this place", count["seconds_left"]))

    def write(self, why, obs=None):
        """Saves into the next slot. Returns (ok, text)."""
        if obs is None:
            obs = self.bridge.observe(map=False)
        on_count = self.on_count(obs)
        if on_count:
            return False, on_count
        slot = self.next_slot()
        answer = self.bridge.call("save", slot=slot)
        if not answer.get("ok"):
            return False, "could not save: %s" % answer.get("error", "?")
        entry = {"slot": slot, "step": self.state["step"], "where": self._place(obs), "why": why, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        saves = [old for old in self.state["saves"] if old["slot"] != slot]
        self.state["saves"] = ([entry] + saves)[:max(len(self.slots), 1)]
        self.state["saved"] = True
        self.log("GAME SAVED (slot %d): %s" % (slot + 1, why))
        self.record({"type": "save", "step": self.state["step"], "slot": slot, "why": why, "where": entry["where"]})
        return True, "game saved (%s)" % why

    @staticmethod
    def _on_map(obs):
        return bool(obs.get("in_game") and obs["mode"] == "map" and not obs["combat"].get("active"))

    def calm(self, obs):
        """A state worth coming back to: on the map, no fight, nobody hostile
        in sight, not badly hurt."""
        if not self._on_map(obs):
            return False
        if any(critter.get("hostile") and not critter.get("dead") for critter in obs.get("critters", [])):
            return False
        player = obs["player"]
        return player["hp"] >= player["max_hp"] * float(self.settings["min_hp_share"])

    def auto(self, obs, milestones):
        """Called on every look at the map. Saves when a milestone was just
        passed and the last save is old enough, or when it is very old.
        Returns the reason when a save was made."""
        if not self.calm(obs):
            return None
        gap = self.since()
        why = None
        # A place reached while walking the way again is saved sooner.
        checkpoint = bool(milestones) and milestones[0].startswith(PLACE_MARKS) and self.replaying()
        if milestones and gap >= int(self.settings["risky_gap_steps" if checkpoint else "min_gap_steps"]):
            why = milestones[0]
        elif gap >= int(self.settings["every_steps"]) and self.newest() is not None:
            why = "%d actions since the last save" % gap
        if why is None:
            return None
        return why if self.write(why, obs)[0] else None

    def before_risk(self, why, obs):
        """A save before something that may go badly, unless one was made a
        moment ago."""
        if self.since() < int(self.settings["risky_gap_steps"]) or not self._on_map(obs):
            return False
        return self.write(why, obs)[0]

    def doubtful(self, win):
        return win < float(self.settings["fight_below"])

    def by_model(self, obs):
        """The pilot's own save_game. Returns (ok, text)."""
        on_count = self.on_count(obs)
        if on_count:
            return False, on_count
        gap = self.since()
        newest = self.newest()
        if newest is not None and gap < int(self.settings["model_min_gap_steps"]):
            return True, ("NOT NEEDED: %s %d action(s) ago. Code looks after saving: at new places, before doubtful fights "
                          "and thefts, and every now and then. Go on with the plan." % (
                              "a saved game was loaded" if self.replaying() else "the game was saved (%s)" % newest.get("why", "?"), gap))
        return self.write("the pilot asked for it", obs)

    # ----- loading

    def load(self, back=0):
        """Loads the newest save, or the one `back` saves before it.
        Returns (ok, text)."""
        saves = self.state["saves"]
        if not saves:
            return False, "FAILED: there is no saved game yet"
        try:
            back = max(0, min(len(saves) - 1, int(back or 0)))
        except (TypeError, ValueError):
            back = 0
        entry = saves[back]
        answer = self.bridge.call("load", slot=entry["slot"])
        if not answer.get("ok"):
            return False, "FAILED: could not load: %s" % answer.get("error", "?")
        self.state["loaded_step"] = self.state["step"]
        asked = back
        if back > 0:
            # The saves made after this one belong to a line of play that is
            # given up by loading it. The loaded one is the latest from now
            # on (the next load without a number must not land in the
            # given-up line), the older ones follow, and the given-up ones go
            # last: their slots are the first to be written over.
            given_up = saves[:back]
            for old in given_up:
                old["given_up"] = True
            self.state["saves"] = [entry] + saves[back + 1:] + given_up
            saves = self.state["saves"]
            back = 0
        self.log("GAME LOADED (slot %d): the save of step %d, %s" % (entry["slot"] + 1, entry["step"], entry.get("where", "?")))
        self.record({"type": "load", "step": self.state["step"], "slot": entry["slot"], "back": asked, "saved_at_step": entry["step"]})
        if self.after_load is not None:
            self.after_load(entry)
        older = len([old for old in saves[1:] if not old.get("given_up")])
        hint = " If this one leads straight back into the same trouble, load_game with back=%d takes an older save." % (back + 1) if older > 0 else ""
        return True, "loaded the save made %d action(s) ago at %s.%s" % (self.state["step"] - entry["step"], entry.get("where", "?"), hint)
