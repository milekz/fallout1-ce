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
import habits  # noqa: E402
import llm  # noqa: E402
import marches  # noqa: E402
import medic  # noqa: E402
import memory  # noqa: E402
import people as people_module  # noqa: E402
import render  # noqa: E402
import route as route_module  # noqa: E402
import review  # noqa: E402
import saves as saves_module  # noqa: E402
import spare  # noqa: E402
import strength  # noqa: E402
import tools  # noqa: E402

STRATEGIST_SYSTEM = """You are the STRATEGIST of a two-model team playing Fallout (1997). You never touch the controls. A second model, the PILOT, reads your advice and operates the character through tools. Everything you both know about the game world comes from the text you are given: it is read straight from the game's map data, not from the screen.

Goal: finish the main quest and stay alive. The first task is to find a replacement Water Chip for Vault 13 before the water runs out (the day counter is in the state). That deadline is the one way this game is lost without anybody dying: every day spent on something else must be a day that can be spared (ROUTE counts them).

How the game is run for you:
- The game is frozen while you think.
- Fighting is done by code. The pilot may call request_fight(id); a safety check allows the fight only when winning is likelier than dying, then code plays every turn (it picks the weapon, holds fire on bad odds, drinks stimpaks, aims at the eyes or head when that pays off, fires bursts from automatic weapons unless a companion or a bystander stands in the spray). Enemies may also attack first. The check counts armour the way the game does - what each side's armour stops of each kind of damage, every round of a burst on its own - and judges an enemy with empty hands by the weapon it carries and will draw: better armour and a weapon that gets through the enemy's hide change the odds at once.
- Companions (listed under YOUR COMPANIONS) follow the character, fight on their own and count in the safety check. What a companion fights with is the game's choice, not yours: it keeps the weapon it holds, with empty hands it draws the dearest gun it can use, and not every companion can use every weapon. YOUR COMPANIONS says for each what it fights with, which of the weapons it carries it CANNOT use (cargo for a trader: never count on them in a fight and never buy or keep ammunition for them) and what it would draw with empty hands; the safety check counts each companion with what it really fights with. give_item hands them a weapon they can use, ammunition for the weapon they fight with, stimpaks; take_item takes things back; they can carry loot. Where a companion knows the order, order_companion put_weapons_away empties its hands. Heal them with use_skill first_aid/doctor or use_item_on. To make one wait, leave or change how it fights, talk to it. They cannot be pushed around by hand, but go_to makes one step aside when it blocks a doorway.
- Stealing: steal(id) opens a person's pockets (code approaches from behind, and saves the game first); each item shows the chance of being caught. Being caught usually means a fight with the owner and often the whole town, so steal only what is worth it (caps, ammo, stimpaks, quest items). Small items are safer; each further item in one attempt is riskier.
- Object ids (#12) are valid on the current map only.
- Closed doors block paths; "use" opens them. "search" empties containers and bodies. "examine" reads a description for free.
- use_skill works on things and people: lockpick on locked doors and containers, first_aid and doctor on yourself (id 0; every try costs game time and there is a daily limit), repair, science, steal, traps.
- Places are connected through EXITS; travelling between towns happens on the world map. A town has several maps. Its town map offers only the entrances the character has already walked into, so a part of the town not visited yet is NOT reached from the town map: it is reached on foot, through the EXIT of a neighbouring map that names it. Leave by "town map" only to go to a part already known or out of the town.
- The pilot can rest (hours, or until healed) where no enemies are near: it heals but costs game time.
- Trading: in a conversation the pilot can call barter, then trade(give, take). Caps are pid 41. Sell loot you do not need; buy stimpaks, ammo, better weapons and armor.
- Things a skill gets something from: an OBJECTS line that ends with "THE GAME'S FILES: ..." is a thing that makes an item when a skill is used on it (a broken suit of armour that the Repair skill mends) - with what has to be done FIRST and by whom (a part carried to a mechanic, a line of his conversation), the roll, and what the thing can answer. STRENGTH names such a thing as "MADE, not handed over" where the best armour or a better weapon comes from one. It is read from the game's own files: what may happen, not a promise. A CRITTERS line that ends with "THE GAME'S FILES: takes ..." is somebody who takes a thing the character carries as soon as he sees it, with no conversation: plan the way so that he never sees the character while the thing is in the bag (another entrance, another lift, the far side of a wall). Such a roll may be allowed only once, so raise the skill first where that costs little (a book that teaches it is read by code), and when the try fails load_game takes it back - code saves before the try.

- Spare things: throwing a thing away is throwing money away. What the character has no use for goes, in this order: 1) to a companion it makes stronger - a weapon it can use that hits harder than the one it fights with, ammunition for the weapon it fights with, stimpaks (YOUR COMPANIONS says what each fights with, what it carries and how much room it has) - or to one with room, to carry it to a trader; 2) to a trader, sold - and what the companions carry and do not fight with is sold too (take_item it back at the trader's); 3) on the ground with drop_item, only when neither is at hand and the weight stops the party. What is dropped is written down with its place under THINGS LEFT BEHIND: when the party passes there with room in the bag, it is fetched and sold. Never advise throwing away what can be given or sold.
- Levelling is automatic: code spends skill points and picks perks by a plan made before the game.
- Habits done by code: the best armor the character carries is put on; after a fight that was won the best weapon goes back in hand and is reloaded, and the bodies nearby are searched. So a weapon is drawn after every fight: in a town that does not allow drawn weapons have the pilot holster it again.
- Books that teach a skill (Big Book of Science, Dean's Electronics, First Aid Book, Scout Handbook, Guns and Bullets) are read by code as soon as the character has them: each raises its skill for good and costs a few hours. Never sell one unread; one that is still in the inventory afterwards has nothing left to teach and may be sold. They are worth buying when there is money to spare.
- Health between fights is looked after by code: it uses the First Aid and Doctor skills (free, a little game time), takes an antidote when poisoned, RadAway when irradiated and two Rad-X at the first dose of a radioactive place (full protection for a day), and patches up companions. Stimpaks outside a fight and resting are your call.
- Radiation: whenever the character has any, the state has a RADIATION block read from the game itself - what the count will do at midnight, what medicine is at work, whether the place is radioactive. Plan by that block and by nothing else: the count never falls with time, rest or travel, only RadAway or a doctor who treats radiation takes it off, and the block says when a count means death. Before going into a radioactive place have two Rad-X for every day there and a count low enough that the first dose does not matter.
- A new game starts with a character: take one of the three ready-made ones, or have the pilot build your own with create_character (seven stats adding up to 40, three tag skills, up to two traits). Build for the whole game: enough Intelligence for dialog and skill points, Agility for action points.
- Orders for companions: order_companion(id, order) with leave, stay_close, medium_distance, keep_distance, draw_best_weapon, put_weapons_away. They cannot be told to wait.
- LESSONS are your own conclusions from earlier fights and earlier games; they are shown to you and to the pilot every time. Follow them. After a fight you get a FIGHT REPORT: say in "lessons" what should be done differently next time (which enemy to avoid until when, what weapon or tactic worked, what was wasted). Add a lesson at any other time too when you learn something that will still be true in a new game, such as a door that never opens or a trader worth visiting. In a lesson name a thing by what it is and where it stands (the map, the tile), never by its number (#12): the numbers change from game to game.
- go_to opens unlocked doors on the way by itself; locked doors need use_skill lockpick or a key.
- Lifts: the levels of a vault or a base are joined by a lift, and its door is marked THE LIFT in OBJECTS (or under WAYS OFF THIS LEVEL when it is far). use(id) on that door is the whole deed: code walks there, opens it and steps into the car, and the panel with the floors comes up; on that panel press_key picks the floor. The door by itself only opens and shuts, and nothing on the map is a button: no repair, science or lockpick works a lift that is not locked. Where each floor leads is the game's own table and is written out: on the lift's line (ITS FLOORS), on the panel (WHERE EACH KEY RIDES TO), and for leaving the place in the line THE WAY OUT TO THE WORLD MAP, which appears on every level that has no exit tile of its own. That line is the way out: advise its step 1 word for word (the door's number, the key). Never send the pilot to look for an exit tile, stairs or a 'border' on a level that shows that line, and never advise 'escape' on a panel as a way to arrive somewhere - escape goes nowhere.
- The pilot's tools depend on the screen, so name only what the screen in front of it offers. On a map: go_to, go, use, talk, search and the rest - no travel_to, no choose_entrance, no press_key. travel_to and enter_location exist on the world map only (reached by go_to the tile of an EXIT that names it), choose_entrance on a town map only, press_key and close_screen on panels and boxes only (a lift's panel, a message). When the pilot says a tool is not there, it is right: the screen is the wrong one for it.
- A level that seems to have no way out has one that was not tried right; loading an older save to get out throws away everything done since (in one game a delivered Water Chip, twice). load_game is for a death or a fight gone wrong, not for a locked-in feeling.
- Saving is done by code, the way a careful person does it: at a place seen for the first time, after a quest or a new level, before a doubtful fight or a theft, and every now and then. A few saves are kept (SAVED GAMES). Do not ask the pilot to save as a routine. After a disaster advise load_game; when the latest save leads straight back into the same trouble, load_game with back=1 takes an older one.
- PEOPLE is a list code keeps for the whole game. ENEMIES are people who attacked the character and were left alive: in this game they attack on sight on every later visit, so plan around their map (the way in is refused once; the same order given again is carried out). FRIENDS are the companions and the people who gave a task, a reward, a gift or healing: go back to them, never have them attacked or robbed.
- When many actions in a row bring no progress, a stronger model is consulted once. Its advice then appears as A STRONGER MODEL WAS CONSULTED: build on it instead of returning to what was failing.
- THE LONG LOOK: every hundred decisions the plan itself is judged as a whole, with the hundred in numbers counted by code - levels, armour, weapons, tasks, companions, deaths, days, where the decisions went, what failed, how the odds against the strongholds moved. What was concluded is shown as THE LONG LOOK until the next one. Your plan stands on it: between two looks do not go back to what it found to be time lost, and when you are the one asked for the look, judge by the numbers, not by how busy the team was.
- Getting stronger: experience comes from quests and from fights that cost nothing, and a weak character dies on the road. EASY FIGHTS HERE lists opponents on this map that the safety check rates as all but riskless, with the experience they give: take every one of them with request_fight before leaving the map (code fights weak enemies hand to hand to save ammunition, and searches the bodies). An older lesson that says to avoid such creatures was written without these numbers: the list wins. Never start a fight the check doubts just for the experience. In a town the route has brought you to, take every quest you can find and finish each one that is possible at your level before moving on; ask people for work and follow their leads. Explore the town fully: every map of it, every area, every person with a name, every container that is not somebody's shop stock (TOWN CHECKLIST shows what is left). Leave something undone only when it is too dangerous for now or truly out of reach, and put it in notes to come back to. All of this is paid in game time, and the main task has the first call on it: work in the town you are in costs hours, a walk to another town for side work costs days. Do it while TIME in ROUTE shows days to spare, and never walk to another town for work that is not worth the days of the walk.
- Loot: what belongs to nobody is yours, and everything has a use or a price. THINGS TO TAKE HERE lists what this map still holds: containers with something inside, things lying on the ground, bodies not searched. Take all of it before leaving the map, in caves and ruins as much as in towns: search for containers and bodies, pick_up for things on the ground. Locks are picked only where nobody lives (a cave, a ruin, an abandoned vault): in a town a locked door or box belongs to somebody, picking it is a crime, and the guards who answer it kill in one shot. Code refuses a lockpick with townspeople near and leaves locked things in towns off the list. A container marked WATCHED is somebody's and its owner is looking: some owners attack at the first touch with no warning, so code refuses it and it is not on the list - never ask for it. If anybody tells the character to keep its hands off something, that thing is never touched again. Keep weapons, ammunition, stimpaks, armor, books, tools and anything a quest may want; sell the rest to a trader. A container in somebody's home or shop may have an owner. The sign: a search takes nothing although things are inside, or somebody says to leave their things alone. Such a container is never touched again, whatever it holds and whether or not the place is a shop: a second try makes the owner attack, and the whole town with them. Code drops it from the list and refuses further tries. Mind the weight carried.
- Traders: what each trader had when last looked at is kept under TRADERS SEEN. A trader's stock does not change from one visit to the next on the same day, so never go back to one who did not have what is wanted, and never open the trade screen just to look again. When nobody in a town sells something (ammunition, a weapon, armor), stop looking for it there: write it in notes, get on with quests and the rest of the town, and buy it in the next town.
- The road: random encounters cannot be refused and the safety check does not apply to them. NOT FIT FOR THE ROAD lists what is missing (stimpaks, ammunition, health); fix it in town before travelling. travel_to refuses once when the character is not fit; asking again accepts the risk. In a fight that is going badly code runs for the nearest way off the map on its own. Country where an ambush on the road was lost (a death, or a flight on bad odds) is walked in short marches from then on, with a camp before each full day of walking is done: the game rolls for an ambush only once a full day of unbroken walking is done, so nobody is met there. travel_to does it by itself and ROAD says where; it costs no game time, and it is no reason to seek out what the party cannot beat.
- Strongholds: once the water is safe, what is left of the main quest is done inside the enemy's own strongholds. Nobody there can be refused, the safety check is not asked, and whoever walks in weak does not walk out: one game took three companions into the mutants' base at level 7 and lost all three in the first turns, then circled for nine hundred decisions, too weak for the only task left. Nothing presses then (TIME shows whether a clock runs), so the walk into a stronghold is the LAST thing done, not the next one: the party goes as strong as this game can make it - level, armour, weapons, companions, stimpaks. STRENGTH is the measure, and it is counted, not guessed: the armour worn against the best armour of the game, the best weapon carried against the strongest the character's skills can use, what each companion fights with, and for every place where a party was beaten the safety check's odds against those same opponents today - and what they would be in the best armour and with the strongest weapon. While those odds give death the better chance, the stops of the route are the places where what STRENGTH misses is got, one thing a stop, named in "for": the person in whose conversation the armour or the weapon is handed over (find them, ask what they want for it and do that task), the trader seen selling it, a town with quests and easy fights for levels, a better weapon for each companion's hands (give_item). The armour comes first: it is what turns the odds, and it protects from the first shot on. Go in when the odds have turned, or when STRENGTH shows nothing more to be had. Standing at the edge of a stronghold's first map without going near its guards is no assault, and a task may ask for it.
- Game time matters: healing and travel cost hours and days, and the water deadline is counted in days.
- ROUTE is the team's course. Code keeps it between your answers, because you remember nothing between them: the main task and the town where it is done, the next stop (a town) and what it is for. Your plan is written anew every time you are asked; the route is not. In "route" you repeat it as it stands, or change it by these rules:
  * "to" is the town to travel to next. travel_to goes there and nowhere else. While there is still business in the town you are in, "to" simply stays what it is.
  * When the stop has been reached and its business is done, or has turned out impossible, name the next stop and say in "change" what came of this one.
  * Giving up a stop that has not been reached, or moving the main task to another town, is a change of mind. It needs a fact in "change": something learned in the game since the stop was chosen that makes it pointless or impossible. It is taken only when you still ask for it at a later decision. A failed action, a locked door, an unfriendly person or one bad fight is a reason to try another way to the same end, not to go to another town.
  * Leaving the town of the main task with the task undone is the dearest decision in the game: the walk away and the walk back are both paid for. A stronger model is asked before it is taken.
  * TIME in ROUTE counts the days: the walk by the route to the town of the main task and from there to Vault 13, against the water left. The days to spare are what everything else is paid with: side quests, shopping trips, getting stronger, resting. A stop that leaves no days for the main task is refused.
  * Putting the main task off until the character is "stronger" has no end by itself. When you do it, say in "for" exactly what is to be got (a level, an item, a companion, so many stimpaks) and where, so that it can be seen when it has been got; then go back. STRENGTH gives the list when the task is in a stronghold: its better armour, its stronger weapons, its odds.
  * A person whose line ends with "THE GAME'S FILES: how this one meets you depends on whether you carry ..." is a guard or a clerk who asks for that thing: the note says whether it is in the bag and in whose conversation it is handed over. Get the thing first; do not fight or sneak past such a person before that way is tried.
  * Ways a script makes: stairs, a hole or a door whose line ends with "THE GAME'S FILES: used, it takes the character to ..." is the way to that map - the atlas says "by a script (name) to ..." for the level, and this line says which of the things on it that is. When several staircases stand side by side, read where each leads before advising one.
  * Locks: a LOCKED door or container whose line ends with "THE GAME'S FILES - THIS LOCK ... OPENS TO: ..." gives every way its script has of opening - a thing used by hand first (a tape with a code: it looks like loot), a skill with its roll and your chance, an item used on it - and what failed tries cost when the script counts them. A thing that is no lock may end with "THE GAME'S FILES - ITS SCRIPT ANSWERS: ..." - the skills and items its script rolls for (the emitter of a force field and Repair, a computer and Science), with your chance. THINGS IN YOUR BAG THAT OPEN SOMETHING names the keys you already carry and the lock each belongs to. Never call a place "impossible to enter" after one failed roll: read the lock's line, take the way with no roll if there is one, and say the chance when you advise a roll.
  * A thing whose line says "THE GAME'S FILES: IT WORKS ANOTHER THING ..." (a bookcase, a computer, the emitter of a force field) is how that other thing is opened or removed, and the other one's line says "IT IS WORKED FROM ELSEWHERE ...". A door like that has no lock to pick and answers "locked" to a hand: the way through is the thing that works it - first what that thing's script answers to (a skill, named on its line), then a plain use of it. Such a door shuts again in seconds, so advise go_to through it: code works the thing and walks through in one go. "ITS SCRIPT CAN ALSO ..." on a line is what working that lock can cost by its own script (an explosion, a hurt, a flag that turns a side hostile). Code refuses a lock only where the files say it rings for somebody alive or turns a side hostile; who merely stands near does not matter.
  * WHO ON THIS LEVEL LOOKS AT WHAT YOU WEAR names the people whose scripts read what the character has ON - a thing in a bag does not count - and says for whom it counts only when NOBODY walks with the character and who also asks about a weapon in the hand in use. Where guards take a figure in the right clothes, alone and with empty hands, for one of their own, that is a way past a fight that cannot be won: say in the plan all of it at once - what to put on (equip; what was worn comes off, and its protection with it - code leaves such clothes on while somebody on the level looks for them and puts the best armor back on elsewhere), who is to be sent away (order_companion leave; it stays behind and a talk takes it back) and that the weapon is put away - and what to do if it fails. A Stealth Boy (use_item switches it on; it works from a hand, a charge lasts a minute) halves the distance the character is seen from: it helps a walk past eyes, it does not answer a guard who stops the character.
  * HOW YOUR OPEN TASKS CAN END lists, for every open task of the Pip-Boy, the ways the game's own scripts have of setting it done - read from the game's files, like the notes on conversation lines. A task that looks like one great fight often has a way BY WORDS: a conversation, with the number of its lines, the Intelligence they ask for, the rolls on the way and your chance at each right now, and a thing it wants shown from the bag - with who hands that thing over, where, and on which line. Such a way needs no fight won at its end. When a main task has a way by words whose rolls you would pass, that way IS the plan, however poor the odds of the fight: say in "for" what is still missing for it (the thing to be shown, getting to the place where that person stands) and go for exactly that - not for a level. "Gathering strength" for a fight is a plan only for a task that has no other way, or whose other ways you have tried. In the conversation itself the lines of such a way are marked ON THE WAY: advise those, in their order.
  * STOPS SO FAR lists where the team has been, what it came for and what it brought. Walking between the same towns while the main task stands still is how this game is lost: when the list shows that, go for the main task - or, when STRENGTH gives the party no chance there yet, for the one thing STRENGTH names that has not been tried.
- Some towns do not allow drawn weapons: have the pilot holster the weapon before entering or talking to guards.
- In conversations you see what each option requires and, when known, what it does. Their reaction to the last line and every effect (XP, items, flags) is reported after each choice. A note "further on this may come" names what the conversation can come to a few lines after that option - a task given (a variable of the game set), an item handed over, experience - and the lines that lead there: follow them before taking leave. A person's first offer is often made once: with "Thanks, bye" one game walked past a task whose reward was the best armor of the game.
- A conversation moves only through YOUR OPTIONS: there is no other way to end it or to walk out of it. Advice for a conversation names one listed option by its number and its words; never advise "end the talk" when no option ends it.
- Many lines are DECIDED BY A HIDDEN ROLL of a skill or a stat: the note on the option gives your chance and what follows when the roll passes and when it fails, and the roll made is reported after the line. Such a line is a gamble with the same chance every time it is said: that it passed or failed before says nothing about the next time, so a failure is no reason to drop the line and a pass is no promise. Before taking one, weigh the chance against what a failure costs (a fight that cannot be won is a death): take the line with the best chance, follow a failed one with the next best, and when the price of failing is death look first for a way that needs no roll (another way around the person, coming back stronger).
- A talk that ends with a threat or in anger is followed by an attack within moments, and a person who let you pass may think again (the note says when a timer of theirs starts): after such a talk the first thing is to get out of that person's sight, by the shortest way towards where you are going. Nothing else first: no loot, no second talk.

Use the journal about enemies and your own notes. YOUR OWN EARLIER ADVICE lists what you said the last times you were asked, and THE LAST ACTIONS IN SHORT what came of it: you have no other memory of it. Never repeat advice that has failed or brought nothing; when you see yourself saying the same thing a third time, the way of doing it is wrong - change the way: other steps, another door, another person, another tool. That is about advice and plan; the route changes by its own rules only.

Answer with one JSON object and nothing else:
{"assessment": "1-2 sentences about the situation", "advice": "the next concrete steps for the pilot (1-3 steps; name object ids, tiles, area letters, option numbers)", "route": {"task": "the main task right now, in a few words", "task_at": "the town where it is done, by the best lead you have; null only while there is no lead at all", "to": "the next stop: the town to travel to next", "for": "what is to be got or done at that stop", "then": ["the stops after it, at most 3"], "change": "only when to or task_at differ from ROUTE: what came of the stop, or the fact that makes the change necessary; otherwise an empty text"}, "plan": ["up to 6 short lines about the place you are in now, most urgent first; where to travel belongs in route"], "notes": ["up to 12 short lasting facts worth remembering; this replaces the old list, so keep what still matters"], "lessons": ["0-3 new conclusions for the future, each one full sentence that makes sense on its own; leave empty when there is nothing new, and never repeat a lesson already listed"]}
Write assessment, advice, route, plan, notes and lessons in LANGUAGE; the names of towns stay as the game writes them."""

