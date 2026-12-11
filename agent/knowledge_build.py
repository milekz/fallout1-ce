#!/usr/bin/env python3
"""Builds the offline knowledge base from the game's own files.

    python3 agent/knowledge_build.py              dialogs and maps
    python3 agent/knowledge_build.py --maps-only     only the atlas of maps
    python3 agent/knowledge_build.py --dialogs-only  only the dialogs

It starts the game in agent mode, reads every dialog script (.int) and its
texts (.msg) through the game's file system, and writes
agent/knowledge/dialogs.json: for each dialog option, what it requires and
what the script behind it may do; and agent/knowledge/catalog.json: the
armour and the weapons of the game from its item files, with the people in
whose conversations each is handed over. Then it loads every map and writes
agent/knowledge/maps.json: where the exits lead, who lives there.

The game it starts works in a throwaway folder of its own, with its own copy
of the application. The engine keeps the state of every visited map as a file
in its working folder, so loading all maps in the folder of a game in progress
would wreck that game. Before anything else the script checks that the game
really works in the throwaway folder, and stops if it does not.

The analysis is static. It reads the bytecode of the procedure an option
leads to and lists the effects found there; which of them really happen can
depend on rolls and conditions the analysis does not evaluate, so every effect
is a possibility, not a promise. One case is followed through: a line whose
procedure rolls a skill or a stat once and goes one of two ways. For it the
roll is written down with what follows when it passes and when it fails, so
that the line is not mistaken for one that always ends the same way.
"""

import argparse
import base64
import json
import os
import re
import shutil
import struct
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import bridge as bridge_module  # noqa: E402

PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC = 0xC001, 0x9001, 0xA001, 0x9801
OP_CALL = 0x8005
OP_JUMP, OP_IF, OP_NOT, OP_NEGATE = 0x8004, 0x802F, 0x8045, 0x8046
# A count compared with a number (how many of an item the character carries):
# opcode -> whether the test holds for a count of 0 and for a count of 1.
COMPARE = {0x8033: lambda a, b: a == b, 0x8034: lambda a, b: a != b, 0x8035: lambda a, b: a <= b,
           0x8036: lambda a, b: a >= b, 0x8037: lambda a, b: a < b, 0x8038: lambda a, b: a > b}
MOODS = {49: "good", 51: "bad"}  # the way a line is said (50 is neutral)

SKILLS = ["small guns", "big guns", "energy weapons", "unarmed", "melee weapons", "throwing", "first aid", "doctor", "sneak",
          "lockpick", "steal", "traps", "science", "repair", "speech", "barter", "gambling", "outdoorsman"]
STATS = ["Strength", "Perception", "Endurance", "Charisma", "Intelligence", "Agility", "Luck"]

# name -> (number of arguments, pushes a result)
OPS = {
    "give_exp_points": (1, False), "set_global_var": (2, False), "global_var": (1, True), "set_map_var": (2, False), "map_var": (1, True),
    "set_local_var": (2, False), "local_var": (1, True), "add_obj_to_inven": (2, False), "add_mult_objs_to_inven": (3, False),
    "rm_obj_from_inven": (2, False), "rm_mult_objs_from_inven": (3, True), "item_caps_adjust": (2, False), "item_caps_total": (1, True),
    "roll_vs_skill": (3, True), "do_check": (3, True), "has_skill": (2, True), "get_critter_stat": (2, True), "is_success": (1, True),
    "is_critical": (1, True), "attack": (8, False), "attack_setup": (2, False), "kill_critter": (2, False), "critter_damage": (2, False),
    "critter_injure": (2, False), "critter_heal": (2, False), "poison": (2, False), "radiation_inc": (2, False), "radiation_dec": (2, False),
    "party_add": (1, False), "party_remove": (1, False), "gdialog_barter": (1, False), "gdialog_set_barter_mod": (1, False),
    "load_map": (2, False), "world_map": (0, False), "town_map": (0, False), "game_time_advance": (1, False), "dialogue_reaction": (1, False),
    "reaction_influence": (3, True), "reaction_roll": (3, True), "critter_mod_skill": (3, True), "set_critter_stat": (3, True),
    "gsay_reply": (2, False), "gsay_message": (3, False), "gsay_option": (4, False), "giq_option": (5, False), "gsay_start": (0, False),
    "gsay_end": (0, False), "start_gdialog": (5, False), "end_dialogue": (0, False), "obj_is_carrying_obj_pid": (2, True),
    "create_object_sid": (4, True), "destroy_object": (1, False), "display_msg": (1, False), "float_msg": (3, False), "message_str": (2, True),
    "self_obj": (0, True), "dude_obj": (0, True), "source_obj": (0, True), "target_obj": (0, True), "game_time": (0, True),
    "game_time_hour": (0, True), "cur_map_index": (0, True), "has_trait": (3, True), "random": (2, True), "get_pc_stat": (1, True),
    "difficulty_level": (0, True), "combat_difficulty": (0, True), "elevation": (1, True), "obj_pid": (1, True), "tile_num": (1, True),
    "play_gmovie": (1, False), "endgame_slideshow": (0, False), "endgame_movie": (0, False), "terminate_combat": (0, False),
    "game_ticks": (1, True), "add_timer_event": (3, False),
}


