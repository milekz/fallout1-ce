#ifndef FALLOUT_GAME_AGENT_BRIDGE_H_
#define FALLOUT_GAME_AGENT_BRIDGE_H_

// CE (agent): remote-control bridge that lets an external program (an LLM
// "player") observe and drive the game.
//
// It is enabled only when the FALLOUT_AGENT_PORT environment variable is set.
// The game then listens on 127.0.0.1:<port> and speaks newline-delimited JSON.
// While no command is being executed the game is frozen (the game clock stands
// still), so the player on the other side can think for as long as it needs.

#include <stddef.h>

#include "game/object_types.h"

namespace fallout {

typedef enum AgentMode {
    AGENT_MODE_NONE = 0,
    AGENT_MODE_MAIN_MENU,
    AGENT_MODE_CHARACTER_SELECT,
    AGENT_MODE_CHARACTER_EDITOR,
    AGENT_MODE_MAP,
    AGENT_MODE_COMBAT,
    AGENT_MODE_DIALOG,
    AGENT_MODE_BARTER,
    AGENT_MODE_INVENTORY,
    AGENT_MODE_LOOT,
    AGENT_MODE_USE_ITEM_ON,
    AGENT_MODE_QUANTITY,
    AGENT_MODE_WORLDMAP,
    AGENT_MODE_TOWNMAP,
    AGENT_MODE_PIPBOY,
    AGENT_MODE_AUTOMAP,
    AGENT_MODE_OPTIONS,
    AGENT_MODE_LOADSAVE,
    AGENT_MODE_SKILLDEX,
    AGENT_MODE_ELEVATOR,
    AGENT_MODE_MESSAGE_BOX,
    AGENT_MODE_DEATH,
    AGENT_MODE_CREDITS,
    AGENT_MODE_ENDGAME,
    AGENT_MODE_OTHER,
    AGENT_MODE_COUNT,
} AgentMode;

extern bool agent_bridge_active;

static inline bool agent_bridge_enabled()
{
    return agent_bridge_active;
}

// Reads the environment and starts listening. Safe to call more than once.
void agent_bridge_init();

// A person can take the game over from the remote player and give it back
// with a key in the game window (F9). While the person plays, the game runs
// as usual: it does not pause, and keyboard and mouse are the person's.
bool agent_bridge_human();

// Called for every key event while the bridge is on. Returns true when the
// key was the take-over key, which must not reach the game.
bool agent_bridge_hotkey(int scancode, bool down);

// A click in the window, in the coordinates of mouse events. True when it
// landed on the side panel (and was dealt with there).
bool agent_bridge_click(int x, int y);

// True when keyboard and mouse belong to the remote player.
static inline bool agent_bridge_blocks_input()
{
    return agent_bridge_active && !agent_bridge_human();
}

// Pause point. Called from `get_input`, i.e. from every UI loop in the game.
void agent_bridge_tick();

// Executes a queued world command (move, use, attack...). Called from the map
// loop and from the player's combat turn loop, where the game itself reacts to
// clicks, so anything a click may start (combat, dialog) can start here too.
void agent_bridge_run_pending();

// Milliseconds of game clock: wall clock minus the time spent paused.
unsigned int agent_bridge_ticks();

void agent_bridge_push_mode(int mode);
void agent_bridge_pop_mode();

class AgentModeScope {
public:
    explicit AgentModeScope(int mode) { agent_bridge_push_mode(mode); }
    ~AgentModeScope() { agent_bridge_pop_mode(); }
    AgentModeScope(const AgentModeScope&) = delete;
    AgentModeScope& operator=(const AgentModeScope&) = delete;
};

// Hooks called by the engine.
void agent_bridge_on_display_print(const char* text);
void agent_bridge_on_float_text(Object* owner, const char* text);
void agent_bridge_on_attack(Object* attacker, Object* defender, int defenderDamage, int defenderFlags, int attackerDamage, int attackerFlags);
void agent_bridge_on_event(const char* type, const char* detail);

// A dose of radiation has reached the character (its size before the
// character's resistance took its share).
void agent_bridge_on_dose(int amount);
// A script put one of the player's skills (`isSkill`) or SPECIAL stats to a
// roll: which one, the modifier the script gave, the value rolled against
// and what came out (a ROLL_* value).
void agent_bridge_on_roll(bool isSkill, int which, int modifier, int level, int roll);
void agent_bridge_set_box(const char* title, const char** body, int bodyLength);
void agent_bridge_clear_box();
void agent_bridge_mouse_state(int* dx, int* dy, int* buttons);
void agent_bridge_auto_loot(Object* looter, Object* target);

// The body part named by the last attack command (a HIT_LOCATION_* value),
// and the way back to a plain attack once that one attack has been made.
int agent_bridge_called_shot();
void agent_bridge_attack_reset();

// World map.
typedef struct AgentWorldmapState {
    int x;
    int y;
    int target_x;
    int target_y;
    bool moving;
    bool can_enter;
    int town_here;
    int known_towns;
    int viewport_x;
    int viewport_y;
    int terrain;
    // The walk of the day: steps made since the world map was entered or
    // since the last roll for an ambush, how many make a day (the roll is
    // made when the count reaches it), and which table of encounters the
    // place under the party draws from.
    int day_steps;
    int day_len;
    int encounter_table;
} AgentWorldmapState;

enum {
    AGENT_WM_REQUEST_NONE = 0,
    AGENT_WM_REQUEST_GOTO,
    AGENT_WM_REQUEST_ENTER,
    AGENT_WM_REQUEST_STOP,
};

void agent_bridge_worldmap_publish(const AgentWorldmapState* state);
bool agent_bridge_worldmap_take_request(int* type, int* x, int* y);

// Whether the remote player does not want to be caught by the day's roll for
// an ambush in country that draws from this table of encounters.
bool agent_bridge_worldmap_shuns(int encounterTable);

#define AGENT_TOWNMAP_MAX_ENTRANCES 8

typedef struct AgentTownmapState {
    int town;
    int count;
    char names[AGENT_TOWNMAP_MAX_ENTRANCES][64];
    char maps[AGENT_TOWNMAP_MAX_ENTRANCES][16];
} AgentTownmapState;

void agent_bridge_townmap_publish(const AgentTownmapState* state);

// Accessors implemented next to the engine state they expose.

// object.cc
ObjectListNode* agent_object_table_head(int tile);
bool agent_object_exists(Object* obj);

// plib/gnw/gnw.cc
typedef struct AgentButtonInfo {
    int x;
    int y;
    int width;
    int height;
    int key;
    int window;
} AgentButtonInfo;

int agent_gnw_collect_buttons(AgentButtonInfo* out, int capacity, bool* hasModalPtr);

// plib/gnw/input.cc
typedef int(AgentScreenFunc)(int width, int height, unsigned char* buffer, unsigned char* palette);
void agent_capture_screen(AgentScreenFunc* func);

// gdialog.cc
#define AGENT_DIALOG_MAX_OPTIONS 30

#define AGENT_DIALOG_MAX_REJECTED 12

typedef struct Program Program;

typedef struct AgentDialogRejectedOption {
    int iq;
    char text[300];
} AgentDialogRejectedOption;

typedef struct AgentDialogInfo {
    bool active;
    int state;
    const char* reply;
    int replyMessageId;
    Program* program;
    int optionCount;
    const char* options[AGENT_DIALOG_MAX_OPTIONS];
    int optionReactions[AGENT_DIALOG_MAX_OPTIONS];
    int optionIq[AGENT_DIALOG_MAX_OPTIONS];
    int optionProc[AGENT_DIALOG_MAX_OPTIONS];
    int optionMessageId[AGENT_DIALOG_MAX_OPTIONS];
    int lastChoiceReaction;
    int choicesMade;
    AgentDialogRejectedOption* rejected;
    int rejectedCount;
} AgentDialogInfo;

void agent_gdialog_get(AgentDialogInfo* info);
void agent_gdialog_pending_iq(int iq);
void agent_gdialog_option_rejected(int iq, const char* text);

// int/intrpret.cc
const char* agent_program_procedure_name(Program* program, int index);
const char* agent_program_name(Program* program);

// pipboy.cc
typedef struct AgentQuestInfo {
    char location[64];
    char text[200];
    bool completed;
    int gvar;
} AgentQuestInfo;

int agent_pipboy_quests(AgentQuestInfo* out, int capacity);

// combat.cc
bool agent_combat_busy();
bool agent_combat_is_combatant(Object* obj);

// editor.cc calls this when a level brings a perk.
void agent_bridge_choose_perk();

// editor.cc
int agent_editor_create(const int* special, const int* tags, const int* traits, const char* name, int age, int gender, char* error, size_t errorSize);

// inventry.cc
Object* agent_barter_merchant();
int agent_barter_price_mod();
void agent_barter_reset();
int agent_barter_put(bool fromPlayer, int pid, int quantity);
void agent_barter_values(int* askedPtr, int* offeredPtr);
void agent_barter_refresh();

Object* agent_steal_target();
int agent_steal_move(bool planting, int pid, int quantity);

// skill.cc
int agent_steal_catch_chance(Object* thief, Object* target, Object* item);

// intface.cc
bool agent_intface_hit_modes(int* primaryPtr, int* secondaryPtr);
int agent_intface_set_attack(bool secondary, bool aiming);
bool agent_intface_secondary_selected();

// loadsave.cc
void agent_quick_slot_prepare(int slot);
bool agent_save_slot_exists(int slot);

} // namespace fallout

#endif /* FALLOUT_GAME_AGENT_BRIDGE_H_ */
