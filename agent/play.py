#!/usr/bin/env python3
"""Two language models play Fallout: a strategist advises, a pilot acts.

The game is frozen whenever a model is thinking. What the models know comes
from the game's own data (objects, map layout, dialog), not from the screen.

    python3 agent/play.py                 start the game and play
    python3 agent/play.py --steps 50      stop after 50 decisions
    python3 agent/play.py --screenshots both   also show the models the screen
    python3 agent/play.py --resume agent/runs/<run>   continue an earlier run
"""

import argparse
import json
import os
import re
import signal
import sys
import time
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)

import bridge as bridge_module  # noqa: E402
import combat  # noqa: E402
import llm  # noqa: E402
import memory  # noqa: E402
import render  # noqa: E402
import tools  # noqa: E402

STRATEGIST_SYSTEM = """You are the STRATEGIST of a two-model team playing Fallout (1997). You never touch the controls. A second model, the PILOT, reads your advice and operates the character through tools. Everything you both know about the game world comes from the text you are given: it is read straight from the game's map data, not from the screen.

Goal: finish the main quest and stay alive. The first task is to find a replacement Water Chip for Vault 13 before the water runs out (the day counter is in the state).

How the game is run for you:
- The game is frozen while you think.
- Fighting is done by code. The pilot may call request_fight(id); a safety check allows the fight only when winning is likelier than dying, then code plays every turn (it picks the weapon, holds fire on bad odds, drinks stimpaks, aims at the eyes or head when that pays off, fires bursts from automatic weapons unless a companion or a bystander stands in the spray). Enemies may also attack first.
- Companions (listed under YOUR COMPANIONS) follow the character, fight on their own and count in the safety check. They use what they carry: give_item hands them a better weapon, ammo or stimpaks, take_item takes things back, and they can carry loot. Heal them with use_skill first_aid/doctor or use_item_on. To make one wait, leave or change how it fights, talk to it. They cannot be pushed around by hand, but go_to makes one step aside when it blocks a doorway.
- Stealing: steal(id) opens a person's pockets (code approaches from behind); each item shows the chance of being caught. Being caught usually means a fight with the owner and often the whole town, so have the pilot save first and steal only what is worth it (caps, ammo, stimpaks, quest items). Small items are safer; each further item in one attempt is riskier.
- Object ids (#12) are valid on the current map only.
- Closed doors block paths; "use" opens them. "search" empties containers and bodies. "examine" reads a description for free.
- use_skill works on things and people: lockpick on locked doors and containers, first_aid and doctor on yourself (id 0; every try costs game time and there is a daily limit), repair, science, steal, traps.
- Places are connected through EXITS; travelling between towns happens on the world map.
- The pilot can rest (hours, or until healed) where no enemies are near: it heals but costs game time.
- Trading: in a conversation the pilot can call barter, then trade(give, take). Caps are pid 41. Sell loot you do not need; buy stimpaks, ammo, better weapons and armor.
- Levelling is automatic: code spends skill points and picks perks by a plan made before the game.
- go_to opens unlocked doors on the way by itself; locked doors need use_skill lockpick or a key.
- The pilot can save_game and load_game. Advise saving before anything risky and loading after a disaster.
- Game time matters: healing and travel cost hours and days, and the water deadline is counted in days.
- Some towns do not allow drawn weapons: have the pilot holster the weapon before entering or talking to guards.
- In conversations you see what each option requires and, when known, what it does. Their reaction to the last line and every effect (XP, items, flags) is reported after each choice.

Use the journal about enemies and your own notes. Never repeat advice that has just failed; change the approach instead.

Answer with one JSON object and nothing else:
{"assessment": "1-2 sentences about the situation", "advice": "the next concrete steps for the pilot (1-3 steps; name object ids, tiles, area letters, option numbers)", "plan": ["up to 6 short lines, most urgent first"], "notes": ["up to 12 short lasting facts worth remembering; this replaces the old list, so keep what still matters"]}
Write assessment, advice, plan and notes in LANGUAGE."""

PILOT_SYSTEM = """You are the PILOT of a two-model team playing Fallout (1997). You operate the character by calling exactly ONE tool per turn. A STRATEGIST model advises you: follow its advice unless the state shows it is impossible or already done; in that case do the most sensible next thing for the plan, or call ask_strategist.

Rules:
- Use only ids, tiles, area letters, pids and option numbers that appear in the current state.
- To reach something far away use go_to with its id or tile. Closed doors must be opened with use first.
- You never fight directly: call request_fight(id) and code decides and fights.
- On the pickpocket screen take one kind of item per call and close the screen when done.
- If an action failed, do not repeat it unchanged.
- Before the tool call write one short sentence in LANGUAGE saying what you do and why."""


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

