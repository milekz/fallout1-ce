"""Strength: what the party is, against the best the game holds and against what has beaten it.

The places where the main task ends are strongholds. Nobody there can be
refused, and a party that walks in weak does not walk out: in one game the
models took three companions into the mutants' base at level 7 and lost all
of them in the first turns, then circled for nine hundred decisions, too weak
for the only task that was left. They had no measure of "strong enough".

This module is that measure, made of what the program already has:

- the game's own item files (knowledge_build writes catalog.json): the best
  armour there is and the strongest weapons the character's skills can use,
  set against what is worn and carried, with the people in whose
  conversations a thing is handed over and the traders seen selling it;
- the fights that were lost - a death, a flight on bad odds, a companion
  killed - kept between games like the journal about creatures: who stood
  there and with what in their hands;
- the safety check, run again against those same opponents with the party as
  it stands now, rested, and once more as it would stand in the best armour
  of the game.

The models read it as STRENGTH. A walk to a town where the party was beaten
is refused once while the check still gives death better odds than victory -
a town of enemies only: where somebody trades with the party or has been
good to it, one building of thugs does not close the town.
"""

import copy
import json
import os

import combat
import marches

DEFAULTS = {
    "enabled": True,
    "show": 4,               # places shown, the ones on the route first
    "trials": 150,           # fights played out for each estimate
    "skill_floor": 75,       # a weapon is "for your skills" from this much skill
    "warn_again_after": 12,  # decisions before the walk to a stronghold is refused again
}

# A mixed hundred points of fire: what the heavy weapons of the game do in
# one hit or one round. Armour is rated by how much of it gets through.
MIX = (("normal", 9), ("normal", 24), ("laser", 37), ("fire", 67), ("plasma", 47), ("explosion", 67))


def settings(cfg):
    merged = dict(DEFAULTS)
    given = (cfg or {}).get("strength")
    if isinstance(given, dict):
        merged.update((key, value) for key, value in given.items() if key in DEFAULTS and value is not None)
    return merged


def _load(path, default):
    try:
        with open(path) as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def lets_through(points, share):
    """Of a mixed hundred points of fire, how many get through an armour
    that stops `points` and then `share` percent of each kind of damage."""
    total = sum(amount for _kind, amount in MIX)
    got = sum(combat.through(amount, (points[combat.DAMAGE_KINDS.index(kind)], share[combat.DAMAGE_KINDS.index(kind)])) for kind, amount in MIX)
    return int(round(100.0 * got / total))


def _trim(critter):
    """What is kept of an opponent: enough to weigh the fight again."""
    kept = dict((key, critter[key]) for key in ("id", "name", "hp", "max_hp", "ap_max", "ac", "soak", "threat", "weapon", "to_hit", "dist") if key in critter)
    kept["hp"] = critter.get("max_hp") or critter.get("hp", 1)
    return kept


