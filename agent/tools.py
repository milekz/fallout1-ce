"""The tools the pilot model can call, and what each of them does in the game."""

import time

import combat
import marches
import spare
import strength
import medic
import render

PREMADE = ["Max Stone", "Natalia", "Albert"]
SPECIAL = ["ST", "PE", "EN", "CH", "IN", "AG", "LK"]
SKILLS = ["small_guns", "big_guns", "energy_weapons", "unarmed", "melee_weapons", "throwing", "first_aid", "doctor", "sneak",
          "lockpick", "steal", "traps", "science", "repair", "speech", "barter", "gambling", "outdoorsman"]
TRAITS = {
    "Fast Metabolism": "heals faster, resists poison and radiation worse",
    "Bruiser": "+2 Strength, 2 action points fewer",
    "Small Frame": "+1 Agility, carries less",
    "One Hander": "better with one-handed weapons, worse with two-handed ones",
    "Finesse": "more critical hits, less damage per hit",
    "Kamikaze": "acts earlier in a fight, no natural armor class",
    "Heavy Handed": "more melee damage, weaker critical hits",
    "Fast Shot": "ranged attacks cost 1 action point less, no aimed shots",
    "Bloody Mess": "cosmetic only",
    "Jinxed": "everybody, you included, fails critically more often",
    "Good Natured": "better First Aid, Doctor, Speech and Barter, worse combat skills",
    "Chem Reliant": "addicted more easily, recovers sooner",
    "Chem Resistant": "addicted half as often, drugs last half as long",
    "Night Person": "sharper at night, duller by day",
    "Skilled": "more skill points per level, a perk only every fourth level",
    "Gifted": "+1 to all seven stats, fewer skill points",
}
# What a line that gives the order says, and what a line says that opens the
# part of the conversation where that order is found.
DISTANCE_MENU = ["formation", "tactic", "distance", "how you fight", "change how"]
ORDERS = {
    "leave": {"say": ["you can leave", "part ways", "you can go now", "leave!", "go your own way", "don't need you"], "menu": []},
    "stay_close": {"say": ["stay close", "close to me"], "menu": DISTANCE_MENU},
    "medium_distance": {"say": ["moderate distance", "moderate", "medium"], "menu": DISTANCE_MENU},
    "keep_distance": {"say": ["longer range", "move out", "farther", "further away", "far"], "menu": DISTANCE_MENU},
    "draw_best_weapon": {"say": ["best weapon", "draw your"], "menu": []},
    "put_weapons_away": {"say": ["weapons away", "put away", "holster"], "menu": []},
}


def _tool(name, description, properties=None, required=None):
    return {"type": "function", "function": {"name": name, "description": description,
            "parameters": {"type": "object", "properties": properties or {}, "required": required or []}}}


ID = {"type": "integer", "description": "Object id from the state (the number after #)."}
PID = {"type": "integer", "description": "Item pid from the INVENTORY list."}

MAP_TOOLS = [
    _tool("go_to", "Walk to an object (stops next to it), to a tile, or into an area of the map. Give exactly one of id, tile, area. Closed doors on the way must be opened first.",
          {"id": ID, "tile": {"type": "integer", "description": "Tile number, e.g. the tile of an EXIT."}, "area": {"type": "string", "description": "Area letter from AREAS OF THIS MAP."}}),
    _tool("go", "Walk in a compass direction as far as the path allows.",
          {"direction": {"type": "string", "enum": ["N", "NE", "E", "SE", "S", "SW", "W", "NW"]}, "hexes": {"type": "integer", "description": "How far, 1-40."}}, ["direction", "hexes"]),
    _tool("talk", "Walk up to a person and start a conversation.", {"id": ID}, ["id"]),
    _tool("use", "Use an object: open or close a door, climb a ladder or stairs, operate a computer or a switch, ride a lift (on a door marked "
                 "THE LIFT it walks into the car and the panel with the floors comes up).", {"id": ID}, ["id"]),
    _tool("search", "Search a container or a dead body and take everything inside.", {"id": ID}, ["id"]),
    _tool("pick_up", "Pick up an item lying on the ground.", {"id": ID}, ["id"]),
    _tool("use_skill", "Use a skill on an object or person. Use id 0 for yourself (first_aid, doctor).",
          {"skill": {"type": "string", "enum": ["first_aid", "doctor", "lockpick", "traps", "science", "repair"]}, "id": ID}, ["skill", "id"]),
    _tool("use_item", "Use an item from the inventory on yourself (stimpak and other drugs, books, flares), or switch on and off a thing that works "
                      "on a charge (a Stealth Boy, a Geiger counter: it goes into a free hand by itself, and the inventory then shows it ON under "
                      "another pid).", {"pid": PID}, ["pid"]),
    _tool("use_item_on", "Use an item from the inventory on an object or person.", {"pid": PID, "id": ID}, ["pid", "id"]),
    _tool("equip", "Put a weapon or item from the inventory into the active hand, or put on armor or other clothes (what was worn comes off).", {"pid": PID}, ["pid"]),
    _tool("reload_weapon", "Reload the weapon in hand from ammo in the inventory."),
    _tool("holster_weapon", "Put the weapon away (some towns do not allow drawn weapons)."),
    _tool("draw_weapon", "Take the best weapon into the hand."),
    _tool("examine", "Look closely at an object or person and read its description. Costs no time.", {"id": ID}, ["id"]),
    _tool("steal", "Pick a person's pockets: code walks up from behind when it can (from the front the risk is higher) and opens their pockets; then you see what they carry and the risk for each item. Getting caught usually starts a fight, so save first.",
          {"id": ID}, ["id"]),
    _tool("order_companion", "Give one of YOUR COMPANIONS an order; code finds the right lines in the conversation with it. In this game companions cannot be told to wait: they follow until told to leave. Not every companion knows every order.",
          {"id": ID, "order": {"type": "string", "enum": sorted(ORDERS)}}, ["id", "order"]),
    _tool("drop_item", "Leave an item from your bag on the ground where you stand - the LAST thing to do with what you do not need: first give_item it to a "
          "companion it makes stronger or who has room, then sell it to a trader. The first call answers with what those two offer here; the same call "
          "again leaves the item and writes the place down (THINGS LEFT BEHIND), to be fetched and sold later. Not for what is in the hands or worn.",
          {"pid": PID, "qty": {"type": "integer", "description": "How many (default 1)."}}, ["pid"]),
    _tool("give_item", "Hand an item from your inventory to one of YOUR COMPANIONS (a weapon, ammo, stimpaks, things to carry). Always works.",
          {"id": ID, "pid": PID, "qty": {"type": "integer"}}, ["id", "pid"]),
    _tool("take_item", "Take an item back from one of YOUR COMPANIONS (pid from what it carries). Always works.",
          {"id": ID, "pid": {"type": "integer", "description": "Item pid from the companion's list."}, "qty": {"type": "integer"}}, ["id", "pid"]),
    _tool("request_fight", "Ask for a fight with a critter. Code checks the odds (win must be likelier than death) and, if it agrees, fights the whole battle for you.",
          {"id": ID, "reason": {"type": "string"}}, ["id", "reason"]),
    _tool("rest", "Rest to heal and pass time (Pip-Boy alarm clock). Not possible with enemies around or where the map forbids it. Costs game time.",
          {"hours": {"type": "integer", "description": "1 to 6 hours."},
           "until": {"type": "string", "enum": ["healed", "morning", "noon", "evening", "midnight"], "description": "Rest until this instead of a number of hours."}}),
    _tool("sneak", "Toggle sneaking."),
    _tool("wait", "Let game time pass for a few seconds without doing anything.", {"seconds": {"type": "integer"}}),
    _tool("save_game", "Save the game now. Rarely needed: code already saves at new places, before doubtful fights and thefts, and every now and then; a save made a few actions ago is not repeated."),
    _tool("load_game", "Load a saved game: the latest one, or an older one when the latest leads straight back into trouble (see SAVED GAMES).",
          {"back": {"type": "integer", "description": "0 = the latest save (default), 1 = the one before it, 2 = the oldest."}}),
    _tool("write_note", "Add a lasting note for yourself and the strategist.", {"text": {"type": "string"}}, ["text"]),
    _tool("ask_strategist", "Ask the strategist for new advice when the current advice no longer fits.", {"question": {"type": "string"}}, ["question"]),
]

AIM = {"type": "string", "enum": ["eyes", "head", "torso", "groin", "arms", "legs"],
       "description": "Optional aimed shot: costs 1 AP more and is harder to hit (see the chances for each body part), but is far more likely to be a critical hit. Not possible with bursts."}
ATTACK_MODE = {"type": "string", "enum": ["primary", "secondary"],
               "description": "Optional attack mode of the weapon in hand (see ATTACK MODES; secondary is the burst of automatic weapons). A burst also hits whoever stands near the line of fire."}

COMBAT_TOOLS = [
    _tool("attack", "Attack a critter with the weapon in hand.", {"id": ID, "aim": AIM, "mode": ATTACK_MODE}, ["id"]),
    _tool("go_to", "Move towards an object or a tile (costs action points).", {"id": ID, "tile": {"type": "integer"}}),
    _tool("use_item", "Use an item from the inventory on yourself (costs 2 AP).", {"pid": PID}, ["pid"]),
    _tool("equip", "Take a weapon into the active hand (costs 2 AP).", {"pid": PID}, ["pid"]),
    _tool("reload", "Reload the weapon in hand."),
    _tool("end_turn", "End your turn."),
    _tool("end_combat", "Try to end combat (works when no enemy wants to fight)."),
]