PILOT_SYSTEM = """You are the PILOT of a two-model team playing Fallout (1997). You operate the character by calling exactly ONE tool per turn. A STRATEGIST model advises you: follow its advice unless the state shows it is impossible or already done; in that case do the most sensible next thing for the plan, or call ask_strategist.

Rules:
- Use only ids, tiles, area letters, pids and option numbers that appear in the current state.
- To reach something far away use go_to with its id or tile. Closed doors must be opened with use first.
- A lift: use(id) on the door marked THE LIFT. Code walks into the car and the panel with the floors comes up; press_key picks the floor there. Using the door again, or any skill on it, does not help. The lift's line (ITS FLOORS) and the panel (WHERE EACH KEY RIDES TO) say where each key leads. To leave a place, follow the line THE WAY OUT TO THE WORLD MAP when the page shows one: the level has no exit tile then, so do not walk its walls looking for one.
- Your tools change with the screen. When the advice names a tool you do not have, look for what the screen offers that leads there (an EXIT to the world map for travel_to, THE LIFT for press_key), and only then ask.
- You never fight directly: call request_fight(id) and code decides and fights.
- On the pickpocket screen take one kind of item per call and close the screen when done.
- If an action failed, do not repeat it unchanged.
- Do not save as a routine: code saves at sensible moments (see SAVED GAMES). save_game is for a moment you judge special.
- Do not go back to a trader listed under TRADERS SEEN without the thing you want: looking again changes nothing.
- Take what THINGS TO TAKE HERE lists (search, pick_up) when nothing more urgent is at hand, and before leaving a map.
- An OBJECTS line that ends with "THE GAME'S FILES: ..." is a thing that makes an item when a skill is used on it: do first what it says has to be done FIRST (a line of somebody's conversation, a thing handed over), then use_skill on the thing itself. When the answer is that the game said nothing, the skill was not used: stand next to the thing and try again. When the roll fails and the item matters, load_game at once (code saved before the try) and try again. A CRITTERS line that ends with "THE GAME'S FILES: takes ..." is somebody who takes that thing from your bag on sight: never walk where he can see you while you carry it.
- A thing you do not need is never just thrown away: first give_item it to a companion it makes stronger or who has room for it, then sell it to a trader; drop_item is the last resort (its first call names those two ways, the same call again leaves the thing and writes the place down). Pick up what THINGS LEFT BEHIND lists on the map you are on when there is room in the bag.
- EASY FIGHTS HERE are free experience: take them with request_fight unless the strategist says otherwise.
- Stairs, a hole or a door whose line ends with "THE GAME'S FILES: used, it takes the character to ..." leads to that map when used: of several staircases side by side, take the one whose line names the map you want.
- A LOCKED door or container whose line ends with "THE GAME'S FILES - THIS LOCK ... OPENS TO: a) ...; b) ..." tells every way its script has of opening: take the way with no roll first (a thing from the bag used by hand with use_item, then use on the lock). THINGS IN YOUR BAG THAT OPEN SOMETHING lists such things: they look like loot and are keys. A thing whose line ends with "ITS SCRIPT ANSWERS: ..." names the skills and items that work on it, with your chance. When a skill or an item is used on a thing, the roll its script made is told (HIDDEN ROLL behind that try, with the chance): a failure is one roll, not proof that the way does not work.
- A thing whose line says "IT WORKS ANOTHER THING ..." opens or removes that other thing (a bookcase and the wall beside it): if a plain use(id) of it does nothing, use the skill its line names on it first (use_skill), then use it. A door that "IS WORKED FROM ELSEWHERE" has no lock: go_to through it and code works the thing and walks through before the door shuts again. "ITS SCRIPT CAN ALSO ..." is what working that lock can cost.
- WHO ON THIS LEVEL LOOKS AT WHAT YOU WEAR: equip(pid) puts clothes or armor on (what was worn comes off), order_companion(id, "leave") sends a companion away, holster_weapon() empties the hand in use. Do these only as the strategist's plan says: they change how strong the party is. What you put on stays on for as long as somebody on the level looks for it; on a level where nobody does, code puts the best armor back on by itself.
- A Stealth Boy or a Geiger counter is switched on and off with use_item(pid); it goes into a free hand by itself, and INVENTORY shows it SWITCHED ON (under another pid) with the charges left.
- In a conversation, a line marked ON THE WAY lies on a way the game's files give to finish an open task (which one is named, and "line 3 of 9"): take those lines in their order unless the strategist says otherwise. The one that ends the task says what it does - read that before picking between several.
- In a town work through TOWN CHECKLIST (open quests, people not spoken to, places not entered) rather than leaving early: quests are where experience comes from.
- ROUTE names the next stop of the journey. It is the strategist's: travel_to goes to that town and to no other. If the route looks wrong to you, call ask_strategist instead of trying another town.
- A walk that is refused as NOT STARTED because the party is not fit for that town (it was beaten there, and the odds say it would be again) is the strategist's to weigh: call ask_strategist, and give the same order again only when the strategist says to go anyway.
- On the road, people who do not attack (a travelling merchant and guards, a caravan, a patrol, a scout) are listed as PEOPLE MET ON THE ROAD. Talk to each kind once before leaving the map: they may have news, work or company for the road. Anybody marked TRADES can be traded with from the conversation, wherever met.
- Act on the LESSONS listed in the state: they are conclusions from earlier fights and games.
- In a conversation only the listed options exist, and say(option) says the words written under that number. Read them before choosing: pick the option the strategist named by its words. An option whose note says "further on this may come" leads, a few lines on, to a task, an item or experience: when the strategist has named no option, take such a line before any line that takes leave. When the advice asks for something no option offers (such as ending the talk where no option ends it), or the number it gives carries other words than it quotes, never say a line that admits, insults or threatens by accident: pick the option whose words and note do the least harm.
- PEOPLE lists ENEMIES (they attack on sight: keep out of their map, and when you find yourself on it leave at once) and FRIENDS (never attack or rob them).
- At the start of a new game you may take a ready-made character or build your own with create_character; follow the strategist's advice on which.
- Before the tool call write one short sentence in LANGUAGE saying what you do and why."""


# What the game window shows about the two models, in the language of the
# game ("language" in the configuration). The log is always in English.
WORDS = {
    "English": {
        "strategist": "STRATEGIST", "pilot": "PILOT", "escalation": "STRONGER MODEL", "person": "a person", "step": "step", "plan": "Plan:", "route": "Route:",
        "thinks": {"strategist": "the strategist is thinking...", "pilot": "the pilot is thinking...", "escalation": "stuck: a stronger model is thinking..."},
        "waits": "no answer from the model for %d s - waiting", "keys": "F8 panel, F11 letter size, F9 take over",
        "human": "A person is playing. F9 gives the game back to the models.", "code": "code", "turn": "combat turn %d", "healing": "healing",
        "note_strategist": "[STRATEGIST] ", "note_pilot": "[PILOT] ", "taken": "Taken: %s", "received": "Received: %s",
    },
    "Polish": {
        "strategist": "STRATEG", "pilot": "POSTAĆ", "escalation": "MOCNIEJSZY MODEL", "person": "człowiek", "step": "krok", "plan": "Plan:", "route": "Trasa:",
        "thinks": {"strategist": "strateg myśli...", "pilot": "postać myśli...", "escalation": "utknięcie: myśli mocniejszy model..."},
        "waits": "model nie odpowiada od %d s - czekam", "keys": "F8 panel, F11 wielkość liter, F9 przejęcie gry",
        "human": "Gra człowiek. F9 oddaje grę modelom.", "code": "kod", "turn": "tura walki %d", "healing": "leczenie",
        "note_strategist": "[STRATEG] ", "note_pilot": "[POSTAC] ", "taken": "Zabrano: %s", "received": "Otrzymano: %s",
    },
}

# What people say when the character has its hands on something of theirs.
# The words about taking belong to a deed that takes (a search, a pick-up).
# Said after anything else they are about something else: the Water Ration
# Guard of Vault 13 says "Please don't take so many supplies" to whoever walks
# past him with the vault's flasks in the bag, the thing touched last was the
# lift's door, and the only way off that level was crossed off as his.
HANDS_OFF = ("take your hands off", "hands off", "get away from", "leave that alone", "leave it alone", "don't touch", "do not touch", "stop that",
             "you will pay for that", "mess with my")
HANDS_OFF_TAKING = ("do not take", "don't take", "not yours", "thief", "stealing", "my stuff")
TAKING_DEEDS = ("search", "pick_up")


def hands_off_said(texts, deed):
    """Whether somebody told the character to leave alone what it just did
    `deed` to."""
    phrases = HANDS_OFF + (HANDS_OFF_TAKING if deed in TAKING_DEEDS else ())
    return any(phrase in str(text).lower() for text in texts for phrase in phrases)


def deaths_text(deaths, analysed, limit):
    """Where the character has died in this game, for the models. Deaths the
    game was already stopped for do not count towards the next stop: that is
    said, or the models take one more death there for the end of the game
    and stop taking any chance at all."""
    died = dict((place, steps) for place, steps in (deaths or {}).items() if steps)
    if not died:
        return None
    analysed = analysed or {}

    def told(place, steps):
        before = min(len(steps), int(analysed.get(place, 0)))
        left = len(steps) - before
        return "%d time(s) at %s%s" % (len(steps), place, " (%d of them before the game was last stopped for them: %d count%s now)" % (
            before, left, "s" if left == 1 else "") if before else "")

    return "YOU HAVE DIED IN THIS GAME: %s. Do not do again what killed you there%s." % (
        "; ".join(told(place, steps) for place, steps in sorted(died.items())),
        " (the game is stopped after %d deaths in one place; after such a stop the count for that place starts anew)" % limit if limit > 0 else "")


# The things a lock is worked with (Lock Picks, Electronic Lock Pick).
LOCK_TOOLS = (84, 77)


def watched(thing):
    """A container that is somebody's and that somebody alive can see: the
    game runs a script on it (the bridge names it), and the script calls the
    people of the place when it is touched."""
    return bool(thing.get("kind") == "container" and thing.get("script") and thing.get("watchers"))

# What people say when it is the hour that is wrong, not the visitor: a shop
# closed for the night opens again in the morning.
NOT_NOW = ("business hours", "closed", "come back", "tomorrow", "in the morning", "we open", "open at", "too late", "this hour", "sleep")

# Effects that count as getting somewhere (see Run.settle).
PROGRESS_MARKS = ("XP +", "LEVEL UP", "NEW QUEST", "QUEST DONE", "gained ", "game flag ")
# The game's own ending when the time limit is up: no death, the main menu.
GAME_OVER_WATER = "GAME OVER: VAULT 13 RAN OUT OF WATER (the time limit of the game; nobody died, the game is back at the main menu)"
# The game's ending when the main quest is done.
SPECIAL_NAMES = {"ST": "Strength", "PE": "Perception", "EN": "Endurance", "CH": "Charisma", "IN": "Intelligence", "AG": "Agility", "LK": "Luck"}
# Screens that open over the map and close again with the character where it
# stood: leaving one of them is no arrival anywhere.
SCREENS_OVER_THE_MAP = ("dialog", "barter", "inventory", "loot", "pipboy", "automap", "skilldex", "character_editor", "use_item_on", "quantity",
                        "message_box", "elevator")
PLACE_SAVE_WAITS = 12  # for so many decisions a place waits for the save that could not be made on arrival
TALK_REMEMBERED = 3  # for so many decisions after a conversation its last lines stay in the state
GAME_WON = "THE GAME IS WON: the main quest is done and the game shows its ending"
# A script ended the game: a count that ran out with the character inside, a
# line that gave the character up. Nobody was killed, and it is a lost game.
GAME_OVER_SCRIPT = "THE GAME ENDED ITSELF: A LOST GAME (the game's own signal that it is over; nobody attacked, the game is back at the main menu)"
# What the game tells once and must not be lost among the words of something
# code did meanwhile (a healing skill, a book, a save).
END_EVENTS = ("player_died", "game_over", "victory")
# What is worth a picture in the album of a game (see Run.album).
ALBUM_MARKS = ("LEVEL UP", "QUEST DONE", "NEW QUEST")


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

COLORS = {"dim": "\033[2m", "bold": "\033[1m", "cyan": "\033[36m", "green": "\033[32m", "yellow": "\033[33m", "red": "\033[31m", "magenta": "\033[35m", "end": "\033[0m"}


def place_key(map_file, level):
    """One name for a level of a map. The game calls a map X.MAP on the
    first visit and X.SAV on later ones; both are the same place."""
    return "%s/%s" % (os.path.splitext(str(map_file))[0].upper(), level)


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


def advice_of(reply):
    """(the JSON object, the advice) of a strategist's answer. A model that
    answers in plain words has its words taken as the advice. An answer cut
    off by the token limit is something else: a broken JSON object whose
    beginning is the assessment, and that is not passed on as advice."""
    data = llm.extract_json(reply.text) or {}
    if data:
        return data, str(data.get("advice") or "").strip()
    text = (reply.text or "").strip()
    broken = reply.finish == "length" or text.startswith(("{", "```"))
    return data, "" if broken else text[:600]


# The head of the lines about things in the bag that open something (see
# memory.Knowledge.key_lines and knowledge/locks.json).
KEYS_IN_BAG = ("THINGS IN YOUR BAG THAT OPEN SOMETHING - READ FROM THE GAME'S FILES (such a thing looks like any other of its kind; the game "
               "names the script it carries, and that script is what a lock asks for):")


# The head of the lines that say how the open tasks can be finished (see
# memory.Knowledge.task_lines and knowledge/tasks.json).
TASK_ENDS = ("HOW YOUR OPEN TASKS CAN END - READ FROM THE GAME'S FILES (every way the game's scripts have of setting the task done: what the game "
             "allows, not a promise that it works). A way BY WORDS asks for no fight to be won at its end - only for getting there, the lines, "
             "the rolls and what it wants shown. Weigh such a way against the odds of the fight BEFORE planning to 'gather strength':")


STANDSTILL = ("THE FIGHT STANDS STILL: nobody has struck a blow for many turns. The code that plays fights tried to call this one off and to leave the map, "
              "and neither worked: it has no move left. The turns of this fight are the pilot's until somebody is hit again (then the code fights on). "
              "Ways out: go_to towards the enemy by another way or towards a way off the map (the fight ends when the map is left), end_combat "
              "(works once no enemy wants to fight), end_turn to let the enemy come, or load_game when nothing else is left.")


