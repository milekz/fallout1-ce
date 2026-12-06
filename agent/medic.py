"""Looking after health between fights is done by code, cheapest cure first.

What costs nothing but a little game time comes first (the First Aid and
Doctor skills), then the medicine that has one obvious use (an antidote for
poison, RadAway for radiation). Stimpaks and resting are left to the models:
those cost money or days, and that is a decision.
"""

ANTIDOTE = ("antidote",)
RADAWAY = ("radaway", "rad-away", "rad away")
STIMPAK = ("stimpak",)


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


def care(bridge, obs, cfg, state, log):
    """One round of care for the character and its companions. `state` is a
    dict kept by the caller between rounds. Returns what was done, as text."""
    settings = cfg.get("medic") or {}
    if not settings.get("enabled", True):
        return []
    if not obs.get("in_game") or obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
        return []

    done = []
    player = obs["player"]
    hour_ticks = obs["time"]["ticks"]

    def act(cmd, **args):
        answer = bridge.call(cmd, **args)
        said = "; ".join(answer.get("messages") or [])
        text = cmd + " " + " ".join("%s=%s" % pair for pair in sorted(args.items()))
        log("    leki: %s%s%s" % (text, " -> " + said if said else "", "" if answer.get("ok") else " (nieudane: %s)" % answer.get("error")))
        return answer

    def fresh():
        return bridge.observe(map=False)

    # 1. Poison and radiation: one medicine each, nothing to weigh.
    if player.get("poison", 0) > int(settings.get("antidote_above", 10)):
        item = _has(player, ANTIDOTE)
        if item is not None:
            before = player["poison"]
            if act("use_item", item=item["pid"]).get("ok"):
                player = fresh()["player"]
                done.append("took %s for poison (%d -> %d)" % (item["name"], before, player.get("poison", 0)))
    if player.get("radiation", 0) >= int(settings.get("radaway_above", 50)):
        item = _has(player, RADAWAY)
        if item is not None:
            before = player["radiation"]
            if act("use_item", item=item["pid"]).get("ok"):
                player = fresh()["player"]
                done.append("took %s for radiation (%d -> %d)" % (item["name"], before, player.get("radiation", 0)))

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

    return done