DIALOG_TOOLS = [
    _tool("say", "Pick one of YOUR OPTIONS in the conversation.", {"option": {"type": "integer", "description": "Option number."}}, ["option"]),
    _tool("barter", "Open trading with the person you are talking to (not everybody trades)."),
]

TRADE_ITEMS = {"type": "array", "items": {"type": "object", "properties": {"pid": {"type": "integer"}, "qty": {"type": "integer"}}, "required": ["pid", "qty"]}}

BARTER_TOOLS = [
    _tool("trade", "Propose an exchange. It is accepted when the value of what you give is at least the price of what you take. Caps are pid 41: to buy, give caps; to sell, take caps.",
          {"give": dict(TRADE_ITEMS, description="Items from YOUR inventory, e.g. [{\"pid\": 41, \"qty\": 120}]"),
           "take": dict(TRADE_ITEMS, description="Items from THEIR GOODS.")}, ["give", "take"]),
    _tool("stop_trading", "Close the trade screen and go back to the conversation."),
]

STEAL_TOOLS = [
    _tool("take", "Steal one kind of item from THEIR ITEMS. A whole stack is no riskier than one piece; every further move in the same attempt is a little riskier.",
          {"pid": {"type": "integer", "description": "Item pid from THEIR ITEMS."}, "qty": {"type": "integer", "description": "How many (default: all of them)."}}, ["pid"]),
    _tool("plant", "Slip one of YOUR ITEMS into their pockets.",
          {"pid": {"type": "integer", "description": "Item pid from YOUR ITEMS."}, "qty": {"type": "integer"}}, ["pid"]),
    _tool("close_screen", "Stop and step away."),
]

WORLDMAP_TOOLS = [
    _tool("travel_to", "Travel on the world map to a town (by name) or to coordinates. Long trips are made in legs; call again to continue. A trip to a town goes to the next stop of ROUTE only.",
          {"town": {"type": "string"}, "x": {"type": "integer"}, "y": {"type": "integer"}}),
    _tool("enter_location", "Enter the place where you are standing on the world map."),
    _tool("write_note", "Add a lasting note.", {"text": {"type": "string"}}, ["text"]),
]

TOWNMAP_TOOLS = [
    _tool("choose_entrance", "Enter the town through one of the listed entrances.", {"n": {"type": "integer"}}, ["n"]),
    _tool("back_to_world_map", "Go to the world map instead."),
]

MENU_TOOLS = [
    _tool("new_game", "Start a new game."),
    _tool("load_game", "Load a saved game: the latest one, or an older one when the latest leads straight back into trouble (see SAVED GAMES).",
          {"back": {"type": "integer", "description": "0 = the latest save (default), 1 = the one before it, 2 = the oldest."}}),
]

SELECT_TOOLS = [
    _tool("take_character", "Start the game with one of the three ready-made characters.", {"name": {"type": "string", "enum": PREMADE}}, ["name"]),
    _tool("create_character", "Start the game with a character of your own design. Rules: the seven stats (each 1 to 10) must add up to exactly 40; exactly three tag skills (they start 20% higher and grow twice as fast); at most two traits. "
          "Stats: ST strength (melee damage, carry weight), PE perception (ranged accuracy), EN endurance (hit points), CH charisma, IN intelligence (skill points per level, dialog options need 4 or more), AG agility (action points), LK luck (critical hits). "
          "Traits: " + "; ".join("%s = %s" % pair for pair in TRAITS.items()) + ".",
          {"name": {"type": "string", "description": "Up to 32 letters."},
           "special": {"type": "object", "properties": dict((key, {"type": "integer"}) for key in SPECIAL), "required": SPECIAL},
           "tag_skills": {"type": "array", "items": {"type": "string", "enum": SKILLS}, "description": "Exactly three."},
           "traits": {"type": "array", "items": {"type": "string", "enum": list(TRAITS)}, "description": "None, one or two."},
           "gender": {"type": "string", "enum": ["male", "female"]},
           "age": {"type": "integer", "description": "16 to 35."}},
          ["name", "special", "tag_skills"]),
]

BOX_TOOLS = [
    _tool("confirm", "Press Enter / Yes / Done."),
    _tool("cancel", "Press Escape / No."),
]

OTHER_TOOLS = [
    _tool("close_screen", "Close the current screen (Escape)."),
    _tool("press_key", "Press a key: a letter, a digit, or enter, escape, space, up, down, left, right, home, end.", {"key": {"type": "string"}}, ["key"]),
]


def tools_for(obs, combat_by_model=False, standstill=False):
    mode = obs["mode"]
    if mode == "map":
        return MAP_TOOLS
    if mode == "combat":
        if standstill:
            # A fight the code could not get out of: a saved game is a way out too.
            return COMBAT_TOOLS + [tool for tool in MAP_TOOLS if tool["function"]["name"] == "load_game"]
        return COMBAT_TOOLS if combat_by_model else OTHER_TOOLS
    if mode == "dialog":
        return DIALOG_TOOLS
    if mode == "barter":
        return BARTER_TOOLS
    if mode == "loot" and obs.get("steal"):
        return STEAL_TOOLS
    if mode == "worldmap":
        return WORLDMAP_TOOLS
    if mode == "townmap":
        return TOWNMAP_TOOLS
    if mode == "main_menu":
        return MENU_TOOLS
    if mode == "character_select":
        return SELECT_TOOLS
    if mode == "message_box":
        return BOX_TOOLS + OTHER_TOOLS
    return OTHER_TOOLS


def show_ms(cfg, what):
    """How long to let the person watching see `what` happen (0 = no pause)."""
    watch = cfg.get("watch") or {}
    if not watch.get("enabled", True):
        return 0
    return max(0, int(watch.get(what, 0)))


class Outcome:
    def __init__(self, ok, text, ask_strategist=False, note=None):
        self.ok = ok
        self.text = text
        self.ask_strategist = ask_strategist
        self.note = note


def _answer_text(answer):
    if not answer.get("ok"):
        return "FAILED: " + answer.get("error", "unknown error")
    text = "done"
    if answer.get("timeout"):
        text = "still in progress (the action did not finish in time)"
    messages = answer.get("messages") or []
    if messages:
        text += ". Game says: " + " / ".join(messages[-6:])
    return text


def on_count(name, args, obs):
    """What is not done while the game counts the place down in seconds, and
    why: the things that take game time by the half hour. None for the rest."""
    if medic.counted(obs) is None:
        return None
    skill = str(args.get("skill", "")).lower().replace(" ", "_")
    try:
        pid = int(args.get("pid"))
    except (TypeError, ValueError):
        pid = None
    if name == "rest":
        what = "a rest takes hours"
    elif name == "wait":
        what = "waiting is time taken off the count"
    elif name == "use_skill" and skill in ("first_aid", "doctor"):
        what = "First Aid takes %d of those seconds a try, the Doctor skill %d" % (medic.FIRST_AID_SECONDS, medic.DOCTOR_SECONDS)
    elif name == "use_item" and pid in medic.BOOKS:
        what = "reading a book takes hours"
    else:
        return None
    return "NOT DONE: %s." % medic.count_text(obs, what)


