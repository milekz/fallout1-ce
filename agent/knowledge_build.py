#!/usr/bin/env python3
"""Builds the offline knowledge base from the game's own files.

    python3 agent/knowledge_build.py              dialogs and maps
    python3 agent/knowledge_build.py --maps-only     only the atlas of maps
    python3 agent/knowledge_build.py --dialogs-only  only the dialogs

It starts the game in agent mode, reads every dialog script (.int) and its
texts (.msg) through the game's file system, and writes
agent/knowledge/dialogs.json: for each dialog option, what it requires and
what the script behind it may do; agent/knowledge/things.json: the things of
the game that make an item when a skill, an item or a hand is used on them
(a broken suit of armour that the Repair skill mends), with what has to be
done first and by whom; and agent/knowledge/catalog.json: the armour and the
weapons of the game from its item files, with the people in whose
conversations each is handed over and the things that make it. Then it loads
every map and writes agent/knowledge/maps.json: where the exits lead, who
lives there, and on which level those things stand.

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
import itertools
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
OP_FETCH_GLOBAL, OP_STORE_GLOBAL, OP_ADD = 0x8012, 0x8013, 0x8039   # a variable of the script read and written; a sum
OP_STORE, OP_FETCH = 0x8031, 0x8032                                # a variable of the procedure itself written and read
OP_JUMP, OP_IF, OP_NOT, OP_NEGATE = 0x8004, 0x802F, 0x8045, 0x8046
OP_AND, OP_OR = 0x803E, 0x803F
OP_SUB, OP_DIV = 0x803A, 0x803C
OP_FETCH_EXTERNAL, OP_STORE_EXTERNAL = 0x8014, 0x8015               # a variable shared between the scripts of one map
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
    "game_ticks": (1, True), "add_timer_event": (3, False), "obj_carrying_pid_obj": (2, True),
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
        self.var_items = self.carried_in_variables()

    def carried_in_variables(self):
        """Variables of the script that hold an item found in the bag:
        `variable := obj_carrying_pid_obj(dude_obj, item)`. One line of a
        conversation finds the thing, the next one takes it away - and what
        is taken is then known by its name."""
        found = {}
        lookup = dict((name, code) for code, name in self.names.items()).get("obj_carrying_pid_obj")
        for proc in self.procs:
            if proc["body"] <= 0:
                continue
            position, recent = proc["body"], []
            while position + 2 <= proc["end"]:
                opcode = struct.unpack(">H", self.data[position:position + 2])[0]
                position += 2
                value = None
                if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                    value = struct.unpack(">i", self.data[position:position + 4])[0] if opcode == PUSH_INT else None
                    position += 4
                recent = (recent + [(opcode, value)])[-4:]
                # push item, look it up, push variable, store
                if (len(recent) == 4 and opcode == OP_STORE_GLOBAL and recent[2][0] == PUSH_INT and recent[1][0] == lookup
                        and recent[0][0] == PUSH_INT and recent[0][1] and recent[2][1] is not None):
                    found.setdefault(recent[2][1], set()).add(recent[0][1])
        return dict((variable, sorted(pids)[0]) for variable, pids in found.items() if len(pids) == 1)

    def cstring(self, offset):
        if offset < 0 or offset >= len(self.data):
            return ""
        end = self.data.find(b"\0", offset)
        return self.data[offset:end if end != -1 else offset].decode("latin-1")

    def tokens(self, proc):
        """A procedure as a flat list of (opcode, operand)."""
        found, position = [], proc["body"]
        if position <= 0:
            return found
        while position + 2 <= proc["end"]:
            opcode = struct.unpack(">H", self.data[position:position + 2])[0]
            position += 2
            value = None
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", self.data[position:position + 4])[0]
                position += 4
            found.append((opcode, value))
        return found

    def spans(self, proc):
        """A procedure as a flat list of (address, opcode, operand)."""
        found, position = [], proc["body"]
        if position <= 0:
            return found
        while position + 2 <= proc["end"]:
            at = position
            opcode = struct.unpack(">H", self.data[position:position + 2])[0]
            position += 2
            value = None
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", self.data[position:position + 4])[0]
                position += 4
            found.append((at, opcode, value))
        return found

    def option_needs(self, proc):
        """What a script asks before it OFFERS a line: {address of the offer:
        [[term, ...], ...]} - every group must hold, one term of a group is
        enough. A term is {"carry": pid} (a thing in the character's bag;
        "not": True when it must be missing) or {"flag": number, "sign",
        "value"} (a variable of the game). Only the `if`s that ask for such
        things are read; the rest of a condition is left out, so what is
        given is needed and may not be all that is needed. The Master's
        line "I happen to know that your mutants are sterile." stands in
        `if carrying Vree's disk or flag 310`: a way through his talk was
        told as needing nothing, and it could not be walked."""
        found = {}
        if proc["body"] <= 0:
            return found
        stack, blocks, jumps, offers = [], [], {}, []

        def pop():
            return stack.pop() if stack else None

        def needed(cond, negate=False):
            """The groups a condition cannot hold without; [] when not known."""
            if not isinstance(cond, tuple):
                return []
            if cond[0] == "term":
                term = dict(cond[1])
                if negate:
                    if "carry" in term:
                        if term.pop("not", False):
                            return [[term]]
                        term["not"] = True
                    else:
                        term["sign"] = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}[term["sign"]]
                return [[term]]
            if cond[0] == "gvar":
                return [[{"flag": cond[1], "sign": "==" if negate else "!=", "value": 0}]]
            if cond[0] == "not":
                return needed(cond[1], not negate)
            if cond[0] in ("all", "any"):
                sides = [needed(cond[1], negate), needed(cond[2], negate)]
                both = (cond[0] == "all") != negate   # not (a or b) is: not a, and not b
                if both:
                    return sides[0] + sides[1]
                if all(len(side) == 1 for side in sides):
                    return [sides[0][0] + sides[1][0]]
            return []

        for at, opcode, value in self.spans(proc):
            if opcode == PUSH_INT:
                stack.append(value)
                continue
            if opcode in (PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                stack.append(None)
                continue
            name = self.names.get(opcode)
            if name == "dude_obj":
                stack.append(("dude",))
            elif name in ("obj_carrying_pid_obj", "obj_is_carrying_obj_pid"):
                pid, who = pop(), pop()
                stack.append(("term", {"carry": pid}) if who == ("dude",) and isinstance(pid, int) and pid > 0 else ("other",))
            elif name == "global_var":
                number = pop()
                stack.append(("gvar", number) if isinstance(number, int) else ("other",))
            elif opcode in COMPARE:
                right, left = pop(), pop()
                if isinstance(left, tuple) and left[0] == "gvar" and isinstance(right, int):
                    stack.append(("term", {"flag": left[1], "sign": COMPARE_SIGNS[opcode], "value": right}))
                elif isinstance(left, tuple) and left[0] == "term" and "carry" in left[1] and isinstance(right, int):
                    # `carries > 0`, `carries == 0`: with the thing the count is at least one.
                    with_it, without = COMPARE[opcode](1, right), COMPARE[opcode](0, right)
                    stack.append(("other",) if with_it == without else left if with_it else ("not", left))
                else:
                    stack.append(("other",))
            elif opcode in (OP_AND, OP_OR):
                right, left = pop(), pop()
                stack.append(("all" if opcode == OP_AND else "any", left, right))
            elif opcode == OP_NOT:
                stack.append(("not", pop()))
            elif opcode == OP_IF:
                # Below the condition lies the address the script jumps to when it does not hold.
                condition, otherwise = pop(), pop()
                if isinstance(otherwise, int) and isinstance(condition, tuple):
                    blocks.append((at, otherwise, condition))
                stack = []
            elif opcode == OP_JUMP:
                if stack and isinstance(stack[-1], int):
                    jumps[at] = stack[-1]
                stack = []
            elif name in ("gsay_option", "giq_option"):
                offers.append(at)
                stack = []
            elif name in OPS:
                arity, pushes = OPS[name]
                del stack[len(stack) - min(arity, len(stack)):]
                if pushes:
                    stack.append(("other",))
            else:
                stack = []
        for at in offers:
            groups = []
            for if_at, else_at, condition in blocks:
                end = jumps.get(else_at - 2)   # the branch taken ends with a jump over the other one
                if if_at < at < else_at:
                    groups += needed(condition)
                elif end is not None and else_at <= at < end:
                    groups += needed(condition, True)
            groups = [group for index, group in enumerate(groups) if group and group not in groups[:index]]
            if groups:
                found[at] = groups
        return found

    def clocks_told(self):
        """The countdowns this script tells the seconds of: {variable of the
        game: length in seconds}. A map that is counted down says what is
        left as `length - (game_time / 10 - variable)`, and ends the game
        when that runs out."""
        game_time = dict((name, code) for code, name in self.names.items()).get("game_time")
        global_var = dict((name, code) for code, name in self.names.items()).get("global_var")
        found = {}
        for proc in self.procs:
            tokens = self.tokens(proc)
            for index in range(len(tokens) - 7):
                part = tokens[index:index + 8]
                if (part[0][0] == PUSH_INT and part[1][0] == game_time and part[2] == (PUSH_INT, 10) and part[3][0] == OP_DIV
                        and part[4][0] == PUSH_INT and part[5][0] == global_var and part[6][0] == OP_SUB and part[7][0] == OP_SUB
                        and part[0][1] and part[0][1] > 0):
                    found[part[4][1]] = part[0][1]
        return found

    def clock_starts(self, lengths):
        """The procedures that start a countdown: {procedure index: seconds
        it leaves}. The start is written as `variable := game_time / 10`, or
        with a number taken off it - a clock set going part-way, so that
        less than its whole length is left (one line of the Vats computer
        leaves 60 seconds of 300, another leaves 1)."""
        game_time = dict((name, code) for code, name in self.names.items()).get("game_time")
        store = dict((name, code) for code, name in self.names.items()).get("set_global_var")
        found = {}
        for proc in self.procs:
            if proc["index"] == 0:
                continue
            tokens = self.tokens(proc)
            for index in range(len(tokens) - 4):
                part = tokens[index:index + 7]
                if not (part[0][0] == PUSH_INT and part[0][1] in lengths and part[1][0] == game_time and part[2] == (PUSH_INT, 10) and part[3][0] == OP_DIV):
                    continue
                if part[4][0] == store:
                    taken = 0
                elif len(part) == 7 and part[4][0] == PUSH_INT and part[5][0] == OP_SUB and part[6][0] == store:
                    taken = part[4][1] or 0
                else:
                    continue
                left = lengths[part[0][1]] - taken
                found[proc["index"]] = min(left, found.get(proc["index"], left))
        return found

    def game_enders(self):
        """The procedures of this script that END THE GAME when they run:
        they give the game's own signal for it (metarule 13) or play its
        ending, or they set the script's own flag that another procedure
        waits for to do so. The Master's `gameover` only sets a flag; the
        end of his conversation reads it, plays two films and signals the
        end - a line leading there looked like any other line."""
        enders, waited = set(), set()
        signal, endings = self._code("metarule"), (self._code("endgame_slideshow"), self._code("endgame_movie"))
        for proc in self.procs:
            spans = self.spans(proc)
            places = set(at for at, _opcode, _value in spans) | {proc["end"]}
            blocks = []   # (address of the if, where it jumps when it does not hold, the script's own flag it reads or None)
            for index, (at, opcode, value) in enumerate(spans):
                if opcode != OP_IF:
                    continue
                own = (spans[index - 2][2] if index >= 3 and spans[index - 1][1] == OP_FETCH_GLOBAL and spans[index - 2][1] == PUSH_INT
                       and spans[index - 3][1] == PUSH_INT else None)
                # The address pushed for this `if`: the nearest number before it that is a place further on in this procedure.
                otherwise = next((spans[back][2] for back in range(index - 1, max(-1, index - 16), -1)
                                  if spans[back][1] == PUSH_INT and spans[back][2] in places and spans[back][2] > at), None)
                if otherwise is not None:
                    blocks.append((at, otherwise, own))
            for index, (at, opcode, value) in enumerate(spans):
                if not (opcode in endings or (opcode == signal and index >= 2 and spans[index - 2][1:] == (PUSH_INT, 13))):
                    continue
                inside = [block for block in blocks if block[0] < at < block[1]]
                if not inside:
                    enders.add(proc["index"])
                elif all(block[2] is not None for block in inside):
                    waited.update(block[2] for block in inside)
        if waited:
            for proc in self.procs:
                spans = self.spans(proc)
                for index, (at, opcode, value) in enumerate(spans):
                    if (opcode == OP_STORE_GLOBAL and index >= 2 and spans[index - 1][1] == PUSH_INT and spans[index - 1][2] in waited
                            and spans[index - 2][1] == PUSH_INT and spans[index - 2][2] != 0):
                        enders.add(proc["index"])
        return enders

    def _code(self, name):
        if not hasattr(self, "_codes"):
            self._codes = dict((text, number) for number, text in self.names.items())
        return self._codes.get(name, -1)

    def person(self):
        """Whether it is the script of somebody: it lives by itself, is
        talked to, or says lines of a conversation."""
        procs = set(proc["name"].lower() for proc in self.procs)
        if "critter_p_proc" in procs or "talk_p_proc" in procs:
            return True
        return any(info["options"] or info["reply"] is not None for info in (self.analyse(proc) for proc in self.procs))

    def looks(self):
        """What the script reads off the character's body, or None:
        `wears` - the kinds of item it compares with what the character has
        ON (`obj_pid(critter_inven_obj(dude_obj, 0))`: the worn slot, not
        the bag), `holds` - the same for a hand, `hands` - whether it asks
        if a weapon is in a hand, `alone` - whether it asks how many walk
        with the character, and `counts_alone` - whether the worn thing is
        made to count only when nobody does (`if worn == X then if
        party > 1 then no else yes`, the shape the guards of the last rooms
        of the game are written in). The guards of the Cathedral let a
        Child of the Cathedral pass and nobody else; the robes lay in a
        companion's bag for the whole game."""
        dude, inven, pid, subtype, metarule = (self._code(name) for name in ("dude_obj", "critter_inven_obj", "obj_pid", "obj_item_subtype", "metarule"))
        wears, holds, hands, alone, counts = set(), set(), False, False, False
        shape = [OP_IF, PUSH_INT, PUSH_INT, PUSH_INT, metarule, PUSH_INT, 0x8038, OP_IF, PUSH_INT, PUSH_INT, OP_STORE_GLOBAL,
                 PUSH_INT, OP_JUMP, PUSH_INT, PUSH_INT, OP_STORE_GLOBAL]
        for proc in self.procs:
            if proc["index"] == 0:
                continue
            tokens = self.tokens(proc)
            for index in range(len(tokens)):
                six = tokens[index:index + 6]
                if len(six) == 6 and six[0][0] == dude and six[1][0] == PUSH_INT and six[2][0] == inven and six[4][0] == PUSH_INT and six[5][0] in (0x8033, 0x8034):
                    if six[3][0] == pid:
                        (wears if six[1][1] == 0 else holds).add(six[4][1])
                        after = tokens[index + 6:index + 22]
                        if six[1][1] == 0 and six[5][0] == 0x8033 and [one[0] for one in after] == shape and after[2][1] == 16 \
                                and after[8][1] == 0 and after[13][1] == 1 and after[9][1] == after[14][1]:
                            counts = True
                    elif six[3][0] == subtype and six[1][1] in (1, 2) and six[4][1] == 3 and six[5][0] == 0x8033:
                        hands = True
                five = tokens[index:index + 5]
                if len(five) == 5 and five[0] == (PUSH_INT, 16) and five[1] == (PUSH_INT, 0) and five[2][0] == metarule and five[3][0] == PUSH_INT and five[4][0] in COMPARE:
                    alone = True
        if not wears and not holds:
            return None
        return {"wears": sorted(wears), "holds": sorted(holds), "hands": hands, "alone": alone, "counts_alone": counts}

    # What a script does to a thing it holds through a variable of the map.
    WORKS = {"use_obj": "uses", "obj_open": "opens", "obj_close": "closes", "obj_lock": "locks", "obj_unlock": "unlocks",
             "destroy_object": "removes", "set_obj_visibility": "shows or hides"}

    def shared(self):
        """(names, deeds): the variables of the map this script puts ITSELF
        in (`name := self_obj`, kept for the other scripts of the map), and
        what it does to the things other scripts put there: (name, what,
        the procedure it is done in). A wall that is a door and a bookcase
        beside it: the door's script gives itself away under a name, and
        the bookcase's script `use_obj`s that name when a hand is laid on
        the bookcase."""
        self_obj = self._code("self_obj")
        acts = dict((self._code(name), text) for name, text in self.WORKS.items())
        shows = self._code("set_obj_visibility")
        names, deeds = set(), []
        for proc in self.procs:
            if proc["index"] == 0:
                continue
            tokens = self.tokens(proc)
            for index in range(len(tokens) - 2):
                first, second, third = tokens[index:index + 3]
                if first[0] == self_obj and second[0] == PUSH_STRING and third[0] == OP_STORE_EXTERNAL:
                    names.add(self.cstring(self.identifiers + second[1]))
                elif first[0] == PUSH_STRING and second[0] == OP_FETCH_EXTERNAL and third[0] in acts:
                    deed = (self.cstring(self.identifiers + first[1]), acts[third[0]], proc["name"].lower())
                    if deed not in deeds:
                        deeds.append(deed)
                elif (first[0] == PUSH_STRING and second[0] == OP_FETCH_EXTERNAL and third[0] == PUSH_INT and index + 3 < len(tokens)
                      and tokens[index + 3][0] == shows):
                    # (Shown or hidden: the call takes a number after the name.)
                    deed = (self.cstring(self.identifiers + first[1]), acts[shows], proc["name"].lower())
                    if deed not in deeds:
                        deeds.append(deed)
        return names, deeds

    def keeps_itself(self):
        """What the script of a thing does to the thing ITSELF, by its own
        clock: each time the map looks at itself (`map_update_p_proc` - the
        game runs it right after an item or a skill is used on anything on
        the map, and now and then besides) and each time the map is entered
        (`map_enter_p_proc`). Under which value of a variable of the game it
        SHOWS itself, under which it HIDES itself, and what it sets then. A
        force field of a base whose alarm is up: its emitter answers the
        Repair skill with "you temporarily disable the force field emitter"
        and the field's own script puts the field back in the same moment,
        every time - a game stood before two such fields for a thousand
        decisions, 66% a try.

        The procedure is run here for every value its tests can tell apart
        (the numbers a variable is compared with, and one more), with every
        test of something else (a variable of the map) taken both ways; a
        rule is kept when it holds whatever the rest is. Returns {} or
        {"update": {...}, "entry": {...}}, each with "shown" and "hidden"
        ([[flag, value]]: the thing is shown/hidden whenever that variable
        has that value) and "sets" ([[flag, value, test flag, test
        value]]: whenever the test variable has that value, the script sets
        the other)."""
        found = {}
        for label, wanted in (("update", "map_update_p_proc"), ("entry", "map_enter_p_proc")):
            proc = next((one for one in self.procs if one["index"] != 0 and one["name"].lower() == wanted), None)
            rules = self._own_rules(proc) if proc is not None else None
            if rules:
                found[label] = rules
        return found

    def _own_rules(self, proc):
        spans = self.spans(proc)
        if not spans:
            return None
        at_index = dict((at, index) for index, (at, _opcode, _value) in enumerate(spans))
        show = self._code("set_obj_visibility")
        if not any(opcode == show for _at, opcode, _value in spans):
            return None
        # The variables of the game the procedure reads, with the numbers they are compared with.
        domains = {}
        for index, (_at, opcode, _value) in enumerate(spans):
            if self.names.get(opcode) == "global_var" and index >= 1 and spans[index - 1][1] == PUSH_INT:
                flag = spans[index - 1][2]
                domains.setdefault(flag, set())
                if index + 2 < len(spans) and spans[index + 1][1] == PUSH_INT and spans[index + 2][1] in COMPARE:
                    domains[flag].add(spans[index + 1][2])
        if not domains or len(domains) > 4:
            return None
        flags = sorted(domains)
        choices = [sorted(domains[flag]) + [max(domains[flag] | {0}) + 7] for flag in flags]

        def run(values, guesses):
            """One pass with the game's variables as given; a test of
            anything else is answered from `guesses` in the order met.
            Returns (shown or None, variables set, guesses used) or None
            when the code is not of the plain kind."""
            env = dict(zip(flags, values))
            own = {}
            stack, seen, sets, used, position, steps = [], None, [], 0, 0, 0
            while position < len(spans):
                steps += 1
                if steps > 4000:
                    return None
                _at, opcode, value = spans[position]
                position += 1
                if opcode == PUSH_INT:
                    stack.append(value)
                    continue
                if opcode in (PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                    stack.append(("other",))
                    continue
                name = self.names.get(opcode)
                if name == "global_var":
                    flag = stack.pop() if stack else None
                    stack.append(env.get(flag, ("other",)) if isinstance(flag, int) else ("other",))
                elif name in ("map_var", "local_var"):
                    # (What the procedure itself has just put there is known to it.)
                    number = stack.pop() if stack else None
                    stack.append(own.get((name, number), ("other",)))
                elif name in ("set_map_var", "set_local_var"):
                    value, number = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if isinstance(number, int):
                        own[(name[4:], number)] = value if isinstance(value, int) and not isinstance(value, bool) else ("other",)
                elif name == "self_obj":
                    stack.append(("self",))
                elif opcode in COMPARE:
                    right, left = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if isinstance(left, int) and isinstance(right, int) and not isinstance(left, bool) and not isinstance(right, bool):
                        stack.append(bool(COMPARE[opcode](left, right)))
                    else:
                        if used >= len(guesses):
                            guesses.append(False)
                        stack.append(guesses[used])
                        used += 1
                elif opcode in (OP_AND, OP_OR):
                    right, left = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if not isinstance(left, (bool, int)) or not isinstance(right, (bool, int)):
                        return None
                    stack.append((bool(left) and bool(right)) if opcode == OP_AND else (bool(left) or bool(right)))
                elif opcode == OP_NOT:
                    top = stack.pop() if stack else None
                    if not isinstance(top, (bool, int)):
                        return None
                    stack.append(not top)
                elif opcode == OP_IF:
                    condition, otherwise = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if isinstance(condition, tuple) or condition is None:
                        if used >= len(guesses):
                            guesses.append(False)
                        condition = guesses[used]
                        used += 1
                    if not isinstance(otherwise, int) or otherwise not in at_index:
                        return None
                    stack = []
                    if not condition:
                        if at_index[otherwise] < position:
                            return None   # a loop: not the plain kind
                        position = at_index[otherwise]
                elif opcode == OP_JUMP:
                    target = stack.pop() if stack else None
                    stack = []
                    if not isinstance(target, int) or target not in at_index or at_index[target] < position:
                        break   # the way out of the procedure
                    position = at_index[target]
                elif opcode == show:
                    how, whom = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if whom == ("self",) and how in (0, 1) and not isinstance(how, bool):
                        seen = how == 0
                elif name == "set_global_var":
                    value, flag = (stack.pop() if stack else None), (stack.pop() if stack else None)
                    if isinstance(flag, int) and isinstance(value, int) and not isinstance(value, bool):
                        sets.append((flag, value))
                        if flag in env:
                            env[flag] = value
                elif name in OPS:
                    arity, pushes = OPS[name]
                    del stack[len(stack) - min(arity, len(stack)):]
                    if pushes:
                        stack.append(("other",))
                else:
                    stack = []
            return seen, sets, used

        outcomes = []   # (values, shown or None, variables set)
        for values in itertools.product(*choices):
            guesses, tried = [], 0
            while True:
                tried += 1
                result = run(values, guesses)
                if result is None or tried > 256:
                    return None
                seen, sets, used = result
                outcomes.append((values, seen, frozenset(sets)))
                # The next way through the tests of other things: the last
                # one answered "no" becomes "yes", what came after is asked anew.
                guesses = guesses[:used]
                while guesses and guesses[-1]:
                    guesses.pop()
                if not guesses:
                    break
                guesses[-1] = True
        rules = {"shown": [], "hidden": [], "sets": []}
        every = set(pair for _values, _seen, sets in outcomes for pair in sets)
        for index, flag in enumerate(flags):
            for value in sorted(domains[flag]):
                mine = [(seen, sets) for values, seen, sets in outcomes if values[index] == value]
                if not mine:
                    continue
                if all(seen is True for seen, _sets in mine):
                    rules["shown"].append([flag, value])
                if all(seen is False for seen, _sets in mine):
                    rules["hidden"].append([flag, value])
                for pair in sorted(every):
                    if all(pair in sets for _seen, sets in mine) and not (pair[0] == flag and pair[1] == value):
                        rules["sets"].append([pair[0], pair[1], flag, value])
        return rules if rules["shown"] or rules["hidden"] or rules["sets"] else None

    def hand_hexes(self):
        """The hexes a thing's script compares the character's place with
        when a hand is laid on it (`tile_num(dude_obj) == hex` in
        `use_p_proc`): a door that opens to a hand from one side only."""
        dude, tile_num = self._code("dude_obj"), self._code("tile_num")
        found = []
        for proc in self.procs:
            if proc["index"] == 0 or proc["name"].lower() != "use_p_proc":
                continue
            tokens = self.tokens(proc)
            for index in range(len(tokens) - 3):
                four = tokens[index:index + 4]
                if four[0][0] == dude and four[1][0] == tile_num and four[2][0] == PUSH_INT and four[3][0] == 0x8033 and four[2][1] not in found:
                    found.append(four[2][1])
        return found

    # What the script of a thing can do to the one who works its lock.
    HARMS = {"explosion": "explosion", "critter_damage": "hurt", "critter_dmg": "hurt", "critter_injure": "hurt", "poison": "poison",
             "radiation_inc": "radiation", "attack": "attack", "attack_setup": "attack"}

    def lock_risks(self):
        """What the script of a thing does, besides opening, when a skill or
        an item is used on it (in those two procedures and the ones they
        call): (the flags of the game it sets, the harm it can do - an
        explosion, a hurt, an attack). A locker of the Brotherhood sets the
        flag that turns the whole order hostile; a door of the Glow shocks;
        a box in a tower blows up."""
        set_global = self._code("set_global_var")
        harms = dict((self._code(name), text) for name, text in self.HARMS.items())
        flags, does = [], []
        procs = dict((proc["name"].lower(), proc) for proc in self.procs if proc["index"] != 0)
        seen, queue = set(), [procs[name] for name in ("use_skill_on_p_proc", "use_obj_on_p_proc") if name in procs]
        while queue:
            one = queue.pop()
            if one["index"] in seen or one["body"] <= 0:
                continue
            seen.add(one["index"])
            tokens = self.tokens(one)
            for index, (opcode, _value) in enumerate(tokens):
                if opcode in harms and harms[opcode] not in does:
                    does.append(harms[opcode])
                elif opcode == set_global and index >= 2 and tokens[index - 2][0] == PUSH_INT and tokens[index - 1][0] == PUSH_INT \
                        and tokens[index - 1][1] != 0 and tokens[index - 2][1] not in flags:
                    flags.append(tokens[index - 2][1])
            queue += [self.procs[event[1]] for event in self.walk(one) if event[0] == "call" and 0 < event[1] < len(self.procs)]
        return flags, does

    def reads_roll(self, proc):
        """Whether a procedure (or one it calls) looks at how a roll came
        out. A roll nobody reads decides nothing: a door that rolls the
        lockpick skill for any item put to it and then says it has no lock."""
        wanted = (self._code("is_success"), self._code("is_critical"))
        seen, queue = set(), [proc]
        while queue:
            one = queue.pop()
            if one["index"] in seen or one["body"] <= 0:
                continue
            seen.add(one["index"])
            if any(opcode in wanted for opcode, _value in self.tokens(one)):
                return True
            queue += [self.procs[event[1]] for event in self.walk(one) if event[0] == "call" and 0 < event[1] < len(self.procs)]
        return False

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
            if opcode == OP_FETCH_GLOBAL and stack and isinstance(stack[-1], int) and stack[-1] in self.var_items:
                # A variable that holds an item found in the bag.
                stack[-1] = ("carried", self.var_items[stack[-1]])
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
            if name in ("gsay_option", "giq_option") and info["options"]:
                info["options"][-1]["at"] = at   # where the line is offered: see option_needs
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

    def walk(self, proc):
        """A second, more careful pass over one procedure, for what is done
        to the THING a script belongs to (see `things`): it keeps track of
        the variables of the script, of what is compared with what, of the
        skill a roll is made with and of the lines shown on the screen.
        Returns a list of events; values that are not plain numbers are
        tuples naming where they come from."""
        events = []
        if proc["body"] <= 0:
            return events
        data, stack = self.data, []
        frame = {}   # the procedure's own variables: what was put in each
        position = proc["body"]

        def pop():
            return stack.pop() if stack else None

        while position + 2 <= proc["end"]:
            opcode = struct.unpack(">H", data[position:position + 2])[0]
            position += 2
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", data[position:position + 4])[0]
                position += 4
                stack.append(value if opcode == PUSH_INT else None)
                continue
            if opcode == OP_CALL:
                target = pop()
                if isinstance(target, int) and 0 <= target < len(self.procs):
                    events.append(("call", target))
                stack = []
                continue
            if opcode == OP_FETCH_GLOBAL:
                index = pop()
                stack.append(("var", index) if isinstance(index, int) else None)
                continue
            if opcode == OP_STORE_GLOBAL:
                index, value = pop(), pop()
                if isinstance(index, int):
                    events.append(("store", index, value))
                continue
            if opcode == OP_STORE:
                # (A script keeps the kind of the item used on its thing in a
                # variable of the procedure and compares that.)
                index, value = pop(), pop()
                if isinstance(index, int):
                    frame[index] = value
                continue
            if opcode == OP_FETCH:
                index = pop()
                stack.append(frame.get(index) if isinstance(index, int) else None)
                continue
            if opcode == OP_ADD:
                right, left = pop(), pop()
                stack.append(("sum", left, right))
                continue
            if opcode in COMPARE:
                right, left = pop(), pop()
                events.append(("compare", opcode, left, right))
                stack.append(None)
                continue
            if opcode == OP_IF:
                condition = pop()
                if condition is not None:
                    events.append(("if", condition))
                stack = []
                continue
            if opcode == OP_NEGATE:
                if stack:
                    stack[-1] = -stack[-1] if isinstance(stack[-1], int) else None
                continue
            if opcode == OP_NOT:
                continue
            name = self.names.get(opcode)
            if name == "action_being_used":
                stack.append(("action",))
                continue
            if name == "obj_being_used_with":
                stack.append(("used_with",))
                continue
            if name == "script_overrides":
                continue
            if name not in OPS:
                stack = []
                continue
            arity, pushes = OPS[name]
            args = ([None] * arity + stack)[-arity:] if arity else []
            del stack[len(stack) - min(arity, len(stack)):]
            result = None
            if name == "dude_obj":
                result = ("who", "dude")
            elif name == "obj_pid":
                result = ("pid_of", args[0])
            elif name == "global_var" and isinstance(args[0], int):
                result = ("gvar", args[0])
            elif name == "has_skill":
                result = ("has_skill", args[1])
            elif name == "roll_vs_skill":
                events.append(("roll", args[1], args[2]))
            elif name == "create_object_sid":
                if isinstance(args[0], int) and 0 < args[0] < 0x01000000:
                    events.append(("made", args[0]))
                    result = ("made", args[0])
            elif name in ("add_obj_to_inven", "add_mult_objs_to_inven"):
                events.append(("given", args[1]))
            elif name == "set_global_var" and isinstance(args[0], int):
                events.append(("set", args[0], args[1]))
            elif name == "give_exp_points":
                events.append(("xp", args[0]))
            elif name == "message_str":
                result = ("msg", args[1])
            elif name == "display_msg":
                events.append(("says", args[0]))
            elif name in ("obj_is_carrying_obj_pid", "obj_carrying_pid_obj") and isinstance(args[1], int):
                events.append(("carries", args[1]))
            if pushes:
                stack.append(result)
        return events

    # Procedures a script runs by itself, with nobody talking to its owner.
    UNASKED = ("critter_p_proc", "map_update_p_proc", "timed_event_p_proc")

    def watched_ground(self):
        """The ground a person's script keeps an eye on by itself: in a
        procedure nobody asks for it measures how far the CHARACTER stands
        from a fixed hex of the map (`tile_distance(tile_num(dude_obj), hex)
        < hexes`) and then starts a talk, shouts or attacks. Returns
        (hexes watched as [tile, within], what the procedure can do), or
        None. In the game this is the man whose quarters hold a locker: he
        stops as a thief whoever he sees near it, and his script can turn
        his whole order against the character."""
        arity = {"tile_num": (1, True), "tile_distance": (2, True), "dude_obj": (0, True), "self_obj": (0, True), "dialogue_system_enter": (0, False),
                 "attack": (8, False), "float_msg": (3, False), "set_global_var": (2, False), "global_var": (1, True), "local_var": (1, True),
                 "map_var": (1, True), "message_str": (2, True), "obj_can_see_obj": (2, True), "tile_distance_objs": (2, True), "elevation": (1, True),
                 "obj_pid": (1, True), "set_local_var": (2, False), "set_map_var": (2, False), "display_msg": (1, False)}
        turned = {"<": ">", "<=": ">=", ">": "<", ">=": "<="}
        ground, does, hears = [], [], []
        for proc in self.procs:
            if proc["name"].lower() not in self.UNASKED or proc["body"] <= 0:
                continue
            data, stack, variables = self.data, [], {}
            position = proc["body"]
            found, acts, read = [], [], []
            while position + 2 <= proc["end"]:
                opcode = struct.unpack(">H", data[position:position + 2])[0]
                position += 2
                if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                    value = struct.unpack(">i", data[position:position + 4])[0]
                    position += 4
                    stack.append(value if opcode == PUSH_INT else None)
                    continue
                if opcode == OP_FETCH_GLOBAL:
                    index = stack.pop() if stack else None
                    stack.append(variables.get(index, ("var", index)))
                    continue
                if opcode == OP_STORE_GLOBAL:
                    index = stack.pop() if stack else None
                    value = stack.pop() if stack else None
                    if isinstance(index, int):
                        variables[index] = value
                    continue
                if opcode in COMPARE:
                    right = stack.pop() if stack else None
                    left = stack.pop() if stack else None
                    sign = COMPARE_SIGNS.get(opcode)
                    for measured, limit, way in ((left, right, sign), (right, left, turned.get(sign))):
                        if isinstance(measured, tuple) and measured[0] == "dist" and isinstance(limit, int) and way in ("<", "<="):
                            hexes = [part for part in measured[1:] if isinstance(part, int)]
                            if hexes and ("tile_of", ("who", "dude")) in measured[1:]:
                                found.append([hexes[0], limit + (1 if way == "<=" else 0)])
                    stack.append(None)
                    continue
                name = self.names.get(opcode)
                if name in arity:
                    count, pushes = arity[name]
                    args = ([None] * count + stack)[-count:] if count else []
                    del stack[len(stack) - min(count, len(stack)):]
                    result = None
                    if name == "dude_obj":
                        result = ("who", "dude")
                    elif name == "tile_num":
                        result = ("tile_of", args[0])
                    elif name == "tile_distance":
                        result = ("dist", args[0], args[1])
                    elif name == "dialogue_system_enter":
                        acts.append("talk")
                    elif name == "attack":
                        acts.append("attack")
                    elif name == "set_global_var" and isinstance(args[0], int) and args[1] not in (0, None):
                        acts.append(("flag", args[0]))
                    elif name == "map_var" and isinstance(args[0], int):
                        read.append(args[0])
                    if pushes:
                        stack.append(result)
                    continue
                if name is not None or opcode in (OP_IF, OP_CALL):
                    stack = []
            if (found or read) and ("talk" in acts or "attack" in acts):
                ground += [spot for spot in found if spot not in ground]
                hears = sorted(set(hears) | set(read))
                does += [act for act in acts if act not in does]
        return (ground, does, sorted(hears)) if ground or hears else None

    def raises(self):
        """The flags of the map a script sets to something (not to nothing)
        anywhere: a door or a locker that 'rings' this way is heard by the
        person whose script reads the same flag by itself."""
        flags = set()
        for proc in self.procs:
            for event in self.walk_map_flags(proc):
                flags.add(event)
        return sorted(flags)

    def walk_map_flags(self, proc):
        found = []
        if proc["body"] <= 0:
            return found
        data, stack = self.data, []
        position = proc["body"]
        while position + 2 <= proc["end"]:
            opcode = struct.unpack(">H", data[position:position + 2])[0]
            position += 2
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", data[position:position + 4])[0]
                position += 4
                stack.append(value if opcode == PUSH_INT else None)
                continue
            name = self.names.get(opcode)
            if name == "set_map_var":
                value = stack.pop() if stack else None
                index = stack.pop() if stack else None
                if isinstance(index, int) and isinstance(value, int) and value != 0:
                    found.append(index)
                continue
            if name is not None or opcode in (OP_IF, OP_CALL):
                stack = []
        return found

    def sets_by_action(self, proc):
        """The flags of the game a procedure sets, each with the number of
        the thing that has to happen first when the script says so itself:
        the scripts of this game answer everything in `start`, which asks
        `script_action` what it was called for (18: its owner was killed).
        Returns [(flag, value, action or None)]."""
        found = []
        if proc["body"] <= 0:
            return found
        data, stack = self.data, []
        position = proc["body"]
        asked, regions = None, []   # the action just compared with; [(action, where its branch ends)]
        while position + 2 <= proc["end"]:
            at = position
            opcode = struct.unpack(">H", data[position:position + 2])[0]
            position += 2
            regions = [region for region in regions if at < region[1]]
            if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                value = struct.unpack(">i", data[position:position + 4])[0]
                position += 4
                stack.append(value if opcode == PUSH_INT else None)
                continue
            name = self.names.get(opcode)
            if name == "script_action":
                stack.append(("action",))
                continue
            if opcode == 0x8033 and len(stack) >= 2 and ("action",) in stack[-2:]:
                number = next((part for part in stack[-2:] if isinstance(part, int)), None)
                del stack[-2:]
                stack.append(("is_action", number))
                continue
            if opcode == OP_IF:
                condition = stack.pop() if stack else None
                otherwise = stack.pop() if stack else None
                if isinstance(condition, tuple) and condition[0] == "is_action" and isinstance(otherwise, int):
                    regions.append((condition[1], otherwise))
                stack = []
                continue
            if name == "set_global_var":
                value = stack.pop() if stack else None
                flag = stack.pop() if stack else None
                if isinstance(flag, int):
                    found.append((flag, value if isinstance(value, int) else None, regions[-1][0] if regions else None))
                continue
            if name is not None or opcode in (OP_CALL, OP_JUMP) or opcode in COMPARE:
                stack = []
        return found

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
            what = args[1] if len(args) > 1 else None
            if isinstance(what, tuple) and what[0] == "carried" and args[0] == ("who", "dude"):
                add(("taken", (what[1],)))
            else:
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
        elif name in ("obj_is_carrying_obj_pid", "obj_carrying_pid_obj"):
            # What follows depends on an item in the bag: told like a roll,
            # with both ways (a count or the thing itself, so true when the
            # item is carried).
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
    if effect[0] == "taken":
        return "an item changes hands (taken: %s)" % ", ".join(item_name(pid) for pid in effect[1])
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
    real = [roll for roll in rolls if roll["kind"] != "item"]
    if not real and len(rolls) > 1:
        # An item asked about and then fetched from the bag to be taken away
        # is one question, not two: the look that an `if` tests is the one.
        tested = [roll for roll in rolls if "if_at" in roll]
        if len(set(roll["name"] for roll in rolls)) == 1 and tested:
            rolls = tested[:1]
    rolls = real or rolls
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


GAME_ENDS = "THE GAME ENDS on this line (the script gives the game's own signal that it is over)"
# A count of so few seconds is no count: the line is the end of the game.
NO_TIME = 10


def count_text(seconds):
    """What starting a countdown means, for the notes on a line."""
    if seconds <= NO_TIME:
        return ("THE GAME ENDS on this line (it starts a countdown of %d second(s): the place is destroyed with the character inside)" % seconds)
    return ("STARTS A COUNTDOWN of %d seconds of game time: when it runs out the place is destroyed with whoever is still inside, and the game "
            "ends there" % seconds)


_CLOCKS = {}


def game_clocks(bridge, names):
    """The countdowns of the game, from every script that tells one:
    {variable: seconds}. Read once for a build."""
    if "found" not in _CLOCKS:
        found = {}
        for name in sorted(bridge.call("list_files", pattern="scripts\\*.int").get("files") or []):
            answer = bridge.call("read_file", path="scripts\\" + name)
            if not answer.get("ok"):
                continue
            try:
                found.update(Script(base64.b64decode(answer["base64"]), names).clocks_told())
            except (ValueError, struct.error):
                continue
        _CLOCKS["found"] = found
    return _CLOCKS["found"]


def named_term(term, gvars):
    """A thing a script asks for before it offers a line, with its name."""
    if "carry" in term:
        named = {"carry": term["carry"], "item": item_name(term["carry"])}
        if term.get("not"):
            named["not"] = True
        return named
    return {"flag": gvars.get(term["flag"], "flag %d" % term["flag"]), "n": term["flag"], "sign": term["sign"], "value": term["value"]}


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
    clocks = game_clocks(bridge, names)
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
        enders = script.game_enders()
        counts = script.clock_starts(clocks)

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
            asked = script.option_needs(proc) if info["options"] else {}
            for option in info["options"]:
                item = {"iq": option["iq"]}
                if option["msg"] is not None and option["msg"] in messages:
                    item["text"] = messages[option["msg"]][:120]
                if option["proc"] is not None:
                    item["leads_to"] = script.procs[option["proc"]]["name"]
                if asked.get(option.get("at")):
                    # The script offers this line only when ...
                    item["needs"] = [[named_term(term, gvars) for term in group] for group in asked[option["at"]]]
                listed.append(item)
                options += 1
            if listed:
                entry["options"] = listed
            if proc["index"] in enders and proc["name"].lower() not in OWN_BUSINESS:
                entry["ends_game"] = True
                entry["effects"] = ([GAME_ENDS] + [effect for effect in entry.get("effects") or [] if effect != "a cutscene plays"])[:8]
            if proc["index"] in counts and proc["name"].lower() not in OWN_BUSINESS:
                # The line starts a countdown: how many seconds it leaves is
                # the whole difference between its endings.
                entry["count"] = counts[proc["index"]]
                entry["effects"] = ([count_text(entry["count"])] + list(entry.get("effects") or []))[:8]
            if entry:
                procs[proc["name"].lower()] = entry
        if procs:
            result[base] = procs

    with open(out_path, "w") as stream:
        json.dump(result, stream, indent=0, sort_keys=True)
    return len(result), options


# What the character does to a thing: a skill used on it, an item used on
# it, a hand laid on it. The game runs these procedures of the thing's script.
THING_PROCS = {"use_skill_on_p_proc": "skill", "use_obj_on_p_proc": "item", "use_p_proc": "hand"}
COMPARE_SIGNS = {0x8033: "==", 0x8034: "!=", 0x8035: "<=", 0x8036: ">=", 0x8037: "<", 0x8038: ">"}


def thing_of(script, messages):
    """What using a skill, an item or a hand on the thing this script belongs
    to may bring, when that is an ITEM made by the script: a broken suit of
    armour the Repair skill mends, a trophy that hides something. None for a
    script that makes nothing that way.

    Like the rest of the analysis it is static: every way the script can go
    is read, none is followed, so what comes out is what the thing may do,
    not what it will. Told: the items, where they land, the skills and the
    items the script asks about, the roll, the experience, the flags of the
    game it reads (somebody else sets those first: see `things`) and the
    lines it can put on the screen."""
    walked = dict((proc["index"], script.walk(proc)) for proc in script.procs)
    stored = {}
    for events in walked.values():
        for event in events:
            if event[0] == "store":
                stored.setdefault(event[1], []).append(event[2])

    def values(value, depth=0):
        """Every plain number or source a value can stand for."""
        if isinstance(value, tuple) and value[0] == "var" and depth < 4:
            found = set()
            for other in stored.get(value[1], []):
                found |= values(other, depth + 1)
            return found
        return {value} if value is not None else set()

    def numbers(value):
        return sorted(number for number in values(value) if isinstance(number, int))

    def reach(index, seen):
        if index in seen or len(seen) > 40:
            return
        seen.add(index)
        for event in walked[index]:
            if event[0] == "call":
                reach(event[1], seen)

    out = {}
    ways = {}
    for proc in script.procs:
        way = THING_PROCS.get(proc["name"].lower())
        if way is None or proc["body"] <= 0:
            continue
        seen = set()
        reach(proc["index"], seen)
        events = [event for index in sorted(seen) for event in walked[index]]
        made = [event[1] for event in events if event[0] == "made"]
        if not made:
            continue
        if way == "item" and any(THING_PROCS.get(script.procs[index]["name"].lower()) == "skill" for index in seen):
            # An item used on the thing that only hands over to the
            # procedure for a skill: there the skill in use decides, and no
            # skill is in use. (A Tool used on the broken armour of the
            # Brotherhood is answered with "That does nothing." - played.)
            continue
        ways[way] = events
    if not ways:
        return None
    events = [event for way in sorted(ways) for event in ways[way]]
    handed = any(event[0] == "given" for event in events)
    out["makes"] = [{"pid": pid, "item": item_name(pid), "lands": "in your bag" if handed else "on the ground by it"}
                    for pid in sorted(set(event[1] for event in events if event[0] == "made"))]
    out["ways"] = sorted(ways)
    skills, items, flags, needs, carried = set(), set(), {}, [], set()
    for event in events:
        if event[0] == "roll":
            skills.update(number for number in numbers(event[1]) if 0 <= number < len(SKILLS))
        elif event[0] == "carries":
            carried.add(event[1])
        elif event[0] in ("compare", "if"):
            sides = (event[2], event[3]) if event[0] == "compare" else (event[1], 1)
            sign = COMPARE_SIGNS[event[1]] if event[0] == "compare" else "!="
            for left, right in (sides, sides[::-1]):
                if not isinstance(right, int):
                    continue
                if event[0] == "if":
                    right, sign = 0, "!="
                sources = values(left)
                if ("action",) in sources and sign == "==" and 0 <= right < len(SKILLS):
                    skills.add(right)
                if any(isinstance(source, tuple) and source[0] == "pid_of" for source in sources) and sign == "==" and right > 0:
                    items.add(right)
                for source in sources:
                    if isinstance(source, tuple) and source[0] == "gvar":
                        flags.setdefault(source[1], []).append((sign if (left, right) == sides or event[0] == "if" else {"<": ">", ">": "<", "<=": ">=", ">=": "<="}.get(sign, sign), right))
                    if isinstance(source, tuple) and source[0] == "has_skill" and isinstance(source[1], int) and 0 <= source[1] < len(SKILLS):
                        needs.append({"skill": SKILLS[source[1]], "against": right})
    if skills:
        out["skills"] = sorted(SKILLS[number] for number in skills)
    if items:
        out["items"] = [{"pid": pid, "item": item_name(pid)} for pid in sorted(items)]
    if carried:
        out["carried"] = [{"pid": pid, "item": item_name(pid)} for pid in sorted(carried)]
    if any(event[0] == "roll" for event in events):
        out["roll"] = True
    if needs:
        out["compares_skill"] = [dict(pair) for pair in sorted(set(tuple(sorted(need.items())) for need in needs))]
    experience = sorted(set(number for event in events if event[0] == "xp" for number in numbers(event[1]) if number > 0))
    if experience:
        out["xp"] = experience[-1]
    if flags:
        out["reads"] = dict((str(flag), sorted(set(tests))) for flag, tests in flags.items())
        out["sets"] = dict((str(flag), numbers_set) for flag, numbers_set in (
            (flag, sorted(set(number for event in events if event[0] == "set" and event[1] == flag for number in numbers(event[2])))) for flag in flags) if numbers_set)

    def lines(value, depth=0):
        if isinstance(value, tuple) and value[0] == "msg" and isinstance(value[1], int):
            return [value[1]]
        if isinstance(value, tuple) and value[0] == "sum" and depth < 6:
            return lines(value[1], depth + 1) + lines(value[2], depth + 1)
        return []
    said = []
    for event in events:
        if event[0] == "says":
            text = " ... ".join(messages[number] for number in lines(event[1]) if number in messages)
            if text and text not in said:
                said.append(text)
    if said:
        out["says"] = [text[:110] for text in said[:8]]
    return out


def holds(test, value):
    sign, number = test
    return {"==": value == number, "!=": value != number, "<": value < number, ">": value > number, "<=": value <= number, ">=": value >= number}[sign]


def things(bridge, dialogs, out_path):
    """Things that make an item when a skill or an item is used on them (or
    a hand): agent/knowledge/things.json, by the name of the thing's script.
    For each: `thing_of`, the thing's own description from the list of the
    game's scripts, and - when the script reads a flag of the game before it
    does anything - who sets that flag first: the conversation and the line
    of it, with what that line takes and gives. That is how a part carried
    to a mechanic and the suit of armour on his worktable belong together.
    Run after `build` (it reads the dialogs built there). Returns the count."""
    names = opcode_names()
    gvars = gvar_names()
    listing = bridge.call("read_file", path="scripts\\scripts.lst")
    described = {}
    if listing.get("ok"):
        for line in base64.b64decode(listing["base64"]).decode("latin-1").splitlines():
            if ";" in line:
                described[os.path.splitext(line.split(";")[0].strip())[0].lower()] = line.split(";", 1)[1].split("#")[0].strip()
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    found = {}
    setters = {}   # flag -> [(script, procedure, value)]
    for name in sorted(files):
        answer = bridge.call("read_file", path="scripts\\" + name)
        if not answer.get("ok"):
            continue
        try:
            script = Script(base64.b64decode(answer["base64"]), names)
        except (ValueError, struct.error):
            continue
        base = os.path.splitext(name)[0].lower()
        for proc in script.procs:
            for event in script.walk(proc):
                if event[0] == "set" and isinstance(event[2], int):
                    setters.setdefault(event[1], []).append((base, proc["name"].lower(), event[2]))
        if not any(proc["name"].lower() in THING_PROCS for proc in script.procs):
            continue
        messages = {}
        text = bridge.call("read_file", path="text\\english\\dialog\\%s.msg" % base)
        if text.get("ok"):
            messages = parse_messages(base64.b64decode(text["base64"]))
        entry = thing_of(script, messages)
        if entry:
            entry["thing"] = described.get(base, base)
            found[base] = entry

    for base, entry in found.items():
        first = []
        for flag, tests in (entry.get("reads") or {}).items():
            flag = int(flag)
            entry.setdefault("flags", {})[str(flag)] = gvars.get(flag, "flag %d" % flag)
            for other, proc, value in setters.get(flag, []):
                # Somebody else's doing that lets this thing go on: a value
                # that passes a test the thing makes of the flag.
                if other == base or not any(holds(test, value) for test in tests if test[0] != "!=" or test[1] == 0):
                    continue
                step = {"who": other, "sets": value}
                step.update(line_to(dialogs.get(other) or {}, proc))
                if step not in first:
                    first.append(step)
        if first:
            # The furthest step first: the one that hands something over.
            entry["first"] = sorted(first, key=lambda step: (-len(step.get("takes") or []), -step["sets"]))[:4]
        entry.pop("reads", None)
    with open(out_path, "w") as stream:
        json.dump(found, stream, indent=0, sort_keys=True)
    return len(found)


# What has to happen to a thing or a person for the game to call a procedure
# of its script, by the number `script_action` gives and by the procedure's
# name.
ACTIONS = {18: "it is killed or destroyed", 14: "it is damaged (a weapon, an explosive)", 6: "it is used by hand", 8: "a skill is used on it",
           7: "an item is used on it", 2: "the character steps on its ground", 15: "its map is entered", 22: "a timer of its own runs out",
           12: "by itself, when its script sees fit", 11: "it is talked to", 4: "it is picked up", 13: "in a fight with it"}
PROC_ACTIONS = {"destroy_p_proc": 18, "damage_p_proc": 14, "use_p_proc": 6, "use_skill_on_p_proc": 8, "use_obj_on_p_proc": 7, "spatial_p_proc": 2,
                "map_enter_p_proc": 15, "timed_event_p_proc": 22, "critter_p_proc": 12, "pickup_p_proc": 4, "talk_p_proc": 11, "combat_p_proc": 13}
# Where a conversation begins.
TALK_STARTS = ("talk_p_proc", "do_dialogue")


def quest_table(bridge):
    """The tasks of the Pip-Boy, all of them: [(place, text, flag number)].
    The game keeps them as a table of flags by place (pipboy.cc) and takes
    their words from pipboy.msg; a task is open while its flag is 1 and done
    when it is anything else above 0."""
    source = open(os.path.join(ROOT, "src", "game", "pipboy.cc"), encoding="latin-1").read()
    table = re.search(r"sthreads\[QUEST_LOCATION_COUNT\]\[QUEST_PER_LOCATION_COUNT\]\s*=\s*\{(.*?)\n\};", source, re.S)
    answer = bridge.call("read_file", path="text\\english\\game\\pipboy.msg")
    if table is None or not answer.get("ok"):
        return []
    words = parse_messages(base64.b64decode(answer["base64"]))
    numbers = dict((name, index) for index, name in gvar_names().items())
    found = []
    for place, row in enumerate(re.findall(r"\{(.*?)\}", table.group(1), re.S)):
        for slot, name in enumerate(part.strip() for part in re.sub(r"//[^\n]*", "", row).split(",") if part.strip()):
            if name == "0":
                break
            flag = numbers.get(name[5:].lower() if name.startswith("GVAR_") else name.lower())
            text = words.get(701 + 10 * place + slot)
            if flag is not None and text:
                found.append((words.get(700 + 10 * place, ""), text, flag))
    return found


def GVARS():
    """The names of the game's variables, read once."""
    if not hasattr(GVARS, "names"):
        GVARS.names = gvar_names()
    return GVARS.names


def line_paths(script, infos, target, messages):
    """The ways through a conversation to the procedure `target`, from
    where the talk begins: the lines to say (with the Intelligence each asks
    for), the rolls that have to pass or fail on the way and the things that
    have to be in the bag. A conversation of this game is procedures that
    offer lines (each line names the procedure it leads to) and that call
    one another, often on the outcome of a roll. The cheapest way is given
    (a line costs little, a roll much: a roll can fail), and beside it the
    cheapest way that shows a thing from the bag, when there is one - the
    game often has a way of proof next to a way of talk alone. A roll both
    of whose outcomes lead on decides nothing and is left out. Returns
    [(how the way begins, [steps])], empty when no way leads there."""
    edges = []   # (from, to, step, the other outcome's procedures)
    for index, info in enumerate(infos):
        if index == 0:
            continue
        asked = script.option_needs(script.procs[index]) if info["options"] else {}
        for option in info["options"]:
            if option.get("proc") is not None:
                said = {"say": messages.get(option.get("msg"), "")[:150], "iq": option.get("iq", 0), "to": script.procs[option["proc"]]["name"].lower()}
                if asked.get(option.get("at")):
                    said["needs"] = asked[option["at"]]
                edges.append((index, option["proc"], said, []))
        for callee in info["calls"]:
            step, other = {}, []
            for roll in info["rolls"]:
                for outcome, against in (("passed", "failed"), ("failed", "passed")):
                    if callee in (roll.get(outcome) or {}).get("calls", []):
                        other = (roll.get(against) or {}).get("calls", [])
                        if roll["kind"] == "item":
                            step = {"carry": item_name(roll["name"]), "pid": roll["name"], "must": "have it" if outcome == "passed" else "not have it"}
                        else:
                            step = {"roll": roll.get("name") or "?", "kind": roll["kind"], "mod": roll.get("mod") or 0, "must": "pass" if outcome == "passed" else "fail"}
            edges.append((index, callee, step, other))
    names = [proc["name"].lower() for proc in script.procs]

    def cost(step):
        # (A line the script offers only with a thing in the bag costs as much as showing the thing.)
        return 1 + 3 * len(step.get("needs") or []) if "say" in step else 3 if "carry" in step else 6 if "roll" in step else 0

    def routes(goal):
        """From every procedure that can reach `goal`: what the cheapest
        way costs and its first step."""
        best, hop = {goal: 0}, {}
        changed = True
        while changed:   # the conversations are small: a few dozen procedures
            changed = False
            for source, to, step, other in edges:
                if to in best and best[to] + cost(step) < best.get(source, 10 ** 9):
                    best[source] = best[to] + cost(step)
                    hop[source] = (to, step, other)
                    changed = True
        return best, hop

    def begins(index):
        name = names[index]
        if name in TALK_STARTS or name == "start":
            return "talk"
        return PROC_ACTIONS.get(name) if name in PROC_ACTIONS else None

    def walk_from(index, hop, goal, reach):
        steps = []
        while index != goal:
            to, step, other = hop[index]
            decides = not any(callee in reach for callee in other)
            if step and (decides or "say" in step):
                # What the script asks before it offers the line comes first, as a step of its own.
                for group in step.get("needs") or []:
                    thing = next((term for term in group if "carry" in term), None)
                    flags = [named_term(term, GVARS()) for term in group if "flag" in term]
                    if thing is not None:
                        before = {"carry": item_name(thing["carry"]), "pid": thing["carry"], "must": "not have it" if thing.get("not") else "have it",
                                  "for_line": step["say"][:100]}
                        if flags:
                            before["or_flag"] = flags[0]["flag"]
                    else:
                        before = {"flag": flags[0]["flag"], "sign": flags[0]["sign"], "value": flags[0]["value"], "must": "be so", "for_line": step["say"][:100]}
                    steps.append(before)
                steps.append(dict((key, value) for key, value in step.items() if key != "needs"))
            index = to
        return steps

    best, hop = routes(target)
    starts = sorted((index for index in best if index != target and begins(index) is not None),
                    key=lambda index: (begins(index) != "talk", best[index]))
    if not starts:
        return []
    first = starts[0]
    found = [(begins(first), walk_from(first, hop, target, best))]
    # The cheapest way that shows a thing from the bag.
    shown = None
    for source, to, step, other in edges:
        if step.get("must") == "have it" and to in best and not any(part.get("pid") == step["pid"] for part in found[0][1]):
            before, hop_before = routes(source)
            entries = [index for index in before if begins(index) == "talk"] or [index for index in before if begins(index) is not None]
            if not entries:
                continue
            entry = min(entries, key=lambda index: before[index])
            total = before[entry] + cost(step) + best[to]
            if shown is None or total < shown[0]:
                shown = (total, (begins(entry), walk_from(entry, hop_before, source, before) + [step] + walk_from(to, hop, target, best)))
    if shown is not None:
        found.append(shown[1])
    return found


def tasks(bridge, out_path):
    """What finishes each task of the Pip-Boy, read from the scripts:
    agent/knowledge/tasks.json, by the task's words. A task is done when its
    flag is set to something other than 1, and the scripts that do it are
    few: for each of them the way is written out - a conversation line by
    line with its rolls and the things it asks for, or what has to happen to
    a thing (killed, damaged, used, a skill used on it) - and, for a thing
    the way asks for, the conversations that hand it over. This is how a
    task that looks like one great fight turns out to have a way of words,
    with a holodisk somebody else gives. Run after `build` (it needs the
    names of the items). Returns the count of tasks with a known way."""
    names = opcode_names()
    gvars = gvar_names()
    clocks = game_clocks(bridge, names)
    quests = quest_table(bridge)
    flags = dict((flag, (place, text)) for place, text, flag in quests)
    listing = bridge.call("read_file", path="scripts\\scripts.lst")
    described = {}
    if listing.get("ok"):
        for line in base64.b64decode(listing["base64"]).decode("latin-1").splitlines():
            if ";" in line:
                described[os.path.splitext(line.split(";")[0].strip())[0].lower()] = line.split(";", 1)[1].split("#")[0].strip()
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    found = dict((text, {"flag": gvars.get(flag, "flag %d" % flag), "place": place, "ways": []}) for place, text, flag in quests)
    loaded = {}     # script -> (Script, infos, messages), kept for the things a way asks for
    givers = {}     # item -> [(script, procedure index)]

    def load(base):
        if base not in loaded:
            answer = bridge.call("read_file", path="scripts\\%s.int" % base)
            script = None
            if answer.get("ok"):
                try:
                    script = Script(base64.b64decode(answer["base64"]), names)
                except (ValueError, struct.error):
                    script = None
            infos = [script.analyse(proc) for proc in script.procs] if script else []
            messages = {}
            text = bridge.call("read_file", path="text\\english\\dialog\\%s.msg" % base)
            if text.get("ok"):
                messages = parse_messages(base64.b64decode(text["base64"]))
            loaded[base] = (script, infos, messages)
        return loaded[base]

    def ways_of(base, script, infos, messages, index, action=None):
        """The ways one procedure is reached: by a conversation, or by what
        has to happen to the thing."""
        name = script.procs[index]["name"].lower()
        what = described.get(base, "")
        talks = any(info["options"] or info["reply"] is not None for info in infos)
        if name in ("start", "..............") or name in PROC_ACTIONS and name not in TALK_STARTS:
            number = action if name == "start" else PROC_ACTIONS.get(name)
            if number is None or number == 1:
                return []
            if number == 11:
                return [{"script": base, "what": what, "how": "talk", "steps": []}]
            way = {"script": base, "what": what, "how": "happens", "when": ACTIONS.get(number, "its script is called (%d)" % number)}
            if index in script.clock_starts(clocks):
                way["count"] = script.clock_starts(clocks)[index]
            if number == 8:
                skill = next((roll["name"] for roll in infos[index]["rolls"] if roll["kind"] == "skill" and roll.get("name")), None)
                if skill:
                    way["skill"] = skill
            return [way]
        if not talks:
            return []
        found = []
        for begins, steps in line_paths(script, infos, index, messages):
            way = {"script": base, "what": what, "how": "talk", "steps": steps}
            if index in script.clock_starts(clocks):
                way["count"] = script.clock_starts(clocks)[index]
            if begins != "talk":
                way["when"] = ACTIONS.get(begins, "its script is called")
            said = infos[index]["reply"]
            if said is not None and said in messages:
                way["ends_with"] = messages[said][:140]
            # What every line that leads straight here says: one of them may
            # tell what the others only name by a number (a code and its meaning).
            lines = sorted(set(messages.get(option.get("msg"), "") for info in infos for option in info["options"] if option.get("proc") == index), key=len)
            if len(lines) > 1 and lines[-1] and lines[-1] != (steps[-1].get("say") if steps else None):
                way["also_said_as"] = lines[-1][:170]
            # A skill used on the thing, decided by a roll, is often what
            # opens its conversation at all (a computer that says "Access
            # denied." until it is hacked).
            opener = next((roll["name"] for proc, info in zip(script.procs, infos) if proc["name"].lower() == "use_skill_on_p_proc"
                           for roll in info["rolls"] if roll["kind"] == "skill" and roll.get("name")), None)
            if opener:
                way["skill_first"] = opener
            found.append(way)
        return found

    for name in sorted(files):
        base = os.path.splitext(name)[0].lower()
        script, infos, messages = load(base)
        if script is None:
            loaded.pop(base, None)
            continue
        keep = False
        for proc, info in zip(script.procs, infos):
            if proc["index"] == 0:
                continue   # the script as a whole: its procedures are read one by one
            for effect in info["effects"]:
                if isinstance(effect, tuple) and effect[0] == "given" and proc["name"].lower() not in OWN_BUSINESS:
                    for pid in effect[1]:
                        givers.setdefault(pid, []).append((base, proc["index"]))
                        keep = True
            lower = proc["name"].lower()
            sets = script.sets_by_action(proc) if lower == "start" else [(effect[1], effect[2], None) for effect in info["effects"]
                                                                         if isinstance(effect, tuple) and effect[0] == "gvar"]
            for flag, value, action in sets:
                if flag not in flags or value in (None, 0, 1):
                    continue
                entry = found[flags[flag][1]]
                for way in ways_of(base, script, infos, messages, proc["index"], action):
                    if way not in entry["ways"]:
                        entry["ways"].append(way)
                        keep = True
        if not keep:
            loaded.pop(base, None)

    # The things a way asks for, and the conversations that hand them over.
    for entry in found.values():
        needs = {}
        for way in entry["ways"]:
            for step in way.get("steps") or []:
                if step.get("carry") and step.get("must") == "have it" and step["carry"] not in needs:
                    sources = []
                    for base, index in givers.get(step["pid"], [])[:4]:
                        script, infos, messages = load(base)
                        paths = line_paths(script, infos, index, messages) if script else []
                        said = [part["say"] for part in (paths[0][1] if paths else []) if part.get("say")]
                        source = {"script": base, "what": described.get(base, "")}
                        if said:
                            source["line"] = said[-1]
                        if source not in sources:
                            sources.append(source)
                    needs[step["carry"]] = {"pid": step["pid"], "from": sources}
        if needs:
            entry["needs"] = needs
    found = dict((text, entry) for text, entry in found.items() if entry["ways"])
    with open(out_path, "w") as stream:
        json.dump(found, stream, indent=0, sort_keys=True)
    return len(found)


def place_tasks(tasks_path, maps_path):
    """Writes into tasks.json where the things and people of each way
    stand, from the atlas (the scripts the survey was asked to mark)."""
    if not (os.path.exists(tasks_path) and os.path.exists(maps_path)):
        return 0
    with open(tasks_path) as stream:
        found = json.load(stream)
    with open(maps_path) as stream:
        maps = json.load(stream)

    def spots(base):
        return [{"file": one["file"], "name": one.get("name", ""), "town": one.get("town", ""), "level": level["level"]}
                for one in sorted(maps.values(), key=lambda one: one.get("file", "")) for level in one.get("levels", []) if base in (level.get("marks") or [])]
    placed = 0
    for entry in found.values():
        for way in entry.get("ways") or []:
            at = spots(way["script"])
            if at:
                way["at"] = at
                placed += 1
        for need in (entry.get("needs") or {}).values():
            for source in need.get("from") or []:
                at = spots(source["script"])
                if at:
                    source["at"] = at
    with open(tasks_path + ".new", "w") as stream:
        json.dump(found, stream, indent=0, sort_keys=True)
    os.replace(tasks_path + ".new", tasks_path)
    return placed


def task_scripts(tasks_path):
    """The scripts tasks.json speaks of: the survey marks where they stand."""
    if not os.path.exists(tasks_path):
        return ()
    with open(tasks_path) as stream:
        found = json.load(stream)
    names = set()
    for entry in found.values():
        names.update(way["script"] for way in entry.get("ways") or [])
        names.update(source["script"] for need in (entry.get("needs") or {}).values() for source in need.get("from") or [])
    return tuple(sorted(names))


def locks(bridge, out_path):
    """What a locked thing opens to, read from its script:
    agent/knowledge/locks.json. `things`, by the script of a door, a locker
    or a safe that the script itself can unlock: the ways - a skill used on
    it (the roll and what is taken off it), an item used on it (which, and
    the roll then), or a flag of the game its script reads when a hand is
    laid on it, with who sets that flag (`set_by`: a thing that is used by
    hand - a tape with a code scratched on it - or a line of a
    conversation). `keys`, by the script of such a thing: what it says when
    used and what it opens. `answers`, by the script of any thing: the
    skills and the items its script rolls for when they are used on it,
    lock or no lock (the emitter of a force field and the Repair skill; a
    roll whose outcome the script never reads is no answer). `works`, by
    the script of a thing or a person: what it does (uses, opens, unlocks,
    removes) to the thing of another script of the same map, and in which
    of its procedures - the bookcase that slides a wall away, the emitter
    whose end takes a force field with it. `hexes`, by the script of a
    thing: the hexes it compares the character's place with when a hand is
    laid on it. `risks`, by the script of a thing: what working its lock
    can cost by that script itself - the flags of the game it sets, an
    explosion, a hurt. A script on an item belongs to that one item,
    not to its kind (of the many tapes of the game one carries a door's
    code), so a key is known by the script the game names for it. Returns
    the count of things."""
    names = opcode_names()
    gvars = gvar_names()
    listing = bridge.call("read_file", path="scripts\\scripts.lst")
    described = {}
    if listing.get("ok"):
        for line in base64.b64decode(listing["base64"]).decode("latin-1").splitlines():
            if ";" in line:
                described[os.path.splitext(line.split(";")[0].strip())[0].lower()] = line.split(";", 1)[1].split("#")[0].strip()
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    unlock = dict((name, number) for number, name in names.items()).get("obj_unlock")
    scripts = {}
    setters = {}   # flag -> [(script, procedure, value, action)]
    for name in sorted(files):
        answer = bridge.call("read_file", path="scripts\\" + name)
        if not answer.get("ok"):
            continue
        try:
            script = Script(base64.b64decode(answer["base64"]), names)
        except (ValueError, struct.error):
            continue
        base = os.path.splitext(name)[0].lower()
        scripts[base] = script
        for proc in script.procs:
            if proc["index"] == 0:
                continue
            lower = proc["name"].lower()
            for flag, value, action in script.sets_by_action(proc):
                if isinstance(value, int) and value != 0:
                    setters.setdefault(flag, []).append((base, proc["index"], value, action if lower == "start" else PROC_ACTIONS.get(lower)))

    def messages_of(base):
        text = bridge.call("read_file", path="text\\english\\dialog\\%s.msg" % base)
        return parse_messages(base64.b64decode(text["base64"])) if text.get("ok") else {}

    def said(events, messages, start=0):
        for event in events[start:]:
            if event[0] == "says" and isinstance(event[1], tuple) and event[1][0] == "msg" and event[1][1] in messages:
                return messages[event[1][1]][:170]
        return None

    def unlocks(script, proc):
        """Whether a procedure (or one it calls) unlocks the thing."""
        seen, queue = set(), [proc]
        while queue:
            one = queue.pop()
            if one["index"] in seen or one["body"] <= 0:
                continue
            seen.add(one["index"])
            data, position = script.data, one["body"]
            while position + 2 <= one["end"]:
                opcode = struct.unpack(">H", data[position:position + 2])[0]
                position += 2
                if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                    position += 4
                elif opcode == unlock:
                    return True
            queue += [script.procs[event[1]] for event in script.walk(one) if event[0] == "call" and 0 < event[1] < len(script.procs)]
        return False

    def events_of(script, proc):
        """What a procedure does, with what the procedures it calls do put
        in where they are called (one step deep: a door's own procedure for
        a lock that is also trapped)."""
        events = []
        for event in script.walk(proc):
            if event[0] == "call" and 0 < event[1] < len(script.procs) and script.procs[event[1]]["index"] != proc["index"]:
                events += [inner for inner in script.walk(script.procs[event[1]]) if inner[0] != "call"]
            else:
                events.append(event)
        return events

    def skill_ways(script, proc):
        """The skills a thing's script rolls when a skill is used on it."""
        ways, asked = [], None
        for event in events_of(script, proc):
            if event[0] == "compare" and event[1] == 0x8033 and ("action",) in event[2:]:
                asked = next((part for part in event[2:] if isinstance(part, int)), None)
            elif event[0] == "roll":
                skill = event[1] if isinstance(event[1], int) else asked
                if skill is not None and 0 <= skill < len(SKILLS) and isinstance(event[2], int):
                    way = {"how": "skill", "skill": SKILLS[skill], "mod": event[2]}
                    if way not in ways:
                        ways.append(way)
        return ways

    def item_ways(script, proc):
        """The items a thing's script asks for when an item is used on it,
        each with the roll that follows (an item the script does not name
        in a way read here is left as 'an item')."""
        ways, shown, held = [], None, set()
        for event in events_of(script, proc):
            if event[0] == "store" and isinstance(event[2], tuple) and event[2][0] == "pid_of":
                held.add(event[1])   # a variable of the script that keeps what kind of item was used
            elif event[0] == "compare" and event[1] == 0x8033 and any(
                    isinstance(part, tuple) and (part[0] == "pid_of" or (part[0] == "var" and part[1] in held)) for part in event[2:]):
                shown = next((part for part in event[2:] if isinstance(part, int)), None)
            elif event[0] == "roll" and isinstance(event[1], int) and 0 <= event[1] < len(SKILLS) and isinstance(event[2], int):
                way = {"how": "item", "pid": shown, "name": item_name(shown) if shown is not None else None, "skill": SKILLS[event[1]], "mod": event[2]}
                if way not in ways:
                    ways.append(way)
                shown = None
        return ways

    things, keys, answers = {}, {}, {}
    for base, script in sorted(scripts.items()):
        procs = dict((proc["name"].lower(), proc) for proc in script.procs if proc["index"] != 0)
        if "critter_p_proc" in procs or "talk_p_proc" in procs:
            continue
        # What its script answers at all when a skill or an item is used on
        # it, lock or no lock: a force field's emitter, a computer.
        told = (skill_ways(script, procs["use_skill_on_p_proc"]) if "use_skill_on_p_proc" in procs and script.reads_roll(procs["use_skill_on_p_proc"]) else []) + \
               (item_ways(script, procs["use_obj_on_p_proc"]) if "use_obj_on_p_proc" in procs and script.reads_roll(procs["use_obj_on_p_proc"]) else [])
        if told:
            answers[base] = {"what": described.get(base, ""), "ways": told}
        ways = []
        messages = None
        # A skill used on it.
        proc = procs.get("use_skill_on_p_proc")
        if proc is not None and unlocks(script, proc):
            messages = messages_of(base)
            ways += skill_ways(script, proc)
        # An item used on it.
        proc = procs.get("use_obj_on_p_proc")
        if proc is not None and unlocks(script, proc):
            messages = messages if messages is not None else messages_of(base)
            ways += [way for way in item_ways(script, proc) if way.get("pid") is not None]
        # A hand laid on it: a flag of the game read before it opens.
        proc = procs.get("use_p_proc")
        if proc is not None and unlocks(script, proc):
            messages = messages if messages is not None else messages_of(base)
            events = script.walk(proc)
            for index, event in enumerate(events):
                if event[0] != "compare" or event[1] != 0x8033:
                    continue
                flag = next((part[1] for part in event[2:] if isinstance(part, tuple) and part[0] == "gvar"), None)
                value = next((part for part in event[2:] if isinstance(part, int)), None)
                if flag is None or not value:
                    continue
                way = {"how": "flag", "flag": gvars.get(flag, "flag %d" % flag), "says": said(events, messages, index), "set_by": []}
                for setter, proc_index, set_value, action in setters.get(flag, []):
                    if set_value != value or setter == base:
                        continue
                    other = scripts[setter]
                    other_messages = messages_of(setter)
                    source = {"script": setter, "what": described.get(setter, ""), "says": said(other.walk(other.procs[proc_index]), other_messages)}
                    person = any(proc["name"].lower() in ("critter_p_proc", "talk_p_proc") for proc in other.procs)
                    if action == 6 and not person:
                        source["how"] = "used by hand"
                        keys.setdefault(setter, {"what": described.get(setter, ""), "says": source["says"], "opens": []})
                        if base not in keys[setter]["opens"]:
                            keys[setter]["opens"].append(base)
                    else:
                        infos = [other.analyse(one) for one in other.procs]
                        paths = line_paths(other, infos, proc_index, other_messages) if any(info["options"] or info["reply"] is not None for info in infos) else []
                        lines = [part["say"] for part in (paths[0][1] if paths else []) if part.get("say")]
                        source["how"] = "a conversation" if lines or person else ACTIONS.get(action, "its script sets it")
                        if lines:
                            source["line"] = lines[-1]
                    if source not in way["set_by"]:
                        way["set_by"].append(source)
                if way not in ways:
                    ways.append(way)
        if ways:
            things[base] = {"what": described.get(base, ""), "ways": ways}
            # A script that counts the tries that failed and, past a number
            # of them, sets a flag of the game: the alarm of a base.
            for name in ("use_skill_on_p_proc", "use_obj_on_p_proc"):
                proc = procs.get(name)
                for event in (script.walk(proc) if proc is not None else []):
                    if event[0] != "call" or not 0 < event[1] < len(script.procs):
                        continue
                    inner = script.walk(script.procs[event[1]])
                    limit = next((part for one in inner if one[0] == "compare" and one[1] == 0x8038 for part in one[2:] if isinstance(part, int)), None)
                    flag = next((one[1] for one in inner if one[0] == "set" and isinstance(one[2], int) and one[2] != 0), None)
                    if limit is not None and flag is not None:
                        things[base]["alarm"] = {"after": limit, "flag": gvars.get(flag, "flag %d" % flag)}
    # What works what: a script that does something to a thing another
    # script of the map gave away under a name. Kept where the thing worked
    # is a thing (nobody's own script), whoever works it.
    persons = dict((base, script.person()) for base, script in scripts.items())
    owners, deeds = {}, {}
    for base, script in scripts.items():
        names_given, done = script.shared()
        for name in names_given:
            owners.setdefault(name, set()).add(base)
        if done:
            deeds[base] = done
    works = {}
    for base, done in sorted(deeds.items()):
        for name, what, where in done:
            targets = sorted(target for target in owners.get(name, ()) if target != base and not persons.get(target))
            if not targets:
                continue
            entry = {"does": what, "of": targets, "in": where, "person": bool(persons.get(base))}
            if entry not in works.setdefault(base, []):
                works[base].append(entry)
    # What working a thing's lock can cost, by the thing's own script.
    risks = {}
    for base, script in sorted(scripts.items()):
        if persons.get(base):
            continue
        flags, does = script.lock_risks()
        if flags or does:
            risks[base] = {"flags": sorted(gvars.get(flag, "flag %d" % flag) for flag in flags), "does": sorted(does)}
    # What a thing's own script does to the thing itself by its own clock
    # (a force field that puts itself back while the alarm of its base is
    # up), and who switches the variable of the game it goes by.
    holds = {}
    for base, script in sorted(scripts.items()):
        if persons.get(base):
            continue
        kept = script.keeps_itself()
        if kept and any(part.get("shown") or part.get("hidden") for part in kept.values()):
            holds[base] = kept
    # (The variable a thing goes by at the map's every look at itself: what a
    # script does once, on the way into its map, is told with the thing.)
    wanted_flags = sorted(set(rule[0] for kept in holds.values() for kind in ("shown", "hidden") for rule in (kept.get("update") or {}).get(kind) or []))

    def reach(script):
        """(calls, entries): what each procedure calls, and from which of
        the procedures the game itself runs (a hand, a skill, an item, a
        talk...) each procedure is reached."""
        calls = {}
        for proc in script.procs:
            if proc["index"] != 0:
                calls[proc["index"]] = set(event[1] for event in script.walk(proc) if event[0] == "call" and 0 < event[1] < len(script.procs))
        entries = {}
        for proc in script.procs:
            lower = proc["name"].lower()
            if proc["index"] == 0 or lower not in PROC_ACTIONS:
                continue
            seen, queue = set(), [proc["index"]]
            while queue:
                one = queue.pop()
                if one not in seen:
                    seen.add(one)
                    queue += list(calls.get(one, ()))
            for one in seen:
                entries.setdefault(one, set()).add(lower)
        return calls, entries

    def reads_of(script, proc):
        """The variables of the game a procedure reads."""
        tokens = script.tokens(proc)
        return set(tokens[index - 1][1] for index, (opcode, _value) in enumerate(tokens)
                   if index >= 1 and script.names.get(opcode) == "global_var" and tokens[index - 1][0] == PUSH_INT)

    switches = {}
    for flag in wanted_flags:
        by = []
        for base, script in sorted(scripts.items()):
            if base in holds:
                continue   # (the thing's own doing is told with the thing)
            calls, entries = None, None
            for proc in script.procs:
                if proc["index"] == 0:
                    continue
                values = sorted(set(value for one, value, _action in script.sets_by_action(proc) if one == flag and isinstance(value, int)))
                if not values:
                    continue
                if calls is None:
                    calls, entries = reach(script)
                lower = proc["name"].lower()
                when = sorted(entries.get(proc["index"]) or ([lower] if lower in PROC_ACTIONS else []))
                # What the script reads on the way to it: the procedure itself and whatever calls it.
                above = [one for one in script.procs if one["index"] != 0 and (one["index"] == proc["index"] or proc["index"] in calls.get(one["index"], ()))]
                read = sorted(set(one for caller in above for one in reads_of(script, caller)) - {flag})
                found = next((one for one in by if one["script"] == base and one["when"] == when), None)
                if found is None:
                    # (Somebody who lives by himself, not a thing that has lines to say: a radio talks.)
                    alive = any(one["name"].lower() in ("critter_p_proc", "combat_p_proc") for one in script.procs)
                    found = {"script": base, "what": described.get(base, ""), "person": alive, "when": when, "values": [], "reads": []}
                    by.append(found)
                found["values"] = sorted(set(found["values"]) | set(values))
                found["reads"] = sorted(set(found["reads"]) | set(read))
        for one in by:
            needs = []
            for read in one.pop("reads"):
                others = sorted(set((setter, scripts[setter].procs[proc_index]["name"].lower()) for setter, proc_index, _value, _action in setters.get(read, [])
                                    if setter != one["script"] and setter not in holds))
                if not others:
                    continue
                need = {"flag": read, "name": gvars.get(read, "flag %d" % read)}
                if len(others) > 3:
                    need["many"] = len(others)
                else:
                    need["set_by"] = [{"script": setter, "what": described.get(setter, ""), "when": where,
                                       "ways": [way for way in (answers.get(setter) or {}).get("ways") or []
                                                if (where == "use_obj_on_p_proc") == (way.get("how") == "item")] if where in ("use_obj_on_p_proc", "use_skill_on_p_proc") else []}
                                      for setter, where in others]
                needs.append(need)
            if needs:
                one["needs"] = needs
        if by:
            switches[str(flag)] = {"name": gvars.get(flag, "flag %d" % flag), "by": by}
    flag_names = dict((str(flag), gvars.get(flag, "flag %d" % flag)) for kept in holds.values() for part in kept.values()
                      for flag in [rule[0] for kind in ("shown", "hidden") for rule in part.get(kind) or []] + [one for rule in part.get("sets") or [] for one in (rule[0], rule[2])])
    # (A name many scripts put themselves under is no one thing: the list a
    # map keeps of whoever is to be removed.)
    works = dict((base, done) for base, done in ((base, [one for one in done if len(one["of"]) <= 3]) for base, done in works.items()) if done)
    hexes = dict((base, found) for base, found in ((base, script.hand_hexes()) for base, script in sorted(scripts.items())) if found)
    named = set(works) | set(hexes) | set(target for done in works.values() for one in done for target in one["of"]) | set(holds)
    with open(out_path, "w") as stream:
        json.dump({"things": things, "keys": keys, "answers": answers, "works": works, "hexes": hexes, "risks": risks,
                   "holds": holds, "switches": switches, "flag_names": flag_names,
                   "what": dict((base, described[base]) for base in named if described.get(base))}, stream, indent=0, sort_keys=True)
    return len(things)


def place_locks(locks_path, maps_path):
    """Writes into locks.json where each locked thing stands, from the
    atlas (the scripts the survey was asked to mark)."""
    if not (os.path.exists(locks_path) and os.path.exists(maps_path)):
        return 0
    with open(locks_path) as stream:
        found = json.load(stream)
    with open(maps_path) as stream:
        maps = json.load(stream)
    placed = 0
    for base, entry in (found.get("things") or {}).items():
        spots = [{"file": one["file"], "name": one.get("name", ""), "town": one.get("town", ""), "level": level["level"]}
                 for one in sorted(maps.values(), key=lambda one: one.get("file", "")) for level in one.get("levels", []) if base in (level.get("marks") or [])]
        if spots:
            entry["at"] = spots
            placed += 1
    # The things that switch what another thing goes by (the computer of a
    # base's force fields), the things those need first, and every thing
    # that answers a skill or an item: where each stands.
    def spots_of(base):
        return [{"file": one["file"], "name": one.get("name", ""), "town": one.get("town", ""), "level": level["level"]}
                for one in sorted(maps.values(), key=lambda one: one.get("file", "")) for level in one.get("levels", []) if base in (level.get("marks") or [])]
    for entry in (found.get("switches") or {}).values():
        for one in entry.get("by") or []:
            spots = spots_of(one["script"])
            if spots:
                one["at"] = spots
            for need in one.get("needs") or []:
                for source in need.get("set_by") or []:
                    spots = spots_of(source["script"])
                    if spots:
                        source["at"] = spots
    for base, entry in (found.get("answers") or {}).items():
        spots = spots_of(base)
        if spots:
            entry["at"] = spots
    with open(locks_path + ".new", "w") as stream:
        json.dump(found, stream, indent=0, sort_keys=True)
    os.replace(locks_path + ".new", locks_path)
    return placed


def lock_scripts(locks_path):
    """The scripts of the things locks.json speaks of - what is locked,
    what answers a skill or an item, what switches a variable another
    thing goes by: the map survey marks the levels they stand on."""
    if not os.path.exists(locks_path):
        return ()
    with open(locks_path) as stream:
        found = json.load(stream)
    names = set((found.get("things") or {}).keys()) | set((found.get("answers") or {}).keys())
    for entry in (found.get("switches") or {}).values():
        for one in entry.get("by") or []:
            names.add(one["script"])
            names.update(source["script"] for need in one.get("needs") or [] for source in need.get("set_by") or [])
    return tuple(sorted(names))


def guards(bridge, out_path):
    """People who watch over something by themselves, with nobody talking to
    them (see `Script.watched_ground`): agent/knowledge/guards.json.
    `people`, by the name of the person's script: the hexes of ground it
    watches and how near is too near, the flags of the map it listens for,
    and what the script can do then (a talk nobody asked for, an attack, a
    flag of the game set - the one that turns a whole order hostile is
    named). `things`, by the name of a thing's script: the flags of the map
    it raises when it is opened or touched, kept only where some person
    listens for them. A thing and a person belong together when both stand
    on one level and share a flag: the door of a man's quarters and his
    locker 'ring' for him even when he is not looking. `looks`, by the name
    of a script: what it reads off the character's body (see
    `Script.looks`) - the robes a guard takes for one of his own. Returns
    the count of people."""
    names = opcode_names()
    gvars = gvar_names()
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    people, ringing, looks = {}, {}, {}
    for name in sorted(files):
        answer = bridge.call("read_file", path="scripts\\" + name)
        if not answer.get("ok"):
            continue
        try:
            script = Script(base64.b64decode(answer["base64"]), names)
        except (ValueError, struct.error):
            continue
        base = os.path.splitext(name)[0].lower()
        seen = script.looks()
        if seen:
            seen["wears"] = [{"pid": pid, "name": item_name(pid)} for pid in seen["wears"]]
            seen["holds"] = [{"pid": pid, "name": item_name(pid)} for pid in seen["holds"]]
            looks[base] = seen
        procs = set(proc["name"].lower() for proc in script.procs)
        person = "critter_p_proc" in procs or "talk_p_proc" in procs
        watched = script.watched_ground() if person else None
        if watched:
            ground, does, hears = watched
            people[base] = {
                "ground": ground, "hears": hears,
                "does": [act for act in does if isinstance(act, str)],
                "flags": sorted(set(gvars.get(act[1], "flag %d" % act[1]) for act in does if isinstance(act, tuple)))}
        elif not person:
            raised = script.raises()
            if raised:
                ringing[base] = raised
    # A thing rings only where somebody's script listens for that flag.
    heard = set(flag for entry in people.values() for flag in entry["hears"])
    ringing = dict((base, [flag for flag in flags if flag in heard]) for base, flags in ringing.items())
    ringing = dict((base, flags) for base, flags in ringing.items() if flags)
    with open(out_path, "w") as stream:
        json.dump({"people": people, "things": ringing, "looks": looks}, stream, indent=0, sort_keys=True)
    return len(people)


def line_to(nodes, proc, depth=4):
    """The line of a conversation that leads to the procedure `proc`, looked
    for a few lines back past the ones that say nothing ("[more]"), and what
    is taken and given on the way."""
    path, target, seen = [], proc, set()
    takes, gives = [], []

    def note(name):
        for effect in (nodes.get(name) or {}).get("effects") or []:
            for mark, kept in (("an item changes hands (taken: ", takes), ("an item changes hands (given: ", gives)):
                if effect.startswith(mark):
                    kept += [name.strip() for name in effect[len(mark):-1].split(",") if name.strip() not in kept]
    note(target)
    for _ in range(depth):
        seen.add(target)
        source = next(((name, option) for name, node in sorted(nodes.items()) for option in node.get("options") or []
                       if (option.get("leads_to") or "").lower() == target and name not in seen), None)
        if source is None:
            break
        name, option = source
        note(name)
        text = (option.get("text") or "").strip()
        if text and not text.startswith("["):
            path.append(text)
            break
        target = name
    out = {}
    if path:
        out["line"] = path[0]
    if takes:
        out["takes"] = takes
    if gives:
        out["gives"] = gives
    return out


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


def catalog(bridge, out_path, made=None):
    """The armour and the weapons of the game, read from its item files
    (proto\\items): what each armour stops of every kind of damage, what each
    weapon does and which skill it goes by, in whose conversations the thing
    is handed over, and which thing of the game makes it when a skill is used
    on it (`made`: what `things` found). This is what "the best the game
    holds" is measured by. Run after `build` (the names of the items and
    GIVEN come from it)."""
    makers = {}
    for base, thing in (made or {}).items():
        for item in thing.get("makes") or []:
            makers.setdefault(item["pid"], []).append(base)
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
        if makers.get(pid):
            entry["made_by"] = sorted(makers[pid])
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


def transits(bridge):
    """The scripts that carry the character to another map themselves
    (`load_map` with the map written in the script): {script: {"to": [map
    number or the map's file name], "person": whether it is the script of a
    person}}. Stairs into a cellar, a hole in a floor, a
    door of a base are often no stairs or exit of the map's data at all but
    a script on a piece of floor or on a thing - the atlas knew nothing of
    them, and the way down to the last rooms of the game is one."""
    names = opcode_names()
    code = dict((name, number) for number, name in names.items()).get("load_map")
    files = bridge.call("list_files", pattern="scripts\\*.int").get("files") or []
    found = {}
    for name in sorted(files):
        answer = bridge.call("read_file", path="scripts\\" + name)
        if not answer.get("ok"):
            continue
        try:
            script = Script(base64.b64decode(answer["base64"]), names)
        except (ValueError, struct.error):
            continue
        targets = []
        for proc in script.procs:
            if proc["body"] <= 0 or proc["index"] == 0:
                continue
            data, stack = script.data, []
            position = proc["body"]
            while position + 2 <= proc["end"]:
                opcode = struct.unpack(">H", data[position:position + 2])[0]
                position += 2
                if opcode in (PUSH_INT, PUSH_STRING, PUSH_FLOAT, PUSH_DYNAMIC):
                    value = struct.unpack(">i", data[position:position + 4])[0]
                    position += 4
                    stack.append(value if opcode == PUSH_INT else script.cstring(script.strings + 4 + value) if opcode == PUSH_STRING else None)
                    continue
                if opcode == code:
                    target = stack[-2] if len(stack) >= 2 else None
                    if isinstance(target, (int, str)) and target not in targets:
                        targets.append(target)
                if names.get(opcode) is not None or opcode in (OP_IF, OP_CALL):
                    stack = []
        if targets:
            # A person's script that moves the character does it in a
            # conversation or by force (a guard who throws a thief out, a
            # mutant who drags a prisoner to his officer): not a way to walk.
            procs = set(proc["name"].lower() for proc in script.procs)
            talks = any(info["options"] or info["reply"] is not None for info in (script.analyse(proc) for proc in script.procs))
            found[os.path.splitext(name)[0].lower()] = {"to": targets, "person": talks or "critter_p_proc" in procs or "talk_p_proc" in procs}
    return found


def survey_maps(bridge, out_path, wanted=(), marked=(), carried=None):
    """Loads every map of the game (with its scripts switched off) and notes
    where its exits lead, who lives there and what is locked - and on which
    level the things stand whose scripts are `wanted` (those that make an
    item when a skill is used on them)."""
    bridge.call("key", key="n")
    bridge.call("key", key="t")
    wanted = set(wanted)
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
        for level in survey["levels"]:
            # Every scripted thing of a level is far too much for the atlas:
            # only the ones worth walking to are kept.
            scripted = level.pop("scripted", None) or {}
            here = set(os.path.splitext(name)[0].lower() for name in scripted)
            level["_scripts"] = sorted(here & set(carried or {}))
            things_here = sorted(here & wanted)
            if things_here:
                level["things"] = things_here
            # The people and things the ways of the tasks speak of.
            marks_here = sorted(here & set(marked))
            if marks_here:
                level["marks"] = marks_here
        result[str(index)] = {"file": survey["file"].replace(".SAV", ".MAP"), "name": survey.get("name", ""),
                              "town": "" if wild else survey.get("town", ""), "levels": survey["levels"]}
    # The ways a script makes, now that every map has its name: a link with
    # level 0 (the script does not say on which level the character lands)
    # and a few words for the atlas.
    bases = dict((int(index), os.path.splitext(entry["file"])[0].upper()) for index, entry in result.items())
    titles = dict((os.path.splitext(entry["file"])[0].upper(), entry.get("name", "")) for entry in result.values())
    for entry in result.values():
        own = os.path.splitext(entry["file"])[0].upper()
        for level in entry["levels"]:
            for script in level.pop("_scripts", None) or []:
                known = (carried or {}).get(script) or {}
                for target in known.get("to") or []:
                    base = bases.get(target) if isinstance(target, int) else os.path.splitext(os.path.basename(target.replace("\\", "/")))[0].upper()
                    if not base or base == own or base not in titles:
                        continue
                    link = {"via": "taken" if known.get("person") else "script", "file": base, "level": 0, "by": script}
                    if link not in level.setdefault("links", []):
                        level["links"].append(link)
                        text = ("somebody here who talks (%s) can take the character to %s (%s)" if known.get("person") else "by a script (%s) to %s (%s)") % (script, titles[base], base)
                        if text not in level.setdefault("passages", []):
                            level["passages"].append(text)
    with open(out_path, "w") as stream:
        json.dump(result, stream, indent=0, sort_keys=True)
    return len(result)


def place_things(things_path, maps_path):
    """Writes into things.json where each thing stands, from the atlas."""
    if not (os.path.exists(things_path) and os.path.exists(maps_path)):
        return 0
    with open(things_path) as stream:
        found = json.load(stream)
    with open(maps_path) as stream:
        maps = json.load(stream)
    placed = 0
    for base, entry in found.items():
        spots = [{"file": one["file"], "name": one.get("name", ""), "town": one.get("town", ""), "level": level["level"]}
                 for one in sorted(maps.values(), key=lambda one: one.get("file", "")) for level in one.get("levels", []) if base in (level.get("things") or [])]
        if spots:
            entry["at"] = spots
            placed += 1
        elif not any("things" in level for one in maps.values() for level in one.get("levels", [])):
            pass  # an atlas from before the things were surveyed: what is known stays
        else:
            entry.pop("at", None)
    with open(things_path + ".new", "w") as stream:
        json.dump(found, stream, indent=0, sort_keys=True)
    os.replace(things_path + ".new", things_path)
    return placed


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
            things_path = os.path.join(knowledge_dir, "things.json")
            before = {}
            if os.path.exists(things_path):
                with open(things_path) as stream:
                    before = json.load(stream)
            with open(os.path.join(knowledge_dir, "dialogs.json")) as stream:
                dialogs = json.load(stream)
            count = things(bridge, dialogs, things_path + ".new")
            with open(things_path + ".new") as stream:
                made = json.load(stream)
            for base, entry in made.items():
                if (before.get(base) or {}).get("at"):
                    entry["at"] = before[base]["at"]   # where it stands is the map survey's to say
            with open(things_path + ".new", "w") as stream:
                json.dump(made, stream, indent=0, sort_keys=True)
            os.replace(things_path + ".new", things_path)
            print("%d things that make an item when a skill, an item or a hand is used on them -> %s" % (count, things_path))
            out_path = os.path.join(knowledge_dir, "catalog.json")
            armour, weapons = catalog(bridge, out_path + ".new", made)
            os.replace(out_path + ".new", out_path)
            print("%d kinds of armour, %d weapons -> %s" % (armour, weapons, out_path))
            out_path = os.path.join(knowledge_dir, "guards.json")
            count = guards(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d people who watch over something by themselves -> %s" % (count, out_path))
            out_path = os.path.join(knowledge_dir, "tasks.json")
            count = tasks(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d tasks of the Pip-Boy with a way to finish them -> %s" % (count, out_path))
            if args.dialogs_only:
                # No map is loaded: where things stand is taken from the atlas as it is.
                place_tasks(out_path, os.path.join(knowledge_dir, "maps.json"))
            out_path = os.path.join(knowledge_dir, "locks.json")
            count = locks(bridge, out_path + ".new")
            os.replace(out_path + ".new", out_path)
            print("%d locked things with what they open to -> %s" % (count, out_path))
            if args.dialogs_only:
                place_locks(out_path, os.path.join(knowledge_dir, "maps.json"))
        if not args.dialogs_only:
            things_path = os.path.join(knowledge_dir, "things.json")
            wanted = ()
            if os.path.exists(things_path):
                with open(things_path) as stream:
                    wanted = tuple(json.load(stream))
            out_path = os.path.join(knowledge_dir, "maps.json")
            tasks_path = os.path.join(knowledge_dir, "tasks.json")
            locks_path = os.path.join(knowledge_dir, "locks.json")
            maps = survey_maps(bridge, out_path + ".new", wanted, task_scripts(tasks_path) + lock_scripts(locks_path), transits(bridge))
            os.replace(out_path + ".new", out_path)
            print("%d maps -> %s" % (maps, out_path))
            print("%d of the things found on a map" % place_things(things_path, out_path))
            print("%d of the ways of the tasks found on a map" % place_tasks(tasks_path, out_path))
            print("%d of the locked things found on a map" % place_locks(locks_path, out_path))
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
