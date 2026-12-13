"""Looking after health between fights is done by code, cheapest cure first.

What costs nothing but a little game time comes first (the First Aid and
Doctor skills), then the medicine that has one obvious use (an antidote for
poison, RadAway for radiation, Rad-X in a radioactive place). Stimpaks and
resting are left to the models: those cost money or days, and that is a
decision.

In a radioactive place time is the poison: the dose comes by the minute, so
nothing here spends game time there (an hour and a half of First Aid by code
in the Glow added 830 to the count and cost a character).

The same where the game counts a place down to its end in seconds (the
Master's lair once he is finished, the Military Base once its Vats are set
to blow): First Aid is 1800 of those seconds a try, the Doctor skill 3600, a
book hours. The models talked the Master down, and one try of a skill by
code on his 240-second count ended that game at the main menu.
"""

import render

ANTIDOTE = ("antidote",)
RADAWAY = ("radaway", "rad-away", "rad away")
RADX = ("rad-x", "rad x", "radx")
STIMPAK = ("stimpak",)

# The maps where the game has dosed the character from the place itself. The
# run's state keeps the list; this copy is for those with no state at hand
# (the rest tool, the habits).
HOT = set()


def _place(obs):
    """The map by its name alone: the game calls a map GLOW1.MAP on the
    first visit and GLOW1.SAV on every later one."""
    return ((obs.get("map") or {}).get("file") or "").rsplit(".", 1)[0].upper()


def note_place(obs, state):
    """Remembers this map as radioactive once the game has dosed the
    character on it outside a fight. Returns whether it is one."""
    name = _place(obs)
    known = state.setdefault("hot", [])
    HOT.update(known)
    if name and name not in HOT and render.radioactive_place(obs["player"]):
        known.append(name)
        HOT.add(name)
    return bool(name) and name in HOT


def hot_here(obs):
    """Whether the map the character stands on is a radioactive place."""
    if not obs.get("in_game") or obs.get("mode") != "map":
        return False
    return _place(obs) in HOT or render.radioactive_place(obs.get("player") or {})


# What a skill or a book takes in seconds of game time (the engine's own
# numbers: skill.cc, protinst.cc).
FIRST_AID_SECONDS = 1800
DOCTOR_SECONDS = 3600


def counted(obs):
    """Seconds of game time left before the place the character is in is
    destroyed with the character inside: the game's own count, as its
    scripts keep it. None when no such count is running."""
    left = ((obs or {}).get("countdown") or {}).get("seconds_left")
    return left if isinstance(left, int) else None


def count_text(obs, what):
    """Why `what` is not done while a count runs, in words for the models."""
    clock = obs.get("countdown") or {}
    return ("the game is counting %s down - %d seconds of game time are left before it is destroyed with the character inside - and %s. "
            "On a running count only the way out is walked; stimpaks take no time" % (clock.get("place") or "this place", clock.get("seconds_left", 0), what))


def shielded(player, minutes=0):
    """Whether Rad-X keeps every dose out, and will for `minutes` more."""
    rad = player.get("rad") or {}
    return rad.get("resistance", 0) >= 100 and rad.get("shield_minutes", 0) >= minutes


def _has(player, names):
    for item in player.get("inventory", []):
        name = item.get("name", "").lower()
        if any(word in name for word in names) and item.get("type") == "drug":
            return item
    return None


def _said_enough(messages):
    """The game refuses a skill that has been used too much for now."""
    text = " ".join(messages or []).lower()
    return any(word in text for word in ("too tired", "strain might kill", "taxed", "wait a while", "cannot use", "can't use"))


class _Gone(Exception):
    """The character is no longer there to be treated: it died of poison
    while time passed, or the game left the map."""


def care(bridge, obs, cfg, state, log):
    """One round of care for the character and its companions. `state` is a
    dict kept by the caller between rounds. Returns what was done, as text."""
    done = []
    try:
        _care(bridge, obs, cfg, state, log, done)
    except _Gone:
        log("    healing: broken off - the character is no longer on the map (death or another screen)")
    return done