def execute(name, args, ctx):
    """Runs one tool call. `ctx` gives access to the bridge, the latest
    observation, the world knowledge and the configuration."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    cfg = ctx["cfg"]

    # A count the game runs in seconds: what takes game time by the half hour
    # would end the game where the character stands.
    refused = on_count(name, args, obs)
    if refused:
        return Outcome(False, refused)

    def call(cmd, **kw):
        answer = bridge.call(cmd, **kw)
        return Outcome(bool(answer.get("ok")), _answer_text(answer))

    def need_int(key):
        value = args.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float, str)):
            return None
        try:
            return int(value)
        except ValueError:
            return None

    if name == "go_to":
        if args.get("id") is not None and need_int("id") is not None:
            target = need_int("id")
            thing = next((item for item in obs.get("critters", []) + obs.get("objects", []) if item["id"] == target), None)
            return walk_to(ctx, target, thing)
        if args.get("tile") is not None and need_int("tile") is not None:
            tile = need_int("tile")
            area_id = next((area["id"] for area in obs.get("areas", []) for exit_info in area.get("exits", []) if exit_info["tile"] == tile), None)
            # A way out that leads to people who attack on sight is not taken
            # without a word.
            # (The way out is a row of hexes of which the state names one:
            # a hex close to it is on the same way.)
            ways = [exit_info for area in obs.get("areas", []) for exit_info in area.get("exits", []) if exit_info.get("to_map") is not None]
            leads = next((exit_info for exit_info in ways if exit_info["tile"] == tile), None)
            if leads is None:
                leads = next((exit_info for exit_info in ways
                              if abs(exit_info["tile"] % 200 - tile % 200) <= 12 and abs(exit_info["tile"] // 200 - tile // 200) <= 12
                              and ctx.get("people") is not None and ctx["people"].enemies_at(exit_info.get("to_map"))), None)
            if leads is not None and ctx.get("people") is not None:
                danger = ctx["people"].way_in(map_index=leads.get("to_map"))
                if danger:
                    return Outcome(False, danger)
            return walk(ctx, {"tile": tile}, area_id)
        if args.get("area"):
            wanted = str(args["area"]).strip().upper()
            world = ctx["world"]
            for area in obs.get("areas", []):
                if world.alias(obs["map"]["file"], obs["map"]["level"], area["id"]).upper() == wanted:
                    if area.get("here"):
                        return Outcome(False, "FAILED: you are already in area %s" % wanted)
                    return walk(ctx, {"tile": area["tile"]}, area["id"])
            return Outcome(False, "FAILED: no area %s on this map" % wanted)
        return Outcome(False, "FAILED: go_to needs id, tile or area")

    if name == "go":
        return call("move_dir", dir=str(args.get("direction", "")), dist=need_int("hexes") or 5)

    if name in ("talk", "use", "search", "pick_up", "attack"):
        target = need_int("id")
        if target is None:
            return Outcome(False, "FAILED: id is required")
        thing = next((item for item in obs.get("critters", []) + obs.get("objects", []) if item["id"] == target), None)
        if name == "use" and obs["mode"] == "map" and thing is not None and thing.get("kind") == "door" and thing.get("lift"):
            return into_lift(ctx, thing)
        if name != "attack" and obs["mode"] == "map" and thing is not None and thing["dist"] > 4:
            reached = walk_to(ctx, target, thing) if name == "talk" else walk(ctx, {"obj": target}, thing.get("area"))
            if not reached.ok and "already next" not in reached.text:
                return Outcome(False, "FAILED: could not get to #%d: %s" % (target, reached.text))
            if bridge.observe(map=False)["mode"] != "map":
                return Outcome(True, "interrupted on the way: " + reached.text)
        extra = {}
        if name == "attack":
            if args.get("aim") and args["aim"] != "torso":
                extra["aim"] = str(args["aim"])
            if args.get("mode"):
                extra["mode"] = str(args["mode"])
        outcome = call({"search": "loot", "pick_up": "loot"}.get(name, name), obj=target, **extra)
        if name == "talk" and outcome.ok:
            # People walk around: if the conversation did not start, try again.
            for _ in range(2):
                current = bridge.observe(map=False)
                if current["mode"] != "map":
                    break
                person = next((critter for critter in current.get("critters", []) if critter["id"] == target), None)
                if person is None or person.get("dead"):
                    break
                outcome = call("talk", obj=target)
                if not outcome.ok:
                    break
            if bridge.observe(map=False)["mode"] == "map":
                return Outcome(False, "FAILED: the conversation did not start (the person may be busy, moving away, or has nothing to say)")
        return outcome

    if name == "use_skill":
        target = need_int("id") or 0
        skill = str(args.get("skill", ""))
        thing = next((item for item in obs.get("critters", []) + obs.get("objects", []) if item["id"] == target), None)
        if target and thing is not None and thing["dist"] > 4 and obs["mode"] == "map":
            walk(ctx, {"obj": target}, thing.get("area"))
        # A roll the game may not let be repeated (a failed repair shuts the
        # broken armour until the skill is much higher): a person saves first.
        known = ctx["knowledge"].thing(thing.get("script")) if ctx.get("knowledge") is not None and thing is not None else None
        one_try = bool(known and known.get("roll") and skill.replace("_", " ") in (known.get("skills") or []))
        if one_try and ctx.get("saves") is not None:
            ctx["saves"].before_risk("before a %s roll on %s that may not be repeatable" % (skill, thing.get("name", "a thing")), bridge.observe())
        answer = bridge.call("use_skill", skill=skill, obj=target)
        if known and known.get("says"):
            # A thing known to answer every try with a line: no line, no try
            # (companions crowd the one hex beside a worktable, and the game
            # then drops the action without a word). Stepped up to again and
            # tried again, a few times.
            for _again in range(4):
                if not answer.get("ok") or answer.get("timeout") or answer.get("messages") or bridge.observe(map=False)["mode"] != "map":
                    break
                bridge.call("wait", ms=700)
                bridge.call("move_to", obj=target)
                answer = bridge.call("use_skill", skill=skill, obj=target)
        outcome = Outcome(bool(answer.get("ok")), _answer_text(answer))
        if answer.get("ok") and not answer.get("timeout") and not answer.get("messages") and target and thing is not None and thing.get("kind") != "critter":
            # The game answers every skill used on a thing with a line. None
            # means the skill was not used at all: the character did not get
            # to it (somebody in the way, no path to the hex beside it).
            outcome.text = ("done, but the game said NOTHING: the skill was most likely not used at all (the character did not reach #%d, or somebody stood "
                            "in the way). Stand next to it (go_to) and use the skill again; this was no failed try." % target)
        elif one_try and outcome.ok:
            outcome.text += (" [a roll that may not be repeatable: if it FAILED and the item is needed, load_game now - the save from before the try is the latest]")
        return outcome

    if name == "use_item":
        # An item that flips a variable things of this level stand by, used
        # while they are down, puts them back up: said once, done when asked
        # again. (A radio that drops a base's force fields raises them at
        # the next use, and a game used it five times running.)
        flip = ctx["knowledge"].flip_back(obs, need_int("pid")) if ctx.get("knowledge") is not None and need_int("pid") is not None else None
        asked = (ctx.get("state") or {}).get("flip_asked") if isinstance(ctx.get("state"), dict) else None
        place = "%s/%s" % ((obs.get("map") or {}).get("file"), (obs.get("map") or {}).get("level"))
        if flip is not None and asked != [need_int("pid"), place]:
            if isinstance(ctx.get("state"), dict):
                ctx["state"]["flip_asked"] = [need_int("pid"), place]
            return Outcome(False, "NOT USED: this item FLIPS game variable %d, and it is %d now - %s %s DOWN at this very moment. Using it now would put %s back "
                                  "UP. Walk on; use it again only after the variable has gone back by itself (a new arrival on this map). If raising them is "
                                  "what you want, call use_item again." % (flip[0], flip[1], ", ".join(flip[2][:3]), "is" if len(flip[2]) == 1 else "are",
                                                                         "it" if len(flip[2]) == 1 else "them"))
        if isinstance(ctx.get("state"), dict) and ctx["state"].get("flip_asked") and flip is None:
            ctx["state"].pop("flip_asked", None)
        return call("use_item", item=need_int("pid"))

    if name == "use_item_on":
        target = need_int("id")
        thing = next((item for item in obs.get("critters", []) + obs.get("objects", []) if item["id"] == target), None) if target is not None else None
        if thing is not None and thing.get("dist", 0) > 4 and obs["mode"] == "map":
            reached = walk(ctx, {"obj": target}, thing.get("area"))
            if not reached.ok and "already next" not in reached.text:
                return Outcome(False, "FAILED: could not get to #%d, so NOTHING WAS USED on it (no try, no roll): %s" % (target, reached.text))
            if bridge.observe(map=False)["mode"] != "map":
                return Outcome(True, "interrupted on the way: " + reached.text)
        answer = bridge.call("use_item_on", item=need_int("pid"), obj=target)
        outcome = Outcome(bool(answer.get("ok")), _answer_text(answer))
        if (answer.get("ok") and not answer.get("timeout") and not answer.get("messages") and thing is not None and thing.get("kind") != "critter"
                and answer.get("mode") in (None, "map")):
            # The game answers every item used on a thing with a line ("That
            # does nothing" at the least). None means the item never touched
            # it: no floor leads next to the thing from where the character
            # stands. "done" for that was read as a try - ten "tries" of a
            # tool on a terminal behind a wall, and a plan built on them.
            return Outcome(False, "FAILED: the game said NOTHING, so the item was NOT USED on #%d at all (no try, no roll): the character did not get "
                                  "next to it - no floor leads there from here, or something stands in the way. go_to(id=%d) tells which; "
                                  "repeating this from here changes nothing." % (target, target))
        return outcome

    if name == "equip":
        return call("equip", item=need_int("pid"))

    if name == "holster_weapon":
        return call("holster")

    if name == "draw_weapon":
        return call("draw")

    if name in ("sneak", "reload", "end_turn", "end_combat"):
        return call(name)

    if name == "reload_weapon":
        return call("reload")

    if name == "barter":
        outcome = call("key", key="b")
        if bridge.observe(map=False)["mode"] != "barter":
            return Outcome(False, "FAILED: this person does not trade. " + outcome.text)
        return Outcome(True, "the trade screen is open")

    if name == "stop_trading":
        return call("key", key="t")

    if name == "trade":
        def encode(items):
            parts = []
            for item in items if isinstance(items, list) else []:
                if isinstance(item, dict) and "pid" in item:
                    parts.append("%d:%d" % (int(item["pid"]), max(1, int(item.get("qty", 1)))))
            return ",".join(parts)

        try:
            give, take = encode(args.get("give")), encode(args.get("take"))
        except (TypeError, ValueError):
            return Outcome(False, "FAILED: give and take must be lists of {pid, qty}")
        # A trader gives no change. A deal that throws value away is not made.
        refusal = trade_loss(obs, args.get("give"), args.get("take"), cfg)
        if refusal:
            return Outcome(False, refusal)
        answer = bridge.call("barter_offer", give=give, take=take, show_ms=show_ms(cfg, "trade_ms") or None)
        if not answer.get("ok"):
            return Outcome(False, "TRADE REFUSED: " + answer.get("error", "?"))
        info = answer.get("info") or {}
        return Outcome(True, "trade done (you gave goods worth %s for goods priced %s). %s" % (info.get("offered", "?"), info.get("asked", "?"), _answer_text(answer)))

    if name == "steal":
        return open_pockets(ctx, need_int("id"))

    if name == "order_companion":
        return order_companion(ctx, need_int("id"), str(args.get("order", "")))

    if name == "create_character":
        return create_character(ctx, args)

    if name in ("give_item", "take_item"):
        return companion_transfer(ctx, need_int("id"), need_int("pid"), need_int("qty"), name == "give_item")

    if name == "drop_item":
        return drop_item(ctx, need_int("pid"), need_int("qty"))

    if name in ("take", "plant"):
        pid = need_int("pid")
        if pid is None:
            return Outcome(False, "FAILED: pid is required")
        return steal_move(ctx, pid, need_int("qty"), name == "plant")

    if name == "examine":
        answer = bridge.call("examine", obj=need_int("id") or -1)
        if not answer.get("ok"):
            return Outcome(False, "FAILED: " + answer.get("error", "?"))
        return Outcome(True, "You see: " + (answer.get("text") or "nothing special"))

    if name == "wait":
        seconds = max(1, min(30, need_int("seconds") or 3))
        return call("wait", ms=seconds * 1000)

    if name == "rest":
        return rest(args, ctx)

    if name in ("save_game", "load_game") and ctx.get("saves") is None:
        # No keeper of saves at hand: still never the game's default slot,
        # which may hold somebody's game, but the first one set aside for us.
        slots = (cfg.get("saves") or {}).get("slots") or [cfg.get("save_slot", 9)]
        return call("save" if name == "save_game" else "load", slot=int(slots[0]))

    if name == "save_game":
        return Outcome(*ctx["saves"].by_model(obs))

    if name == "load_game":
        return Outcome(*ctx["saves"].load(need_int("back") or 0))

    if name == "write_note":
        text = str(args.get("text", "")).strip()
        if not text:
            return Outcome(False, "FAILED: empty note")
        return Outcome(True, "noted", note=text[:240])

    if name == "ask_strategist":
        return Outcome(True, "the strategist will answer", ask_strategist=True, note=None)

    if name == "request_fight":
        return request_fight(need_int("id"), str(args.get("reason", "")), ctx)

    if name == "say":
        option = need_int("option")
        if option is None:
            return Outcome(False, "FAILED: option number is required")
        return call("say", option=option, show_ms=show_ms(cfg, "dialog_ms") or None)

    if name == "travel_to":
        town = None
        if args.get("town"):
            wanted = str(args["town"]).strip().lower()
            town = next((entry for entry in (obs.get("worldmap") or {}).get("towns", [])
                         if entry["name"].lower() == wanted or wanted in entry["name"].lower()), None)
            if town is None:
                return Outcome(False, "FAILED: unknown town %r" % args["town"])
        elif need_int("x") is None or need_int("y") is None:
            return Outcome(False, "FAILED: give a town name or x and y")
        # A walk longer than the water of Vault 13 lasts cannot be finished:
        # the game ends on the road. Code does not start it, however often it
        # is asked.
        hopeless = hopeless_trip(obs, cfg, town, need_int("x"), need_int("y"))
        if hopeless:
            return Outcome(False, hopeless)
        # Fights on the road come uninvited. A character that is not fit for
        # one is told so once; asking again means the risk is accepted.
        state = ctx.get("state")
        problems = combat.road_problems(obs, cfg)
        if problems and state is not None and state["step"] - state.get("road_warned_step", -99) > int((cfg.get("road") or {}).get("warn_again_after", 12)):
            state["road_warned_step"] = state["step"]
            return Outcome(False, "NOT STARTED - not fit for the road: %s. Random encounters cannot be refused, and this is how characters die. "
                                  "Go back into the town (enter_location) and fix it: sell loot, buy stimpaks and ammunition, rest. "
                                  "If it cannot be fixed, call travel_to again to go anyway." % "; ".join(problems))
        # A town where the party was beaten, and would be again by the same
        # opponents: said once, with the odds; asking again goes.
        if town is not None:
            wait = strength.way_in(state, cfg, town["name"])
            if wait:
                return Outcome(False, wait)
        # Country where an ambush on the road was lost is walked in short
        # marches, with a camp before each full day of walking is done (see
        # marches.py): the game rolls for an ambush only then.
        order = {"max_ms": int(cfg.get("travel_leg_ms", 20000))}
        order.update({"town": town["index"]} if town is not None else {"x": need_int("x"), "y": need_int("y")})
        answer, _camps, note = marches.walk(bridge, order, state, cfg)
        return Outcome(bool(answer.get("ok")), _answer_text(answer) + (" (%s)" % note if note else ""))

    if name == "enter_location":
        return call("enter")

    if name == "choose_entrance":
        chosen = next((entrance for entrance in (obs.get("townmap") or {}).get("entrances", []) if entrance.get("n") == (need_int("n") or 0)), None)
        if chosen is not None and ctx.get("people") is not None:
            danger = ctx["people"].way_in(map_base=chosen.get("map"))
            if danger:
                return Outcome(False, danger)
        return call("choose_entrance", n=need_int("n") or 0)

    if name == "back_to_world_map":
        return call("key", key="512")

    if name == "new_game":
        return call("key", key="n")

    if name == "take_character":
        wanted = str(args.get("name", PREMADE[0]))
        for _ in range(4):
            current = bridge.observe(map=False)
            if current["mode"] != "character_select":
                return Outcome(False, "FAILED: the character selection screen is not open")
            if current.get("player", {}).get("name", "").lower() == wanted.lower():
                return call("key", key="t")
            bridge.call("key", key="right")
        return Outcome(False, "FAILED: no such character; choose one of " + ", ".join(PREMADE))

    if name == "confirm":
        return call("key", key="enter")

    if name in ("cancel", "close_screen"):
        return call("key", key="escape")

    if name == "press_key":
        return call("key", key=str(args.get("key", "")))

    return Outcome(False, "FAILED: unknown tool %s" % name)


def hopeless_trip(obs, cfg, town=None, x=None, y=None):
    """Why a walk across the world map is not started, or None: it takes
    longer than Vault 13 has water for, so the game would end on the way."""
    if not (cfg.get("water") or {}).get("refuse_hopeless_trips", True):
        return None
    left = render.water_hours(obs)
    hours = render.trip_hours(obs, town=town, x=x, y=y)
    if left is None or hours is None or hours < left:
        return None
    within = ["%s (%.1f days)" % (entry["name"], entry["hours"] / 24.0) for entry in (obs.get("travel") or {}).get("towns", [])
              if entry.get("known") and 0 < entry.get("hours", 0) < left]
    return ("REFUSED BY CODE: the walk to %s takes %s%.1f days and Vault 13 has water for %.1f: the game would end on the road (GAME OVER, "
            "back at the main menu), as it does at the midnight when the water is gone, wherever you are. Nothing is wrong with travel_to and "
            "asking again changes nothing. Still within reach: %s." % (
                town["name"] if town is not None else "x=%s y=%s" % (x, y), "" if town is not None else "at least ", hours / 24.0, left / 24.0,
                ", ".join(within) or "no town at all"))


def walk_to(ctx, target, thing):
    """Walks up to a thing or a person. The game lets the player talk to a
    person from a few hexes away with nothing solid in between, so where
    nobody can stand next to a living person (the Overseer in his chair, a
    prisoner behind bars) the walk ends on the nearest such hex. The usual
    way, next to the person and through the doors, is always tried first."""
    first = walk(ctx, {"obj": target}, thing.get("area") if thing else None)
    if first.ok or thing is None or not thing.get("can_talk") or thing.get("dead") or "already next" in first.text:
        return first
    if ctx["bridge"].observe(map=False).get("mode") != "map":
        return first
    second = walk(ctx, {"obj": target, "reach": "talk"}, thing.get("talk_area") or thing.get("area"))
    # When neither way works, the answer that names what is in the way is the one to give.
    named = any(mark in first.text for mark in ("LOCKED", "does not open", "could not open", "standing in the way", "companion"))
    return second if second.ok or not named else first


def into_lift(ctx, door):
    """A lift is worked by standing in its car: the panel with the floors
    comes up when the character steps on the floor behind the lift's door.
    Using the door only opens and shuts it, and nothing on the map is a
    button - a person sees the open car and walks in. So `use` on a lift
    door is the whole deed: up to the door, the door opened if it is shut,
    a step into the car."""
    bridge = ctx["bridge"]
    target = door["id"]
    if door["dist"] > 1:
        reached = walk(ctx, {"obj": target}, door.get("area"))
        if not reached.ok and "already next" not in reached.text:
            return Outcome(False, "FAILED: could not get to #%d: %s" % (target, reached.text))
    now = bridge.observe(map=False)
    if now.get("mode") == "elevator":
        return Outcome(True, LIFT_OPEN)
    if now.get("mode") != "map":
        return Outcome(True, "interrupted on the way to the lift: the screen is now '%s'" % now.get("mode"))
    current = next((obj for obj in now.get("objects", []) if obj["id"] == target), None) or door
    said = []
    if not current.get("open"):
        if current.get("locked"):
            return Outcome(False, "FAILED: the lift's door #%d is LOCKED. It opens to a key or to use_skill lockpick (where nobody minds); "
                                  "use it again once it is unlocked." % target)
        after = None
        for _again in range(3):
            step = bridge.call("use", obj=target)
            said += step.get("messages") or []
            # The door swings open a moment after it is used (from next to it
            # the action is over before the door is).
            for _wait in range(8):
                after = next((obj for obj in bridge.observe(map=False).get("objects", []) if obj["id"] == target), None)
                if after is None or after.get("open") or not step.get("ok"):
                    break
                time.sleep(0.2)
            # A blow on the way to the door (a trap in the floor, a field that
            # hurts) stops the character short of it and the door is never
            # touched: that is no door that "does not open" - up to it again.
            if after is None or after.get("open") or not step.get("ok") or bridge.observe(map=False).get("mode") != "map":
                break
            if not any("hit" in str(line).lower() for line in step.get("messages") or []):
                break
            walk(ctx, {"obj": target}, door.get("area"))
        if not step.get("ok") or after is None or not after.get("open"):
            return Outcome(False, "FAILED: the lift's door #%d does not open. Game says: %s" % (target, " / ".join(said) or step.get("error") or "nothing"))
        now = bridge.observe(map=False)
    for floor in current.get("lift") or door.get("lift") or []:
        answer = None
        # The panel comes up on the step INTO the car. A character that
        # already stands there (the panel was closed with escape) is walked
        # out past the door first: a second `use` from inside brought no
        # panel, and the lift was written off as one that does not run.
        stands = (now.get("player") or {}).get("tile")
        reach = max(1, floor.get("radius", 0))
        if stands is not None and current.get("tile") is not None and combat.hexes(stands, floor["tile"]) <= reach:
            outside = sorted((combat.hexes(tile, current["tile"]), tile) for tile in (
                current["tile"] + row * 200 + column for row in range(-6, 7) for column in range(-6, 7))
                if 0 <= tile < 40000 and reach + 2 <= combat.hexes(tile, floor["tile"]) <= reach + 5 and combat.hexes(tile, current["tile"]) <= 4)
            for _far, tile in outside[:16]:
                if bridge.call("move_to", tile=tile).get("ok"):
                    moved = (bridge.observe(map=False).get("player") or {}).get("tile")
                    if moved is not None and combat.hexes(moved, floor["tile"]) > reach:
                        break
            if bridge.observe(map=False).get("mode") == "elevator":
                return Outcome(True, LIFT_OPEN)
        for _leg in range(6):
            answer = bridge.call("move_to", tile=floor["tile"])
            if not answer.get("ok") or answer.get("mode") != "map" or (answer.get("info") or {}).get("arrived", True):
                break
        said += answer.get("messages") or []
        # The panel is put up by the game a moment after the step.
        for _wait in range(10):
            mode = bridge.observe(map=False).get("mode")
            if mode != "map":
                break
            time.sleep(0.2)
        if mode == "elevator":
            return Outcome(True, LIFT_OPEN)
        if mode != "map":
            return Outcome(True, "interrupted in the lift: the screen is now '%s'" % mode)
    return Outcome(False, "FAILED: the character went into the car behind lift door #%d and no panel came up: this lift does not run "
                          "(or not for now). Do not try it again from this side; look for another way.%s" % (
                              target, " Game says: " + " / ".join(said[-4:]) if said else ""))


LIFT_OPEN = ("the lift's door is open, the character stands in the car and the PANEL WITH THE FLOORS IS UP: the screen is now 'elevator'. "
             "press_key the number of the floor to go to.")


NO_FLOOR = ("FAILED: no floor leads to it from the part of this map you can walk, through any door, open or locked%s. Asking again from here "
            "changes nothing. It is not proven out of reach for good: another way into this map (stairs, a ladder, an elevator, another "
            "entrance) may lead to its side.")


def walk(ctx, target, target_area):
    """Walks to a target, opening closed doors that lie on the way."""
    bridge = ctx["bridge"]
    opened = []
    answer = None
    sliding = 0   # tries left to wait for a door another thing has just opened: it is in the way until it has slid aside
    settling = 8  # the same for a door the walk did not open itself, found open on the way with no way through yet
    # A leg cut short on the map screen (a blow from a trap in the floor or
    # from a field that hurts stops the game's walk where it is): walked on,
    # for as long as each try moves the character and the blows stay small.
    cuts, stood, last_tile, hurt = 0, 0, None, None
    health = (ctx.get("obs") or {}).get("player") or {}
    for _ in range(60):
        answer = bridge.call("move_to", **target)
        if answer.get("ok") and answer.get("mode") == "map" and (answer.get("info") or {}).get("cut_short"):
            cuts += 1
            now = (bridge.observe(map=False).get("player") or {})
            stood = stood + 1 if now.get("tile") == last_tile else 0
            last_tile = now.get("tile")
            start_hp, hp, top = health.get("hp"), now.get("hp"), now.get("max_hp") or health.get("max_hp")
            if isinstance(start_hp, int) and isinstance(hp, int) and isinstance(top, int) and top > 0 and (start_hp - hp) * 4 >= top:
                hurt = (start_hp, hp, top)
            if hurt or stood >= 2 or cuts >= 16:
                break
            continue
        if sliding and not answer.get("ok") and answer.get("mode") == "map" and "no path" in answer.get("error", ""):
            # (The game stands still between commands: it is "wait" that lets the door finish sliding.)
            sliding -= 1
            bridge.call("wait", ms=400)
            continue
        sliding = 0
        if answer.get("mode") != "map":
            break  # a fight, a conversation or a new map interrupted the walk
        if answer.get("ok"):
            if (answer.get("info") or {}).get("arrived", True):
                break
            continue  # a long way is walked in legs
        if "already within talking distance" in answer.get("error", ""):
            return Outcome(True, "done: you stand where it can be talked to from. No floor leads next to it, and talk does not need one: "
                           "call talk from here.%s" % (" (opened on the way: %s)" % ", ".join(opened) if opened else ""))
        if "standing in the way" in answer.get("error", ""):
            break  # a person in the way: nothing to open, the caller is told to wait
        if target_area is None and "tile" in target:
            # A bare hex names no part of the map; the game tells which part it lies in.
            target_area = (answer.get("info") or {}).get("target_area") or None
        if "no path" not in answer.get("error", "") or target_area is None or len(opened) >= 4:
            break
        current = bridge.observe(map=False)
        door = _next_door(current, target_area)
        if door is None and settling and _open_chain(current, target_area):
            # Every door on the way stands open and still there is no way: one
            # of them was opened a moment ago (by a hand on the thing that works
            # it) and is still sliding aside. The game stands still between
            # commands, so the walk failed three decisions in a row before a
            # step elsewhere let the door finish.
            settling -= 1
            bridge.call("wait", ms=400)
            continue
        if door is None or door.get("open"):
            break
        if door.get("locked"):
            return Outcome(False, "FAILED: the way is blocked by a LOCKED door: #%d %s (try use_skill lockpick on it, or find a key or another way)" % (door["id"], door["name"]))
        heard = ctx["knowledge"].listener(current, door) if ctx.get("knowledge") is not None else None
        if heard is not None:
            # The door of somebody's quarters: its script tells the owner
            # that it was opened, seen or not, and the owner's script answers.
            # Opened "on the way" to a locker it brought the man of the
            # Brotherhood out six times in one game.
            return Outcome(False, "FAILED: the way leads through #%d %s, and its opening is heard by %s (the game's files), seen or not: he %s. Code does "
                                  "not open such a door on the way. If you were let in there, open it yourself with use(id=%d); otherwise give that "
                                  "room up." % (door["id"], door["name"], heard[0].get("name", "somebody"), ctx["knowledge"].guard_text(heard[1]), door["id"]))
        # Walk up to the door, then open it.
        for _leg in range(20):
            step = bridge.call("move_to", obj=door["id"])
            if not step.get("ok") or (step.get("info") or {}).get("arrived", True) or step.get("mode") != "map":
                break
        if step.get("mode") != "map":
            # A fight or a conversation began on the way to the door: the door
            # has nothing to do with it and is not touched.
            answer = step
            break
        step = bridge.call("use", obj=door["id"])
        if not step.get("ok"):
            return Outcome(False, "FAILED: could not open door #%d %s on the way: %s" % (door["id"], door["name"], step.get("error", "?")))
        after = next((obj for obj in bridge.observe(map=False).get("objects", []) if obj["id"] == door["id"]), None)
        if after is None or not after.get("open"):
            said = " / ".join(step.get("messages") or []) or "nothing"
            how, result = worked_open(ctx, door, said)
            if how == "interrupted":
                answer = result
                break
            if how != "opened":
                return result if how == "failed" else Outcome(
                    False, "FAILED: door #%d %s on the way does not open by hand. Game says: %s" % (door["id"], door["name"], said))
            opened.append(result)
            sliding = 12
            continue
        opened.append("#%d %s" % (door["id"], door["name"]))
    text = _answer_text(answer)
    if answer.get("mode") not in (None, "map") and not (answer.get("info") or {}).get("arrived", True):
        said = " / ".join((answer.get("messages") or [])[-6:])
        text = "INTERRUPTED on the way: the walk did not finish, the screen is now '%s'%s" % (answer["mode"], ". Game says: " + said if said else "")
    elif answer.get("ok") and (answer.get("info") or {}).get("cut_short"):
        said = " / ".join((answer.get("messages") or [])[-4:])
        text = ("NOT THERE YET (%s hexes left): the walk was cut short %d time%s on the way%s%s. Something on this way stops the walk - a blow from "
                "the floor or from a field, or somebody stepping in. %s" % (
                    (answer.get("info") or {}).get("remaining", "?"), cuts, "" if cuts == 1 else "s",
                    " and the blows took HP %d -> %d of %d" % hurt if hurt else "", ". Game says: " + said if said else "",
                    "Heal or take another way before walking on." if hurt else "Call go_to again to walk on."))
    elif answer.get("ok") and not (answer.get("info") or {}).get("arrived", True):
        text = "still on the way (%s hexes left); call go_to again" % (answer.get("info") or {}).get("remaining", "?")
    elif answer.get("ok") and (answer.get("info") or {}).get("talk_spot"):
        text += (". You stopped %s hexes from it: no floor leads next to it, and talk does not need one - it can be talked to from here. "
                 "What needs a touch (use_item_on, use_skill) does not work on it" % (answer.get("info") or {}).get("spot_dist", "a few"))
    elif not answer.get("ok") and "no path" in answer.get("error", "") and "standing in the way" not in answer.get("error", "") and target_area is not None:
        # Say why, so that the same way is not tried over and over.
        current = bridge.observe()
        if current.get("in_game") and current.get("area") and current["area"] != target_area:
            open_ways = reachable_areas(current) or set()
            any_ways = reachable_areas(current, through_locked=True) or set()
            if target_area not in any_ways:
                # Only what is known is said: the map was searched from where
                # the character can walk, and that is not the whole map.
                text = NO_FLOOR % (", and nowhere you can stand is within talking distance of this person (8 hexes with nothing solid between)"
                                   if target.get("reach") == "talk" else "")
            elif target_area not in open_ways:
                text = "FAILED: that place is behind a LOCKED door. Unless the door is yours to open (a key, or nobody near to mind the lockpick), give it up."
    if opened:
        text += " (opened on the way: %s)" % ", ".join(opened)
    if answer.get("ok") and answer.get("mode") == "map" and (answer.get("info") or {}).get("cut_short"):
        return Outcome(False, text)
    return Outcome(bool(answer.get("ok")), text)


def worked_open(ctx, door, said):
    """A door on the way that does not open to a hand, opened the way the
    game's files tell (knowledge/locks.json): from the hex its script wants
    the character to stand on, or by the thing of this level whose script
    works it when a hand is laid on that thing - a bookcase beside a wall
    that slides away. Such a door shuts again by itself in seconds, far
    less than a model takes to answer, so the walk does both in one go.
    Returns ("opened", how), ("failed", the outcome to give: the files name
    a way and it did not work now), ("interrupted", the game's answer) or
    (None, None) when the files tell nothing of this door."""
    bridge, knowledge = ctx["bridge"], ctx.get("knowledge")
    if knowledge is None:
        return None, None

    def is_open():
        for _wait in range(8):
            now = next((obj for obj in bridge.observe(map=False).get("objects", []) if obj["id"] == door["id"]), None)
            if now is not None and now.get("open"):
                return True
            bridge.call("wait", ms=200)   # the game stands still between commands
        return False

    def reach(**where):
        step = {}
        for _leg in range(20):
            step = bridge.call("move_to", **where)
            if not step.get("ok") or (step.get("info") or {}).get("arrived", True) or step.get("mode") != "map":
                break
        return step
    told = []
    for spot in knowledge.hand_hexes(door):
        step = reach(tile=spot)
        if step.get("mode") != "map":
            return "interrupted", step
        if not step.get("ok"):
            continue
        step = bridge.call("use", obj=door["id"])
        if step.get("mode") not in (None, "map"):
            return "interrupted", step
        if is_open():
            return "opened", "#%d %s (from hex %d, where its script lets a hand open it)" % (door["id"], door["name"], spot)
    current = bridge.observe(map=False)
    for other, _does, _where in knowledge.workers(current, door, by_hand=True):
        if knowledge.listener(current, other) is not None or knowledge.watcher(current, other.get("tile")) is not None:
            continue   # somebody's: not touched on the way anywhere
        step = reach(obj=other["id"])
        if step.get("mode") != "map":
            return "interrupted", step
        if not step.get("ok") and "already" not in step.get("error", ""):
            continue
        step = bridge.call("use", obj=other["id"])
        if step.get("mode") not in (None, "map"):
            return "interrupted", step
        if is_open():
            return "opened", "#%d %s (by a hand on #%d %s: its script works that door)" % (door["id"], door["name"], other["id"], other["name"])
        told.append("#%d %s, used just now, answered: %s" % (other["id"], other["name"], " / ".join(step.get("messages") or []) or "nothing"))
    if not told:
        return None, None
    return "failed", Outcome(False, "FAILED: door #%d %s on the way does not open by hand (Game says: %s). The game's files: it is worked by a hand on %s. "
                                    "What that thing's script answers to comes first - its line on the page says which skill (use_skill on it); after that, "
                                    "walk again and code opens the door through it." % (door["id"], door["name"], said, "; ".join(told)))


def _door_chain(obs, target_area):
    """The doors on the shortest chain of areas from here to `target_area`,
    or None when no chain of doors leads there. A chain without a locked
    door is taken before one with."""
    here = obs.get("area")
    if not here or here == target_area:
        return None
    for through_locked in (False, True):
        doors = [obj for obj in obs.get("objects", []) if obj["kind"] == "door" and len(obj.get("connects", [])) >= 2
                 and (through_locked or not obj.get("locked"))]
        frontier = [(here, [])]
        seen = {here}
        while frontier:
            area, chain = frontier.pop(0)
            if area == target_area:
                return chain
            for door in doors:
                if area in door["connects"]:
                    for other in door["connects"]:
                        if other not in seen:
                            seen.add(other)
                            frontier.append((other, chain + [door]))
    return None


def _next_door(obs, target_area):
    """First door still shut on the shortest chain of areas from here to
    `target_area`: the game's own walk goes through the open ones."""
    return next((door for door in _door_chain(obs, target_area) or [] if not door.get("open")), None)


def _open_chain(obs, target_area):
    """True when doors lead from here to `target_area` and every one of
    them stands open: the game's walk should find a way through."""
    chain = _door_chain(obs, target_area)
    return bool(chain) and all(door.get("open") for door in chain)


def trade_loss(obs, give, take, cfg):
    """Why a proposed exchange is a bad one, or None. What is given beyond
    the price of what is taken is simply lost."""
    settings = cfg.get("trade") or {}
    if not settings.get("guard", True):
        return None
    barter = obs.get("barter") or {}
    values = dict((item["pid"], item.get("value", 0)) for item in (obs.get("player") or {}).get("inventory", []))
    prices = dict((item["pid"], item.get("price", 0)) for item in barter.get("goods", []))

    def total(items, table):
        amount = 0
        for item in items if isinstance(items, list) else []:
            if isinstance(item, dict) and "pid" in item:
                amount += table.get(int(item["pid"]), 0) * max(1, int(item.get("qty", 1)))
        return amount

    try:
        offered, asked = total(give, values), total(take, prices)
    except (TypeError, ValueError):
        return None
    lost = offered - asked
    if lost <= max(int(settings.get("max_loss", 25)), asked * float(settings.get("max_loss_share", 0.15))):
        return None
    their_caps = sum(item.get("qty", 0) for item in barter.get("goods", []) if item["pid"] == 41)
    return ("TRADE NOT MADE (code): you would give goods worth %d for goods priced %d, throwing %d away - a trader gives no change. "
            "Take more in return (this trader has %d caps; goods worth having count too: stimpaks, ammunition, armor), or give less and "
            "keep the rest for a trader with more money." % (offered, asked, lost, their_caps))


def reachable_areas(obs, through_locked=False):
    """Areas of the map that can be walked to from where the character
    stands, going through doors (not through locked ones unless asked)."""
    here = obs.get("area")
    if not here:
        return None
    doors = [obj for obj in obs.get("objects", []) if obj["kind"] == "door" and len(obj.get("connects", [])) >= 2
             and (through_locked or not obj.get("locked"))]
    seen = {here}
    frontier = [here]
    while frontier:
        area = frontier.pop()
        for door in doors:
            if area in door["connects"]:
                for other in door["connects"]:
                    if other not in seen:
                        seen.add(other)
                        frontier.append(other)
    return seen


def settlement(obs):
    """True where people live: somebody one can talk to who is not an enemy."""
    return any(critter.get("can_talk") and not critter.get("hostile") and not critter.get("dead") and not critter.get("party_member")
               for critter in obs.get("critters", []))


def _critter(obs, target_id):
    return next((critter for critter in obs.get("critters", []) if critter["id"] == target_id), None)


def open_pockets(ctx, target_id, from_behind=True):
    """Gets into position and opens the pickpocket window on a person."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    person = _critter(obs, target_id)
    if person is None:
        return Outcome(False, "FAILED: no person with that id")
    if person.get("dead"):
        return Outcome(False, "FAILED: it is dead; use search")
    if obs["combat"].get("active"):
        return Outcome(False, "FAILED: not possible during combat")

    # Being caught can turn the whole town hostile: a person saves first.
    if ctx.get("saves") is not None and not person.get("party_member"):
        ctx["saves"].before_risk("before picking the pockets of %s" % person.get("name", "someone"), obs)

    # From behind the victim notices far less often.
    behind = person.get("behind_tile")
    if from_behind and behind is not None and obs["player"].get("tile") != behind:
        for _ in range(20):
            step = bridge.call("move_to", tile=behind)
            if not step.get("ok") or (step.get("info") or {}).get("arrived", True) or step.get("mode") != "map":
                break
    elif person["dist"] > 4:
        walk(ctx, {"obj": target_id}, person.get("area"))
    if bridge.observe(map=False)["mode"] != "map":
        return Outcome(True, "interrupted on the way")

    answer = bridge.call("use_skill", skill="steal", obj=target_id)
    current = bridge.observe(map=False)
    pockets = current.get("steal")
    if current["mode"] != "loot" or not pockets:
        return Outcome(False, "FAILED: could not get at their pockets. " + _answer_text(answer))
    position = "you are in front of them, which makes it riskier" if pockets.get("from_front") else "you are behind them"
    return Outcome(True, "the pockets of %s are open (%s): %d kinds of items" % (pockets.get("target", "?"), position, len(pockets.get("their_items", []))))


def steal_move(ctx, pid, qty, planting):
    """One item across in the open pickpocket window."""
    bridge = ctx["bridge"]
    pockets = ctx["obs"].get("steal") or {}
    side = pockets.get("your_items" if planting else "their_items", [])
    item = next((entry for entry in side if entry["pid"] == pid), None)
    if item is None:
        return Outcome(False, "FAILED: no item with pid %s in %s" % (pid, "YOUR ITEMS" if planting else "THEIR ITEMS"))
    amount = item["qty"] if not qty or qty < 1 else min(qty, item["qty"])

    answer = bridge.call("steal_plant" if planting else "steal_take", pid=pid, qty=amount, show_ms=show_ms(ctx.get("cfg") or {}, "steal_ms") or None)
    if not answer.get("ok"):
        return Outcome(False, "FAILED: " + answer.get("error", "?"))
    info = answer.get("info") or {}
    said = " / ".join(answer.get("messages") or [])
    if info.get("caught"):
        return Outcome(False, "CAUGHT %s %s! %s" % ("planting" if planting else "stealing", item["name"], said))
    if not info.get("moved"):
        return Outcome(False, "FAILED: there is no room for it (too heavy or too bulky). " + said)
    return Outcome(True, "%s %dx %s unnoticed. %s" % ("planted" if planting else "stole", info["moved"], item["name"], said))


def drop_item(ctx, pid, qty):
    """Leaves a thing on the ground - after the two better ways with it were
    named (see spare.py) - and writes the place down."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    state = ctx.get("state")
    if pid is None:
        return Outcome(False, "FAILED: pid is required")
    if obs.get("mode") != "map" or obs["combat"].get("active"):
        return Outcome(False, "FAILED: things are left on the ground on a map, outside a fight")
    item = next((entry for entry in obs["player"].get("inventory", []) if entry["pid"] == pid and not entry.get("equipped")), None)
    if item is None:
        return Outcome(False, "FAILED: you do not carry that item in the bag (what is in the hands or worn is not dropped; caps never)")
    if pid == 41:
        return Outcome(False, "FAILED: money is not left on the ground")
    qty = max(1, min(int(qty or 1), int(item.get("qty", 1) or 1)))
    if state is not None:
        go_on, text = spare.ask(state, ctx["cfg"], obs, item, qty)
        if not go_on:
            return Outcome(False, text)
    answer = bridge.call("drop", item=pid, qty=qty)
    if not answer.get("ok"):
        if "unknown command" in str(answer.get("error")):
            return Outcome(False, "FAILED: this game cannot leave things on the ground yet. give_item it to a companion, or sell it to a trader.")
        return Outcome(False, "FAILED: " + answer.get("error", "?"))
    count = int(answer.get("dropped", qty))
    tile = answer.get("tile", obs["player"].get("tile"))
    where = ""
    if state is not None:
        entry = spare.dropped(state, obs, item, count, tile)
        where = " (%s level %d, tile %s)" % (entry["map"], entry["level"], entry["tile"])
    return Outcome(True, "left %dx %s on the ground here%s: written down under THINGS LEFT BEHIND, to be fetched and sold when the party passes by "
                   "with room in the bag. You carry %s lbs now." % (count, item.get("name", "item"), where, answer.get("carry_weight", "?")))


def companion_transfer(ctx, target_id, pid, qty, giving):
    """Moves an item between the character and a companion. Done through the
    pickpocket window, where a companion never objects."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    person = _critter(obs, target_id)
    if person is None or person.get("dead"):
        return Outcome(False, "FAILED: no living companion with that id")
    if not person.get("party_member"):
        return Outcome(False, "FAILED: #%d %s is not your companion (for strangers use steal, or trade in a conversation)" % (target_id, person["name"]))
    if pid is None:
        return Outcome(False, "FAILED: pid is required")

    opened = open_pockets(ctx, target_id, from_behind=False)
    if not opened.ok or bridge.observe(map=False)["mode"] != "loot":
        return Outcome(False, "FAILED: could not reach %s. %s" % (person["name"], opened.text))

    pockets = bridge.observe(map=False).get("steal") or {}
    outcome = steal_move(dict(ctx, obs={"steal": pockets}), pid, qty, giving)
    for _ in range(3):
        if bridge.observe(map=False)["mode"] != "loot":
            break
        bridge.call("key", key="escape")
    if outcome.ok:
        outcome.text = outcome.text.replace("planted", "gave %s" % person["name"]).replace("stole", "took from %s" % person["name"]).replace(" unnoticed", "")
    elif not giving and "no room" in outcome.text:
        player = obs.get("player") or {}
        thing = next((item for item in person.get("carries") or [] if item.get("pid") == pid), None)
        if thing is not None:
            outcome.text += " (You carry %d of %d lbs and one %s weighs %d: drop_item or give_item what you can spare, then take it with qty 1.)" % (
                player.get("carry_weight", 0), player.get("carry_max", 0), thing.get("name", "of it"), thing.get("weight", 0))
    return outcome


def check_character(spec):
    """Why a character design cannot be built, or None. Returns the cleaned
    design as the second value."""
    special = spec.get("special")
    if not isinstance(special, dict):
        return "special must give the seven stats: " + ", ".join(SPECIAL), None
    values = {}
    lookup = dict((str(key).upper()[:2], value) for key, value in special.items())
    for key in SPECIAL:
        try:
            values[key] = int(lookup[key])
        except (KeyError, TypeError, ValueError):
            return "special lacks %s" % key, None
        if not 1 <= values[key] <= 10:
            return "%s must be between 1 and 10" % key, None
    if sum(values.values()) != 40:
        return "the seven stats must add up to exactly 40; these add up to %d" % sum(values.values()), None

    tags = [str(tag).strip().lower().replace(" ", "_") for tag in spec.get("tag_skills") or []]
    if len(tags) != 3 or len(set(tags)) != 3 or any(tag not in SKILLS for tag in tags):
        return "tag_skills must be three different skills out of: " + ", ".join(SKILLS), None

    traits = []
    for trait in spec.get("traits") or []:
        wanted = "".join(ch for ch in str(trait).lower() if ch.isalnum())
        match = next((name for name in TRAITS if "".join(ch for ch in name.lower() if ch.isalnum()) == wanted), None)
        if match is None:
            return "unknown trait %r; the traits are: %s" % (trait, ", ".join(TRAITS)), None
        traits.append(match)
    if len(traits) > 2 or len(set(traits)) != len(traits):
        return "at most two different traits", None

    name = "".join(ch for ch in str(spec.get("name") or "").strip() if 32 <= ord(ch) < 127)[:32]
    if not name:
        return "a name in plain letters is required", None
    gender = str(spec.get("gender") or "male").lower()
    if gender not in ("male", "female"):
        gender = "male"
    try:
        age = max(16, min(35, int(spec.get("age") or 25)))
    except (TypeError, ValueError):
        age = 25
    return None, {"name": name, "special": values, "tag_skills": tags, "traits": traits, "gender": gender, "age": age}


def create_character(ctx, spec):
    """Builds a character of one's own on the creation screen and starts the game."""
    bridge = ctx["bridge"]
    problem, design = check_character(spec if isinstance(spec, dict) else {})
    if problem:
        return Outcome(False, "FAILED: " + problem)

    current = bridge.observe(map=False)
    if current["mode"] == "character_select":
        bridge.call("key", key="c")
        current = bridge.observe(map=False)
    if current["mode"] != "character_editor":
        return Outcome(False, "FAILED: the character creation screen did not open (this works from the character selection screen)")

    answer = bridge.call("create_character", name=design["name"], tags=",".join(design["tag_skills"]), traits=",".join(design["traits"]),
                         gender=design["gender"], age=design["age"], show_ms=show_ms(ctx.get("cfg") or {}, "character_ms") or None, **design["special"])
    text = "%s: %s; tag skills %s; traits %s" % (design["name"], " ".join("%s %d" % (key, design["special"][key]) for key in SPECIAL),
                                                ", ".join(design["tag_skills"]), ", ".join(design["traits"]) or "none")
    if not answer.get("ok"):
        # Back to the selection screen, so that another try starts clean.
        bridge.call("key", key="escape")
        return Outcome(False, "FAILED: %s" % answer.get("error", "?"))
    after = bridge.observe(map=False)
    if after["mode"] in ("character_editor", "message_box"):
        said = " ".join((after.get("message_box") or {}).get("body", []))
        for _ in range(3):
            if bridge.observe(map=False)["mode"] == "character_select":
                break
            bridge.call("key", key="escape")
        return Outcome(False, "FAILED: the game did not accept the character. %s" % said)
    return Outcome(True, "character created (%s). %s" % (text, _answer_text(answer)))


def order_companion(ctx, target_id, order):
    """Gives a companion an order by leading the conversation to the line
    that means it. The lines differ from companion to companion, so they are
    found by what they say."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    cfg = ctx.get("cfg") or {}
    person = _critter(obs, target_id)
    if person is None or person.get("dead"):
        return Outcome(False, "FAILED: no living companion with that id")
    if not person.get("party_member"):
        return Outcome(False, "FAILED: #%d %s is not your companion" % (target_id, person["name"]))
    if order not in ORDERS:
        return Outcome(False, "FAILED: unknown order; the orders are: " + ", ".join(sorted(ORDERS)))
    wanted = ORDERS[order]["say"]
    menus = ORDERS[order]["menu"]
    # A line that gives some other order is never taken as a way to a menu.
    other_orders = [phrase for name, entry in ORDERS.items() if name != order for phrase in entry["say"]]

    started = execute("talk", {"id": target_id}, ctx)
    if bridge.observe(map=False)["mode"] != "dialog":
        return Outcome(False, "FAILED: %s does not talk (%s). Animals take no orders." % (person["name"], started.text))

    def pick(options, phrases):
        for phrase in phrases:
            for option in options:
                if phrase in option["text"].lower():
                    return option
        return None

    said = []
    given = False
    menus_entered = 0
    for _ in range(8):
        current = bridge.observe(map=False)
        if current["mode"] != "dialog":
            break
        dialog = current.get("dialog") or {}
        options = dialog.get("options") or []
        if dialog.get("reply"):
            said.append("%s: %s" % (person["name"], dialog["reply"].strip()[:160]))
        if not options:
            break
        choice = None if given else pick(options, wanted)
        if choice is not None:
            given = True
        elif given:
            # The order is given: take the line that ends the conversation.
            choice = options[-1] if len(options) > 1 else options[0]
        else:
            candidates = [option for option in options if not any(phrase in option["text"].lower() for phrase in other_orders)]
            choice = pick(candidates, menus) if menus_entered < 2 else None
            if choice is None:
                return Outcome(False, "FAILED: %s has no line for the order %r here. The conversation is open: look at YOUR OPTIONS and pick yourself, or end it. So far: %s" % (
                    person["name"], order, " / ".join(said[-3:])))
            menus_entered += 1
        said.append("You: " + choice["text"].lstrip("* ").strip()[:120])
        bridge.call("say", option=choice["n"], show_ms=show_ms(cfg, "dialog_ms") or None)

    if not given:
        return Outcome(False, "FAILED: the order %r was not given. %s" % (order, " / ".join(said[-4:])))
    still_open = bridge.observe(map=False)["mode"] == "dialog"
    return Outcome(True, "order %r given to %s%s. %s" % (order, person["name"], " (the conversation is still open)" if still_open else "", " / ".join(said[-5:])))


def rest(args, ctx):
    """Drives the Pip-Boy alarm clock: open it, pick a duration, close it."""
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    if not (obs.get("map") or {}).get("can_rest_here", False):
        return Outcome(False, "FAILED: you cannot rest here (enemies nearby, or resting is not allowed on this map)")
    # On a countdown the game runs in seconds a rest is the end of the game
    # (asked here too, for the rest code takes by itself: the night in a town).
    if medic.counted(obs) is not None:
        return Outcome(False, "NOT DONE: %s." % medic.count_text(obs, "a rest takes hours"))
    # The dose of a radioactive place comes by the minute: one hour of rest
    # in the Glow added 1114 to the count, and 1000 at midnight is death.
    if medic.hot_here(obs):
        return Outcome(False, "NOT DONE: this place is radioactive, and time spent here is radiation taken (an hour of rest in such a place has cost over 1000). "
                              "Leave the place first; hit points are restored here with stimpaks, which take no time.")

    until = {"morning": 8, "noon": 9, "evening": 10, "midnight": 11, "healed": 12}
    if args.get("until") in until:
        choice = until[args["until"]]
        label = "until " + args["until"]
    else:
        try:
            hours = max(1, min(6, int(args.get("hours") or 1)))
        except (TypeError, ValueError):
            hours = 1
        choice = 1 + hours
        label = "%d hour(s)" % hours

    before = obs["time"]["ticks"]
    hp_before = obs["player"]["hp"]
    # 'z' opens the alarm clock; 510 + n is the n-th line of its list.
    bridge.call("keys", keys="z,%d" % (510 + choice), delay=900)

    # Any key interrupts a rest, so wait until the clock stops running before
    # closing the Pip-Boy.
    last = bridge.observe(map=False)
    for _ in range(90):
        if last["mode"] != "pipboy" or not last.get("in_game"):
            break
        bridge.call("wait", ms=1000)
        current = bridge.observe(map=False)
        if not current.get("in_game") or current["time"]["ticks"] - last["time"]["ticks"] < 600:
            last = current
            break
        last = current

    # Close the Pip-Boy. When the game ended during the rest (Vault 13 out of
    # water at midnight) there is nothing left to close: the screen is the
    # main menu by then, and Escape there closes the whole program.
    for _ in range(6):
        current = bridge.observe(map=False)
        if current["mode"] == "map" or not current.get("in_game"):
            break
        bridge.call("key", key="enter" if current["mode"] == "message_box" else "escape")
    current = bridge.observe(map=False)
    if not current.get("in_game"):
        return Outcome(False, "FAILED: the rest was cut short, the game is no longer in play")
    hours_passed = (current["time"]["ticks"] - before) / 36000.0
    if hours_passed < 0.1:
        return Outcome(False, "FAILED: the game did not let you rest")
    return Outcome(True, "rested %s: %.1f hours passed, HP %d -> %d" % (label, hours_passed, hp_before, current["player"]["hp"]))


def request_fight(target_id, reason, ctx):
    bridge = ctx["bridge"]
    obs = ctx["obs"]
    cfg = ctx["cfg"]
    log = ctx["log"]

    target = next((critter for critter in obs.get("critters", []) if critter["id"] == target_id), None)
    if target is None:
        return Outcome(False, "FAILED: no critter with that id")
    if target.get("dead"):
        return Outcome(False, "FAILED: it is already dead")
    if target.get("party_member"):
        return Outcome(False, "FAILED: that is your companion")

    # Everybody on its side who notices the fight will join.
    firsts, others = combat.fight_group(obs, [target], cfg)
    opponents = firsts + others
    win, death, weapon = combat.estimate(obs, opponents)
    odds = "win %d%%, death %d%% against %d opponent(s) [%s], using %s" % (
        round(win * 100), round(death * 100), len(opponents), ", ".join(sorted(set(c["name"] for c in opponents))), weapon["name"])
    friends = combat.companions(obs)
    if friends:
        odds += ", with %s at your side" % ", ".join(c["name"] for c in friends)
    log("    fight check: " + odds)

    if win <= death or win < float(cfg.get("min_win_chance", 0.5)):
        return Outcome(False, "FIGHT DENIED by the safety check: " + odds + ". Get stronger, heal, find a better weapon, or avoid it.")

    # Where the character has died before, a doubtful fight is not asked for
    # again: one death may be bad luck, the same gamble taken once more in
    # the same place is how a game ends there (the four guards of a town
    # killed the character at "70%", and again at "57%").
    state = ctx.get("state") or {}
    place = (state.get("last_place") or [None])[0]
    # (On the map of a town: the maps of the road are shared by every
    # encounter of a kind of country, and a death on one says nothing of the next.)
    died_here = len((state.get("deaths") or {}).get(place) or []) if place and (obs.get("map") or {}).get("town") else 0
    floor = float(cfg.get("min_win_where_died", 0.8))
    if died_here and win < floor:
        return Outcome(False, "FIGHT DENIED by the safety check: " + odds + ". The character has already died %d time(s) in this place: here a fight is taken only when "
                              "it is as good as won (win %d%% or more), not on a gamble. Get stronger first - a level, better armour, a weapon a companion can really "
                              "use, both companions at your side and healed - or leave these opponents alone." % (died_here, round(floor * 100)))

    # A person saves before a fight that may well be lost.
    saves = ctx.get("saves")
    if saves is not None and saves.doubtful(win):
        saves.before_risk("before a doubtful fight with %s (win %d%%)" % (target["name"], round(win * 100)), obs)

    # A weak opponent is not worth ammunition: when the fight is as good as
    # won hand to hand, it is opened and fought that way.
    by_hand = combat.hand_to_hand(obs, opponents, trials=200) if cfg.get("save_ammo", True) and weapon.get("ranged") else None
    if by_hand is not None:
        hand_win, hand_death, hand_weapon = by_hand
        if hand_win >= float(cfg.get("save_ammo_win", 0.95)) and hand_death <= float(cfg.get("save_ammo_death", 0.02)):
            log("    fight check: a weak opponent - no shooting, %s is enough (win %d%%)" % (hand_weapon["name"], round(hand_win * 100)))
            weapon = hand_weapon

    # Free before the fight starts: the right weapon in hand.
    holding = (obs["player"].get("attack") or {}).get("with", "unarmed")
    if weapon["pid"] is not None and weapon["name"] != holding:
        bridge.call("equip", item=weapon["pid"])
    elif weapon["pid"] is None and holding != "unarmed":
        bridge.call("unequip")

    # Close in until the first attack is possible (a long way is walked in legs).
    for _ in range(12):
        current = bridge.observe(map=False)
        if current["mode"] != "map":
            break
        fresh = next((critter for critter in current.get("critters", []) if critter["id"] == target_id), None)
        if fresh is None or fresh.get("dead"):
            return Outcome(False, "FAILED: the target is gone")
        if fresh.get("shot") == "ok" and (fresh.get("to_hit", 0) >= int(cfg.get("min_to_hit", 35)) or fresh["dist"] <= 1):
            break
        step = bridge.call("move_to", obj=target_id)
        if not step.get("ok"):
            break

    # The opening attack is made the same way as every later one: plain,
    # aimed or a burst, whichever promises the most.
    how = {}
    current = bridge.observe(map=False)
    fresh = next((critter for critter in current.get("critters", []) if critter["id"] == target_id), None)
    if fresh is not None and current["mode"] == "map":
        plan = combat.choose_attack(current["player"], fresh, current["player"].get("ap_max", 6), cfg)
        if plan and plan.get("mode"):
            how["mode"] = plan["mode"]
        if plan and plan.get("aim"):
            how["aim"] = plan["aim"]
    answer = bridge.call("attack", obj=target_id, **how)
    if not answer.get("ok"):
        return Outcome(False, "Fight was approved (" + odds + ") but the attack could not start: " + answer.get("error", "?"))
    combat.fight_was_asked_for()
    return Outcome(True, "FIGHT APPROVED (" + odds + "). " + _answer_text(answer))
