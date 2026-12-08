"""The team's course, kept by code between the strategist's answers.

The strategist is asked at two decisions out of three and writes its plan
anew every time, and it remembers nothing between the calls. In a finished
game that showed: the town it sent the character to changed about every ten
decisions, a good third of those changes gave up a stop before it was reached,
and the character walked between the same three towns until the water of
Vault 13 ran out, knowing all the while where the Water Chip was.

So the course is not part of the plan any more. It is a small record of its
own that only changes by rules:

  the main task and the place where it is done;
  the next stop (a town) and what it is for;
  the stops after that, for the record.

The strategist confirms or changes it in the "route" part of its answer:

  moving on from a stop that was reached wants a word on what came of it;
  giving up a stop that was not reached is a change of mind: it wants a
    reason, and it is taken only when it is still asked for some decisions
    later (or when the pilot has been refused the trip in the meantime);
  going back to a town the character has just been to more than once is
    treated the same way, with the list of what those visits brought;
  leaving the place of the main task with the task undone is put to the
    stronger model first, once for every stay there;
  a stop that leaves no days for the main task is refused, as long as the
    main task still fits when it is gone for directly.

travel_to goes to the next stop and nowhere else. Code also keeps the list
of stops made (what the character came for, what it brought) and counts the
days: the walk by the route to the place of the main task and on to Vault 13,
against the water left.

Nothing here can end a game: every refusal gives way when it is insisted on.
"""

import re

DEFAULTS = {
    "enabled": True,
    "confirm_after": 2,       # a stop not reached is given up only when that is still asked for this many decisions later
    "give_way_after": 3,      # the pilot refused the same trip this often: the route follows, whatever the strategist wrote
    "second_opinion": True,   # leaving the place of the main task with the task undone: the stronger model is asked first
    "opinion_holds": 15,      # when it says "stay", its advice gets this many decisions before leaving is on the table again
    "spare_days": 2,          # a stop is refused when it leaves fewer days than this beyond the walk the main task needs
    "revisit_window": 6,      # going back to a town that was a stop this recently (so many stops back) ...
    "revisit_count": 2,       # ... this often is asked about before it is taken
    "stops_shown": 8,
    "stops_kept": 60,
    "changes_kept": 60,
}

HOME = "Vault 13"

# The towns of the world map as the game names them, and what else the models call them.
PLACES = (
    ("Vault 13", ("vault 13", "vault13", "v13ent")),
    ("Vault 15", ("vault 15", "vaultbur", "vaultent")),
    ("Shady Sands", ("shady sands", "shadyw", "shadye", "shady")),
    ("Junktown", ("junktown", "junkent", "junkkill", "junkcsno")),
    ("Raiders", ("raiders", "khans")),
    ("Necropolis", ("necropolis", "vault 12", "vaultnec", "watershed", "watrshd", "hall of the dead", "hallded")),
    ("The Hub", ("the hub", "hubdwntn", "hubent", "hubwater", "huboldtn", "hubheigt", "water merchants", "hub")),
    ("Brotherhood of Steel", ("brotherhood of steel", "brotherhood", "lost hills")),
    ("Military Base", ("military base", "mariposa")),
    ("The Glow", ("the glow", "glow")),
    ("Boneyard", ("boneyard", "adytum")),
    ("Cathedral", ("cathedral",)),
)
NOWHERE = ("", "null", "none", "unknown", "not known", "not known yet", "?", "-", "n/a", "tbd")
HERE = ("here", "stay", "stay here", "this town", "the present town", "current", "current town", "same")


def canonical(text, here=None):
    """The game's name of the town a model means, None when it names none.
    The town named first wins ("the Hub, then Necropolis" is the Hub)."""
    if text is None or isinstance(text, (dict, list, bool)):
        return None
    wanted = re.sub(r"\s+", " ", str(text)).strip().lower()
    if wanted in NOWHERE:
        return None
    if wanted in HERE:
        return here
    found = []
    for name, keys in PLACES:
        if wanted == name.lower():
            return name
        places = [wanted.find(key) for key in keys if key in wanted]
        if places:
            found.append((min(places), name))
    return min(found)[1] if found else None