class Run:
    def __init__(self, args):
        self.args = args
        with open(args.config) as stream:
            self.cfg = json.load(stream)
        # Settings of this machine only (kept out of the repository) go on top.
        local = os.path.splitext(args.config)[0] + ".local.json"
        if os.path.exists(local):
            with open(local) as stream:
                self.cfg = merge(self.cfg, json.load(stream))
        if args.language:
            self.cfg["language"] = args.language
        if args.combat:
            self.cfg["combat"]["played_by"] = args.combat
        if args.strategist_every:
            self.cfg["strategist_every"] = args.strategist_every

        key_path = os.path.join(HERE, ".verda-key")
        api_key = os.environ.get("VERDA_INFERENCE_API_KEY") or (open(key_path).read().strip() if os.path.exists(key_path) else "")
        if not api_key:
            raise SystemExit("No API key: set VERDA_INFERENCE_API_KEY or put the key in agent/.verda-key")

        # Who plays which role is kept in a small file next to the code, so
        # that it can be changed while a game is running (see switch.py).
        self.roles_path = os.path.join(HERE, "roles.json")
        chosen = dict((role, choice) for role, choice in (("strategist", args.strategist_model), ("pilot", args.pilot_model)) if choice)
        if chosen:
            import switch
            switch.write_roles(self.roles_path, chosen)
        if args.advice:
            self.cfg.setdefault("human_play", {})["advice"] = args.advice == "on"
        self.pool = llm.Pool(args.config, self.roles_path, api_key)
        llm.on_wait = self.model_waits
        self.wait_logged = None  # seconds waited when the log last said so
        self.language = self.cfg.get("language", "English")

        # The full path, also when a run is resumed by a path written from the
        # folder the program was started in: the link to the newest log is
        # made from it, and a link to a path that is not full leads nowhere.
        self.run_dir = os.path.abspath(args.resume) if args.resume else os.path.join(HERE, "runs", time.strftime("%Y%m%d-%H%M%S"))
        self.journal = memory.Journal(self.run_dir)

        knowledge_dir = os.path.join(HERE, "knowledge")
        os.makedirs(knowledge_dir, exist_ok=True)
        # Memory between games is a switch. On: what is learned (lessons, the
        # journal about creatures, maps seen, what dialog lines did) is shared
        # by all games. Off: this game keeps its own, in its run folder, and
        # starts knowing nothing from earlier ones.
        if args.memory:
            self.cfg["memory_between_runs"] = args.memory == "on"
        self.shared_memory = bool(self.cfg.get("memory_between_runs", True))
        memory_dir = knowledge_dir if self.shared_memory else os.path.join(self.run_dir, "memory")
        os.makedirs(memory_dir, exist_ok=True)
        self.world = memory.World(os.path.join(memory_dir, "world.json"))
        self.bestiary = memory.Bestiary(os.path.join(memory_dir, "bestiary.json"))
        self.dialogs = memory.DialogMemory(os.path.join(memory_dir, "dialogs_seen.json"))
        self.lessons = memory.Lessons(os.path.join(memory_dir, "lessons.json"), int((self.cfg.get("lessons") or {}).get("max", 60)),
                                      int((self.cfg.get("lessons") or {}).get("per_creature", 3)), int((self.cfg.get("lessons") or {}).get("per_run", 20)))
        # Read from the game's own files, not learned: always available.
        self.knowledge = memory.Knowledge(os.path.join(knowledge_dir, "dialogs.json"), os.path.join(knowledge_dir, "maps.json"),
                                          os.path.join(knowledge_dir, "things.json"), os.path.join(knowledge_dir, "guards.json"),
                                          os.path.join(knowledge_dir, "tasks.json"), os.path.join(knowledge_dir, "locks.json"))
        # The armour and weapons of the game from its own files, and the fights that were lost (kept like the journal about creatures).
        self.strength = strength.Strength(os.path.join(knowledge_dir, "catalog.json"), os.path.join(memory_dir, "garrisons.json"))
        self.gvar_names = load_gvar_names()
        self.fight = None          # what is known about the fight in progress
        self.fight_report_topics = None
        self.fight_report = None   # the last fight, until the strategist has seen it
        self.reply_seen = (None, 0.0)  # the line on the dialog screen and when it appeared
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
        # Getting somewhere is counted from here; a run from before this was
        # counted starts with a clean sheet.
        self.state.setdefault("progress_step", self.state["step"])
        self.state.setdefault("gain_step", self.state["step"])
        # Ground gained: a task taken or finished, a place seen for the first
        # time, a new level of the character. Counted from the start of each
        # run of the program, so a game resumed after a look into it gets its
        # full length again before it is stopped for standing still.
        self.state.setdefault("ground_step", self.state["step"])
        self.stall_from = self.state["step"]
        if args.resume:
            self.deaths_analysed()
        self.state["seen_maps"] = sorted(set(place_key(*entry.rsplit("/", 1)) for entry in self.state.get("seen_maps", []) if "/" in entry))
        self.state.setdefault("seen_lines", [])
        self.state.setdefault("areas_seen", {})   # place -> areas entered in this game
        self.state.setdefault("talked", [])       # "MAP|name" of people spoken to in this game
        self.state.setdefault("out_of_reach", [])  # "place|tile" of things no path led to
        self.state.setdefault("owned", [])         # "place|tile" of containers whose owner will not have them touched
        self.state.setdefault("traders", {})       # "town|name" -> what the trader had when last looked at
        if args.advice:
            self.state["human_advice"] = args.advice == "on"

        self.bridge = bridge_module.Bridge(args.port)
        self.saves = saves_module.Saves(self.cfg, self.state, self.bridge, lambda text: self.log(text, "green"), self.journal.record)
        # Friends and enemies made in this game; an older save loaded takes
        # back what happened after it.
        self.people = people_module.People(self.cfg, self.state, lambda text: self.log(text, "magenta"), self.journal.record)
        # The team's course: the next stop and the main task, kept between the
        # strategist's answers and changed by rules only.
        self.route = route_module.Route(self.cfg, self.state, lambda text: self.log(text, "magenta"), self.journal.record)
        self.route_refused = None  # the town a trip was refused to, until the strategist has been asked about it
        self.saves.after_load = lambda entry: (self.people.forget_after(entry["step"]), self.route.loaded(self.state["step"]), self.line_after_load(entry["step"]))
        self.milestones = []       # reasons for a save found by the last look at the game
        self.hud_state = {"enabled": False, "size": 2, "percent": 25}
        self.hud_path = os.path.join(HERE, "hud.json")
        self.thinking = None       # the role whose model is being asked right now
        self.pilot_lines = []      # what the panel says about the character's last action
        self.last_obs = None
        self.process = None
        self.prev_obs = None
        self.pending = None  # the action whose consequences are not known yet
        self.need_strategy = "start"
        self.was_fighting = False
        self.stop_reason = None
        self.night_checked = None  # the place for which the night has been looked at
        self.refused = None  # (place|name, name, hour) of somebody a conversation did not start with, until it is judged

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
            self.log("WAITING FOR MODEL %s (%.0f s so far): %s" % (model.model, waited, str(error)[:160]), "red")
            self.panel(status=self.status_text(self.words("waits") % waited))
            if waited >= 60:
                self.log("  the game stands still; the model can be switched: %s" % os.path.join(ROOT, "switch-model.sh"), "dim")
        self.check_models()
        return self.pool.get(model.role) is not model

    def ask(self, role, *args, **kwargs):
        """A question to whoever plays `role`. If that model cannot be reached
        and the role is switched while waiting, the new model gets it."""
        self.thinking = role
        self.panel(status=self.status_text())
        try:
            while True:
                try:
                    return self.pool.get(role).chat(*args, **kwargs)
                except llm.ModelChanged:
                    self.wait_logged = None
        finally:
            self.thinking = None
            self.panel(status=self.status_text())

    def check_models(self):
        """Picks up a change of models made while the game is running."""
        notes = self.pool.refresh()
        for note in notes:
            self.log("MODEL CHANGE: " + note, "magenta")
        if notes:
            self.log("  now playing: " + self.pool.describe(), "magenta")
            self.journal.record({"type": "models", "step": self.state["step"], "changes": notes, "roles": dict(self.pool.roles)})
            self.panel(**self.panel_titles())

    # ----- the panel beside the game picture

    def words(self, key):
        return (WORDS.get(self.language) or WORDS["English"])[key]

    def panel(self, **fields):
        """Changes what the panel shows. Never worth ending a game for."""
        try:
            return self.bridge.call("hud", **fields)
        except (bridge_module.BridgeError, OSError):
            return {}

    def panel_titles(self, human=False):
        adviser = "escalation" if self.state.get("advice_role") == "escalation" and self.pool.has("escalation") else "strategist"
        return {"strategist_title": "%s - %s" % (self.words(adviser), self.pool.roles.get(adviser, "?")),
                "pilot_title": "%s - %s" % (self.words("pilot"), self.words("person") if human else self.pool.roles.get("pilot", "?"))}

    def advice_text(self):
        text = self.state.get("advice") or ""
        if self.route.panel_line():
            text += "\n\n%s %s" % (self.words("route"), self.route.panel_line())
        if self.state.get("plan"):
            text += "\n\n%s\n%s" % (self.words("plan"), "\n".join("- " + line for line in self.state["plan"]))
        return text.strip()

    def status_text(self, waiting=None):
        obs = self.last_obs
        # The decision in the making, numbered as in the log.
        line = "%s %d" % (self.words("step"), self.state["step"] + 1)
        if obs and obs.get("in_game"):
            line += ", %s, HP %d/%d, %s %s" % (obs["map"].get("name") or obs["map"].get("file", "?"), obs["player"]["hp"], obs["player"]["max_hp"],
                                                  obs["time"]["date"], render.clock(obs["time"]["hour"]))
        second = waiting or (self.words("thinks").get(self.thinking) if self.thinking else self.words("keys"))
        return line + "\n" + second

    def pilot_show(self, lines=None, more=None):
        """The character's part of the panel: a fresh set of lines, or one more."""
        if lines is not None:
            self.pilot_lines = [line for line in lines if line]
        if more:
            self.pilot_lines.append(more)
        self.panel(pilot="\n".join(self.pilot_lines)[:1500])

    def hud_start(self):
        """Opens the panel the way it was left: switched on or off and with
        the letter size chosen in the game window last time."""
        settings = self.cfg.get("hud") or {}
        chosen = {}
        try:
            with open(self.hud_path) as stream:
                chosen = json.load(stream)
        except (OSError, ValueError):
            pass
        if self.args.hud:
            chosen["enabled"] = self.args.hud == "on"
        self.hud_state = {"enabled": bool(chosen.get("enabled", settings.get("enabled", True))),
                          "size": int(chosen.get("size", settings.get("font_size", 2))),
                          "percent": int(settings.get("width_percent", 30))}
        answer = self.panel(enabled=self.hud_state["enabled"], size=self.hud_state["size"], percent=self.hud_state["percent"],
                            strategist=self.advice_text(), pilot="", status=self.status_text(), **self.panel_titles())
        if self.hud_state["enabled"]:
            self.log("Panel beside the game picture: on (%s px, letter size %d). In the game window: F8 switches it on and off, F11 or the buttons [-] [+] change the letter size." % (
                answer.get("width", "?"), self.hud_state["size"]), "dim")
        else:
            self.log("Panel beside the game picture: off (F8 in the game window, or: %s hud on)" % os.path.join(ROOT, "control.sh"), "dim")

    def hud_changed(self, event):
        """The person changed the panel in the game window: remember it."""
        fresh = {"enabled": bool(event.get("enabled")), "size": int(event.get("size", self.hud_state["size"])), "percent": self.hud_state["percent"]}
        if fresh == self.hud_state:
            return
        self.hud_state = fresh
        try:
            with open(self.hud_path, "w") as stream:
                json.dump({"enabled": fresh["enabled"], "size": fresh["size"]}, stream)
                stream.write("\n")
        except OSError:
            pass
        self.log("PANEL: %s, letter size %d" % ("on" if fresh["enabled"] else "off", fresh["size"]), "dim")

    # ----- output

    def log(self, text, color=None):
        self.journal.say(text)
        if color and sys.stdout.isatty():
            text = COLORS[color] + text + COLORS["end"]
        print(text, flush=True)

    def cost_line(self):
        parts = []
        order = {"strategist": 0, "pilot": 1, "escalation": 2}
        for key, usage in sorted(self.pool.usage().items(), key=lambda pair: (order.get(pair[0].split("/")[0], 3), pair[0])):
            parts.append("%s %s: %d calls, %dk+%dk tok, $%.3f" % (key.split("/")[0], usage["model"], usage["calls"], usage["tokens_in"] // 1000, usage["tokens_out"] // 1000, usage["usd"]))
        return " | ".join(parts) or "no calls"

    def save_state(self):
        self.state["usage"] = self.pool.usage()
        tmp = self.state_path + ".tmp"
        with open(tmp, "w") as stream:
            json.dump(self.state, stream, indent=1, ensure_ascii=False)
        os.replace(tmp, self.state_path)
        self.world.save()
        self.bestiary.save()
        self.dialogs.save()
        self.lessons.save()

    # ----- game

    def start_game(self):
        if not self.args.attach:
            self.process = bridge_module.launch_game(ROOT, self.args.port, os.path.join(self.run_dir, "game.log"))
        self.log("LIVE LOG (full path): %s" % self.live_log, "bold")
        if self.latest_link:
            self.log("Fixed path to the newest log: %s" % self.latest_link, "bold")
        self.bridge.connect(90)
        self.log("Connected to the game (port %d). Run folder: %s" % (self.args.port, self.run_dir), "dim")
        self.log("MODELS: " + self.pool.describe(), "bold")
        self.log("MEMORY BETWEEN GAMES: %s (%d lessons, %d known creatures)" % (
            "on" if self.shared_memory else "off - this game learns from scratch", len(self.lessons.items), len(self.bestiary.data)), "bold")
        self.log("Changing a model during the game: %s  (e.g. strategist deepseek)" % os.path.join(ROOT, "switch-model.sh"), "dim")
        self.log("Taking the game over yourself: the F9 key in the game window (F9 again gives the game back to the models)", "dim")
        self.log("LANGUAGE (the models' texts and the panel in the game window): %s" % self.language, "dim")
        self.hud_start()
        perks = (self.cfg.get("perk_plan") or [])
        if perks:
            self.bridge.call("perk_plan", names=",".join(perks))
        # The variables of the game that things of a map go by (a force field
        # that stands while its base's alarm does): told by value from now on.
        watched = self.knowledge.watched_flags()
        if watched:
            self.bridge.call("watch_gvars", index=",".join(str(number) for number in watched))
        # The things whose script answers a skill or an item are listed
        # whatever they are made from (the post of a force field's emitter is
        # no thing a hand can use, and the game's own list left it out).
        answering = self.knowledge.answering_scripts()
        if answering:
            self.bridge.call("watch_scripts", names=",".join(answering))
        open_game = bool(self.args.attach and self.bridge.observe(map=False).get("in_game"))
        if self.args.attach:
            # A game that was open before this player joined has a past: the
            # game keeps its last few hundred messages and events and hands
            # them all to whoever asks first. They are not this player's
            # doing. (A death of the morning, long counted, was counted a
            # second time on joining in the afternoon, and every blow of the
            # day went into the book of creatures twice.)
            past = self.bridge.drain()
            if past["messages"] or past["events"]:
                self.log("The game's past is set aside: %d messages and %d events from before this player joined." % (
                    len(past["messages"]), len(past["events"])), "dim")
        if self.args.resume and self.saves.newest():
            if open_game:
                # The game that is open stands further than any save: a person
                # has played it, or the models did until they were stopped.
                # (Loading here threw away whatever the person had played.)
                self.log("The open game is taken as it stands: no save is loaded.", "dim")
            else:
                ok, text = self.saves.load(0)
                self.log("Loading the save of the previous run: %s" % ("ok" if ok else text), "dim")

    def observe(self):
        obs = self.bridge.observe()
        if not obs.get("ok"):
            raise bridge_module.BridgeError(obs.get("error", "observe failed"))
        return obs

    # ----- prompts

    def history_text(self, length=None, reasons=False):
        lines = []
        for entry in self.state["history"][-int(length or self.cfg.get("history_length", 10)):]:
            text = "step %d [%s] %s -> %s" % (entry["step"], entry["mode"], entry["action"], entry["result"])
            choice = entry.get("dialog_choice")
            if choice and len(choice) == 2 and isinstance(choice[1], dict) and choice[1].get("text"):
                # The same number is another line at every turn of a talk: the words tell them apart.
                text = "step %d [%s] %s \"%s\" -> %s" % (entry["step"], entry["mode"], entry["action"], choice[1]["text"].lstrip("* ").strip()[:110],
                                                        "the conversation ended" if entry.get("answered") == "(conversation ended)" else
                                                        "they answered: \"%s\"" % entry["answered"][:110] if entry.get("answered") else entry["result"])
            if reasons and entry.get("why"):
                text += " | the pilot's reason: " + entry["why"]
            if entry.get("effects"):
                text += " | effects: " + "; ".join(entry["effects"][:8])
            lines.append(text)
        return lines

    @staticmethod
    def place_name(obs):
        """A short name of where the character is: the districts of a town
        share the town's name, so the map's own name goes with it."""
        game_map = obs.get("map") or {}
        if not game_map:
            return obs.get("mode", "?")
        base = os.path.splitext(str(game_map.get("file", "")))[0].upper()
        name = game_map.get("name") or base
        return "%s (%s)" % (name, base) if base and base.lower() != name.lower() else name

    def digest(self, length=60):
        """The last actions boiled down, so that going round in circles shows:
        where the character has been, what it did how often, what it got."""
        entries = [entry for entry in self.state["history"][-length:] if not entry["action"].startswith("(")]
        if len(entries) < 12:
            return None
        trail = []
        for entry in entries:
            place = entry.get("place")
            if place and (not trail or trail[-1][0] != place):
                trail.append([place, 0])
            if trail:
                trail[-1][1] += 1
        done = {}
        for entry in entries:
            name = entry["action"].split("(", 1)[0]
            tally = done.setdefault(name, [0, 0])
            tally[0] += 1
            tally[1] += 0 if entry.get("ok", True) else 1
        gains = [effect for entry in entries for effect in entry.get("effects") or []
                 if effect.startswith(("XP +", "LEVEL UP", "NEW QUEST", "QUEST DONE", "caps ", "gained "))]
        same = {}
        for entry in entries:
            # Answers in a conversation and closing a screen look alike
            # without being the same thing twice.
            if entry["action"].split("(", 1)[0] not in ("say", "stop_trading", "barter", "close_screen", "press_key", "confirm", "cancel"):
                same[entry["action"]] = same.get(entry["action"], 0) + 1
        repeated = sorted(((count, action) for action, count in same.items() if count >= 3), reverse=True)[:5]
        lines = ["THE LAST %d ACTIONS IN SHORT (decisions %d to %d):" % (len(entries), entries[0]["step"], entries[-1]["step"])]
        if trail:
            lines.append("  where: " + " -> ".join("%s (%d)" % (place, count) for place, count in trail[-14:]))
        lines.append("  what: " + ", ".join("%s x%d%s" % (name, tally[0], " (%d failed)" % tally[1] if tally[1] else "")
                                            for name, tally in sorted(done.items(), key=lambda pair: -pair[1][0])))
        if repeated:
            lines.append("  the very same action several times: " + "; ".join("%s x%d" % (action[:60], count) for count, action in repeated))
        lines.append("  what it brought: " + ("; ".join(gains[-10:]) if gains else "NOTHING - no experience, no quest, no caps, no item"))
        return "\n".join(lines)

    def strength_over(self, obs, died):
        """A fight that was lost is kept with its opponents, to be weighed
        again as the party grows (see strength.py)."""
        kept = self.strength.fight_over(obs, died=died, fled_on_odds=bool(combat._fight.get("fled_on_odds")))
        if kept:
            self.log("STRENGTH: " + kept, "yellow")
            self.journal.record({"type": "strength", "step": self.state["step"], "kept": kept})

    def pilot_fights(self):
        """Whether the turns of a fight are the pilot's: by configuration, or
        because the fight stands still and the code has no move left in it."""
        return self.cfg["combat"]["played_by"] == "model" or combat.stalled()

    def open_quests(self, obs):
        """The tasks of the Pip-Boy as the game last listed them (the list
        comes with the map screen; in a conversation the last one stands)."""
        if obs.get("quests") is not None:
            self.quests_seen = obs["quests"]
        return getattr(self, "quests_seen", None) or (self.state.get("review") or {}).get("quests_list") or []

    def lock_line(self, obs, thing):
        """What the game's files say of a thing on its line of the page:
        what it works or is worked by, where it leads or what its lock
        opens to or what its script answers to, and what working it can
        cost by its own script."""
        main = (self.knowledge.way_note(obs, thing) or self.knowledge.lock_note(obs, thing, obs.get("player"))
                or (None if self.knowledge.thing_note(thing.get("script"), obs.get("player"))
                    else self.knowledge.answer_note(obs, thing, obs.get("player"))))
        works = self.knowledge.works_note(obs, thing)
        if works and main is None:
            # (A bookcase that works a wall is a container to the game: what
            # its script answers to is told all the same.)
            main = self.knowledge.answer_note(obs, thing, obs.get("player"), always=True)
        notes = [note for note in (works, main, self.knowledge.hold_note(obs, thing)) if note]
        if notes or thing.get("locked"):
            notes += [note for note in (self.knowledge.risk_note(thing),) if note]
        return " | ".join(notes) or None

    def context_text(self, obs, for_pilot, history=None):
        opts = {"ascii_map": not self.args.no_ascii_map, "combat_detail": self.pilot_fights(), "seen_maps": self.state.get("seen_maps"),
                "thing_note": lambda thing: self.knowledge.thing_note(thing.get("script"), obs.get("player")),
                "critter_note": lambda critter: " | ".join(note for note in (self.knowledge.taker_note(critter.get("script"), obs.get("player")),
                                                                             self.knowledge.guard_note(obs, critter),
                                                                             self.knowledge.carry_note(critter.get("script"), obs.get("player"))) if note) or None,
                "ground_note": lambda thing: self.knowledge.ground_note(obs, thing),
                "lock_note": lambda thing: self.lock_line(obs, thing),
                "wear_lines": self.knowledge.wear_lines(obs),
                "hold_lines": self.knowledge.hold_lines(obs),
                "atlas": self.knowledge}
        if obs.get("dialog"):
            self.dialogs.annotate(obs["dialog"], self.knowledge, obs.get("player"), self.open_quests(obs))
        parts = [render.render(obs, self.world, opts)]
        if combat.stalled() and obs.get("in_game") and obs["combat"].get("active"):
            parts.append(STANDSTILL)

        who = self.people.text(obs)
        if who:
            parts.append(who)
        road = marches.text(self.state, self.cfg)
        if road:
            parts.append(road)
        left = spare.text(self.state, self.cfg, obs)
        if left:
            parts.append(left)
        # Counted for both (the walk to a stronghold is weighed by it), shown to the one who plans.
        strong = self.strength.text(obs, self.state, self.cfg, self.state.get("route"))
        if strong and not for_pilot:
            parts.append(strong)
        looked = review.text(self.state, self.cfg)
        if looked and not for_pilot:
            parts.append(looked)
        # How the open tasks can end, by the game's files: for the one who plans.
        ends = self.knowledge.task_lines(self.open_quests(obs), obs.get("player")) if not for_pilot else None
        if ends:
            parts.append(TASK_ENDS + "\n" + "\n".join(ends))
        # The things in the bag that open something: for both.
        keys = self.knowledge.key_lines(obs, obs.get("player"))
        if keys:
            parts.append(KEYS_IN_BAG + "\n" + "\n".join(keys))

        names = [critter["name"] for critter in obs.get("critters", []) if not critter.get("dead")]
        known = self.bestiary.render(names)
        if known:
            parts.append("JOURNAL - WHAT YOU LEARNED ABOUT THESE CREATURES:\n" + "\n".join("  " + line for line in known))

        topics = list(names)
        if obs.get("in_game"):
            topics += [obs["map"].get("town", ""), obs["map"].get("name", "")]
        learned = self.lessons.relevant(topics, int((self.cfg.get("lessons") or {}).get("shown", 12)))
        if learned:
            parts.append("LESSONS FROM EARLIER FIGHTS AND GAMES (your own conclusions; act on them):\n" + "\n".join("  - " + line for line in learned))
        if self.fight_report and not for_pilot:
            parts.append(self.fight_report)

        if obs.get("in_game") and obs["mode"] in ("map", "worldmap", "townmap"):
            maps = self.world.render(obs["map"]["file"] if "map" in obs else None)
            if maps:
                parts.append("MAPS YOU HAVE VISITED:\n" + "\n".join("  " + line for line in maps))
            atlas = self.knowledge.atlas(obs["map"].get("town") if "map" in obs else None, obs["mode"] != "map")
            if atlas:
                parts.append("ATLAS (all maps of the game and how they connect):\n" + "\n".join("  " + line for line in atlas))

        if obs["mode"] == "dialog" and self.state["talk"]:
            parts.append("THIS CONVERSATION SO FAR:\n" + "\n".join("  " + line for line in self.state["talk"][-8:]))
        ended = self.state.get("talk_ended")
        if ended and obs["mode"] != "dialog" and self.state["step"] - ended["step"] <= TALK_REMEMBERED:
            parts.append("THE CONVERSATION THAT JUST ENDED (%d decision(s) ago) - how it went, the last line last:\n%s\n"
                         "  Read its last line before anything else: when it was a threat or said in anger, expect an attack within moments and get out "
                         "of that person's sight first." % (self.state["step"] - ended["step"], "\n".join("  " + line for line in ended["lines"])))

        last = self.state["history"][-1] if self.state["history"] else None
        if last:
            text = "LAST ACTION: %s -> %s" % (last["action"], last["result"])
            if last.get("effects"):
                text += "\nITS EFFECTS: " + "; ".join(last["effects"])
            parts.append(text)

        if not for_pilot:
            said = self.state.get("advice_log") or []
            if said:
                parts.append("YOUR OWN EARLIER ADVICE (oldest first; you have no other memory of it):\n" + "\n".join(
                    "  at decision %d%s [%s]: %s" % (entry["step"], " (the stronger model)" if entry.get("role") == "escalation" else "", entry["why"], entry["advice"])
                    for entry in said[-6:]))
            short = self.digest()
            if short:
                parts.append(short)

        history = self.history_text(history, reasons=not for_pilot)
        if len(history) > 1:
            parts.append("RECENT ACTIONS (oldest first):\n" + "\n".join("  " + line for line in history[:-1]))

        course = self.route.text(obs, self.state["step"], for_pilot=for_pilot)
        if course:
            parts.append(course)
        if self.state["plan"]:
            parts.append("CURRENT PLAN:\n" + "\n".join("  - " + line for line in self.state["plan"]))
        if self.state["notes"]:
            parts.append("NOTES:\n" + "\n".join("  - " + line for line in self.state["notes"]))

        if (self.cfg.get("easy_fights") or {}).get("enabled", True):
            easy = combat.easy_fights(obs, self.cfg["combat"])
            if easy:
                parts.append("EASY FIGHTS HERE (the safety check sees next to no risk: free experience, take them with request_fight):\n" + "\n".join(
                    "  #%d %s%s, %d hexes %s: win %d%%, death %d%%, %d XP" % (
                        fight["id"], fight["name"], " and %d more nearby (%s)" % (fight["count"] - 1, ", ".join(fight["names"])) if fight["count"] > 1 else "",
                        fight["dist"], fight["dir"], round(fight["win"] * 100), round(fight["death"] * 100), fight["xp"]) for fight in easy))

        takings = self.loot_list(obs)
        if takings:
            parts.append(takings)
        traders = self.traders_seen(obs)
        if traders:
            parts.append(traders)

        checklist = self.town_checklist(obs)
        if checklist:
            parts.append(checklist)
        problems = combat.road_problems(obs, self.cfg) if obs["mode"] in ("map", "worldmap", "townmap") else []
        if problems:
            parts.append("NOT FIT FOR THE ROAD: %s. Fights on the road come uninvited; fix this in town first (sell loot, buy, rest). If no trader here "
                         "has what is missing (TRADERS SEEN), do not circle looking for it: do what else the town offers, then go on carefully." % "; ".join(problems))

        died = deaths_text(self.state.get("deaths"), self.state.get("deaths_analysed"), int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3)))
        if died:
            parts.append(died)

        ended = self.state.get("game_overs") or []
        if ended:
            limit = int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3))
            parts.append("THE GAME HAS ENDED %d TIME(S) BECAUSE VAULT 13 RAN OUT OF WATER (the time limit; last at decision %d). A save loaded after that "
                         "has no more time on it than when it was made: before any trip or rest, compare TRAVEL TIME with VAULT 13 WATER%s." % (
                             len(ended), ended[-1], " (the game is stopped after %d such endings)" % limit if limit > 0 else ""))

        saved = self.saves.describe()
        if saved:
            parts.append("SAVED GAMES (made by code at sensible moments): " + saved)

        rescue = self.state.get("escalation")
        if rescue and rescue.get("advice") != self.state["advice"]:
            parts.append("A STRONGER MODEL WAS CONSULTED %d action(s) ago %s. ITS ADVICE (carry it through; do not go back to what was failing):\n  %s" % (
                self.state["step"] - rescue["step"], rescue.get("about") or "because the team was stuck", rescue["advice"]))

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

    def note_trader(self, obs):
        barter = obs["barter"]
        goods = [item for item in barter.get("goods", []) if item.get("pid") != 41]
        town = obs["map"].get("town") or obs["map"].get("name") or "?"
        entry = {"step": self.state["step"], "day": obs["time"].get("date", ""), "town": town, "map": obs["map"].get("name") or obs["map"]["file"],
                 "name": barter.get("merchant", "?"), "caps": sum(item.get("qty", 0) for item in barter.get("goods", []) if item.get("pid") == 41),
                 "goods": ["%s x%d (%d)" % (item["name"], item.get("qty", 1), item.get("price", 0)) for item in goods[:24]],
                 "kinds": sorted(set(item.get("type", "?") for item in goods))}
        self.state["traders"]["%s|%s" % (town, entry["name"])] = entry
        if len(self.state["traders"]) > 40:
            oldest = min(self.state["traders"], key=lambda key: self.state["traders"][key]["step"])
            del self.state["traders"][oldest]

    def traders_seen(self, obs):
        """What the traders met in this game had, the ones of this town first."""
        traders = self.state.get("traders") or {}
        if not traders or not obs.get("in_game"):
            return None
        town = obs["map"].get("town") or obs["map"].get("name") or "?"
        lines = []
        for entry in sorted(traders.values(), key=lambda entry: (entry["town"] != town, -entry["step"]))[:8]:
            lacking = [word for word, kind in (("ammunition", "ammo"), ("weapons", "weapon"), ("armor", "armor"), ("medicine", "drug")) if kind not in entry["kinds"]]
            lines.append("  %s (%s, %s; seen %d action(s) ago, %s): %d caps; %s%s" % (
                entry["name"], entry["town"], entry["map"], self.state["step"] - entry["step"], entry["day"], entry["caps"],
                ", ".join(entry["goods"][:14]) or "nothing for sale",
                ". HAS NO " + ", NO ".join(lacking) if lacking else ""))
        return "TRADERS SEEN (name, where, when; their caps; goods with prices - looking again changes nothing):\n" + "\n".join(lines)

    def loot_list(self, obs):
        """What this map still holds for the taking: containers with something
        inside, things on the ground, bodies not searched."""
        if not obs.get("in_game") or obs["mode"] != "map" or not (self.cfg.get("loot_list") or {}).get("enabled", True):
            return None
        if self.people.enemies_here(obs):
            return None  # nothing is worth staying for on a map whose people attack on sight
        place = place_key(obs["map"]["file"], obs["map"].get("level", 0))
        gone = self.state["out_of_reach"] + self.state["owned"]
        lived_in = tools.settlement(obs)
        open_ways = tools.reachable_areas(obs)
        any_ways = tools.reachable_areas(obs, through_locked=True)
        found = []
        for obj in obs.get("objects", []):
            if "%s|%s" % (place, obj.get("tile")) in gone:
                continue
            if self.knowledge.watcher(obs, obj.get("tile")) is not None or self.knowledge.listener(obs, obj) is not None:
                continue  # on ground somebody's script watches, or it rings for its owner: not for the taking
            area = obj.get("area")
            if area and any_ways is not None and area not in any_ways:
                continue  # walled in: no door leads there
            if area and open_ways is not None and area not in open_ways and lived_in:
                continue  # behind somebody's locked door
            where = "%d hexes %s" % (obj["dist"], obj.get("dir", "?"))
            if area and open_ways is not None and area not in open_ways:
                where += ", behind a locked door"
            if obj.get("kind") == "container" and obj.get("items"):
                if obj.get("locked") and lived_in:
                    continue  # somebody's lock
                if watched(obj):
                    continue  # somebody's, and they are looking
                if obj.get("locked"):
                    found.append((obj["dist"], "#%d %s, LOCKED, %d item(s) inside: use_skill lockpick, then search (%s)" % (obj["id"], obj["name"], obj["items"], where)))
                else:
                    found.append((obj["dist"], "#%d %s, %d item(s) inside: search (%s)" % (obj["id"], obj["name"], obj["items"], where)))
            elif obj.get("kind") == "item":
                player = obs["player"]
                free = player.get("carry_max", 10 ** 6) - player.get("carry_weight", 0)
                if obj.get("weight", 0) > free:
                    continue  # furniture, or more than the bag can take now
                found.append((obj["dist"], "#%d %s on the ground: pick_up (%s)" % (obj["id"], obj["name"], where)))
        for critter in obs.get("critters", []):
            if critter.get("dead") and critter.get("items") and "%s|%s" % (place, critter.get("tile")) not in gone:
                found.append((critter["dist"], "#%d body of %s, %d item(s): search (%d hexes %s)" % (critter["id"], critter["name"], critter["items"], critter["dist"], critter.get("dir", "?"))))
        if not found:
            return None
        player = obs["player"]
        weight, most = player.get("carry_weight", 0), player.get("carry_max", 0)
        if most and weight >= most * 0.93:
            # A full bag takes nothing more: say so instead of offering loot.
            heavy = sorted((item for item in player.get("inventory", []) if not item.get("equipped")),
                           key=lambda item: -item.get("weight", 0) * item.get("qty", 1))[:5]
            rooms = ["%s %d lbs" % (critter["name"], spare.room(critter)) for critter in obs.get("critters", [])
                     if critter.get("party_member") and not critter.get("dead") and spare.room(critter)]
            return ("YOU CARRY ALL YOU CAN (%d of %d lbs): nothing more can be picked up or taken from a container until the load is lighter. "
                    "In this order: hand things to a companion they make stronger or who has room (give_item%s); sell what is not needed to a trader; "
                    "leave the rest of this map's loot for later; drop_item only as the last resort (the place is written down). "
                    "Heaviest in the bag: %s." % (weight, most, " - room: " + ", ".join(rooms) if rooms else "",
                                                 ", ".join("%dx %s (%d lbs)" % (item.get("qty", 1), item["name"], item.get("weight", 0) * item.get("qty", 1)) for item in heavy)))
        found.sort()
        limit = int((self.cfg.get("loot_list") or {}).get("shown", 12))
        lines = ["  " + text for _dist, text in found[:limit]]
        if len(found) > limit:
            lines.append("  ... and %d more further away" % (len(found) - limit))
        player = obs["player"]
        return ("THINGS TO TAKE HERE (nobody's: take them all before leaving this map; you carry %s of %s lbs; one that no path leads to twice, or that has an owner, is dropped from this list):\n%s"
                % (player.get("carry_weight", "?"), player.get("carry_max", "?"), "\n".join(lines)))

    def town_checklist(self, obs):
        """What is left to do and see in the town the character is in."""
        if not obs.get("in_game") or obs["mode"] != "map" or not (self.cfg.get("town_checklist") or {}).get("enabled", True):
            return None
        if self.people.enemies_here(obs):
            return None
        game_map = obs["map"]
        town = game_map.get("town")
        if not town:
            return self.road_people(obs)
        lines = []

        quests = [quest for quest in obs.get("quests") or [] if not quest.get("completed")]
        here = [quest for quest in quests if str(quest.get("location", "")).lower() in town.lower() or town.lower() in str(quest.get("location", "")).lower()]
        if here:
            lines.append("open quests here: " + "; ".join(quest["text"] for quest in here[:8]))
        elsewhere = [quest for quest in quests if quest not in here]
        if elsewhere:
            lines.append("open quests elsewhere: " + "; ".join("[%s] %s" % (quest["location"], quest["text"]) for quest in elsewhere[:6]))
        if not quests:
            lines.append("open quests: none taken yet - ask the people here for work")

        unseen = []
        for entry in sorted(self.knowledge.maps.values(), key=lambda entry: entry.get("file", "")):
            if entry.get("town") != town:
                continue
            for level in entry.get("levels", []):
                if place_key(entry["file"], level["level"]) not in self.state["seen_maps"]:
                    inside = []
                    if level.get("people"):
                        inside.append("people: " + ", ".join(sorted(level["people"])[:5]))
                    if level.get("creatures"):
                        inside.append("creatures: " + ", ".join("%s x%d" % pair for pair in sorted(level["creatures"].items())[:4]))
                    unseen.append("%s \"%s\" level %d%s" % (entry["file"], entry.get("name", ""), level["level"], " (%s)" % "; ".join(inside) if inside else ""))
        if unseen:
            lines.append("parts of this town not visited yet: " + "; ".join(unseen[:8]) + " (skip what lies behind a door that will not open, and what is too dangerous at your level)")

        place = place_key(game_map["file"], game_map.get("level", 0))
        entered = self.state["areas_seen"].get(place, [])
        rooms = []
        for area in obs.get("areas", []):
            alias = self.world.alias(game_map["file"], game_map.get("level", 0), area["id"])
            if alias not in entered and area.get("size", 0) >= 12:
                rooms.append(alias)
        if rooms:
            lines.append("areas of this map not entered yet: %s (one that go_to finds no way into is left for now)" % ", ".join(sorted(rooms)[:12]))

        base = place.split("/")[0]
        strangers = sorted(set(critter["name"] for critter in obs.get("critters", [])
                               if critter.get("can_talk") and not critter.get("dead") and not critter.get("party_member") and not critter.get("hostile")
                               and "%s|%s" % (base, critter["name"]) not in self.state["talked"]))
        if strangers:
            lines.append("people here not spoken to yet: " + ", ".join(strangers[:14]))
        late = [note for key, note in sorted((self.state.get("after_hours") or {}).items()) if key.split("|")[0] == base and key not in self.state["talked"]]
        if late:
            lines.append("came at the wrong hour, try again by day (07:00-19:00): " + ", ".join("%s (would not talk at %s)" % (note["name"], note["hour"]) for note in late[:8]))

        if not lines:
            return None
        return "TOWN CHECKLIST - %s (finish what is possible here before moving on):\n%s" % (town, "\n".join("  " + line for line in lines))

    def road_people(self, obs):
        """People met outside the towns who do not attack: a travelling
        merchant with guards, a caravan, a patrol. No town checklist covers
        them, and a model in a hurry walks past: they are listed until each
        has been spoken to (or has refused) once at this meeting."""
        road = self.state.get("road_talked") or {}
        done = road.get("names") or []
        met = [critter for critter in obs.get("critters", [])
               if critter.get("can_talk") and not critter.get("dead") and not critter.get("party_member") and not critter.get("hostile")
               and critter["name"] not in done]
        if not met:
            return None
        traders = set(critter["name"] for critter in met if critter.get("trades"))
        strangers = sorted(set(critter["name"] for critter in met))
        return ("PEOPLE MET ON THE ROAD, not spoken to yet: %s. They do not attack. Talk to each kind once before leaving this map: they may "
                "have news, work or company for the road%s. One who will not talk costs one try." % (
                    ", ".join("%s (TRADES)" % name if name in traders else name for name in strangers[:10]),
                    "; with one who TRADES, open the trade from the conversation (sell what you do not need, buy ammunition and stimpaks: "
                    "the next shop may be days away)" if traders else ""))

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

    def ask_strategist(self, obs, reason, for_human=False, role="strategist"):
        """Advice from the strategist, or (role "escalation") from the stronger
        model that is called in when the game is stuck. Returns True when
        there is new advice."""
        self.check_models()
        name = "ESCALATION" if role == "escalation" else "STRATEGIST"
        system = STRATEGIST_SYSTEM.replace("LANGUAGE", self.language)
        user = (self.context_text(obs, for_pilot=False, history=25 if role == "escalation" else None) + "\n\nWhy you are asked now: " + reason
                + "\n\nAnswer with the JSON object only; write its texts in %s." % self.language)
        # The game can do without the stronger model: when it cannot be
        # reached, the wait for it has an end and the usual strategist goes on.
        limits = {"patience": float((self.cfg.get("stuck") or {}).get("patience_seconds", 300))} if role == "escalation" else {}
        reply = self.ask(role, system, user, json_mode=True, images=self.frame("strategist"), **limits)
        model = self.pool.get(role).model
        data, advice = advice_of(reply)
        if not advice:
            # Thinking can eat the whole answer budget and leave nothing, or
            # an answer cut off in the middle. Ask once more, briefly; failing
            # that, the previous advice stands.
            self.log("%s (%s, %.1fs): no usable answer (finish: %s, %d tokens) - asking again" % (
                name, model, reply.seconds, reply.finish, reply.tokens_out), "cyan")
            reply = self.ask(role, system, user + "\nBe brief: decide quickly and keep every text short.", json_mode=True, **limits)
            data, advice = advice_of(reply)
        if not advice:
            self.log("%s: no answer again - the previous advice stands" % name, "cyan")
            self.journal.record({"type": "strategist", "step": self.state["step"], "role": role, "model": model, "reason": reason, "failed": True, "advice": self.state["advice"],
                                 "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "seconds": round(reply.seconds, 2)})
            return False
        if isinstance(data.get("plan"), list):
            self.state["plan"] = [str(line)[:200] for line in data["plan"][:6]]
        if isinstance(data.get("notes"), list):
            self.state["notes"] = [str(line)[:240] for line in data["notes"][:12]]
        self.last_assessment = str(data.get("assessment") or "")
        self.fight_report = None
        self.state["advice"] = advice
        self.state["advice_step"] = self.state["step"]
        self.state["advice_role"] = role
        verdict = self.route.propose(data.get("route"), obs, self.state["step"], role=role, refused_town=self.route_refused,
                                     free="a person is at the controls" if for_human else None)
        self.route_refused = None
        self.state["advice_log"] = (self.state.get("advice_log") or [])[-7:] + [
            {"step": self.state["step"], "role": role, "why": reason[:70], "advice": advice[:400]}]
        self.panel(strategist=self.advice_text(), **self.panel_titles(human=for_human))

        if for_human:
            self.log("STRATEGIST FOR THE PERSON (%s, %.1fs)" % (model, reply.seconds), "cyan")
        elif role == "escalation":
            self.log("ESCALATION - STRONGER MODEL (%s, %.1fs)" % (model, reply.seconds), "magenta")
        else:
            self.log("STRATEGIST (%s, %.1fs) [%s]" % (model, reply.seconds, reason), "cyan")
        if data.get("assessment"):
            self.log("  assessment: " + str(data["assessment"]))
        self.log("  advice: " + advice)
        course = self.state.get("route") or {}
        if course.get("to"):
            # (What code made of a change asked for is said by the route itself, in lines of its own.)
            self.log("  route: next stop %s%s" % (course["to"], ", main task at %s" % course["task_at"] if course.get("task_at") else ""), "dim")
        for line in self.state["plan"]:
            self.log("  plan: - " + line, "dim")
        self.learn(data.get("lessons"), obs)
        self.journal.record({"type": "strategist", "step": self.state["step"], "role": role, "model": model, "reason": reason, "assessment": data.get("assessment"), "advice": advice,
                             "plan": self.state["plan"], "notes": self.state["notes"], "tokens_in": reply.tokens_in, "tokens_out": reply.tokens_out, "seconds": round(reply.seconds, 2),
                             "route_said": data.get("route") if isinstance(data.get("route"), dict) else None, "route_verdict": verdict.status,
                             "route": dict((key, course.get(key)) for key in ("task", "task_at", "to", "for", "then")) if course else None})
        # With the panel shut the advice goes to the game's message window.
        if obs.get("in_game") and advice and not self.hud_state["enabled"]:
            self.bridge.call("note", text=ascii_only(self.words("note_strategist") + advice)[:200])
        if verdict.status == "second_opinion":
            self.second_opinion(obs)
        return True

    def second_opinion(self, obs):
        """The strategist wants to leave the town of the main task with the
        task undone. Before the days are spent, the stronger model is asked
        whether it can still be done here; its word about the route is
        taken as it comes. Without such a model, or without an answer, the
        strategist's own word is taken."""
        course = self.state["route"]
        wish = course.get("proposal") or {}
        here = self.route.town_of(obs) or course["to"]
        answered = False
        if self.pool.has("escalation") and self.args.strategist != "off":
            stay = (self.state.get("stops") or [{}])[-1]
            back = self.route.hours(obs, None, wish.get("to"))
            cost = "" if not back else " The walk there and back alone is %.1f days%s." % (
                2 * back / 24.0, "" if self.route.water(obs) is None else ", and Vault 13 has water for %.1f" % (self.route.water(obs) / 24.0))
            reason = ("THE STRATEGIST WANTS TO LEAVE %s, THE TOWN OF THE MAIN TASK (%s), WITH THE TASK UNDONE, and go to %s (for: %s). Its reason: \"%s\". "
                      "The team has spent %d decisions here.%s You are a stronger model asked for a second opinion before those days are spent. "
                      "Look at what was really tried here (THE LAST ACTIONS IN SHORT, RECENT ACTIONS, MAPS YOU HAVE VISITED, ATLAS, PEOPLE) and at what was not: "
                      "another way in on foot through a neighbouring map, another floor or exit, a person not spoken to, a quest that opens the way, going round "
                      "a danger instead of through it. If the task can still be tried here, keep \"to\": \"%s\" in \"route\" and say in the advice exactly what "
                      "to try next. If leaving is right, say so in \"route\", and in \"for\" name exactly what must be got before coming back (a level, an item, "
                      "a companion, so many stimpaks) and where it is got." % (
                          here.upper(), course.get("task") or "?", wish.get("to") or "?", wish.get("for") or "?", wish.get("why") or "",
                          max(1, stay.get("step_out", 0) - stay.get("step_in", 0) + 1), cost, here))
            self.log("ROUTE: the strategist wants to leave %s, the town of the main task, for %s - asking the stronger model first (%s)" % (
                here, wish.get("to"), self.pool.roles.get("escalation")), "magenta")
            self.state["escalated_step"] = self.state["step"]
            try:
                answered = self.ask_strategist(obs, reason, role="escalation")
            except llm.ModelError as exc:
                self.log("ROUTE: no second opinion (%s) - the strategist's word is taken" % str(exc)[:160], "red")
            if answered:
                self.state["escalation"] = {"step": self.state["step"], "advice": self.state["advice"], "model": self.pool.get("escalation").model,
                                            "about": "about leaving %s with the main task undone" % here}
                self.journal.record({"type": "escalation", "kind": "route", "step": self.state["step"], "model": self.pool.get("escalation").model, "advice": self.state["advice"],
                                     "left": here, "asked": wish.get("to"), "stop_now": self.state["route"].get("to")})
        self.route.opinion_given(obs, self.state["step"], answered)
        self.panel(strategist=self.advice_text(), **self.panel_titles())

    # ----- getting unstuck

    def stuck(self, obs):
        """How many decisions have brought no progress, when that is enough
        to call in the stronger model; otherwise 0."""
        settings = self.cfg.get("stuck") or {}
        if not settings.get("enabled", True) or self.args.strategist == "off" or not self.pool.has("escalation"):
            return 0
        if not obs.get("in_game") or obs["mode"] == "combat":
            return 0
        step = self.state["step"]
        idle = step - self.state["progress_step"]
        # Busy, but with nothing to show for it: no experience, no quest, no
        # new place for a long time. The plan itself is what is stuck.
        barren = step - self.state.get("gain_step", step)
        long = int(settings.get("no_gain_steps", 80))
        if long > 0 and barren >= long and step - self.state.get("escalated_step", -10 ** 6) >= long:
            self.stuck_kind = "barren"
            return barren
        # After a consultation the new advice gets as long again to work.
        if step - max(self.state["progress_step"], self.state.get("escalated_step", -10 ** 6)) < int(settings.get("after_steps", 15)):
            return 0
        self.stuck_kind = "idle"
        return idle

    def escalate(self, obs, idle):
        """One question to the stronger model about how to get moving again."""
        if getattr(self, "stuck_kind", "idle") == "barren":
            self.log("STUCK: %d decisions without experience, a quest or a new place - asking the stronger model for a plan only (%s)" % (
                idle, self.pool.roles.get("escalation")), "magenta")
            reason = ("THE TEAM IS BUSY BUT GOING NOWHERE: %d actions without any experience, any quest taken or finished, or any new place. It walks, talks and "
                      "looks into shops, and has nothing to show for it. You are a stronger model called in to judge the PLAN, not the next step. "
                      "In the assessment name what the team is fixed on (look at the plan, the notes and RECENT ACTIONS) and say honestly whether it can "
                      "be had here at all: TRADERS SEEN shows what is for sale and at what price, and the caps in hand show what can be afforded. "
                      "Then give a new plan built on what does pay in this game: a job or a quest somebody here offers, an open quest elsewhere, a place "
                      "with easy fights, or simply the next step of the main quest in another town. If the thing looked for cannot be had here, say so "
                      "and drop it. If the course itself is what is wrong, change it in \"route\": your word about it is taken at once. "
                      "Write the lasting conclusions into notes, replacing the ones that kept the team circling." % idle)
            self.state["escalated_step"] = self.state["step"]
            try:
                answered = self.ask_strategist(obs, reason, role="escalation")
            except llm.ModelError as exc:
                self.log("ESCALATION: no answer (%s) - the game goes on with the usual strategist" % str(exc)[:160], "red")
                return False
            if answered:
                self.state["escalation"] = {"step": self.state["step"], "advice": self.state["advice"], "model": self.pool.get("escalation").model}
                self.journal.record({"type": "escalation", "kind": "barren", "step": self.state["step"], "idle": idle, "model": self.pool.get("escalation").model, "advice": self.state["advice"]})
            return answered
        self.log("STUCK: %d decisions without progress - asking the stronger model (%s)" % (idle, self.pool.roles.get("escalation")), "magenta")
        reason = ("THE TEAM IS STUCK: %d actions in a row have brought no progress (no experience, no quest change, no new place, no new item, "
                  "no new line of a conversation). You are a stronger model called in for one piece of advice, because the usual strategist "
                  "could not get out of this. Read RECENT ACTIONS, name the real obstacle in the assessment, and give a DIFFERENT approach from "
                  "what has been tried: another route or exit, another person, another tool or skill, another goal for now, or loading an older "
                  "save. Be concrete: ids, tiles, area letters, places. The pilot will follow your advice and plan for the next actions. "
                  "The course (\"route\") is yours to change too, and your word about it is taken at once; change it only if the course is the obstacle." % idle)
        self.state["escalated_step"] = self.state["step"]
        try:
            answered = self.ask_strategist(obs, reason, role="escalation")
        except llm.ModelError as exc:
            self.log("ESCALATION: no answer (%s) - the game goes on with the usual strategist" % str(exc)[:160], "red")
            return False
        if answered:
            self.state["escalation"] = {"step": self.state["step"], "advice": self.state["advice"], "model": self.pool.get("escalation").model}
            self.journal.record({"type": "escalation", "step": self.state["step"], "idle": idle, "model": self.pool.get("escalation").model, "advice": self.state["advice"]})
        return answered

    def long_look(self, obs):
        """Every hundred decisions: what they brought, in numbers counted by
        code, and one question about the plan as a whole (see review.py).
        Returns True when it was answered."""
        lines, now = review.ledger(self.state, obs)
        role = "escalation" if self.pool.has("escalation") else "strategist"
        self.log("THE LONG LOOK: decisions %d to %d - asking %s to judge the plan as a whole" % (
            self.state["review"]["mark"]["step"] + 1, self.state["step"], self.pool.roles.get(role) or role), "magenta")
        for line in lines[1:]:
            self.log(line, "dim")
        self.state["escalated_step"] = self.state["step"]
        try:
            answered = self.ask_strategist(obs, review.reason(lines), role=role)
        except llm.ModelError as exc:
            self.log("THE LONG LOOK: no answer (%s) - tried again later" % str(exc)[:160], "red")
            answered = False
        if not answered:
            review.put_off(self.state, self.cfg)
            return False
        model = self.pool.get(role).model
        first = self.state["review"]["mark"]["step"] + 1
        review.taken(self.state, now, self.last_assessment, model)
        self.state["escalation"] = {"step": self.state["step"], "advice": self.state["advice"], "model": model,
                                    "about": "for the long look at decisions %d to %d" % (first, self.state["step"])}
        self.journal.record({"type": "review", "step": self.state["step"], "from": first, "model": model, "numbers": lines,
                             "assessment": self.last_assessment, "advice": self.state["advice"], "plan": self.state["plan"]})
        return True

    def control_request(self):
        """`control.sh` leaves a note in a file; it is passed on to the game."""
        path = os.path.join(HERE, "control.json")
        try:
            with open(path) as stream:
                note = json.load(stream)
            os.remove(path)
            wanted = note.get("who")
        except (OSError, ValueError, AttributeError):
            return
        if isinstance(note.get("advice"), bool):
            self.state["human_advice"] = note["advice"]
            self.log("STRATEGIST'S ADVICE FOR THE PERSON: %s" % ("on" if note["advice"] else "off"), "bold")
        if isinstance(note.get("hud"), bool) or isinstance(note.get("hud_size"), int):
            fields = {}
            if isinstance(note.get("hud"), bool):
                fields["enabled"] = note["hud"]
            if isinstance(note.get("hud_size"), int):
                fields["size"] = max(1, min(5, self.hud_state["size"] + note["hud_size"]))
            answer = self.panel(**fields)
            if answer.get("ok"):
                self.hud_changed(answer)
        if wanted in ("human", "llm"):
            self.bridge.call("control", human=(wanted == "human"))

    def hand_over(self):
        """Waits for as long as a person plays the game (F9 in the game
        window, or control.sh). Returns True when that happened."""
        self.control_request()
        if not self.bridge.call("ping").get("human"):
            return False
        started = time.time()
        self.log("\nA PERSON IS PLAYING - the models wait. F9 in the game window gives the game back, or: %s llm" % os.path.join(ROOT, "control.sh"), "bold")
        self.journal.record({"type": "control", "step": self.state["step"], "human": True})
        self.pilot_show([self.words("human")])
        self.panel(status=self.status_text(), **self.panel_titles(human=True))
        settings = self.cfg.get("human_play") or {}
        asked_at = 0.0
        seen = None
        while True:
            time.sleep(1.0)
            self.control_request()
            if not self.bridge.call("ping").get("human"):
                break
            if not self.state.get("human_advice", bool(settings.get("advice", True))) or self.args.strategist == "off":
                continue
            # The strategist keeps watching and tells the person what it would
            # do: when the scene changes, and now and then otherwise.
            obs = self.bridge.observe()
            if not obs.get("ok") or not obs.get("human"):
                continue
            self.last_obs = obs
            for event in self.bridge.inbox["events"]:
                if event.get("type") == "hud":
                    self.hud_changed(event)
            scene = (obs["mode"], (obs.get("map") or {}).get("file"), bool((obs.get("combat") or {}).get("active")),
                     (obs.get("dialog") or {}).get("reply") if obs["mode"] == "dialog" else None)
            waited = time.time() - asked_at
            if (scene != seen and waited >= float(settings.get("advice_min_gap_s", 8))) or waited >= float(settings.get("advice_every_s", 30)):
                seen = scene
                self.coach(obs)
                asked_at = time.time()
        minutes = (time.time() - started) / 60.0
        self.log("THE MODELS PLAY AGAIN (the person played for %.1f min)" % minutes, "bold")
        self.pilot_show([])
        self.panel(**self.panel_titles())
        self.journal.record({"type": "control", "step": self.state["step"], "human": False, "minutes": round(minutes, 1)})
        # What changed meanwhile is credited to the person, and the
        # strategist looks at the situation with fresh eyes.
        entry = {"step": self.state["step"], "mode": "map", "action": "(human) a person played the game for %.1f minutes" % minutes,
                 "result": "the person has given the game back; what changed is listed in the effects", "effects": [], "ok": True}
        self.state["history"].append(entry)
        self.pending = entry
        self.need_strategy = "a person played the game for %.1f minutes and has now given it back: look at the situation afresh, the plan may be out of date" % minutes
        return True

    def coach(self, obs):
        """Advice from the strategist for the person who is playing."""
        self.world.update(obs)
        where = ("in a panel beside the game picture: two or three short sentences" if self.hud_state["enabled"]
                 else "in the game's message window: under 180 characters")
        reason = ("A PERSON is playing right now instead of the pilot, and reads your advice %s. "
                  "Say what you would do next in their place: one or two concrete steps, naming people and places "
                  "by their names and directions (object ids mean nothing to a person). Keep plan and notes up to date as usual." % where)
        try:
            self.ask_strategist(obs, reason, for_human=True)
        except llm.ModelError as exc:
            self.log("STRATEGIST FOR THE PERSON: no answer (%s)" % str(exc)[:120], "red")

    def learn(self, texts, obs):
        """Keeps the strategist's conclusions for later fights and games."""
        if not isinstance(texts, list) or not texts:
            return
        # A lesson from a fight is about those enemies; any other one is about
        # the place, and general.
        if not self.fight_report_topics:
            # Outside a fight report one lesson now and then is plenty: a
            # stream of them pushes the ones that matter out of memory.
            gap = int((self.cfg.get("lessons") or {}).get("min_gap_steps", 8))
            if self.state["step"] - self.state.get("lesson_step", -99) < gap:
                return
            texts = texts[:1]
            self.state["lesson_step"] = self.state["step"]
        topics = list(self.fight_report_topics) if self.fight_report_topics else ["general"]
        if obs.get("in_game"):
            topics += [obs["map"].get("town", ""), obs["map"].get("name", "")]
        enemies = [topic for topic in (self.fight_report_topics or []) if topic != "fight"]
        # What is concluded right after a death is kept longest (memory.py).
        within = int((self.cfg.get("lessons") or {}).get("death_within_steps", 12))
        died = any(0 <= self.state["step"] - step <= within for steps in (self.state.get("deaths") or {}).values() for step in steps)
        fresh = self.lessons.add(texts[:3], topics, os.path.basename(self.run_dir), time.strftime("%Y-%m-%d"), creatures=enemies, death=died)
        for text in fresh:
            self.log("LESSON FOR LATER: " + text, "magenta")
        if fresh:
            self.journal.record({"type": "lessons", "step": self.state["step"], "lessons": fresh, "topics": sorted(set(t for t in topics if t))})
        self.fight_report_topics = None

    def fight_started(self, obs):
        names = [critter["name"] for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead")]
        player = obs["player"]
        self.fight = {"enemies": set(names), "turns": 0, "hp_start": player["hp"], "hp_low": player["hp"], "max_hp": player["max_hp"],
                      "stimpaks": sum(item["qty"] for item in player.get("inventory", []) if item["pid"] in combat.STIMPAK_PIDS),
                      "xp": player.get("xp", 0), "first_time": [name for name in sorted(set(names)) if not self.bestiary.data.get(name, {}).get("fights")],
                      "allies": [critter["name"] for critter in combat.companions(obs)]}
        return names

    def fight_seen(self, obs):
        """Called on every look at a fight in progress."""
        if self.fight is None or not obs.get("in_game"):
            return
        self.fight["enemies"].update(critter["name"] for critter in obs.get("critters", []) if critter.get("hostile") and not critter.get("dead"))
        self.fight["hp_low"] = min(self.fight["hp_low"], obs["player"]["hp"])

    def fight_ended(self, obs, effects):
        """Sums the fight up and decides whether it is worth the strategist's
        attention: a fight that cost nothing teaches nothing."""
        fight, self.fight = self.fight, None
        if fight is None:
            return False
        died = "YOU DIED" in effects or not obs.get("in_game")
        hp_end = 0 if died else obs["player"]["hp"]
        used = 0
        gained = 0
        if not died:
            used = max(0, fight["stimpaks"] - sum(item["qty"] for item in obs["player"].get("inventory", []) if item["pid"] in combat.STIMPAK_PIDS))
            gained = obs["player"].get("xp", 0) - fight["xp"]
        lost = fight["hp_start"] - min(fight["hp_low"], hp_end)
        settings = self.cfg.get("lessons") or {}
        mode = settings.get("after_fight", "notable")
        notable = (died or used > 0 or bool(fight["first_time"])
                   or lost >= fight["max_hp"] * float(settings.get("fight_hp_share", 0.25))
                   or fight["turns"] >= int(settings.get("fight_turns", 5)))
        enemies = sorted(fight["enemies"]) or ["unknown"]
        lines = ["FIGHT REPORT (the fight that just ended):",
                 "  against: %s%s" % (", ".join(enemies), " | at your side: " + ", ".join(fight["allies"]) if fight["allies"] else ""),
                 "  result: %s after %d turn(s) of yours" % ("YOU DIED" if died else "you won or it ended", fight["turns"]),
                 "  hit points: %d at the start, lowest %d, %d at the end (of %d)" % (fight["hp_start"], min(fight["hp_low"], hp_end), hp_end, fight["max_hp"]),
                 "  stimpaks used: %d | experience gained: %d" % (used, gained)]
        if fight["first_time"]:
            lines.append("  first fight ever against: " + ", ".join(fight["first_time"]))
        for verdict in self.bestiary.render(enemies):
            lines.append("  journal: " + verdict)
        lines.append("  Draw your conclusions in \"lessons\": what to do differently next time against these enemies. If the LESSONS above already say it, leave \"lessons\" empty.")
        self.journal.record({"type": "fight", "step": self.state["step"], "enemies": enemies, "turns": fight["turns"], "hp_start": fight["hp_start"],
                             "hp_low": min(fight["hp_low"], hp_end), "hp_end": hp_end, "stimpaks_used": used, "xp": gained, "died": died, "notable": notable})
        if mode == "never" or (mode != "always" and not notable):
            return False
        self.fight_report = "\n".join(lines)
        self.fight_report_topics = ["fight"] + enemies
        return True

    def ask_pilot(self, obs):
        self.check_models()
        system = PILOT_SYSTEM.replace("LANGUAGE", self.language)
        user = self.context_text(obs, for_pilot=True)
        tool_list = tools.tools_for(obs, self.pilot_fights(), standstill=combat.stalled())
        reply = None
        for attempt in range(2):
            reply = self.ask("pilot", system, user if attempt == 0 else user + "\n\nYou must call exactly one tool now.", tools=tool_list, force_tool=True, images=self.frame("pilot"))
            if reply.tool_calls:
                break
        thought = (reply.text or reply.reasoning or "").strip().replace("\n", " ")[:400]
        if not reply.tool_calls:
            # No tool call twice over. Escape closes whatever screen lies over
            # the map; outside a game (main menu) it would close the program.
            closing = obs.get("in_game") and obs["mode"] != "map"
            return thought, {"name": "press_key", "args": {"key": "escape"}} if closing else {"name": "wait", "args": {"seconds": 2}}, reply
        return thought, reply.tool_calls[0], reply

    # ----- housekeeping done by code

    def spend_skill_points(self, obs):
        """Level-up by the development plan. In this game the points of a new
        level (and the perk) are handed out when the character screen is
        opened, so open it, spend, and confirm."""
        player = obs.get("player") or {}
        if not obs.get("in_game") or obs["mode"] != "map" or obs["combat"].get("active"):
            return
        # The game itself says whether a level is waiting (the points appear
        # only when the character screen is opened). What this program
        # remembers of the levels it has dealt with is no guide: a save loaded
        # from before a level-up brings the same level a second time.
        if "levels_pending" in player:
            if player["levels_pending"] <= 0 and player.get("unspent_skill_points", 0) <= 0:
                return
        else:
            if player.get("level", 1) < self.state.get("level_done", 1):
                self.state["level_done"] = player.get("level", 1)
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
            self.log("LEVEL-UP: " + text, "magenta")
            self.state["history"].append({"step": self.state["step"], "mode": obs["mode"], "action": "(code) level-up plan", "result": text, "effects": []})
            self.journal.record({"type": "level_up", "step": self.state["step"], "spent": spent})

    def log_dialog(self, obs):
        """What the person says and what can be answered, into the log: a
        conversation is read there line by line, with the notes the models
        were shown for each option."""
        dialog = obs["dialog"]
        self.dialogs.annotate(dialog, self.knowledge, obs.get("player"), self.open_quests(obs))
        self.log("  %s says: %s" % (dialog.get("npc", "?"), dialog.get("reply", "").strip()), "cyan")
        for option in dialog.get("options", []):
            note = " ".join(str(option.get("known") or "").split())
            self.log("    %d. %s%s" % (option["n"], option["text"].lstrip("* ").strip(), "   [%s]" % note[:420] if note else ""), "cyan")
        self.journal.record({"type": "dialog", "step": self.state["step"] + 1, "npc": dialog.get("npc"), "script": dialog.get("script"),
                             "says": dialog.get("reply", "").strip(),
                             "options": [{"n": option["n"], "text": option["text"].lstrip("* ").strip(), "known": option.get("known")} for option in dialog.get("options", [])]})

    def rolls_told(self, events):
        """The rolls a conversation made behind the last line, as effects. A
        script rolls a skill or a stat and the talk goes one way or the
        other; the player of the game never sees it, and a line that failed
        looks like a line that does not work. Told, it is what it is: a
        chance. Only what was rolled for a line said (or for starting the
        talk) is told: scripts also roll while the character just walks by."""
        action = str((self.pending or {}).get("action", ""))
        # ... and what a thing's script rolled when a skill or an item was
        # used on it: a lock that "could not be opened" at 49 in 100 was
        # written off as one that cannot be opened at all.
        deed = action.startswith(("use_skill(", "use_item_on(", "use("))
        if not deed and not action.startswith(("say(", "talk(")):
            return []
        # A skill used on a thing: only that skill's roll is the try's own
        # (other scripts roll while the character walks up to the thing).
        used = re.search(r'skill="?([a-z_ ]+)', action) if action.startswith("use_skill(") else None
        told = []
        for event in events:
            if event.get("type") != "roll":
                continue
            if used and str(event.get("name", "")).replace("_", " ") != used.group(1).strip().replace("_", " "):
                continue
            what = "%s skill" % event["name"].replace("_", " ").capitalize() if event.get("kind") == "skill" else SPECIAL_NAMES.get(event["name"], event["name"])
            line = "HIDDEN ROLL behind that %s: your %s%s, %d%% chance - it %s%s" % (
                "try" if deed else "line", what, " at %+d" % event["mod"] if event.get("mod") else "", event.get("chance", 0),
                "PASSED" if event.get("passed") else "FAILED",
                " (one roll that did not come up: the same try again is a new roll - see the thing's line for what each failed try costs)" if deed and not event.get("passed") else "")
            if line not in told:
                told.append(line)
            self.journal.record({"type": "roll", "step": self.state["step"], "action": action, "kind": event.get("kind"), "name": event.get("name"),
                                 "mod": event.get("mod"), "level": event.get("level"), "chance": event.get("chance"), "passed": bool(event.get("passed"))})
        return told[:3]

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
            elif event.get("type") == "game_over" and event.get("detail") == "script":
                # The ending of a game that was won gives the same signal
                # after its movie: that one was told first.
                if GAME_WON not in effects and not self.state.get("victory") and GAME_OVER_SCRIPT not in effects:
                    effects.append(GAME_OVER_SCRIPT)
            elif event.get("type") == "game_over" and GAME_OVER_WATER not in effects:
                effects.append(GAME_OVER_WATER)
            elif event.get("type") == "victory":
                if GAME_WON not in effects:
                    effects.append(GAME_WON)
                if event.get("detail") == "movie":
                    self.last_movie = True  # the very end: after it only the credits and the main menu
            elif event.get("type") == "hud":
                self.hud_changed(event)
        effects += self.rolls_told(inbox["events"])
        self.people.observe(self.prev_obs, obs, effects, inbox["events"])
        # What went into the bag is said in the game's own message window:
        # code takes things without the game's loot screen, so the picture
        # alone does not show it. (Not after loading a save: the bag just is
        # different then.)
        got = [effect[len("gained "):] for effect in effects if effect.startswith("gained ")]
        loaded = self.pending is not None and str(self.pending.get("action", "")).startswith("load_game")
        if got and obs.get("in_game") and self.prev_obs and not loaded and self.cfg.get("say_items", True):
            found = self.prev_obs.get("mode") in ("map", "combat")
            self.bridge.call("note", text=ascii_only(self.words("taken" if found else "received") % ", ".join(got))[:240])
        # The game's own word about a save made by code belongs to no action.
        messages = [message for message in inbox["messages"] if not message.startswith("Quick save game")]
        # "Hands off" often comes a moment after the deed: it is about the
        # thing touched last.
        aimed = getattr(self, "last_aimed", None)
        if aimed is not None and hands_off_said(messages, getattr(self, "last_deed", None)):
            self.hands_off(aimed[0], aimed[1], " / ".join(messages))

        # Getting somewhere: something gained or changed for good, a place or
        # a line of a conversation met for the first time in this game.
        progress = [effect for effect in effects if effect.startswith(PROGRESS_MARKS)]
        self.milestones = [effect for effect in effects if effect.startswith(("QUEST DONE", "LEVEL UP"))]
        if obs.get("in_game"):
            place = place_key(obs["map"]["file"], obs["map"].get("level", 0))
            self.state["last_place"] = [place, obs["map"].get("name") or obs["map"]["file"]]
            name = obs["map"].get("name") or obs["map"]["file"]
            line = self.state.setdefault("line_places", list(self.state["seen_maps"]))
            if place not in self.state["seen_maps"]:
                self.state["seen_maps"].append(place)
                self.state.setdefault("place_first", {})[place] = self.state["step"]
                progress.append("new place")
                self.milestones.insert(0, "first time at %s" % name)
            elif place not in line:
                # Seen before, but in a line of play that a loaded save took
                # back: here it is reached again, and worth a save again.
                self.milestones.insert(0, "back at %s (%s) after a loaded save" % (name, place))
            if place not in line:
                line.append(place)
            # A place whose save could not be made on arrival (too soon after
            # the last one, a fight, badly hurt) is saved a little later, as
            # long as the character is still there.
            waiting = self.state.get("place_save_waiting")
            if self.milestones and self.milestones[0].startswith(saves_module.PLACE_MARKS):
                self.state["place_save_waiting"] = {"why": self.milestones[0], "place": place, "step": self.state["step"]}
            elif (waiting and waiting["place"] == place and self.state["step"] - waiting["step"] <= PLACE_SAVE_WAITS and not self.milestones
                  and (self.saves.newest() or {"step": -1})["step"] < waiting["step"]):
                self.milestones = [waiting["why"]]
            elif waiting and waiting["place"] != place:
                self.state["place_save_waiting"] = None
            for area in obs.get("areas", []):
                if area.get("here"):
                    entered = self.state["areas_seen"].setdefault(place, [])
                    alias = self.world.alias(obs["map"]["file"], obs["map"].get("level", 0), area["id"])
                    if alias not in entered:
                        entered.append(alias)
            # People met on the road are new at every meeting: who has been
            # spoken to there is kept for the visit only.
            if not obs["map"].get("town") and obs["mode"] in ("map", "combat", "dialog", "barter"):
                road = self.state.get("road_talked") or {}
                came = self.prev_obs is None or not self.prev_obs.get("in_game") or self.prev_obs.get("mode") in ("worldmap", "townmap")
                if road.get("place") != place or (came and obs["mode"] == "map"):
                    self.state["road_talked"] = {"place": place, "names": []}
            if obs["mode"] == "dialog" and obs.get("dialog"):
                person = "%s|%s" % (place.split("/")[0], obs["dialog"].get("npc", "?"))
                if person not in self.state["talked"]:
                    self.state["talked"] = (self.state["talked"] + [person])[-600:]
                road = self.state.get("road_talked") or {}
                if road.get("place") == place and obs["dialog"].get("npc") not in road["names"]:
                    road["names"].append(obs["dialog"].get("npc"))
                line = "%s/%s/%s" % (obs["map"]["file"], obs["dialog"].get("npc", "?"), obs["dialog"].get("node", "?"))
                if line not in self.state["seen_lines"]:
                    self.state["seen_lines"] = (self.state["seen_lines"] + [line])[-600:]
                    # A line not heard before keeps a conversation from
                    # looking stuck, but only for a little while: a town full
                    # of small talk is not progress.
                    if self.state["step"] - self.state.get("gain_step", 0) < int((self.cfg.get("stuck") or {}).get("talk_counts_for", 25)):
                        progress.append("new line")
        # Something to show for the time: experience, a quest, a new place.
        if any(effect.startswith(("XP +", "LEVEL UP", "NEW QUEST", "QUEST DONE")) for effect in effects) or "new place" in progress or not obs.get("in_game"):
            self.state["gain_step"] = self.state["step"]
        # Ground gained - and a game that gains none for very long is stopped
        # to be looked into, as one that dies in one place is. Experience
        # alone is no ground: a force field's emitter paid 50 points a try
        # for a hundred tries that opened nothing, and with fights on the
        # way the game stood in one base for 1400 decisions unnoticed.
        if any(effect.startswith(("LEVEL UP", "NEW QUEST", "QUEST DONE")) for effect in effects) or "new place" in progress:
            self.state["ground_step"] = self.state["step"]
        stall = int((self.cfg.get("stall") or {}).get("stop_after_decisions", 0) or 0)
        since = max(self.state.get("ground_step", self.state["step"]), getattr(self, "stall_from", self.state["step"]))
        if (stall > 0 and self.stop_reason is None and obs.get("in_game") and obs.get("mode") == "map" and not (obs.get("combat") or {}).get("active")
                and self.state["step"] - since >= stall):
            self.stop_reason = ("%d decisions without a task taken or finished, a place seen for the first time or a new level (the last such at decision %d) "
                                "- stopped for analysis; a resume plays on from the latest save" % (self.state["step"] - since, self.state.get("ground_step", 0)))
            self.journal.record({"type": "stall", "step": self.state["step"], "since": since, "ground_step": self.state.get("ground_step"),
                                 "place": place_key(obs["map"]["file"], obs["map"].get("level", 0))})
        if progress or not obs.get("in_game"):
            self.state["progress_step"] = self.state["step"]
            self.state["escalation"] = None

        if self.pending is not None:
            entry = self.pending
            if getattr(self, "refused", None):
                self.refusal(entry, messages)
            entry["effects"] = effects
            if messages:
                entry["messages"] = messages[-8:]
                shown = [message for message in messages[-6:] if message not in entry["result"]]
                if shown:
                    entry["effects"] = effects + ["game log: " + " / ".join(shown)]
            talk_moved = False
            if entry.get("dialog_choice") and self.prev_obs and self.prev_obs.get("dialog"):
                dialog, option = entry["dialog_choice"]
                reply = (obs.get("dialog") or {}).get("reply", "") if obs["mode"] == "dialog" else "(conversation ended)"
                self.dialogs.record(dialog, option, effects, reply)
                # A line that brought another answer moved the talk on, whatever its number.
                # (Not by the game's count of lines said: that one goes up on every line.)
                talk_moved = (obs["mode"] != "dialog" or reply != dialog.get("reply", "")
                              or [item.get("text") for item in (obs.get("dialog") or {}).get("options", [])] != [item.get("text") for item in dialog.get("options", [])])
                entry["answered"] = reply[:160]
            self.learn_way(entry, obs, messages)
            if entry["effects"]:
                self.log("  effects: " + "; ".join(entry["effects"]), "green")
                self.pilot_show(more="+ " + "; ".join(entry["effects"][:6])[:400])
            # Doing the very same thing again with nothing to show for it is a
            # failure too, even when the game accepted the action.
            # (Not so for a line of a conversation that brought another answer:
            # the right line was number 1 three times running in the Master's
            # talk, the note "the last 2 attempts of the same action failed.
            # Try another way" came up, and the pilot left the way for a line
            # that ended the game.)
            history = self.state["history"]
            if talk_moved and self.state.get("fail_key") == entry["action"]:
                self.state["fail_count"] = 0
                self.state["fail_key"] = None
            if (entry.get("ok") and not effects and not talk_moved and len(history) >= 2 and history[-2].get("action") == entry["action"]
                    and not entry["action"].startswith("(code)")):
                self.state["fail_count"] = self.state["fail_count"] + 1 if self.state["fail_key"] == entry["action"] else 2
                self.state["fail_key"] = entry["action"]
                warn_after = int(self.cfg["loop_guard"]["warn_after"])
                if self.state["fail_count"] > warn_after:
                    self.stop_reason = "loop guard: %d times the same action with no effect at all (%s)" % (self.state["fail_count"], entry["action"])
            self.journal.record({"type": "result", "step": entry["step"], "action": entry["action"], "ok": entry["ok"], "result": entry["result"],
                                 "effects": entry["effects"], "messages": messages})
            self.pending = None
        elif effects or messages:
            self.journal.record({"type": "world", "step": self.state["step"], "effects": effects, "messages": messages})

        # What a trader has is written down, so that nobody has to go back
        # and look again.
        if obs.get("in_game") and obs["mode"] == "barter" and obs.get("barter"):
            self.note_trader(obs)

        # Conversation transcript.
        if obs["mode"] == "dialog" and obs.get("dialog"):
            line = "%s: %s" % (obs["dialog"].get("npc", "They"), obs["dialog"].get("reply", "").strip())
            if not self.state["talk"] or self.state["talk"][-1] != line:
                self.state["talk"].append(line)
        elif self.state["talk"] and obs["mode"] in ("map", "worldmap", "main_menu"):
            # Its last lines stay for a few decisions: what the person said
            # last (a goodbye, a threat) decides what to do next, and the
            # screen that follows does not show it.
            self.state["talk_ended"] = {"step": self.state["step"], "lines": self.state["talk"][-6:]}
            self.state["talk"] = []
        return effects

    def learn_way(self, entry, obs, messages):
        """Remembers what the thing just used turned out to be: a way to
        another map or level, or a thing that stayed put and said why.
        Nothing in the game's data tells where a ladder moved by a script
        leads, so the first use is the only way to know, and it is not to be
        found out twice."""
        aimed = getattr(self, "last_aimed", None)
        before = self.prev_obs
        if (aimed is None or not before or not before.get("in_game") or not obs.get("in_game")
                or not str(entry.get("action", "")).startswith(("use(", "use_item_on("))):
            return
        thing = aimed[1]
        if thing.get("kind") not in ("scenery",) + render.PASSAGES or thing.get("tile") is None:
            return
        was = before["map"]
        now = obs["map"]
        if place_key(was["file"], was.get("level", 0)) != place_key(now["file"], now.get("level", 0)):
            self.world.learn_way(was["file"], was.get("level", 0), thing["tile"], thing["name"], now["file"], now.get("level", 0), now.get("name"))
            self.log("  (remembered: %s at tile %d of %s leads to %s)" % (
                thing["name"], thing["tile"], place_key(was["file"], was.get("level", 0)), place_key(now["file"], now.get("level", 0))), "dim")
            return
        said = [message for message in messages if not message.startswith("You see:")]
        if said:
            self.world.learn_said(was["file"], was.get("level", 0), thing["tile"], thing["name"], said[-1])

    @staticmethod
    def same_place(prev, obs):
        """Whether two looks at the game show the same map and level at the
        same moment of the game's clock or later, with no menu in between: a
        screen (a conversation, the bag, a panel) that opened and closed."""
        if not (prev and prev.get("in_game") and obs.get("in_game") and "map" in prev and "map" in obs):
            return False
        if place_key(prev["map"]["file"], prev["map"].get("level", 0)) != place_key(obs["map"]["file"], obs["map"].get("level", 0)):
            return False
        return (obs.get("time") or {}).get("ticks", 0) >= (prev.get("time") or {}).get("ticks", 0)

    def arrived(self, prev, obs):
        """Where the character is now and how it got there, in so many
        words. A model asked right after a change of map tends to go on
        about the map it has just left."""
        game_map = obs["map"]
        now = "%s (%s), level %s" % (game_map.get("name") or "?", os.path.splitext(game_map["file"])[0], game_map.get("level", "?"))
        # (What code did on arriving, such as waiting for the morning, is not
        # what brought the character here.)
        last = next((entry["action"] for entry in reversed(self.state["history"]) if not str(entry.get("action", "")).startswith("(")), None)
        came = ""
        if prev and prev.get("in_game") and prev["mode"] in ("map", "combat") and "map" in prev:
            old = prev["map"]
            came = " You came from %s (%s), level %s%s." % (old.get("name") or "?", os.path.splitext(old["file"])[0], old.get("level", "?"),
                                                            ", by %s" % last if last else "")
        return ("you are NOW on %s.%s Speak of this map only: object numbers, exits and people of the map you left do not exist here." % (now, came))

    def refusal(self, entry, messages):
        """A conversation did not start. At night, or when the person spoke
        of opening hours, it is the hour that is wrong: nothing is held
        against them and the models are told to come back by day. Otherwise
        the second refusal crosses the person off."""
        key, name, hour = self.refused
        self.refused = None
        road = self.state.get("road_talked") or {}
        if road.get("place") and road["place"].split("/")[0] == key.split("|")[0] and name not in road["names"]:
            road["names"].append(name)
        said = [message for message in messages if any(phrase in message.lower() for phrase in NOT_NOW)]
        night = hour >= 1900 or hour < 700
        if said or night:
            self.state.setdefault("after_hours", {})[key] = {"name": name, "hour": render.clock(hour), "step": self.state["step"]}
            entry["result"] += " %s is not to be had at this hour (it is %s%s). That is no refusal for good: come back by day; shops keep daytime hours." % (
                name, render.clock(hour), "; they said: " + said[0][:120] if said else "")
            self.log("  (%s: the wrong hour, %s - no refusal for good, come back by day)" % (name, render.clock(hour)), "dim")
            return
        silent = self.state.setdefault("silent", {})
        silent[key] = silent.get(key, 0) + 1
        if silent[key] >= 2:
            if key not in self.state["talked"]:
                self.state["talked"] = (self.state["talked"] + [key])[-600:]
            entry["result"] += " %s has now refused twice by day: they have nothing to say and nothing to sell. Cross them off." % name
            self.log("  (%s: a second refusal by day - crossed off the list of people to talk to)" % name, "dim")

    def strategy_reason(self, obs, effects):
        if self.need_strategy:
            reason, self.need_strategy = self.need_strategy, None
            return reason
        prev = self.prev_obs
        if prev is None:
            return "start"
        # A fight handing the screen back to the map is not news by itself:
        # `fight_ended` has already decided whether the fight is worth a word.
        if prev["mode"] != obs["mode"] and not (prev["mode"] == "combat" and obs["mode"] == "map"):
            if obs["mode"] == "elevator" and obs.get("in_game") and obs["combat"].get("active"):
                # The lift was reached in the middle of a fight: asked without
                # this, the strategist took the panel for a quiet moment and
                # sent the character back out to heal.
                return "screen changed to elevator IN THE MIDDLE OF A FIGHT: the enemies stand right outside the lift. Name the floor to press now; 'escape' is walking back into the fight"
            if obs.get("in_game") and obs["mode"] == "map" and prev["mode"] in SCREENS_OVER_THE_MAP and self.same_place(prev, obs):
                # A screen closed over the same map: nobody went anywhere.
                # Told "you are NOW on ...", a strategist took the end of a
                # conversation for a loaded save.
                return ("screen changed to map: the %s screen closed and the character stands where it stood, on the same map as before. Nothing was "
                        "loaded and nobody moved: whatever was said or done on that screen stands" % prev["mode"].replace("_", " "))
            return "screen changed to " + obs["mode"] + (": " + self.arrived(prev, obs) if obs.get("in_game") and obs["mode"] == "map" else "")
        if obs.get("in_game") and prev.get("in_game") and (
                place_key(prev["map"]["file"], prev["map"].get("level", 0)) != place_key(obs["map"]["file"], obs["map"].get("level", 0))):
            return "new map: " + self.arrived(prev, obs)
        if obs["mode"] == "dialog" and (prev.get("dialog") or {}).get("node") != (obs.get("dialog") or {}).get("node"):
            return "new line in the conversation"
        if self.state["history"] and not self.state["history"][-1].get("ok", True):
            return "the last action failed"
        # The end of a fight is not in this list: `fight_ended` decides whether
        # the fight is worth the strategist's time.
        if any(effect.startswith(("LEVEL UP", "NEW QUEST", "QUEST DONE", "YOU DIED", "GAME OVER")) for effect in effects):
            return "important event"
        if self.state["step"] - self.state["advice_step"] >= int(self.cfg.get("strategist_every", 4)):
            return "advice is %d actions old" % (self.state["step"] - self.state["advice_step"])
        return None

    def aimed_at(self, call, obs):
        """The thing (not a person) an action has its hands on: (key, object),
        the key being what the thing is remembered by. Otherwise None."""
        if call["name"] not in ("search", "use", "use_skill", "use_item_on", "pick_up") or not obs.get("in_game") or obs["mode"] != "map":
            return None
        try:
            wanted = int(call["args"].get("id"))
        except (TypeError, ValueError):
            return None
        thing = next((obj for obj in obs.get("objects", []) if obj["id"] == wanted), None)
        if thing is None:
            return None
        return "%s|%s" % (place_key(obs["map"]["file"], obs["map"].get("level", 0)), thing.get("tile")), thing

    def owned_container(self, call, obs):
        """For a search of a container with something inside: (key, object)."""
        aimed = self.aimed_at(call, obs)
        if aimed is None or call["name"] != "search" or aimed[1].get("kind") != "container" or not aimed[1].get("items"):
            return None
        return aimed

    def crime(self, call, obs):
        """Why code will not do this, or None. Picking a lock where people
        live and can see it gets the character killed, and so does a hand on
        a container whose owners are looking at it."""
        settings = self.cfg.get("crime_guard") or {}
        if not settings.get("enabled", True):
            return None
        ground = self.watched_ground(call, obs)
        if ground is not None:
            return ground
        aimed = self.aimed_at(call, obs)
        if aimed is None:
            return None
        thing = aimed[1]
        if watched(thing):
            # The game runs a script on it, and somebody alive has it in
            # sight. In some places (the ghouls of Necropolis) nobody warns:
            # the first touch is answered with an attack by everybody around.
            more = thing["watchers"] - 1
            return ("REFUSED BY CODE: #%d %s is somebody's, and %s, %d hexes from it%s, would see a hand on it. Here nobody warns first: "
                    "the owner attacks at once and everybody around joins. Leave it and go on with something else; it can be touched only "
                    "when no living person has it in sight." % (thing["id"], thing["name"], thing.get("watcher_name", "somebody"),
                                                                thing.get("watcher_dist", 0), " (and %d more)" % more if more > 0 else ""))
        # A lock. What the game's files say of this one decides, not who
        # happens to stand near: for a long time code refused every lock of
        # a place where people live when one of them was within 14 hexes or
        # in the same room - and a room is whatever no door cuts off, so in
        # the last rooms of the game a wall that hid a door was refused
        # "with Jeremiah 52 hexes away". The game has no law of its own
        # about locks: only a script answers one, and the scripts are read.
        works_lock = (call["name"] == "use_skill" and str(call["args"].get("skill", "")).lower() == "lockpick") or (
            call["name"] == "use_item_on" and call["args"].get("pid") in LOCK_TOOLS)
        if not works_lock:
            return None
        heard = self.knowledge.listener(obs, thing)
        if heard is not None:
            return ("REFUSED BY CODE: the lock of #%d %s rings for %s when it is worked (the game's files: its script raises a flag his script listens "
                    "for, seen or not), and he %s. He is alive, %d hexes from you. Leave that lock for good." % (
                        thing["id"], thing["name"], heard[0].get("name", "somebody"), self.knowledge.guard_text(heard[1]), heard[0].get("dist", 0)))
        sides = [flag for flag in self.knowledge.lock_risk(thing).get("flags") or [] if flag.startswith("enemy_")]
        people = [critter for critter in obs.get("critters", [])
                  if critter.get("can_talk") and not critter.get("hostile") and not critter.get("dead") and not critter.get("party_member")]
        if sides and people:
            return ("REFUSED BY CODE: the script of #%d %s can itself set the game's flag '%s' when its lock is worked (the game's files) - everybody "
                    "of that side becomes an enemy for good, and %d of the people of this level are alive. Leave that lock: a key, a line of a "
                    "conversation or another way." % (thing["id"], thing["name"], sides[0], len(people)))
        return None

    def watched_ground(self, call, obs):
        """Why code will not send the character there, or None: the thing or
        the hex the action goes to lies on ground that a person's script
        watches by itself (knowledge/guards.json). The man of the
        Brotherhood whose quarters hold a locker stopped the party as
        thieves six times in one game - a walk up to the locker was enough -
        and the sixth time his whole order turned on it."""
        if not obs.get("in_game") or obs["mode"] != "map" or call["name"] not in ("go_to", "search", "use", "use_skill", "use_item_on", "pick_up"):
            return None
        args = call["args"]
        thing, tile = None, None
        try:
            if args.get("id") is not None:
                wanted = int(args["id"])
                thing = next((obj for obj in obs.get("objects", []) if obj["id"] == wanted), None)
                tile = thing.get("tile") if thing else None
            elif call["name"] == "go_to" and args.get("tile") is not None:
                tile = int(args["tile"])
        except (TypeError, ValueError):
            return None
        if tile is None or (thing is not None and (render.way_off(thing) or combat.way_off(thing))):
            return None
        found = self.knowledge.watcher(obs, tile)
        if found is None:
            # A thing that rings for its owner when touched (not a door: a
            # door is opened by whoever was let in, and that is the pilot's
            # own deed - code only never opens one on the way).
            heard = self.knowledge.listener(obs, thing) if thing is not None and thing.get("kind") != "door" else None
            if heard is None:
                return None
            return ("REFUSED BY CODE: #%d %s rings for %s when it is touched (the game's files: its script raises a flag his script listens for, seen or "
                    "not), and he %s. He is alive, %d hexes from you. It is his, not loot, and there is no reason to walk up to it: leave it for good "
                    "and go on with something else." % (
                        thing["id"], thing["name"], heard[0].get("name", "somebody"), self.knowledge.guard_text(heard[1]), heard[0].get("dist", 0)))
        critter, within, entry = found
        what = "#%d %s stands" % (thing["id"], thing["name"]) if thing is not None else "tile %d lies" % tile
        return ("REFUSED BY CODE: %s on ground that %s watches by himself (the game's files: within %d hexes of it he %s). He stands %d hexes from "
                "you and is alive. Going there is the offence - nothing has to be touched. Leave that corner of the map alone for good and go on with "
                "something else." % (what, critter.get("name", "somebody"), within, self.knowledge.guard_text(entry), critter.get("dist", 0)))

    def hands_off(self, key, thing, text):
        """Somebody said to leave the thing alone: it is never touched again.
        Never a way off the level (a lift, a ladder, stairs): nobody in the
        game owns one, and a mistake here shuts the character in for good."""
        if key in self.state["owned"] or render.way_off(thing) or combat.way_off(thing):
            return
        self.state["owned"] = (self.state["owned"] + [key])[-300:]
        self.log("  (#%d %s has an owner - crossed off, further tries will be refused)" % (thing["id"], thing["name"]), "dim")
        self.journal.record({"type": "owned", "step": self.state["step"], "thing": thing.get("name"), "said": text[:200]})

    def line_after_load(self, step):
        """A save was loaded: the places first reached after it was made are
        ahead again in this line of play, and reaching them is a reason to
        save again."""
        first = self.state.get("place_first") or {}
        self.state["line_places"] = [place for place in self.state.get("line_places", self.state["seen_maps"]) if first.get(place, -1) <= step]
        self.state["place_save_waiting"] = None

    def walk_goal_now(self):
        """Where the pilot was sending the character when the fight broke out,
        when that is a way off the level: the Elevator Door, a ladder, a way
        out of the map. A flight goes there first (see combat.flee_step): the
        pilot chose it knowing the plan, and the fight code on its own knows
        only what lies nearest."""
        goal = getattr(self, "walk_goal", None)
        return dict((key, goal[key]) for key in ("obj", "tile") if key in goal) if goal and self.state["step"] - goal["step"] <= 1 else None

    def note_walk_goal(self, call, obs):
        """Remembers the target of a walk that is a way off the level."""
        self.walk_goal = None
        if call["name"] not in ("go_to", "use") or not obs.get("in_game") or obs.get("mode") != "map":
            return
        args = call.get("args") or {}
        thing = next((thing for thing in obs.get("objects", []) if thing["id"] == args.get("id")), None) if args.get("id") is not None else None
        exits = set(way["tile"] for area in obs.get("areas", []) for way in area.get("exits", []))
        if thing is not None and combat.way_off(thing):
            self.walk_goal = {"obj": thing["id"], "step": self.state["step"] + 1}
        elif args.get("tile") in exits:
            self.walk_goal = {"tile": args["tile"], "step": self.state["step"] + 1}

    def deaths_analysed(self):
        """A run that was stopped for its deaths in one place is resumed after
        they were looked into: they stay in the record (and in what the
        models are told), and the count towards the next stop starts anew."""
        limit = int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3))
        analysed = self.state.setdefault("deaths_analysed", {})
        for place, steps in (self.state.get("deaths") or {}).items():
            if limit > 0 and len(steps) - int(analysed.get(place, 0)) >= limit:
                analysed[place] = len(steps)

    def note_death(self, obs):
        """Counts the death by place and writes its report. One death can be
        bad luck; after several in the same place the run stops. Returns
        True when it does."""
        place, name = (self.state.get("last_place") or ["?", "?"])[:2]
        here = self.state.setdefault("deaths", {}).setdefault(place, [])
        here.append(self.state["step"])
        limit = int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3))
        report = self.death_report(obs, name, here)
        self.journal.record({"type": "death", "step": self.state["step"], "place": place, "count_here": len(here), "report": report})
        # The deaths a stop was already made for are behind an analysis: the
        # count towards the next stop starts after them.
        fresh = len(here) - int((self.state.get("deaths_analysed") or {}).get(place, 0))
        stop = limit > 0 and fresh >= limit
        self.log("\nTHE CHARACTER DIED: death number %d at %s (%s)%s. Report: %s" % (
            len(here), name, place, "" if fresh == len(here) else ", number %d since the game was last stopped for them" % fresh, report or "(not written)"), "red")
        if stop:
            self.log("  that makes %d deaths in the same place - the game is stopped for analysis" % fresh, "red")
            self.stop_reason = "%d deaths in the same place (%s) - stopped for analysis; a resume loads the latest save" % (fresh, name)
        return stop

    def note_lost_game(self, obs):
        """A script ended the game: a count that ran out with the character
        still inside the place, a line that gave the character up. Nobody
        was killed and the game is back at the main menu all the same, so it
        is counted with the deaths of the place it happened in and stops the
        run as they do (a count run out by half an hour of First Aid was
        counted nowhere, and would have been run out again after every
        load). Returns True when the run stops."""
        place, name = (self.state.get("last_place") or ["?", "?"])[:2]
        here = self.state.setdefault("deaths", {}).setdefault(place, [])
        here.append(self.state["step"])
        limit = int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3))
        last = self.state["history"][-1]["action"] if self.state["history"] else "?"
        count = self.state.get("count_seen") or {}
        on_count = bool(count) and 0 <= self.state["step"] - int(count.get("step", -10 ** 6)) <= 3
        if on_count:
            cause = ("the game was counting %s down and the count ran out with the character still inside (the last count seen: %d seconds of game "
                     "time left, at decision %d)" % (count.get("place") or "the place", int(count.get("seconds_left", 0)), int(count.get("step", 0))))
        else:
            cause = "a script gave the game's signal that it is over (a line said or a deed done that the game takes for the end of the character)"
        fresh = len(here) - int((self.state.get("deaths_analysed") or {}).get(place, 0))
        report = self.death_report(obs, name="gameover", heading=(
            "THE GAME ENDED ITSELF at decision %d, at %s: %s. Nobody killed the character; the game went back to the main menu. Counted with the "
            "deaths of this place: number %d there%s. The action under way: %s." % (
                self.state["step"], name, cause, len(here),
                " (earlier ones at decisions %s)" % ", ".join(str(step) for step in here[:-1]) if len(here) > 1 else "", last)))
        self.journal.record({"type": "game_over", "step": self.state["step"], "cause": "countdown" if on_count else "script", "place": place,
                             "count_here": len(here), "action": last, "report": report})
        self.log("\nTHE GAME ENDED ITSELF at %s (%s): %s. Counted with the deaths of this place: number %d there%s. Report: %s" % (
            name, place, cause, len(here), "" if fresh == len(here) else ", number %d since the game was last stopped for them" % fresh,
            report or "(not written)"), "red")
        newest = self.saves.newest()
        self.need_strategy = (
            "THE GAME ENDED ITSELF - a lost game: %s. Nobody killed the character; the game is at the main menu. The action under way: %s. "
            "load_game brings a save back%s. %s" % (
                cause, last, " (the newest: %s)" % newest.get("where", "?") if newest else "",
                "A count like that is GAME TIME in seconds: only the way out fits into it. First Aid takes 1800 of those seconds, the Doctor skill "
                "3600, a rest or a book hours (code does none of them on a running count); stimpaks take none. Read the COUNTDOWN line at every "
                "decision and walk the shortest way out, nothing else." if on_count else
                "Find the line or the deed that ended it in THE LAST ACTIONS and do not repeat it: a line the page marks THIS LINE ENDS THE GAME "
                "is such a line."))
        stop = limit > 0 and fresh >= limit
        if stop:
            self.log("  that makes %d deaths and lost games in the same place - the game is stopped for analysis" % fresh, "red")
            self.stop_reason = "%d deaths and lost games in the same place (%s) - stopped for analysis; a resume loads the latest save" % (fresh, name)
        return stop

    def note_victory(self, obs):
        """The main quest is done: the game shows its ending. First the slides
        that tell what became of every town, then (after a last scene played
        in the game itself) a movie and the credits, and the main menu. That
        is what the game was played for: the ending is left to play, nothing
        is pressed, and when it is over the run ends."""
        before = self.prev_obs if self.prev_obs and self.prev_obs.get("in_game") else None
        if not self.state.get("victory"):
            won = {"step": self.state["step"], "wall_time": time.strftime("%Y-%m-%d %H:%M:%S")}
            if before:
                won.update({"date": before["time"]["date"], "day": before["time"]["days_played"] + 1, "level": before["player"].get("level"),
                            "xp": before["player"].get("xp"), "place": before["map"].get("name") or before["map"]["file"]})
            self.state["victory"] = won
            self.journal.record(dict(won, type="victory"))
            self.log("\nTHE GAME IS WON: the main quest is done%s. The game shows its ending." % (
                " on game day %d (%s), at level %s" % (won["day"], won["date"], won["level"]) if before else ""), "green")
            self.state["history"].append({"step": self.state["step"], "mode": obs.get("mode"), "action": "(the game)", "result": GAME_WON, "effects": [], "ok": True})
            self.pilot_show([GAME_WON])
            self.save_state()
        minutes = float((self.cfg.get("victory") or {}).get("watch_minutes", 15))
        until = time.time() + minutes * 60
        shot_at = time.time() - 12  # the first picture once the screen has faded in
        shots = 0
        credit_shots = 0
        last_picture = None
        mode = obs.get("mode")
        while time.time() < until:
            try:
                # The game stands still between commands: "wait" is what lets the ending play. Nothing is pressed.
                self.bridge.call("wait", ms=3000, timeout=40)
                mode = self.bridge.observe(map=False, timeout=20).get("mode")
            except bridge_module.BridgeError:
                # A movie may keep the game from answering for a while.
                if self.process is not None and self.process.poll() is not None:
                    break
                time.sleep(3)
                continue
            if mode not in ("endgame", "credits"):
                break
            # The slides are worth a picture each; of the credits a few are enough.
            due = time.time() - shot_at >= 20
            if due and shots < 30 and not (mode == "credits" and credit_shots >= 3):
                shot_at = time.time()
                path = self.album("the ending" if mode != "credits" else "the credits", shot="ending_%02d" % (shots + 1))
                if path:
                    with open(path, "rb") as stream:
                        picture = stream.read()
                    if picture == last_picture:
                        self.album_drop(path)  # the same slide still: one picture of it is enough
                    else:
                        last_picture = picture
                        shots += 1
                        credit_shots += 1 if mode == "credits" else 0
        self.bridge.drain()
        if mode in ("map", "dialog", "combat") and not getattr(self, "last_movie", False):
            # The slides are over and the game goes on for its last scene.
            self.log("  the slides of the ending are over; the game goes on for its last scene", "green")
            self.need_strategy = ("THE MAIN QUEST IS DONE and the game has shown the slides of its ending. What is left is the game's last scene: "
                                  "play it to its end (a conversation: hear it out), nothing else is worth doing now.")
            return
        self.stop_reason = "the main quest is done: the game is won (decision %d%s)" % (
            self.state["victory"]["step"], ", game day %d" % self.state["victory"]["day"] if self.state["victory"].get("day") else "")

    def pulse(self, obs):
        """A line of numbers for the story of the game told afterwards (where,
        when, how strong): written when the day, the map or the level changes,
        and every tenth decision. No model sees it."""
        if not obs.get("in_game"):
            return
        player = obs["player"]
        clock = obs["time"]
        key = (clock["days_played"], obs["map"]["file"], obs["map"].get("level"), player.get("level"))
        last = getattr(self, "pulse_last", None)
        if last is not None and last[0] == key and self.state["step"] - last[1] < 10:
            return
        self.pulse_last = (key, self.state["step"])
        world = obs.get("worldmap") or {}
        self.journal.record({"type": "pulse", "step": self.state["step"], "day": clock["days_played"] + 1, "date": clock["date"], "hour": clock.get("hour"),
                             "mode": obs.get("mode"), "map": obs["map"]["file"], "map_level": obs["map"].get("level"), "name": obs["map"].get("name"),
                             "town": obs["map"].get("town") or world.get("town_here"), "wx": world.get("x"), "wy": world.get("y"),
                             "hp": player.get("hp"), "max_hp": player.get("max_hp"), "level": player.get("level"), "xp": player.get("xp"),
                             "caps": player.get("caps"), "karma": player.get("karma"), "water": obs.get("vault_water_days_left"),
                             "party": sorted(critter["name"] for critter in obs.get("critters", []) if critter.get("party_member") and not critter.get("dead"))})

    def album(self, why, obs=None, shot=None):
        """A picture of the game's screen kept in the run folder, for the story
        of the game told afterwards. No model sees it."""
        settings = self.cfg.get("album") or {}
        taken = self.state.get("album", 0)
        if not settings.get("enabled", True) or taken >= int(settings.get("max", 400)):
            return None
        name = "step_%05d_%s.png" % (self.state["step"], shot or re.sub(r"[^a-z0-9]+", "_", why.lower()).strip("_")[:40] or "shot")
        path = os.path.join(self.run_dir, "album", name)
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            self.bridge.screenshot(path)
        except (OSError, bridge_module.BridgeError):
            return None
        self.state["album"] = taken + 1
        record = {"type": "album", "step": self.state["step"], "file": name, "why": why}
        if obs and obs.get("in_game"):
            record.update({"day": obs["time"]["days_played"] + 1, "date": obs["time"]["date"], "place": obs["map"].get("name") or obs["map"]["file"],
                           "map": obs["map"]["file"]})
        self.journal.record(record)
        return path

    def album_drop(self, path):
        """Takes a picture out of the album again (the same screen twice)."""
        try:
            os.remove(path)
        except OSError:
            return
        self.state["album"] = max(0, self.state.get("album", 1) - 1)
        self.journal.record({"type": "album_dropped", "step": self.state["step"], "file": os.path.basename(path)})

    def album_step(self, obs, effects):
        """What is worth a picture: a place seen for the first time, a new
        level, a quest taken or done, a death. One picture a decision."""
        if "YOU DIED" in effects:
            return self.album("death", obs)
        if not obs.get("in_game"):
            return
        mark = next((effect for effect in effects if any(word in effect for word in ALBUM_MARKS)), None)
        if mark:
            return self.album(mark, obs)
        if obs.get("mode") == "map" and not obs["combat"].get("active"):
            place = place_key(obs["map"]["file"], obs["map"].get("level", 0))
            seen = self.state.setdefault("album_places", [])
            if place not in seen:
                seen.append(place)
                return self.album("first time at %s" % (obs["map"].get("name") or obs["map"]["file"]), obs, shot="place_" + re.sub(r"[^a-z0-9]+", "_", place.lower()))

    def note_game_over(self, obs):
        """Vault 13 ran out of water: the game ended by itself, with nobody
        killed, and is back at the main menu. Counted like the deaths of one
        place: a save loaded after it has the same little time on it, so the
        same end soon comes again. Returns True when the run stops."""
        ended = self.state.setdefault("game_overs", [])
        ended.append(self.state["step"])
        limit = int((self.cfg.get("deaths") or {}).get("stop_after_same_place", 3))
        before = self.prev_obs if self.prev_obs and self.prev_obs.get("in_game") else None
        last = self.state["history"][-1]["action"] if self.state["history"] else "?"
        seen = "?"
        if before:
            seen = "%s %s at %s, the count at %d day(s)" % (before["time"]["date"], render.clock(before["time"]["hour"]),
                                                             before["map"].get("name") or before["map"]["file"], before.get("vault_water_days_left", 0))
        report = self.death_report(obs, name="gameover", heading="GAME OVER at decision %d: Vault 13 ran out of water (the time limit of the game). "
                                   "Time number %d in this game%s. Last seen in the game: %s. The action under way: %s." % (
                                       self.state["step"], len(ended),
                                       " (earlier at decisions %s)" % ", ".join(str(step) for step in ended[:-1]) if len(ended) > 1 else "", seen, last))
        self.journal.record({"type": "game_over", "step": self.state["step"], "cause": "water", "count": len(ended), "last_seen": seen, "action": last, "report": report})
        self.log("\nGAME OVER: Vault 13 ran out of water - the time limit of the game. Time number %d. Last seen in the game: %s. Report: %s" % (
            len(ended), seen, report or "(not written)"), "red")
        newest = self.saves.newest()
        self.need_strategy = (
            "GAME OVER: Vault 13 ran out of water. This is the time limit of the game, not a fault of the last action (%s): the days ran out while "
            "it was under way (last seen: %s), the game showed its ending and went back to the main menu. Nobody died. load_game brings a save "
            "back with the time it was made at%s. From a save, only something that fits into the water left can work: read VAULT 13 WATER and "
            "TRAVEL TIME before any trip or rest. If nothing fits any more, say so plainly in the assessment." % (
                last, seen, " (the newest: %s)" % newest.get("where", "?") if newest else ""))
        stop = limit > 0 and len(ended) >= limit
        if stop:
            self.log("  that makes %d times - the game is stopped for analysis" % len(ended), "red")
            self.stop_reason = ("Vault 13 ran out of water %d times (the time limit of the game) - stopped for analysis: the saves of this run have "
                                "too little time left on them; a resume loads the latest one" % len(ended))
        return stop

    def death_report(self, obs, place_name="?", deaths_here=(), name="death", heading=None):
        """Everything needed to see why the character died (or the game
        ended), in one file."""
        path = os.path.join(self.run_dir, "%s-step-%d.txt" % (name, self.state["step"]))
        lines = [heading or "THE CHARACTER DIED at decision %d, at %s. Death number %d in this place%s." % (
            self.state["step"], place_name, len(deaths_here),
            " (earlier ones at decisions %s: see their death-step files)" % ", ".join(str(step) for step in deaths_here[:-1]) if len(deaths_here) > 1 else ""), ""]
        newest = self.saves.newest()
        if newest:
            lines.append("Latest save: decision %d (%d before this), %s, made because: %s" % (
                newest["step"], self.state["step"] - newest["step"], newest.get("where", "?"), newest.get("why", "?")))
        lines += ["Last advice (%s, at decision %d): %s" % (self.state.get("advice_role", "strategist"), self.state["advice_step"], self.state["advice"]), "",
                  "THE LAST ACTIONS (oldest first):"]
        for entry in self.state["history"][-14:]:
            lines.append("  %d [%s] %s -> %s" % (entry["step"], entry["mode"], entry["action"], entry["result"]))
            for effect in entry.get("effects") or []:
                lines.append("        effect: " + effect)
            for message in entry.get("messages") or []:
                lines.append("        game: " + message)
        try:
            with open(path, "w") as stream:
                stream.write("\n".join(lines) + "\n")
        except OSError:
            return None
        return path

    def search_body(self, body_id):
        """Walks up to a body and takes what it carries: (ok, text)."""
        ctx = {"bridge": self.bridge, "obs": self.bridge.observe(), "cfg": merge(self.cfg, self.cfg["combat"]), "world": self.world,
               "log": lambda text: self.log(text, "red"), "saves": self.saves, "state": self.state, "people": self.people, "knowledge": self.knowledge}
        try:
            outcome = tools.execute("search", {"id": body_id}, ctx)
        except bridge_module.BridgeError:
            raise
        except Exception as exc:
            return False, "FAILED: %s" % exc
        return outcome.ok, outcome.text

    def housekeeping(self, obs, what, done):
        """Notes something code did on its own between the models' decisions
        and looks at the game again. Returns the fresh observation."""
        if not done:
            return obs
        text = "; ".join(done)
        self.log("HABITS (%s): %s" % (what, text), "green")
        self.state["history"].append({"step": self.state["step"], "mode": "map", "action": "(code) %s" % what, "result": text[:500], "effects": [], "ok": True})
        self.state["history"] = self.state["history"][-90:]
        self.journal.record({"type": "habits", "step": self.state["step"], "what": what, "done": done})
        self.pilot_show(["(%s) %s" % (self.words("code"), line) for line in done])
        fresh = self.observe()
        self.last_obs = fresh
        self.bridge.drain(keep=END_EVENTS)
        return fresh

    # ----- one step

    def step(self):
        self.hand_over()
        obs = self.observe()
        self.last_obs = obs
        effects = self.settle(obs)
        self.route.observe(obs, effects, self.state["step"])
        if medic.counted(obs) is not None:
            self.state["count_seen"] = {"step": self.state["step"], "place": obs["countdown"].get("place"), "seconds_left": obs["countdown"]["seconds_left"]}
        if "YOU DIED" in effects:
            # Whoever did it is still there, and will do it again.
            self.people.fight_over(obs, died=True, asked=bool(self.was_fighting and combat._fight.get("asked_for")))
            self.strength_over(obs, died=True)
        if "YOU DIED" in effects and self.note_death(obs):
            # Dying again and again in one place is no accident: it is looked
            # into before the game goes on.
            self.was_fighting = False
            self.fight = None
            self.prev_obs = obs
            return
        if GAME_OVER_WATER in effects and self.note_game_over(obs):
            self.prev_obs = obs
            return
        if GAME_OVER_SCRIPT in effects and self.note_lost_game(obs):
            self.prev_obs = obs
            return
        if GAME_WON in effects or obs.get("mode") in ("endgame", "credits") or (self.state.get("victory") and obs.get("mode") == "main_menu"):
            self.note_victory(obs)
            self.prev_obs = obs
            return
        self.pulse(obs)
        self.album_step(obs, effects)
        self.spend_skill_points(obs)

        fighting = bool(obs.get("in_game") and obs["combat"].get("active"))
        known, strongholds = self.strength.enemy_ground(self.state)
        for entry in self.people.enemies:
            if entry.get("sticky") and entry.get("map"):
                known.setdefault(entry["map"], set()).add(entry.get("name"))
        combat.ENEMY_PLACES = known
        combat.ENEMY_TOWNS = strongholds
        if fighting and not self.was_fighting:
            combat.new_fight(self.walk_goal_now())
            marches.fight_started(self.state, obs)
            self.strength.fight_started(obs, near=((self.state.get("marches") or {}).get("fight") or {}).get("near", ""))
            names = self.fight_started(obs)
            self.bestiary.record_fight(names)
            self.log("COMBAT: starts (%s)" % (", ".join(sorted(set(names))) or "?"), "red")
        if fighting:
            self.fight_seen(obs)
            self.strength.fight_seen(obs)
        if not fighting and self.was_fighting:
            self.log("COMBAT: over, HP %d/%d" % (obs["player"]["hp"], obs["player"]["max_hp"]) if obs.get("in_game") else "COMBAT: over", "red")
            # Those who attacked and were left alive behind are enemies now.
            self.people.fight_over(obs, died=not obs.get("in_game"), fled=bool(combat._fight.get("flee")), asked=bool(combat._fight.get("asked_for")))
            # An ambush on the road that was lost: its country is walked in
            # short marches from now on.
            shunned = marches.fight_over(self.state, self.cfg, died=not obs.get("in_game"), fled_on_odds=bool(combat._fight.get("fled_on_odds")))
            if shunned:
                self.log("ROAD: " + shunned, "yellow")
                self.journal.record({"type": "marches", "step": self.state["step"], "shun": self.state["marches"]["shun"][-1]})
            self.strength_over(obs, died=not obs.get("in_game"))
            review.fight(self.state, lost=not obs.get("in_game") or bool(combat._fight.get("flee")))
            # The strategist is asked only about fights that cost something.
            if self.fight_ended(obs, effects):
                self.need_strategy = "combat is over: draw conclusions"
            else:
                self.log("  (a fight without losses - the strategist is not asked)", "dim")
            # What a player does next without thinking: weapon, bodies.
            obs = self.housekeeping(obs, "after the fight", habits.after_fight(
                self.bridge, obs, self.cfg, self.search_body, lambda text: self.log(text, "green")))
        self.was_fighting = fighting

        # Health between fights is looked after by code.
        if not fighting and obs.get("in_game") and obs["mode"] == "map":
            cared = medic.care(self.bridge, obs, self.cfg, self.state.setdefault("medic", {}), lambda text: self.log(text, "green"))
            if cared:
                text = "; ".join(cared)
                self.log("HEALING: " + text, "green")
                self.state["history"].append({"step": self.state["step"], "mode": "map", "action": "(code) healing", "result": text[:500], "effects": [], "ok": True})
                self.journal.record({"type": "medic", "step": self.state["step"], "done": cared})
                self.pilot_show(["(%s) %s:" % (self.words("code"), self.words("healing"))] + cared)
                obs = self.observe()
                self.last_obs = obs
                self.bridge.drain(keep=END_EVENTS)

        # The best armor carried is the one worn - unless the character has
        # on what somebody of this level looks for: robes put on to pass for
        # a Child of the Cathedral are clothes worn on purpose, and for a
        # whole rehearsal code took them off again at every decision.
        worn = next((item for item in (obs.get("player") or {}).get("inventory", []) if item.get("equipped") == "armor"), None)
        if not fighting and not (worn is not None and worn.get("pid") in self.knowledge.looked_for(obs)):
            obs = self.housekeeping(obs, "armor", habits.dress(self.bridge, obs, self.cfg, lambda text: self.log(text, "green")))

        # A town reached at night is asleep: the morning is waited for, once
        # for every map come to (the start of a run counts as coming).
        if not fighting and obs.get("in_game") and obs["mode"] == "map":
            place = place_key(obs["map"]["file"], obs["map"].get("level", 0))
            if self.night_checked != place:
                self.night_checked = place
                obs = self.housekeeping(obs, "night in a town", habits.wait_for_morning(self.bridge, obs, self.cfg, lambda text: self.log(text, "green")))

        # Books that teach a skill are read as soon as they are in the bag.
        if not fighting and obs.get("in_game") and obs["mode"] == "map":
            read = medic.study(self.bridge, obs, self.cfg, lambda text: self.log(text, "green"))
            if read:
                text = "; ".join(read)
                self.log("BOOKS: " + text, "green")
                self.state["history"].append({"step": self.state["step"], "mode": "map", "action": "(code) reading skill books", "result": text[:500], "effects": [], "ok": True})
                self.journal.record({"type": "books", "step": self.state["step"], "read": read})
                self.pilot_show(["(%s) %s" % (self.words("code"), line) for line in read])
                obs = self.observe()
                self.last_obs = obs
                self.bridge.drain(keep=END_EVENTS)

        # Saves are made the way a person makes them: at a milestone, and
        # otherwise only when the last one is old.
        if not fighting and self.saves.auto(obs, self.milestones):
            self.bridge.drain(keep=END_EVENTS)  # the game's own words about saving belong to no action
        self.milestones = []

        # A character described in the configuration is built without asking.
        design = self.cfg.get("character")
        if obs["mode"] == "character_select" and isinstance(design, dict) and not self.state.get("character_tried"):
            self.state["character_tried"] = True
            outcome = tools.create_character({"bridge": self.bridge, "obs": obs, "cfg": self.cfg}, design)
            self.log("CHARACTER FROM THE CONFIGURATION: " + outcome.text, "magenta")
            self.state["history"].append({"step": self.state["step"], "mode": "character_select", "action": "(code) character from the configuration",
                                          "result": outcome.text[:500], "effects": [], "ok": outcome.ok})
            self.journal.record({"type": "character", "step": self.state["step"], "ok": outcome.ok, "result": outcome.text})
            self.prev_obs = obs
            return

        # Combat turns are played by code - but for a fight that stands still
        # with no move left for the code: its turns are the pilot's, until
        # somebody is hit again.
        if obs["mode"] == "combat" and fighting and self.cfg["combat"]["played_by"] != "model" and not combat.still_stalled(obs):
            if self.fight is not None:
                self.fight["turns"] += 1
            hp_before = obs["player"]["hp"]
            done = combat.play_turn(self.bridge, self.cfg["combat"], lambda text: self.log(text, "red"))
            if self.bridge.call("ping").get("human"):
                self.prev_obs = obs
                return
            if combat.stalled():
                self.log("THE FIGHT STANDS STILL: the code has no move left in it - the pilot plays its turns", "bold")
                self.need_strategy = ("the fight stands still: nobody has struck a blow for many turns, and the code could neither call the fight off nor "
                                      "leave the map. The pilot plays the turns of this fight now - say how to get out of it")
            self.state["history"].append({"step": self.state["step"], "mode": "combat", "action": "(code) combat turn %d" % obs["combat"].get("turn", 0),
                                          "result": "; ".join(done)[:500] or "nothing to do", "effects": [], "ok": True})
            self.pending = self.state["history"][-1]
            self.journal.record({"type": "combat_turn", "step": self.state["step"], "turn": obs["combat"].get("turn"), "hp": hp_before, "actions": done})
            self.pilot_show(["(%s) %s:" % (self.words("code"), self.words("turn") % obs["combat"].get("turn", 0))] + [str(line)[:200] for line in done])
            self.panel(status=self.status_text())
            self.prev_obs = obs
            return

        when = ""
        if obs.get("in_game"):
            when = " | %s (%s) | HP %d/%d | %s %s" % (obs["map"].get("name", "?"), obs["map"]["file"], obs["player"]["hp"], obs["player"]["max_hp"],
                                                       obs["time"]["date"], render.clock(obs["time"]["hour"]))
        self.log("\n== step %d | screen: %s%s" % (self.state["step"] + 1, obs["mode"], when), "bold")
        if obs["mode"] == "dialog" and obs.get("dialog"):
            self.log_dialog(obs)

        reason = self.strategy_reason(obs, effects)
        idle = self.stuck(obs)
        if self.args.strategist != "off" and review.due(self.state, self.cfg, obs) and self.long_look(obs):
            pass
        elif idle and self.escalate(obs, idle):
            pass
        elif reason and self.args.strategist != "off":
            self.ask_strategist(obs, reason)

        if fighting and obs["mode"] == "combat" and self.fight is not None:
            self.fight["turns"] += 1

        # For the person watching: a new line of a conversation stays on the
        # screen for a moment before it is answered.
        if obs["mode"] == "dialog" and obs.get("dialog"):
            line = (obs["dialog"].get("reply") or "", obs["dialog"].get("node"))
            if self.reply_seen[0] != line:
                self.reply_seen = (line, time.time())
        thought, call, reply = self.ask_pilot(obs)
        if obs["mode"] == "dialog" and call["name"] == "say":
            remaining = tools.show_ms(self.cfg, "reply_ms") / 1000.0 - (time.time() - self.reply_seen[1])
            if remaining > 0:
                time.sleep(min(remaining, 10.0))
        action_text = "%s(%s)" % (call["name"], ", ".join("%s=%s" % (key, json.dumps(value, ensure_ascii=False)) for key, value in sorted(call["args"].items())))
        self.log("PILOT (%s, %.1fs): %s" % (self.pilot.model, reply.seconds, thought or "-"), "yellow")
        self.log("  action: " + action_text, "yellow")
        self.pilot_show([thought, "> " + action_text])
        if obs.get("in_game") and not self.hud_state["enabled"]:
            self.bridge.call("note", text=ascii_only(self.words("note_pilot") + action_text)[:200])

        self.note_walk_goal(call, obs)
        dialog_choice = None
        if call["name"] == "say" and obs.get("dialog"):
            chosen = next((option for option in obs["dialog"].get("options", []) if option["n"] == call["args"].get("option")), None)
            if chosen:
                dialog_choice = (obs["dialog"], chosen)
                self.state["talk"].append("You: " + chosen["text"].lstrip("* ").strip())
                self.log("  said: \"%s\"" % chosen["text"].lstrip("* ").strip(), "yellow")

        ctx = {"bridge": self.bridge, "obs": obs, "cfg": merge(self.cfg, self.cfg["combat"]), "world": self.world, "log": lambda text: self.log(text, "red"),
               "saves": self.saves, "state": self.state, "people": self.people, "knowledge": self.knowledge}
        guarded = self.owned_container(call, obs)
        aimed = self.aimed_at(call, obs)
        crime = self.crime(call, obs)
        # A trip to a town that is not the next stop of the route is not made.
        off_route = self.route.travel_refusal(call["args"], obs, self.state["step"]) if call["name"] == "travel_to" else None
        self.last_aimed = aimed
        self.last_deed = call["name"]
        if off_route is not None:
            outcome = tools.Outcome(False, off_route[0])
            self.route_refused = off_route[1]
            self.need_strategy = ("the pilot ordered a trip to %s, but ROUTE says the next stop is %s. Settle it in \"route\": either the stop stands - then tell the "
                                  "pilot what to do towards it - or it changes, and then \"change\" must name the fact that makes %s pointless or impossible now" % (
                                      off_route[1], self.state["route"]["to"], self.state["route"]["to"]))
        elif (obs["mode"] == "elevator" and obs.get("in_game") and obs["combat"].get("active") and combat.fleeing()
              and (call["name"] in ("cancel", "close_screen") or (call["name"] == "press_key" and str(call["args"].get("key", "")).lower() in ("escape", "esc")))):
            # The code ran here from a fight it would lose; the lift is the way out of it.
            outcome = tools.Outcome(False, "REFUSED BY CODE: the fight is still on right outside this lift, and the character ran here to get out of it. "
                                           "Closing the panel puts it back among the enemies. press_key a floor number now; heal on the floor you arrive at.")
        elif aimed is not None and aimed[0] in self.state["owned"] and not (render.way_off(aimed[1]) or combat.way_off(aimed[1])):
            # Its owner has already said no: a further try starts a fight.
            outcome = tools.Outcome(False, "REFUSED BY CODE: #%d %s has an owner who will not have it touched. Trying again makes them attack, and the whole "
                                           "town with them. Leave it for good and go on with something else." % (aimed[1]["id"], aimed[1]["name"]))
        elif crime is not None:
            outcome = tools.Outcome(False, crime)
        elif (aimed is not None and call["name"] in ("pick_up", "search") and aimed[1].get("kind") == "item"
              and aimed[1].get("weight", 0) > obs["player"].get("carry_max", 10 ** 6) - obs["player"].get("carry_weight", 0)):
            # Known before trying: the game would only say "maximum weight".
            heavy = aimed[1]["weight"]
            outcome = tools.Outcome(False, "REFUSED BY CODE: #%d %s weighs %d lbs%s. It cannot be picked up; there is nothing to take from it either. Go on with something else." % (
                aimed[1]["id"], aimed[1]["name"], heavy, " - it is furniture, not loot" if heavy >= render.FURNITURE_LBS else ", more than the character has free"))
        elif aimed is not None and call["name"] in ("pick_up", "search") and aimed[0] in self.state["out_of_reach"]:
            outcome = tools.Outcome(False, "REFUSED BY CODE: #%d %s cannot be had (too heavy to carry, or no way to it): that was found out before. "
                                           "Leave it and go on with something else." % (aimed[1]["id"], aimed[1]["name"]))
        else:
            try:
                outcome = tools.execute(call["name"], call["args"], ctx)
            except bridge_module.BridgeError:
                raise
            except Exception as exc:  # a bad argument from the model must not end the run
                outcome = tools.Outcome(False, "FAILED: %s" % exc)
            if call["name"] == "pick_up" and outcome.ok and aimed is not None:
                # What was left on the ground and is taken again is no longer left behind.
                spare.picked_up(self.state, obs, aimed[1])
            if guarded is not None and outcome.ok and "take:" not in outcome.text:
                player = obs["player"]
                if player.get("carry_weight", 0) < player.get("carry_max", 10 ** 6) * 0.95:
                    # Things inside and nothing taken: somebody is watching it.
                    self.hands_off(guarded[0], guarded[1], outcome.text)
                    outcome.text += (" NOTHING WAS TAKEN: this container has an owner who will not allow it. Leave it alone for good - "
                                     "another try makes them attack, and the whole town with them.")
            if aimed is not None and "cannot pick up that item" in outcome.text:
                # Too heavy: as a rule furniture that only counts as an item.
                free = obs["player"].get("carry_max", 0) - obs["player"].get("carry_weight", 0)
                if aimed[0] not in self.state["out_of_reach"]:
                    self.state["out_of_reach"] = (self.state["out_of_reach"] + [aimed[0]])[-300:]
                outcome = tools.Outcome(False, "FAILED: #%d %s cannot be picked up: it weighs more than the %d lbs the character has free (most likely furniture). "
                                               "It is struck off the list; do not try it again." % (aimed[1]["id"], aimed[1]["name"], free))
            if aimed is not None and hands_off_said([outcome.text], call["name"]) and not (render.way_off(aimed[1]) or combat.way_off(aimed[1])):
                self.hands_off(aimed[0], aimed[1], outcome.text)
                outcome.text += " SOMEBODY SAID HANDS OFF: never touch #%d %s again - the next try makes them attack." % (aimed[1]["id"], aimed[1]["name"])
        self.log("  result: " + outcome.text, None if outcome.ok else "red")
        self.pilot_show(more="= " + outcome.text[:400])

        if not outcome.ok and self.bridge.call("ping").get("human"):
            # The person took the game over in the middle of this step: it
            # is not the pilot's failure, and nothing is recorded for it.
            self.log("  (decision interrupted: a person took the game over)", "dim")
            self.prev_obs = obs
            return

        # Somebody who will not talk is not asked a third time. Whether this
        # was such a refusal is judged at the next look at the game, when
        # what the person said is known (see `refusal`).
        self.refused = None
        if call["name"] == "talk" and not outcome.ok and "did not start" in outcome.text and obs.get("in_game"):
            person = next((critter for critter in obs.get("critters", []) if critter["id"] == call["args"].get("id")), None)
            if person is not None:
                self.refused = ("%s|%s" % (place_key(obs["map"]["file"], obs["map"].get("level", 0)).split("/")[0], person["name"]), person["name"],
                                int(obs["time"].get("hour", 1200)))

        # A thing no path leads to is not offered for the taking again.
        if not outcome.ok and call["name"] in ("search", "pick_up", "go_to", "use_skill") and obs.get("in_game") and ("no path" in outcome.text or "could not get to" in outcome.text):
            wanted = call["args"].get("id")
            thing = next((item for item in obs.get("objects", []) + obs.get("critters", []) if item["id"] == wanted), None)
            if thing is not None:
                # Twice: the first failure may be a door that only has to be opened.
                key = "%s|%s" % (place_key(obs["map"]["file"], obs["map"].get("level", 0)), thing.get("tile"))
                fails = self.state.setdefault("reach_fails", {})
                fails[key] = fails.get(key, 0) + 1
                if fails[key] >= 2 and key not in self.state["out_of_reach"]:
                    self.state["out_of_reach"] = (self.state["out_of_reach"] + [key])[-300:]

        if outcome.note:
            self.state["notes"] = (self.state["notes"] + [outcome.note])[-12:]
        if outcome.ask_strategist:
            self.need_strategy = "the pilot asks: " + str(call["args"].get("question", ""))[:200]

        self.state["step"] += 1
        entry = {"step": self.state["step"], "mode": obs["mode"], "action": action_text, "result": outcome.text[:500], "effects": [], "ok": outcome.ok,
                 "why": thought[:160], "place": self.place_name(obs)}
        if dialog_choice:
            entry["dialog_choice"] = dialog_choice
        self.state["history"].append(entry)
        self.state["history"] = self.state["history"][-90:]
        review.decision(self.state, review.where(obs, self.route.town_of(obs)), call["name"], outcome.ok)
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
            self.log("LOOP GUARD: the same action has failed %d times in a row - the next failure ends the game." % warn_after, "red")
        elif self.state["fail_count"] > warn_after:
            self.stop_reason = "loop guard: %d failed tries of the same action (%s)" % (self.state["fail_count"], key)

        self.prev_obs = obs
        if self.state["step"] % 5 == 0:
            self.log("  cost: " + self.cost_line(), "dim")
        self.save_state()

    # ----- main loop

    def play(self):
        self.start_game()
        signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            while self.stop_reason is None:
                if self.args.steps and self.state["step"] >= self.args.steps_until:
                    self.stop_reason = "step limit (%d)" % self.args.steps
                    break
                self.step()
        except KeyboardInterrupt:
            self.stop_reason = "stopped by the user"
        except llm.BudgetExceeded as exc:
            self.stop_reason = "budget: %s" % exc
        except (llm.ModelError, bridge_module.BridgeError) as exc:
            if self.state.get("victory"):
                # The last movie and the credits can keep the game from answering: the game was won all the same.
                self.stop_reason = "the main quest is done: the game is won (decision %d); the run ended while the ending played (%s)" % (
                    self.state["victory"]["step"], exc)
            else:
                self.stop_reason = "error: %s" % exc
        finally:
            self.finish()

    def finish(self):
        self.log("\nEND: %s" % self.stop_reason, "bold")
        self.log("Cost: " + self.cost_line())
        try:
            obs = self.bridge.observe(map=False)
            if obs.get("in_game") and obs["mode"] == "map" and not obs["combat"].get("active"):
                ok, text = self.saves.write("end of the run", obs)
                self.log("Save at the end: %s" % ("ok" if ok else text), "dim")
        except Exception:
            pass
        try:
            if self.bridge.call("ping").get("human"):
                self.args.keep_game = True
                self.log("The game stays open because a person is playing. To bring the models back: %s --attach --resume %s" % (os.path.join(ROOT, "play-ai.sh"), self.run_dir), "bold")
        except Exception:
            pass
        self.journal.record({"type": "end", "reason": self.stop_reason, "cost": self.pool.usage()})
        self.save_state()
        self.log("Decision log: %s" % os.path.join(self.run_dir, "decisions.log"))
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
    parser.add_argument("--hud", choices=["on", "off"], help="the panel beside the game picture with the strategist's advice and the pilot's action (default: as left last time; F8 in the game window)")
    parser.add_argument("--language", metavar="NAME", help="language of the models' texts and of the panel, e.g. English or Polish (default from config)")
    parser.add_argument("--advice", choices=["on", "off"], help="while a person plays (F9), the strategist keeps giving advice, to the person (default from config: on)")
    parser.add_argument("--memory", choices=["on", "off"], help="memory between games: on = lessons, creature journal and maps are shared by all games; off = this game starts from nothing and keeps its own (default from config)")
    parser.add_argument("--strategist-model", metavar="NAME", help="model for the strategist: a name from \"models\" in the config, optionally NAME:effort")
    parser.add_argument("--pilot-model", metavar="NAME", help="model for the pilot (both can also be changed during the game with switch-model.sh)")
    args = parser.parse_args()

    run = Run(args)
    args.steps_until = run.state["step"] + args.steps
    run.play()


if __name__ == "__main__":
    main()