class Strength:
    def __init__(self, catalog_path, book_path):
        self.catalog = _load(catalog_path, {})
        # The things of the game that make an item when a skill is used on
        # them (knowledge_build.things): where an armour is MADE.
        self.things = _load(os.path.join(os.path.dirname(catalog_path), "things.json"), {})
        self.book_path = book_path
        self.book = _load(book_path, {})   # place -> the opponents that beat the party there
        self.pending = None                # the fight in progress
        self.cache = {}                    # (the party, the place, the what-if) -> odds

    def save(self):
        folder = os.path.dirname(self.book_path)
        if folder:
            os.makedirs(folder, exist_ok=True)
        with open(self.book_path + ".tmp", "w") as stream:
            json.dump(self.book, stream, indent=1, sort_keys=True)
        os.replace(self.book_path + ".tmp", self.book_path)

    # ----- the fights that were lost

    def fight_started(self, obs, near=""):
        """Remembers who the fight is against and where. `near` is the town
        nearest to a fight on the road."""
        self.pending = None
        if not obs.get("in_game"):
            return
        game_map = obs.get("map") or {}
        base = os.path.splitext(os.path.basename(str(game_map.get("file") or "")))[0].upper()
        if marches.on_the_road(game_map):
            key, town = "road/%d" % int(game_map["encounter_table"]), ""
            place = "the road near %s" % near if near else "the road"
        elif base:
            # A map of a town, or one that belongs to none (the farm of a quest).
            key, town = "%s/%s" % (base, game_map.get("level", 1)), game_map.get("town") or ""
            place = "%s (%s%s)" % (town or game_map.get("name") or "a place", base, ", level %s" % game_map["level"] if game_map.get("level", 1) != 1 else "")
        else:
            return
        player = obs["player"]
        self.pending = {"key": key, "place": place, "town": town, "foes": {}, "ac": player.get("ac", 0), "level": player.get("level", 1),
                        "day": (obs.get("time") or {}).get("date", ""), "friends": sorted(critter["name"] for critter in combat.companions(obs, radius=99)),
                        "sides": None}
        self.fight_seen(obs)

    def fight_seen(self, obs):
        """Those who join a fight later belong to it as well."""
        if self.pending is None:
            return
        hostile = [critter for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")]
        if self.pending["sides"] is None and hostile:
            # The sides of those the fight began with. Whoever takes part
            # later on another side - the police of a town shooting at the
            # same thugs - did not beat the party, and counted with them a
            # fight with four guards was kept as one against thirteen.
            self.pending["sides"] = sorted(set(critter.get("team") for critter in hostile))
        for critter in hostile:
            if critter.get("id") not in self.pending["foes"] and critter.get("team") in (self.pending["sides"] or []):
                self.pending["foes"][critter["id"]] = _trim(critter)

    def fight_over(self, obs, died, fled_on_odds):
        """The fight has ended. One that was lost is kept: the opponents and
        how it ended. Returns a line about it, or None."""
        entry, self.pending = self.pending, None
        if not entry or not entry["foes"]:
            return None
        # Who of the companions is missing can be told only on a map: a look
        # at the world map shows nobody, and a fight the character walked
        # away from to the world map was kept as "Katja and Tycho died" while
        # both stood there alive, having won it.
        on_a_map = bool(obs.get("in_game") and obs.get("mode") in ("map", "combat") and obs.get("map"))
        alive = set(critter["name"] for critter in combat.companions(obs, radius=99)) if on_a_map else set()
        lost = [name for name in entry["friends"] if name not in alive] if on_a_map else []
        if died:
            how = "the character died"
        elif lost:
            how = "%s died" % " and ".join(lost)
        elif fled_on_odds:
            how = "the party ran on bad odds"
        else:
            return None
        entry.update({"foes": list(entry["foes"].values()), "how": how})
        del entry["friends"]
        del entry["sides"]
        old = self.book.get(entry["key"])
        if old is not None and sum(foe.get("hp", 0) for foe in old.get("foes", [])) > sum(foe["hp"] for foe in entry["foes"]):
            return None  # a bigger fight in the same place is already kept
        self.book[entry["key"]] = entry
        self.save()
        return "%s: %s against %s - kept, and weighed again from now on with the party as it stands" % (entry["place"], how, _crowd(entry["foes"]))

    def enemy_ground(self, state):
        """Where a party was beaten: ({map: names of those who did it}, the
        towns that are strongholds). Whoever of them attacks is no townsman
        who has turned on the character: they were never at peace with it.
        A town is a stronghold when a party was beaten in it and nobody in
        it trades with this party or has been good to it (the same test as
        for the walk there: `way_in`)."""
        maps, towns = {}, set()
        traders = set(trader.get("town") for trader in ((state or {}).get("traders") or {}).values())
        friends = set(friend.get("town") for friend in (((state or {}).get("people") or {}).get("friends") or []) if friend.get("kind") != "companion")
        for key, entry in self.book.items():
            if key.startswith("road/"):
                continue
            maps.setdefault(key.split("/")[0].upper(), set()).update(foe.get("name") for foe in entry.get("foes", []))
            town = entry.get("town")
            if town and town not in traders and town not in friends:
                towns.add(town)
        return maps, towns

    # ----- the odds against them today

    @staticmethod
    def _party(obs):
        """What of the party decides a fight; the odds are counted anew only
        when it changes."""
        player = obs["player"]
        weapons = tuple(sorted((item["pid"], (item.get("weapon") or {}).get("ammo", 0) > 0) for item in player.get("inventory", []) if item.get("type") == "weapon"))
        stimpaks = sum(item["qty"] for item in player.get("inventory", []) if item["pid"] in combat.STIMPAK_PIDS)
        friends = tuple(sorted((critter["name"], critter.get("max_hp", 0), combat.companion_arms(critter)["name"]) for critter in combat.companions(obs, radius=99)))
        soak = player.get("soak") or {}
        return (player.get("level"), player.get("max_hp"), player.get("ac"), tuple(soak.get("dt") or ()), tuple(soak.get("dr") or ()),
                weapons, min(stimpaks, 20) // 4, friends, tuple(sorted((player.get("skills") or {}).items())))

    @staticmethod
    def _rested(obs):
        """The same party at full health: what it is, not how its day went."""
        scene = dict(obs)
        scene["player"] = dict(obs["player"], hp=obs["player"]["max_hp"])
        scene["critters"] = [dict(critter, hp=critter.get("max_hp", critter.get("hp", 1)), dist=min(critter.get("dist", 1), 10)) if critter.get("party_member") and not critter.get("dead")
                             else critter for critter in obs.get("critters", [])]
        return scene

    def worn(self, player):
        """The catalogue's entry of the armour the character wears, or None."""
        item = next((item for item in player.get("inventory", []) if item.get("equipped") == "armor"), None)
        if item is None:
            return None
        return next((entry for entry in self.catalog.get("armor", []) if entry["pid"] == item["pid"]), None)

    def dressed(self, obs, armour):
        """The party as it would stand with the character in `armour`."""
        scene = dict(obs)
        player = copy.deepcopy(obs["player"])
        old = self.worn(player) or {"ac": 0, "dt": [0] * 7, "dr": [0] * 7}
        soak = player.get("soak") or {"dt": [0] * 7, "dr": [0] * 7}
        player["soak"] = {"dt": [max(0, have - was + new) for have, was, new in zip(soak["dt"], old["dt"], armour["dt"])],
                          "dr": [max(0, min(90, have - was + new)) for have, was, new in zip(soak["dr"], old["dr"], armour["dr"])]}
        player["ac"] = player.get("ac", 0) - old["ac"] + armour["ac"]
        scene["player"] = player
        return scene

    def armed(self, obs, weapon):
        """The party as it would stand with `weapon` (a catalogue entry) in
        the character's bag, loaded."""
        scene = dict(obs)
        scene["player"] = dict(obs["player"], inventory=list(obs["player"].get("inventory", [])) + [self._as_item(obs["player"], weapon)])
        return scene

    @staticmethod
    def _as_item(player, weapon):
        numbers = {"dmg_min": weapon["low"], "dmg_max": weapon["high"], "range": weapon.get("range", 1), "ap": weapon.get("ap", 4), "min_st": weapon.get("min_st", 0),
                   "skill": weapon["skill"], "skill_level": (player.get("skills") or {}).get(weapon["skill"], 0), "dmg_kind": weapon.get("kind", "normal")}
        if weapon.get("burst"):
            numbers.update({"burst_rounds": weapon["burst"], "burst_mode": "primary" if weapon.get("burst_only") else "secondary", "ap2": weapon.get("burst_ap", 6)})
        if weapon.get("capacity"):
            # Weighed with rounds for a long fight: what the weapon can do, not what the shops had.
            numbers.update({"ammo": weapon["capacity"], "ammo_max": weapon["capacity"], "caliber": -weapon["pid"]})
        item = {"pid": -weapon["pid"], "name": weapon["name"], "qty": 1, "type": "weapon", "weapon": numbers}
        return item

    def odds(self, obs, entry, cfg, what_if=None):
        """The safety check against the opponents of a lost fight, with the
        party as `obs` shows it. They hit as they hit then, corrected for
        the armour class the character has now."""
        player = obs["player"]
        shift = entry.get("ac", player.get("ac", 0)) - player.get("ac", 0)
        foes = []
        for foe in entry["foes"]:
            threat = dict(foe.get("threat") or {})
            threat["to_hit_you"] = max(5, min(95, threat.get("to_hit_you", 50) + shift))
            foes.append(dict(foe, threat=threat, dist=foe.get("dist", 8)))
        key = (self._party(obs), entry["key"], entry.get("day"), len(foes), what_if)
        if key not in self.cache:
            if len(self.cache) > 400:
                self.cache.clear()
            scene = obs
            if what_if:
                # The spare rounds a weapon would need are taken as had.
                extra = [{"pid": 0, "name": "rounds", "qty": 1, "type": "ammo", "caliber": item["weapon"]["caliber"], "rounds_total": 400}
                         for item in scene["player"]["inventory"] if item["pid"] < 0 and "caliber" in item["weapon"]]
                if extra:
                    scene = dict(scene, player=dict(scene["player"], inventory=scene["player"]["inventory"] + extra))
            win, death, weapon = combat.estimate(scene, foes, trials=int(settings(cfg)["trials"]), seed=7)
            self.cache[key] = (win, death, weapon["name"])
        return self.cache[key]

    # ----- the best the game holds

    def better_armour(self, player):
        """(what the worn armour lets through, [(entry, what it would let through)]): the armours of the game that stop clearly more, best first."""
        soak = player.get("soak")
        if not soak or not self.catalog.get("armor"):
            return None, []
        old = self.worn(player) or {"ac": 0, "dt": [0] * 7, "dr": [0] * 7}
        now = lets_through(soak["dt"], soak["dr"])
        rated = []
        for entry in self.catalog["armor"]:
            points = [max(0, have - was + new) for have, was, new in zip(soak["dt"], old["dt"], entry["dt"])]
            share = [max(0, min(90, have - was + new)) for have, was, new in zip(soak["dr"], old["dr"], entry["dr"])]
            rated.append((lets_through(points, share), -entry["ac"], entry["name"], entry))
        rated.sort(key=lambda row: row[:3])
        return now, [(row[3], row[0]) for row in rated if row[0] <= now - 3]

    def stronger_weapons(self, player, cfg, against=None, traders=None):
        """(the best weapon carried, [catalogue entries]): weapons the
        character's skills can use that would do clearly more than anything
        it carries (by the rating the fight code picks its weapon by),
        strongest first. `against`: the opponents whose armour the damage is
        weighed through. Only weapons with a known way to them
        are named - handed over in somebody's conversation, or seen for sale
        in this game: the item files also hold things that are nowhere to be
        had, and a goal that cannot be reached is worse than none."""
        if not self.catalog.get("weapons"):
            return None, []
        floor = int(settings(cfg)["skill_floor"])
        # Like with like: the weapons of the skills the character is best at. The odds take every enemy to be in
        # reach from the first round, which flatters a fist against a minigun thirty hexes off; a character built
        # for guns is shown guns.
        skills = player.get("skills") or {}
        leading = max([skills.get(weapon["skill"], 0) for weapon in self.catalog["weapons"]] or [0])
        floor = max(floor, leading - 25)
        carried = [option for option in combat.weapon_options(player, against) if option["usable"] and not option.get("blast")]
        best = max(carried, key=lambda option: option["rating"]) if carried else None
        have = set(item["pid"] for item in player.get("inventory", []))
        rated = []
        for weapon in self.catalog["weapons"]:
            level = (player.get("skills") or {}).get(weapon["skill"], 0)
            if weapon["pid"] in have or level < floor or weapon.get("min_st", 0) > player["special"]["ST"] + 2 or weapon["skill"] == "throwing":
                continue
            if not self._where(weapon, traders):
                continue
            option = next((option for option in combat.weapon_options(dict(player, inventory=[self._as_item(player, weapon)]), against) if option["pid"] is not None), None)
            if option is None or option.get("blast"):
                continue
            if best is None or option["rating"] >= best["rating"] * 1.05:
                rated.append((-option["rating"], weapon["name"], weapon))
        rated.sort(key=lambda row: row[:2])
        return best, [row[2] for row in rated]

    def _where(self, entry, traders):
        """Where a thing of the catalogue is to be had, as far as is known."""
        parts = []
        for base in entry.get("made_by") or []:
            thing = self.things.get(base)
            if thing:
                import memory
                parts.append("MADE, not handed over: " + memory.thing_text(dict(thing, says=[]), None, place=True))
        if entry.get("given_by"):
            # The names are those of the game's script files, cut to eight letters ("michae~1" is a second Michael).
            names = []
            for name in entry["given_by"]:
                name = name.split("~")[0].capitalize()
                if not any(other.startswith(name) or name.startswith(other) for other in names):
                    names.append(name)
            parts.append("handed over in a conversation with: %s" % ", ".join(names[:4]))
        shops = sorted(set("%s in %s" % (trader.get("name", "?"), trader.get("town", "?")) for trader in (traders or {}).values()
                           if any(goods.split(" x")[0].strip().lower() == entry["name"].lower() for goods in trader.get("goods") or [])))
        if shops:
            parts.append("seen for sale: %s" % ", ".join(shops[:3]))
        return "; ".join(parts)

    # ----- what the models read

    def text(self, obs, state, cfg, route=None):
        """The STRENGTH block. Counted on a map, where the companions are in
        sight; on other screens the last count is shown."""
        if not settings(cfg)["enabled"] or not obs.get("in_game") or not obs.get("player"):
            return None
        kept = state.setdefault("strength", {})
        if obs.get("mode") != "map" or (obs.get("combat") or {}).get("active"):
            return kept.get("text")
        player = obs["player"]
        scene = self._rested(obs)
        lines = ["STRENGTH - what the party is, against the best this game holds and against what has beaten it (armour and weapons are read from the game's files; "
                 "the odds are the safety check's, for the party rested):"]
        lines.append("  You: level %d, %d hit points (%d XP; the next level at %d)." % (player.get("level", 1), player.get("max_hp", 0), player.get("xp", 0), player.get("next_level_xp", 0)))

        relevant = self._relevant(route, int(settings(cfg)["show"]))
        hardest = max(self.book.values(), key=lambda entry: sum(foe.get("hp", 0) for foe in entry.get("foes", []))) if self.book else None
        against = (relevant[0] if relevant else hardest or {}).get("foes")

        now, better = self.better_armour(player)
        best_armour = better[0][0] if better else None
        if now is not None:
            name = player.get("armor") or "no armour"
            if better:
                lines.append("  Armour: %s lets through %d of 100 points of mixed fire (bullets, laser, flame, plasma, blast). Better exists in this game: %s." % (
                    name, now, "; ".join("%s (%d of 100%s)" % (entry["name"], rating, (" - " + self._where(entry, state.get("traders"))) if self._where(entry, state.get("traders")) else "")
                                         for entry, rating in better[:3])))
            else:
                lines.append("  Armour: %s lets through %d of 100 points of mixed fire - nothing in this game stops clearly more." % (name, now))

        # The weapon is weighed against each place's own opponents: a burst
        # of light rounds does for thugs in leather and nothing to a hide
        # that stops five points of every round.
        best, stronger = self.stronger_weapons(player, cfg, against, state.get("traders"))
        arms = {}
        for entry in relevant:
            _carried, better = self.stronger_weapons(player, cfg, entry.get("foes"), state.get("traders"))
            arms[entry["key"]] = better[0] if better else None
            stronger += [weapon for weapon in better if weapon not in stronger]
        if best is not None:
            mine = "%s (%d-%d a %s%s)" % (best["name"], best["low"], best["high"], "round" if best["ranged"] else "blow", ", bursts of %d" % best["burst_rounds"] if best.get("burst_rounds") else "")
            if stronger:
                lines.append("  Weapons: the best you carry is %s. Stronger for your skills%s: %s." % (
                    mine, " against the hide of some of those below" if against else "",
                    "; ".join("%s (%d-%d%s%s)" % (weapon["name"], weapon["low"], weapon["high"], ", bursts of %d" % weapon["burst"] if weapon.get("burst") else "",
                                                 (" - " + self._where(weapon, state.get("traders"))) if self._where(weapon, state.get("traders")) else "") for weapon in stronger[:4])))
            else:
                lines.append("  Weapons: the best you carry is %s - nothing your skills can use does clearly more." % mine)

        friends = combat.companions(obs, radius=99)
        if friends:
            import render
            lines.append("  Companions (they cannot wear armour you give them; each fights with what it holds, and the game does not let every one of them "
                         "use every weapon - what it cannot use is cargo): " + ". ".join(
                "%s, %d hit points, %s %d-%d%s" % (critter["name"], critter.get("max_hp", critter.get("hp", 0)), combat.companion_arms(critter)["name"],
                                                   combat.companion_arms(critter)["dmg"][0], combat.companion_arms(critter)["dmg"][1],
                                                   render.companion_weapons_text(critter, player)) for critter in friends) + ".")
        else:
            lines.append("  Companions: none.")

        towns, places = {}, {}
        if relevant:
            lines.append("  WHAT HAS BEATEN A PARTY BEFORE (in this game or an earlier one), and the odds against the same opponents today:")
            for entry in relevant:
                win, death, _weapon = self.odds(scene, entry, cfg)
                said = "today: win %d%%, death %d%%" % (round(win * 100), round(death * 100))
                dressed = None
                if best_armour is not None:
                    dressed = self.dressed(scene, best_armour)
                    more = self.odds(dressed, entry, cfg, what_if=("armour", best_armour["pid"]))
                    said += "; in %s: win %d%%, death %d%%" % (best_armour["name"], round(more[0] * 100), round(more[1] * 100))
                best_weapon = arms.get(entry["key"])
                if best_weapon is not None:
                    armed = self.armed(dressed if dressed is not None else scene, best_weapon)
                    more = self.odds(armed, entry, cfg, what_if=("armour", best_armour["pid"] if best_armour else 0, "weapon", best_weapon["pid"]))
                    said += "; %swith a %s: win %d%%, death %d%%" % ("in it and " if dressed is not None else "", best_weapon["name"], round(more[0] * 100), round(more[1] * 100))
                lines.append("   - %s: %s (%s%s). %s." % (entry["place"], _crowd(entry["foes"]), entry.get("how", "lost"), ", level %s then" % entry["level"] if entry.get("level") else "", said[0].upper() + said[1:]))
                places[entry["key"]] = {"place": entry["place"], "win": win, "death": death}
                if entry.get("town"):
                    worst = towns.get(entry["town"])
                    if worst is None or death - win > worst["death"] - worst["win"]:
                        towns[entry["town"]] = {"win": win, "death": death, "place": entry["place"], "who": _crowd(entry["foes"]), "how": entry.get("how", "lost"), "step": state.get("step", 0)}
        kept["towns"] = towns
        kept["places"] = places   # what the long look measures progress by (review.py)
        kept["text"] = "\n".join(lines)
        return kept["text"]

    def _relevant(self, route, limit):
        """The lost fights worth showing: those on the route first, then the hardest."""
        route = route or {}
        wanted = [str(name).lower() for name in [route.get("task_at"), route.get("to")] + list(route.get("then") or []) if name]

        def rank(entry):
            town = (entry.get("town") or "").lower()
            near = entry.get("place", "").lower()
            on_route = next((index for index, name in enumerate(wanted) if name and (name == town or name in near)), len(wanted))
            return (on_route, -sum(foe.get("hp", 0) for foe in entry.get("foes", [])))

        return sorted(self.book.values(), key=rank)[:limit]


def _crowd(foes):
    """'5 Super Mutant Patroller (Minigun, Flamer)'."""
    names = {}
    for foe in foes:
        names[foe["name"]] = names.get(foe["name"], 0) + 1
    arms = sorted(set(foe.get("weapon") for foe in foes if foe.get("weapon")))
    return ", ".join("%d %s" % (count, name) for name, count in sorted(names.items(), key=lambda pair: -pair[1])) + (" with %s" % ", ".join(arms[:5]) if arms else "")


def way_in(state, cfg, town):
    """Why the walk to `town` should wait, or None: the party was beaten
    there, and the safety check still gives death better odds than victory.
    Said once; the same order given again is carried out."""
    options = settings(cfg)
    if not options["enabled"] or state is None or not town:
        return None
    kept = state.setdefault("strength", {})
    found = (kept.get("towns") or {}).get(town)
    if not found or found["death"] <= found["win"]:
        return None
    # A town where somebody trades with the party or has been good to it is
    # no stronghold: one building of thugs in it does not close the town.
    if any(trader.get("town") == town for trader in (state.get("traders") or {}).values()):
        return None
    if any(friend.get("town") == town and friend.get("kind") != "companion" for friend in (state.get("people") or {}).get("friends") or []):
        return None
    warned = kept.setdefault("warned", {})
    if state.get("step", 0) - warned.get(town, -999) <= int(options["warn_again_after"]):
        return None
    warned[town] = state.get("step", 0)
    return ("NOT STARTED - the party is not fit for %s: against %s there (%s) the safety check gives it, as it stands and rested, win %d%% and death %d%%. "
            "Nobody in a stronghold can be refused. STRENGTH says what this game still holds for the party - armour, weapons, levels - and where: get that first. "
            "To go anyway (to look from the edge of the map, to talk, or because nothing more can be had) call travel_to again." % (
                town, found["who"], found["how"], round(found["win"] * 100), round(found["death"] * 100)))