def clean(text, limit):
    if text is None or isinstance(text, (dict, list, bool)):
        return ""
    return re.sub(r"\s+", " ", str(text)).strip()[:limit]


def days(hours):
    return "%.1f" % (hours / 24.0)


class Verdict:
    """What code did with the strategist's word about the route."""

    def __init__(self, status, text=""):
        self.status = status   # off, none, same, set, taken, pending, kept, refused, second_opinion
        self.text = text

    def __repr__(self):
        return "Verdict(%s: %s)" % (self.status, self.text)


class Route:
    def __init__(self, cfg, state, log, record):
        settings = dict(DEFAULTS)
        given = cfg.get("route")
        if isinstance(given, dict):
            settings.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
        self.settings = settings
        self.state = state
        self.log = log
        self.record = record
        state.setdefault("route", None)
        state.setdefault("stops", [])
        state.setdefault("route_changes", [])

    @property
    def on(self):
        return bool(self.settings["enabled"])

    @property
    def route(self):
        return self.state.get("route")

    # ----- where the character is, and how far everything is

    @staticmethod
    def town_of(obs):
        """The town the character is in or at whose gate it stands; None on
        the road and where there is no game."""
        if not obs or not obs.get("in_game"):
            return None
        mode = obs.get("mode")
        if mode == "worldmap":
            return (obs.get("worldmap") or {}).get("town_here") or None
        if mode == "townmap":
            return (obs.get("townmap") or {}).get("town") or None
        return (obs.get("map") or {}).get("town") or None

    @staticmethod
    def day_of(obs):
        if not obs or not obs.get("in_game") or "time" not in obs:
            return None
        return int(obs["time"].get("days_played", 0)) + 1

    @staticmethod
    def water(obs):
        """Game hours of water left in Vault 13, None when no clock runs."""
        left = (obs or {}).get("vault_water_days_left")
        hour = ((obs or {}).get("time") or {}).get("hour")
        if left is None or hour is None:
            return None
        return max(0.0, (left - 1) * 24 + 24 - (hour // 100 + (hour % 100) / 60.0))

    @staticmethod
    def hours(obs, start, end):
        """Game hours of walking from one town to another as the game counts
        them; `start` None means from where the party stands. None when it
        is not known."""
        towns = ((obs or {}).get("travel") or {}).get("towns") or []
        target = next((town for town in towns if town.get("name") == end), None)
        if target is None:
            return None
        if start is None:
            return target.get("hours")
        if start == end:
            return 0
        if end == HOME and any(town.get("name") == start and "hours_to_vault13" in town for town in towns):
            return next(town["hours_to_vault13"] for town in towns if town.get("name") == start)
        origin = next((town for town in towns if town.get("name") == start), None)
        table = (origin or {}).get("hours_to")
        index = towns.index(target)
        if not isinstance(table, list) or index >= len(table):
            return None
        return table[index]

    def budget(self, obs, to, task_at):
        """The days the main task takes by a route with the stop `to`, and
        what the water of Vault 13 leaves beyond that. None when there is no
        clock or the distances are not known."""
        left = self.water(obs)
        if left is None or not task_at:
            return None
        here = self.town_of(obs)
        legs = []
        at = None if here is None else here
        for stop in (to, task_at, HOME):
            if stop is None or stop == at:
                continue
            walk = self.hours(obs, None, stop) if at is None or at == here else self.hours(obs, at, stop)
            if walk is None:
                return None
            legs.append((at if at is not None else "here", stop, walk))
            at = stop
        direct = []
        at = None if here is None else here
        for stop in (task_at, HOME):
            if stop == at:
                continue
            walk = self.hours(obs, None, stop) if at is None or at == here else self.hours(obs, at, stop)
            if walk is None:
                return None
            direct.append(walk)
            at = stop
        need = sum(leg[2] for leg in legs)
        return {"water": left, "legs": legs, "need": need, "direct": sum(direct), "spare": left - need}

    # ----- the stops made

    def observe(self, obs, effects, step):
        """Keeps the list of stops; called at every look at the game."""
        if not self.on or not obs or not obs.get("in_game"):
            return
        town = self.town_of(obs)
        day = self.day_of(obs)
        stops = self.state["stops"]
        now = stops[-1] if stops and not stops[-1].get("over") else None
        if now is not None and town == now["town"] and day < now["day_out"]:
            # The clock went back in the same town: an older save was loaded.
            now["over"] = True
            now = None
        if town is not None and (now is None or now["town"] != town):
            if now is not None:
                now["over"] = True
            route = self.route
            on_route = bool(route and route.get("to") == town)
            now = {"town": town, "step_in": step, "step_out": step, "day_in": day, "day_out": day, "xp": 0, "gains": [],
                   "came_for": (route.get("for") or "") if on_route else "", "on_route": on_route}
            stops.append(now)
            del stops[:-int(self.settings["stops_kept"])]
            self.log("ROUTE: arrived at %s on day %d%s" % (town, day, " - the stop of the route (for: %s)" % (now["came_for"] or "?") if on_route else
                                                         (" - not the stop of the route (%s)" % route["to"] if route and route.get("to") else "")))
            self.record({"type": "route", "event": "arrived", "step": step, "day": day, "town": town, "on_route": on_route})
        route = self.route
        if route and town is not None and route.get("to") == town and route.get("reached") is None:
            route["reached"] = step
        if route:
            # What lets the main task itself move on: a quest finished, the
            # chip in the bag, the water of Vault 13 made safe.
            chip = self.chip_in_bag(obs)
            clock = self.water(obs) is not None
            if chip and not route.get("chip"):
                route["news"] = "the Water Chip is in the bag"
            elif route.get("clock") and not clock:
                route["news"] = "the water of Vault 13 is safe"
            elif any(effect.startswith("QUEST DONE") for effect in effects or []):
                route["news"] = "a quest was finished"
            route["chip"], route["clock"] = chip, clock
        if now is not None and town == now["town"]:
            now["step_out"], now["day_out"] = step, day
            for effect in effects or []:
                gained = re.match(r"XP \+(\d+)", effect)
                if gained:
                    now["xp"] += int(gained.group(1))
                elif effect.startswith(("QUEST DONE", "NEW QUEST", "LEVEL UP")) and len(now["gains"]) < 6:
                    now["gains"].append(effect[:70])

    def loaded(self, step):
        """A save was loaded: the world is not the one the route was made
        for, so the next word about the route is taken as it comes."""
        route = self.route
        if route:
            route["free"] = "a saved game was loaded"
            route["proposal"] = None
            route["refusals"] = None
        self.record({"type": "route", "event": "loaded", "step": step})

    # ----- the strategist's word

    def propose(self, given, obs, step, role="strategist", refused_town=None, free=None):
        """Takes the "route" part of a strategist's answer. Returns a
        Verdict; `second_opinion` asks the caller to put the question to the
        stronger model and then to call `opinion_given`."""
        if not self.on:
            return Verdict("off")
        route = self.route
        here = self.town_of(obs)
        day = self.day_of(obs)
        if not isinstance(given, dict):
            return Verdict("none", "no route in the answer" if route else "")
        to = canonical(given.get("to"), here)
        task_at = canonical(given.get("task_at"), here)
        new = {"task": clean(given.get("task"), 200), "task_at": task_at, "to": to, "for": clean(given.get("for"), 200),
               "then": [], "why": clean(given.get("change"), 300)}
        for later in given.get("then") if isinstance(given.get("then"), list) else []:
            name = canonical(later, here)
            if name and name != to and name not in new["then"] and len(new["then"]) < 3:
                new["then"].append(name)

        if to is None and clean(given.get("to"), 60).lower() not in NOWHERE + HERE:
            text = "\"%s\" is no town of the world map (%s): the route stands as it is." % (clean(given.get("to"), 60), ", ".join(name for name, _ in PLACES))
            if route:
                route["last"] = text
            return Verdict("kept", text)

        if not route or not route.get("to"):
            if to is None:
                return Verdict("none")
            self.state["route"] = {"task": new["task"], "task_at": task_at, "to": to, "for": new["for"], "then": new["then"], "set_step": step, "set_day": day,
                                   "reached": step if here == to else None, "proposal": None, "free": None, "last": "", "opinion": None, "refusals": None,
                                   "news": None, "chip": self.chip_in_bag(obs), "clock": self.water(obs) is not None}
            self.log("ROUTE: set - next stop %s (for: %s); main task: %s%s" % (to, new["for"] or "?", new["task"] or "?", ", done at %s" % task_at if task_at else ""))
            self.record({"type": "route", "event": "set", "step": step, "day": day, "to": to, "for": new["for"], "task": new["task"], "task_at": task_at, "role": role})
            return Verdict("set", "next stop %s" % to)

        # Staying where one is for now gives up nothing: the next stop stands,
        # and so does what it is for (what was said is about the present town).
        staying = to is None or (to == here and route["to"] != here)
        if staying:
            to = route["to"]
        if task_at is None:
            task_at = route.get("task_at")
        new["to"], new["task_at"] = to, task_at
        other_stop = to != route["to"]
        other_place = task_at != route.get("task_at")

        if not other_stop and not other_place:
            if new["task"]:
                route["task"] = new["task"]
            if not staying:
                route["for"] = new["for"] or route.get("for") or ""
                route["then"] = new["then"]
            wish = route.get("proposal")
            if wish and wish.get("waits_for") == "opinion" and role == "escalation":
                route["opinion"] = dict(route.get("opinion") or {}, kept=True)
                self.log("ROUTE: the stronger model keeps the stop at %s (the strategist asked for %s)" % (route["to"], wish["to"]))
                self.record({"type": "route", "event": "opinion", "step": step, "asked": wish["to"], "stays": route["to"]})
            elif wish and not wish.get("waits_for"):
                self.log("ROUTE: the change asked for (%s) is withdrawn - the stop stays %s" % (wish["to"], route["to"]))
                self.record({"type": "route", "event": "withdrawn", "step": step, "to": wish["to"], "stays": route["to"]})
                route["proposal"] = None
            route["last"] = ""
            return Verdict("same")

        if other_place and not route.get("task_at"):
            # The place of the main task is known now: news, not a change of
            # mind. What becomes of the stop is another question.
            if not other_stop:
                return self._take(obs, step, new, "the place of the main task is known now", role)
            route["task_at"] = task_at
            other_place = False
            self.log("ROUTE: the main task is done at %s" % task_at)
            self.record({"type": "route", "event": "task_at", "step": step, "day": day, "task_at": task_at, "role": role})

        reached = route.get("reached") is not None or (here is not None and here == route["to"])
        free_pass = (free or ("the stronger model's word" if role == "escalation" else None) or route.get("free") or self._out_of_reach(obs, route))
        if not free_pass and not new["why"]:
            what = ("what came of the stop at %s" % route["to"]) if reached and other_stop else "the fact that makes it necessary"
            text = ("You named %s as the stop%s but \"change\" is empty: the route stands (next stop %s). To change it, say in \"change\" %s." % (
                to, " and %s as the place of the main task" % task_at if other_place else "", route["to"], what))
            route["last"] = text
            self.log("ROUTE: kept - a change to %s without a reason" % to)
            self.record({"type": "route", "event": "kept", "step": step, "asked": to, "stays": route["to"], "why": "no reason given", "role": role})
            return Verdict("kept", text)

        dear = None if free else self._too_dear(obs, to, task_at)
        if dear:
            route["last"] = dear
            route["proposal"] = None
            self.log("ROUTE: " + dear)
            self.record({"type": "route", "event": "refused", "step": step, "asked": to, "stays": route["to"], "why": "no days for the main task", "role": role})
            return Verdict("refused", dear)

        if free_pass:
            return self._take(obs, step, new, free_pass, role)

        news = route.get("news")
        if other_place and news:
            # A quest was finished, the chip is in the bag: the main task itself has moved on.
            return self._take(obs, step, new, "the main task moved on (%s)" % news, role)

        # Leaving the place of the main task with the task undone.
        stay = self._stay()
        asked = route.get("opinion") or {}
        hold = int(self.settings["opinion_holds"]) - (step - asked.get("step", -10 ** 6))
        if (role == "strategist" and here is not None and here == route.get("task_at") and to != here and asked.get("stay") == stay and asked.get("kept")
                and hold > 0 and not news and not self.chip_in_bag(obs)):
            text = ("You asked to leave %s for %s. The stronger model was asked about exactly that at decision %d and said the main task can still be tried here: "
                    "its advice gets %d decisions to be carried out before leaving is on the table again (%d to go). The route stands; do what it advised." % (
                        here, to, asked["step"], int(self.settings["opinion_holds"]), hold))
            route["last"] = text
            self.log("ROUTE: kept - leaving %s so soon after the stronger model said to stay (%d decisions to go)" % (here, hold))
            self.record({"type": "route", "event": "kept", "step": step, "asked": to, "stays": route["to"], "why": "the stronger model's advice is given time", "role": role})
            return Verdict("kept", text)
        if (self.settings["second_opinion"] and role == "strategist" and here is not None and here == route.get("task_at") and to != here
                and not news and not self.chip_in_bag(obs) and asked.get("stay") != stay):
            route["opinion"] = {"stay": stay, "step": step}
            route["proposal"] = dict(new, step=step, day=day, kind="moving on", waits_for="opinion")
            return Verdict("second_opinion", "leaving %s, the place of the main task, for %s" % (here, to))

        # Moving on from a stop that was reached is the strategist's call,
        # unless it leads back to a town the character keeps going back to.
        kind = "moving on" if reached and other_stop and not other_place else "a change of mind"
        back = self._going_back(obs, to, task_at) if kind == "moving on" else None
        if kind == "moving on" and not back:
            return self._take(obs, step, new, kind, role)
        if back:
            kind = "moving on, to a town visited before"

        # A stop that was not reached, another place for the main task, a
        # town gone back to: taken only when it is asked for twice.
        pending = route.get("proposal")
        if pending and pending.get("waits_for"):
            pending = None
        same = bool(pending and pending["to"] == to and pending["task_at"] == task_at)
        confirmed = (same and (step - pending["step"] >= int(self.settings["confirm_after"]) or pending.get("refused_travel"))) or (refused_town is not None and refused_town == to)
        if confirmed:
            return self._take(obs, step, new, kind, role)
        first = pending["step"] if same else step
        route["proposal"] = dict(new, step=first, day=day, kind=kind)
        if back:
            text = back
        elif other_place:
            text = ("You moved the main task from %s to %s%s. Not taken yet: where the main task is done changes only for something learned in the game (who said so, "
                    "what was found there), and only when you still say so at a later decision. If you mean it, say it again with that fact in \"change\"; if not, "
                    "leave \"task_at\" and \"to\" as they are." % (route.get("task_at"), task_at, " and the stop from %s to %s" % (route["to"], to) if other_stop else ""))
        else:
            text = ("You asked for %s instead of %s. Not taken yet: a stop that has not been reached is given up only for a fact that makes it pointless or impossible, "
                    "and only when you still ask for it at a later decision. A failed action, a closed door or one bad fight is a reason to try another way, not another "
                    "town. If you mean it, say it again; if not, leave \"to\" as it is." % (to, route["to"]))
        route["last"] = text
        self.log("ROUTE: not taken yet - %s instead of %s%s (\"%s\")" % (to, route["to"], ", main task at %s instead of %s" % (task_at, route.get("task_at")) if other_place else "",
                                                                         new["why"][:160]))
        self.record({"type": "route", "event": "proposed", "step": step, "day": day, "asked": to, "stays": route["to"], "why": new["why"], "where": here, "role": role,
                     "task_at": task_at})
        return Verdict("pending", text)

    def opinion_given(self, obs, step, answered):
        """After the stronger model was asked about leaving the place of
        the main task. When it gave a route, that route is in force already;
        when it could not be had, the strategist's own word is taken."""
        route = self.route
        pending = (route or {}).get("proposal")
        if not pending or pending.get("waits_for") != "opinion":
            return
        route["proposal"] = None
        if not answered:
            self._take(obs, step, pending, "moving on (no second opinion could be had)", "strategist")

    def _stay(self):
        """What tells one stay in a town from the next."""
        stops = self.state["stops"]
        return stops[-1]["step_in"] if stops else -1

    def _going_back(self, obs, to, task_at):
        """What the strategist is told when the next stop is a town the
        character has been to again and again of late; None when it is not."""
        if to == task_at or (to == HOME and self.chip_in_bag(obs)):
            return None
        earlier = [stop for stop in self.state["stops"][:-1][-int(self.settings["revisit_window"]):] if stop["town"] == to]
        if len(earlier) < int(self.settings["revisit_count"]):
            return None
        walk = self.hours(obs, None, to)
        seen = "; ".join("day %d, %d decisions, %s - brought %s" % (
            stop["day_in"], stop["step_out"] - stop["step_in"] + 1, ("for \"%s\"" % stop["came_for"][:60]) if stop.get("came_for") else "no stop of the route",
            ", ".join((["%d XP" % stop["xp"]] if stop["xp"] else []) + stop["gains"][:2]) or "nothing counted") for stop in earlier[-3:])
        return ("You named %s as the next stop. The team has been there %d times in its last %d stops (%s)%s. Not taken yet: say in \"change\" what is to be had "
                "there now that was not to be had then, and ask again at a later decision%s." % (
                    to, len(earlier), min(int(self.settings["revisit_window"]), len(self.state["stops"]) - 1), seen,
                    "" if walk is None else ", and it is %s days of walking away" % days(walk),
                    "; or go for the main task at %s" % task_at if task_at else ""))

    def _out_of_reach(self, obs, route):
        """The stop cannot be reached before the water ends: giving it up
        needs no second word."""
        left = self.water(obs)
        walk = self.hours(obs, None, route["to"])
        if left is None or walk is None or walk < left:
            return None
        return "the old stop is further away than the water lasts"

    def _too_dear(self, obs, to, task_at):
        """Why a stop is not taken: it leaves no days for the main task,
        which still fits when it is gone for directly."""
        if not task_at or to == task_at:
            return None
        numbers = self.budget(obs, to, task_at)
        if numbers is None:
            return None
        spare = float(self.settings["spare_days"]) * 24
        if numbers["water"] - numbers["direct"] < spare or numbers["spare"] >= spare:
            return None
        return ("REFUSED BY CODE: a stop at %s leaves no time for the main task. By that route it takes %s days of walking (%s) and Vault 13 has water for %s. "
                "Going straight for the main task takes %s days and still fits. The route stands: next stop %s." % (
                    to, days(numbers["need"]), " + ".join("%s to %s %s" % (start, end, days(walk)) for start, end, walk in numbers["legs"]),
                    days(numbers["water"]), days(numbers["direct"]), self.route["to"]))

    def _take(self, obs, step, new, kind, role):
        route = self.route
        here = self.town_of(obs)
        day = self.day_of(obs)
        old = {"to": route["to"], "task_at": route.get("task_at"), "for": route.get("for")}
        if route.get("reached") is not None or here == old["to"]:
            # What came of the stop, in the strategist's own words.
            for stop in reversed(self.state["stops"]):
                if stop["town"] == old["to"] and stop["step_in"] >= route["set_step"] - 1:
                    stop["outcome"] = new.get("why") or ""
                    stop["left_for"] = new["to"]
                    break
        change = {"step": step, "day": day, "where": here, "from": old["to"], "to": new["to"], "why": new.get("why") or "", "kind": kind, "role": role}
        if new["task_at"] != old["task_at"]:
            change["task_at"] = [old["task_at"], new["task_at"]]
        self.state["route_changes"] = (self.state["route_changes"] + [change])[-int(self.settings["changes_kept"]):]
        moved = new["to"] != old["to"]
        route.update({"task": new.get("task") or route.get("task") or "", "task_at": new["task_at"], "to": new["to"],
                      "for": (new.get("for") or "") if moved else (new.get("for") or route.get("for") or ""), "then": new.get("then") or [],
                      "proposal": None, "free": None, "last": "", "refusals": None, "news": None})
        if moved:
            route.update({"set_step": step, "set_day": day, "reached": step if here == new["to"] else None})
        text = "next stop %s (for: %s)%s" % (new["to"], route["for"] or "?", "; main task at %s" % new["task_at"] if "task_at" in change else "")
        self.log("ROUTE: changed (%s) - %s -> %s. Why: %s" % (kind, old["to"] if moved else "main task at %s" % old["task_at"], text, change["why"][:200] or "-"))
        self.record(dict(change, type="route", event="changed"))
        return Verdict("taken", text)

    # ----- the pilot's travel

    def target(self, args, obs):
        """The town a travel_to order goes to, None for open country."""
        towns = ((obs or {}).get("worldmap") or {}).get("towns") or []
        if args.get("town"):
            wanted = str(args["town"]).strip().lower()
            named = next((town["name"] for town in towns if town["name"].lower() == wanted or wanted in town["name"].lower()), None)
            return named or canonical(wanted)
        try:
            x, y = int(args.get("x")), int(args.get("y"))
        except (TypeError, ValueError):
            return None
        return next((town["name"] for town in towns if abs(town.get("x", -999) - x) <= 30 and abs(town.get("y", -999) - y) <= 30), None)

    def travel_refusal(self, args, obs, step):
        """(text, town) when a travel_to order leaves the route, else None."""
        route = self.route
        if not self.on or not route or not route.get("to"):
            return None
        town = self.target(args, obs)
        if town is None or town == route["to"] or town == self.town_of(obs):
            return None
        count = route.get("refusals") or {}
        again = count.get("town") == town and step - count.get("step", -99) <= 12
        count = {"town": town, "count": (count.get("count", 0) if again else 0) + 1, "step": step}
        route["refusals"] = count
        pending = route.get("proposal")
        if pending and pending["to"] == town:
            pending["refused_travel"] = True
        if count["count"] >= int(self.settings["give_way_after"]):
            # Insisted on through the advice, again and again: the route follows.
            new = dict(pending) if pending and pending["to"] == town else {"task": "", "task_at": route.get("task_at"), "to": town, "for": "", "then": [], "why": ""}
            new["why"] = new.get("why") or "(no reason given: the trip was ordered %d times)" % count["count"]
            self._take(obs, step, new, "insisted on", "pilot")
            return None
        self.log("ROUTE: travel to %s refused - the next stop is %s" % (town, route["to"]))
        self.record({"type": "route", "event": "travel_refused", "step": step, "town": town, "stop": route["to"]})
        return ("NOT STARTED: the route says the next stop is %s%s. %s is not on it, and travel_to goes only where the route says. The route is the strategist's "
                "to change: it is being asked now. Until then do what the route and the advice say." % (
                    route["to"], " (for: %s)" % route["for"] if route.get("for") else "", town), town)

    # ----- what the models are shown

    @staticmethod
    def chip_in_bag(obs):
        return any(str(item.get("name", "")).lower() == "water chip" for item in ((obs or {}).get("player") or {}).get("inventory", []))

    def time_line(self, obs):
        route = self.route
        left = self.water(obs)
        if left is None:
            return None
        if self.chip_in_bag(obs):
            home = self.hours(obs, None, HOME)
            return "TIME: the Water Chip is in the bag. Vault 13 has water for %s days%s." % (
                days(left), "" if home is None else " and is %s days away: take it home" % days(home))
        if not route.get("task_at"):
            return ("TIME: Vault 13 has water for %s days. The place of the main task is not known yet: finding it out is what the next stops are for, "
                    "and every stop costs the days of the walk." % days(left))
        numbers = self.budget(obs, route["to"], route["task_at"])
        if numbers is None:
            return "TIME: Vault 13 has water for %s days." % days(left)
        legs = " + ".join("%s to %s %s" % (start, end, days(walk)) for start, end, walk in numbers["legs"]) or "no walking"
        text = "TIME: Vault 13 has water for %s days. By this route the main task takes %s days of walking (%s)" % (days(left), days(numbers["need"]), legs)
        if numbers["spare"] >= 0:
            text += ": %s days to spare for everything else - side work, shopping trips, getting stronger and resting are all paid from these." % days(numbers["spare"])
        else:
            text += ": it does NOT fit, %s days short." % days(-numbers["spare"])
        if abs(numbers["direct"] - numbers["need"]) >= 12:
            text += " Going straight for it from here takes %s days%s." % (days(numbers["direct"]), "" if numbers["direct"] < left else ", which does not fit either")
        return text

    def text(self, obs, step, for_pilot=False):
        """The route and the stops made, for a model to read."""
        route = self.route
        if not self.on:
            return None
        if not route or not route.get("to"):
            if for_pilot:
                return None
            return ("ROUTE: none yet. Give one in \"route\": the main task and where it is done (if known), the town to be in next and what for. "
                    "Code keeps it between your answers; travel_to goes only to its next stop.")
        if for_pilot:
            return "ROUTE (the strategist's; travel_to goes to its next stop only): next stop %s%s. Main task: %s%s." % (
                route["to"], " - for: %s" % route["for"] if route.get("for") else "", route.get("task") or "?",
                " (done at %s)" % route["task_at"] if route.get("task_at") else "")
        here = self.town_of(obs)
        lines = ["ROUTE (kept by code between your answers; it changes only through \"route\" in your answer, by the rules):"]
        lines.append("  main task: %s - done at: %s" % (route.get("task") or "?", route.get("task_at") or "not known yet"))
        if route.get("reached") is not None or here == route["to"]:
            state = "reached at decision %d%s" % (route.get("reached") if route.get("reached") is not None else step, ", you are there" if here == route["to"] else "")
        else:
            state = "not reached yet"
        lines.append("  next stop: %s - for: %s (chosen at decision %d on day %s, %d decisions ago; %s)" % (
            route["to"], route.get("for") or "?", route["set_step"], route.get("set_day") or "?", step - route["set_step"], state))
        if route.get("then"):
            lines.append("  after that: " + ", ".join(route["then"]))
        timing = self.time_line(obs)
        if timing:
            lines.append("  " + timing)
        if route.get("last"):
            lines.append("  CODE'S ANSWER TO YOUR LAST WORD ABOUT THE ROUTE: " + route["last"])
        if route.get("free"):
            lines.append("  (%s: the route may be set anew in this answer without further ado.)" % route["free"])

        stops = self.state["stops"][-int(self.settings["stops_shown"]):]
        if stops:
            lines.append("STOPS SO FAR (oldest first; what the character came for and what it brought):")
            before = None
            road = 0
            for stop in stops:
                if before is not None and stop["day_in"] >= before["day_out"]:
                    road += stop["day_in"] - before["day_out"]
                got = (["%d XP" % stop["xp"]] if stop["xp"] else []) + stop["gains"][:3]
                text = "  day %d%s %s, %d decisions: " % (stop["day_in"], "-%d" % stop["day_out"] if stop["day_out"] != stop["day_in"] else "", stop["town"],
                                                         stop["step_out"] - stop["step_in"] + 1)
                text += ("came for \"%s\"" % stop["came_for"][:90]) if stop.get("came_for") else ("the stop of the route" if stop.get("on_route") else "not a stop of the route")
                text += " - brought: " + ("; ".join(got) if got else "nothing counted")
                if stop.get("left_for"):
                    text += " - left for %s" % stop["left_for"] + (": \"%s\"" % stop["outcome"][:110] if stop.get("outcome") else "")
                elif not stop.get("over"):
                    text += " (the present stay)" if here == stop["town"] else ""
                lines.append(text)
                before = stop
            if len(stops) >= 3:
                tally = {}
                for stop in stops:
                    tally[stop["town"]] = tally.get(stop["town"], 0) + 1
                often = ", ".join("%s %d times" % (name, count) for name, count in sorted(tally.items(), key=lambda pair: -pair[1]) if count >= 2)
                lines.append("  These %d stops took %d days on the road between them%s." % (len(stops), road, " (%s)" % often if often else ""))
        minds = [change for change in self.state["route_changes"] if change["kind"] in ("a change of mind", "insisted on") and step - change["step"] <= 150]
        if minds:
            lines.append("STOPS GIVEN UP BEFORE THEY WERE REACHED, in the last 150 decisions: %d. %s" % (len(minds), "; ".join(
                "day %s: %s instead of %s (\"%s\")" % (change.get("day") or "?", change["to"], change["from"], change["why"][:70]) for change in minds[-3:])))
        return "\n".join(lines)

    def panel_line(self):
        """One short line for the panel in the game window."""
        route = self.route
        if not self.on or not route or not route.get("to"):
            return ""
        return "%s%s" % (route["to"], ": " + route["for"] if route.get("for") else "")
