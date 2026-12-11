# Fallout Community Edition

Fallout Community Edition is a fully working re-implementation of Fallout, with the same original gameplay, engine bugfixes, and some quality of life improvements, that works (mostly) hassle-free on multiple platforms.

There is also [Fallout 2 Community Edition](https://github.com/alexbatalov/fallout2-ce).

> **This branch (`llm-players`)** adds a way for language models to play the game: a remote-control bridge inside the engine and a Python program in which one model advises and another one acts. See [LLM players](#llm-players). Everything else is the original project.

## Installation

You must own the game to play. Purchase your copy on [GOG](https://www.gog.com/game/fallout) or [Steam](https://store.steampowered.com/app/38400). Download latest [release](https://github.com/alexbatalov/fallout1-ce/releases) or build from source. You can also check latest [debug](https://github.com/alexbatalov/fallout1-ce/actions) build intended for testers.

### Windows

Download and copy `fallout-ce.exe` to your `Fallout` folder. It serves as a drop-in replacement for `falloutw.exe`.

### Linux

- Use Windows installation as a base - it contains data assets needed to play. Copy `Fallout` folder somewhere, for example `/home/john/Desktop/Fallout`.

- Alternatively you can extract the needed files from the GoG installer:

```console
$ sudo apt install innoextract
$ innoextract ~/Downloads/setup_fallout_2.1.0.18.exe -I app
$ mv app Fallout
```

- Download and copy `fallout-ce` to this folder.

- Install [SDL2](https://libsdl.org/download-2.0.php):

```console
$ sudo apt install libsdl2-2.0-0
```

- Run `./fallout-ce`.

### macOS

> **NOTE**: macOS 10.11 (El Capitan) or higher is required. Runs natively on Intel-based Macs and Apple Silicon.

- Use Windows installation as a base - it contains data assets needed to play. Copy `Fallout` folder somewhere, for example `/Applications/Fallout`.

- Alternatively you can use Fallout from MacPlay/The Omni Group as a base - you need to extract game assets from the original bundle. Mount CD/DMG, right click `Fallout` -> `Show Package Contents`, navigate to `Contents/Resources`. Copy `GameData` folder somewhere, for example `/Applications/Fallout`.

- Or if you're a Terminal user and have Homebrew installed you can extract the needed files from the GoG installer:

```console
$ brew install innoextract
$ innoextract ~/Downloads/setup_fallout_2.1.0.18.exe -I app
$ mv app /Applications/Fallout
```

- Download and copy `fallout-ce.app` to this folder.

- Run `fallout-ce.app`.

### Android

> **NOTE**: Fallout was designed with mouse in mind. There are many controls that require precise cursor positioning, which is not possible with fingers. Current control scheme resembles trackpad usage:
> - One finger moves mouse cursor around.
> - Tap one finger for left mouse click.
> - Tap two fingers for right mouse click (switches mouse cursor mode).
> - Move two fingers to scroll current view (map view, worldmap view, inventory scrollers).

> **NOTE**: From Android standpoint release and debug builds are different apps. Both apps require their own copy of game assets and have their own savegames. This is intentional. As a gamer just stick with release version and check for updates.

- Use Windows installation as a base - it contains data assets needed to play. Copy `Fallout` folder to your device, for example to `Downloads`. You need `master.dat`, `critter.dat`, and `data` folder. Watch for file names - keep (or make) them lowercased (see [Configuration](#configuration)).

- Download `fallout-ce.apk` and copy it to your device. Open it with file explorer, follow instructions (install from unknown source).

- When you run the game for the first time it will immediately present file picker. Select the folder from the first step. Wait until this data is copied. A loading dialog will appear, just wait for about 30 seconds. The game will start automatically.

### iOS

> **NOTE**: See Android note on controls.

- Download `fallout-ce.ipa`. Use sideloading applications ([AltStore](https://altstore.io/) or [Sideloadly](https://sideloadly.io/)) to install it to your device. Alternatively you can always build from source with your own signing certificate.

- Run the game once. You'll see error message saying "Could not find the master datafile...". This step is needed for iOS to expose the game via File Sharing feature.

- Use Finder (macOS Catalina and later) or iTunes (Windows and macOS Mojave or earlier) to copy `master.dat`, `critter.dat`, and `data` folder to "Fallout" app ([how-to](https://support.apple.com/HT210598)). Watch for file names - keep (or make) them lowercased (see [Configuration](#configuration)).

## Configuration

The main configuration file is `fallout.cfg`. There are several important settings you might need to adjust for your installation. Depending on your Fallout distribution main game assets `master.dat`, `critter.dat`, and `data` folder might be either all lowercased, or all uppercased. You can either update `master_dat`, `critter_dat`, `master_patches` and `critter_patches` settings to match your file names, or rename files to match entries in your `fallout.cfg`.

The `sound` folder (with `music` folder inside) might be located either in `data` folder, or be in the Fallout folder. Update `music_path1` setting to match your hierarchy, usually it's `data/sound/music/` or `sound/music/`. Make sure it match your path exactly (so it might be `SOUND/MUSIC/` if you've installed Fallout from CD). Music files themselves (with `ACM` extension) should be all uppercased, regardless of `sound` and `music` folders.

The second configuration file is `f1_res.ini`. Use it to change game window size and enable/disable fullscreen mode.

```ini
[MAIN]
SCR_WIDTH=1280
SCR_HEIGHT=720
WINDOWED=1
```

Recommendations:
- **Desktops**: Use any size you see fit.
- **Tablets**: Set these values to logical resolution of your device, for example iPad Pro 11 is 1668x2388 (pixels), but it's logical resolution is 834x1194 (points).
- **Mobile phones**: Set height to 480, calculate width according to your device screen (aspect) ratio, for example Samsung S21 is 20:9 device, so the width should be 480 * 20 / 9 = 1067.

In time this stuff will receive in-game interface, right now you have to do it manually.

## LLM players

Two language models play Fallout together. The **strategist** reads the situation and gives advice; the **pilot** follows it by calling one tool per decision (walk there, talk to him, pick this dialog line). Code does everything that needs precision or speed: it finds routes, opens doors, plays combat turns, spends skill points. The game is frozen whenever a model is thinking, so slow models are not at a disadvantage.

By default the models never look at the screen. What they know is read straight from the engine: the character, the inventory, every creature and object on the map with distances and hit chances, the rooms of the map and how doors connect them, dialog options with their requirements, a merchant's goods and prices.

```
 strategist model            pilot model
   (advice, plan)           (one tool call)
         \                      /
          agent/play.py  ---------------  journal, notes, bestiary, map memory
                |
        JSON lines over TCP (127.0.0.1)
                |
   src/game/agent_bridge.cc  inside the game: observes, pauses, executes
```

### Requirements

- macOS. This has been developed and run on Apple Silicon only. The bridge is compiled out on Windows. On Linux it should compile, but the launcher in `agent/bridge.py` expects the macOS application bundle, and nothing has been tried there.
- Your own copy of Fallout (see [Installation](#installation)), CMake and Ninja to build, and `innoextract` if you start from the GOG installer.
- Python 3. The player uses the standard library only.
- An API key for the models. The default configuration uses [Verda Inference](https://inference.verda.com), which serves an OpenAI-compatible API.

### Setup

1. Put the game data into `game/`, so that `game/MASTER.DAT`, `game/CRITTER.DAT` and `game/DATA` exist. From the GOG installer:

   ```console
   $ brew install innoextract
   $ innoextract --gog -d game setup_fallout_*.exe
   ```

2. Build the game and copy the application next to the data. `./start.sh` does both when `game/` has no application yet, and then starts the game for a human player.

   ```console
   $ cmake -B build -G Ninja -DCMAKE_BUILD_TYPE=RelWithDebInfo -DCMAKE_POLICY_VERSION_MINIMUM=3.5 \
       "-DCMAKE_CXX_FLAGS=-ftrivial-auto-var-init=zero -fno-strict-aliasing -fwrapv -fno-delete-null-pointer-checks"
   $ cmake --build build
   $ cp -R "build/Fallout Community Edition.app" game/
   ```

   The extra compiler flags matter. The engine is decompiled code and in places relies on behaviour that current compilers treat as undefined. One such place crashed the game in combat when built with Apple clang 21; that one is fixed, and the flags guard against others. `CMAKE_POLICY_VERSION_MINIMUM` is needed with CMake 4.

3. Save the API key in `agent/.verda-key` (the file is ignored by git), or set `VERDA_INFERENCE_API_KEY`.

4. Optional but recommended: build the offline knowledge base. It takes a few minutes.

   ```console
   $ python3 agent/knowledge_build.py
   ```

   This writes `agent/knowledge/dialogs.json` (for every dialog option in the game: what it requires and what the script behind it may do, found by reading the script bytecode; where the script rolls a skill or a stat and goes one of two ways, the roll and both ways) and `agent/knowledge/maps.json` (an atlas: where the exits of each map lead, who lives there, what is locked). The models get both as part of the situation.

### Playing

```console
$ ./play-ai.sh                      # new game, plays until stopped
$ ./play-ai.sh --steps 50           # stop after 50 decisions
$ ./play-ai.sh --resume agent/runs/20261206-085515
```

The program starts the game itself, prints where the log is, and plays. Press Ctrl+C in that terminal to stop: the game is saved (when the character stands on a map and is not fighting) and the run can be continued later with `--resume`. While the models play, the keyboard and mouse in the game window are ignored (except the keys F8, F9 and F11 and the buttons of the side panel, see below), the intro movies are skipped, and the game keeps running when its window is not in front.

A weak or lost connection does not end a game. When a model cannot be reached (no network, a busy service, a connection that goes silent, an answer cut off half-way) the player waits and asks again, for as long as it takes; the game stands still meanwhile and the log says `CZEKAM NA MODEL`. The role can be given to another model while it waits (see below). Only errors that waiting cannot fix, such as a wrong key or an unknown model, end the run, and the game is saved first.

| Option | Meaning |
|---|---|
| `--steps N` | Stop after N decisions of the pilot. Default: no limit. |
| `--resume RUN_DIR` | Continue an earlier run: its notes, plan, counters and saved game. |
| `--strategist-model NAME`, `--pilot-model NAME` | Which model plays which role (see [Models](#models-and-switching-them-during-a-game)). |
| `--memory on\|off` | Memory between games (see [What is remembered](#what-is-remembered)). Default from the configuration: on. |
| `--hud on\|off` | The panel beside the game picture (see [The side panel](#the-side-panel)). Default: as it was left last time. |
| `--language NAME` | Language of the models' texts and of the panel, for example `English` or `Polish`. Default from the configuration: English. |
| `--combat code\|model` | Who plays combat turns. Default `code`. |
| `--strategist off` | The pilot plays alone. |
| `--strategist-every N` | Ask the strategist at least every N actions. |
| `--screenshots none\|pilot\|strategist\|both` | Also send a picture of the screen. Default `none`; slow, and never used in combat. |
| `--frames` | Save a PNG of the screen at every step. |
| `--no-ascii-map` | Leave the text map of the surroundings out of the situation. |
| `--attach`, `--keep-game`, `--port` | Connect to a game that is already running in agent mode; leave the game running at the end; bridge port (default 47113). |
| `--config FILE` | Another configuration file instead of `agent/config.json`. |

Do not run two games from the same `game/` folder at once. The engine keeps the state of every visited map as a file in `game/DATA/MAPS`, and a second game there overwrites the files of the first. `knowledge_build.py` avoids this by starting its game in a throwaway folder with its own copy of the application. A game started with `SDL_VIDEODRIVER=dummy` (and `SDL_AUDIODRIVER=dummy`) opens no window at all and draws in memory: that is how scripted checks through the bridge can run without anything showing up on the screen.

### Taking the game over yourself

Press **F9** in the game window and the game is yours: it stops pausing, the keyboard and mouse work as in a normal game, and the models wait. Press F9 again to give it back. The window title says who is playing. From a terminal the same is done with `./control.sh human` and `./control.sh llm`; that takes a second or two, because the running player has to pick the request up.

While you play, the strategist can keep watching and tell you what it would do next. Its advice appears in the side panel (with the panel hidden: in the game's message window, on the map screen) and in the log, when the scene changes and every half a minute otherwise. This is a switch: `human_play.advice` in the configuration, `--advice on|off` at start, or `./control.sh advice on|off` during the game.

When the game comes back, the player looks at the state again, notes in the history that a person played and for how long, and asks the strategist to reconsider the plan. A decision that was in the making when you took over is dropped. If you stop the player (Ctrl+C) while you are playing, the game stays open; `./play-ai.sh --attach --resume RUN_DIR` connects the models to it again.

### The side panel

The game window is wider than the game: a panel on the right shows what the two models are doing, so that nothing is drawn over the game picture and it stays readable in a conversation, a trade or a fight. The upper part holds the strategist's latest advice and plan, the lower part the pilot's last decision (its one-sentence reason, the tool call, the result and the effects) or what code did in a combat turn. The line at the bottom gives the step, place, hit points and game time, and says which model is thinking while the game stands still.

| In the game window | Does |
|---|---|
| **F8** | Shows or hides the panel; the window goes back to its normal width. |
| **F11**, or the **[-] [+]** buttons in the panel's corner | Letter size, five steps. The buttons work with the mouse while the models play; while you play the mouse belongs to the game, so use the key (it goes round: after the biggest comes the smallest). |
| **F9** | Takes the game over, or gives it back. |

The panel's width is `hud.width_percent` of the game picture (30 by default, cut down when the screen has no room for it), the starting letter size `hud.font_size`. What you choose in the window is remembered in `agent/hud.json` for the next game. From a terminal: `--hud on|off` at start, `./control.sh hud on|off` and `./control.sh hud +` or `-` during a game.

The text is written with one of the game's own fonts. Those have no Polish letters, so the panel draws them itself: the plain letter with its mark added. Other accented letters appear as `?`.

### Following a run

Every run gets a folder `agent/runs/<date-time>/`:

| File | Content |
|---|---|
| `decisions.log` | The readable log: every question to the strategist, every decision of the pilot, the result and its effects; in a conversation also what the person says, the options with their notes and the words said. `agent/runs/latest.log` always points at the newest one. |
| `journal.jsonl` | The same as data, one JSON object per line, with model names, token counts and seconds. |
| `state.json` | Plan, notes, recent history and counters; what `--resume` continues from. |
| `game.log` | Output of the game process. |
| `album/` | Pictures of the game's screen at the moments worth keeping: a place seen for the first time, a new level, a quest taken or done, a death, the ending. For telling the story of a game afterwards; no model sees them. |

The log is in English whatever the `language` setting: `STRATEGIST` and `PILOT` head what each model said, with `assessment`, `advice`, `plan`, `action`, `result` and `effects` under them; `COMBAT` a fight and its turns, `fight check` the check before a fight, `LEVEL-UP`, `HEALING` and `BOOKS` treatment and skill books handled by code, `HABITS` armor put on, a weapon readied or bodies searched by code, `LESSON FOR LATER` a new lesson, `MODEL CHANGE`, `A PERSON IS PLAYING` a person has taken the game over, `STRATEGIST FOR THE PERSON` advice for that person, `THE MODELS PLAY AGAIN` the game given back, `WAITING FOR MODEL` a model that does not answer, `GAME SAVED` and `GAME LOADED`, `STUCK` no progress for a while, `ESCALATION` the stronger model's answer to that, `ENEMY` and `FRIEND` a change in the lists of people, `PANEL` the side panel was changed in the window, `THE CHARACTER DIED` (the run stops at the third death in one place), `LOOP GUARD`, `END`. Every decision starts with a line `== step N | screen: ...`. What the models write (advice, plan, notes, lessons) and the words in the side panel follow the `language` setting, English by default.

### What is remembered

Four things are learned while playing: `lessons.json` (conclusions the strategist drew, see below), `bestiary.json` (how fights against each kind of creature went), `world.json` (maps visited and their rooms) and `dialogs_seen.json` (what dialog lines turned out to do: every answer a line got, with how often).

Memory between games is a switch: `memory_between_runs` in the configuration, or `--memory on|off`. On, the four files live in `agent/knowledge/` and every game reads and extends them, so a new game starts with what earlier ones found out. Off, a game starts knowing nothing from earlier games and keeps its own four files in its run folder; resuming that run continues with them.

**Lessons.** After a fight that cost something (hit points, a stimpak, many turns, a kind of enemy met for the first time, a death) the strategist gets a report of the fight and is asked what should be done differently next time. It can also add a lesson at any other moment, for example that a door never opens. Lessons are shown to both models from then on, the ones about the creatures and the place in front of the character first. A lesson said again is counted as confirmed instead of being stored twice. One game holds at most `per_run` lessons (20): past that its own oldest unconfirmed lesson makes room for its newest, not what earlier games learned - a game in trouble writes a lot, and most of it about its own trouble (35 lessons in 205 decisions of one such game pushed half of the memory out). A lesson with a `by` field is one written by hand after a stop was looked into and the cause measured; it is never thrown out and is shown before the others, marked with its author. Fights that cost nothing are not reported, and the strategist is not asked about them at all.

### Saved games

The player saves the way a careful person does, not after every action. Code saves at a milestone (a place seen for the first time in this game, a quest done, a new level), before something that may go badly (a fight the safety check allows but does not like, picking a pocket), and otherwise only when the last save has become old. A milestone is skipped while enemies are in sight or the character is badly hurt, and nothing is saved twice within a few decisions; the numbers are under `saves` in the configuration. The pilot still has `save_game`, but a save made a moment ago is not repeated.

Three slots are used in turn (`saves.slots`), so the newest save never replaces the only one. `load_game` takes the newest; `load_game` with `back=1` or `back=2` takes an older one, for the case where the newest leads straight back into the same death. The models see the list as `SAVED GAMES`. When a run is stopped the game is saved once more, and `--resume` loads that save.

After a save has been loaded the way is walked a second time, and what lies behind was lost once already. From then on every place (a map, a level of it) that this line of play has no save in is saved on arrival, as soon as `risky_gap_steps` decisions have passed since the load; a place whose save could not be made on arrival (too soon, a fight, badly hurt) is saved a little later, while the character is still there. Without this a death beyond a hard passage (a guard passed on a lucky roll) threw the character back in front of it every time. The age of the last save is counted from the last save or load, whichever is later. Loading an older save with `back` gives up the line of play the newer ones were made in: the loaded one becomes the latest, so that the next plain `load_game` does not land in the given-up line, and the given-up ones are marked `GIVEN UP` in the list and are the first to be written over.

### Watching

The player acts faster than a person can follow, so some things are slowed down on purpose (`watch` in the configuration): a new line of a conversation stays on the screen for a moment before it is answered, the cursor travels to the chosen answer and rests on it before it is taken, and what is offered in a trade lies on the tables with the cursor on the offer button before the deal is made. `"enabled": false` removes all of these pauses.

### Models and switching them during a game

`agent/config.json` lists the available models under `models` and the default roles under `roles`. Three are set up: `glm` (GLM-5.4, usually 15 to 60 seconds per answer), `kimi` (Kimi K3.1 Pro, 2 to 3 seconds at low reasoning effort) and `deepseek` (DeepSeek V4.1 Flash, 1 to 5 seconds without reasoning). Any of them can play either role.

There is a third, optional role, `escalation`: a stronger (and usually slower) model that is asked only when the game is stuck. The player counts decisions that brought no progress: no experience, no quest change, no new place, no new item, no line of a conversation heard for the first time. After `stuck.after_steps` of them in a row (15 by default) that model gets the situation with a longer history and is asked to name the obstacle and propose a different approach. Its advice replaces the strategist's, both models keep seeing it until something moves, and it gets as many decisions again before the question is repeated. There is a second way to be stuck: busy, with nothing to show for it. After `stuck.no_gain_steps` decisions (80) without experience, a quest taken or finished, or a new place, the same model is asked to judge the plan itself: what the team is fixed on, whether it can be had here at all, and what to do instead. (One game spent 370 decisions in the Hub looking for ammunition that no trader there sold, talking all the while, which the first check took for progress.) Without an `escalation` entry in `roles`, or with `stuck.enabled` false, nobody is asked. Unlike the two regular roles, this question does not wait for ever: when the stronger model cannot be reached for `stuck.patience_seconds` (300), the game goes on with the usual strategist.

```console
$ ./switch-model.sh                          # who plays what, and the models to choose from
$ ./switch-model.sh strategist deepseek
$ ./switch-model.sh pilot kimi:high          # with a reasoning effort: none, low, high, max
$ ./switch-model.sh swap                     # the two change places
$ ./switch-model.sh escalation glm           # who is asked when the game is stuck
```

This works while a game is running: the choice is stored in `agent/roles.json`, and the player reads it again before every question to a model. The change is noted in the log. The settings of a model can also be edited in `config.json` during a game, and a new entry under `models` can be used right away.

A model entry needs `model`, `api` and `base_url`. `api` is `openai` for any endpoint that speaks the OpenAI chat completions format with streaming and tool calls, or `anthropic` for the Messages format (written but not tried against a live endpoint). Optional: `max_tokens`, `reasoning_effort`, `forced_tools: false` for models that reject `tool_choice: "required"`, `api_key_file` or `api_key_env` for a key of its own, `stall_seconds` (how long a streamed answer may stay silent before the call is made again, default 45) and `patience_seconds` (give up after this long without an answer; default 0, never), prices per million tokens (`usd_per_mtok_in`, `usd_per_mtok_out`) and budgets (`budget_usd`, `budget_tokens`). Prices are zero and budgets are off by default, so the log counts tokens but shows no cost.

### Who does what

Every question to a model is a conversation of its own: the models remember nothing between two questions except what the program shows them again. For the strategist that is its current plan and notes, its own last six pieces of advice with the reason it was asked each time, the last ten actions with the pilot's stated reason, result and effects, and a digest of the last sixty actions (where the character went, what it did how often, which very same action it repeated, and what all of it brought), so that going round in circles is visible to the one who can stop it.

**The strategist** gets the situation as text, the journal about the creatures in sight, the maps visited and the atlas, a checklist of what is left in the town, a warning when the character is not fit for the road, the conversation so far, recent actions with their effects, and its own plan and notes. It answers with a short assessment, advice for the next steps, a plan, and notes to keep. It is asked at the start, when the screen or the map changes, at every new line of a conversation, after a failed action, after a fight, a level-up or a quest change, when its advice is a few actions old, and when the pilot asks for it.

**The pilot** gets the same situation plus the advice, and calls exactly one tool. The tools depend on the screen:

| Screen | Tools |
|---|---|
| Map | `go_to`, `go`, `talk`, `use`, `search`, `pick_up`, `use_skill`, `use_item`, `use_item_on`, `equip`, `reload_weapon`, `holster_weapon`, `draw_weapon`, `examine`, `steal`, `order_companion`, `give_item`, `take_item`, `request_fight`, `rest`, `sneak`, `wait`, `save_game`, `load_game`, `write_note`, `ask_strategist` |
| Conversation | `say`, `barter` |
| Trade | `trade`, `stop_trading` |
| Pickpocket | `take`, `plant`, `close_screen` |
| World map, town map | `travel_to`, `enter_location`, `write_note`; `choose_entrance`, `back_to_world_map` |
| Menus | `new_game`, `load_game`, `take_character`, `create_character`, `confirm`, `cancel`, `close_screen`, `press_key` |
| Combat, with `--combat model` | `attack` (optionally aimed at a body part, or the weapon's second mode), `go_to`, `use_item`, `equip`, `reload`, `end_turn`, `end_combat` |

**Code** does the rest:

- **Fights.** The pilot asks for a fight with `request_fight`. Code simulates it a few hundred times and allows it only when winning is more likely than dying. The fight is weighed the way it will be fought: a gun that fires bursts fires them, a shot is aimed at the eyes or the head when the skill carries it, and the rounds for the gun are counted (weighed as plain single shots, a character with a submachine gun was given no chance against three guards it then beat six times out of six). Then it plays every turn: picks the weapon, holds fire when the hit chance is poor, aims at a body part or fires a burst when that promises more damage, never fires a burst with a companion or a bystander in the spray, lights and throws a flare at a target in the dark, uses stimpaks. The weapon in hand is changed in the middle of a fight only when it cannot be used or another one is clearly better, and at most twice, because every change costs action points.
- **Fights nobody asked for.** An ambush on the road or an attack in a town does not pass that check, so code weighs the odds again at the start of each of its turns, counting those on the enemy's side who will notice the fight (see *Who is in a fight*). When dying is more likely than winning it stops fighting and runs, turn after turn. Where to: the way off the level the pilot was walking to when the fight broke out (the pilot chose it knowing the plan), else the nearest way off that does not lead through the enemy: a way out of the map, a ladder, stairs, an elevator; its door is opened and walked through. Ways the floor leads to are tried first: the nearest ladder as the crow flies may stand behind a wall. Stepping onto the exit ends the fight. It turns round only if the odds stay clearly good for two turns. During a fight a way out is planned over the whole map, not only as far as the game's own path finder reaches, to a thing as well as to a hex; an order to walk that the game takes and that moves nothing is a failed one, and the next way is tried (the game takes an order to walk to a thing it sees no way to and then does not move: a flight for a ladder behind a wall stood still for thirteen turns that way, without a shot, until the character was dead). A lift reached in the middle of a fight opens its panel with the fight still on: both models are told so, and closing the panel is refused while the code is running from that fight - the floor key is the way out. A character with nowhere to run stands and fights, and does not run blind again in that fight: on a level whose only way out is an elevator the old flight ran away from the nearest enemy, in circles, shooting only when its back was to a wall (five deaths in six tries of one real case; running for the elevator, or standing and shooting, both came through six times out of six).
- **Who is in a fight.** One rule for the list of easy fights, the check before a fight that is asked for, and the odds during a fight: the enemy and everybody on its side within five hexes for each point of its Perception. That is the game's own rule for who joins when somebody is hit (for a creature turned that way; walls do not count), and the bridge reports each creature's Perception as `pe`. Counted three different ways before, a pair of mole rats was offered as free experience while the fight itself was against five. Measured in the sewers of Necropolis, four fights: counted 2, 6, 6 and 3; in the fight after four turns 1, 6, 3 and 4.
- **Free experience.** A fight against a weak opponent costs nothing and pays in experience. `EASY FIGHTS HERE` lists the creatures on the map that belong to nobody (the hostile ones, and animals and monsters not on the side of anybody one can talk to) which the safety check rates as all but riskless, with the experience they give, and the models are told to take them before leaving the map. Such fights are fought hand to hand, so no ammunition goes into them.
- **Ammunition.** The game counts an ammunition item in boxes; the state shows the rounds in all of them (`10mm JHP: 48 rounds in 2 boxes`). Shown as `x2` it was read as two rounds, and a team with a hundred rounds refused every fight for want of ammunition.
- **Loot.** The models are told that what belongs to nobody is theirs: `THINGS TO TAKE HERE` lists, on every map, the containers with something inside, the things lying on the ground and the bodies not searched, nearest first, with the weight carried. Where nobody lives, locked containers and things behind locked doors are on the list with a note to pick the lock; where people live they are left off, and so is whatever no door leads to. They are to take all of it before leaving the map, keep what is useful and sell the rest. A container can have an owner, and the game shows it only when it is tried: the search takes nothing although things are inside, and the owner says so. Code then strikes the container off the list and refuses every further try, because a repeated one makes the owner attack and the town with them. (That is how a character died in Shady Sands on the day the list was added: the strategist judged "it is not a shop" and the pilot tried the same bookcase three times.) A thing no path led to twice is dropped from the list as well, so a sealed room is not tried forever. Code takes things without the game's loot screen, so the picture alone would not show it: every time something goes into the bag a line appears in the game's own message window, `Taken: 1x Knife, 24x 10mm AP` for what was picked up or found and `Received: ...` for what a trade, a conversation or a theft brought (`say_items` in the configuration).
- **Crimes.** In a town a locked door or box is somebody's. Code refuses to pick a lock when a townsperson is near or in the same room; anything somebody says "hands off" about is struck off and never touched again (words about taking count only after a search or a pick-up, and a way off the level is never struck off: see *Lifts*); a container that is somebody's and that its people can see is refused before the first touch (below); and a fight with townspeople that was not asked for is not fought at all: the character runs for the exit at once. That holds on the map of a town only, where guards arrive whom the odds do not count: a gang met on the road can be talked to as well, and those of it that have not attacked yet are not hostile yet, so it once passed for a town (see *Status and limits*). Nor is a place of known enemies a town that turns on the character (people who attacked on sight before, kept on the enemies list): a fight with them that is as good as won is fought like any other. (A character died in the Hub picking the lock of a bank door on the advice of the stronger model: the owner warned once, then attacked, and a police officer killed it with one shot.)
- **Watched containers.** Some owners give no warning. In Necropolis the ghouls' bookcases and dressers run a script (`stuff`) that raises an alarm for a few seconds when one is opened, and every ghoul who sees the character in that time attacks, the rest of the place with him. The bridge therefore reports, for a container that runs a script, the script's name and who would see somebody at it: living people who are not of the party, within their eyesight (five hexes per point of Perception, whichever way they face) and with a clear line to a hex beside it. While there is such a watcher code refuses search, use and use_skill on the container, leaves it off the loot list and shows it to the models as WATCHED; with nobody alive in sight it is an ordinary container again. (A character died twice this way in Necropolis, each time on the advice to search a bookcase with a ghoul two hexes from it.)
- **The end of the game.** When the main quest is done the game shows its ending: slides that tell what became of every town, a last scene played in the game, a movie and the credits. The program writes the win down (`victory` in the journal: the day, the level, the place), leaves the ending to play with nothing pressed, goes on playing when the game goes on for its last scene, and ends the run by itself with `the main quest is done` as the reason once the main menu is back (or after `victory.watch_minutes`). On the way the journal gets a `pulse` line of numbers whenever the day, the map or the level changes (place, hit points, level, experience, money, water), and `album/` gets its pictures: what a story of the game needs afterwards.
- **Deaths.** One death can be bad luck: the models load a save and play on, and are told from then on where they have died. Three deaths on the same map (`deaths.stop_after_same_place`) are no accident: the run ends, so that the cause can be looked into before the same mistake is made a fourth time. Every death writes `death-step-N.txt` in the run folder with the last actions, what the game said, the last advice and the latest save. `--resume` loads that save, and the deaths the run was stopped for count as looked into: they stay in the record and in what the models are told, and the next stop comes after three new ones in that place (the models are told how many count, so that they do not take the next death there for the end of the game).
- **Conversations and hidden rolls.** In this game many lines of a conversation are decided by a roll the player never sees: the script rolls a skill (most often Speech) or a stat and the talk goes one way or the other. Shown as a line with one known answer, such a line looks safe after it passed once and useless after it failed once; a guard whose every peaceful line is a roll killed a character three times that way. So the note on an option says it: `DECIDED BY A HIDDEN ROLL of your Speech skill at -20: 37% chance now`, then what they answer when it passes and when it fails, whether the talk ends there, whether it is said in anger and whether a timer of theirs starts (a person who lets the character pass may think again half a minute later). The chance is worked out from the character as it is now. After a line the roll the game really made is among its effects (`HIDDEN ROLL behind that line: ... it FAILED`), and the memory of a line that was answered in more than one way, or that the script decides by a roll, gives every answer with how often it came and says that each time was a new roll. The models are told that such a line is a gamble with the same chance every time, that a conversation moves only through the listed options (there is no other way out of it), and that a talk ending on a threat is followed by an attack: for a few decisions after a conversation its last lines stay in the state, because the screen that follows does not show them. The log shows every line of a conversation: what the person says, the options with their notes, the words the pilot said.
- **Lines decided by what is carried.** Some lines go one way with an item in the bag and another without it: that is how a quest is handed in. The scripts say which item, so the note says it: `DECIDED BY WHAT YOU CARRY: Brotherhood Tape - you do NOT have it now`, then what follows with it and without it. A game had that tape in the bag, did not know it for the proof a gatekeeper had asked for (he speaks of "something from the ruins", the models looked for a "holodisk"), went back for it into the most radioactive place of the game and died there three times. Twelve lines of the game are decided this way; another 129 places are marked as depending on an item without both ways being known.

- **What a conversation leads to.** The note on an option looks one line ahead. A task or a gift often lies three or four lines further on, behind a line that sounds like small talk, and a first offer is often made once. So the note also says what the conversation can come to within four lines of the option (a variable of the game set, an item handed over, experience) and by which lines: `further on this may come: sets find_lost_initiate = 1, after 'Thanks, what about some high-tech weapons?' > 'I really need some better firepower.' > 'Sure. What's the problem?'`. It is read from the same analysis of the scripts as the rest of the notes; a line shows in the game only when its conditions hold, so the note says "may". (A game took leave of a man of the Brotherhood with "Thanks a lot, bye" two lines before the task whose reward is the best armor of the game, and never saw the offer again.)
- **The time limit.** Vault 13 has water for 150 days, and the game ends by itself at the midnight when the count reaches zero: an ending film, then the main menu, wherever the character is and with nobody dead. A walk between towns takes days (ten from the Hub to Vault 15), and nothing on the world map says so. The bridge therefore reports, on every screen of the game, how long the walk to each town takes from where the party stands and from that town on to Vault 13, counted the way the world map itself counts it (terrain, the Outdoorsman skill, the Pathfinder perk; random encounters are not in it), and both models see it as `TRAVEL TIME` under `VAULT 13 WATER`, each town with the way it lies from there (`The Glow 13.1 south-east`), with a mark on every town that cannot be reached, or cannot be come back from, in the time left. `travel_to` does not start a walk that takes longer than the water lasts (`water.refuse_hopeless_trips`). When the water does run out, the bridge sends a `game_over` event: the models are told what happened and that a loaded save has no more time on it than when it was made, `gameover-step-N.txt` is written, and the third such ending stops the run like three deaths in one place. The ending can come in the middle of a rest; the keys that close the Pip-Boy afterwards would then land on the main menu, where Escape leaves the program, so the bridge does not pass an Escape from the models to the main menu (in the second long game the game closed that way at the very moment the water ran out). (In the first long game the models spent 122 of 146 days walking between the Hub, Shady Sands and Vault 15, ran out of water on the road, took the main menu for a fault of `travel_to`, loaded the same save and walked again, six times in a row.)

- **The sea.** On the world map the game walks the party along a straight line and stops it where the line meets water; it never walks round, and an order to go on moves nothing. From the Cathedral the line to the Glow crosses a bay. So the bridge plans the walk itself: when the straight line is cut by the sea (the game's own walk mask, the same steps the game takes), it finds the shortest way round over land and sends the party to its corners one after another, the next as each is reached, until the place asked for; the world-map state says so while it lasts (`round_the_sea_to`), and a place no land leads to is refused in words. (A game sent to the Glow from the Cathedral ordered the walk 31 times in a row at the shore, each reported as done with twenty or thirty minutes of game time gone and the party a step further at most, until the models worked out a detour by way of Necropolis.)

- **Short marches.** On the world map the game rolls for an ambush when a full day of unbroken walking is done, with the table of encounters of the place the party stands on then, and it counts the day anew each time the world map is entered. A fight on the road is wanted where it can be won, so nothing is done about that until one is lost, by a death or by a flight on bad odds. The country that ambush was drawn from is then kept in the run, and from there on `travel_to` walks it in short marches: the bridge halts the party one step short of the day's roll in that country, code steps down onto the ground the party stands on and back (a camp, which costs no game time), and the walk goes on. Both models read where under `ROAD`. Elsewhere the road is walked as before. In the bridge: `travel` takes `shun` (the tables, as numbers), the world-map state carries `day_steps`, `day_len`, `encounter_table` and `camp_due`, and a map on the road its `encounter_table`. (A game was ambushed by patrols of five and six super mutants seven times in nine crossings of the country round the Military Base, with the odds given as win 0% to 2%, and its character died running from four of them.)
- **The course.** The strategist is asked at two decisions out of three, writes its plan anew every time and remembers nothing in between. In the second long game that was measured: the town it sent the character to changed about every ten decisions, a good third of those changes gave up a stop before it was reached, and the character made 136 trips between towns (three days each between the Hub, Junktown and Necropolis, a stay of nine decisions) until the water ran out. It knew the goal all along: from day 44 its notes said the chip was under Necropolis; on day 50 it stood there with 99 days of water, turned back after fifteen decisions and stayed away for 75 days. So the course is no longer part of the plan. `agent/route.py` keeps a `ROUTE` between the answers: the main task and the town where it is done, the next stop and what it is for. The strategist repeats or changes it in the `route` part of its answer, and code applies rules. `travel_to` goes to the next stop and to no other town (the pilot is refused, and the strategist is asked at once). Moving on from a stop that was reached wants a word on what came of it. Giving up a stop that was not reached, or moving the main task to another town, is a change of mind: it wants a reason and is taken only when it is still asked for two decisions later, or after the pilot was refused the trip, so that a failed action or one bad fight does not turn the character round. Moving on to a town that was a stop twice among the last six is asked for twice in the same way, and the strategist is shown what those visits brought. Before the town of the main task is left with the task undone, the model in the `escalation` role is asked whether it can still be done there (once for every stay); when it says yes, its advice gets fifteen decisions before leaving is on the table again. The bridge reports the walking time between every two towns, and `TIME` in the route counts the days: the walk by the route to the town of the main task and on to Vault 13, against the water left; the rest is what side work is paid with, and a stop that leaves no days for the main task is refused as long as going straight for it still fits. `STOPS SO FAR` shows the strategist where the team has been, what it came for and what it brought. Nothing here can end a game: a trip refused three times in a row is made, a loaded save or the stronger model's word frees the route, and every decision about it is written to the journal (`"type": "route"`).
- **Ways that say nothing.** Where an exit at the edge of a map leads is in the game's data, and the models are told (with the map's file, since every district of the Hub is called "Hub"). A ladder, a manhole or an elevator shaft moved by a script says nothing: its data names the level it stands on, or one that does not exist. Such a thing is shown as *where it leads is not known until it is used*, a ladder with the way it goes (*goes UP, not down*), and the first use is remembered by map and tile (object numbers change, even within one game): from then on the object carries `LEADS TO ...`, the map is listed with *ways you have used*, and when a thing stayed put the last word the game had about it is kept (`"The elevator shaft is not easily descended without a rope."`). This is part of the memory between games. After every change of map or level the strategist is told in so many words where the character is now, where it came from and by what; asked right after a change it used to describe the map it had just left. (In the second long game the character went up and down the one ladder of Vault 15 four times: the strategist took it for the way to level 2, then twice took the map it stood on for the other one.) One thing in the game's own data is worked around in the bridge: a script is loaded the first time something is asked of its object, and that first time only its opening code runs; the opening code of the Vault 15 shaft with a rope in it passes "use" on to the wrong procedure, so the first use did nothing but name the shaft and the second went down. A person clicks twice; the earlier game wrote the lesson that the shaft does not work. The bridge now loads the script of a thing before using it.
- **Lifts.** A lift has no button on the map. Its door only opens and shuts, and the panel with the floors comes up when the character steps on the floor of the car behind it, where a script waits; the game ties door and car together by distance alone (a lift door within 4 hexes). A person sees the open car and walks in. The models saw a door and used it, over and over, then tried repair, science and lockpick on it, and stood one hex short of the car. The bridge therefore reports, for a lift's door, the hexes of that script (`lift`), and on the panel its floors by their keys and where the car stands (`elevator`: not every lift counts from 1). `use` on such a door is the whole deed: code walks there, opens it if it is shut, steps into the car and waits for the panel; the door's line says so (`THE LIFT: use(id=47) does it all`), the panel reads `this lift has the floors '1', '2', '3' and the car stands at '3' now`, and both models are told that tools depend on the screen (`press_key` exists on a panel, `travel_to` on the world map), because the strategist kept advising tools the pilot did not have. Ways off a level that the cut list of objects does not reach are listed apart (`WAYS OFF THIS LEVEL farther than that list reaches`): a lift 52 hexes away was never in the list, and the level read as a dead end. (A game delivered the Water Chip to the Overseer and could not get off his level: 280 decisions, and two loads of an older save that each threw the delivery away.)
- **Exits and the town map.** A town has several maps, and its town map offers only the entrances the character has already walked into; a part not visited yet is reached on foot, through the exit of a neighbouring map. The models are told this rule, and every exit says what it is good for: `EXIT to the town map, which lists ONLY the entrance of this very map`, `EXIT to Junktown (JUNKKILL), NOT VISITED YET in this game`. An exit acts the moment it is stepped on, so a walk goes round every exit that is not its goal (the bridge plans the way, and cuts each leg handed to the game's own path finder short of an exit that leads elsewhere); when a place can only be reached across another exit the answer says so. (At Junktown the strategist sent the character out by the town-map exit to "choose the district with the shop": the way there crossed the strip of the world-map exit, so the character left the town, came back in through the town map, which had one entrance to offer, and stood where it had started.)
- **Night.** A town reached at night is shut: the gate of Junktown is closed, shops are closed, nobody talks, and the guard who has said "come back in the morning" fights whoever walks on (that is how Junktown was lost in the first long game). On coming to a map of a town where people live, between 19:00 and 06:00, code rests until morning before anything else (`habits.wait_for_morning`), unless resting is not possible there or the water of Vault 13 is all but gone.
- **People on the road.** The town checklist names the people not spoken to yet, but only in a town, and a model in a hurry walks past whoever it meets between towns. On a map that belongs to no town, people who can be talked to and do not attack (a merchant with guards, a caravan, a patrol, a scout) are listed as `PEOPLE MET ON THE ROAD` until each kind has been spoken to, or has refused, once at this meeting; the list is kept per meeting, since the same encounter map is used again with other people. The bridge reports who trades (the mark the game itself goes by when the trade button of a conversation is pressed): it is shown in that list and at the head of a conversation, so that barter is not tried where it cannot open. (In the second long game the character met a merchant with guards on the way to the Hub, carrying loot to sell and short of stimpaks; the strategist called it "a harmless transit map", left at once and wrote the lesson never to talk to such people. That merchant sells stimpaks for 88 caps; the Hub asks 145.)
- **Friends and enemies.** Code keeps two lists for the whole game and shows them to both models as `PEOPLE`. *Enemies* are people (not animals) who attacked the character or a companion and were left alive: the character died, ran, or left their map. In this game that is not forgiven with time, so they attack on sight on every later visit. The models are told to keep out of that map; the way in (a way out of a neighbouring map, an entrance on the town map) is refused once, and the same order given again is carried out; on such a map the town checklist and the loot list are withheld and the models are told to leave. An enemy is struck off when none of them is alive. *Friends* are the companions (with a note when one is no longer at the character's side, or dead) and whoever a conversation brought something from: a task, a reward, experience, a gift, healing. The lists belong to the saved game: loading an older save takes back what happened after it, except enemies who attacked unprovoked right after the character arrived (they attack on sight in any case) and enemies who turn up again after having been taken back. A fight that follows a conversation with the attacker at once is neither: the talk made it, however often it has happened, so he and those who fought at his side are taken back with the save every time (after the load he asks his question again; told to keep off his map, the models would never pass him). Who attacked whom comes from the game's own attack reports, so guards fighting somebody else next to the character do not end up on the list.
- **The wrong hour.** A conversation that does not start is held against a person only by day: the second such refusal crosses them off the list of people to talk to. At night (19:00-07:00), or when the person speaks of opening hours ("during business hours", "closed", "come back tomorrow"), nothing is counted: the models are told that the hour is wrong and to come back by day, and the town checklist keeps the person under *came at the wrong hour*. A trader who shuts the shop for the night is nobody's enemy and is on no list of enemies.
- **Explosives.** A blast does not tell the thrower from the target. The bridge reports how far a weapon's explosion reaches (`blast`: 2 hexes for grenades, 3 for rockets), and the combat code leaves such a weapon alone while the nearest enemy stands inside the blast or a hex from its edge; it is not counted when a fight is weighed and is never put in hand by habit after a fight.
- **The town before the road.** The models are told to take and finish every quest that is possible at their level and to explore a town fully before leaving it, since quests are the other source of experience, as long as the route shows days to spare; a walk to another town for side work is a stop of the route and is paid in days. `TOWN CHECKLIST` in the situation lists what is left: open quests, parts of the town and areas of the map not visited in this game, people not spoken to. `NOT FIT FOR THE ROAD` appears when stimpaks, ammunition or health are short, and `travel_to` then refuses once; asking again goes anyway.
- **Movement.** Routes are planned over the whole level, walked in legs, and the unlocked doors on the way are opened, one after another. A companion standing in a doorway is told to step aside. Nobody has to stand next to a person to talk: the game lets the player talk from up to eight hexes away with nothing solid in between, so where no floor leads next to a person (the Overseer of Vault 13 in his chair) `talk` and `go_to` end on the nearest such hex, after the usual way next to the person was tried. When no way is found the answer says why, so that the same way is not tried over and over, and it says no more than is known: somebody is standing in it (wait and try again), it is behind a locked door, a door refuses in the game's own words, or no floor leads there from the part of the map the character can walk, which another way into the map may still reach. Doors are listed in the state however far they are: the ways through a map are worked out from them, and one left out would read as a wall.
- **Level-ups.** Skill points and perks follow `skill_plan` and `perk_plan` from the configuration, and are taken at the first quiet moment on the map after the level is reached. The game hands the points out only when the character screen is opened, so the bridge reports how many levels are waiting (`levels_pending`) and code goes by that, not by its own count of the levels it has dealt with: after a save from before a level-up was loaded, the same level came a second time and was left untaken for 330 decisions.
- **Health between fights.** Cheapest cure first: the First Aid and Doctor skills (free, a little game time), an antidote when poisoned, RadAway when irradiated (as many doses as the count needs), then the same skills and, when one is badly hurt and there are stimpaks to spare, a stimpak for companions. Stimpaks for the character outside a fight and resting stay with the models, because they cost money or days.
- **Radiation.** The game keeps a count and says little about it. The count never falls by itself; RadAway takes 150 off, 25 at once and the rest over four hours, so a count seen falling on the road is medicine taken earlier (one conversation of the game treats radiation too, Dr. Lorri's in the Brotherhood, and the note on her line says so: `takes radiation off you`). The game looks at the count once a day, at midnight, and only after a new dose: 4 to 18 hours later a sickness strikes that takes points off the main stats for a week, and a stat that falls under 1 is death (for the character of that game, with a Strength of 5, that is a count of 1000; the bridge works it out for the character at hand). A game of models took the falling count for a cure by travel, RadAway for a medicine that does nearly nothing, and died of the sickness three times. So the bridge reports what the game holds (`rad` in the character: the resistance, whether a look is due and when, what RadAway already taken will still take off, how long Rad-X lasts, the last dose and where it came, what each level of the sickness would take from this character and from which count it kills, a sickness that waits to strike and whether it kills), and the state of both models has a `RADIATION` block made of it: what the count will be at midnight and what follows, how many RadAway doses would save the character and whether it carries them, and, once the game has decided a death, that only a save from before the dose helps. Where the place itself gives the dose (the Glow: by the minute, 1114 in one hour of rest on its first level) code takes two Rad-X at the first dose, which is full protection for a day, and spends no game time there: no First Aid or Doctor skill, no reading, no waiting for the morning, and a rest asked for by a model is refused. The maps where that happened are remembered in the run.
- **Habits.** Things a player does without thinking are done by code: the best armor carried is put on (rated by what it does against ordinary damage, not by armor class alone), and after a fight that was won, once nobody hostile is in sight, the best weapon goes back in hand, it is reloaded, and the bodies nearby are searched.
- **Skill books.** A book that teaches (Big Book of Science, Dean's Electronics, First Aid Book, Scout Handbook, Guns and Bullets) is read as soon as the character carries it and nobody hostile is in sight: it raises its skill for good and costs a few hours. A book that would teach nothing is left to be sold. In the first long run the models sold their only handbook unread.
- **Traders.** What a trader had is written down whenever the trade screen is seen, and shown to the models as `TRADERS SEEN` with prices, the trader's caps and what he does not sell at all. (In one game the character spent some 280 decisions in the Hub looking for ammunition, talking ten times to the same merchant who had none.)
- **Trade, rest, stealing.** The pilot says what to give and take, how long to rest, whose pockets to pick; code operates the screens. A trader gives no change, so code refuses an exchange that hands over much more than the price of what is taken (twice in one day the models gave away goods worth hundreds of caps for a handful, once because the trader had only 21 caps). For stealing it walks up from behind and shows the chance of being caught for each item.
- **Companions.** They are listed with their health, weapon and what they carry; `give_item` and `take_item` move things between them and the character, and they count in the odds of a fight. `order_companion` gives an order (leave, stay close, medium distance, keep distance, draw the best weapon, put weapons away): code leads the conversation with the companion to the line that means it. This game has no order to wait.
- **The character.** At the start the pilot takes one of the three ready-made characters or builds one with `create_character`: seven stats that add up to 40, three tag skills, up to two traits, a name. A character written into the configuration (`character`) is built without asking the models.
- **Safety.** When the same action fails five times in a row the pilot is warned, and the next failure ends the run. Doing the same thing repeatedly with no effect counts as failing.

### Settings of the player

`agent/config.json`, besides `models` and `roles`. Settings meant for one machine only go into `agent/config.local.json`, which is not in the repository and is laid over the main file, for example `{"language": "Polish"}`.

| Key | Meaning |
|---|---|
| `language` | Language the models write their advice and thoughts in, and of the words in the side panel. `English` by default; `Polish` is the other one the panel knows. |
| `memory_between_runs` | The switch for memory between games. |
| `lessons.after_fight` | `notable` (default: only fights that cost something are reported to the strategist), `always` or `never`. `fight_hp_share` and `fight_turns` say what counts as costly; `shown` and `max` limit how many lessons are shown and kept, `per_creature` how many from fights with one kind of creature, `per_run` how many one game may hold, `min_gap_steps` how many decisions must pass between two lessons that are not about a fight. |
| `deaths.stop_after_same_place` | End the run after this many deaths on the same map (default 3; 0 never). The game's own ending when Vault 13 runs out of water is counted the same way, all such endings together. |
| `habits.wait_for_morning`, `habits.night_from`, `habits.night_until` | Whether code rests until morning on coming to an inhabited town map at night, and what counts as night (default 1900 to 600; the game's own morning is 06:00). |
| `victory.watch_minutes` | How long the game's ending is left to play before the run ends anyway (default 15). |
| `album` | `enabled`, `max`: pictures of the screen kept in the run folder at the moments worth keeping (default on, at most 400 a run). |
| `water.refuse_hopeless_trips` | `travel_to` does not start a walk that takes longer than Vault 13 has water for (default on). |
| `route` | The course kept by code: `enabled`; `confirm_after` (a stop not reached is given up only when that is still asked for this many decisions later); `give_way_after` (a trip refused this often in a row is made anyway); `second_opinion` (ask the `escalation` model before the town of the main task is left with the task undone) and `opinion_holds` (decisions its "stay" holds for); `revisit_window`, `revisit_count` (a town that was a stop this often among so many last stops is gone back to only when asked for twice); `spare_days` (a stop is refused when it leaves fewer days than this beyond the walk the main task needs); `stops_shown`. |
| `crime_guard` | `enabled`, `radius`: code refuses to pick a lock in a town with somebody this near, and to touch a container its owners are watching. |
| `people` | `enabled`; `warn_again_after`: the way to an enemy's map is refused once, the same order within this many decisions goes through; `on_sight_within`: an unprovoked attack this soon after arriving on a map marks people who attack on sight (kept even when an older save is loaded); `after_talk_within`: a fight this soon after a conversation with the attacker was made by the talk (always taken back with the save); `friends_shown`, `enemies_shown`. |
| `trade` | `guard`: refuse exchanges that throw value away; `max_loss` (caps of value) and `max_loss_share` (of the price) say how much may be lost for want of change. |
| `character` | `null`: the models choose or build the character. Or a design to build: `name`, `special` (`ST`, `PE`, `EN`, `CH`, `IN`, `AG`, `LK`, adding up to 40), `tag_skills` (three), `traits` (up to two), `gender`, `age`. |
| `medic` | Health between fights: `enabled`, `first_aid_below` (share of hit points under which First Aid is tried), `antidote_above`, `radaway_above`, `doctor_for_injuries`, `heal_companions`, `companion_below`, `companion_stimpak_below`, `keep_stimpaks`, `retry_hours` (how long to leave a skill alone after the game refused it), `radx` and `radx_doses` (Rad-X taken by code in a radioactive place), `shield_spare_minutes` (how much longer the protection has to last for code to spend game time there). |
| `books.read` | Whether code reads skill books as soon as the character has them. |
| `habits` | `wear_best_armor`, `rearm_after_fight`, `loot_after_fight`, and for the last one `loot_radius` (hexes) and `loot_bodies` (how many at most). |
| `watch` | Pauses for a person watching: `reply_ms`, `dialog_ms`, `trade_ms`, `steal_ms`, `character_ms`, `enabled`. |
| `human_play` | While a person has taken the game over: `advice` (the strategist advises the person), `advice_every_s`, `advice_min_gap_s`. |
| `hud` | The side panel: `enabled`, `width_percent` (of the game picture), `font_size` (1 to 5). |
| `saves` | Saved games: `slots` (the game's slots used in turn, counted from 0, so `[7, 8, 9]` are the game's slots 8 to 10), `min_gap_steps` (a milestone is saved only when the last save is this many decisions old), `risky_gap_steps` (the same before a doubtful fight or a theft, and for a new place after a loaded save), `every_steps` (save anyway after this many), `model_min_gap_steps` (the pilot's own `save_game` is not repeated sooner), `fight_below` (a fight with a lower chance of winning counts as doubtful), `min_hp_share` (no milestone save when hurt worse). |
| `stuck` | `enabled`; `after_steps`: decisions without progress before the `escalation` model is asked; `no_gain_steps`: decisions without experience, a quest or a new place before it is asked about the plan; `talk_counts_for`: how long new lines of conversation count as progress after the last real gain; `patience_seconds`: how long failed tries to reach it go on before the game continues without it. |
| `strategist_every` | Ask the strategist when its advice is this many actions old. |
| `history_length` | How many recent actions the models are shown. |
| `combat.played_by` | `code` or `model`. |
| `combat.min_to_hit` | Below this hit chance code holds fire and closes in. |
| `combat.min_win_chance` | A fight is allowed only above this chance to win (and only when it is higher than the chance to die). |
| `combat.heal_below` | Use a stimpak below this share of hit points. |
| `combat.aimed_shots`, `combat.aim_min_to_hit`, `combat.crit_value` | Whether code aims at body parts, the lowest hit chance it accepts for that, and how much more a critical hit is worth. |
| `combat.burst` | `auto` or `never`. |
| `combat.easy_win`, `combat.easy_death`, `easy_fights.enabled` | What counts as an easy fight (at least this chance of winning, at most this chance of dying), and whether such fights are listed for the models. |
| `combat.save_ammo`, `combat.save_ammo_win`, `combat.save_ammo_death` | Whether enemies that can be beaten hand to hand with these odds are fought without a gun. |
| `combat.flee`, `combat.flee_death_chance`, `combat.flee_return_win` | Whether code runs from a fight it is likely to lose, how likely dying must be for that (and likelier than winning), and the chance of winning at which it turns back. |
| `marches.enabled`, `marches.camps_per_order` | Whether country where an ambush on the road was lost is walked in short marches, and how many camps one `travel_to` makes before the pilot is asked again. |
| `combat.flee_from_towns` | Run at once from a fight with townspeople that was not asked for (on the map of a town; a fight on the road goes by the odds). |
| `combat.weapon_switch_gain`, `combat.weapon_switches` | How many times better another weapon must be to change to it in a fight, and how many such changes a fight may have. |
| `road` | Fitness for a journey: `min_stimpaks`, `min_rounds` (for the gun with the most ammunition), `min_hp_share`, `warn_again_after` (decisions until `travel_to` refuses again), `enabled`. |
| `town_checklist.enabled` | Show the models what is left to do and see in the town. |
| `loot_list` | `enabled`: show the models what the map still holds for the taking; `shown`: how many entries at most. |
| `say_items` | `true`: write a line in the game's message window for everything that goes into the bag. |
| `combat.use_flares`, `combat.dark_below` | Throw a flare at targets darker than this. |
| `combat.fight_join_radius` | Enemies this close to the target are expected to join the fight. |
| `loop_guard.warn_after` | Identical failures before the warning. |
| `skill_plan`, `perk_plan` | Skill points per level and the order of perks. |
| `travel_leg_ms` | How long one leg of travel on the world map may take before the models are asked again. |

### The bridge

The engine side is `src/game/agent_bridge.cc` with its interface in `src/game/agent_bridge.h`; every hook elsewhere in the engine is marked `CE (agent)`. It is switched on only when the environment variable `FALLOUT_AGENT_PORT` is set. One correction of the original game, marked `CE`, came out of a game of the models: `item_drop_all` (the things of a body that rots away, or that a death leaves nothing of) skipped every second item and gave up at the first pile, and what it left was erased with the body. That is how the proof of a quest was lost in the Glow; everything is dropped now. The game then listens on `127.0.0.1:<port>` and exchanges one JSON object per line. While no command is running the game is paused and its clock stands still.

```
-> {"id": 1, "cmd": "observe"}
<- {"id": 1, "ok": true, "mode": "map", "player": {...}, "critters": [...], "objects": [...], "areas": [...], ...}
-> {"id": 2, "cmd": "move_to", "obj": 17}
<- {"id": 2, "ok": true, "cmd": "move_to", "mode": "map", "info": {"arrived": true, "remaining": 0}, "messages": [...]}
```

- **Looking:** `observe`, `examine`, `screenshot`, `map_survey`, `list_files`, `read_file`, `ping`.
- **Who plays:** `control` with `human` true or false hands the game to a person or takes it back, like F9. While a person plays, the game is not paused; `ping`, `observe`, `examine`, `note`, `hud` and `control` are answered and everything else is refused. Every answer carries `human`.
- **Side panel:** `hud` with any of `enabled`, `percent`, `size`, `strategist_title`, `strategist`, `pilot_title`, `pilot`, `status`; only what is given changes. Text is UTF-8. A change made in the window (F8, F11, the buttons) comes back as an event of type `hud`.
- **In the world:** `move_to`, `move_dir`, `talk`, `use`, `loot`, `pickup`, `use_skill`, `use_item`, `use_item_on`, `equip`, `unequip`, `reload`, `holster`, `draw`, `switch_hand`, `sneak`.
- **Combat:** `attack` (with optional `mode` and `aim`), `end_turn`, `end_combat`, `start_combat`. The game says nothing when it cannot put an attack in motion, so the bridge reports an attack that cost no action points as failed. Before every action in the world it also puts the character's picture in step with the weapon in hand: a change of weapon cut short by an enemy starting the fight left the picture holding the old one, and the game then dropped every attack (it has no frames of a knife thrust made from a pistol stance).
- **Screens:** `say`, `barter_offer`, `steal_take`, `steal_plant`, `create_character`, `travel`, `enter`, `stop`, `choose_entrance`, `save`, `load`, `skill_up`, `perk_plan`, `note`. `say`, `barter_offer` and the steal commands take `show_ms`: the cursor goes to the line or button first and the command waits that long before it acts.
- **Raw input**, for screens without a command of their own: `key`, `keys`, `type`, `click`, `drag`, `mouse_move`, `wait`.

`mode` in an answer names the screen: `main_menu`, `character_select`, `map`, `combat`, `dialog`, `barter`, `loot`, `worldmap`, `townmap`, `pipboy`, `message_box`, `death` and others. `agent/bridge.py` is a small client, and `agent/tools.py` shows how the commands are combined.

With `FALLOUT_AGENT_DEBUG` set as well, a few commands for scripted tests are available: `debug_xp`, `debug_hp` (hit points, poison, radiation), `debug_item`, `debug_party`, `debug_place`, `debug_tile`, `debug_kill` (a critter drops dead without a fight), `debug_click` (a mouse click in the window) and `debug_window_shot` (the window as shown, side panel included, as a BMP file).

`equip` on an armor also applies its protection: for the player's character the engine function behind it changes only the looks, and the numbers are added by the inventory screen, which the bridge does not use. Armor items are reported with `ac`, `dr` and `dt` (the last two against ordinary damage).

Other changes to the engine on this branch: SDL is 2.32.10 (with 2.26.1 the macOS cursor froze outside the window), `ai_find_attackers` no longer reads an uninitialized pointer, and `proto_ptr` survives an empty slot in the prototype list.

### Status and limits

- The models have played the first part of the game: building their own character, the cave, Shady Sands, Vault 15 and the Hub, conversations, trade, picking a pocket, handing items to a companion, fights with rats, and writing lessons that the next game then followed. The game has not been played to the end.
- Checked by scripted tests in the game, without models: trade, rest, level-up with a perk, stealing and being caught, aimed shots and bursts, flares, companions, death followed by loading a save, building a character and the refusals for a bad design, orders for a companion (all of Ian's), healing by code (antidote, RadAway, First Aid, a stimpak for a hurt companion), the pauses for a person watching.
- The side panel was checked on pictures of the window: five letter sizes, Polish letters, text too long for its room, both languages, and after real runs with the models. The buttons were pressed by a test command, not by a mouse, and the F8 and F11 keys by nobody yet: a script cannot press them. Only a windowed game on a dense (Retina) display was tried; full screen and a plain display were not.
- Saved games were checked in the game by a script (three slots in turn, loading the newest and the two older ones puts the character back where each was made) and in short runs with the models (a save on first entering the map, one at the end). A save before a doubtful fight or a theft, and a model loading an older save after a death, have not come up in a run yet.
- The first long run with all of this (252 decisions, to the Hub and back) ended with the character dead in an ambush by mole rats: level 1, three rounds left, a knife and a pistol changed every turn, and flight only when it was too late. Flight on bad odds, the limit on changing weapons, the town checklist and the road warning were written after it. Flight was then checked in the game by a script (a fight started in Shady Sands: the odds counted the guards who would join, the character ran, and stepping onto the exit ended the fight on the world map); the rest by tests without a game. None of it has been through a long run yet.
- Getting unstuck was tried once with the threshold lowered to 3: GLM took 140 seconds, named the obstacle (a terminal that refuses the access code) and sent the team another way, and the pilot followed.
- The friends and enemies lists were checked by scripts: the enemies on a real case in the game (a district of the Hub whose guards attack on sight: the entry is made at the death, kept when the save is loaded, the way in refused once), the friends with a real companion and made-up conversation outcomes, the guard on the way in with a stub in place of the game. They have not been through a run with the models yet.
- The hidden rolls of conversations were checked on a real case: a guard who stops the character on the only way to the Water Chip (Harry of the Necropolis water shed) and whose every peaceful line is a Speech roll. In 40 conversations in the game every roll the bridge reported agreed with the answer that followed (66 of 66); the line the note gave 37% passed 14 times in 40, and the two best lines one after the other got the character through 25 times in 40 (60% by the numbers). Sneaking gets past him unseen about one walk in three (5 of 12 with sneak on, 0 of 12 with it off). Played by the models from the save where they had died to him three times, with the notes in place: past him and down into the vault at the first try. One game is not a proof that they always choose the best line.
- The flight was measured on a real case: three guards who turn on the character the moment it takes the Water Chip, on a level whose only way out is an elevator 59 hexes away, past them. Six tries each, in the game, seen by the guards for certain: the flight as it was (away from the nearest enemy) five deaths; running for the elevator, none, 35-38 of 42 hit points left; standing and shooting from the first turn, none, 4-25 left; the flight as it is now, none in twelve (with the pilot's goal and without), 28-38 left. The odds given for that fight beforehand were "win 0%"; weighed with bursts, aimed shots and the rounds counted they are about two in three.
- A game that went straight to Necropolis at level 1 (34 hit points, a pistol) died five times in 165 decisions there and stopped itself. Three causes were in the code. The flight: in the sewers the nearest ladder stood behind a wall, the game took the order to walk to it and did not move, and the character stood for eight to thirteen turns without a step or a shot; replayed from the game's save, two deaths in three tries before the correction (eight turns of "running" without a step in one of them), none in sixteen after and no such turn, the character at the ladder the floor leads to in four turns. The lift: reached by the flight with the enemy a step behind, its panel was taken by the strategist for a quiet moment ("escape, then first aid"); with the note and the refusal in place a scripted pilot that presses escape first is refused and leaves by the floor key, seven checks of seven. The fight group: see *Who is in a fight*. A fourth is the models' own: the shortcut itself. The game before came to the same vault at level 3 with 42 hit points and a submachine gun on day 30 and took the chip; that is now a lesson in the memory, written by hand. Not checked with models yet: any of this in a real game.
- The first game to bring the Water Chip home (day 32, level 6, one death on the way, Shady Sands, Junktown and the Hub before Necropolis as the lesson of the game before said) was then shut in on the Overseer's level of Vault 13 and was stopped by hand after 280 decisions there. Two causes were in the code. Nobody knew how a lift is worked (above): in five places of that game the models used the door, and got through only where a step happened to land in the car. And the lift's door was struck off as somebody's property: a guard's remark about supplies ("Please don't take so many supplies") came while the door was the thing touched last, and code refused it from then on. After the corrections, in the game from that game's saves: three rides of three from the Overseer's level by one `use` and one key; the whole program resumed from the stop with scripted answers leaves the level in two decisions, with the old state still listing the door as owned, nine checks of nine; the lift reached in a fight still works, seven of seven. Not yet seen with the models.
- A game that had the Water Chip home on day 32 died three times of radiation sickness after the Glow and stopped itself (day 160, 2057 decisions). Measured in the game, from that game's save: one RadAway takes 150 off (25, then 50 after two hours and 75 after four) and three days of rest take nothing; two Rad-X make a dose of 100 add 0 for 24 hours; a count above 999 at midnight killed four times of four, one under it left the character alive at Strength 1 for a week. Three causes. The models' belief that travel cures (above): the block and the note on a falling count answer it. Code itself: in the Glow it spent an hour and a half on First Aid, which added about 830 to the count and carried it past midnight; on a dosed map the medic as it was spent 90 minutes and ten doses of 100 took the count from 884 to 1804, the medic as it is takes two Rad-X and the count stays at 884. And the tape (*Lines decided by what is carried*): the game had the proof in the bag on day 66, went back in without knowing it, loaded a save from before the find, and on the next visit the body that held it had rotted and the game's own fault had erased it; with the correction it lies on the floor beside the key in that game's save. The whole program resumed from the stop with scripted answers: eleven checks of eleven. Not yet seen with the models, and not tried in the Glow itself, only with doses staged on another map through the game's own function.
- A game with three companions ran from every gang that ambushed it on the road: seven times in 2580 decisions, each with the odds given as win 100%, death 0%. Three times the character left the map with the fight unfinished (once with one raider of six down), four times the companions finished it while the character walked away under blows (43 hit points to 25 once); what the enemies of those three carried stayed behind. The cause was the rule for a town that turns on the character (*Crimes*, above): it looked for a hostile who can be talked to and for others who can be talked to and are not hostile, and the members of a gang who have not attacked yet are exactly that. The rule now holds on the map of a town only. Replayed from that game's save, on the road: three ambushes of three were run from before the correction, three of three fought to the end after it, every enemy dead and the bodies there to search; the same people on a town's map still count as a town. The same game was asked by an Elder to check "the northern region" and set out for the Glow, the place furthest south on the map: the list of walking times gave days and no directions, so each town now carries the way it lies. On that walk it stood at the shore for 31 orders (*The sea*, above): with the engine as it was the party did not arrive in 40 orders, with the way round it arrived in 2, after 7.4 days of game time.
- The same game, alone at level 8 after an assault on the Military Base that cost it all three companions, died four times on the road to that base and stopped itself (decision 3854). Measured from its save, with the bot's own code: walked as before, the second crossing met a patrol (odds win 0%; the character got away with 25 of 56 hit points), code put that country on the run's list, and the four crossings after it met nobody; with the country on the list from the start, six crossings of six met nobody, two camps each (and six more with a camp every 55 steps, seven camps each). No camp had anybody at it, 63 camps in all. The whole program, scripted: one `travel_to` from the Brotherhood to the base, two camps, no fight. What was not measured is whether that character can then take the base: inside it Super Mutant Guards killed two companions in the first turn of the fight.
- Not seen in the game yet: the Doctor skill on a crippled limb, orders for companions other than Ian, a fight report after a costly fight or a death (the reports seen so far were after rat fights).
- Checked with models only lightly: `--combat model`. Not checked: screenshots, the `anthropic` format.
- The atlas covers 47 maps, including every town. The survey that builds it can crash once in a while, because the engine redraws the screen from inside a file read while a map loads; run it again when that happens. An interrupted run leaves the existing files untouched.
- Lessons start empty and are only as good as the strategist's conclusions. In the test games the second game followed the first one's lessons at once, but still tried the door of Vault 13 twice before writing that down too.

## Contributing

Here is a couple of current goals. Open up an issue if you have suggestion or feature request.

- **Update to v1.2**. This project is based on Reference Edition which implements v1.1 released in November 1997. There is a newer v1.2 released in March 1998 which at least contains important multilingual support.

- **Backport some Fallout 2 features**. Fallout 2 (with some Sfall additions) added many great improvements and quality of life enhancements to the original Fallout engine. Many deserve to be backported to Fallout 1. Keep in mind this is a different game, with slightly different gameplay balance (which is a fragile thing on its own).

## License

The source code is this repository is available under the [Sustainable Use License](LICENSE.md).