def _care(bridge, obs, cfg, state, log, done):
    settings = cfg.get("medic") or {}
    if not settings.get("enabled", True):
        return
    if not obs.get("in_game") or obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
        return

    player = obs["player"]
    hour_ticks = obs["time"]["ticks"]

    def act(cmd, **args):
        answer = bridge.call(cmd, **args)
        said = "; ".join(answer.get("messages") or [])
        text = cmd + " " + " ".join("%s=%s" % pair for pair in sorted(args.items()))
        log("    healing: %s%s%s" % (text, " -> " + said if said else "", "" if answer.get("ok") else " (failed: %s)" % answer.get("error")))
        return answer

    def fresh():
        now = bridge.observe(map=False)
        if not now.get("in_game") or "player" not in now:
            raise _Gone()
        return now

    # 1. Poison and radiation: one medicine each, nothing to weigh.
    if player.get("poison", 0) > int(settings.get("antidote_above", 10)):
        item = _has(player, ANTIDOTE)
        if item is not None:
            before = player["poison"]
            if act("use_item", item=item["pid"]).get("ok"):
                player = fresh()["player"]
                done.append("took %s for poison (%d -> %d)" % (item["name"], before, player.get("poison", 0)))
    # Rad-X first, where the place itself gives the dose: two are full
    # protection for a day, and every minute without them is counted.
    hot = note_place(obs, state)
    if hot and settings.get("radx", True) and "rad" in player and not shielded(player):
        before = player["rad"].get("resistance", 0)
        took = 0
        for _ in range(int(settings.get("radx_doses", 2))):
            item = _has(player, RADX)
            if item is None or player["rad"].get("resistance", 0) >= 100:
                break
            if not act("use_item", item=item["pid"]).get("ok"):
                break
            took += 1
            player = fresh()["player"]
        if took:
            done.append("this place is radioactive: took %d Rad-X, resistance %d%% -> %d%%%s" % (
                took, before, player["rad"].get("resistance", 0),
                " (every dose is kept out for a day)" if player["rad"].get("resistance", 0) >= 100 else ""))
        elif _has(player, RADX) is None and state.get("no_radx_said") != _place(obs):
            state["no_radx_said"] = _place(obs)
            done.append("this place is radioactive and there is no Rad-X in the bag: every minute of game time here adds to the count")

    # RadAway: a dose takes 150 off, 25 at once and the rest within four
    # hours, so what the doses already taken will still do is counted first.
    left = player.get("radiation", 0) - (player.get("rad") or {}).get("coming_off", 0)
    took = 0
    count = player.get("radiation", 0)
    while left >= int(settings.get("radaway_above", 50)):
        item = _has(player, RADAWAY)
        if item is None or not act("use_item", item=item["pid"]).get("ok"):
            break
        took += 1
        left -= render.RADAWAY_TAKES
        player = fresh()["player"]
    if took:
        done.append("took %d RadAway at a radiation count of %d: each takes %d off (25 at once, 50 after 2 hours, 75 after 4), so about %d will be left once they have worked" % (
            took, count, render.RADAWAY_TAKES, max(0, left)))

    # Where the place gives the dose by the minute, nothing below is done:
    # First Aid takes half an hour a try and the Doctor skill an hour.
    if hot and not shielded(player, int(settings.get("shield_spare_minutes", 180))):
        hurt = player["hp"] < player["max_hp"] * float(settings.get("first_aid_below", 0.8)) or player.get("injuries")
        if hurt and state.get("no_time_said") != _place(obs):
            state["no_time_said"] = _place(obs)
            done.append("no First Aid or Doctor skill by code here: they take game time, and in a radioactive place time is radiation (stimpaks are instant)")
        return

    # The same on a count the game runs in seconds: nothing below fits in.
    if counted(obs) is not None:
        hurt = player["hp"] < player["max_hp"] * float(settings.get("first_aid_below", 0.8)) or player.get("injuries")
        # Said once for a count, not on every map of the way out.
        if hurt and not state.get("count_said"):
            state["count_said"] = (obs.get("countdown") or {}).get("place") or True
            done.append("no First Aid or Doctor skill by code now: " + count_text(
                obs, "First Aid takes %d of those seconds a try, the Doctor skill %d" % (FIRST_AID_SECONDS, DOCTOR_SECONDS)))
        return
    state.pop("count_said", None)

    # A skill the game has refused is not tried again until a few hours pass.
    def rested(skill):
        return hour_ticks - state.get(skill + "_refused_at", -10 ** 9) >= int(settings.get("retry_hours", 6)) * 36000

    def use_skill(skill, target, tries, cured=lambda who: who["hp"] >= who["max_hp"]):
        """Tries a healing skill until `cured` says there is nothing left to
        do; returns how many hit points it restored."""
        gained = 0
        for _ in range(tries):
            before = fresh()
            who = before["player"] if target == 0 else next((c for c in before.get("critters", []) if c["id"] == target), None)
            if who is None or cured(who):
                break
            answer = act("use_skill", skill=skill, obj=target)
            after = fresh()
            if after.get("mode") != "map" or (after.get("combat") or {}).get("active"):
                break
            now = after["player"] if target == 0 else next((c for c in after.get("critters", []) if c["id"] == target), None)
            if now is None:
                break
            gained += max(0, now["hp"] - who["hp"])
            if not answer.get("ok") or _said_enough(answer.get("messages")):
                state[skill + "_refused_at"] = after["time"]["ticks"]
                break
        return gained

    # 2. Crippled limbs and blindness: the Doctor skill.
    if player.get("injuries") and settings.get("doctor_for_injuries", True) and rested("doctor"):
        before = list(player["injuries"])
        use_skill("doctor", 0, 2, cured=lambda who: not who.get("injuries"))
        player = fresh()["player"]
        if player.get("injuries") != before:
            done.append("Doctor skill on yourself: %s -> %s" % (", ".join(before), ", ".join(player.get("injuries") or []) or "healed"))
        else:
            state["doctor_refused_at"] = fresh()["time"]["ticks"]

    # 3. Wounds: First Aid is free, so it goes before any stimpak.
    if player["hp"] < player["max_hp"] * float(settings.get("first_aid_below", 0.8)) and rested("first_aid"):
        gained = use_skill("first_aid", 0, int(settings.get("first_aid_tries", 3)))
        player = fresh()["player"]
        if gained:
            done.append("First Aid on yourself: +%d HP (now %d/%d)" % (gained, player["hp"], player["max_hp"]))
        else:
            state["first_aid_refused_at"] = fresh()["time"]["ticks"]

    # 4. Companions: the same skill, then a stimpak when one is badly hurt
    # and there are stimpaks to spare.
    if settings.get("heal_companions", True):
        current = fresh()
        for friend in [c for c in current.get("critters", []) if c.get("party_member") and not c.get("dead")]:
            if friend["hp"] >= friend["max_hp"] * float(settings.get("companion_below", 0.6)) or friend["dist"] > 12:
                continue
            gained = use_skill("first_aid", friend["id"], 2) if rested("first_aid") else 0
            if gained:
                done.append("First Aid on %s: +%d HP" % (friend["name"], gained))
            now = next((c for c in fresh().get("critters", []) if c["id"] == friend["id"]), None)
            if now is None or (fresh().get("mode") != "map"):
                continue
            stimpaks = sum(item["qty"] for item in fresh()["player"].get("inventory", []) if any(word in item.get("name", "").lower() for word in STIMPAK))
            if now["hp"] < now["max_hp"] * float(settings.get("companion_stimpak_below", 0.35)) and stimpaks > int(settings.get("keep_stimpaks", 2)):
                item = _has(fresh()["player"], STIMPAK)
                if item is not None and act("use_item_on", item=item["pid"], obj=friend["id"]).get("ok"):
                    after = next((c for c in fresh().get("critters", []) if c["id"] == friend["id"]), now)
                    done.append("gave %s a %s (%d -> %d HP)" % (friend["name"], item["name"], now["hp"], after["hp"]))