def opcode_names():
    names = {}
    source = open(os.path.join(ROOT, "src", "int", "support", "intextra.cc"), encoding="latin-1").read()
    for code, name in re.findall(r"interpretAddFunc\((0x[0-9A-Fa-f]+), op_([a-z_0-9]+)\)", source):
        names[int(code, 16)] = name
    return names


def gvar_names():
    names = {}
    index = 0
    for line in open(os.path.join(ROOT, "src", "game", "game_vars.h")):
        match = re.match(r"\s*(GVAR_[A-Za-z0-9_]+)\s*(?:=\s*(\d+))?\s*,", line)
        if match:
            if match.group(2):
                index = int(match.group(2))
            names[index] = match.group(1)[5:].lower()
            index += 1
    return names


class Script:
    def __init__(self, data, names):
        self.data = data
        self.names = names
        count = struct.unpack(">i", data[42:46])[0]
        if count < 0 or count > 2000:
            raise ValueError("not a script")
        self.identifiers = 46 + 24 * count
        identifier_size = struct.unpack(">i", data[self.identifiers:self.identifiers + 4])[0]
        self.strings = self.identifiers + 4 + identifier_size
        self.procs = []
        for index in range(count):
            base = 46 + 24 * index
            name_offset, _flags, _time, _cond, body, _args = struct.unpack(">6i", data[base:base + 24])
            self.procs.append({"index": index, "name": self.cstring(self.identifiers + name_offset), "body": body})
        bodies = sorted(set(proc["body"] for proc in self.procs if proc["body"] > 0))
        for proc in self.procs:
            later = [body for body in bodies if body > proc["body"]]
            proc["end"] = later[0] if later else len(data)

    def cstring(self, offset):
        if offset < 0 or offset >= len(self.data):
            return ""
        end = self.data.find(b"\0", offset)
        return self.data[offset:end if end != -1 else offset].decode("latin-1")

    def analyse(self, proc):
        """Linear pass over one procedure with a toy stack for constants.

        A roll of a skill or a stat that an `if` tests at once is followed
        into its two branches: `rolls` says which procedure is called when
        the roll passes and which when it fails. That is how most lines of a
        conversation that can go either way are written."""
        info = {"effects": [], "calls": [], "reply": None, "options": [], "ends": False, "mood": None, "rolls": []}
        if proc["body"] <= 0:
            return info
        data = self.data
        stack = []
        called = []   # (position, procedure)
        jumps = []    # (position, target)
        said = []     # (position, message, the talk ends on it, mood)
        done = []     # (position, effect)
        position = proc["body"]
        while position + 2 <= proc["end"]:
            at = position
            opcode = struct.unpack(">H", data[position:position + 2])[0]
            position += 2
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", data[position:position + 4])[0]
                position += 4
                if opcode == PUSH_INT:
                    stack.append(value)
                elif opcode == PUSH_STRING:
                    stack.append(("str", self.cstring(self.strings + 4 + value)))
                else:
                    stack.append(None)
                continue
            if opcode == OP_CALL:
                target = stack[-1] if stack else None
                if isinstance(target, int) and 0 <= target < len(self.procs):
                    info["calls"].append(target)
                    called.append((at, target))
                stack = []
                continue
            if opcode == OP_NEGATE:
                if stack:
                    stack[-1] = -stack[-1] if isinstance(stack[-1], int) else None
                continue
            if opcode == OP_NOT:
                if stack:
                    top = stack[-1]
                    stack[-1] = ({"passed": "failed", "failed": "passed"}[top[0]], top[1]) if isinstance(top, tuple) and top[0] in ("passed", "failed") else None
                continue
            if opcode == OP_IF:
                # Below the condition lies the address the script jumps to
                # when the condition does not hold.
                condition = stack.pop() if stack else None
                otherwise = stack.pop() if stack else None
                if isinstance(condition, tuple) and condition[0] in ("passed", "failed") and isinstance(otherwise, int):
                    info["rolls"][condition[1]].update({"if_at": at, "else_at": otherwise, "negated": condition[0] == "failed"})
                stack = []
                continue
            if opcode == OP_JUMP:
                if stack and isinstance(stack[-1], int):
                    jumps.append((at, stack[-1]))
                stack = []
                continue
            if opcode in COMPARE and len(stack) >= 2 and isinstance(stack[-1], int) and isinstance(stack[-2], tuple) \
                    and stack[-2][0] == "passed" and info["rolls"][stack[-2][1]]["kind"] == "item":
                # `carries > 0`, `carries == 0` and the like: with the item
                # the count is at least one, without it none.
                number, carried = stack.pop(), stack.pop()
                with_it, without = COMPARE[opcode](1, number), COMPARE[opcode](0, number)
                stack.append(("passed" if with_it else "failed", carried[1]) if with_it != without else None)
                continue
            name = self.names.get(opcode)
            if name not in OPS:
                stack = []
                continue
            arity, pushes = OPS[name]
            args = ([None] * arity + stack)[-arity:] if arity else []
            del stack[len(stack) - min(arity, len(stack)):]
            before = len(info["effects"])
            result = self.effect(name, args, info)
            done += [(at, effect) for effect in info["effects"][before:]]
            if name in ("gsay_reply", "gsay_message") and info["reply"] is not None:
                said.append((at, info["reply"], name == "gsay_message", MOODS.get(args[2]) if name == "gsay_message" and isinstance(args[2], int) else None))
            if pushes:
                stack.append(result)

        for roll in info["rolls"]:
            if "if_at" not in roll:
                continue
            # The branch taken when the condition holds ends with a jump over
            # the other branch; with no such jump there is no other branch.
            end = next((target for where, target in jumps if where == roll["else_at"] - 2), None)

            def part(start, stop):
                """What the script does between two addresses: the
                procedures it calls, the line it says there itself, and what
                else it does there itself."""
                inside = lambda where: stop is not None and start <= where < stop  # noqa: E731
                spoken = next((entry for entry in said if inside(entry[0])), None)
                return {"calls": [target for where, target in called if inside(where)],
                        "reply": spoken[1] if spoken else None, "ends": bool(spoken and spoken[2]), "mood": spoken[3] if spoken else None,
                        "effects": [effect for where, effect in done if inside(where)]}

            then, other = part(roll["if_at"] + 1, roll["else_at"]), part(roll["else_at"], end)
            roll["passed"], roll["failed"] = (other, then) if roll["negated"] else (then, other)
        return info

    def proc_ref(self, value):
        if isinstance(value, int) and 0 <= value < len(self.procs):
            return value
        if isinstance(value, tuple):
            for proc in self.procs:
                if proc["name"].lower() == value[1].lower():
                    return proc["index"]
        return None

    def effect(self, name, args, info):
        add = info["effects"].append

        def number(value):
            return value if isinstance(value, int) else None

        if name == "give_exp_points":
            add("+%d XP" % args[0] if number(args[0]) is not None else "gives XP")
        elif name == "set_global_var":
            if number(args[0]) is not None:
                add(("gvar", args[0], number(args[1])))
        elif name == "create_object_sid":
            # An item made by the script (items are the kind of thing whose
            # number has nothing in its top byte): what is handed over next.
            pid = number(args[0])
            if pid is not None and 0 < pid < 0x01000000:
                info.setdefault("made", []).append(pid)
            return None
        elif name in ("add_obj_to_inven", "add_mult_objs_to_inven"):
            made = info.get("made") or []
            if made:
                add(("given", tuple(made)))
                info["made"] = []
            else:
                add("an item changes hands (given)")
        elif name in ("rm_obj_from_inven", "rm_mult_objs_from_inven"):
            add("an item changes hands (taken)")
        elif name == "item_caps_adjust":
            add("caps %+d" % args[1] if number(args[1]) is not None else "caps change hands")
        elif name == "roll_vs_skill":
            skill = number(args[1])
            add("skill roll: %s%s" % (SKILLS[skill] if skill is not None and 0 <= skill < len(SKILLS) else "?",
                                    " (%+d)" % args[2] if number(args[2]) else ""))
            info["rolls"].append({"kind": "skill", "name": SKILLS[skill] if skill is not None and 0 <= skill < len(SKILLS) else None, "mod": number(args[2])})
            return ("roll", len(info["rolls"]) - 1)
        elif name == "do_check":
            stat = number(args[1])
            add("stat roll: %s%s" % (STATS[stat] if stat is not None and 0 <= stat < len(STATS) else "?",
                                   " (%+d)" % args[2] if number(args[2]) else ""))
            info["rolls"].append({"kind": "stat", "name": STATS[stat] if stat is not None and 0 <= stat < len(STATS) else None, "mod": number(args[2])})
            return ("roll", len(info["rolls"]) - 1)
        elif name == "obj_is_carrying_obj_pid":
            # What follows depends on an item in the bag: told like a roll,
            # with both ways (a count, so true when the item is carried).
            pid = number(args[1])
            if pid is not None and pid > 0 and args[0] == ("who", "dude"):
                add(("item", pid))
                info["rolls"].append({"kind": "item", "name": pid, "mod": 0})
                return ("passed", len(info["rolls"]) - 1)
            return None
        elif name == "dude_obj":
            # Whose bag a script looks into: only the character's is news.
            return ("who", "dude")
        elif name == "is_success":
            # The roll itself, read as passed or failed by the `if` after it.
            return ("passed", args[0][1]) if isinstance(args[0], tuple) and args[0][0] == "roll" else None
        elif name == "game_ticks":
            return args[0] * 10 if number(args[0]) is not None else None
        elif name == "add_timer_event":
            ticks = number(args[1])
            add("a timer of theirs starts%s: something may follow when it runs out" % (" (%d s)" % (ticks // 10) if ticks else ""))
        elif name == "has_skill":
            skill = number(args[1])
            if skill is not None and 0 <= skill < len(SKILLS):
                add("depends on your %s skill" % SKILLS[skill])
        elif name == "get_critter_stat":
            stat = number(args[1])
            if stat is not None and 0 <= stat < len(STATS):
                add("depends on %s" % STATS[stat])
        elif name in ("attack", "attack_setup"):
            add("may start a fight")
        elif name in ("kill_critter", "critter_damage", "critter_injure", "poison", "radiation_inc"):
            add("someone may get hurt (%s)" % name.replace("_", " "))
        elif name == "critter_heal":
            add("heals")
        elif name == "radiation_dec":
            add("takes radiation off you")
        elif name == "party_add":
            add("they join your party")
        elif name == "party_remove":
            add("they leave your party")
        elif name in ("gdialog_barter", "gdialog_set_barter_mod"):
            add("opens trading")
        elif name in ("load_map", "world_map", "town_map"):
            add("takes you to another place")
        elif name == "game_time_advance":
            add("game time passes")
        elif name == "dialogue_reaction":
            value = number(args[0])
            add("they react %s" % ("well" if value is not None and value > 0 else "badly" if value is not None and value < 0 else "to it"))
        elif name in ("reaction_influence", "reaction_roll"):
            add("attitude roll")
        elif name == "critter_mod_skill":
            skill = number(args[1])
            add("skill change: %s %s" % (SKILLS[skill] if skill is not None and 0 <= skill < len(SKILLS) else "?",
                                       "%+d" % args[2] if number(args[2]) is not None else ""))
        elif name == "set_critter_stat":
            add("a stat changes")
        elif name in ("play_gmovie", "endgame_slideshow", "endgame_movie"):
            add("a cutscene plays")
        elif name == "gsay_reply":
            info["reply"] = number(args[1])
        elif name == "gsay_message":
            info["reply"] = number(args[1])
            info["ends"] = True
            info["mood"] = MOODS.get(number(args[2]))
        elif name == "gsay_option":
            info["options"].append({"iq": 0, "msg": number(args[1]), "proc": self.proc_ref(args[2])})
        elif name == "giq_option":
            info["options"].append({"iq": number(args[0]) or 0, "msg": number(args[2]), "proc": self.proc_ref(args[3])})


def parse_messages(raw):
    text = raw.decode("latin-1")
    return dict((int(number), re.sub(r"\s+", " ", body).strip()) for number, body in re.findall(r"\{(\d+)\}\{[^}]*\}\{([^}]*)\}", text))


# The names of the game's items by their number (pro_item.msg), filled by
# `build`.
ITEM_NAMES = {}


def item_name(pid):
    return ITEM_NAMES.get(pid) or "item %d" % pid


def effect_text(effect, gvars):
    if not isinstance(effect, tuple):
        return effect
    if effect[0] == "item":
        return "depends on whether you carry: %s" % item_name(effect[1])
    if effect[0] == "given":
        return "an item changes hands (given: %s)" % ", ".join(item_name(pid) for pid in effect[1])
    return "sets %s%s" % (gvars.get(effect[1], "flag %d" % effect[1]), " = %d" % effect[2] if effect[2] is not None else "")


def describe(script, infos, index, messages, gvars, depth=0, seen=None):
    """Everything that may happen once the procedure `index` runs."""
    seen = seen if seen is not None else set()
    if index is None or index in seen or depth > 3:
        return [], None
    seen.add(index)
    info = infos[index]
    effects = []
    for effect in info["effects"]:
        effect = effect_text(effect, gvars)
        if effect not in effects:
            effects.append(effect)
    reply = info["reply"]
    for called in info["calls"]:
        more, more_reply = describe(script, infos, called, messages, gvars, depth + 1, seen)
        for effect in more:
            if effect not in effects:
                effects.append(effect)
        if reply is None:
            reply = more_reply
    return effects, reply


def outcome(script, infos, part, messages, gvars):
    """What follows on one side of a roll: what they answer, whether the talk
    ends on it and how it is said, and what else may happen. `part` is what
    the script does on that side: its own line and effects, and the
    procedures it calls."""
    out = {}
    reply, ends, mood = part["reply"], part["ends"], part["mood"]
    effects = []
    for effect in part["effects"]:
        effect = effect_text(effect, gvars)
        if effect not in effects:
            effects.append(effect)
    for called in part["calls"]:
        more, more_reply = describe(script, infos, called, messages, gvars)
        effects += [effect for effect in more if effect not in effects]
        if reply is None and more_reply is not None:
            reply = more_reply
            spoken = find_reply(infos, called)
            ends, mood = (infos[spoken]["ends"], infos[spoken]["mood"]) if spoken is not None else (False, None)
    if reply is not None and reply in messages:
        out["says"] = messages[reply][:140]
        if ends:
            out["ends"] = True
        if mood:
            out["mood"] = mood
    effects = [effect for effect in effects if not effect.startswith(("skill roll", "stat roll", "depends on whether you carry"))]
    if effects:
        out["effects"] = effects[:5]
    return out


def find_reply(infos, index, depth=0, seen=None):
    """The procedure whose line is the answer when `index` runs (the same
    walk as in `describe`)."""
    seen = seen if seen is not None else set()
    if index is None or index in seen or depth > 3:
        return None
    seen.add(index)
    if infos[index]["reply"] is not None:
        return index
    for called in infos[index]["calls"]:
        found = find_reply(infos, called, depth + 1, seen)
        if found is not None:
            return found
    return None


def decided_by_roll(script, infos, index, messages, gvars):
    """A procedure that rolls once and goes one of two ways: the roll and
    both ways. None for anything less plain: no roll, several rolls, or a
    roll mixed with other conditions."""
    rolls = infos[index]["rolls"]
    # A test of what is carried beside a real roll leaves the roll its note.
    rolls = [roll for roll in rolls if roll["kind"] != "item"] or rolls
    if len(rolls) != 1 or "if_at" not in rolls[0] or rolls[0]["name"] is None:
        return None
    roll = rolls[0]
    sides = {"pass": outcome(script, infos, roll["passed"], messages, gvars), "fail": outcome(script, infos, roll["failed"], messages, gvars)}
    if not sides["pass"] and not sides["fail"]:
        return None
    if roll["kind"] == "item":
        # Not a roll at all: the item in the bag decides ("pass" is with it).
        return {"kind": "item", "name": item_name(roll["name"]), "pid": roll["name"], "mod": 0, "pass": sides["pass"], "fail": sides["fail"]}
    return {"kind": roll["kind"], "name": roll["name"], "mod": roll["mod"], "pass": sides["pass"], "fail": sides["fail"]}


def build(bridge, out_path):
    names = opcode_names()
    gvars = gvar_names()
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    items = bridge.call("read_file", path="text\\english\\game\\pro_item.msg")
    if items.get("ok"):
        ITEM_NAMES.update((number // 100, text) for number, text in parse_messages(base64.b64decode(items["base64"])).items() if number % 100 == 0 and text)
    result = {}
    options = 0
    GIVEN.clear()
    for name in sorted(files):
        answer = bridge.call("read_file", path="scripts\\" + name)
        if not answer.get("ok"):
            continue
        data = base64.b64decode(answer["base64"])
        try:
            script = Script(data, names)
        except (ValueError, struct.error):
            continue
        infos = [script.analyse(proc) for proc in script.procs]
        if not any(info["options"] or info["reply"] is not None for info in infos):
            continue

        base = os.path.splitext(name)[0].lower()
        messages = {}
        text = bridge.call("read_file", path="text\\english\\dialog\\%s.msg" % base)
        if text.get("ok"):
            messages = parse_messages(base64.b64decode(text["base64"]))

        procs = {}
        for proc, info in zip(script.procs, infos):
            if proc["name"].lower() not in OWN_BUSINESS:
                for effect in info["effects"]:
                    if isinstance(effect, tuple) and effect[0] == "given":
                        for pid in effect[1]:
                            GIVEN.setdefault(pid, set()).add(base)
            effects, reply = describe(script, infos, proc["index"], messages, gvars)
            entry = {}
            if effects:
                entry["effects"] = effects[:8]
            if reply is not None and reply in messages:
                entry["says"] = messages[reply][:140]
                spoken = find_reply(infos, proc["index"])
                if spoken is not None and infos[spoken]["ends"]:
                    entry["ends"] = True
                if spoken is not None and infos[spoken]["mood"]:
                    entry["mood"] = infos[spoken]["mood"]
            roll = decided_by_roll(script, infos, proc["index"], messages, gvars)
            if roll:
                entry["roll"] = roll
            listed = []
            for option in info["options"]:
                item = {"iq": option["iq"]}
                if option["msg"] is not None and option["msg"] in messages:
                    item["text"] = messages[option["msg"]][:120]
                if option["proc"] is not None:
                    item["leads_to"] = script.procs[option["proc"]]["name"]
                listed.append(item)
                options += 1
            if listed:
                entry["options"] = listed
            if entry:
                procs[proc["name"].lower()] = entry
        if procs:
            result[base] = procs

    with open(out_path, "w") as stream:
        json.dump(result, stream, indent=0, sort_keys=True)
    return len(result), options


# Procedures the game runs by itself (a person arming itself when its map is
# entered, a trader filling its shelves): what they make is not handed to
# the character in a conversation.
OWN_BUSINESS = ("start", "map_enter_p_proc", "map_update_p_proc", "map_exit_p_proc", "critter_p_proc", "destroy_p_proc",
                "damage_p_proc", "combat_p_proc", "timed_event_p_proc", "pickup_p_proc", "look_at_p_proc", "description_p_proc")
# Item number -> the dialog scripts in whose conversations it is made and
# handed over; filled by `build`.
GIVEN = {}

DAMAGE_KINDS = ("normal", "laser", "fire", "plasma", "electrical", "emp", "explosion")
# The ways an item can be used to attack (the low four bits of a weapon's
# extended flags are its first way, the next four its second) and the skill
# each goes by; see item_w_skill in the engine.
ATTACK_SKILLS = (None, "unarmed", "unarmed", "melee_weapons", "melee_weapons", "throwing", "small_guns", "small_guns", "small_guns")
BURST_WAYS = (7, 8)


def catalog(bridge, out_path):
    """The armour and the weapons of the game, read from its item files
    (proto\\items): what each armour stops of every kind of damage, what each
    weapon does and which skill it goes by, and in whose conversations the
    thing is handed over. This is what "the best the game holds" is measured
    by. Run after `build` (the names of the items and GIVEN come from it)."""
    listing = bridge.call("read_file", path="proto\\items\\items.lst")
    if not listing.get("ok"):
        raise SystemExit("cannot read the list of the game's items")
    armour, weapons = [], []
    for line in base64.b64decode(listing["base64"]).decode("latin-1").splitlines():
        file_name = line.strip()
        if not file_name:
            continue
        answer = bridge.call("read_file", path="proto\\items\\" + file_name)
        raw = base64.b64decode(answer["base64"]) if answer.get("ok") else b""
        if len(raw) < 57:
            continue
        # See proto_read_protoSubNode: fourteen numbers and one byte, then what belongs to the kind of item.
        pid, message, _fid, _light, _glow, _flags, extended, _sid, kind, _material, _size, weight, cost, _picture = struct.unpack(">14i", raw[:56])
        body = raw[57:]
        name = ITEM_NAMES.get(message // 100)
        if not name or extended & 0x08000000:  # nameless, or the teeth and claws of a creature
            continue
        entry = {"pid": pid, "name": name, "weight": weight, "cost": cost}
        if GIVEN.get(pid):
            entry["given_by"] = sorted(GIVEN[pid])
        if kind == 0 and len(body) >= 60:
            numbers = struct.unpack(">15i", body[:60])
            entry.update({"ac": numbers[0], "dr": list(numbers[1:8]), "dt": list(numbers[8:15])})
            armour.append(entry)
        elif kind == 3 and len(body) >= 64:
            (_anim, low, high, damage, reach, reach2, _projectile, strength, cost1, cost2, _fumble, _perk, rounds, caliber, _ammo, capacity) = struct.unpack(">16i", body[:64])
            first, second = extended & 0xF, (extended >> 4) & 0xF
            skill = ATTACK_SKILLS[first] if first < len(ATTACK_SKILLS) else None
            if skill == "small_guns":
                if damage in (1, 3, 4):
                    skill = "energy_weapons"
                elif extended & 0x100:
                    skill = "big_guns"
            if skill is None or high <= 0:
                continue
            entry.update({"low": low, "high": high, "kind": DAMAGE_KINDS[damage] if 0 <= damage < len(DAMAGE_KINDS) else "normal",
                          "range": reach, "ap": cost1, "skill": skill, "min_st": strength, "two_handed": bool(extended & 0x200)})
            if first in BURST_WAYS or second in BURST_WAYS:
                entry.update({"burst": rounds, "burst_ap": cost1 if first in BURST_WAYS else cost2, "burst_only": first in BURST_WAYS})
            if capacity > 0:
                entry.update({"capacity": capacity, "caliber": caliber})
            weapons.append(entry)
    with open(out_path, "w") as stream:
        json.dump({"armor": armour, "weapons": weapons}, stream, indent=0, sort_keys=True)
    return len(armour), len(weapons)


def survey_maps(bridge, out_path):
    """Loads every map of the game (with its scripts switched off) and notes
    where its exits lead, who lives there and what is locked."""
    bridge.call("key", key="n")
    bridge.call("key", key="t")
    result = {}
    for index in range(0, 80):
        answer = bridge.call("kb_load_map", index=index, timeout=60)
        if not answer.get("ok"):
            continue
        for _ in range(4):
            mode = bridge.observe(map=False)["mode"]
            if mode == "map":
                break
            bridge.call("key", key="escape")
        survey = bridge.call("map_survey")
        if not survey.get("ok") or survey.get("index") != index:
            continue
        if not survey.get("file"):
            continue
        # Encounter maps belong to no town; a visited map is reported as .SAV.
        wild = survey.get("name", "") in ("Desert", "Coast", "City Ruins", "Mountains", "Mountain", "Cavern", "Caves")
        result[str(index)] = {"file": survey["file"].replace(".SAV", ".MAP"), "name": survey.get("name", ""),
                              "town": "" if wild else survey.get("town", ""), "levels": survey["levels"]}
    with open(out_path, "w") as stream:
        json.dump(result, stream, indent=0, sort_keys=True)
    return len(result)


WORKING_FILES = (".SAV", ".DB", ".TMP", ".BAK")
MARKER = "PRIVATE.MRK"


def private_game_folder():
    """A throwaway copy of the game folder for this run: the big data files
    are linked, the settings and the application are copied, and the two
    places the engine writes to (saved games and the state of visited maps)
    start empty. The application has to be a copy: on macOS the game works in
    the folder its application lives in, wherever it was started from."""
    game = os.path.join(ROOT, "game")
    work = tempfile.mkdtemp(prefix="fallout-knowledge-")
    for name in os.listdir(game):
        source = os.path.join(game, name)
        target = os.path.join(work, name)
        if name.upper() == "DATA" and os.path.isdir(source):
            os.mkdir(target)
            for entry in os.listdir(source):
                inner = os.path.join(source, entry)
                if entry.upper() == "SAVEGAME":
                    os.mkdir(os.path.join(target, entry))
                elif entry.upper() == "MAPS" and os.path.isdir(inner):
                    os.mkdir(os.path.join(target, entry))
                    for map_file in os.listdir(inner):
                        if not map_file.upper().endswith(WORKING_FILES):
                            os.symlink(os.path.join(inner, map_file), os.path.join(target, entry, map_file))
                    # Only this folder has the marker: see `check_private`.
                    with open(os.path.join(target, entry, MARKER), "w") as stream:
                        stream.write("knowledge build\n")
                else:
                    os.symlink(inner, os.path.join(target, entry))
        elif os.path.isfile(source) and name.lower().endswith((".cfg", ".ini")):
            shutil.copy2(source, target)
        elif name.lower().endswith(".app") and os.path.isdir(source):
            shutil.copytree(source, target, symlinks=True)
        else:
            os.symlink(source, target)
    return work


def check_private(bridge):
    """True when the running game sees the marker file, i.e. reads and writes
    in the throwaway folder and not in the real game folder."""
    answer = bridge.call("list_files", pattern="MAPS\\*.MRK")
    return any(MARKER.lower() in str(name).lower() for name in answer.get("files") or [])


def main():
    parser = argparse.ArgumentParser(description="Builds agent/knowledge/dialogs.json, catalog.json and maps.json from the game's own files.")
    parser.add_argument("--maps-only", action="store_true", help="rebuild only the atlas of maps (maps.json)")
    parser.add_argument("--dialogs-only", action="store_true", help="rebuild only the dialogs and the catalogue of armour and weapons (dialogs.json, catalog.json): no map is loaded")
    parser.add_argument("--port", type=int, default=bridge_module.DEFAULT_PORT + 1, help="port for the game started by this script")
    parser.add_argument("--check-only", action="store_true", help="only check that the game can be started in a throwaway folder, then stop")
    args = parser.parse_args()

    work = private_game_folder()
    process = bridge_module.launch_game(ROOT, args.port, folder=work)
    bridge = bridge_module.Bridge(args.port)
    try:
        bridge.connect(90)
        if not check_private(bridge):
            raise SystemExit("Stopped before doing anything: the game does not work in its throwaway folder (%s), "
                             "so loading maps could damage a game in progress." % work)
        if args.check_only:
            print("ok: the game works in its throwaway folder %s" % work)
            return
        knowledge_dir = os.path.join(HERE, "knowledge")
        os.makedirs(knowledge_dir, exist_ok=True)
        if not args.maps_only:
            out_path = os.path.join(knowledge_dir, "dialogs.json")
            scripts, options = build(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d dialog scripts, %d options -> %s" % (scripts, options, out_path))
            out_path = os.path.join(knowledge_dir, "catalog.json")
            armour, weapons = catalog(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d kinds of armour, %d weapons -> %s" % (armour, weapons, out_path))
        if not args.dialogs_only:
            out_path = os.path.join(knowledge_dir, "maps.json")
            maps = survey_maps(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d maps -> %s" % (maps, out_path))
    finally:
        bridge.close()
        process.terminate()
        try:
            process.wait(10)
        except Exception:
            process.kill()
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