COLORS = {"dim": "\033[2m", "bold": "\033[1m", "cyan": "\033[36m", "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m", "magenta": "\033[35m", "end": "\033[0m"}


def ascii_only(text):
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")


def load_gvar_names():
    names = {}
    try:
        with open(os.path.join(ROOT, "src", "game", "game_vars.h")) as stream:
            index = 0
            for line in stream:
                match = re.match(r"\s*(GVAR_[A-Za-z0-9_]+)\s*(?:=\s*(\d+))?\s*,", line)
                if match:
                    if match.group(2):
                        index = int(match.group(2))
                    names[index] = match.group(1)
                    index += 1
    except OSError:
        pass
    return names


def merge(base, extra):
    out = dict(base)
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = merge(out[key], value)
        else:
            out[key] = value
    return out


class Run:
    def __init__(self, args):
        self.args = args
        with open(args.config) as stream:
            self.cfg = json.load(stream)
        if args.combat:
            self.cfg["combat"]["played_by"] = args.combat
        if args.strategist_every:
            self.cfg["strategist_every"] = args.strategist_every

        key_path = os.path.join(HERE, ".verda-key")
        api_key = os.environ.get("VERDA_INFERENCE_API_KEY") or (open(key_path).read().strip() if os.path.exists(key_path) else "")
        if not api_key:
            raise SystemExit("Brak klucza API: ustaw VERDA_INFERENCE_API_KEY albo zapisz klucz w agent/.verda-key")

        # Who plays which role is kept in a small file next to the code, so
        # that it can be changed while a game is running (see switch.py).
        self.roles_path = os.path.join(HERE, "roles.json")
        chosen = dict((role, choice) for role, choice in (("strategist", args.strategist_model), ("pilot", args.pilot_model)) if choice)
        if chosen:
            import switch
            switch.write_roles(self.roles_path, chosen)
        self.pool = llm.Pool(args.config, self.roles_path, api_key)
        llm.on_wait = self.model_waits
        self.wait_logged = None  # seconds waited when the log last said so
        self.language = self.cfg.get("language", "Polish")

        knowledge_dir = os.path.join(HERE, "knowledge")
        os.makedirs(knowledge_dir, exist_ok=True)
        self.world = memory.World(os.path.join(knowledge_dir, "world.json"))
        self.bestiary = memory.Bestiary(os.path.join(knowledge_dir, "bestiary.json"))
        self.dialogs = memory.DialogMemory(os.path.join(knowledge_dir, "dialogs_seen.json"))
        self.knowledge = memory.Knowledge(os.path.join(knowledge_dir, "dialogs.json"), os.path.join(knowledge_dir, "maps.json"))
        self.gvar_names = load_gvar_names()

        self.run_dir = args.resume or os.path.join(HERE, "runs", time.strftime("%Y%m%d-%H%M%S"))
        self.journal = memory.Journal(self.run_dir)
        # One fixed path that always points at the log of the newest run.
        self.live_log = os.path.join(self.run_dir, "decisions.log")
        self.latest_link = os.path.join(HERE, "runs", "latest.log")
        try:
            if os.path.islink(self.latest_link) or os.path.exists(self.latest_link):
                os.remove(self.latest_link)
            os.symlink(self.live_log, self.latest_link)
        except OSError:
            self.latest_link = None
        self.state_path = os.path.join(self.run_dir, "state.json")
        self.state = {"step": 0, "plan": [], "notes": [], "advice": "", "advice_step": -99, "history": [], "fail_key": None,
                      "fail_count": 0, "saved": False, "talk": [], "usage": {}}
        if args.resume and os.path.exists(self.state_path):
            with open(self.state_path) as stream:
                self.state = merge(self.state, json.load(stream))
            self.pool.restore(self.state["usage"])

        self.bridge = bridge_module.Bridge(args.port)
        self.process = None
        self.prev_obs = None
        self.pending = None  # the action whose consequences are not known yet
        self.need_strategy = "start"
        self.was_fighting = False
        self.stop_reason = None

    # ----- the models (whoever plays the role at this moment)

    @property
    def strategist(self):
        return self.pool.get("strategist")

    @property
    def pilot(self):
        return self.pool.get("pilot")

    def model_waits(self, model, error, waited):
        """A model cannot be reached. Says so in the log (at once, then every
        minute, later every ten), and ends the wait when the role has been
        given to another model in the meantime."""
        every = 60 if waited < 600 else 600
        if self.wait_logged is None or waited < self.wait_logged or waited - self.wait_logged >= every:
            self.wait_logged = waited
            self.log("CZEKAM NA MODEL %s (juz %.0f s): %s" % (model.model, waited, str(error)[:160]), "red")
            if waited >= 60:
                self.log("  gra stoi w miejscu; mozna przelaczyc model: %s" % os.path.join(ROOT, "switch-model.sh"), "dim")
        self.check_models()
        return self.pool.get(model.role) is not model

    def ask(self, role, *args, **kwargs):
        """A question to whoever plays `role`. If that model cannot be reached
        and the role is switched while waiting, the new model gets it."""
        while True:
            try:
                return self.pool.get(role).chat(*args, **kwargs)
            except llm.ModelChanged:
                self.wait_logged = None

    def check_models(self):
        """Picks up a change of models made while the game is running."""
        notes = self.pool.refresh()
        for note in notes:
            self.log("ZMIANA MODELU: " + note, "magenta")
        if notes:
            self.log("  teraz graja: " + self.pool.describe(), "magenta")
            self.journal.record({"type": "models", "step": self.state["step"], "changes": notes, "roles": dict(self.pool.roles)})

    # ----- output

    def log(self, text, color=None):
        self.journal.say(text)
        if color and sys.stdout.isatty():
            text = COLORS[color] + text + COLORS["end"]
        print(text, flush=True)

    def cost_line(self):
        parts = []
        labels = {"strategist": "strateg", "pilot": "postac"}
        for key, usage in sorted(self.pool.usage().items(), key=lambda pair: (pair[0].split("/")[0] != "strategist", pair[0])):
            parts.append("%s %s: %d wywolan, %dk+%dk tok, $%.3f" % (labels.get(key.split("/")[0], key), usage["model"], usage["calls"], usage["tokens_in"] // 1000, usage["tokens_out"] // 1000, usage["usd"]))
        return " | ".join(parts) or "brak wywolan"

    def save_state(self):
        self.state["usage"] = self.pool.usage()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as stream:
            json.dump(self.state, stream, indent=1, ensure_ascii=False)
        os.replace(tmp, self.state_path)
        self.world.save()
        self.bestiary.save()
        self.dialogs.save()

    # ----- game

    def start_game(self):
        if not self.args.attach:
            self.process = bridge_module.launch_game(ROOT, self.args.port, os.path.join(self.run_dir, "game.log"))
        self.log("LOG NA ZYWO (pelna sciezka): %s" % self.live_log, "bold")
        if self.latest_link:
            self.log("Stala sciezka do najnowszego logu: %s" % self.latest_link, "bold")
        self.bridge.connect(90)
        self.log("Polaczono z gra (port %d). Katalog rozgrywki: %s" % (self.args.port, self.run_dir), "dim")
        self.log("MODELE: " + self.pool.describe(), "bold")
        self.log("Zmiana modelu w trakcie gry: %s  (np. strateg deepseek)" % os.path.join(ROOT, "switch-model.sh"), "dim")
        perks = (self.cfg.get("perk_plan") or [])
        if perks:
            self.bridge.call("perk_plan", names=",".join(perks))
        if self.args.resume and self.state.get("saved"):
            answer = self.bridge.call("load", slot=int(self.cfg.get("save_slot", 9)))
            self.log("Wczytuje zapis z poprzedniego uruchomienia: %s" % ("ok" if answer.get("ok") else answer.get("error")), "dim")

    def observe(self):
        obs = self.bridge.observe()
        if not obs.get("ok"):
            raise bridge_module.BridgeError(obs.get("error", "observe failed"))
        return obs

    # ----- prompts

    def history_text(self):
        lines = []
        for entry in self.state["history"][-int(self.cfg.get("history_length", 10)):]:
            text = "step %d [%s] %s -> %s" % (entry["step"], entry["mode"], entry["action"], entry["result"])
            if entry.get("effects"):
                text += " | effects: " + "; ".join(entry["effects"][:8])
            lines.append(text)
        return lines

    def context_text(self, obs, for_pilot):
        opts = {"ascii_map": not self.args.no_ascii_map, "combat_detail": self.cfg["combat"]["played_by"] == "model"}
        if obs.get("dialog"):
            self.dialogs.annotate(obs["dialog"], self.knowledge)
        parts = [render.render(obs, self.world, opts)]

        names = [critter["name"] for critter in obs.get("critters", []) if not critter.get("dead")]
        known = self.bestiary.render(names)
        if known:
            parts.append("JOURNAL - WHAT YOU LEARNED ABOUT THESE CREATURES:\n" + "\n".join("  " + line for line in known))

        if obs.get("in_game") and obs["mode"] in ("map", "worldmap", "townmap"):
            maps = self.world.render(obs["map"]["file"] if "map" in obs else None)
            if maps:
                parts.append("MAPS YOU HAVE VISITED:\n" + "\n".join("  " + line for line in maps))
            atlas = self.knowledge.atlas(obs["map"].get("town") if "map" in obs else None, obs["mode"] != "map")
            if atlas:
                parts.append("ATLAS (all maps of the game and how they connect):\n" + "\n".join("  " + line for line in atlas))

        if obs["mode"] == "dialog" and self.state["talk"]:
            parts.append("THIS CONVERSATION SO FAR:\n" + "\n".join("  " + line for line in self.state["talk"][-8:]))

        last = self.state["history"][-1] if self.state["history"] else None
        if last:
            text = "LAST ACTION: %s -> %s" % (last["action"], last["result"])
            if last.get("effects"):
                text += "\nITS EFFECTS: " + "; ".join(last["effects"])
            parts.append(text)

        history = self.history_text()
        if len(history) > 1:
            parts.append("RECENT ACTIONS (oldest first):\n" + "\n".join("  " + line for line in history[:-1]))

        if self.state["plan"]:
            parts.append("CURRENT PLAN:\n" + "\n".join("  - " + line for line in self.state["plan"]))
        if self.state["notes"]:
            parts.append("NOTES:\n" + "\n".join("  - " + line for line in self.state["notes"]))

        if for_pilot:
            if self.state["advice"]:
                age = self.state["step"] - self.state["advice_step"]
                parts.append("STRATEGIST'S ADVICE (%s):\n  %s" % ("just now" if age <= 0 else "%d actions ago" % age, self.state["advice"]))
        warn_after = int(self.cfg["loop_guard"]["warn_after"])
        if self.state["fail_count"] >= warn_after:
            parts.append("!!! WARNING: the same action has failed %d times in a row. ONE MORE FAILURE OF IT ENDS THE GAME. Do something different." % self.state["fail_count"])
        elif self.state["fail_count"] >= 2:
            parts.append("Note: the last %d attempts of the same action failed. Try another way." % self.state["fail_count"])
        return "\n\n".join(parts)

    def frame(self, role):
        """PNG of the screen for a model, when screenshots are switched on."""
        path = os.path.join(self.run_dir, "frames", "step_%05d.png" % self.state["step"])
        # Pictures slow every decision down and tell nothing useful in a fight.
        wanted = self.args.screenshots in (role, "both") and not self.was_fighting
        if not wanted and not self.args.frames:
            return None
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if not os.path.exists(path):
                self.bridge.screenshot(path)
            if wanted:
                with open(path, "rb") as stream:
                    return [stream.read()]
        except (OSError, bridge_module.BridgeError):
            return None
        return None

    # ----- the two models

    def ask_strategist(self, obs, reason):
        self.check_models()
        system = STRATEGIST_SYSTEM.replace("LANGUAGE", self.language)
        user = (self.context_text(obs, for_pilot=False) + "\n\nWhy you are asked now: " + reason
                + "\n\nAnswer with the JSON object only; write its texts in %s." % self.language)
        reply = self.ask("strategist", system, user, json_mode=True, images=self.frame("strategist"))
        data = llm.extract_json(reply.text) or {}
        advice = str(data.get("advice") or reply.text.strip()[:600] or "").strip()
        if not advice:
            # Thinking can eat the whole answer budget and leave nothing. Ask
            # once more, briefly; failing that, the previous advice stands.
            self.log("STRATEG (%s, %.1fs): pusta odpowiedz (zakonczenie: %s, %d tokenow) - pytam ponownie" % (
                self.strategist.model, reply.seconds, reply.finish, reply.tokens_out), "cyan")
            reply = self.ask("strategist", system, user + "\nBe brief: decide quickly and keep every text short.", json_mode=True)
            data = llm.extract_json(reply.text) or {}
            advice = str(data.get("advice") or reply.text.strip()[:600] or "").strip()
        if not advice:
            self.log("STRATEG: znowu brak odpowiedzi - zostaje poprzednia rada", "cyan")
            self.journal.record({"type": "strategist", "step": self.state["step"], "model": self.strategist.model, "reason": reason, "failed": True, "advice": self.state["advice"],
                                 "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "seconds": round(reply.seconds, 2)})
            return
        if isinstance(data.get("plan"), list):
            self.state["plan"] = [str(line)[:200] for line in data["plan"][:6]]
        if isinstance(data.get("notes"), list):
            self.state["notes"] = [str(line)[:240] for line in data["notes"][:12]]
        self.state["advice"] = advice
        self.state["advice_step"] = self.state["step"]

        self.log("STRATEG (%s, %.1fs) [%s]" % (self.strategist.model, reply.seconds, reason), "cyan")
        if data.get("assessment"):
            self.log("  ocena: " + str(data["assessment"]))
        self.log("  rada:  " + advice)
        for line in self.state["plan"]:
            self.log("  plan:  - " + line, "dim")
        self.journal.record({"type": "strategist", "step": self.state["step"], "model": self.strategist.model, "reason": reason, "assessment": data.get("assessment"), "advice": advice,
                             "plan": self.state["plan"], "notes": self.state["notes"], "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "seconds": round(reply.seconds, 2)})
        if obs.get("in_game") and advice:
            self.bridge.call("note", text=ascii_only("[STRATEG] " + advice)[:200])

    def ask_pilot(self, obs):
        self.check_models()
        system = PILOT_SYSTEM.replace("LANGUAGE", self.language)
        user = self.context_text(obs, for_pilot=True)
        tool_list = tools.tools_for(obs, self.cfg["combat"]["played_by"] == "model")
        reply = None
        for attempt in range(2):
            reply = self.ask("pilot", system, user if attempt == 0 else user + "\n\nYou must call exactly one tool now.", tools=tool_list, force_tool=True, images=self.frame("pilot"))
            if reply.tool_calls:
                break
        thought = (reply.text or reply.reasoning or "").strip().replace("\n", " ")[:400]
        if not reply.tool_calls:
            return thought, {"name": "wait", "args": {"seconds": 2}} if obs["mode"] == "map" else {"name": "press_key", "args": {"key": "escape"}}, reply
        return thought, reply.tool_calls[0], reply

    # ----- housekeeping done by code

    def spend_skill_points(self, obs):
        """Level-up by the development plan. In this game the points of a new
        level (and the perk) are handed out when the character screen is
        opened, so open it, spend, and confirm."""
        player = obs.get("player") or {}
        if not obs.get("in_game") or obs["mode"] != "map" or obs["combat"].get("active"):
            return
        if player.get("level", 1) <= self.state.get("level_done", 1) and player.get("unspent_skill_points", 0) <= 0:
            return

        self.bridge.call("key", key="c")
        screen = self.bridge.observe(map=False)
        if screen["mode"] != "character_editor":
            for _ in range(3):
                if self.bridge.observe(map=False)["mode"] == "map":
                    break
                self.bridge.call("key", key="escape")
            return
        try:
            self._spend(screen)
        finally:
            self.bridge.call("key", key="enter")
            for _ in range(3):
                if self.bridge.observe(map=False)["mode"] == "map":
                    break
                self.bridge.call("key", key="enter")
        self.state["level_done"] = player.get("level", 1)

    def _spend(self, obs):
        player = obs.get("player") or {}
        points = player.get("unspent_skill_points", 0)
        if points <= 0:
            return
        plan = self.cfg.get("skill_plan", {})
        wanted = dict((plan.get("levels") or {}).get(str(player["level"]), {}))
        spent = []
        left = points
        for skill, amount in wanted.items():
            if left <= 0:
                break
            answer = self.bridge.call("skill_up", skill=skill, points=min(left, int(amount)))
            if answer.get("ok") and answer.get("spent"):
                left = answer["unspent"]
                spent.append("%s +%d (now %d%%)" % (skill, answer["spent"], answer["level"]))
        default = plan.get("default") or {}
        total = sum(default.values()) or 1.0
        remaining = left
        for index, (skill, share) in enumerate(sorted(default.items(), key=lambda pair: -pair[1])):
            if left <= 0:
                break
            amount = left if index == len(default) - 1 else max(1, int(round(remaining * share / total)))
            answer = self.bridge.call("skill_up", skill=skill, points=min(left, amount))
            if answer.get("ok") and answer.get("spent"):
                left = answer["unspent"]
                spent.append("%s +%d (now %d%%)" % (skill, answer["spent"], answer["level"]))
        if spent:
            text = "Level %d: skill points spent by the development plan: %s" % (player["level"], ", ".join(spent))
            self.log("AWANS: " + text, "magenta")
            self.state["history"].append({"step": self.state["step"], "mode": obs["mode"], "action": "(code) level-up plan", "result": text, "effects": []})
            self.journal.record({"type": "level_up", "step": self.state["step"], "spent": spent})

    def settle(self, obs):
        """Attributes what changed since the last action to that action."""
        inbox = self.bridge.drain()
        self.bestiary.record_events(inbox["events"])
        self.world.update(obs)
        obs["gvar_changes"] = inbox["gvars"]
        effects = render.effects(self.prev_obs, obs, self.gvar_names)
        for event in inbox["events"]:
            if event.get("type") == "player_died":
                effects.append("YOU DIED")
        messages = inbox["messages"]

        if self.pending is not None:
            entry = self.pending
            entry["effects"] = effects
            if messages:
                entry["messages"] = messages[-8:]
                shown = [message for message in messages[-6:] if message not in entry["result"]]
                if shown:
                    entry["effects"] = effects + ["game log: " + " / ".join(shown)]
            if entry.get("dialog_choice") and self.prev_obs and self.prev_obs.get("dialog"):
                dialog, option = entry["dialog_choice"]
                reply = (obs.get("dialog") or {}).get("reply", "") if obs["mode"] == "dialog" else "(conversation ended)"
                self.dialogs.record(dialog, option, effects, reply)
            if entry["effects"]:
                self.log("  skutki: " + "; ".join(entry["effects"]), "green")
            # Doing the very same thing again with nothing to show for it is a
            # failure too, even when the game accepted the action.
            history = self.state["history"]
            if entry.get("ok") and not effects and len(history) >= 2 and history[-2].get("action") == entry["action"] and not entry["action"].startswith("(code)"):
                self.state["fail_count"] = self.state["fail_count"] + 1 if self.state["fail_key"] == entry["action"] else 2
                self.state["fail_key"] = entry["action"]
                warn_after = int(self.cfg["loop_guard"]["warn_after"])
                if self.state["fail_count"] > warn_after:
                    self.stop_reason = "bezpiecznik zapetlenia: %d razy ta sama akcja bez zadnego skutku (%s)" % (self.state["fail_count"], entry["action"])
            self.journal.record({"type": "result", "step": entry["step"], "action": entry["action"], "ok": entry["ok"], "result": entry["result"],
                                 "effects": entry["effects"], "messages": messages})
            self.pending = None
        elif effects or messages:
            self.journal.record({"type": "world", "step": self.state["step"], "effects": effects, "messages": messages})

        # Conversation transcript.
        if obs["mode"] == "dialog" and obs.get("dialog"):
            line = "%s: %s" % (obs["dialog"].get("npc", "They"), obs["dialog"].get("reply", "").strip())
            if not self.state["talk"] or self.state["talk"][-1] != line:
                self.state["talk"].append(line)
        elif self.state["talk"] and obs["mode"] in ("map", "worldmap", "main_menu"):
            self.state["talk"] = []
        return effects

    def strategy_reason(self, obs, effects):
        if self.need_strategy:
            reason, self.need_strategy = self.need_strategy, None
            return reason
        prev = self.prev_obs
        if prev is None:
            return "start"
        if prev["mode"] != obs["mode"]:
            return "screen changed to " + obs["mode"]
        if obs.get("in_game") and prev.get("in_game") and prev["map"]["file"] != obs["map"]["file"]:
            return "new map"
        if obs["mode"] == "dialog" and (prev.get("dialog") or {}).get("node") != (obs.get("dialog") or {}).get("node"):
            return "new line in the conversation"
        if self.state["history"] and not self.state["history"][-1].get("ok", True):
            return "the last action failed"
        if any(effect.startswith(("LEVEL UP", "NEW QUEST", "QUEST DONE", "YOU DIED", "combat is over")) for effect in effects):
            return "important event"
        if self.state["step"] - self.state["advice_step"] >= int(self.cfg.get("strategist_every", 4)):
            return "advice is %d actions old" % (self.state["step"] - self.state["advice_step"])
        return None

    # ----- one step

    def step(self):
        obs = self.observe()
        effects = self.settle(obs)
        self.spend_skill_points(obs)

        fighting = bool(obs.get("in_game") and obs["combat"].get("active"))
        if fighting and not self.was_fighting:
            combat.new_fight()
            names = [critter["name"] for critter in obs.get("critters", []) if critter.get("hostile")]
            self.bestiary.record_fight(names)
            self.log("WALKA: zaczyna sie (%s)" % (", ".join(sorted(set(names))) or "?"), "red")
        if not fighting and self.was_fighting:
            self.log("WALKA: koniec, HP %d/%d" % (obs["player"]["hp"], obs["player"]["max_hp"]) if obs.get("in_game") else "WALKA: koniec", "red")
            self.need_strategy = "combat is over"
        self.was_fighting = fighting

        # Combat turns are played by code.
        if obs["mode"] == "combat" and fighting and self.cfg["combat"]["played_by"] != "model":
            hp_before = obs["player"]["hp"]
            done = combat.play_turn(self.bridge, self.cfg["combat"], lambda text: self.log(text, "red"))
            self.state["history"].append({"step": self.state["step"], "mode": "combat", "action": "(code) combat turn %d" % obs["combat"].get("turn", 0),
                                          "result": "; ".join(done)[:500] or "nothing to do", "effects": [], "ok": True})
            self.pending = self.state["history"][-1]
            self.journal.record({"type": "combat_turn", "step": self.state["step"], "turn": obs["combat"].get("turn"), "hp": hp_before, "actions": done})
            self.prev_obs = obs
            return

        when = ""
        if obs.get("in_game"):
            when = " | %s (%s) | HP %d/%d | %s %s" % (obs["map"].get("name", "?"), obs["map"]["file"], obs["player"]["hp"], obs["player"]["max_hp"],
                                                       obs["time"]["date"], render.clock(obs["time"]["hour"]))
        self.log("\n== krok %d | ekran: %s%s" % (self.state["step"] + 1, obs["mode"], when), "bold")

        reason = self.strategy_reason(obs, effects)
        if reason and self.args.strategist != "off":
            self.ask_strategist(obs, reason)

        thought, call, reply = self.ask_pilot(obs)
        action_text = "%s(%s)" % (call["name"], ", ".join("%s=%s" % (key, json.dumps(value, ensure_ascii=False)) for key, value in sorted(call["args"].items())))
        self.log("POSTAC (%s, %.1fs): %s" % (self.pilot.model, reply.seconds, thought or "-"), "yellow")
        self.log("  akcja: " + action_text, "yellow")
        if obs.get("in_game"):
            self.bridge.call("note", text=ascii_only("[POSTAC] " + action_text)[:200])

        dialog_choice = None
        if call["name"] == "say" and obs.get("dialog"):
            chosen = next((option for option in obs["dialog"].get("options", []) if option["n"] == call["args"].get("option")), None)
            if chosen:
                dialog_choice = (obs["dialog"], chosen)
                self.state["talk"].append("You: " + chosen["text"].lstrip("* ").strip())

        ctx = {"bridge": self.bridge, "obs": obs, "cfg": merge(self.cfg, self.cfg["combat"]), "world": self.world, "log": lambda text: self.log(text, "red")}
        try:
            outcome = tools.execute(call["name"], call["args"], ctx)
        except bridge_module.BridgeError:
            raise
        except Exception as exc:  # a bad argument from the model must not end the run
            outcome = tools.Outcome(False, "FAILED: %s" % exc)
        self.log("  wynik: " + outcome.text, None if outcome.ok else "red")

        if outcome.note:
            self.state["notes"] = (self.state["notes"] + [outcome.note])[-12:]
        if outcome.ask_strategist:
            self.need_strategy = "the pilot asks: " + str(call["args"].get("question", ""))[:200]

        self.state["step"] += 1
        entry = {"step": self.state["step"], "mode": obs["mode"], "action": action_text, "result": outcome.text[:500], "effects": [], "ok": outcome.ok}
        if dialog_choice:
            entry["dialog_choice"] = dialog_choice
        self.state["history"].append(entry)
        self.state["history"] = self.state["history"][-40:]
        self.pending = entry
        self.journal.record({"type": "decision", "step": self.state["step"], "mode": obs["mode"], "thought": thought, "tool": call["name"], "args": call["args"],
                             "ok": outcome.ok, "result": outcome.text, "advice": self.state["advice"], "tokens_in": reply.tokens_in,
                             "tokens_out": reply.tokens_out, "seconds": round(reply.seconds, 2), "model": self.pilot.model, "cost": self.pool.usage()})

        # Loop guard: the same thing failing again and again.
        key = action_text
        if not outcome.ok:
            self.state["fail_count"] = self.state["fail_count"] + 1 if self.state["fail_key"] == key else 1
            self.state["fail_key"] = key
        elif self.state["fail_key"] != key:
            self.state["fail_count"] = 0
            self.state["fail_key"] = None
        warn_after = int(self.cfg["loop_guard"]["warn_after"])
        if self.state["fail_count"] == warn_after:
            self.log("BEZPIECZNIK: ta sama akcja nie powiodla sie %d razy z rzedu - nastepna porazka konczy gre." % warn_after, "red")
        elif self.state["fail_count"] > warn_after:
            self.stop_reason = "bezpiecznik zapetlenia: %d nieudanych prob tej samej akcji (%s)" % (self.state["fail_count"], key)

        self.prev_obs = obs
        if self.state["step"] % 5 == 0:
            self.log("  koszt: " + self.cost_line(), "dim")
        self.save_state()

    # ----- main loop

    def play(self):
        self.start_game()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            while self.stop_reason is None:
                if self.args.steps and self.state["step"] >= self.args.steps_until:
                    self.stop_reason = "limit krokow (%d)" % self.args.steps
                    break
                self.step()
        except KeyboardInterrupt:
            self.stop_reason = "przerwane przez uzytkownika"
        except llm.BudgetExceeded as exc:
            self.stop_reason = "budzet: %s" % exc
        except (llm.ModelError, bridge_module.BridgeError) as exc:
            self.stop_reason = "blad: %s" % exc
        finally:
            self.finish()

    def finish(self):
        self.log("\nKONIEC: %s" % self.stop_reason, "bold")
        self.log("Koszt: " + self.cost_line())
        try:
            obs = self.bridge.observe(map=False)
            if obs.get("in_game") and obs["mode"] == "map" and not obs["combat"].get("active"):
                answer = self.bridge.call("save", slot=int(self.cfg.get("save_slot", 9)))
                self.state["saved"] = bool(answer.get("ok"))
                self.log("Zapis gry na koniec: %s" % ("ok" if answer.get("ok") else answer.get("error")), "dim")
        except Exception:
            pass
        self.journal.record({"type": "end", "reason": self.stop_reason, "cost": self.pool.usage()})
        self.save_state()
        self.log("Dziennik decyzji: %s" % os.path.join(self.run_dir, "decisions.log"))
        self.bridge.close()
        if self.process is not None and not self.args.keep_game:
            self.process.terminate()
        self.journal.close()


def main():
    parser = argparse.ArgumentParser(description="Two language models play Fallout: a strategist advises, a pilot acts.")
    parser.add_argument("--config", default=os.path.join(HERE, "config.json"))
    parser.add_argument("--port", type=int, default=bridge_module.DEFAULT_PORT)
    parser.add_argument("--attach", action="store_true", help="the game is already running in agent mode; do not start it")
    parser.add_argument("--keep-game", action="store_true", help="leave the game running when the bot stops")
    parser.add_argument("--resume", metavar="RUN_DIR", help="continue an earlier run (its notes, plan, costs and saved game)")
    parser.add_argument("--steps", type=int, default=0, help="stop after this many decisions (0 = no limit)")
    parser.add_argument("--screenshots", choices=["none", "pilot", "strategist", "both"], default="none",
                        help="which model also gets a picture of the screen (default: none, text only; slow, never used in combat)")
    parser.add_argument("--frames", action="store_true", help="save a PNG of the screen at every step into the run directory")
    parser.add_argument("--no-ascii-map", action="store_true", help="do not include the text map of the surroundings")
    parser.add_argument("--combat", choices=["code", "model"], help="who plays combat turns (default from config: code)")
    parser.add_argument("--strategist", choices=["on", "off"], default="on", help="off = the pilot plays alone")
    parser.add_argument("--strategist-every", type=int, help="ask the strategist at least every N actions")
    parser.add_argument("--strategist-model", metavar="NAME", help="model for the strategist: a name from \"models\" in the config, optionally NAME:effort")
    parser.add_argument("--pilot-model", metavar="NAME", help="model for the pilot (both can also be changed during the game with switch-model.sh)")
    args = parser.parse_args()

    run = Run(args)
    args.steps_until = run.state["step"] + args.steps
    run.play()


if __name__ == "__main__":
    main()