# Books that teach: reading one raises its skill for good by a tenth of what
# is missing to 100% and takes (11 - Intelligence) hours. The book is used up.
BOOKS = {73: "science", 76: "repair", 80: "first_aid", 86: "outdoorsman", 102: "small_guns"}


def study(bridge, obs, cfg, log):
    """Reads the skill books the character carries, as soon as it is quiet.
    A book that would teach nothing is left alone: it is worth more sold.
    Returns what was read, as text."""
    settings = cfg.get("books") or {}
    if not settings.get("read", True):
        return []
    if not obs.get("in_game") or obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
        return []
    if any(critter.get("hostile") and not critter.get("dead") for critter in obs.get("critters", [])):
        return []
    # A book takes hours, and in a radioactive place hours are radiation;
    # on a count the game runs in seconds they are the end of the game.
    if hot_here(obs) or counted(obs) is not None:
        return []

    done = []
    player = obs["player"]
    for item in list(player.get("inventory", [])):
        skill = BOOKS.get(item["pid"])
        if skill is None:
            continue
        for _copy in range(int(item.get("qty", 1))):
            level = player["skills"].get(skill, 0)
            if (100 - level) // 10 <= 0:
                break
            answer = bridge.call("use_item", item=item["pid"])
            after = bridge.observe(map=False)
            if not after.get("in_game"):
                return done
            gained = after["player"]["skills"].get(skill, level) - level
            said = "; ".join(answer.get("messages") or [])
            log("    books: use_item item=%d%s%s" % (item["pid"], " -> " + said if said else "", "" if answer.get("ok") else " (failed: %s)" % answer.get("error")))
            player = after["player"]
            if not answer.get("ok") or gained <= 0:
                break
            done.append("read %s: %s %d%% -> %d%%" % (item["name"], skill.replace("_", " "), level, level + gained))
    return done

