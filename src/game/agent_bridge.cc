#include "game/agent_bridge.h"

// CE (agent): see agent_bridge.h for what this is.
//
// Protocol: one JSON object per line in both directions.
//
//   -> {"id": 7, "cmd": "observe"}
//   <- {"id": 7, "ok": true, "mode": "map", ...}
//
// Commands are of two kinds:
//  - queries (observe, screenshot, examine, ...) are answered at once and the
//    game stays frozen,
//  - actions (move_to, talk, key, ...) let the game run until the action is
//    over, then the game freezes again and the answer is sent.

#include <SDL.h>

#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <algorithm>
#include <deque>
#include <functional>
#include <map>
#include <queue>
#include <set>
#include <string>
#include <vector>

#ifndef _WIN32
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>
#endif

#include "game/actions.h"
#include "game/anim.h"
#include "game/art.h"
#include "game/combat.h"
#include "game/combatai.h"
#include "game/endgame.h"
#include "game/critter.h"
#include "game/display.h"
#include "game/editor.h"
#include "game/elevator.h"
#include "game/game.h"
#include "game/game_vars.h"
#include "game/gconfig.h"
#include "game/gdialog.h"
#include "game/gmouse.h"
#include "game/intface.h"
#include "game/inventry.h"
#include "game/item.h"
#include "game/map.h"
#include "game/object.h"
#include "game/party.h"
#include "game/perk.h"
#include "game/protinst.h"
#include "game/proto.h"
#include "game/queue.h"
#include "game/reaction.h"
#include "game/scripts.h"
#include "game/roll.h"
#include "game/skill.h"
#include "game/stat.h"
#include "game/tile.h"
#include "game/trait.h"
#include "game/worldmap.h"
#include "game/worldmap_walkmask.h"
#include "plib/color/color.h"
#include "plib/db/db.h"
#include "plib/gnw/gnw.h"
#include "plib/gnw/input.h"
#include "plib/gnw/kb.h"
#include "plib/gnw/memory.h"
#include "plib/gnw/mouse.h"
#include "plib/gnw/svga.h"
#include "plib/gnw/text.h"

namespace fallout {

bool agent_bridge_active = false;

#ifdef _WIN32

// The bridge uses BSD sockets; it is not built for Windows.
void agent_bridge_init() { }
void agent_bridge_tick() { }
void agent_bridge_run_pending() { }
unsigned int agent_bridge_ticks() { return SDL_GetTicks(); }
void agent_bridge_push_mode(int mode) { }
void agent_bridge_pop_mode() { }
void agent_bridge_on_display_print(const char* text) { }
void agent_bridge_on_float_text(Object* owner, const char* text) { }
void agent_bridge_on_attack(Object* attacker, Object* defender, int defenderDamage, int defenderFlags, int attackerDamage, int attackerFlags) { }
void agent_bridge_on_event(const char* type, const char* detail) { }
void agent_bridge_on_dose(int amount) { }
void agent_bridge_on_roll(bool isSkill, int which, int modifier, int level, int roll) { }
void agent_bridge_set_box(const char* title, const char** body, int bodyLength) { }
void agent_bridge_clear_box() { }
void agent_bridge_mouse_state(int* dx, int* dy, int* buttons) { *dx = 0; *dy = 0; *buttons = 0; }
void agent_bridge_auto_loot(Object* looter, Object* target) { }
int agent_bridge_called_shot() { return HIT_LOCATION_UNCALLED; }
void agent_bridge_attack_reset() { }
bool agent_bridge_human() { return false; }
bool agent_bridge_hotkey(int scancode, bool down) { return false; }
bool agent_bridge_click(int x, int y) { return false; }
void agent_bridge_worldmap_publish(const AgentWorldmapState* state) { }
bool agent_bridge_worldmap_take_request(int* type, int* x, int* y) { return false; }
bool agent_bridge_worldmap_shuns(int encounterTable) { return false; }
void agent_bridge_townmap_publish(const AgentTownmapState* state) { }
void agent_bridge_choose_perk() { }

#else

namespace {

// ---------------------------------------------------------------------------
// JSON output
// ---------------------------------------------------------------------------

class JsonWriter {
public:
    std::string s;

    void beginObject()
    {
        pre();
        s.push_back('{');
        first.push_back(true);
    }

    void endObject()
    {
        s.push_back('}');
        first.pop_back();
    }

    void beginArray()
    {
        pre();
        s.push_back('[');
        first.push_back(true);
    }

    void endArray()
    {
        s.push_back(']');
        first.pop_back();
    }

    void key(const char* name)
    {
        pre();
        escape(name);
        s.push_back(':');
        afterKey = true;
    }

    void vint(long long value)
    {
        pre();
        s += std::to_string(value);
    }

    void vbool(bool value)
    {
        pre();
        s += value ? "true" : "false";
    }

    void vstr(const char* value)
    {
        pre();
        escape(value != NULL ? value : "");
    }

    void vstr(const std::string& value)
    {
        pre();
        escape(value.c_str());
    }

    void vnull()
    {
        pre();
        s += "null";
    }

    void raw(const std::string& json)
    {
        pre();
        s += json;
    }

    void kint(const char* name, long long value)
    {
        key(name);
        vint(value);
    }

    void kbool(const char* name, bool value)
    {
        key(name);
        vbool(value);
    }

    void kstr(const char* name, const char* value)
    {
        key(name);
        vstr(value);
    }

    void kstr(const char* name, const std::string& value)
    {
        key(name);
        vstr(value);
    }

private:
    std::vector<bool> first;
    bool afterKey = false;

    void pre()
    {
        if (afterKey) {
            afterKey = false;
            return;
        }

        if (!first.empty()) {
            if (!first.back()) {
                s.push_back(',');
            }
            first.back() = false;
        }
    }

    // Game text is single-byte (ASCII plus a few CP1252 characters).
    void escape(const char* text)
    {
        s.push_back('"');
        for (const unsigned char* p = (const unsigned char*)text; *p != '\0'; p++) {
            unsigned char ch = *p;
            if (ch == '"') {
                s += "\\\"";
            } else if (ch == '\\') {
                s += "\\\\";
            } else if (ch == '\n') {
                s += "\\n";
            } else if (ch == '\r') {
                // skip
            } else if (ch == '\t') {
                s += " ";
            } else if (ch == 0x95) {
                s += "*";
            } else if (ch < 0x20 || ch >= 0x80) {
                char buf[8];
                snprintf(buf, sizeof(buf), "\\u%04x", ch);
                s += buf;
            } else {
                s.push_back((char)ch);
            }
        }
        s.push_back('"');
    }
};

// ---------------------------------------------------------------------------
// JSON input (flat objects only: strings, numbers, booleans)
// ---------------------------------------------------------------------------

struct Request {
    std::map<std::string, std::string> fields;

    bool has(const char* name) const
    {
        return fields.find(name) != fields.end();
    }

    std::string str(const char* name, const char* fallback = "") const
    {
        std::map<std::string, std::string>::const_iterator it = fields.find(name);
        return it != fields.end() ? it->second : std::string(fallback);
    }

    int num(const char* name, int fallback = 0) const
    {
        std::map<std::string, std::string>::const_iterator it = fields.find(name);
        if (it == fields.end() || it->second.empty()) {
            return fallback;
        }
        if (it->second == "true") {
            return 1;
        }
        if (it->second == "false" || it->second == "null") {
            return 0;
        }
        return (int)strtol(it->second.c_str(), NULL, 10);
    }

    bool flag(const char* name, bool fallback = false) const
    {
        if (!has(name)) {
            return fallback;
        }
        return num(name, fallback ? 1 : 0) != 0;
    }
};

bool parse_request(const std::string& line, Request& request)
{
    size_t i = 0;
    size_t n = line.size();

    while (i < n && isspace((unsigned char)line[i])) {
        i++;
    }

    if (i >= n || line[i] != '{') {
        return false;
    }

    i++;

    while (i < n) {
        while (i < n && (isspace((unsigned char)line[i]) || line[i] == ',')) {
            i++;
        }

        if (i < n && line[i] == '}') {
            return true;
        }

        if (i >= n || line[i] != '"') {
            return false;
        }

        std::string key;
        i++;
        while (i < n && line[i] != '"') {
            key.push_back(line[i]);
            i++;
        }
        i++;

        while (i < n && (isspace((unsigned char)line[i]) || line[i] == ':')) {
            i++;
        }

        std::string value;
        if (i < n && line[i] == '"') {
            i++;
            while (i < n && line[i] != '"') {
                if (line[i] == '\\' && i + 1 < n) {
                    i++;
                    switch (line[i]) {
                    case 'n':
                        value.push_back('\n');
                        break;
                    case 't':
                        value.push_back(' ');
                        break;
                    case 'u':
                        if (i + 4 < n) {
                            // Kept as UTF-8; whoever shows the text decides
                            // what to make of letters the game font lacks.
                            unsigned int code = (unsigned int)strtoul(line.substr(i + 1, 4).c_str(), NULL, 16);
                            if (code < 0x80) {
                                value.push_back((char)code);
                            } else if (code < 0x800) {
                                value.push_back((char)(0xC0 | (code >> 6)));
                                value.push_back((char)(0x80 | (code & 0x3F)));
                            } else {
                                value.push_back((char)(0xE0 | (code >> 12)));
                                value.push_back((char)(0x80 | ((code >> 6) & 0x3F)));
                                value.push_back((char)(0x80 | (code & 0x3F)));
                            }
                            i += 4;
                        }
                        break;
                    default:
                        value.push_back(line[i]);
                        break;
                    }
                } else {
                    value.push_back(line[i]);
                }
                i++;
            }
            i++;
        } else {
            int depth = 0;
            while (i < n) {
                char ch = line[i];
                if (ch == '[' || ch == '{') {
                    depth++;
                } else if (ch == ']' || ch == '}') {
                    if (depth == 0) {
                        break;
                    }
                    depth--;
                } else if (ch == ',' && depth == 0) {
                    break;
                }
                value.push_back(ch);
                i++;
            }
            while (!value.empty() && isspace((unsigned char)value[value.size() - 1])) {
                value.erase(value.size() - 1);
            }
        }

        request.fields[key] = value;
    }

    return false;
}

// ---------------------------------------------------------------------------
// Socket
// ---------------------------------------------------------------------------

int g_listenFd = -1;
int g_clientFd = -1;
std::string g_inbuf;

void net_close_client()
{
    if (g_clientFd != -1) {
        close(g_clientFd);
        g_clientFd = -1;
    }
    g_inbuf.clear();
}

bool net_open(int port)
{
    g_listenFd = socket(AF_INET, SOCK_STREAM, 0);
    if (g_listenFd == -1) {
        return false;
    }

    int yes = 1;
    setsockopt(g_listenFd, SOL_SOCKET, SO_REUSEADDR, &yes, sizeof(yes));

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((unsigned short)port);
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK);

    if (bind(g_listenFd, (struct sockaddr*)&addr, sizeof(addr)) != 0 || listen(g_listenFd, 1) != 0) {
        close(g_listenFd);
        g_listenFd = -1;
        return false;
    }

    fcntl(g_listenFd, F_SETFL, fcntl(g_listenFd, F_GETFL, 0) | O_NONBLOCK);
    return true;
}

// Waits up to `timeoutMs` for input and appends complete lines to `lines`.
void net_poll(int timeoutMs, std::vector<std::string>& lines)
{
    struct pollfd fds[2];
    int count = 0;

    if (g_clientFd == -1) {
        fds[count].fd = g_listenFd;
        fds[count].events = POLLIN;
        fds[count].revents = 0;
        count++;
    } else {
        fds[count].fd = g_clientFd;
        fds[count].events = POLLIN;
        fds[count].revents = 0;
        count++;
    }

    if (poll(fds, count, timeoutMs) <= 0) {
        return;
    }

    if (g_clientFd == -1) {
        int fd = accept(g_listenFd, NULL, NULL);
        if (fd != -1) {
            int yes = 1;
            setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &yes, sizeof(yes));
#ifdef SO_NOSIGPIPE
            setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &yes, sizeof(yes));
#endif
            g_clientFd = fd;
            g_inbuf.clear();
        }
        return;
    }

    char buf[65536];
    ssize_t rc = recv(g_clientFd, buf, sizeof(buf), 0);
    if (rc <= 0) {
        if (rc == 0 || (errno != EAGAIN && errno != EINTR)) {
            net_close_client();
        }
        return;
    }

    g_inbuf.append(buf, (size_t)rc);

    size_t pos;
    while ((pos = g_inbuf.find('\n')) != std::string::npos) {
        std::string line = g_inbuf.substr(0, pos);
        g_inbuf.erase(0, pos + 1);
        if (!line.empty()) {
            lines.push_back(line);
        }
    }
}

void net_send(const std::string& text)
{
    if (g_clientFd == -1) {
        return;
    }

    std::string out = text;
    out.push_back('\n');

    size_t sent = 0;
    while (sent < out.size()) {
#ifdef MSG_NOSIGNAL
        ssize_t rc = send(g_clientFd, out.data() + sent, out.size() - sent, MSG_NOSIGNAL);
#else
        ssize_t rc = send(g_clientFd, out.data() + sent, out.size() - sent, 0);
#endif
        if (rc <= 0) {
            if (rc < 0 && (errno == EAGAIN || errno == EINTR)) {
                continue;
            }
            net_close_client();
            return;
        }
        sent += (size_t)rc;
    }
}

// ---------------------------------------------------------------------------
// State
// ---------------------------------------------------------------------------

std::vector<int> g_modes;
unsigned int g_pausedTotal = 0;
bool g_running = false;
bool g_inTick = false;
int g_combatTurn = 0;

struct LogLine {
    unsigned int seq;
    std::string text;
};

std::deque<LogLine> g_messages;
unsigned int g_messageSeq = 0;
bool g_suppressMessages = false;

std::deque<LogLine> g_events;
unsigned int g_eventSeq = 0;

std::string g_boxTitle;
std::vector<std::string> g_boxBody;
bool g_boxActive = false;

struct MouseStep {
    int x;
    int y;
    int buttons;
    int polls;
};

std::vector<MouseStep> g_mouseSteps;
size_t g_mouseIndex = 0;
int g_mouseButtons = 0;

struct KeyStep {
    int code;
    unsigned int delay;
};

std::vector<KeyStep> g_keySteps;
size_t g_keyIndex = 0;
unsigned int g_keyTime = 0;

struct ActionState {
    int id;
    std::string cmd;
    unsigned int start;
    bool started;
    unsigned int minMs;
    unsigned int maxMs;
    unsigned int settleMs;
    unsigned int idleSince;
    bool idle;
    bool failed;
    bool executed;
    std::string error;
    std::string extra;
    unsigned int messageSeq;
    // The thing being acted on: its own animation (a door swinging open) is
    // part of the action. Only ever compared, never dereferenced.
    Object* target;
    // A walk outside a fight: the hex its leg was to end on, with the map and
    // the level it was started on (-1: the action is no such walk).
    int legEnd;
    int legMap;
    int legElevation;
    int legLeft;
};

ActionState g_action;

// Body part for the attack being started (see "attack" with "aim").
int g_calledShot = HIT_LOCATION_UNCALLED;

// A person has taken the game over (F9 in the game window, or "control").
bool g_human = false;
unsigned int g_humanSince = 0;
bool g_titleSet = false;

bool g_hasPending = false;
Request g_pending;
bool g_debugEndMovie = false;

AgentWorldmapState g_worldmap;
bool g_worldmapValid = false;
int g_worldmapRequest = AGENT_WM_REQUEST_NONE;
int g_worldmapRequestX = 0;
int g_worldmapRequestY = 0;

// A walk on the world map that goes round the sea (see wm_next_leg): where
// it is meant to end, and the corner the party is walking to now.
// The tables of encounters the walk now going on is not to be caught by (a
// bit for each, see agent_bridge_worldmap_shuns): set by the travel order,
// kept while the party walks under it.
unsigned int g_wmShun = 0;

bool g_wmWayActive = false;
int g_wmFinalX = 0;
int g_wmFinalY = 0;
int g_wmLegX = 0;
int g_wmLegY = 0;

AgentTownmapState g_townmap;
bool g_townmapValid = false;

std::vector<Object*> g_handles;
std::vector<int> g_handlePids;
int g_handlesMap = -9999;

std::vector<int> g_gvars;

std::string g_shotPath;
bool g_shotOk = false;

// Perk names in order of preference, set by the player's development plan.
std::vector<std::string> g_perkPlan;

const char* const kModeNames[AGENT_MODE_COUNT] = {
    "unknown",
    "main_menu",
    "character_select",
    "character_editor",
    "map",
    "combat",
    "dialog",
    "barter",
    "inventory",
    "loot",
    "use_item_on",
    "quantity",
    "worldmap",
    "townmap",
    "pipboy",
    "automap",
    "options",
    "loadsave",
    "skilldex",
    "elevator",
    "message_box",
    "death",
    "credits",
    "endgame",
    "other",
};

const char* const kSkillIds[SKILL_COUNT] = {
    "small_guns",
    "big_guns",
    "energy_weapons",
    "unarmed",
    "melee_weapons",
    "throwing",
    "first_aid",
    "doctor",
    "sneak",
    "lockpick",
    "steal",
    "traps",
    "science",
    "repair",
    "speech",
    "barter",
    "gambling",
    "outdoorsman",
};

const char* const kSpecialIds[7] = { "ST", "PE", "EN", "CH", "IN", "AG", "LK" };

const char* const kItemTypes[ITEM_TYPE_COUNT] = { "armor", "container", "drug", "weapon", "ammo", "misc", "key" };

const char* const kTownNames[TOWN_COUNT] = {
    "Vault 13",
    "Vault 15",
    "Shady Sands",
    "Junktown",
    "Raiders",
    "Necropolis",
    "The Hub",
    "Brotherhood of Steel",
    "Military Base",
    "The Glow",
    "Boneyard",
    "Cathedral",
};

// Column and row of each town on the 28x30 world grid (see worldmap.cc).
const int kTownGrid[TOWN_COUNT][2] = {
    { 16, 1 },
    { 25, 1 },
    { 21, 1 },
    { 17, 10 },
    { 22, 3 },
    { 22, 13 },
    { 17, 14 },
    { 12, 9 },
    { 3, 1 },
    { 24, 25 },
    { 15, 18 },
    { 15, 20 },
};

int current_mode()
{
    return g_modes.empty() ? AGENT_MODE_NONE : g_modes.back();
}

// The town a map belongs to, or -1. The engine's own table has no "none":
// the maps of random encounters and of other places in the wilderness are
// filed there under Vault 15 or Vault 13. Only the maps that really are those
// two vaults are reported as theirs.
int map_town(int mapIndex)
{
    int town = xlate_mapidx_to_town(mapIndex);
    if (town == TOWN_VAULT_15 && mapIndex != MAP_VAULTENT && mapIndex != MAP_VAULTBUR) {
        return -1;
    }
    if (town == TOWN_VAULT_13 && mapIndex != MAP_VAULT13 && mapIndex != MAP_V13ENT) {
        return -1;
    }
    return town;
}

// ----- The way round the sea on the world map.
//
// The game walks the party along a straight line and stops it where the line
// meets water (the walk mask); it never walks round. From the Cathedral the
// line to the Glow crosses the bay: every order to go there moved the party a
// few steps to the shore and was reported as done.

bool wm_sea(int x, int y)
{
    return x >= 0 && x < 1064 && y > 0 && y < 1500 && ((128 >> (x % 8)) & WALKMASK_MASK_DATA[y][x / 8]) != 0;
}

// Whether the line the game would walk from one point to another stays on
// land: the same steps as `world_move_step` takes.
bool wm_line_clear(int x0, int y0, int x1, int y1)
{
    int dx = x1 - x0;
    int dy = y1 - y0;
    int xInc = dx < 0 ? -1 : 1;
    int yInc = dy < 0 ? -1 : 1;
    dx = abs(dx);
    dy = abs(dy);

    int x = x0;
    int y = y0;
    int error = 0;
    if (dx <= dy) {
        for (int index = 1; index <= dy; index++) {
            error += dx;
            if (error > 0) {
                error -= dy;
                x += xInc;
            }
            y += yInc;
            if (wm_sea(x, y)) {
                return false;
            }
        }
    } else {
        for (int index = 1; index <= dx; index++) {
            error += dy;
            if (error > dx) {
                error -= dx;
                y += yInc;
            }
            x += xInc;
            if (wm_sea(x, y)) {
                return false;
            }
        }
    }
    return true;
}

const int kWmCell = 10;
const int kWmCols = 1400 / kWmCell;
const int kWmRows = 1500 / kWmCell;

int wm_cell_x(int cell)
{
    return (cell % kWmCols) * kWmCell + kWmCell / 2;
}

int wm_cell_y(int cell)
{
    return (cell / kWmCols) * kWmCell + kWmCell / 2;
}

// The point to walk to next on the way from (x0, y0) to (x1, y1): the place
// itself when the straight line stays on land, otherwise the furthest corner
// of the shortest way round the water that a straight line reaches. False
// when no way leads there by land.
bool wm_next_leg(int x0, int y0, int x1, int y1, int* legX, int* legY)
{
    *legX = x1;
    *legY = y1;
    if (wm_line_clear(x0, y0, x1, y1)) {
        return true;
    }

    // How far every cell of a coarse grid is from the place, walking from
    // cell centre to cell centre over land; `next` is the cell to walk to
    // from each (-1: the place itself is in a straight line from there).
    static std::vector<int> dist;
    static std::vector<int> next;
    dist.assign(kWmCols * kWmRows, INT_MAX);
    next.assign(kWmCols * kWmRows, -1);
    std::priority_queue<std::pair<int, int>, std::vector<std::pair<int, int>>, std::greater<std::pair<int, int>>> open;

    int goalCol = std::min(kWmCols - 1, std::max(0, x1 / kWmCell));
    int goalRow = std::min(kWmRows - 1, std::max(0, y1 / kWmCell));
    for (int row = std::max(0, goalRow - 2); row <= std::min(kWmRows - 1, goalRow + 2); row++) {
        for (int col = std::max(0, goalCol - 2); col <= std::min(kWmCols - 1, goalCol + 2); col++) {
            int cell = row * kWmCols + col;
            int cx = wm_cell_x(cell);
            int cy = wm_cell_y(cell);
            if (!wm_sea(cx, cy) && wm_line_clear(cx, cy, x1, y1)) {
                dist[cell] = (int)sqrt((double)((cx - x1) * (cx - x1) + (cy - y1) * (cy - y1)));
                open.push(std::make_pair(dist[cell], cell));
            }
        }
    }

    while (!open.empty()) {
        int have = open.top().first;
        int cell = open.top().second;
        open.pop();
        if (have > dist[cell]) {
            continue;
        }
        int col = cell % kWmCols;
        int row = cell / kWmCols;
        for (int dRow = -1; dRow <= 1; dRow++) {
            for (int dCol = -1; dCol <= 1; dCol++) {
                int nCol = col + dCol;
                int nRow = row + dRow;
                if ((dRow == 0 && dCol == 0) || nCol < 0 || nRow < 0 || nCol >= kWmCols || nRow >= kWmRows) {
                    continue;
                }
                int other = nRow * kWmCols + nCol;
                int cost = have + (dRow != 0 && dCol != 0 ? 14 : 10);
                if (cost >= dist[other] || wm_sea(wm_cell_x(other), wm_cell_y(other))
                    || !wm_line_clear(wm_cell_x(other), wm_cell_y(other), wm_cell_x(cell), wm_cell_y(cell))) {
                    continue;
                }
                dist[other] = cost;
                next[other] = cell;
                open.push(std::make_pair(cost, other));
            }
        }
    }

    // The cell to start from: one near the party that a straight line
    // reaches, on the shortest way.
    int startCol = std::min(kWmCols - 1, std::max(0, x0 / kWmCell));
    int startRow = std::min(kWmRows - 1, std::max(0, y0 / kWmCell));
    int start = -1;
    int best = INT_MAX;
    for (int reach = 2; reach <= 6 && start == -1; reach += 2) {
        for (int row = std::max(0, startRow - reach); row <= std::min(kWmRows - 1, startRow + reach); row++) {
            for (int col = std::max(0, startCol - reach); col <= std::min(kWmCols - 1, startCol + reach); col++) {
                int cell = row * kWmCols + col;
                if (dist[cell] == INT_MAX) {
                    continue;
                }
                int cx = wm_cell_x(cell);
                int cy = wm_cell_y(cell);
                int total = dist[cell] + (int)sqrt((double)((cx - x0) * (cx - x0) + (cy - y0) * (cy - y0)));
                if (total < best && wm_line_clear(x0, y0, cx, cy)) {
                    best = total;
                    start = cell;
                }
            }
        }
    }
    if (start == -1) {
        return false;
    }

    // Along that way, the furthest cell a straight line from the party
    // reaches; from a cell centre at least the cell after it.
    int leg = start;
    for (int cell = next[start]; cell != -1; cell = next[cell]) {
        if (wm_line_clear(x0, y0, wm_cell_x(cell), wm_cell_y(cell))) {
            leg = cell;
        }
    }
    if (wm_cell_x(leg) == x0 && wm_cell_y(leg) == y0 && next[leg] != -1) {
        leg = next[leg];
    }
    *legX = wm_cell_x(leg);
    *legY = wm_cell_y(leg);
    return true;
}

bool mode_in_stack(int mode)
{
    return std::find(g_modes.begin(), g_modes.end(), mode) != g_modes.end();
}

bool in_game()
{
    return obj_dude != NULL && mode_in_stack(AGENT_MODE_MAP);
}

void add_message(const std::string& text)
{
    LogLine line;
    line.seq = ++g_messageSeq;
    line.text = text;
    g_messages.push_back(line);
    if (g_messages.size() > 400) {
        g_messages.pop_front();
    }
}

void add_event(const std::string& json)
{
    LogLine line;
    line.seq = ++g_eventSeq;
    line.text = json;
    g_events.push_back(line);
    if (g_events.size() > 400) {
        g_events.pop_front();
    }
}

std::string safe_name(Object* obj)
{
    if (obj == NULL) {
        return "";
    }

    if (obj == obj_dude) {
        return "You";
    }

    char* name = object_name(obj);
    return name != NULL ? std::string(name) : std::string();
}

// ---------------------------------------------------------------------------
// Geometry helpers
// ---------------------------------------------------------------------------

void tile_center(int tile, int elevation, int* x, int* y)
{
    tile_coord(tile, x, y, elevation);
    *x += 16;
    *y += 8;
}

// Compass direction on screen from one tile to another ("N" is up).
const char* compass(int fromTile, int toTile, int elevation)
{
    static const char* const kNames[8] = { "E", "NE", "N", "NW", "W", "SW", "S", "SE" };

    if (fromTile == toTile) {
        return "here";
    }

    int x1;
    int y1;
    int x2;
    int y2;
    tile_center(fromTile, elevation, &x1, &y1);
    tile_center(toTile, elevation, &x2, &y2);

    // A hex is 32 pixels wide and rows are 12 pixels apart.
    double dx = (double)(x2 - x1) / 32.0;
    double dy = (double)(y1 - y2) / 12.0 / 1.5;
    double angle = atan2(dy, dx);
    int sector = (int)floor(angle / (M_PI / 4.0) + 0.5);
    if (sector < 0) {
        sector += 8;
    }
    return kNames[sector % 8];
}

// ---------------------------------------------------------------------------
// Object handles: small stable numbers the player uses to point at objects
// ---------------------------------------------------------------------------

void handles_check_map()
{
    int mapIndex = map_get_index_number();
    if (mapIndex != g_handlesMap || g_handles.size() > 6000) {
        g_handles.clear();
        g_handlePids.clear();
        g_handlesMap = mapIndex;
    }
}

int handle_of(Object* obj)
{
    for (size_t index = 0; index < g_handles.size(); index++) {
        if (g_handles[index] == obj && g_handlePids[index] == obj->pid) {
            return (int)index + 1;
        }
    }

    g_handles.push_back(obj);
    g_handlePids.push_back(obj->pid);
    return (int)g_handles.size();
}

Object* object_from_handle(int handle)
{
    if (handle == 0) {
        return obj_dude;
    }

    if (handle < 1 || handle > (int)g_handles.size()) {
        return NULL;
    }

    Object* obj = g_handles[handle - 1];
    if (!agent_object_exists(obj) || obj->pid != g_handlePids[handle - 1]) {
        return NULL;
    }

    if ((obj->flags & OBJECT_HIDDEN) != 0) {
        return NULL;
    }

    return obj;
}

// ---------------------------------------------------------------------------
// Map analysis: which hexes are walkable, where are doors and exits, and how
// the walkable space splits into areas (rooms) connected by doors
// ---------------------------------------------------------------------------

enum {
    TILE_CLASS_UNKNOWN = 0,
    TILE_CLASS_FREE,
    TILE_CLASS_BLOCKED,
    TILE_CLASS_DOOR,
};

bool is_exit_grid(Object* obj)
{
    return FID_TYPE(obj->fid) == OBJ_TYPE_MISC && obj->pid >= 0x5000010 && obj->pid <= 0x5000017;
}

int scenery_type(Object* obj)
{
    if (FID_TYPE(obj->fid) != OBJ_TYPE_SCENERY) {
        return -1;
    }

    Proto* proto;
    if (proto_ptr(obj->pid, &proto) == -1) {
        return -1;
    }

    return proto->scenery.type;
}

// Playable rectangle of a map level, in pixels relative to tile 20100. Same
// idea as `tile_update_bounds_base`, but independent of the scroll position.
struct MapBounds {
    int map;
    int elevation;
    bool valid;
    int left;
    int top;
    int right;
    int bottom;
};

MapBounds g_bounds = { -9999, -1, false, 0, 0, 0, 0 };

void bounds_update(int elevation)
{
    int map = map_get_index_number();
    if (g_bounds.map == map && g_bounds.elevation == elevation) {
        return;
    }

    g_bounds.map = map;
    g_bounds.elevation = elevation;
    g_bounds.valid = false;

    int centerX;
    int centerY;
    tile_coord(20100, &centerX, &centerY, elevation);

    int minX = INT_MAX;
    int minY = INT_MAX;
    int maxX = INT_MIN;
    int maxY = INT_MIN;
    for (int tile = 1; tile < HEX_GRID_SIZE; tile++) {
        if (obj_scroll_blocking_at(tile, elevation) == 0) {
            int x;
            int y;
            tile_coord(tile, &x, &y, elevation);
            x -= centerX;
            y -= centerY;
            if (x < minX) minX = x;
            if (y < minY) minY = y;
            if (x > maxX) maxX = x;
            if (y > maxY) maxY = y;
        }
    }

    if (minX == INT_MAX) {
        return;
    }

    // Scroll blockers mark how far the centre of a 640x380 view may go.
    g_bounds.left = minX + 32 - 320;
    g_bounds.right = maxX - 32 + 320;
    g_bounds.top = minY + 16 - 190;
    g_bounds.bottom = maxY - 16 + 190;
    g_bounds.valid = true;
}

bool bounds_contain(int tile, int elevation)
{
    if (!g_bounds.valid) {
        return true;
    }

    int centerX;
    int centerY;
    int x;
    int y;
    tile_coord(20100, &centerX, &centerY, elevation);
    tile_coord(tile, &x, &y, elevation);
    x -= centerX;
    y -= centerY;
    return x >= g_bounds.left && x <= g_bounds.right && y >= g_bounds.top && y <= g_bounds.bottom;
}

struct TileInfo {
    int cls;
    Object* door;
    Object* exitGrid;
    bool outside;
};

// Critters are ignored on purpose: they move, the map does not.
void classify_tile(int tile, int elevation, TileInfo* info)
{
    info->cls = TILE_CLASS_FREE;
    info->door = NULL;
    info->exitGrid = NULL;
    info->outside = false;

    if (!hexGridTileIsValid(tile)) {
        info->cls = TILE_CLASS_BLOCKED;
        return;
    }

    // Outside the playable rectangle of the map there is nothing but void.
    if (!bounds_contain(tile, elevation)) {
        info->cls = TILE_CLASS_BLOCKED;
        info->outside = true;
        return;
    }

    bool blocked = false;
    for (ObjectListNode* node = agent_object_table_head(tile); node != NULL; node = node->next) {
        Object* obj = node->obj;
        if (obj->elevation != elevation || (obj->flags & OBJECT_HIDDEN) != 0) {
            continue;
        }

        int type = FID_TYPE(obj->fid);
        if (type == OBJ_TYPE_SCENERY && scenery_type(obj) == SCENERY_TYPE_DOOR) {
            info->door = obj;
        } else if (type == OBJ_TYPE_MISC) {
            if (is_exit_grid(obj)) {
                info->exitGrid = obj;
            }
        } else if ((type == OBJ_TYPE_SCENERY || type == OBJ_TYPE_WALL) && (obj->flags & OBJECT_NO_BLOCK) == 0) {
            blocked = true;
        }
    }

    if (info->door != NULL) {
        info->cls = TILE_CLASS_DOOR;
        return;
    }

    if (!blocked) {
        for (int rotation = 0; rotation < ROTATION_COUNT && !blocked; rotation++) {
            int neighbor = tile_num_in_direction(tile, rotation, 1);
            if (neighbor == tile || !hexGridTileIsValid(neighbor)) {
                continue;
            }

            for (ObjectListNode* node = agent_object_table_head(neighbor); node != NULL; node = node->next) {
                Object* obj = node->obj;
                if ((obj->flags & OBJECT_MULTIHEX) == 0 || obj->elevation != elevation) {
                    continue;
                }
                if ((obj->flags & OBJECT_HIDDEN) != 0 || (obj->flags & OBJECT_NO_BLOCK) != 0) {
                    continue;
                }
                int type = FID_TYPE(obj->fid);
                if (type == OBJ_TYPE_SCENERY || type == OBJ_TYPE_WALL) {
                    blocked = true;
                    break;
                }
            }
        }
    }

    if (blocked) {
        info->cls = TILE_CLASS_BLOCKED;
    }
}

bool tile_has_floor(int tile, int elevation)
{
    int squareTile = (tile / HEX_GRID_WIDTH / 2) * SQUARE_GRID_WIDTH + (tile % HEX_GRID_WIDTH / 2);
    if (squareTile < 0 || squareTile >= SQUARE_GRID_SIZE) {
        return false;
    }

    int frmId = square[elevation]->field_0[squareTile] & 0xFFF;
    return frmId != 1;
}

struct AreaExit {
    int map;
    int destElevation;
    int destTile;
    int tile;
    int count;
};

struct Area {
    int id; // smallest tile number in the area: stable between observations
    int size;
    int entryTile;
    bool hasFloor;
    std::vector<Object*> doors;
    std::vector<AreaExit> exits;
};

unsigned char g_tileClass[HEX_GRID_SIZE];
short g_tileArea[HEX_GRID_SIZE];
int g_bfsQueue[HEX_GRID_SIZE];
std::vector<Area> g_areas;
std::map<Object*, std::set<int> > g_doorAreas;

int tile_class_cached(int tile, int elevation, TileInfo* info)
{
    classify_tile(tile, elevation, info);
    g_tileClass[tile] = (unsigned char)info->cls;
    return info->cls;
}

void areas_flood(int areaIndex, int seed, int elevation, std::vector<int>& pendingSeeds)
{
    Area& area = g_areas[areaIndex];
    int head = 0;
    int tail = 0;

    g_bfsQueue[tail++] = seed;
    g_tileArea[seed] = (short)areaIndex;

    while (head < tail) {
        int tile = g_bfsQueue[head++];
        area.size++;
        if (tile < area.id) {
            area.id = tile;
        }
        if (!area.hasFloor && tile_has_floor(tile, elevation)) {
            area.hasFloor = true;
        }

        TileInfo info;
        classify_tile(tile, elevation, &info);
        if (info.exitGrid != NULL) {
            Object* grid = info.exitGrid;
            bool merged = false;
            for (size_t index = 0; index < area.exits.size(); index++) {
                if (area.exits[index].map == grid->data.misc.map && area.exits[index].destElevation == grid->data.misc.elevation) {
                    area.exits[index].count++;
                    if (obj_dude != NULL && tile_dist(obj_dude->tile, tile) < tile_dist(obj_dude->tile, area.exits[index].tile)) {
                        area.exits[index].tile = tile;
                    }
                    merged = true;
                    break;
                }
            }
            if (!merged) {
                AreaExit exitInfo;
                exitInfo.map = grid->data.misc.map;
                exitInfo.destElevation = grid->data.misc.elevation;
                exitInfo.destTile = grid->data.misc.tile;
                exitInfo.tile = tile;
                exitInfo.count = 1;
                area.exits.push_back(exitInfo);
            }
        }

        for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
            int next = tile_num_in_direction(tile, rotation, 1);
            if (next == tile || !hexGridTileIsValid(next)) {
                continue;
            }

            if (g_tileArea[next] != -1) {
                continue;
            }

            TileInfo nextInfo;
            int cls = g_tileClass[next];
            if (cls == TILE_CLASS_UNKNOWN || cls == TILE_CLASS_DOOR) {
                cls = tile_class_cached(next, elevation, &nextInfo);
            }

            if (cls == TILE_CLASS_FREE) {
                g_tileArea[next] = (short)areaIndex;
                g_bfsQueue[tail++] = next;
            } else if (cls == TILE_CLASS_DOOR) {
                Object* door = nextInfo.door;
                if (g_doorAreas[door].insert(areaIndex).second) {
                    area.doors.push_back(door);
                }

                for (int rotation2 = 0; rotation2 < ROTATION_COUNT; rotation2++) {
                    int beyond = tile_num_in_direction(next, rotation2, 1);
                    if (beyond != next && hexGridTileIsValid(beyond) && g_tileArea[beyond] == -1) {
                        pendingSeeds.push_back(beyond);
                    }
                }
            }
        }
    }
}

// Splits everything reachable from `startTile` (walking through doors, open or
// not) into areas.
void areas_build(int startTile, int elevation)
{
    bounds_update(elevation);
    memset(g_tileClass, TILE_CLASS_UNKNOWN, sizeof(g_tileClass));
    for (int tile = 0; tile < HEX_GRID_SIZE; tile++) {
        g_tileArea[tile] = -1;
    }
    g_areas.clear();
    g_doorAreas.clear();

    std::vector<int> pendingSeeds;
    pendingSeeds.push_back(startTile);

    TileInfo startInfo;
    classify_tile(startTile, elevation, &startInfo);
    if (startInfo.cls == TILE_CLASS_DOOR) {
        // Standing in a doorway: both sides are seeds.
        pendingSeeds.clear();
        for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
            int next = tile_num_in_direction(startTile, rotation, 1);
            if (next != startTile && hexGridTileIsValid(next)) {
                pendingSeeds.push_back(next);
            }
        }
    }

    size_t seedIndex = 0;
    while (seedIndex < pendingSeeds.size() && g_areas.size() < 60) {
        int seed = pendingSeeds[seedIndex++];
        if (g_tileArea[seed] != -1) {
            continue;
        }

        TileInfo info;
        int cls = seed == startTile ? (int)TILE_CLASS_FREE : tile_class_cached(seed, elevation, &info);
        if (cls != TILE_CLASS_FREE) {
            continue;
        }

        Area area;
        area.id = seed;
        area.size = 0;
        area.entryTile = seed;
        area.hasFloor = false;
        g_areas.push_back(area);
        areas_flood((int)g_areas.size() - 1, seed, elevation, pendingSeeds);
    }

    // A door seen from one side only may border an area found later.
    for (std::map<Object*, std::set<int> >::iterator it = g_doorAreas.begin(); it != g_doorAreas.end(); ++it) {
        for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
            int next = tile_num_in_direction(it->first->tile, rotation, 1);
            if (next != it->first->tile && hexGridTileIsValid(next) && g_tileArea[next] != -1) {
                if (it->second.insert(g_tileArea[next]).second) {
                    g_areas[g_tileArea[next]].doors.push_back(it->first);
                }
            }
        }
    }
}

// Area index of an object: its own hex, or the nearest labelled hex around it.
int area_index_of(int tile)
{
    if (!hexGridTileIsValid(tile)) {
        return -1;
    }

    if (g_tileArea[tile] != -1) {
        return g_tileArea[tile];
    }

    for (int distance = 1; distance <= 2; distance++) {
        for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
            int next = tile_num_in_direction(tile, rotation, distance);
            if (hexGridTileIsValid(next) && g_tileArea[next] != -1) {
                return g_tileArea[next];
            }
        }
    }

    return -1;
}

// The game does not ask the player to stand next to a person to talk: closer
// than `reach` hexes (9 in the game's own rule, see `action_talk_to`) with
// nothing solid in between is enough. That is how the Overseer is spoken to
// in his chair, where no floor leads, and a prisoner through the bars.
bool talk_reaches(int tile, Object* person, int reach)
{
    int distance = tile_dist(tile, person->tile);
    if ((person->flags & OBJECT_MULTIHEX) != 0) {
        distance -= 1;
    }
    if (distance >= reach) {
        return false;
    }
    return !combat_is_shot_blocked(obj_dude, tile, person->tile, person, NULL);
}

// For a person no floor leads to: the hex nearest to the person, among those
// the character could walk to (through doors), that the person can be talked
// to from. -1 when there is none.
int talk_tile_of(Object* person)
{
    int best = -1;
    int bestDistance = 99;
    for (int dy = -9; dy <= 9; dy++) {
        for (int dx = -9; dx <= 9; dx++) {
            int tile = person->tile + dy * 200 + dx;
            if (!hexGridTileIsValid(tile) || g_tileArea[tile] == -1) {
                continue;
            }
            int distance = tile_dist(tile, person->tile);
            if (distance >= bestDistance || !talk_reaches(tile, person, 9)) {
                continue;
            }
            best = tile;
            bestDistance = distance;
        }
    }

    return best;
}

std::string exit_destination(int map, int destElevation)
{
    if (map == -2) {
        return "world map";
    }

    if (map == -1) {
        return "town map / world map";
    }

    if (map == map_get_index_number()) {
        return "this map, level " + std::to_string(destElevation + 1);
    }

    if (map >= 0 && map < MAP_COUNT) {
        // Several maps of one town share a short name ("Hub" for every
        // district), so the file is named too.
        char* name = map_get_short_name(map);
        std::string text = name != NULL ? std::string(name) : ("map " + std::to_string(map));
        char file[1024]; // as long as a line of a message file can be
        if (map_get_name_idx(file, map) == 0) {
            char* dot = strchr(file, '.');
            if (dot != NULL) {
                *dot = '\0';
            }
            text += " (" + std::string(file) + ")";
        }
        if (destElevation > 0) {
            text += " level " + std::to_string(destElevation + 1);
        }
        return text;
    }

    return "map " + std::to_string(map);
}

// A script is loaded the first time something is asked of it, and that first
// time the game runs only its opening code, which is trusted to pass the
// request on. Not every script does: the elevator shaft of Vault 15 with a
// rope in it (an object made while the game runs, so nothing has been asked
// of it before) passes "use" on to the wrong procedure, and the first use
// does nothing but name the thing; the second goes down. A person clicks
// again. Here the script is loaded with a plain start first, so that the one
// use that follows is the real one.
void wake_script(Object* target)
{
    int sid;
    Script* script;
    if (target == NULL || obj_sid(target, &sid) == -1 || scr_ptr(sid, &script) == -1) {
        return;
    }

    if ((script->scr_flags & SCRIPT_FLAG_0x01) != 0) {
        return;
    }

    scr_set_objs(sid, obj_dude, target);
    exec_script_proc(sid, SCRIPT_PROC_START);
}

// ---------------------------------------------------------------------------
// Observation
// ---------------------------------------------------------------------------

struct WorldEntry {
    Object* obj;
    int dist;
    std::string kind;
    char symbol;
};

bool entry_closer(const WorldEntry& a, const WorldEntry& b)
{
    return a.dist < b.dist;
}

// The kinds of damage, in the game's order.
const char* const kDamageKinds[DAMAGE_TYPE_COUNT] = { "normal", "laser", "fire", "plasma", "electrical", "emp", "explosion" };

// What a critter's armour and hide take off a hit, for every kind of damage:
// first so many points (dt), then so many percent of the rest (dr). A fight
// weighed without it gives a man in the best armour of the game the same
// chances as a naked one.
void write_soak(JsonWriter& w, Object* critter)
{
    w.key("soak");
    w.beginObject();
    w.key("dt");
    w.beginArray();
    for (int kind = 0; kind < DAMAGE_TYPE_COUNT; kind++) {
        w.vint(stat_level(critter, STAT_DAMAGE_THRESHOLD + kind));
    }
    w.endArray();
    w.key("dr");
    w.beginArray();
    for (int kind = 0; kind < DAMAGE_TYPE_COUNT; kind++) {
        w.vint(stat_level(critter, STAT_DAMAGE_RESISTANCE + kind));
    }
    w.endArray();
    w.endObject();
}

int critter_hit_mode(Object* critter)
{
    Object* weapon = inven_right_hand(critter);
    if (weapon != NULL && item_get_type(weapon) == ITEM_TYPE_WEAPON) {
        return HIT_MODE_RIGHT_WEAPON_PRIMARY;
    }

    weapon = inven_left_hand(critter);
    if (weapon != NULL && item_get_type(weapon) == ITEM_TYPE_WEAPON) {
        return HIT_MODE_LEFT_WEAPON_PRIMARY;
    }

    return HIT_MODE_PUNCH;
}

void write_weapon(JsonWriter& w, Object* item)
{
    Proto* proto;
    if (proto_ptr(item->pid, &proto) == -1) {
        return;
    }

    const ProtoItemWeaponData& data = proto->item.data.weapon;
    w.key("weapon");
    w.beginObject();
    w.kint("dmg_min", data.minDamage);
    w.kint("dmg_max", data.maxDamage);
    w.kint("range", data.maxRange1);
    w.kint("ap", data.actionPointCost1);
    w.kint("range2", data.maxRange2);
    w.kint("ap2", data.actionPointCost2);
    // Automatic weapons: how many rounds one burst fires.
    for (int which = 0; which < 2; which++) {
        int anim = item_w_anim_weap(item, which == 0 ? HIT_MODE_RIGHT_WEAPON_PRIMARY : HIT_MODE_RIGHT_WEAPON_SECONDARY);
        if (anim == ANIM_FIRE_BURST || anim == ANIM_FIRE_CONTINUOUS) {
            w.kint("burst_rounds", data.rounds);
            w.kstr("burst_mode", which == 0 ? "primary" : "secondary");
            break;
        }
    }
    w.kint("min_st", data.minStrength);
    if (data.damageType >= 0 && data.damageType < DAMAGE_TYPE_COUNT) {
        w.kstr("dmg_kind", kDamageKinds[data.damageType]);
    }
    w.kbool("two_handed", item_w_is_2handed(item) != 0);
    // An explosion hurts everybody near where it lands, the one who caused
    // it included: 2 hexes around for what is thrown (grenades), 3 for the
    // rest (rockets). See compute_explosion_on_extras.
    {
        int damageType = item_w_damage_type(item);
        bool thrown = item_w_anim_weap(item, HIT_MODE_RIGHT_WEAPON_PRIMARY) == ANIM_THROW_ANIM;
        if (thrown && (damageType == DAMAGE_TYPE_EXPLOSION || damageType == DAMAGE_TYPE_PLASMA || damageType == DAMAGE_TYPE_EMP)) {
            w.kint("blast", 2);
        } else if (damageType == DAMAGE_TYPE_EXPLOSION) {
            w.kint("blast", 3);
        }
    }
    int skill = item_w_skill(item, HIT_MODE_RIGHT_WEAPON_PRIMARY);
    if (skill >= 0 && skill < SKILL_COUNT) {
        w.kstr("skill", kSkillIds[skill]);
        w.kint("skill_level", skill_level(obj_dude, skill));
    }
    if (data.ammoCapacity > 0) {
        w.kint("ammo", item_w_curr_ammo(item));
        w.kint("ammo_max", data.ammoCapacity);
        w.kint("caliber", data.caliber);
        int ammoPid = item_w_ammo_pid(item);
        if (ammoPid != -1 && ammoPid != 0) {
            w.kstr("ammo_name", proto_name(ammoPid));
        }
    }
    w.endObject();
}

std::string object_script_name(Object* obj);

// Whether a Stealth Boy that is switched on sits in one of its hands.
bool stealth_boy_held(Object* critter)
{
    Object* left = inven_left_hand(critter);
    Object* right = inven_right_hand(critter);
    return (left != NULL && left->pid == PROTO_ID_STEALTH_BOY_II) || (right != NULL && right->pid == PROTO_ID_STEALTH_BOY_II);
}

void write_item(JsonWriter& w, Object* item, int quantity)
{
    w.beginObject();
    w.kint("pid", item->pid);
    w.kstr("name", object_name(item));
    w.kint("qty", quantity);
    int type = item_get_type(item);
    if (type >= 0 && type < ITEM_TYPE_COUNT) {
        w.kstr("type", kItemTypes[type]);
    }
    // An item that runs a script of its own is more than its kind: one
    // tape of many carries a door's code, and it is this tape's script
    // that knows (knowledge/locks.json goes by the script's name).
    std::string itemScript = object_script_name(item);
    if (!itemScript.empty()) {
        w.kstr("script", itemScript);
    }
    if ((item->flags & OBJECT_IN_RIGHT_HAND) != 0) {
        w.kstr("equipped", "right_hand");
    } else if ((item->flags & OBJECT_IN_LEFT_HAND) != 0) {
        w.kstr("equipped", "left_hand");
    } else if ((item->flags & OBJECT_WORN) != 0) {
        w.kstr("equipped", "armor");
    }
    w.kint("weight", item_weight(item));
    w.kint("value", item_cost(item));
    if (type == ITEM_TYPE_MISC && item_m_uses_charges(item)) {
        // A thing that works on a charge (a Stealth Boy, a Geiger counter,
        // a motion sensor): what is left in it, and whether it is switched
        // on now.
        w.kint("charges", item_m_curr_charges(item));
        w.kbool("on", item_m_on(item));
    }
    if (type == ITEM_TYPE_WEAPON) {
        write_weapon(w, item);
    } else if (type == ITEM_TYPE_AMMO) {
        Proto* proto;
        if (proto_ptr(item->pid, &proto) != -1) {
            w.kint("caliber", proto->item.data.ammo.caliber);
            w.kint("rounds", item_w_curr_ammo(item));
            // `qty` counts boxes; what matters is the rounds in all of them
            // (the game's own inventory shows this number): every box but
            // the one on top is full.
            w.kint("rounds_total", item_w_max_ammo(item) * (quantity - 1) + item_w_curr_ammo(item));
        }
    } else if (type == ITEM_TYPE_ARMOR) {
        w.kint("ac", item_ar_ac(item));
        w.kint("dr", item_ar_dr(item, DAMAGE_TYPE_NORMAL));
        w.kint("dt", item_ar_dt(item, DAMAGE_TYPE_NORMAL));
        w.key("dt_all");
        w.beginArray();
        for (int kind = 0; kind < DAMAGE_TYPE_COUNT; kind++) {
            w.vint(item_ar_dt(item, kind));
        }
        w.endArray();
        w.key("dr_all");
        w.beginArray();
        for (int kind = 0; kind < DAMAGE_TYPE_COUNT; kind++) {
            w.vint(item_ar_dr(item, kind));
        }
        w.endArray();
    }
    w.endObject();
}

struct AimSpot {
    const char* name;
    int location;
};

// What "aim" accepts. The first six are also what observations report; arms
// and legs cost the same whichever side is picked.
const AimSpot kAimSpots[] = {
    { "eyes", HIT_LOCATION_EYES },
    { "head", HIT_LOCATION_HEAD },
    { "torso", HIT_LOCATION_TORSO },
    { "groin", HIT_LOCATION_GROIN },
    { "arms", HIT_LOCATION_RIGHT_ARM },
    { "legs", HIT_LOCATION_LEFT_LEG },
    { "left_arm", HIT_LOCATION_LEFT_ARM },
    { "right_arm", HIT_LOCATION_RIGHT_ARM },
    { "left_leg", HIT_LOCATION_LEFT_LEG },
    { "right_leg", HIT_LOCATION_RIGHT_LEG },
    { "arm", HIT_LOCATION_RIGHT_ARM },
    { "leg", HIT_LOCATION_LEFT_LEG },
};

const int kAimSpotsReported = 6;

int find_aim_spot(const std::string& name)
{
    for (size_t index = 0; index < sizeof(kAimSpots) / sizeof(kAimSpots[0]); index++) {
        if (name == kAimSpots[index].name) {
            return kAimSpots[index].location;
        }
    }
    return -1;
}

bool is_burst_mode(Object* critter, int hitMode)
{
    int anim = item_w_anim(critter, hitMode);
    return anim == ANIM_FIRE_BURST || anim == ANIM_FIRE_CONTINUOUS;
}

const char* attack_kind(Object* critter, int hitMode)
{
    if (is_burst_mode(critter, hitMode)) {
        return "burst";
    }

    Object* weapon = item_hit_with(critter, hitMode);
    if (weapon == NULL) {
        return "unarmed";
    }

    switch (item_w_subtype(weapon, hitMode)) {
    case ATTACK_TYPE_UNARMED:
        return "unarmed";
    case ATTACK_TYPE_MELEE:
        return "melee";
    case ATTACK_TYPE_THROW:
        return "throw";
    default:
        return "single";
    }
}

// Everybody a burst at `target` can hit besides the target: the three lines
// of fire the game sprays its rounds along.
void burst_cone(Object* target, int hitMode, std::vector<Object*>& others)
{
    Object* dude = obj_dude;
    int range = item_w_range(dude, hitMode);

    int centerTile = target->tile;
    if (obj_dist(dude, target) <= 3) {
        centerTile = tile_num_beyond(dude->tile, target->tile, 3);
    }
    int rotation = tile_dir(centerTile, dude->tile);

    int ends[3];
    ends[0] = tile_num_beyond(dude->tile, target->tile, range);
    ends[1] = tile_num_beyond(dude->tile, tile_num_in_direction(centerTile, (rotation + 1) % ROTATION_COUNT, 1), range);
    ends[2] = tile_num_beyond(dude->tile, tile_num_in_direction(centerTile, (rotation + 5) % ROTATION_COUNT, 1), range);

    for (int line = 0; line < 3; line++) {
        int current = dude->tile;
        Object* critter = dude;
        for (int guard = 0; guard < 40 && critter != NULL && current != ends[line]; guard++) {
            make_straight_path(dude, current, ends[line], NULL, &critter, 32);
            if (critter == NULL || FID_TYPE(critter->fid) != OBJ_TYPE_CRITTER) {
                break;
            }
            if (critter != target && !critter_is_dead(critter) && std::find(others.begin(), others.end(), critter) == others.end()) {
                others.push_back(critter);
            }
            if (critter->tile == current) {
                break;
            }
            current = critter->tile;
        }
    }
}

void write_attack_modes(JsonWriter& w)
{
    Object* dude = obj_dude;
    int hitModes[2];
    if (!agent_intface_hit_modes(&hitModes[0], &hitModes[1])) {
        return;
    }

    bool secondarySelected = agent_intface_secondary_selected();

    w.key("attack_modes");
    w.beginArray();
    for (int which = 0; which < 2; which++) {
        int hitMode = hitModes[which];
        if (hitMode == -1) {
            continue;
        }

        Object* weapon = item_hit_with(dude, hitMode);
        bool burst = is_burst_mode(dude, hitMode);

        w.beginObject();
        w.kstr("mode", which == 0 ? "primary" : "secondary");
        w.kstr("kind", attack_kind(dude, hitMode));
        w.kint("ap", item_w_mp_cost(dude, hitMode, false));
        w.kint("range", item_w_range(dude, hitMode));
        w.kbool("can_aim", item_w_called_shot(dude, hitMode) != 0);
        w.kbool("selected", secondarySelected == (which == 1));
        if (weapon != NULL && item_w_max_ammo(weapon) > 0) {
            w.kint("ammo", item_w_curr_ammo(weapon));
            if (burst) {
                w.kint("rounds", item_w_rounds(weapon));
            }
        }
        w.endObject();
    }
    w.endArray();
}

// Radiation, as the game keeps it (critter_check_rads, critter_process_rads).
// The count never falls by itself. The game looks at it once a day, at
// midnight, and only when a dose has come since the last look: the count
// picks a level, an Endurance roll that fails makes it one worse, and 4 to 18
// hours later the sickness of that level strikes. It takes points off the
// main stats for seven days; a main stat that falls under 1 is death. A
// sickness that strikes lifts the one in force first and wipes every other
// one that waits, so only the earliest waiting one ever strikes.
struct RadWaiting {
    bool found;
    int level;
    int time;
};

RadWaiting g_radStrikes;
RadWaiting g_radHeals;

// The last dose: on which map, when, how big before the resistance, and
// whether a fight was on (a glowing ghoul's touch is not a radioactive place).
int g_doseMap = -1;
int g_doseTime = 0;
int g_doseSize = 0;
bool g_doseInFight = false;

// Medicine at work: what the RadAway already taken will still take off the
// count and when the last of it lands, and when the protection of Rad-X
// begins to wear off.
int g_radComingOff = 0;
int g_radComingOffTime = 0;
int g_radShieldTime = 0;

void rad_drug_seen(Object* owner, void* data, int time)
{
    if (owner != obj_dude || data == NULL) {
        return;
    }
    DrugEffectEvent* event = (DrugEffectEvent*)data;
    for (int index = event->stats[0] == -2 ? 1 : 0; index < 3; index++) {
        if (event->stats[index] == STAT_CURRENT_RADIATION_LEVEL && event->modifiers[index] < 0) {
            g_radComingOff -= event->modifiers[index];
            if (time > g_radComingOffTime) {
                g_radComingOffTime = time;
            }
        }
        if (event->stats[index] == STAT_RADIATION_RESISTANCE && event->modifiers[index] < 0) {
            if (g_radShieldTime == 0 || time < g_radShieldTime) {
                g_radShieldTime = time;
            }
        }
    }
}

void rad_event_seen(Object* owner, void* data, int time)
{
    if (owner != obj_dude || data == NULL) {
        return;
    }
    RadiationEvent* event = (RadiationEvent*)data;
    RadWaiting& slot = event->isHealing ? g_radHeals : g_radStrikes;
    if (!slot.found || time < slot.time) {
        slot.found = true;
        slot.level = event->radiationLevel;
        slot.time = time;
    }
}

// Whether the sickness of this row of `rad_bonus` kills the character: the
// game's own test, on the stats as they will be once the sickness in force
// (row `inForce`, or -1) has been lifted. `by` gets the stat that fails.
bool rad_row_kills(Object* dude, int row, int inForce, int* by)
{
    for (int effect = 0; effect < 6; effect++) {
        int value = stat_get_base(dude, rad_stat[effect]) + stat_get_bonus(dude, rad_stat[effect]);
        if (inForce >= 0) {
            value -= rad_bonus[inForce][effect];
        }
        if (value + rad_bonus[row][effect] < PRIMARY_STAT_MIN) {
            if (by != NULL) {
                *by = effect;
            }
            return true;
        }
    }
    return false;
}

void write_radiation(JsonWriter& w, Object* dude)
{
    // The lowest count of each level, and the row of penalties each brings
    // when the Endurance roll fails (the level goes up by one, and a row is
    // the level less one: so the row is the level's own number).
    static const int kFrom[RADIATION_LEVEL_COUNT] = { 0, 100, 200, 400, 600, 1000 };
    // The same modifiers the game gives the roll, by level.
    static const int kRoll[RADIATION_LEVEL_COUNT] = { 2, 0, -2, -4, -6, -8 };

    g_radStrikes.found = false;
    g_radHeals.found = false;
    queue_agent_each(EVENT_TYPE_RADIATION, rad_event_seen);
    int inForce = g_radHeals.found ? g_radHeals.level - 1 : -1;
    if (inForce >= RADIATION_LEVEL_COUNT) {
        inForce = RADIATION_LEVEL_COUNT - 1;
    }

    Proto* proto = NULL;
    bool due = proto_ptr(dude->pid, &proto) != -1 && proto != NULL && (proto->critter.data.flags & CRITTER_BARTER) != 0;
    int now = game_time();

    g_radComingOff = 0;
    g_radComingOffTime = 0;
    g_radShieldTime = 0;
    queue_agent_each(EVENT_TYPE_DRUG, rad_drug_seen);

    w.key("rad");
    w.beginObject();
    w.kint("resistance", stat_level(dude, STAT_RADIATION_RESISTANCE));
    // A dose has come since the last look: the next midnight decides.
    w.kbool("look_due", due);
    w.kint("minutes_to_midnight", (24 * 60) - (now / 600) % (24 * 60));
    if (g_radComingOff > 0) {
        w.kint("coming_off", g_radComingOff);
        w.kint("coming_off_minutes", (g_radComingOffTime - now) / 600);
    }
    if (g_radShieldTime > 0) {
        w.kint("shield_minutes", (g_radShieldTime - now) / 600);
    }
    // A loaded save may be older than the dose remembered: then it never came.
    if (g_doseMap != -1 && g_doseTime <= now) {
        w.key("dose");
        w.beginObject();
        w.kbool("here", g_doseMap == map_get_index_number());
        w.kint("minutes_ago", (now - g_doseTime) / 600);
        w.kint("ticks", g_doseTime);
        w.kint("size", g_doseSize);
        w.kbool("in_fight", g_doseInFight);
        w.endObject();
    }

    int killsAt = 0;
    w.key("levels");
    w.beginArray();
    for (int level = 1; level < RADIATION_LEVEL_COUNT; level++) {
        int by = -1;
        bool kills = rad_row_kills(dude, level, inForce, &by);
        if (kills && killsAt == 0) {
            killsAt = kFrom[level];
        }
        w.beginObject();
        w.kint("from", kFrom[level]);
        // In ten: how often the Endurance roll passes and the sickness is
        // one level milder.
        int passes = stat_level(dude, STAT_ENDURANCE) + kRoll[level];
        w.kint("milder_in_10", passes < 0 ? 0 : (passes > 10 ? 10 : passes));
        w.kbool("kills", kills);
        if (kills && by >= 0 && by < 6) {
            w.kstr("by", kSpecialIds[by]);
        }
        w.key("takes");
        w.beginObject();
        for (int effect = 0; effect < 6; effect++) {
            if (rad_bonus[level][effect] != 0) {
                w.kint(kSpecialIds[effect], -rad_bonus[level][effect]);
            }
        }
        if (rad_bonus[level][6] != 0) {
            w.kint("HP", -rad_bonus[level][6]);
        }
        w.endObject();
        w.endObject();
    }
    w.endArray();
    w.kint("kills_from", killsAt);

    if (g_radStrikes.found) {
        int row = g_radStrikes.level - 1;
        if (row >= RADIATION_LEVEL_COUNT) {
            row = RADIATION_LEVEL_COUNT - 1;
        }
        w.key("strikes");
        w.beginObject();
        w.kint("level", g_radStrikes.level);
        w.kint("in_minutes", (g_radStrikes.time - now) / 600);
        w.kbool("kills", row >= 0 && rad_row_kills(dude, row, inForce, NULL));
        w.endObject();
    }
    if (g_radHeals.found) {
        w.key("in_force");
        w.beginObject();
        w.kint("level", g_radHeals.level);
        w.kint("over_in_minutes", (g_radHeals.time - now) / 600);
        w.endObject();
    }
    w.endObject();
}

void write_player(JsonWriter& w, bool full)
{
    Object* dude = obj_dude;

    w.key("player");
    w.beginObject();
    w.kstr("name", object_name(dude));
    w.kint("hp", critter_get_hits(dude));
    w.kint("max_hp", stat_level(dude, STAT_MAXIMUM_HIT_POINTS));
    w.kint("level", stat_pc_get(PC_STAT_LEVEL));
    w.kint("xp", stat_pc_get(PC_STAT_EXPERIENCE));
    w.kint("next_level_xp", stat_pc_min_exp());
    w.kint("unspent_skill_points", stat_pc_get(PC_STAT_UNSPENT_SKILL_POINTS));
    // The points of a new level appear only when the character screen is
    // opened; until then this is what tells that a level-up is waiting.
    w.kint("levels_pending", editor_levels_pending());
    w.kint("karma", stat_pc_get(PC_STAT_KARMA));
    w.kint("reputation", stat_pc_get(PC_STAT_REPUTATION));
    w.kint("ac", stat_level(dude, STAT_ARMOR_CLASS));
    w.kint("ap_max", stat_level(dude, STAT_MAXIMUM_ACTION_POINTS));
    w.kint("melee_damage", stat_level(dude, STAT_MELEE_DAMAGE));
    w.kint("sequence", stat_level(dude, STAT_SEQUENCE));
    w.kint("healing_rate", stat_level(dude, STAT_HEALING_RATE));
    w.kint("poison", critter_get_poison(dude));
    w.kint("radiation", critter_get_rads(dude));
    write_radiation(w, dude);
    w.kbool("sneaking", is_pc_flag(PC_FLAG_SNEAKING));
    // A Stealth Boy that is on, in a hand: the game halves the distance the
    // character is seen from.
    w.kbool("stealth_on", stealth_boy_held(dude));
    w.kbool("level_up_available", is_pc_flag(PC_FLAG_LEVEL_UP_AVAILABLE));

    int results = dude->data.critter.combat.results;
    w.key("injuries");
    w.beginArray();
    if ((results & DAM_CRIP_LEG_LEFT) != 0) w.vstr("crippled_left_leg");
    if ((results & DAM_CRIP_LEG_RIGHT) != 0) w.vstr("crippled_right_leg");
    if ((results & DAM_CRIP_ARM_LEFT) != 0) w.vstr("crippled_left_arm");
    if ((results & DAM_CRIP_ARM_RIGHT) != 0) w.vstr("crippled_right_arm");
    if ((results & DAM_BLIND) != 0) w.vstr("blind");
    w.endArray();

    w.key("special");
    w.beginObject();
    for (int stat = 0; stat < 7; stat++) {
        w.kint(kSpecialIds[stat], stat_level(dude, STAT_STRENGTH + stat));
    }
    w.endObject();

    w.key("skills");
    w.beginObject();
    for (int skill = 0; skill < SKILL_COUNT; skill++) {
        w.kint(kSkillIds[skill], skill_level(dude, skill));
    }
    w.endObject();

    int tagged[NUM_TAGGED_SKILLS];
    skill_get_tags(tagged, NUM_TAGGED_SKILLS);
    w.key("tag_skills");
    w.beginArray();
    for (int index = 0; index < NUM_TAGGED_SKILLS; index++) {
        if (tagged[index] >= 0 && tagged[index] < SKILL_COUNT) {
            w.vstr(kSkillIds[tagged[index]]);
        }
    }
    w.endArray();

    int traits[2];
    trait_get(&traits[0], &traits[1]);
    w.key("traits");
    w.beginArray();
    for (int index = 0; index < 2; index++) {
        if (traits[index] >= 0 && traits[index] < TRAIT_COUNT) {
            w.vstr(trait_name(traits[index]));
        }
    }
    w.endArray();

    if (full) {
        w.kint("tile", dude->tile);
        w.kint("elevation", dude->elevation);
        w.kint("caps", item_caps_total(dude));
        w.kint("carry_weight", item_total_weight(dude));
        w.kint("carry_max", stat_level(dude, STAT_CARRY_WEIGHT));

        bool rightActive = intface_is_item_right_hand() != 0;
        w.kstr("active_hand", rightActive ? "right" : "left");

        Object* right = inven_right_hand(dude);
        Object* left = inven_left_hand(dude);
        Object* armor = inven_worn(dude);
        w.key("right_hand");
        if (right != NULL) w.vstr(object_name(right)); else w.vnull();
        w.key("left_hand");
        if (left != NULL) w.vstr(object_name(left)); else w.vnull();
        w.key("armor");
        if (armor != NULL) w.vstr(object_name(armor)); else w.vnull();

        if (getenv("FALLOUT_AGENT_DEBUG") != NULL) {
            // Testing aid: which weapon the character's picture is drawn with.
            w.kint("stance", (dude->fid & 0xF000) >> 12);
            w.kint("fid_anim", (dude->fid & 0xFF0000) >> 16);
            w.kint("anim_busy", anim_busy(dude));
        }

        int hitMode;
        bool aiming;
        if (intface_get_attack(&hitMode, &aiming) != -1) {
            Object* weapon = item_hit_with(dude, hitMode);
            w.key("attack");
            w.beginObject();
            w.kstr("with", weapon != NULL ? object_name(weapon) : "unarmed");
            if (getenv("FALLOUT_AGENT_DEBUG") != NULL && weapon != NULL) {
                w.kint("weapon_stance", item_w_anim_code(weapon));
            }
            w.kint("hit_mode", hitMode);
            w.kbool("aimed", aiming);
            w.kint("ap_cost", item_w_mp_cost(dude, hitMode, aiming));
            w.kint("range", item_w_range(dude, hitMode));
            int minDamage = 0;
            int maxDamage = 0;
            if (weapon != NULL) {
                item_w_damage_min_max(weapon, &minDamage, &maxDamage);
            } else {
                minDamage = 1;
                maxDamage = stat_level(dude, STAT_UNARMED_DAMAGE) + 1 + stat_level(dude, STAT_MELEE_DAMAGE);
            }
            w.kint("dmg_min", minDamage);
            w.kint("dmg_max", maxDamage);
            int damageKind = weapon != NULL ? item_w_damage_type(weapon) : DAMAGE_TYPE_NORMAL;
            if (damageKind >= 0 && damageKind < DAMAGE_TYPE_COUNT) {
                w.kstr("dmg_kind", kDamageKinds[damageKind]);
            }
            w.endObject();
        }
        write_soak(w, dude);
        // Added to every round of a ranged weapon that lands (a perk).
        w.kint("ranged_bonus", 2 * perk_level(PERK_BONUS_RANGED_DAMAGE));

        write_attack_modes(w);
        w.kint("critical_chance", stat_level(dude, STAT_CRITICAL_CHANCE));

        w.key("inventory");
        w.beginArray();
        Inventory* inventory = &(dude->data.inventory);
        for (int index = 0; index < inventory->length; index++) {
            write_item(w, inventory->items[index].item, inventory->items[index].quantity);
        }
        w.endArray();
    }

    w.endObject();
}

void write_time(JsonWriter& w)
{
    int month;
    int day;
    int year;
    game_time_date(&month, &day, &year);

    char buf[64];
    snprintf(buf, sizeof(buf), "%04d-%02d-%02d", year, month, day);

    w.key("time");
    w.beginObject();
    w.kstr("date", buf);
    w.kint("hour", game_time_hour());
    w.kint("ticks", game_time());
    w.kint("days_played", game_time() / (10 * 60 * 60 * 24));
    w.endObject();
}

void write_quests(JsonWriter& w)
{
    static AgentQuestInfo quests[64];
    int count = agent_pipboy_quests(quests, 64);

    w.key("quests");
    w.beginArray();
    for (int index = 0; index < count; index++) {
        w.beginObject();
        w.kstr("location", quests[index].location);
        w.kstr("text", quests[index].text);
        w.kbool("completed", quests[index].completed);
        w.endObject();
    }
    w.endArray();

    // The countdown stops for good once the Water Chip is back in the Vault.
    if (num_game_global_vars > GVAR_VAULT_WATER && num_game_global_vars > GVAR_FIND_WATER_CHIP
        && game_global_vars[GVAR_FIND_WATER_CHIP] != 2) {
        w.kint("vault_water_days_left", game_global_vars[GVAR_VAULT_WATER]);
    }
}

// A place the game is counting down to its end. Its scripts start a clock in
// seconds of game time (the Master's lair under the Cathedral: 240 from his
// end; the Military Base: 300 on the clock of the Vats, which a script may
// start part-way), show "Time left" in the message window, and end the game
// when it runs out with the character still inside. The clock is game time:
// half an hour of First Aid is 1800 of those seconds. The same two variables
// the scripts read are read here; both are cleared on the world map.
void write_countdown(JsonWriter& w)
{
    static const struct {
        int gvar;
        int length;
        const char* place;
    } clocks[] = {
        { GVAR_COUNTDOWN_TO_DESTRUCTION, 240, "Cathedral" },
        { GVAR_VATS_COUNTDOWN, 300, "Military Base" },
    };

    for (size_t index = 0; index < sizeof(clocks) / sizeof(clocks[0]); index++) {
        if (clocks[index].gvar >= num_game_global_vars || game_global_vars[clocks[index].gvar] == 0) {
            continue;
        }
        w.key("countdown");
        w.beginObject();
        w.kstr("place", clocks[index].place);
        w.kint("seconds_left", clocks[index].length - (game_time() / 10 - game_global_vars[clocks[index].gvar]));
        w.endObject();
        return;
    }
}

// How long the walk to every town takes from where the party stands on the
// world map, and how long from that town on to Vault 13. Known on every
// screen of the game, so that a trip can be weighed before it is started.
void write_travel(JsonWriter& w)
{
    int x;
    int y;
    worldmap_agent_position(&x, &y);

    int known = worldmap_agent_known_towns();
    int stepsPerDay = 0;
    worldmap_travel_ticks(x, y, x, y, &stepsPerDay);

    const int homeX = kTownGrid[TOWN_VAULT_13][0] * 50 + 25;
    const int homeY = kTownGrid[TOWN_VAULT_13][1] * 50 + 25;

    w.key("travel");
    w.beginObject();
    w.kint("x", x);
    w.kint("y", y);
    w.kint("steps_per_day", stepsPerDay);
    w.key("towns");
    w.beginArray();
    for (int town = 0; town < TOWN_COUNT; town++) {
        int townX = kTownGrid[town][0] * 50 + 25;
        int townY = kTownGrid[town][1] * 50 + 25;
        w.beginObject();
        w.kint("index", town);
        w.kstr("name", kTownNames[town]);
        w.kbool("known", (known & (1 << town)) != 0);
        // Where it lies, in the units of `x` and `y` above: which way a
        // town is cannot be read from how long the walk takes.
        w.kint("x", townX);
        w.kint("y", townY);
        // 36000 ticks make an hour.
        w.kint("hours", (worldmap_travel_ticks(x, y, townX, townY, NULL) + 18000) / 36000);
        w.kint("hours_to_vault13", (worldmap_travel_ticks(townX, townY, homeX, homeY, NULL) + 18000) / 36000);
        // From this town to every town, in the order of this list: what a
        // stop on the way costs can be counted before the first step.
        w.key("hours_to");
        w.beginArray();
        for (int other = 0; other < TOWN_COUNT; other++) {
            int otherX = kTownGrid[other][0] * 50 + 25;
            int otherY = kTownGrid[other][1] * 50 + 25;
            w.vint((worldmap_travel_ticks(townX, townY, otherX, otherY, NULL) + 18000) / 36000);
        }
        w.endArray();
        w.endObject();
    }
    w.endArray();
    w.endObject();
}

std::vector<int> g_watchedGvars;

void write_gvar_changes(JsonWriter& w)
{
    if (game_global_vars == NULL || num_game_global_vars <= 0) {
        return;
    }

    w.key("gvar_changes");
    w.beginArray();
    if ((int)g_gvars.size() == num_game_global_vars) {
        int reported = 0;
        for (int index = 0; index < num_game_global_vars && reported < 60; index++) {
            if (g_gvars[index] != game_global_vars[index]) {
                w.beginArray();
                w.vint(index);
                w.vint(g_gvars[index]);
                w.vint(game_global_vars[index]);
                w.endArray();
                reported++;
            }
        }
    }
    w.endArray();

    g_gvars.assign(game_global_vars, game_global_vars + num_game_global_vars);

    // The variables of the game the other side asked to be told by value
    // (`watch_gvars`): the ones a thing on the map goes by - a force field
    // that stands for as long as its base's alarm does.
    if (!g_watchedGvars.empty()) {
        w.key("gvars");
        w.beginObject();
        for (size_t index = 0; index < g_watchedGvars.size(); index++) {
            int number = g_watchedGvars[index];
            if (number >= 0 && number < num_game_global_vars) {
                char name[16];
                snprintf(name, sizeof(name), "%d", number);
                w.kint(name, game_global_vars[number]);
            }
        }
        w.endObject();
    }
}

void write_combat_numbers(JsonWriter& w, Object* critter)
{
    Object* dude = obj_dude;

    int hitMode;
    bool aiming;
    if (intface_get_attack(&hitMode, &aiming) != -1) {
        w.kint("to_hit", determine_to_hit(dude, critter, HIT_LOCATION_UNCALLED, hitMode));

        int bad = combat_check_bad_shot(dude, critter, hitMode, aiming);
        static const char* const kBadShot[8] = { "ok", "no_ammo", "out_of_range", "not_enough_ap", "already_dead", "aim_blocked", "arm_crippled", "both_arms_crippled" };
        if (bad >= 0 && bad < 8) {
            w.kstr("shot", kBadShot[bad]);
        }

        // First thing standing on the line of fire.
        Object* blocker = NULL;
        make_straight_path(dude, dude->tile, critter->tile, NULL, &blocker, 32);
        if (blocker != NULL && blocker != critter) {
            w.kstr("blocked_by", safe_name(blocker));
            w.kbool("blocked_by_ally", FID_TYPE(blocker->fid) == OBJ_TYPE_CRITTER && isPartyMember(blocker));
        }
    }

    // The same for every way the weapon in hand can be used.
    int hitModes[2];
    if (agent_intface_hit_modes(&hitModes[0], &hitModes[1])) {
        static const char* const kBadShot[8] = { "ok", "no_ammo", "out_of_range", "not_enough_ap", "already_dead", "aim_blocked", "arm_crippled", "both_arms_crippled" };
        bool combat = isInCombat();

        w.key("modes");
        w.beginObject();
        for (int which = 0; which < 2; which++) {
            int hitMode = hitModes[which];
            if (hitMode == -1) {
                continue;
            }

            w.key(which == 0 ? "primary" : "secondary");
            w.beginObject();
            w.kint("to_hit", determine_to_hit(dude, critter, HIT_LOCATION_UNCALLED, hitMode));
            int bad = combat_check_bad_shot(dude, critter, hitMode, false);
            if (bad >= 0 && bad < 8) {
                w.kstr("shot", kBadShot[bad]);
            }

            if (item_w_called_shot(dude, hitMode)) {
                w.key("aimed");
                w.beginObject();
                for (int spot = 0; spot < kAimSpotsReported; spot++) {
                    w.kint(kAimSpots[spot].name, determine_to_hit(dude, critter, kAimSpots[spot].location, hitMode));
                }
                w.endObject();
            }

            if (is_burst_mode(dude, hitMode)) {
                std::vector<Object*> others;
                burst_cone(critter, hitMode, others);

                int enemies = 0;
                w.key("burst_also_hits");
                w.beginArray();
                for (size_t index = 0; index < others.size(); index++) {
                    Object* other = others[index];
                    bool enemy = combat && agent_combat_is_combatant(other) && other->data.critter.combat.team != dude->data.critter.combat.team;
                    if (enemy) {
                        enemies++;
                    } else {
                        // Companions and bystanders: hitting them is costly.
                        w.vstr(safe_name(other));
                    }
                }
                w.endArray();
                w.kint("burst_enemies", enemies);
            }
            w.endObject();
        }
        w.endObject();
    }

    w.kint("light", obj_get_visible_light(critter) * 100 / 65536);
    w.kint("ac", stat_level(critter, STAT_ARMOR_CLASS));
    w.kint("ap_max", stat_level(critter, STAT_MAXIMUM_ACTION_POINTS));

    // What it can do to the player. Many carry their weapon in the bag and
    // draw it in their first turn (ai_switch_weapons): a patrol of super
    // mutants met on the road stands there with empty hands, and judged by
    // its fists it is no danger at all. So a critter with nothing in hand is
    // judged by the weapon the game's own choice would have it draw.
    int enemyMode = critter_hit_mode(critter);
    Object* weapon = item_hit_with(critter, enemyMode);
    bool carried = false;
    if (weapon == NULL && !critter_is_dead(critter)) {
        Object* best = ai_search_inven(critter, 0);
        if (best != NULL) {
            weapon = best;
            carried = true;
        }
    }
    // As item_w_damage rolls it: bare hands 1 to the melee bonus plus 2; a
    // weapon swung or worn on the fist its own range plus the melee bonus.
    int minDamage = 1;
    int maxDamage = 2 + stat_level(critter, STAT_MELEE_DAMAGE);
    if (weapon != NULL) {
        item_w_damage_min_max(weapon, &minDamage, &maxDamage);
        int subtype = item_w_subtype(weapon, HIT_MODE_RIGHT_WEAPON_PRIMARY);
        if (subtype == ATTACK_TYPE_MELEE || subtype == ATTACK_TYPE_UNARMED) {
            maxDamage += stat_level(critter, STAT_MELEE_DAMAGE);
        }
        w.kstr("weapon", object_name(weapon));
        if (carried) {
            w.kbool("weapon_in_bag", true);
        }
    }
    write_soak(w, critter);
    w.key("threat");
    w.beginObject();
    int toHitYou = determine_to_hit_no_range(critter, dude, HIT_LOCATION_UNCALLED, enemyMode);
    int reach = item_w_range(critter, enemyMode);
    int attackCost = item_w_mp_cost(critter, enemyMode, false);
    if (carried) {
        // As it will be once drawn: the skill of that weapon in place of the
        // skill of its fists, the weapon's own reach and cost.
        Proto* weaponProto;
        if (proto_ptr(weapon->pid, &weaponProto) != -1) {
            toHitYou += skill_level(critter, item_w_skill(weapon, HIT_MODE_RIGHT_WEAPON_PRIMARY)) - skill_level(critter, SKILL_UNARMED);
            if (toHitYou > 95) toHitYou = 95;
            if (toHitYou < 0) toHitYou = 0;
            reach = weaponProto->item.data.weapon.maxRange1;
            attackCost = item_w_primary_mp_cost(weapon);
        }
    }
    w.kint("to_hit_you", toHitYou);
    w.kint("dmg_min", minDamage);
    w.kint("dmg_max", maxDamage);
    w.kint("range", reach);
    w.kint("ap_cost", attackCost);
    // The kind of damage: armour stops each kind differently (see "soak").
    int damageKind = weapon != NULL ? item_w_damage_type(weapon) : DAMAGE_TYPE_NORMAL;
    if (damageKind >= 0 && damageKind < DAMAGE_TYPE_COUNT) {
        w.kstr("kind", kDamageKinds[damageKind]);
    }
    // A weapon that fires bursts: every round that lands is stopped by the
    // armour on its own (see compute_damage), so a minigun is nothing to
    // heavy armour and death to a bare skin. "burst" is the weapon's first
    // way of firing (the only one a minigun or a flamer has), "burst2" its
    // second, used some of the time.
    if (weapon != NULL) {
        for (int which = 0; which < 2; which++) {
            int mode = enemyMode == HIT_MODE_LEFT_WEAPON_PRIMARY
                ? (which == 0 ? HIT_MODE_LEFT_WEAPON_PRIMARY : HIT_MODE_LEFT_WEAPON_SECONDARY)
                : (which == 0 ? HIT_MODE_RIGHT_WEAPON_PRIMARY : HIT_MODE_RIGHT_WEAPON_SECONDARY);
            int anim = item_w_anim_weap(weapon, mode);
            if ((anim == ANIM_FIRE_BURST || anim == ANIM_FIRE_CONTINUOUS) && item_w_rounds(weapon) > 0) {
                w.kint(which == 0 ? "burst" : "burst2", item_w_rounds(weapon));
            }
        }
    }
    // Its chance of a critical hit, before what the roll adds (a tenth of
    // the margin the hit was made by): on the character a critical does
    // half as much again or twice the damage, and more often than not goes
    // past the armour altogether - the one way a minigun kills a man in
    // powered armour, and how one burst took 218 points off a companion.
    w.kint("crit", stat_level(critter, STAT_CRITICAL_CHANCE));
    // Enemies hit harder or softer by the difficulty chosen in the settings.
    {
        int difficulty = COMBAT_DIFFICULTY_NORMAL;
        config_get_value(&game_config, GAME_CONFIG_PREFERENCES_KEY, GAME_CONFIG_COMBAT_DIFFICULTY_KEY, &difficulty);
        w.kint("percent", difficulty == COMBAT_DIFFICULTY_EASY ? 75 : difficulty == COMBAT_DIFFICULTY_HARD ? 125 : 100);
    }
    w.endObject();
}

// The scripts whose things are listed in the state whatever they are made
// from (`watch_scripts`).
std::set<std::string> g_watchedScripts;
std::string object_script_name(Object* obj);

bool script_is_watched(Object* obj)
{
    return !g_watchedScripts.empty() && obj->sid != -1 && g_watchedScripts.count(object_script_name(obj)) != 0;
}

void collect_world(int elevation, std::vector<WorldEntry>& critters, std::vector<WorldEntry>& things)
{
    Object* dude = obj_dude;
    Object** list;
    int count;

    count = obj_create_list(-1, elevation, OBJ_TYPE_CRITTER, &list);
    for (int index = 0; index < count; index++) {
        Object* obj = list[index];
        if (obj == dude) {
            continue;
        }
        // Some critters have no art in this release (children): they exist in
        // the map data but cannot be seen or clicked. Do not offer them.
        if (!art_exists(obj->fid)) {
            continue;
        }
        WorldEntry entry;
        entry.obj = obj;
        entry.dist = obj_dist(dude, obj);
        entry.kind = "critter";
        entry.symbol = critter_is_dead(obj) ? 'x' : 'c';
        critters.push_back(entry);
    }
    if (count > 0) {
        obj_delete_list(list);
    }

    count = obj_create_list(-1, elevation, OBJ_TYPE_ITEM, &list);
    for (int index = 0; index < count; index++) {
        Object* obj = list[index];
        WorldEntry entry;
        entry.obj = obj;
        entry.dist = obj_dist(dude, obj);
        if (item_get_type(obj) == ITEM_TYPE_CONTAINER) {
            entry.kind = "container";
            entry.symbol = 'C';
        } else {
            entry.kind = "item";
            entry.symbol = 'i';
        }
        things.push_back(entry);
    }
    if (count > 0) {
        obj_delete_list(list);
    }

    count = obj_create_list(-1, elevation, OBJ_TYPE_SCENERY, &list);
    for (int index = 0; index < count; index++) {
        Object* obj = list[index];
        int type = scenery_type(obj);
        WorldEntry entry;
        entry.obj = obj;
        entry.dist = obj_dist(dude, obj);
        switch (type) {
        case SCENERY_TYPE_DOOR:
            entry.kind = "door";
            entry.symbol = obj_is_open(obj) ? '/' : '+';
            break;
        case SCENERY_TYPE_STAIRS:
            entry.kind = "stairs";
            entry.symbol = '>';
            break;
        case SCENERY_TYPE_ELEVATOR:
            entry.kind = "elevator";
            entry.symbol = '>';
            break;
        case SCENERY_TYPE_LADDER_UP:
            entry.kind = "ladder_up";
            entry.symbol = '>';
            break;
        case SCENERY_TYPE_LADDER_DOWN:
            entry.kind = "ladder_down";
            entry.symbol = '>';
            break;
        default:
            // Plain scenery is listed only when it reacts to being used - to
            // a hand, by what it is made from, or to a skill or an item, by
            // its script being one the other side asked for (`watch_scripts`:
            // the post of a force field's emitter answers a tool and is no
            // thing a hand can use; unlisted, it could not be pointed at).
            if (obj->sid == -1 || (!proto_action_can_use(obj->pid) && !script_is_watched(obj))) {
                continue;
            }
            entry.kind = "scenery";
            entry.symbol = '*';
            break;
        }
        things.push_back(entry);
    }
    if (count > 0) {
        obj_delete_list(list);
    }

    // The same for a piece of wall that carries such a script.
    if (!g_watchedScripts.empty()) {
        count = obj_create_list(-1, elevation, OBJ_TYPE_WALL, &list);
        for (int index = 0; index < count; index++) {
            Object* obj = list[index];
            if (obj->sid == -1 || (obj->flags & OBJECT_HIDDEN) != 0 || !script_is_watched(obj)) {
                continue;
            }
            WorldEntry entry;
            entry.obj = obj;
            entry.dist = obj_dist(dude, obj);
            entry.kind = "scenery";
            entry.symbol = '*';
            things.push_back(entry);
        }
        if (count > 0) {
            obj_delete_list(list);
        }
    }

    std::sort(critters.begin(), critters.end(), entry_closer);
    std::sort(things.begin(), things.end(), entry_closer);
}

// The name of a script by its place in the list of scripts ("stuff"). The
// list is a file: each name is read once.
std::string script_name_at(int index)
{
    static std::map<int, std::string> names;

    std::map<int, std::string>::iterator known = names.find(index);
    if (known != names.end()) {
        return known->second;
    }

    char name[64];
    std::string text;
    if (scr_list_str(index, name, sizeof(name)) != -1) {
        text = name;
        size_t dot = text.find('.');
        if (dot != std::string::npos) {
            text.erase(dot);
        }
        for (size_t at = 0; at < text.size(); at++) {
            text[at] = (char)tolower((unsigned char)text[at]);
        }
    }
    names[index] = text;
    return text;
}

// The name of the script an object runs, or "" for none.
std::string object_script_name(Object* obj)
{
    Script* script;
    if (obj->sid == -1 || scr_ptr(obj->sid, &script) == -1) {
        return "";
    }

    return script_name_at(script->scr_script_idx & 0xFFFFFF);
}

// The door of a lift. The game knows these three by what they are made from
// (it shuts them behind the character when the lift moves).
bool lift_door(Object* obj)
{
    return obj->pid == PROTO_ID_0x2000099 || obj->pid == PROTO_ID_0x20001A5 || obj->pid == PROTO_ID_0x20001D6;
}

struct LiftFloor {
    int tile;
    int radius;
    int dist;
    std::string script;
};

bool lift_floor_closer(const LiftFloor& a, const LiftFloor& b)
{
    return a.dist < b.dist;
}

// The lift itself is no object: it is a script on the floor of the car
// behind the door, and the panel with the floors comes up when the character
// steps there. The game ties the two together by distance alone (a lift door
// within 4 hexes of where the character stood), and so does this: the
// floor scripts within 4 hexes of the door, the nearest first.
std::vector<LiftFloor> lift_floors(Object* door)
{
    std::vector<LiftFloor> floors;
    Script* script = scr_find_first_at(door->elevation);
    while (script != NULL) {
        int tile = builtTileGetTile(script->sp.built_tile);
        int dist = tile_dist(door->tile, tile);
        if (hexGridTileIsValid(tile) && dist <= 4 + script->sp.radius) {
            LiftFloor floor;
            floor.tile = tile;
            floor.radius = script->sp.radius;
            floor.dist = dist;
            floor.script = script_name_at(script->scr_script_idx & 0xFFFFFF);
            floors.push_back(floor);
        }
        script = scr_find_next_at();
    }
    std::sort(floors.begin(), floors.end(), lift_floor_closer);
    return floors;
}

// Which lift a floor script calls up. A script of a lift's floor hands the
// game one number when the character steps into the car - `metarule(15,
// lift)` - and that number is written in the script's own file: it is read
// there once. -1 when the script calls no lift.
int lift_of_script(const std::string& name)
{
    static std::map<std::string, int> known;

    std::map<std::string, int>::iterator found = known.find(name);
    if (found != known.end()) {
        return found->second;
    }

    int lift = -1;
    std::string path = "scripts\\" + name + ".int";
    DB_FILE* stream = db_fopen(path.c_str(), "rb");
    if (stream != NULL) {
        long size = db_filelength(stream);
        std::vector<unsigned char> data;
        if (size > 0 && size < 4 * 1024 * 1024) {
            data.resize((size_t)size);
            data.resize(db_fread(&data[0], 1, (size_t)size, stream));
        }
        db_fclose(stream);
        // push 15, push <lift>, metarule
        static const unsigned char rule[] = { 0xC0, 0x01, 0x00, 0x00, 0x00, 0x0F, 0xC0, 0x01 };
        for (size_t at = 0; at + 14 <= data.size(); at++) {
            if (memcmp(&data[at], rule, sizeof(rule)) == 0 && data[at + 12] == 0x81 && data[at + 13] == 0x0B) {
                lift = (data[at + 8] << 24) | (data[at + 9] << 16) | (data[at + 10] << 8) | data[at + 11];
                break;
            }
        }
    }
    if (lift < 0 || lift >= ELEVATOR_COUNT) {
        lift = -1;
    }
    known[name] = lift;
    return lift;
}

// The lift behind a lift door, by the game's own table: -1 when no floor
// script near the door calls one.
int lift_behind(Object* door)
{
    std::vector<LiftFloor> floors = lift_floors(door);
    for (size_t at = 0; at < floors.size(); at++) {
        int lift = lift_of_script(floors[at].script);
        if (lift != -1) {
            return lift;
        }
    }
    return -1;
}

// The name of a map's file without its ending ("BROHDENT"), or "".
std::string map_file_base(int map)
{
    char file[1024]; // as long as a line of a message file can be
    if (map < 0 || map >= MAP_COUNT || map_get_name_idx(file, map) != 0) {
        return "";
    }
    char* dot = strchr(file, '.');
    if (dot != NULL) {
        *dot = '\0';
    }
    for (char* at = file; *at != '\0'; at++) {
        *at = (char)toupper((unsigned char)*at);
    }
    return file;
}

// The floors of a lift, each with where the car goes: `"floors": [{"key":
// "G", "to": "Brotherhood (BROHDENT)", "file": "BROHDENT", "level": 1,
// "here": false}, ...]`. `map` and `elevation` say where the asking stands.
void write_lift_floors(JsonWriter& w, const char* key, int lift, int map, int elevation)
{
    char keys[ELEVATOR_LEVEL_MAX];
    int maps[ELEVATOR_LEVEL_MAX];
    int elevations[ELEVATOR_LEVEL_MAX];
    int count = elevator_agent_floors(lift, keys, maps, elevations);
    int here = elevator_agent_here(lift, map, elevation);
    w.key(key);
    w.beginArray();
    for (int at = 0; at < count; at++) {
        w.beginObject();
        w.kstr("key", std::string(1, keys[at]));
        w.kstr("to", exit_destination(maps[at], elevations[at]));
        w.kstr("file", map_file_base(maps[at]));
        w.kint("level", elevations[at] + 1);
        w.kbool("here", at == here);
        w.endObject();
    }
    w.endArray();
}

// The people who would see somebody at this container: alive, not of the
// party, close enough for their eyes and with nothing between them and one
// of the hexes around it. Which way they face is not asked: they turn and
// walk about, and a container's script keeps its alarm up for seconds.
// Returns how many, and the nearest of them.
int container_watchers(Object* container, const std::vector<WorldEntry>& critters, Object** nearest)
{
    int count = 0;
    int best = 0;
    *nearest = NULL;

    for (size_t index = 0; index < critters.size(); index++) {
        Object* critter = critters[index].obj;
        if (critter_is_dead(critter) || isPartyMember(critter) || critter->sid == -1) {
            continue;
        }
        if (critter_body_type(critter) != BODY_TYPE_BIPED || (critter->data.critter.combat.results & DAM_KNOCKED_OUT) != 0) {
            continue;
        }

        int dist = obj_dist(critter, container);
        if (dist > stat_level(critter, STAT_PERCEPTION) * 5) {
            continue;
        }

        bool sees = false;
        for (int rotation = 0; rotation < ROTATION_COUNT && !sees; rotation++) {
            int tile = tile_num_in_direction(container->tile, rotation, 1);
            if (tile == container->tile) {
                continue;
            }

            Object* standing = obj_blocking_at(obj_dude, tile, container->elevation);
            if (standing == critter) {
                sees = true;
            } else if (standing == NULL) {
                Object* obstacle = NULL;
                make_straight_path(critter, critter->tile, tile, NULL, &obstacle, 16);
                sees = obstacle == NULL || obstacle == obj_dude;
            }
        }

        if (sees) {
            if (count == 0 || dist < best) {
                best = dist;
                *nearest = critter;
            }
            count++;
        }
    }

    return count;
}

std::string area_label(int areaIndex)
{
    if (areaIndex < 0 || areaIndex >= (int)g_areas.size()) {
        return "";
    }

    return "R" + std::to_string(g_areas[areaIndex].id);
}

void write_world(JsonWriter& w, const Request& request)
{
    Object* dude = obj_dude;
    int elevation = dude->elevation;

    handles_check_map();
    areas_build(dude->tile, elevation);

    std::vector<WorldEntry> critters;
    std::vector<WorldEntry> things;
    collect_world(elevation, critters, things);

    int maxCritters = request.num("max_critters", 40);
    int maxThings = request.num("max_objects", 60);
    bool combat = isInCombat();

    // ASCII map: one character pair per hex, odd rows shifted by half a hex,
    // north is up, the player is in the middle.
    int cols = request.num("cols", 17);
    int rows = request.num("rows", 13);
    if (cols > 40) cols = 40;
    if (rows > 30) rows = 30;
    bool wantMap = request.flag("map", true);

    static short cellCol[HEX_GRID_SIZE];
    static short cellRow[HEX_GRID_SIZE];
    std::vector<std::string> lines;
    if (wantMap) {
        memset(cellCol, 0xFF, sizeof(cellCol));
        memset(cellRow, 0xFF, sizeof(cellRow));

        for (int row = -rows; row <= rows; row++) {
            int base = dude->tile;
            int steps = row < 0 ? -row : row;
            bool valid = true;
            for (int step = 1; step <= steps && valid; step++) {
                int rotation;
                if (row > 0) {
                    rotation = (step & 1) != 0 ? ROTATION_SE : ROTATION_SW;
                } else {
                    rotation = (step & 1) != 0 ? ROTATION_NE : ROTATION_NW;
                }
                int next = tile_num_in_direction(base, rotation, 1);
                if (next == base) {
                    valid = false;
                }
                base = next;
            }

            std::string line;
            if ((steps & 1) != 0) {
                line.push_back(' ');
            }

            for (int col = -cols; col <= cols; col++) {
                char symbol = ' ';
                if (valid) {
                    int tile = base;
                    bool inside = true;
                    if (col != 0) {
                        int rotation = col > 0 ? ROTATION_E : ROTATION_W;
                        int distance = col > 0 ? col : -col;
                        tile = tile_num_in_direction(base, rotation, distance);
                        // At the edge of the grid the walk stops early.
                        if (tile_dist(base, tile) != distance) {
                            inside = false;
                        }
                    }

                    if (inside && hexGridTileIsValid(tile)) {
                        cellCol[tile] = (short)((col + cols) * 2 + ((steps & 1) != 0 ? 1 : 0));
                        cellRow[tile] = (short)(row + rows);

                        TileInfo info;
                        classify_tile(tile, elevation, &info);
                        if (info.outside) {
                            symbol = ' ';
                        } else if (info.cls == TILE_CLASS_BLOCKED) {
                            symbol = '#';
                        } else if (info.cls == TILE_CLASS_DOOR) {
                            symbol = obj_is_open(info.door) ? '/' : '+';
                        } else if (info.exitGrid != NULL) {
                            symbol = 'E';
                        } else {
                            symbol = tile_has_floor(tile, elevation) ? '.' : ' ';
                        }
                    }
                }

                line.push_back(symbol);
                line.push_back(' ');
            }

            lines.push_back(line);
        }

        // Objects on top.
        for (size_t index = 0; index < things.size(); index++) {
            int tile = things[index].obj->tile;
            if (hexGridTileIsValid(tile) && cellRow[tile] >= 0 && things[index].kind != "door") {
                lines[cellRow[tile]][cellCol[tile]] = things[index].symbol;
            }
        }
        for (size_t index = 0; index < critters.size(); index++) {
            int tile = critters[index].obj->tile;
            if (hexGridTileIsValid(tile) && cellRow[tile] >= 0) {
                char symbol = critters[index].symbol;
                if (symbol == 'c' && combat && agent_combat_is_combatant(critters[index].obj) && critters[index].obj->data.critter.combat.team != dude->data.critter.combat.team) {
                    symbol = 'H';
                }
                lines[cellRow[tile]][cellCol[tile]] = symbol;
            }
        }
        lines[cellRow[dude->tile]][cellCol[dude->tile]] = '@';
    }

    // Free run in each hex direction: a cheap sense of where there is room.
    static const char* const kRotationNames[ROTATION_COUNT] = { "NE", "E", "SE", "SW", "W", "NW" };
    w.key("open");
    w.beginObject();
    for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
        int tile = dude->tile;
        int free = 0;
        while (free < 30) {
            int next = tile_num_in_direction(tile, rotation, 1);
            if (next == tile || obj_blocking_at(dude, next, elevation) != NULL) {
                break;
            }
            tile = next;
            free++;
        }
        w.kint(kRotationNames[rotation], free);
    }
    w.endObject();

    int dudeArea = area_index_of(dude->tile);
    w.kstr("area", area_label(dudeArea));

    w.key("critters");
    w.beginArray();
    int written = 0;
    for (size_t index = 0; index < critters.size() && written < maxCritters; index++) {
        Object* obj = critters[index].obj;
        bool dead = critter_is_dead(obj);

        w.beginObject();
        w.kint("id", handle_of(obj));
        w.kstr("name", safe_name(obj));
        w.kint("tile", obj->tile);
        w.kint("dist", critters[index].dist);
        w.kstr("dir", compass(dude->tile, obj->tile, elevation));
        w.kstr("area", area_label(area_index_of(obj->tile)));
        if (area_index_of(obj->tile) == -1 && !critter_is_dead(obj) && obj_action_can_talk_to(obj)) {
            // Nobody can stand next to this person, and the game does not ask
            // for it: where the person is talked to from.
            int from = talk_tile_of(obj);
            if (from != -1) {
                w.kint("talk_tile", from);
                w.kstr("talk_area", area_label(g_tileArea[from]));
            }
        }
        if (hexGridTileIsValid(obj->tile) && wantMap && cellRow[obj->tile] >= 0) {
            w.key("map_xy");
            w.beginArray();
            w.vint(cellCol[obj->tile]);
            w.vint(cellRow[obj->tile]);
            w.endArray();
        }

        if (dead) {
            w.kbool("dead", true);
            w.kint("items", obj->data.inventory.length);
            if (obj->data.inventory.length > 0) {
                // What a search of the body would show.
                w.key("carries");
                w.beginArray();
                Inventory* left = &(obj->data.inventory);
                for (int item = 0; item < left->length && item < 12; item++) {
                    w.beginObject();
                    w.kint("pid", left->items[item].item->pid);
                    w.kstr("name", object_name(left->items[item].item));
                    w.kint("qty", left->items[item].quantity);
                    w.endObject();
                }
                w.endArray();
            }
        } else {
            w.kint("hp", critter_get_hits(obj));
            w.kint("max_hp", stat_level(obj, STAT_MAXIMUM_HIT_POINTS));
            w.kint("team", obj->data.critter.combat.team);
            // How far it notices a fight: when somebody is attacked, everybody
            // within five hexes for each point of this who is turned that way
            // joins (two for each point otherwise), walls or no walls.
            w.kint("pe", stat_level(obj, STAT_PERCEPTION));
            // Experience for killing it.
            w.kint("xp", critter_kill_exps(obj));
            w.kbool("can_talk", obj_action_can_talk_to(obj) && critter_body_type(obj) == BODY_TYPE_BIPED);
            // Whether the trade button of a conversation works with them:
            // the game goes by this mark of the kind of person.
            {
                Proto* critterProto;
                if (proto_ptr(obj->pid, &critterProto) != -1 && (critterProto->critter.data.flags & CRITTER_BARTER) != 0) {
                    w.kbool("trades", true);
                }
            }
            {
                // The script a person runs: what the game's files know of
                // it beyond its conversation (one man of the Brotherhood
                // takes a certain part from whoever carries it past him).
                std::string script = object_script_name(obj);
                if (!script.empty()) {
                    w.kstr("script", script);
                }
            }
            if (isPartyMember(obj)) {
                w.kbool("party_member", true);
                Object* armor = inven_worn(obj);
                if (armor != NULL) {
                    w.kstr("armor", object_name(armor));
                }
                // How much more it can be given to carry.
                w.kint("carry_weight", item_total_weight(obj));
                w.kint("carry_max", stat_level(obj, STAT_CARRY_WEIGHT));
                w.key("carries");
                w.beginArray();
                Inventory* carried = &(obj->data.inventory);
                for (int item = 0; item < carried->length; item++) {
                    write_item(w, carried->items[item].item, carried->items[item].quantity);
                }
                w.endArray();
                // What it fights with is its own choice, and the game makes
                // it by rules of its own: it keeps what is in its hand, and
                // with empty hands it draws the dearest gun it CAN use - a
                // companion handed a laser rifle went on stabbing with her
                // knife, and the odds counted her with the rifle. So, of the
                // weapons it carries: which the game would let it fight with
                // (and why not the others), and which it would draw.
                w.key("weapons_it_can_use");
                w.beginArray();
                for (int item = 0; item < carried->length; item++) {
                    Object* thing = carried->items[item].item;
                    if (item_get_type(thing) == ITEM_TYPE_WEAPON && ai_weapon_fits(obj, thing, NULL)) {
                        w.vint(thing->pid);
                    }
                }
                w.endArray();
                w.key("weapons_it_cannot_use");
                w.beginObject();
                for (int item = 0; item < carried->length; item++) {
                    Object* thing = carried->items[item].item;
                    int why = 0;
                    if (item_get_type(thing) == ITEM_TYPE_WEAPON && !ai_weapon_fits(obj, thing, &why)) {
                        char pidText[16];
                        snprintf(pidText, sizeof(pidText), "%d", thing->pid);
                        w.kstr(pidText, why == 1 ? "body" : why == 2 ? "skill" : "arms");
                    }
                }
                w.endObject();
                // The same for the weapons in the character's own bag: which
                // of them would be of use to this companion if handed over.
                w.key("weapons_of_yours_it_can_use");
                w.beginArray();
                Inventory* mine = &(dude->data.inventory);
                for (int item = 0; item < mine->length; item++) {
                    Object* thing = mine->items[item].item;
                    if (item_get_type(thing) == ITEM_TYPE_WEAPON && ai_weapon_fits(obj, thing, NULL)) {
                        w.vint(thing->pid);
                    }
                }
                w.endArray();
                Object* inHand = inven_right_hand(obj);
                if (inHand != NULL && item_get_type(inHand) == ITEM_TYPE_WEAPON) {
                    w.kint("holds", inHand->pid);
                }
                Object* wouldDraw = ai_choice_of_weapons(obj);
                if (wouldDraw != NULL) {
                    w.kint("would_draw", wouldDraw->pid);
                }
            }
            w.kstr("facing", kRotationNames[obj->rotation % ROTATION_COUNT]);
            // The hex behind its back: pockets are picked best from there.
            int behind = tile_num_in_direction(obj->tile, (obj->rotation + 3) % ROTATION_COUNT, 1);
            if (behind != obj->tile && (behind == dude->tile || obj_blocking_at(dude, behind, elevation) == NULL)) {
                w.kint("behind_tile", behind);
            }
            if ((obj->data.critter.combat.results & DAM_KNOCKED_OUT) != 0) {
                w.kbool("knocked_out", true);
            }
            if (combat) {
                bool combatant = agent_combat_is_combatant(obj);
                w.kbool("in_combat", combatant);
                w.kbool("hostile", combatant && obj->data.critter.combat.team != dude->data.critter.combat.team);
            }
            write_combat_numbers(w, obj);
        }
        w.endObject();
        written++;
    }
    w.endArray();

    w.key("objects");
    w.beginArray();
    written = 0;
    for (size_t index = 0; index < things.size(); index++) {
        Object* obj = things[index].obj;
        // Only the nearest things are listed, but a door however far it is:
        // the ways through the map are worked out from the doors, and one
        // left out would read as a wall (the far side of a big town).
        // The same for the other ways off the level: a ladder at the far
        // end of the map is the thing most worth knowing about.
        const std::string& kind = things[index].kind;
        bool way = kind == "door" || kind == "stairs" || kind == "elevator" || kind == "ladder_up" || kind == "ladder_down";
        if (written >= maxThings && !way) {
            continue;
        }

        w.beginObject();
        w.kint("id", handle_of(obj));
        w.kstr("kind", things[index].kind);
        w.kstr("name", safe_name(obj));
        w.kint("tile", obj->tile);
        w.kint("dist", things[index].dist);
        w.kstr("dir", compass(dude->tile, obj->tile, elevation));
        w.kstr("area", area_label(area_index_of(obj->tile)));
        if (hexGridTileIsValid(obj->tile) && wantMap && cellRow[obj->tile] >= 0) {
            w.key("map_xy");
            w.beginArray();
            w.vint(cellCol[obj->tile]);
            w.vint(cellRow[obj->tile]);
            w.endArray();
        }

        if (things[index].kind == "door") {
            w.kbool("open", obj_is_open(obj) != 0);
            w.kbool("locked", obj_is_locked(obj));
            // A door that runs a script may be somebody's: the script can
            // tell its owner that it was opened (knowledge/guards.json).
            std::string doorScript = object_script_name(obj);
            if (!doorScript.empty()) {
                w.kstr("script", doorScript);
            }
            std::set<int>& sides = g_doorAreas[obj];
            w.key("connects");
            w.beginArray();
            for (std::set<int>::iterator it = sides.begin(); it != sides.end(); ++it) {
                w.vstr(area_label(*it));
            }
            w.endArray();
            if (lift_door(obj)) {
                // Where to step for the panel with the floors.
                std::vector<LiftFloor> floors = lift_floors(obj);
                w.key("lift");
                w.beginArray();
                for (size_t at = 0; at < floors.size(); at++) {
                    w.beginObject();
                    w.kint("tile", floors[at].tile);
                    w.kint("radius", floors[at].radius);
                    w.kstr("script", floors[at].script);
                    w.endObject();
                }
                w.endArray();
                // Where each floor of this lift leads, by the game's table.
                int lift = lift_behind(obj);
                if (lift != -1) {
                    write_lift_floors(w, "lift_floors", lift, map_get_index_number(), obj->elevation);
                }
            }
        } else if (things[index].kind == "item" || things[index].kind == "scenery") {
            if (things[index].kind == "item") {
                // Some furniture counts as an item and weighs far more than
                // anybody can carry.
                w.kint("weight", item_weight(obj));
            }
            // A thing that runs a script may answer to a skill or an item
            // used on it (a broken suit of armour that the Repair skill
            // mends): the script is named, and what it may do is in the
            // knowledge built from the game's files (knowledge/things.json).
            std::string script = object_script_name(obj);
            if (!script.empty()) {
                w.kstr("script", script);
            }
        } else if (things[index].kind == "container") {
            w.kbool("locked", obj_is_locked(obj));
            w.kint("items", obj->data.inventory.length);
            // A container that runs a script is somebody's: the script tells
            // the people of the place when it is touched, and in some places
            // those who see it attack at once, with no warning first.
            std::string script = object_script_name(obj);
            if (!script.empty()) {
                Object* watcher = NULL;
                int watchers = container_watchers(obj, critters, &watcher);
                w.kstr("script", script);
                w.kint("watchers", watchers);
                if (watcher != NULL) {
                    w.kint("watcher", handle_of(watcher));
                    w.kstr("watcher_name", safe_name(watcher));
                    w.kint("watcher_dist", obj_dist(watcher, obj));
                }
            }
        } else if (things[index].kind == "stairs") {
            int builtTile = obj->data.scenery.stairs.destinationBuiltTile;
            int destMap = obj->data.scenery.stairs.destinationMap;
            int destElevation = builtTileGetElevation(builtTile);
            // Stairs with no end in the map's data are moved by their
            // script: a level that does not exist is no destination (the
            // models read "this map, level 8" and climbed for it).
            if (destElevation >= 0 && destElevation < ELEVATION_COUNT) {
                w.kstr("leads_to", destMap > 0 && destMap != map_get_index_number() ? exit_destination(destMap, destElevation) : ("this map, level " + std::to_string(destElevation + 1)));
            }
        } else if (things[index].kind == "ladder_up" || things[index].kind == "ladder_down") {
            // A ladder to another map is moved by its script, and its own
            // data then names the level it stands on, or one that does not
            // exist: that is no destination.
            int destElevation = builtTileGetElevation(obj->data.scenery.ladder.destinationBuiltTile);
            if (destElevation >= 0 && destElevation < ELEVATION_COUNT && destElevation != obj->elevation) {
                w.kstr("leads_to", "this map, level " + std::to_string(destElevation + 1));
            }
        }
        if (things[index].kind == "stairs" || things[index].kind == "ladder_up" || things[index].kind == "ladder_down" || things[index].kind == "elevator") {
            // A way that a script moves is known by that script: the atlas
            // has where it leads (knowledge/maps.json, "by a script").
            std::string wayScript = object_script_name(obj);
            if (!wayScript.empty()) {
                w.kstr("script", wayScript);
            }
        }
        w.endObject();
        written++;
    }
    w.endArray();

    w.key("areas");
    w.beginArray();
    for (size_t index = 0; index < g_areas.size(); index++) {
        Area& area = g_areas[index];
        // Slivers between a door and a wall are not worth a line.
        if (area.size < 3 && area.exits.empty() && (int)index != dudeArea) {
            continue;
        }

        w.beginObject();
        w.kstr("id", area_label((int)index));
        w.kint("size", area.size);
        w.kbool("here", (int)index == dudeArea);
        w.kint("tile", area.entryTile);
        if ((int)index != dudeArea) {
            w.kint("dist", tile_dist(dude->tile, area.entryTile));
            w.kstr("dir", compass(dude->tile, area.entryTile, elevation));
        }

        w.key("doors");
        w.beginArray();
        for (size_t door = 0; door < area.doors.size(); door++) {
            w.vint(handle_of(area.doors[door]));
        }
        w.endArray();

        w.key("exits");
        w.beginArray();
        for (size_t exitIndex = 0; exitIndex < area.exits.size(); exitIndex++) {
            AreaExit& exitInfo = area.exits[exitIndex];
            w.beginObject();
            w.kstr("to", exit_destination(exitInfo.map, exitInfo.destElevation));
            w.kint("to_map", exitInfo.map);
            if (exitInfo.map == -1) {
                // The town map offers only the entrances already found: how
                // many there are tells whether going there is of any use.
                char maps[8][16];
                int count = worldmap_agent_town_entrances(map_town(map_get_index_number()), maps, 8);
                w.kint("town_entrances", count);
                w.key("town_entrance_maps");
                w.beginArray();
                for (int entrance = 0; entrance < count && entrance < 8; entrance++) {
                    w.vstr(maps[entrance]);
                }
                w.endArray();
            } else if (exitInfo.map >= 0 && exitInfo.map < MAP_COUNT && exitInfo.map != map_get_index_number()) {
                char file[1024];
                if (map_get_name_idx(file, exitInfo.map) == 0) {
                    w.kstr("to_file", file);
                }
            }
            w.kint("tile", exitInfo.tile);
            w.kint("dist", tile_dist(dude->tile, exitInfo.tile));
            w.kstr("dir", compass(dude->tile, exitInfo.tile, elevation));
            w.kint("hexes", exitInfo.count);
            w.endObject();
        }
        w.endArray();
        w.endObject();
    }
    w.endArray();

    if (wantMap) {
        w.key("ascii_map");
        w.beginArray();
        for (size_t index = 0; index < lines.size(); index++) {
            w.vstr(lines[index]);
        }
        w.endArray();
    }
}

void write_dialog(JsonWriter& w)
{
    AgentDialogInfo info;
    agent_gdialog_get(&info);
    if (!info.active) {
        return;
    }

    static const char* const kReactions[3] = { "good", "neutral", "bad" };
    bool empathy = perk_level(PERK_EMPATHY) != 0;

    w.key("dialog");
    w.beginObject();
    if (dialog_target != NULL) {
        w.kstr("npc", safe_name(dialog_target));
        if (FID_TYPE(dialog_target->fid) == OBJ_TYPE_CRITTER) {
            w.kint("npc_reaction", reaction_get(dialog_target));
            Proto* targetProto;
            w.kbool("trades", proto_ptr(dialog_target->pid, &targetProto) != -1 && (targetProto->critter.data.flags & CRITTER_BARTER) != 0);
        }
    }
    const char* script = agent_program_name(info.program);
    if (script != NULL) {
        w.kstr("script", script);
    }
    w.kstr("reply", info.reply);
    w.kint("reply_msg", info.replyMessageId);
    w.kint("node", info.choicesMade);
    if (info.lastChoiceReaction >= 49 && info.lastChoiceReaction <= 51) {
        w.kstr("last_choice_reaction", kReactions[info.lastChoiceReaction - 49]);
    }

    w.key("options");
    w.beginArray();
    for (int index = 0; index < info.optionCount; index++) {
        w.beginObject();
        w.kint("n", index + 1);
        w.kstr("text", info.options[index]);
        w.kint("msg", info.optionMessageId[index]);
        if (info.optionIq[index] != 0) {
            w.kint("requires_iq", info.optionIq[index]);
        }
        const char* proc = agent_program_procedure_name(info.program, info.optionProc[index]);
        if (proc != NULL && info.optionProc[index] != 0) {
            w.kstr("leads_to", proc);
        }
        if (empathy && info.optionReactions[index] >= 49 && info.optionReactions[index] <= 51) {
            w.kstr("reaction", kReactions[info.optionReactions[index] - 49]);
        }
        w.endObject();
    }
    w.endArray();

    w.key("unavailable");
    w.beginArray();
    for (int index = 0; index < info.rejectedCount; index++) {
        w.beginObject();
        w.kstr("text", info.rejected[index].text);
        w.kint("requires_iq", info.rejected[index].iq);
        w.endObject();
    }
    w.endArray();

    w.endObject();
}

std::string lower_copy(const std::string& text)
{
    std::string out = text;
    for (size_t index = 0; index < out.size(); index++) {
        out[index] = (char)tolower((unsigned char)out[index]);
    }
    return out;
}

void write_barter(JsonWriter& w)
{
    Object* merchant = agent_barter_merchant();
    if (merchant == NULL) {
        return;
    }

    int mod = agent_barter_price_mod();

    w.key("barter");
    w.beginObject();
    w.kstr("merchant", safe_name(merchant));
    w.kint("price_mod", mod);
    w.kint("your_caps", item_caps_total(obj_dude));
    w.key("goods");
    w.beginArray();
    Inventory* inventory = &(merchant->data.inventory);
    for (int index = 0; index < inventory->length; index++) {
        Object* item = inventory->items[index].item;
        w.beginObject();
        w.kint("pid", item->pid);
        w.kstr("name", object_name(item));
        w.kint("qty", inventory->items[index].quantity);
        int type = item_get_type(item);
        if (type >= 0 && type < ITEM_TYPE_COUNT) {
            w.kstr("type", kItemTypes[type]);
        }
        int value = item_cost(item);
        // Caps are worth their face value; everything else is marked up.
        w.kint("price", item->pid == PROTO_ID_MONEY ? value : (100 * value + mod - 1) / mod);
        if (type == ITEM_TYPE_WEAPON) {
            write_weapon(w, item);
        } else if (type == ITEM_TYPE_ARMOR) {
            w.kint("ac", item_ar_ac(item));
            w.kint("dr", item_ar_dr(item, DAMAGE_TYPE_NORMAL));
            w.kint("dt", item_ar_dt(item, DAMAGE_TYPE_NORMAL));
        }
        w.endObject();
    }
    w.endArray();
    w.endObject();
}

// The pickpocket window: what the other one carries and how risky each item is.
void write_steal(JsonWriter& w)
{
    Object* target = agent_steal_target();
    if (target == NULL) {
        return;
    }

    Object* dude = obj_dude;

    w.key("steal");
    w.beginObject();
    w.kstr("target", safe_name(target));
    w.kint("target_id", handle_of(target));
    w.kbool("party_member", isPartyMember(target));
    w.kbool("from_front", is_hit_from_front(dude, target));
    w.kint("your_skill", skill_level(dude, SKILL_STEAL));
    w.kint("moves_so_far", gStealCount);

    for (int side = 0; side < 2; side++) {
        Object* owner = side == 0 ? target : dude;
        w.key(side == 0 ? "their_items" : "your_items");
        w.beginArray();
        Inventory* inventory = &(owner->data.inventory);
        for (int index = 0; index < inventory->length; index++) {
            Object* item = inventory->items[index].item;
            if (side == 1 && (item->flags & OBJECT_EQUIPPED) != 0) {
                continue;
            }
            w.beginObject();
            w.kint("pid", item->pid);
            w.kstr("name", object_name(item));
            w.kint("qty", inventory->items[index].quantity);
            int type = item_get_type(item);
            if (type >= 0 && type < ITEM_TYPE_COUNT) {
                w.kstr("type", kItemTypes[type]);
            }
            w.kint("size", item_size(item));
            w.kint("value", item_cost(item));
            w.kint("caught_chance", agent_steal_catch_chance(dude, target, item));
            w.endObject();
        }
        w.endArray();
    }
    w.endObject();
}

void write_survey(JsonWriter& w)
{
    int mapIndex = map_get_index_number();
    w.kstr("file", map_data.name);
    w.kint("index", mapIndex);
    if (mapIndex >= 0 && mapIndex < MAP_COUNT) {
        w.kstr("name", map_get_short_name(mapIndex));
        int town = map_town(mapIndex);
        if (town >= 0 && town < TOWN_COUNT) {
            w.kstr("town", kTownNames[town]);
        }
    }

    w.key("levels");
    w.beginArray();
    for (int elevation = 0; elevation < ELEVATION_COUNT; elevation++) {
        Object** list;
        int count;

        std::map<std::string, int> exits;
        std::map<std::string, int> people;
        std::map<std::string, int> creatures;
        std::vector<std::string> passages;
        // The same ways off the level for code to follow: "via|file|level|key",
        // file "*world" for the world map and "*town" for the town map.
        std::set<std::string> links;
        int doors = 0;
        int lockedDoors = 0;
        int containers = 0;
        int items = 0;

        count = obj_create_list(-1, elevation, OBJ_TYPE_MISC, &list);
        for (int index = 0; index < count; index++) {
            if (is_exit_grid(list[index])) {
                int toMap = list[index]->data.misc.map;
                int toElevation = list[index]->data.misc.elevation;
                exits[exit_destination(toMap, toElevation)]++;
                if (toMap == -2) {
                    links.insert("exit|*world|0|");
                } else if (toMap == -1) {
                    links.insert("exit|*town|0|");
                } else if (toMap != mapIndex || toElevation != elevation) {
                    links.insert("exit|" + map_file_base(toMap) + "|" + std::to_string(toElevation + 1) + "|");
                }
            }
        }
        if (count > 0) obj_delete_list(list);

        count = obj_create_list(-1, elevation, OBJ_TYPE_SCENERY, &list);
        for (int index = 0; index < count; index++) {
            Object* obj = list[index];
            switch (scenery_type(obj)) {
            case SCENERY_TYPE_DOOR:
                doors++;
                if (obj_is_locked(obj)) lockedDoors++;
                if (lift_door(obj)) {
                    // A lift, with where each of its other floors leads.
                    int lift = lift_behind(obj);
                    char keys[ELEVATOR_LEVEL_MAX];
                    int maps[ELEVATOR_LEVEL_MAX];
                    int elevations[ELEVATOR_LEVEL_MAX];
                    int floors = elevator_agent_floors(lift, keys, maps, elevations);
                    int here = elevator_agent_here(lift, mapIndex, elevation);
                    std::string text;
                    for (int at = 0; at < floors; at++) {
                        if (at == here) {
                            continue;
                        }
                        text += (text.empty() ? "lift: floor '" : ", floor '") + std::string(1, keys[at]) + "' to "
                            + (maps[at] == mapIndex ? ("level " + std::to_string(elevations[at] + 1)) : exit_destination(maps[at], elevations[at]));
                        links.insert("lift|" + map_file_base(maps[at]) + "|" + std::to_string(elevations[at] + 1) + "|" + std::string(1, keys[at]));
                    }
                    if (!text.empty()) {
                        passages.push_back(text);
                    }
                }
                break;
            case SCENERY_TYPE_STAIRS: {
                int destMap = obj->data.scenery.stairs.destinationMap;
                int destElevation = builtTileGetElevation(obj->data.scenery.stairs.destinationBuiltTile);
                if (destElevation < 0 || destElevation >= ELEVATION_COUNT) {
                    // Stairs with no end in the map's data: a script moves
                    // whoever uses them (the atlas gets that from the scripts).
                    break;
                }
                passages.push_back("stairs to " + (destMap > 0 && destMap != mapIndex ? exit_destination(destMap, destElevation) : ("level " + std::to_string(destElevation + 1))));
                links.insert("stairs|" + map_file_base(destMap > 0 ? destMap : mapIndex) + "|" + std::to_string(destElevation + 1) + "|");
                break;
            }
            case SCENERY_TYPE_LADDER_UP:
            case SCENERY_TYPE_LADDER_DOWN:
                passages.push_back("ladder to level " + std::to_string(builtTileGetElevation(obj->data.scenery.ladder.destinationBuiltTile) + 1));
                links.insert("ladder|" + map_file_base(mapIndex) + "|" + std::to_string(builtTileGetElevation(obj->data.scenery.ladder.destinationBuiltTile) + 1) + "|");
                break;
            case SCENERY_TYPE_ELEVATOR:
                passages.push_back("elevator");
                break;
            }
        }
        if (count > 0) obj_delete_list(list);

        count = obj_create_list(-1, elevation, OBJ_TYPE_CRITTER, &list);
        for (int index = 0; index < count; index++) {
            Object* obj = list[index];
            if (obj == obj_dude || critter_is_dead(obj) || !art_exists(obj->fid)) {
                continue;
            }
            if (critter_body_type(obj) == BODY_TYPE_BIPED && proto_action_can_talk_to(obj->pid)) {
                people[safe_name(obj)]++;
            } else {
                creatures[safe_name(obj)]++;
            }
        }
        if (count > 0) obj_delete_list(list);

        // The things of the level that run a script, by the script: where
        // a thing stands that a skill or an item can be used on. People
        // too: the ways a task can be finished name a person's script
        // (knowledge/tasks.json), and where it stands is asked here.
        std::map<std::string, int> scripted;
        count = obj_create_list(-1, elevation, OBJ_TYPE_CRITTER, &list);
        for (int index = 0; index < count; index++) {
            if (list[index] == obj_dude) {
                continue;
            }
            std::string script = object_script_name(list[index]);
            if (!script.empty()) {
                scripted[script]++;
            }
        }
        if (count > 0) obj_delete_list(list);
        count = obj_create_list(-1, elevation, OBJ_TYPE_ITEM, &list);
        for (int index = 0; index < count; index++) {
            if (item_get_type(list[index]) == ITEM_TYPE_CONTAINER) {
                containers++;
            } else {
                items++;
            }
            std::string script = object_script_name(list[index]);
            if (!script.empty()) {
                scripted[script]++;
            }
        }
        if (count > 0) obj_delete_list(list);

        count = obj_create_list(-1, elevation, OBJ_TYPE_SCENERY, &list);
        for (int index = 0; index < count; index++) {
            std::string script = object_script_name(list[index]);
            if (!script.empty()) {
                scripted[script]++;
            }
        }
        if (count > 0) obj_delete_list(list);
        // (A piece of wall can carry a script too: the post of a force
        // field's emitter, which answers a tool.)
        count = obj_create_list(-1, elevation, OBJ_TYPE_WALL, &list);
        for (int index = 0; index < count; index++) {
            std::string script = object_script_name(list[index]);
            if (!script.empty()) {
                scripted[script]++;
            }
        }
        if (count > 0) obj_delete_list(list);

        // The scripts that wait on a piece of floor (they are no object):
        // a way to another map is often one of these - stairs down into a
        // cellar that the map's data knows nothing of.
        for (Script* spatial = scr_find_first_at(elevation); spatial != NULL; spatial = scr_find_next_at()) {
            std::string script = script_name_at(spatial->scr_script_idx & 0xFFFFFF);
            if (!script.empty()) {
                scripted[script]++;
            }
        }

        if (exits.empty() && people.empty() && creatures.empty() && passages.empty() && doors == 0 && containers == 0 && items == 0) {
            continue;
        }

        w.beginObject();
        w.kint("level", elevation + 1);
        w.key("exits");
        w.beginArray();
        for (std::map<std::string, int>::iterator it = exits.begin(); it != exits.end(); ++it) {
            w.vstr(it->first);
        }
        w.endArray();
        std::sort(passages.begin(), passages.end());
        passages.erase(std::unique(passages.begin(), passages.end()), passages.end());
        w.key("passages");
        w.beginArray();
        for (size_t index = 0; index < passages.size(); index++) {
            w.vstr(passages[index]);
        }
        w.endArray();
        w.key("links");
        w.beginArray();
        for (std::set<std::string>::iterator it = links.begin(); it != links.end(); ++it) {
            size_t first = it->find('|');
            size_t second = it->find('|', first + 1);
            size_t third = it->find('|', second + 1);
            w.beginObject();
            w.kstr("via", it->substr(0, first));
            w.kstr("file", it->substr(first + 1, second - first - 1));
            w.kint("level", atoi(it->substr(second + 1, third - second - 1).c_str()));
            if (third + 1 < it->size()) {
                w.kstr("key", it->substr(third + 1));
            }
            w.endObject();
        }
        w.endArray();
        w.key("people");
        w.beginObject();
        for (std::map<std::string, int>::iterator it = people.begin(); it != people.end(); ++it) {
            w.kint(it->first.c_str(), it->second);
        }
        w.endObject();
        w.key("creatures");
        w.beginObject();
        for (std::map<std::string, int>::iterator it = creatures.begin(); it != creatures.end(); ++it) {
            w.kint(it->first.c_str(), it->second);
        }
        w.endObject();
        w.kint("doors", doors);
        w.kint("locked_doors", lockedDoors);
        w.kint("containers", containers);
        w.kint("loose_items", items);
        w.key("scripted");
        w.beginObject();
        for (std::map<std::string, int>::iterator it = scripted.begin(); it != scripted.end(); ++it) {
            w.kint(it->first.c_str(), it->second);
        }
        w.endObject();
        w.endObject();
    }
    w.endArray();
}

void write_worldmap(JsonWriter& w)
{
    if (!g_worldmapValid) {
        return;
    }

    w.key("worldmap");
    w.beginObject();
    w.kint("x", g_worldmap.x);
    w.kint("y", g_worldmap.y);
    w.kint("grid_col", g_worldmap.x / 50);
    w.kint("grid_row", g_worldmap.y / 50);
    w.kbool("moving", g_worldmap.moving);
    w.kbool("can_enter", g_worldmap.can_enter);
    if (g_worldmap.moving) {
        w.kint("target_x", g_worldmap.target_x);
        w.kint("target_y", g_worldmap.target_y);
    }
    // The walk of the day (the game rolls for an ambush when `day_steps`
    // reaches `day_len`, and counts anew each time the world map is entered),
    // the table of encounters the place draws from, and whether the party has
    // halted one step short of a roll in country the travel order shuns: a
    // camp (down to the terrain map and back) starts the day anew.
    w.kint("day_steps", g_worldmap.day_steps);
    w.kint("day_len", g_worldmap.day_len);
    w.kint("encounter_table", g_worldmap.encounter_table);
    if (!g_worldmap.moving && g_worldmap.town_here < 0 && g_worldmap.day_steps + 1 >= g_worldmap.day_len
        && agent_bridge_worldmap_shuns(g_worldmap.encounter_table)) {
        w.kbool("camp_due", true);
    }
    if (g_wmWayActive) {
        // The target above is a corner of the way round the sea; this is
        // where the walk ends.
        w.key("round_the_sea_to");
        w.beginObject();
        w.kint("x", g_wmFinalX);
        w.kint("y", g_wmFinalY);
        w.endObject();
    }
    if (g_worldmap.town_here >= 0 && g_worldmap.town_here < TOWN_COUNT) {
        w.kstr("town_here", kTownNames[g_worldmap.town_here]);
    }
    static const char* const kTerrain[4] = { "desert", "mountains", "city", "ocean" };
    if (g_worldmap.terrain >= 0 && g_worldmap.terrain < 4) {
        w.kstr("terrain", kTerrain[g_worldmap.terrain]);
    }

    w.key("towns");
    w.beginArray();
    for (int town = 0; town < TOWN_COUNT; town++) {
        w.beginObject();
        w.kint("index", town);
        w.kstr("name", kTownNames[town]);
        w.kint("x", kTownGrid[town][0] * 50 + 25);
        w.kint("y", kTownGrid[town][1] * 50 + 25);
        w.kbool("known", (g_worldmap.known_towns & (1 << town)) != 0);
        w.endObject();
    }
    w.endArray();
    w.endObject();
}

void write_townmap(JsonWriter& w)
{
    if (!g_townmapValid) {
        return;
    }

    w.key("townmap");
    w.beginObject();
    if (g_townmap.town >= 0 && g_townmap.town < TOWN_COUNT) {
        w.kstr("town", kTownNames[g_townmap.town]);
    }
    w.key("entrances");
    w.beginArray();
    for (int index = 0; index < g_townmap.count; index++) {
        w.beginObject();
        w.kint("n", index + 1);
        w.kstr("name", g_townmap.names[index]);
        w.kstr("map", g_townmap.maps[index]);
        w.endObject();
    }
    w.endArray();
    w.endObject();
}

void write_buttons(JsonWriter& w)
{
    static AgentButtonInfo buttons[128];
    bool hasModal = false;
    int count = agent_gnw_collect_buttons(buttons, 128, &hasModal);

    w.kbool("modal_window", hasModal);
    w.key("buttons");
    w.beginArray();
    for (int index = 0; index < count && index < 80; index++) {
        w.beginObject();
        w.kint("x", buttons[index].x + buttons[index].width / 2);
        w.kint("y", buttons[index].y + buttons[index].height / 2);
        w.kint("w", buttons[index].width);
        w.kint("h", buttons[index].height);
        if (buttons[index].key >= 32 && buttons[index].key < 127) {
            char text[2] = { (char)buttons[index].key, '\0' };
            w.kstr("key", text);
        } else {
            w.kint("key", buttons[index].key);
        }
        w.endObject();
    }
    w.endArray();
}

void write_log(JsonWriter& w, const Request& request)
{
    unsigned int sinceMessage = (unsigned int)request.num("since_msg", 0);
    unsigned int sinceEvent = (unsigned int)request.num("since_event", 0);

    w.key("messages");
    w.beginArray();
    for (size_t index = 0; index < g_messages.size(); index++) {
        if (g_messages[index].seq > sinceMessage) {
            w.vstr(g_messages[index].text);
        }
    }
    w.endArray();
    w.kint("msg_seq", g_messageSeq);

    w.key("events");
    w.beginArray();
    for (size_t index = 0; index < g_events.size(); index++) {
        if (g_events[index].seq > sinceEvent) {
            w.raw(g_events[index].text);
        }
    }
    w.endArray();
    w.kint("event_seq", g_eventSeq);
}

void build_observation(JsonWriter& w, const Request& request)
{
    int mode = current_mode();

    w.kstr("mode", kModeNames[mode]);
    w.kbool("human", g_human);
    w.key("mode_stack");
    w.beginArray();
    for (size_t index = 0; index < g_modes.size(); index++) {
        w.vstr(kModeNames[g_modes[index]]);
    }
    w.endArray();

    bool game = in_game();
    w.kbool("in_game", game);

    if (game) {
        write_time(w);
        write_player(w, true);
        write_quests(w);
        write_countdown(w);
        write_travel(w);
        write_gvar_changes(w);

        int mapIndex = map_get_index_number();
        w.key("map");
        w.beginObject();
        w.kstr("file", map_data.name);
        w.kint("index", mapIndex);
        if (mapIndex >= 0 && mapIndex < MAP_COUNT) {
            w.kstr("name", map_get_short_name(mapIndex));
            int town = map_town(mapIndex);
            if (town >= 0 && town < TOWN_COUNT) {
                w.kstr("town", kTownNames[town]);
            } else if (num_game_global_vars > GVAR_WORLD_TERRAIN) {
                // A place on the road: the table of encounters of the country
                // it lies in (what met the party here was drawn from it).
                w.kint("encounter_table", game_global_vars[GVAR_WORLD_TERRAIN]);
            }
        }
        w.kint("level", obj_dude->elevation + 1);
        w.kbool("can_rest_here", critter_can_obj_dude_rest());
        w.endObject();

        bool combat = isInCombat();
        w.key("combat");
        w.beginObject();
        w.kbool("active", combat);
        if (combat) {
            w.kbool("your_turn", mode == AGENT_MODE_COMBAT);
            w.kint("turn", g_combatTurn);
            w.kint("ap", obj_dude->data.critter.combat.ap);
            w.kint("free_move", combat_free_move);
        }
        w.endObject();

        if (mode == AGENT_MODE_MAP || mode == AGENT_MODE_COMBAT) {
            write_world(w, request);
        }

        write_dialog(w);
    } else if ((mode == AGENT_MODE_CHARACTER_SELECT || mode == AGENT_MODE_CHARACTER_EDITOR) && obj_dude != NULL) {
        write_player(w, false);
    }

    if (mode == AGENT_MODE_BARTER && game) {
        write_barter(w);
    }

    if (mode == AGENT_MODE_LOOT && game) {
        write_steal(w);
    }

    if (mode == AGENT_MODE_ELEVATOR) {
        // The floors of this lift by the keys of its panel, and where the
        // car stands: not every lift counts its floors from 1.
        char keys[ELEVATOR_LEVEL_MAX];
        int here;
        int count = elevator_agent_panel(keys, &here);
        w.key("elevator");
        w.beginObject();
        w.key("keys");
        w.beginArray();
        for (int at = 0; at < count; at++) {
            w.vstr(std::string(1, keys[at]));
        }
        w.endArray();
        if (here >= 0) {
            w.kstr("here", std::string(1, keys[here]));
        }
        if (elevator_agent_lift() != -1) {
            write_lift_floors(w, "floors", elevator_agent_lift(), map_get_index_number(), map_elevation);
        }
        w.endObject();
    }

    if (mode == AGENT_MODE_WORLDMAP) {
        write_worldmap(w);
    } else if (mode == AGENT_MODE_TOWNMAP) {
        write_townmap(w);
    }

    if (g_boxActive) {
        w.key("message_box");
        w.beginObject();
        w.kstr("title", g_boxTitle);
        w.key("body");
        w.beginArray();
        for (size_t index = 0; index < g_boxBody.size(); index++) {
            w.vstr(g_boxBody[index]);
        }
        w.endArray();
        w.endObject();
    }

    if (mode != AGENT_MODE_MAP && mode != AGENT_MODE_COMBAT && mode != AGENT_MODE_DIALOG) {
        write_buttons(w);
    } else {
        bool hasModal = false;
        agent_gnw_collect_buttons(NULL, 0, &hasModal);
        w.kbool("modal_window", hasModal);
    }

    write_log(w, request);
}

// ---------------------------------------------------------------------------
// Screenshot
// ---------------------------------------------------------------------------

int capture_callback(int width, int height, unsigned char* buffer, unsigned char* palette)
{
    FILE* stream = fopen(g_shotPath.c_str(), "wb");
    if (stream == NULL) {
        g_shotOk = false;
        return -1;
    }

    unsigned char header[14] = { 'F', 'S', 'H', 'O', 'T', '1' };
    header[6] = (unsigned char)(width & 0xFF);
    header[7] = (unsigned char)((width >> 8) & 0xFF);
    header[8] = (unsigned char)((width >> 16) & 0xFF);
    header[9] = (unsigned char)((width >> 24) & 0xFF);
    header[10] = (unsigned char)(height & 0xFF);
    header[11] = (unsigned char)((height >> 8) & 0xFF);
    header[12] = (unsigned char)((height >> 16) & 0xFF);
    header[13] = (unsigned char)((height >> 24) & 0xFF);

    fwrite(header, 1, sizeof(header), stream);
    fwrite(palette, 1, 768, stream);
    fwrite(buffer, 1, (size_t)width * (size_t)height, stream);
    fclose(stream);

    g_shotOk = true;
    return 0;
}

// ---------------------------------------------------------------------------
// Input scripts
// ---------------------------------------------------------------------------

void mouse_script_clear()
{
    g_mouseSteps.clear();
    g_mouseIndex = 0;
    g_mouseButtons = 0;
}

void mouse_script_add(int x, int y, int buttons, int polls)
{
    // Never park the cursor on the very edge: that scrolls the map.
    int maxX = scr_size.lrx - 1;
    int maxY = scr_size.lry - 1;
    if (x < 1) x = 1;
    if (y < 1) y = 1;
    if (x > maxX) x = maxX;
    if (y > maxY) y = maxY;

    MouseStep step;
    step.x = x;
    step.y = y;
    step.buttons = buttons;
    step.polls = polls;
    g_mouseSteps.push_back(step);
}

void mouse_script_click(int x, int y, int button)
{
    mouse_script_add(x, y, 0, 3);
    mouse_script_add(x, y, button, 3);
    mouse_script_add(x, y, 0, 3);
}

// For the person watching: the cursor travels to (x, y) instead of jumping
// there, and stays for `holdPolls` reads of the mouse.
void mouse_script_glide(int x, int y, int holdPolls)
{
    int fromX;
    int fromY;
    mouse_get_position(&fromX, &fromY);

    const int steps = 14;
    for (int step = 1; step < steps; step++) {
        mouse_script_add(fromX + (x - fromX) * step / steps, fromY + (y - fromY) * step / steps, 0, 1);
    }
    mouse_script_add(x, y, 0, holdPolls < 1 ? 1 : holdPolls);
}

// Where on the screen the button that sends `key` is: a point inside it,
// towards its left end, where the text of a dialog line starts.
bool button_point(int key, int* xPtr, int* yPtr)
{
    static AgentButtonInfo buttons[160];
    int count = agent_gnw_collect_buttons(buttons, 160, NULL);
    for (int index = 0; index < count; index++) {
        if (buttons[index].key == key && buttons[index].width > 0 && buttons[index].height > 0) {
            int inset = buttons[index].width / 2;
            if (inset > 60) {
                inset = 60;
            }
            *xPtr = buttons[index].x + inset;
            *yPtr = buttons[index].y + buttons[index].height / 2;
            return true;
        }
    }
    return false;
}

// Cosmetic: show the cursor over the thing the player is acting on.
void point_at(Object* obj)
{
    if (obj == NULL || obj == obj_dude || !hexGridTileIsValid(obj->tile)) {
        return;
    }

    int x;
    int y;
    tile_center(obj->tile, obj->elevation, &x, &y);
    if (x > 4 && y > 4 && x < scr_size.lrx - 4 && y < scr_size.lry - 104) {
        mouse_script_add(x, y, 0, 2);
    }
}

void key_script_clear()
{
    g_keySteps.clear();
    g_keyIndex = 0;
}

void key_script_add(int code, unsigned int delay)
{
    KeyStep step;
    step.code = code;
    step.delay = delay;
    g_keySteps.push_back(step);
}

int key_code_from_name(const std::string& name)
{
    static const struct {
        const char* name;
        int code;
    } kKeys[] = {
        { "escape", KEY_ESCAPE },
        { "esc", KEY_ESCAPE },
        { "enter", KEY_RETURN },
        { "return", KEY_RETURN },
        { "space", KEY_SPACE },
        { "tab", KEY_TAB },
        { "backspace", KEY_BACKSPACE },
        { "up", KEY_ARROW_UP },
        { "down", KEY_ARROW_DOWN },
        { "left", KEY_ARROW_LEFT },
        { "right", KEY_ARROW_RIGHT },
        { "home", KEY_HOME },
        { "end", KEY_END },
        { "pageup", KEY_PAGE_UP },
        { "pagedown", KEY_PAGE_DOWN },
        { "delete", KEY_DELETE },
        { "f1", KEY_F1 },
        { "f2", KEY_F2 },
        { "f3", KEY_F3 },
        { "f4", KEY_F4 },
        { "f5", KEY_F5 },
        { "f6", KEY_F6 },
        { "f7", KEY_F7 },
        { "f10", KEY_F10 },
    };

    if (name.empty()) {
        return -1;
    }

    if (name.size() == 1) {
        return (unsigned char)name[0];
    }

    std::string lower = name;
    for (size_t index = 0; index < lower.size(); index++) {
        lower[index] = (char)tolower((unsigned char)lower[index]);
    }

    for (size_t index = 0; index < sizeof(kKeys) / sizeof(kKeys[0]); index++) {
        if (lower == kKeys[index].name) {
            return kKeys[index].code;
        }
    }

    bool numeric = true;
    for (size_t index = 0; index < name.size(); index++) {
        if (!isdigit((unsigned char)name[index])) {
            numeric = false;
            break;
        }
    }

    return numeric ? atoi(name.c_str()) : -1;
}

// ---------------------------------------------------------------------------
// Responses
// ---------------------------------------------------------------------------

void send_error(int id, const std::string& error)
{
    JsonWriter w;
    w.beginObject();
    w.kint("id", id);
    w.kbool("ok", false);
    w.kstr("error", error);
    w.endObject();
    net_send(w.s);
}

void begin_action(const Request& request, unsigned int minMs, unsigned int maxMs, unsigned int settleMs)
{
    g_action.id = request.num("id", 0);
    g_action.cmd = request.str("cmd");
    g_action.start = 0;
    g_action.started = false;
    g_action.minMs = minMs;
    g_action.maxMs = maxMs;
    g_action.settleMs = settleMs;
    g_action.idleSince = 0;
    g_action.idle = false;
    g_action.failed = false;
    g_action.executed = true;
    g_action.error.clear();
    g_action.extra.clear();
    g_action.messageSeq = g_messageSeq;
    g_action.target = NULL;
    g_action.legEnd = -1;
    g_running = true;
}

void queue_world_action(const Request& request, unsigned int maxMs)
{
    begin_action(request, 200, maxMs, 250);
    g_action.executed = false;
    g_pending = request;
    g_hasPending = true;
}

void fail_action(const std::string& error)
{
    g_action.failed = true;
    g_action.error = error;
}

bool world_ready(std::string& error)
{
    int mode = current_mode();
    if (mode != AGENT_MODE_MAP && mode != AGENT_MODE_COMBAT) {
        error = std::string("not available on this screen (") + kModeNames[mode] + ")";
        return false;
    }

    bool hasModal = false;
    agent_gnw_collect_buttons(NULL, 0, &hasModal);
    if (hasModal) {
        error = "a window is open on top of the map";
        return false;
    }

    if (obj_dude == NULL || critter_is_dead(obj_dude)) {
        error = "the character is dead";
        return false;
    }

    return true;
}

// ---------------------------------------------------------------------------
// World actions (executed from the map loop / the combat turn loop)
// ---------------------------------------------------------------------------

int find_skill(const std::string& name)
{
    for (int skill = 0; skill < SKILL_COUNT; skill++) {
        if (name == kSkillIds[skill]) {
            return skill;
        }
    }
    return -1;
}

int available_ap()
{
    if (!isInCombat()) {
        return -1;
    }
    return combat_free_move + obj_dude->data.critter.combat.ap;
}

int g_routeParent[HEX_GRID_SIZE];

// Breadth-first route over free hexes from the character to `goal` (or to a
// hex next to it when the goal itself is taken). The engine's path finder
// only looks a short way ahead; this one sees the whole level.
// A companion standing in a doorway must not cut the map in two.
// `through`: 0 nothing, 1 companions, 2 anybody alive (to find out whether a
// way is shut for good or only has somebody standing in it).
bool blocks_route(int tile, int elevation, int through)
{
    Object* blocker = obj_blocking_at(obj_dude, tile, elevation);
    if (blocker == NULL) {
        return false;
    }
    if (through >= 1 && FID_TYPE(blocker->fid) == OBJ_TYPE_CRITTER && !critter_is_dead(blocker) && (through >= 2 || isPartyMember(blocker))) {
        return false;
    }
    return true;
}

// The exit that lies on a hex, or NULL.
Object* exit_grid_at(int tile, int elevation)
{
    for (ObjectListNode* node = agent_object_table_head(tile); node != NULL; node = node->next) {
        Object* obj = node->obj;
        if (obj->elevation == elevation && (obj->flags & OBJECT_HIDDEN) == 0 && is_exit_grid(obj)) {
            return obj;
        }
    }

    return NULL;
}

// An exit acts the moment it is stepped on. A way to somewhere else on the
// map therefore goes round every exit, and a way to an exit goes round the
// exits that lead elsewhere (`acrossExits` switches this off, to find out
// whether an exit is all that is in the way).
//
// With `within` the way ends on the first hex that person can be talked to
// from (see `talk_reaches`), not next to `goal`.
bool plan_route(int goal, std::vector<int>& route, int throughParty = 0, bool acrossExits = false, Object* within = NULL, int reach = 0)
{
    Object* dude = obj_dude;
    int elevation = dude->elevation;
    int start = dude->tile;

    route.clear();
    if (!hexGridTileIsValid(goal)) {
        return false;
    }

    bounds_update(elevation);

    bool goalFree = obj_blocking_at(dude, goal, elevation) == NULL;
    Object* goalExit = exit_grid_at(goal, elevation);

    for (int tile = 0; tile < HEX_GRID_SIZE; tile++) {
        g_routeParent[tile] = -2;
    }

    int head = 0;
    int tail = 0;
    g_bfsQueue[tail++] = start;
    g_routeParent[start] = -1;

    int reached = -1;
    while (head < tail && reached == -1) {
        int tile = g_bfsQueue[head++];
        for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
            int next = tile_num_in_direction(tile, rotation, 1);
            if (next == tile || !hexGridTileIsValid(next) || g_routeParent[next] != -2) {
                continue;
            }

            if (within == NULL && next == goal && !goalFree) {
                // Standing next to it is as close as one gets.
                reached = tile;
                break;
            }

            if (!bounds_contain(next, elevation) || blocks_route(next, elevation, throughParty)) {
                g_routeParent[next] = -3;
                continue;
            }

            if (!acrossExits && next != goal) {
                Object* grid = exit_grid_at(next, elevation);
                if (grid != NULL && !(goalExit != NULL && grid->data.misc.map == goalExit->data.misc.map && grid->data.misc.elevation == goalExit->data.misc.elevation)) {
                    g_routeParent[next] = -3;
                    continue;
                }
            }

            g_routeParent[next] = tile;
            if (within != NULL ? talk_reaches(next, within, reach) : next == goal) {
                reached = next;
                break;
            }
            g_bfsQueue[tail++] = next;
        }
    }

    if (reached == -1) {
        return false;
    }

    for (int tile = reached; tile != -1; tile = g_routeParent[tile]) {
        route.push_back(tile);
    }
    std::reverse(route.begin(), route.end());
    return true;
}

// Walks along a planned route as far as the engine can path in one go.
// Reports whether that leg ends at the destination. In a fight `maxSteps`
// (when above zero) is the most hexes the leg may take.
bool start_route(int goal, bool run, std::string& error, int maxSteps = 0)
{
    Object* dude = obj_dude;
    std::vector<int> route;

    if (!plan_route(goal, route)) {
        // Is it only a companion in the way? Ask it to step aside.
        if (!isInCombat() && plan_route(goal, route, 1)) {
            for (size_t index = 1; index < route.size(); index++) {
                Object* blocker = obj_blocking_at(dude, route[index], dude->elevation);
                if (blocker == NULL) {
                    continue;
                }

                int best = -1;
                for (int distance = 1; distance <= 2 && best == -1; distance++) {
                    for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
                        int tile = tile_num_in_direction(blocker->tile, rotation, distance);
                        if (tile == blocker->tile || tile == dude->tile || !bounds_contain(tile, dude->elevation)) {
                            continue;
                        }
                        if (std::find(route.begin(), route.end(), tile) != route.end()) {
                            continue;
                        }
                        if (obj_blocking_at(blocker, tile, dude->elevation) != NULL) {
                            continue;
                        }
                        if (make_path(blocker, blocker->tile, tile, NULL, 1) <= 0) {
                            continue;
                        }
                        best = tile;
                        break;
                    }
                }

                if (best == -1) {
                    error = "your companion " + safe_name(blocker) + " blocks the way and has no room to step aside (walk away so that it follows, or tell it to wait elsewhere)";
                    return false;
                }

                register_clear(blocker);
                register_begin(ANIMATION_REQUEST_RESERVED);
                register_object_move_to_tile(blocker, best, blocker->elevation, -1, 0);
                if (register_end() != 0) {
                    error = "your companion " + safe_name(blocker) + " blocks the way";
                    return false;
                }

                g_action.target = blocker;
                JsonWriter extra;
                extra.beginObject();
                extra.kbool("arrived", false);
                extra.kint("remaining", (long long)route.size() - 1);
                extra.kstr("pushed", safe_name(blocker));
                extra.endObject();
                g_action.extra = extra.s;
                add_message(safe_name(blocker) + " steps out of your way.");
                return true;
            }
        }

        // Is the way shut, or is somebody only standing in it?
        std::vector<int> through;
        if (plan_route(goal, through, 2)) {
            for (size_t index = 1; index < through.size(); index++) {
                Object* blocker = obj_blocking_at(dude, through[index], dude->elevation);
                if (blocker != NULL && FID_TYPE(blocker->fid) == OBJ_TYPE_CRITTER) {
                    error = std::string("no path: ") + safe_name(blocker) + " is standing in the way (wait a few seconds and try again, or come from another side)";
                    return false;
                }
            }
        }

        // Is it another exit that lies in the way?
        std::vector<int> across;
        if (plan_route(goal, across, 0, true)) {
            for (size_t index = 1; index + 1 < across.size(); index++) {
                Object* grid = exit_grid_at(across[index], dude->elevation);
                if (grid != NULL) {
                    error = "no path: the only way there crosses the exit to " + exit_destination(grid->data.misc.map, grid->data.misc.elevation)
                        + ", and an exit acts as soon as it is stepped on. That place cannot be reached on foot from here.";
                    return false;
                }
            }
        }

        error = "no path to that place (blocked, behind a closed door, or cut off)";
        return false;
    }

    if (route.size() <= 1) {
        error = "already there";
        return false;
    }

    // The route is walked in legs, each by the game's own path finder, and
    // that one knows nothing of exits: a leg that would cross an exit leading
    // elsewhere is cut shorter until it does not.
    static unsigned char legRotations[3200];
    Object* goalExit = exit_grid_at(goal, dude->elevation);
    int last = (int)route.size() - 1;
    int chosen = -1;
    int chosenLength = 0;
    for (int index = last; index >= 1; index -= (index > 12 ? 4 : 1)) {
        int length = make_path(dude, dude->tile, route[index], legRotations, 1);
        if (length <= 0) {
            continue;
        }

        bool crosses = false;
        int tile = dude->tile;
        for (int step = 0; step < length && step < (int)sizeof(legRotations); step++) {
            tile = tile_num_in_direction(tile, legRotations[step], 1);
            if (tile == goal) {
                break;
            }
            Object* grid = exit_grid_at(tile, dude->elevation);
            if (grid != NULL && !(goalExit != NULL && grid->data.misc.map == goalExit->data.misc.map && grid->data.misc.elevation == goalExit->data.misc.elevation)) {
                crosses = true;
                break;
            }
        }

        if (!crosses) {
            chosen = index;
            chosenLength = length;
            break;
        }
    }

    if (chosen == -1) {
        error = "cannot start moving along the route";
        return false;
    }

    // In a fight a leg is as long as the action points allow, or as short as
    // the order says. The game walks to a free hex for as long as there are
    // action points, whatever number comes with the order: the leg itself is
    // cut to the hex that many steps along it.
    int legEnd = route[chosen];
    int cutOff = 0;
    if (isInCombat() && maxSteps > 0 && maxSteps < chosenLength) {
        int tile = dude->tile;
        for (int step = 0; step < maxSteps && step < (int)sizeof(legRotations); step++) {
            tile = tile_num_in_direction(tile, legRotations[step], 1);
        }
        legEnd = tile;
        cutOff = chosenLength - maxSteps;
    }

    register_clear(dude);
    register_begin(ANIMATION_REQUEST_RESERVED);
    if (isInCombat()) {
        register_object_move_to_tile(dude, legEnd, dude->elevation, available_ap(), 0);
    } else if (run) {
        register_object_run_to_tile(dude, route[chosen], dude->elevation, -1, 0);
    } else {
        register_object_move_to_tile(dude, route[chosen], dude->elevation, -1, 0);
    }

    if (register_end() != 0) {
        error = "the character cannot move right now";
        return false;
    }

    g_action.extra = std::string("{\"arrived\":") + (chosen == last && cutOff == 0 ? "true" : "false") + ",\"remaining\":" + std::to_string(last - chosen + cutOff) + "}";
    if (!isInCombat()) {
        g_action.legEnd = route[chosen];
        g_action.legMap = map_get_index_number();
        g_action.legElevation = dude->elevation;
        g_action.legLeft = last - chosen;
    }
    return true;
}

bool start_move(int tile, bool run, std::string& error)
{
    Object* dude = obj_dude;

    if (!hexGridTileIsValid(tile)) {
        error = "invalid tile";
        return false;
    }

    if (tile == dude->tile) {
        error = "already there";
        return false;
    }

    int ap = available_ap();
    if (ap == 0) {
        error = "no action points left";
        return false;
    }

    if (make_path(dude, dude->tile, tile, NULL, 1) == 0) {
        // The hex itself may be taken: settle for a free neighbour.
        int best = -1;
        int bestLength = 0;
        for (int distance = 1; distance <= 2 && best == -1; distance++) {
            for (int rotation = 0; rotation < ROTATION_COUNT; rotation++) {
                int next = tile_num_in_direction(tile, rotation, distance);
                if (!hexGridTileIsValid(next) || next == dude->tile) {
                    continue;
                }
                int length = make_path(dude, dude->tile, next, NULL, 1);
                if (length > 0 && (best == -1 || length < bestLength)) {
                    best = next;
                    bestLength = length;
                }
            }
        }

        if (best == -1) {
            error = "no path to that tile (blocked, behind a closed door, or too far)";
            return false;
        }

        tile = best;
    }

    register_clear(dude);
    register_begin(ANIMATION_REQUEST_RESERVED);
    if (run && !isInCombat()) {
        register_object_run_to_tile(dude, tile, dude->elevation, ap, 0);
    } else {
        register_object_move_to_tile(dude, tile, dude->elevation, ap, 0);
    }

    if (register_end() != 0) {
        error = "the character cannot move right now";
        return false;
    }

    return true;
}

int direction_target(const std::string& dir, int distance)
{
    Object* dude = obj_dude;
    int tile = dude->tile;

    std::string upper = dir;
    for (size_t index = 0; index < upper.size(); index++) {
        upper[index] = (char)toupper((unsigned char)upper[index]);
    }

    for (int step = 0; step < distance; step++) {
        int rotation;
        if (upper == "NE") {
            rotation = ROTATION_NE;
        } else if (upper == "E") {
            rotation = ROTATION_E;
        } else if (upper == "SE") {
            rotation = ROTATION_SE;
        } else if (upper == "SW") {
            rotation = ROTATION_SW;
        } else if (upper == "W") {
            rotation = ROTATION_W;
        } else if (upper == "NW") {
            rotation = ROTATION_NW;
        } else if (upper == "N") {
            rotation = (step & 1) != 0 ? ROTATION_NW : ROTATION_NE;
        } else if (upper == "S") {
            rotation = (step & 1) != 0 ? ROTATION_SW : ROTATION_SE;
        } else {
            return -1;
        }

        int next = tile_num_in_direction(tile, rotation, 1);
        if (next == tile) {
            break;
        }
        tile = next;
    }

    return tile;
}

Object* inventory_item(int pid)
{
    return inven_pid_is_carried_ptr(obj_dude, pid);
}

void spend_inventory_ap()
{
    // Using the inventory in combat costs action points in the real game.
    if (isInCombat()) {
        int cost = 2;
        int& ap = obj_dude->data.critter.combat.ap;
        ap = ap > cost ? ap - cost : 0;
        intface_update_move_points(ap, combat_free_move);
    }
}

int examine_sink_active = 0;
std::string g_examineText;

void examine_sink(char* string)
{
    if (string != NULL) {
        if (!g_examineText.empty()) {
            g_examineText += " ";
        }
        g_examineText += string;
    }
}

// The picture of the character has to hold what the character holds. A
// change of weapon that is cut short (an enemy starts the fight while the old
// weapon is being put away) leaves the picture with the old one, and the game
// then drops every attack without a word: it has no frames of, say, a knife
// thrust made from a pistol stance.
void sync_stance()
{
    Object* dude = obj_dude;
    if (dude == NULL || anim_busy(dude) != 0 || critter_is_prone(dude)) {
        return;
    }
    if (FID_TYPE(dude->fid) != OBJ_TYPE_CRITTER || ((dude->fid & 0xFF0000) >> 16) != ANIM_STAND) {
        return;
    }

    Object* held = intface_is_item_right_hand() != 0 ? inven_right_hand(dude) : inven_left_hand(dude);
    int wanted = held != NULL && item_get_type(held) == ITEM_TYPE_WEAPON ? item_w_anim_code(held) : 0;
    if (((dude->fid & 0xF000) >> 12) == wanted) {
        return;
    }

    int fid = art_id(OBJ_TYPE_CRITTER, dude->fid & 0xFFF, ANIM_STAND, wanted, dude->rotation + 1);
    if (!art_exists(fid)) {
        return;
    }

    Rect rect;
    if (obj_change_fid(dude, fid, &rect) == 0) {
        tile_refresh_rect(&rect, dude->elevation);
    }
}

// A Stealth Boy hides the character while it is switched on AND sits in a
// hand. The game keeps the two in step in its inventory screen (a thing
// leaves a hand by leaving the bag and coming back); the hands are changed
// here without that screen, so the mark of being hidden is set to what the
// hands hold.
void sync_stealth()
{
    Object* dude = obj_dude;
    if (dude == NULL) {
        return;
    }
    // (A thing marked as being in both hands - left so by an earlier build -
    // stays in the hand in use only.)
    Inventory* carried = &(dude->data.inventory);
    for (int index = 0; index < carried->length; index++) {
        Object* thing = carried->items[index].item;
        if ((thing->flags & OBJECT_IN_LEFT_HAND) != 0 && (thing->flags & OBJECT_IN_RIGHT_HAND) != 0) {
            thing->flags &= ~(intface_is_item_right_hand() != 0 ? OBJECT_IN_LEFT_HAND : OBJECT_IN_RIGHT_HAND);
            intface_update_items(false);
        }
    }

    bool held = stealth_boy_held(dude);
    bool hidden = (dude->flags & OBJECT_TRANS_GLASS) != 0;
    if (held == hidden) {
        return;
    }
    if (held) {
        dude->flags |= OBJECT_TRANS_GLASS;
    } else {
        dude->flags &= ~OBJECT_TRANS_GLASS;
    }
    Rect rect;
    obj_bound(dude, &rect);
    tile_refresh_rect(&rect, dude->elevation);
}

void execute_world_now(const Request& request);

// Every action ends with the mark of being hidden set to what the hands hold.
void execute_world(const Request& request)
{
    execute_world_now(request);
    sync_stealth();
}

void execute_world_now(const Request& request)
{
    std::string cmd = request.str("cmd");
    std::string error;
    Object* dude = obj_dude;

    if (!world_ready(error)) {
        fail_action(error);
        return;
    }

    sync_stance();
    sync_stealth();

    Object* target = NULL;
    if (request.has("obj")) {
        target = object_from_handle(request.num("obj"));
        if (target == NULL) {
            fail_action("no such object any more (ids come from the latest observation)");
            return;
        }
        if (target->elevation != dude->elevation) {
            fail_action("that object is on another level of the map");
            return;
        }
        if (target != dude) {
            g_action.target = target;
        }
    }

    if (cmd == "debug_map") {
        // Testing aid, off unless the game was started with
        // FALLOUT_AGENT_DEBUG: puts the character on another map at once,
        // the map's scripts running as on any arrival.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || isInCombat()) {
            fail_action("not available");
            return;
        }
        mouse_set_position((scr_size.ulx + scr_size.lrx) / 2, scr_size.lry - 8);
        if (map_load_idx(request.num("index", -1)) == -1) {
            fail_action("cannot load that map");
            return;
        }
        tile_set_center(obj_dude->tile, TILE_SET_CENTER_REFRESH_WINDOW);
        return;
    }

    if (cmd == "kb_load_map") {
        // Knowledge building only: look at a map without living through it.
        // The cursor is parked on the interface bar first. While a map is
        // read the game keeps the cursor alive, and for a cursor over the
        // map that means redrawing the hexes under it - with pictures that
        // are being read at that very moment (the game closed on the ninth
        // map of the survey, deep in drawing within reading within drawing).
        mouse_set_position((scr_size.ulx + scr_size.lrx) / 2, scr_size.lry - 8);
        if (isInCombat()) {
            // A map cannot be changed under a fight in progress: everything
            // the fight holds on to would be gone.
            fail_action("a fight is on: no map can be loaded for a look now");
            return;
        }
        scr_disable();
        if (map_load_idx(request.num("index", -1)) == -1) {
            fail_action("cannot load that map");
            return;
        }
        // Loading a map switches its scripts back on and runs the ones for
        // entering it, and on some maps those start a fight at once (a camp
        // of raiders on the coast): the next map was then loaded in the
        // middle of that fight, and the game closed. Off again, and what
        // the scripts asked for while they were on is dropped.
        scr_disable();
        scripts_clear_state();
        tile_set_center(obj_dude->tile, TILE_SET_CENTER_REFRESH_WINDOW);
        return;
    }

    if (cmd == "move_to" && !isInCombat()) {
        // Outside combat distance does not matter: plan the whole way.
        int goal = target != NULL ? target->tile : request.num("tile", -1);
        if (target != NULL && obj_dist(dude, target) <= 1) {
            fail_action("already next to it");
            return;
        }
        if (target != NULL) {
            point_at(target);
        }
        if (!start_route(goal, request.flag("run", true), error)) {
            // Nobody can stand next to this person: the nearest hex the
            // person can be talked to from is where the walk goes, if asked.
            if (target != NULL && request.str("reach") == "talk" && FID_TYPE(target->fid) == OBJ_TYPE_CRITTER && !critter_is_dead(target)
                && obj_action_can_talk_to(target)) {
                if (talk_reaches(dude->tile, target, 9)) {
                    fail_action("already within talking distance (no floor leads next to it)");
                    return;
                }

                // A hex with room to spare first: people shift about.
                std::vector<int> way;
                if (plan_route(target->tile, way, 0, false, target, 7) || plan_route(target->tile, way, 0, false, target, 9)) {
                    int spot = way.back();
                    std::string spotError;
                    if (start_route(spot, request.flag("run", true), spotError)) {
                        if (!g_action.extra.empty() && g_action.extra[g_action.extra.size() - 1] == '}') {
                            g_action.extra.erase(g_action.extra.size() - 1);
                            int left = tile_dist(spot, target->tile) - ((target->flags & OBJECT_MULTIHEX) != 0 ? 1 : 0);
                            g_action.extra += ",\"talk_spot\":true,\"spot_dist\":" + std::to_string(left) + "}";
                        }
                        return;
                    }
                }
            }
            if (target == NULL && error.find("no path") != std::string::npos) {
                // Which part of the map the hex lies in: the caller opens the
                // doors on the way to a part, and a bare hex names none.
                std::string part = area_label(area_index_of(goal));
                if (!part.empty()) {
                    g_action.extra = "{\"target_area\":\"" + part + "\"}";
                }
            }
            fail_action(error);
        }
        return;
    }

    if (cmd == "move_to") {
        bool run = request.flag("run", true);
        if (target != NULL) {
            if (obj_dist(dude, target) <= 1) {
                fail_action("already next to it");
                return;
            }
            int ap = available_ap();
            if (ap == 0) {
                fail_action("no action points left");
                return;
            }
            // "steps": no further than this many hexes. A walk towards an
            // enemy takes every action point there is, and at none the turn
            // is over: with a gun in hand that is a walk into the enemy's
            // arms with no shot fired.
            if (isInCombat() && request.has("steps")) {
                int steps = request.num("steps", ap);
                if (steps < 1) {
                    fail_action("no steps to take");
                    return;
                }
                if (steps < ap) {
                    ap = steps;
                }
            }
            point_at(target);
            if (isInCombat()) {
                // The game's own path finder may see no way there (too far,
                // too winding, somebody in it, or a wall between). The game
                // takes the order all the same and then does not move a step:
                // a flight for a ladder behind a wall stood still for
                // thirteen turns that way. Then the whole way is planned and
                // walked as far as this turn allows; with no way at all the
                // order fails and says so. (The game plans a walk to a thing
                // with that thing out of the way: the same here.)
                bool hidden = (target->flags & OBJECT_HIDDEN) != 0;
                target->flags |= OBJECT_HIDDEN;
                int length = make_path(dude, dude->tile, target->tile, NULL, 0);
                if (!hidden) {
                    target->flags &= ~OBJECT_HIDDEN;
                }
                if (length <= 0) {
                    // With "steps" the long way round is walked no further
                    // than that. (It used to be refused as "no short way":
                    // with the last enemy 46 hexes off, out of range and not
                    // coming, the fight code asked for six steps and ended
                    // its turn 640 times in a row.)
                    std::string routeError;
                    if (!start_route(target->tile, false, routeError, request.has("steps") ? ap : 0)) {
                        fail_action(routeError.empty() ? "no path to it" : routeError);
                    }
                    return;
                }
            }
            register_clear(dude);
            register_begin(ANIMATION_REQUEST_RESERVED);
            if (run && !isInCombat()) {
                register_object_run_to_object(dude, target, ap, 0);
            } else {
                register_object_move_to_object(dude, target, ap, 0);
            }
            if (register_end() != 0) {
                fail_action("cannot start moving");
            }
            return;
        }

        int tile = request.num("tile", -1);
        if (!start_move(tile, run, error)) {
            // Too far or too winding for the game's own path finder (the way
            // out of a building, say): plan the whole way and walk as much of
            // it as this turn allows.
            std::string routeError;
            if (isInCombat() && available_ap() > 0 && error.find("no path") != std::string::npos && start_route(tile, false, routeError)) {
                return;
            }
            fail_action(error);
        }
        return;
    }

    if (cmd == "move_dir") {
        int distance = request.num("dist", 5);
        if (distance < 1) distance = 1;
        if (distance > 40) distance = 40;

        // Go as far as there is a path.
        for (int length = distance; length >= 1; length--) {
            int tile = direction_target(request.str("dir"), length);
            if (tile == -1) {
                fail_action("unknown direction, use N, NE, E, SE, S, SW, W or NW");
                return;
            }
            if (tile == dude->tile) {
                continue;
            }
            if (make_path(dude, dude->tile, tile, NULL, 1) > 0) {
                if (!start_move(tile, request.flag("run", true), error)) {
                    fail_action(error);
                }
                return;
            }
        }

        fail_action("cannot move in that direction (blocked)");
        return;
    }

    if (cmd == "end_turn" || cmd == "end_combat" || cmd == "start_combat" || cmd == "switch_hand" || cmd == "toggle_attack_mode" || cmd == "sneak") {
        if (cmd == "end_turn" || cmd == "end_combat") {
            if (!isInCombat()) {
                fail_action("not in combat");
                return;
            }
            GNW_add_input_buffer(cmd == "end_turn" ? KEY_SPACE : KEY_RETURN);
        } else if (cmd == "start_combat") {
            if (isInCombat()) {
                fail_action("already in combat");
                return;
            }
            GNW_add_input_buffer('a');
        } else if (cmd == "switch_hand") {
            intface_toggle_items(false);
        } else if (cmd == "toggle_attack_mode") {
            intface_toggle_item_state();
        } else {
            action_skill_use(SKILL_SNEAK);
        }
        return;
    }

    if (cmd == "holster" || cmd == "draw") {
        Object* right = inven_right_hand(dude);
        Object* left = inven_left_hand(dude);
        bool rightActive = intface_is_item_right_hand() != 0;
        Object* active = rightActive ? right : left;
        Object* other = rightActive ? left : right;
        bool activeIsWeapon = active != NULL && item_get_type(active) == ITEM_TYPE_WEAPON;
        bool otherIsWeapon = other != NULL && item_get_type(other) == ITEM_TYPE_WEAPON;

        if (cmd == "holster") {
            if (!activeIsWeapon) {
                fail_action("no weapon in the active hand");
                return;
            }
            if (!otherIsWeapon) {
                intface_toggle_items(false);
            } else {
                inven_unwield(dude, rightActive ? 1 : 0);
                intface_update_items(false);
            }
        } else {
            if (activeIsWeapon) {
                fail_action("a weapon is already in the active hand");
                return;
            }
            if (otherIsWeapon) {
                intface_toggle_items(false);
            } else {
                // Best weapon by maximum damage among the ones carried.
                Object* best = NULL;
                int bestDamage = -1;
                Inventory* inventory = &(dude->data.inventory);
                for (int index = 0; index < inventory->length; index++) {
                    Object* item = inventory->items[index].item;
                    if (item_get_type(item) != ITEM_TYPE_WEAPON) {
                        continue;
                    }
                    int minDamage;
                    int maxDamage;
                    item_w_damage_min_max(item, &minDamage, &maxDamage);
                    if (maxDamage > bestDamage) {
                        best = item;
                        bestDamage = maxDamage;
                    }
                }
                if (best == NULL) {
                    fail_action("no weapon in the inventory");
                    return;
                }
                inven_wield(dude, best, rightActive ? 1 : 0);
                intface_update_items(false);
                spend_inventory_ap();
            }
        }
        return;
    }

    if (cmd == "equip" || cmd == "use_item" || cmd == "unequip" || cmd == "reload") {
        if (cmd == "unequip") {
            std::string slot = request.str("slot", "active");
            int hand = intface_is_item_right_hand() != 0 ? 1 : 0;
            if (slot == "left") hand = 0;
            if (slot == "right") hand = 1;
            if ((hand == 1 ? inven_right_hand(dude) : inven_left_hand(dude)) == NULL) {
                fail_action("that hand is empty");
                return;
            }
            inven_unwield(dude, hand);
            intface_update_items(false);
            spend_inventory_ap();
            return;
        }

        if (cmd == "reload") {
            int hitMode;
            bool aiming;
            if (intface_get_attack(&hitMode, &aiming) == -1) {
                fail_action("no weapon");
                return;
            }
            Object* weapon = item_hit_with(dude, hitMode);
            if (weapon == NULL || item_w_max_ammo(weapon) <= 0) {
                fail_action("the active weapon does not use ammo");
                return;
            }
            if (isInCombat() && dude->data.critter.combat.ap < 2) {
                fail_action("not enough action points to reload (2)");
                return;
            }
            if (item_w_try_reload(dude, weapon) == -1) {
                fail_action("no matching ammo, or the weapon is already full");
                return;
            }
            spend_inventory_ap();
            intface_update_items(false);
            return;
        }

        Object* item = inventory_item(request.num("item", -1));
        if (item == NULL) {
            fail_action("no such item in the inventory (use the pid from the inventory list)");
            return;
        }

        if (cmd == "equip") {
            int type = item_get_type(item);
            if (type != ITEM_TYPE_ARMOR && type != ITEM_TYPE_WEAPON && type != ITEM_TYPE_MISC && type != ITEM_TYPE_DRUG && type != ITEM_TYPE_AMMO) {
                fail_action("that item cannot be equipped");
                return;
            }
            std::string slot = request.str("slot", "active");
            int hand = intface_is_item_right_hand() != 0 ? 1 : 0;
            if (slot == "left") hand = 0;
            if (slot == "right") hand = 1;
            Object* wornBefore = type == ITEM_TYPE_ARMOR ? inven_worn(dude) : NULL;
            if (type == ITEM_TYPE_ARMOR && wornBefore == item) {
                fail_action("already wearing it");
                return;
            }
            if (type != ITEM_TYPE_ARMOR) {
                // A thing taken from one hand into the other leaves the
                // first: the game marks a hand on the item, and an item
                // marked for both was weighed twice whenever a bag was open.
                item->flags &= ~(hand == 1 ? OBJECT_IN_LEFT_HAND : OBJECT_IN_RIGHT_HAND);
            }
            if (inven_wield(dude, item, hand) == -1) {
                fail_action("cannot equip that item");
                return;
            }
            // For the player's character the game changes only the looks
            // here; what the armor protects from is added by the inventory
            // screen, which is not in play.
            if (type == ITEM_TYPE_ARMOR) {
                adjust_ac(dude, wornBefore, item);
            }
            intface_update_items(false);
            intface_update_ac(false);
            spend_inventory_ap();
            return;
        }

        // use_item
        int type = item_get_type(item);
        if (type == ITEM_TYPE_DRUG) {
            if (item_d_take_drug(dude, item) != 0) {
                item_remove_mult(dude, item, 1);
                obj_connect(item, dude->tile, dude->elevation, NULL);
                obj_destroy(item);
            }
            intface_update_hit_points(true);
            spend_inventory_ap();
        } else if (type == ITEM_TYPE_MISC && item_m_uses_charges(item)) {
            // A thing that works on a charge (a Stealth Boy, a Geiger
            // counter, a motion sensor) is switched where it is. The game
            // takes it only "from the interface bar" - from a hand - and
            // answers just that when it is used out of the bag, as the
            // inventory screen does it (taken out first, then used). A
            // Stealth Boy hides only while it is on AND in a hand, so it
            // goes into a hand that is free first.
            bool held = inven_left_hand(dude) == item || inven_right_hand(dude) == item;
            bool stealth = item->pid == PROTO_ID_STEALTH_BOY_I || item->pid == PROTO_ID_STEALTH_BOY_II;
            if (!held && stealth) {
                bool rightActive = intface_is_item_right_hand() != 0;
                Object* active = rightActive ? inven_right_hand(dude) : inven_left_hand(dude);
                Object* other = rightActive ? inven_left_hand(dude) : inven_right_hand(dude);
                int hand = -1;
                if (other == NULL) {
                    hand = rightActive ? 0 : 1;
                } else if (active == NULL) {
                    hand = rightActive ? 1 : 0;
                }
                if (hand == -1) {
                    fail_action("it works only from a hand, and both hands are full: equip it (it takes the place of what the active hand holds), then use it again");
                    return;
                }
                if (inven_wield(dude, item, hand) == -1) {
                    fail_action("could not take it into a hand");
                    return;
                }
            }
            int rc = obj_use_item(dude, item);
            intface_update_items(false);
            sync_stealth();
            if (rc == -1) {
                fail_action("that item cannot be used like this");
                return;
            }
            spend_inventory_ap();
        } else if (type == ITEM_TYPE_WEAPON || type == ITEM_TYPE_MISC) {
            item_remove_mult(dude, item, 1);
            int rc = proto_action_can_use(item->pid) ? protinst_use_item(dude, item) : protinst_use_item_on(dude, dude, item);
            // What the thing changed is shown by the map at once, as when it
            // is used from a hand on the game's own bar (obj_use_item ends
            // with the same call). Without it a radio that had just sent the
            // code for the force fields left them standing until the map's
            // next look at itself - half a minute of real time, which a
            // game that stands still between orders does not have.
            scr_exec_map_update_scripts();
            if (rc == 1) {
                obj_connect(item, dude->tile, dude->elevation, NULL);
                obj_destroy(item);
            } else {
                item_add_force(dude, item, 1);
                if (rc == -1) {
                    fail_action("that item cannot be used like this");
                    return;
                }
            }
            intface_update_items(false);
            spend_inventory_ap();
        } else {
            fail_action("that item cannot be used on its own");
        }
        return;
    }

    // Everything below needs a target.
    if (target == NULL || target == dude) {
        if (!(cmd == "use_skill" && target == dude)) {
            fail_action("this command needs \"obj\": an id from the latest observation");
            return;
        }
    }

    point_at(target);

    int rc = 0;
    int type = FID_TYPE(target->fid);

    if ((cmd == "use" || cmd == "use_item_on" || cmd == "use_skill") && (type == OBJ_TYPE_SCENERY || type == OBJ_TYPE_ITEM)) {
        wake_script(target);
    }

    if (cmd == "talk") {
        if (type != OBJ_TYPE_CRITTER || !obj_action_can_talk_to(target)) {
            fail_action("that cannot be talked to");
            return;
        }
        if (isInCombat()) {
            fail_action("cannot talk during combat");
            return;
        }
        rc = action_talk_to(dude, target);
    } else if (cmd == "use") {
        if (type == OBJ_TYPE_SCENERY) {
            rc = action_use_an_object(dude, target);
        } else if (type == OBJ_TYPE_ITEM) {
            rc = action_get_an_object(dude, target);
        } else {
            fail_action("that cannot be used; try talk, loot or use_skill");
            return;
        }
    } else if (cmd == "loot" || cmd == "pickup") {
        if (type == OBJ_TYPE_ITEM) {
            rc = action_get_an_object(dude, target);
        } else if (type == OBJ_TYPE_CRITTER) {
            if (!critter_is_dead(target)) {
                fail_action("it is alive; only bodies and containers can be searched");
                return;
            }
            rc = action_loot_container(dude, target);
        } else {
            fail_action("nothing to take from that");
            return;
        }
    } else if (cmd == "use_skill") {
        int skill = find_skill(request.str("skill"));
        if (skill == -1) {
            fail_action("unknown skill");
            return;
        }
        rc = action_use_skill_on(dude, target, skill);
    } else if (cmd == "use_item_on") {
        Object* item = inventory_item(request.num("item", -1));
        if (item == NULL) {
            fail_action("no such item in the inventory (use the pid from the inventory list)");
            return;
        }
        rc = action_use_an_item_on_object(dude, target, item);
    } else if (cmd == "attack") {
        if (type != OBJ_TYPE_CRITTER) {
            fail_action("only critters can be attacked");
            return;
        }
        if (critter_is_dead(target)) {
            fail_action("it is already dead");
            return;
        }

        // Attack mode and body part travel with the command, so that nothing
        // is left selected from an earlier attack.
        std::string modeName = request.str("mode");
        std::string aimName = request.str("aim");
        bool secondary = false;
        if (modeName == "primary" || modeName == "single") {
            secondary = false;
        } else if (modeName == "secondary" || modeName == "burst") {
            secondary = true;
        } else if (!modeName.empty()) {
            fail_action("unknown attack mode (use primary or secondary)");
            return;
        }

        int spot = HIT_LOCATION_UNCALLED;
        if (!aimName.empty() && aimName != "none") {
            spot = find_aim_spot(aimName);
            if (spot == -1) {
                fail_action("unknown body part (use eyes, head, torso, groin, arms or legs)");
                return;
            }
            // The torso is what a plain attack goes for anyway.
            if (spot == HIT_LOCATION_TORSO) {
                spot = HIT_LOCATION_UNCALLED;
            }
        }

        // Whatever happens below, the choice does not outlive this command.
        struct AttackChoice {
            ~AttackChoice() { agent_bridge_attack_reset(); }
        } attackChoice;

        int hitModes[2];
        if (agent_intface_hit_modes(&hitModes[0], &hitModes[1])) {
            if (agent_intface_set_attack(secondary, spot != HIT_LOCATION_UNCALLED) == -1) {
                if (secondary && hitModes[1] == -1) {
                    fail_action("the weapon in hand has no secondary attack mode");
                } else {
                    fail_action("this attack cannot be aimed (bursts, explosives and flames cannot; neither can a character with Fast Shot)");
                }
                return;
            }
        }
        g_calledShot = spot;

        int hitMode;
        bool aiming;
        if (intface_get_attack(&hitMode, &aiming) == -1) {
            fail_action("cannot attack right now");
            return;
        }

        static const char* const kReasons[8] = { "", "out of ammo", "target out of range", "not enough action points", "target already dead", "aim is blocked", "crippled arm", "both arms crippled" };
        int bad = combat_check_bad_shot(dude, target, hitMode, aiming);
        // Outside combat the shot itself starts the fight; range still matters.
        if (bad != COMBAT_BAD_SHOT_OK && !(bad == COMBAT_BAD_SHOT_NOT_ENOUGH_AP && !isInCombat())) {
            fail_action(bad > 0 && bad < 8 ? kReasons[bad] : "cannot attack");
            return;
        }

        // May not return until the whole fight is over (when it starts one).
        bool fighting = isInCombat();
        int pointsBefore = dude->data.critter.combat.ap;
        combat_attack_this(target);
        // The game says nothing when it cannot put an attack in motion; an
        // attack that was made has cost action points by now.
        if (fighting && isInCombat() && dude->data.critter.combat.ap == pointsBefore && anim_busy(dude) == 0) {
            fail_action("the game dropped the attack: nothing happened and no action points were spent");
        }
        return;
    } else {
        fail_action("unknown command");
        return;
    }

    if (rc == -1) {
        fail_action("the game refused that action");
    }
}

// ---------------------------------------------------------------------------
// Side panel: what the strategist advised and what the character is doing
// ---------------------------------------------------------------------------

struct HudBlock {
    std::string title;
    std::string text;
};

bool g_hudOn = false;
int g_hudPercent = 25;
// Letter size, 1 (smallest) to HUD_SIZES: each step makes a dot of the font
// one screen pixel bigger.
const int HUD_SIZES = 5;
int g_hudSize = 1;
int g_hudFont = 1;
HudBlock g_hudBlocks[2];
std::string g_hudStatus;
// The [-] and [+] buttons in the panel's corner, in window points from the
// panel's left edge.
SDL_Rect g_hudButtons[2] = { { 0, 0, 0, 0 }, { 0, 0, 0, 0 } };

// The game fonts have no Polish letters: those are drawn as the plain letter
// with a mark added over, under or across it.
enum {
    HUD_MARK_NONE,
    HUD_MARK_ACUTE,
    HUD_MARK_DOT,
    HUD_MARK_OGONEK,
    HUD_MARK_STROKE,
};

struct HudGlyph {
    char ch;
    unsigned char mark;
};

typedef std::vector<HudGlyph> HudLine;

void hud_glyph(unsigned int code, HudLine& out)
{
    static const struct {
        unsigned int code;
        const char* plain;
        unsigned char mark;
    } kLetters[] = {
        { 0x0105, "a", HUD_MARK_OGONEK },
        { 0x0104, "A", HUD_MARK_OGONEK },
        { 0x0107, "c", HUD_MARK_ACUTE },
        { 0x0106, "C", HUD_MARK_ACUTE },
        { 0x0119, "e", HUD_MARK_OGONEK },
        { 0x0118, "E", HUD_MARK_OGONEK },
        { 0x0142, "l", HUD_MARK_STROKE },
        { 0x0141, "L", HUD_MARK_STROKE },
        { 0x0144, "n", HUD_MARK_ACUTE },
        { 0x0143, "N", HUD_MARK_ACUTE },
        { 0x00F3, "o", HUD_MARK_ACUTE },
        { 0x00D3, "O", HUD_MARK_ACUTE },
        { 0x015B, "s", HUD_MARK_ACUTE },
        { 0x015A, "S", HUD_MARK_ACUTE },
        { 0x017A, "z", HUD_MARK_ACUTE },
        { 0x0179, "Z", HUD_MARK_ACUTE },
        { 0x017C, "z", HUD_MARK_DOT },
        { 0x017B, "Z", HUD_MARK_DOT },
        { 0x00E9, "e", HUD_MARK_ACUTE },
        { 0x00C9, "E", HUD_MARK_ACUTE },
        { 0x00E1, "a", HUD_MARK_ACUTE },
        { 0x00FA, "u", HUD_MARK_ACUTE },
        { 0x00A0, " ", HUD_MARK_NONE },
        { 0x00AB, "\"", HUD_MARK_NONE },
        { 0x00BB, "\"", HUD_MARK_NONE },
        { 0x00B7, "*", HUD_MARK_NONE },
        { 0x00D7, "x", HUD_MARK_NONE },
        { 0x2010, "-", HUD_MARK_NONE },
        { 0x2011, "-", HUD_MARK_NONE },
        { 0x2012, "-", HUD_MARK_NONE },
        { 0x2013, "-", HUD_MARK_NONE },
        { 0x2014, "-", HUD_MARK_NONE },
        { 0x2212, "-", HUD_MARK_NONE },
        { 0x2018, "'", HUD_MARK_NONE },
        { 0x2019, "'", HUD_MARK_NONE },
        { 0x201C, "\"", HUD_MARK_NONE },
        { 0x201D, "\"", HUD_MARK_NONE },
        { 0x201E, "\"", HUD_MARK_NONE },
        { 0x2022, "*", HUD_MARK_NONE },
        { 0x2026, "...", HUD_MARK_NONE },
        { 0x2192, "->", HUD_MARK_NONE },
        { 0x2190, "<-", HUD_MARK_NONE },
        { 0x2265, ">=", HUD_MARK_NONE },
        { 0x2264, "<=", HUD_MARK_NONE },
    };

    if (code == '\n') {
        HudGlyph glyph = { '\n', HUD_MARK_NONE };
        out.push_back(glyph);
        return;
    }

    if (code < 0x20 || code == 0x7F) {
        HudGlyph glyph = { ' ', HUD_MARK_NONE };
        out.push_back(glyph);
        return;
    }

    if (code < 0x7F) {
        HudGlyph glyph = { (char)code, HUD_MARK_NONE };
        out.push_back(glyph);
        return;
    }

    for (size_t index = 0; index < sizeof(kLetters) / sizeof(kLetters[0]); index++) {
        if (kLetters[index].code == code) {
            for (const char* plain = kLetters[index].plain; *plain != '\0'; plain++) {
                HudGlyph glyph = { *plain, kLetters[index].mark };
                out.push_back(glyph);
            }
            return;
        }
    }

    // Another letter of some alphabet: show that something was there.
    // Pictures and other symbols are dropped.
    if (code < 0x2000) {
        HudGlyph glyph = { '?', HUD_MARK_NONE };
        out.push_back(glyph);
    }
}

void hud_glyphs(const std::string& text, HudLine& out)
{
    size_t i = 0;
    while (i < text.size()) {
        unsigned char lead = (unsigned char)text[i++];
        unsigned int code = lead;
        int extra = 0;
        if (lead >= 0xF0) {
            code = lead & 0x07;
            extra = 3;
        } else if (lead >= 0xE0) {
            code = lead & 0x0F;
            extra = 2;
        } else if (lead >= 0xC0) {
            code = lead & 0x1F;
            extra = 1;
        } else if (lead >= 0x80) {
            continue;
        }
        for (int k = 0; k < extra && i < text.size(); k++, i++) {
            code = (code << 6) | ((unsigned char)text[i] & 0x3F);
        }
        hud_glyph(code, out);
    }
}

struct HudCanvas {
    SDL_Surface* surface;
    int zoom;
    // Font rows of one letter cell, and the rows kept free above it for marks.
    int cell;
    int lead;
    int scratchWidth;
    std::vector<unsigned char> scratch;
};

void hud_plot(HudCanvas& canvas, int x, int y, Uint32 color)
{
    SDL_Surface* surface = canvas.surface;
    for (int dy = 0; dy < canvas.zoom; dy++) {
        int py = y + dy;
        if (py < 0 || py >= surface->h) {
            continue;
        }
        Uint32* row = (Uint32*)((Uint8*)surface->pixels + py * surface->pitch);
        for (int dx = 0; dx < canvas.zoom; dx++) {
            int px = x + dx;
            if (px >= 0 && px < surface->w) {
                row[px] = color;
            }
        }
    }
}

void hud_fill(HudCanvas& canvas, int x, int y, int width, int height, Uint32 color)
{
    SDL_Rect rect = { x, y, width, height };
    SDL_FillRect(canvas.surface, &rect, color);
}

// Width of one letter in panel pixels.
int hud_advance(HudCanvas& canvas, const HudGlyph& glyph)
{
    char str[2] = { glyph.ch, '\0' };
    int width = text_width(str);
    if (glyph.mark == HUD_MARK_STROKE) {
        width += glyph.ch == 'l' ? 2 : 1;
    }
    return width * canvas.zoom;
}

int hud_width(HudCanvas& canvas, const HudLine& line)
{
    int width = 0;
    for (size_t index = 0; index < line.size(); index++) {
        width += hud_advance(canvas, line[index]);
    }
    return width;
}

// Draws one letter with its top-left corner (marks included) at x, y.
int hud_draw_glyph(HudCanvas& canvas, const HudGlyph& glyph, int x, int y, Uint32 color)
{
    char str[2] = { glyph.ch, '\0' };
    int width = text_width(str);
    int shift = glyph.mark == HUD_MARK_STROKE ? 1 : 0;
    int zoom = canvas.zoom;

    if (width <= 0 || width > canvas.scratchWidth) {
        return hud_advance(canvas, glyph);
    }

    std::fill(canvas.scratch.begin(), canvas.scratch.end(), 0);
    text_to_buf(&(canvas.scratch[0]), str, canvas.scratchWidth, canvas.scratchWidth, 1);

    int top = canvas.cell;
    int bottom = -1;
    int left = width;
    int right = -1;
    int originY = y + canvas.lead * zoom;
    for (int row = 0; row < canvas.cell; row++) {
        for (int column = 0; column < width; column++) {
            if (canvas.scratch[row * canvas.scratchWidth + column] != 0) {
                hud_plot(canvas, x + (shift + column) * zoom, originY + row * zoom, color);
                top = std::min(top, row);
                bottom = std::max(bottom, row);
                left = std::min(left, column);
                right = std::max(right, column);
            }
        }
    }

    if (bottom >= 0) {
        int middle = (left + right + 1) / 2;
        switch (glyph.mark) {
        case HUD_MARK_ACUTE:
            hud_plot(canvas, x + middle * zoom, originY + (top - 2) * zoom, color);
            hud_plot(canvas, x + (middle + 1) * zoom, originY + (top - 3) * zoom, color);
            break;
        case HUD_MARK_DOT:
            hud_plot(canvas, x + middle * zoom, originY + (top - 2) * zoom, color);
            break;
        case HUD_MARK_OGONEK:
            hud_plot(canvas, x + right * zoom, originY + (bottom + 1) * zoom, color);
            hud_plot(canvas, x + (right + 1) * zoom, originY + (bottom + 2) * zoom, color);
            break;
        case HUD_MARK_STROKE: {
            // A short slash across the stem.
            int stem = shift + left;
            int waist = (top + bottom) / 2;
            hud_plot(canvas, x + (stem + 1) * zoom, originY + (waist - 1) * zoom, color);
            hud_plot(canvas, x + (stem - 1) * zoom, originY + (waist + 1) * zoom, color);
            if (glyph.ch == 'l' && right > left) {
                hud_plot(canvas, x + (stem + 2) * zoom, originY + (waist - 1) * zoom, color);
            }
            break;
        }
        }
    }

    return hud_advance(canvas, glyph);
}

void hud_draw_line(HudCanvas& canvas, const HudLine& line, int x, int y, Uint32 color)
{
    for (size_t index = 0; index < line.size(); index++) {
        x += hud_draw_glyph(canvas, line[index], x, y, color);
    }
}

// Breaks text into lines no wider than `room` panel pixels. An empty line in
// the result stands for a paragraph break.
void hud_wrap(HudCanvas& canvas, const std::string& text, int room, std::vector<HudLine>& lines)
{
    HudLine glyphs;
    hud_glyphs(text, glyphs);

    HudLine line;
    HudLine word;
    int lineWidth = 0;
    int wordWidth = 0;
    HudGlyph space = { ' ', HUD_MARK_NONE };
    int spaceWidth = hud_advance(canvas, space);

    for (size_t index = 0; index <= glyphs.size(); index++) {
        bool end = index == glyphs.size();
        char ch = end ? '\n' : glyphs[index].ch;

        if (ch != ' ' && ch != '\n') {
            int advance = hud_advance(canvas, glyphs[index]);
            // A word longer than a whole line is cut where the line ends.
            if (wordWidth + advance > room && !word.empty()) {
                if (!line.empty()) {
                    lines.push_back(line);
                    line.clear();
                    lineWidth = 0;
                }
                lines.push_back(word);
                word.clear();
                wordWidth = 0;
            }
            word.push_back(glyphs[index]);
            wordWidth += advance;
            continue;
        }

        if (!word.empty()) {
            int gap = line.empty() ? 0 : spaceWidth;
            if (lineWidth + gap + wordWidth > room && !line.empty()) {
                lines.push_back(line);
                line.clear();
                lineWidth = 0;
                gap = 0;
            }
            if (gap != 0) {
                line.push_back(space);
                lineWidth += gap;
            }
            line.insert(line.end(), word.begin(), word.end());
            lineWidth += wordWidth;
            word.clear();
            wordWidth = 0;
        }

        if (ch == '\n') {
            if (!line.empty()) {
                lines.push_back(line);
                line.clear();
                lineWidth = 0;
            } else if (!end && !lines.empty() && !lines.back().empty()) {
                lines.push_back(HudLine());
            }
        }
    }

    while (!lines.empty() && lines.back().empty()) {
        lines.pop_back();
    }
}

int hud_lines_height(const std::vector<HudLine>& lines, size_t count, int lineHeight)
{
    int height = 0;
    for (size_t index = 0; index < count && index < lines.size(); index++) {
        height += lines[index].empty() ? lineHeight / 2 : lineHeight;
    }
    return height;
}

// How many of the lines fit into `room` pixels of height.
size_t hud_lines_fit(const std::vector<HudLine>& lines, int room, int lineHeight)
{
    int height = 0;
    size_t count = 0;
    while (count < lines.size()) {
        height += lines[count].empty() ? lineHeight / 2 : lineHeight;
        if (height > room) {
            break;
        }
        count++;
    }
    return count;
}

void hud_draw()
{
    SDL_Surface* surface = svga_panel_surface();
    if (surface == NULL) {
        return;
    }

    const Uint32 kBackground = 0x0A0F0A;
    const Uint32 kEdge = 0x2C4A2C;
    const Uint32 kButton = 0x4C7C4C;
    const Uint32 kTitle[2] = { 0x6CFF6C, 0xFFC84A };
    const Uint32 kRule[2] = { 0x2F6F2F, 0x7A5E20 };
    const Uint32 kText[2] = { 0xC4EEC4, 0xF0E2B8 };
    const Uint32 kStatus = 0x93A093;

    int oldFont = text_curr();
    text_font(g_hudFont);

    // One window point in pixels of the panel.
    int unit = svga_panel_density();

    HudCanvas canvas;
    canvas.surface = surface;
    canvas.zoom = unit + g_hudSize - 1;
    canvas.cell = text_height();
    canvas.lead = 3;
    canvas.scratchWidth = text_max() + text_spacing() + 8;
    canvas.scratch.resize((size_t)canvas.scratchWidth * (canvas.cell + 1));

    SDL_FillRect(surface, NULL, kBackground);
    hud_fill(canvas, 0, 0, unit, surface->h, kEdge);

    int margin = 8 * unit;
    int room = surface->w - 2 * margin;
    int lineHeight = (canvas.cell + canvas.lead + 1) * canvas.zoom;
    int gap = lineHeight / 2;

    // Letter size buttons in the top right corner.
    int side = 16;
    for (int index = 0; index < 2; index++) {
        SDL_Rect& button = g_hudButtons[index];
        button.w = side;
        button.h = side;
        button.x = surface->w / unit - 8 - (2 - index) * side - (1 - index) * 4;
        button.y = 6;

        int x = button.x * unit;
        int y = button.y * unit;
        int size = side * unit;
        bool usable = index == 0 ? g_hudSize > 1 : g_hudSize < HUD_SIZES;
        Uint32 frame = usable ? kButton : kEdge;
        hud_fill(canvas, x, y, size, unit, frame);
        hud_fill(canvas, x, y + size - unit, size, unit, frame);
        hud_fill(canvas, x, y, unit, size, frame);
        hud_fill(canvas, x + size - unit, y, unit, size, frame);
        Uint32 sign = usable ? kTitle[0] : kEdge;
        hud_fill(canvas, x + 4 * unit, y + size / 2 - unit, size - 8 * unit, 2 * unit, sign);
        if (index == 1) {
            hud_fill(canvas, x + size / 2 - unit, y + 4 * unit, 2 * unit, size - 8 * unit, sign);
        }
    }
    int buttonsWidth = (2 * side + 4 + 8) * unit;

    std::vector<HudLine> titles[2];
    std::vector<HudLine> texts[2];
    std::vector<HudLine> status;
    for (int block = 0; block < 2; block++) {
        // The first title shares its row with the buttons.
        hud_wrap(canvas, g_hudBlocks[block].title, block == 0 ? room - buttonsWidth : room, titles[block]);
        hud_wrap(canvas, g_hudBlocks[block].text, room, texts[block]);
    }
    hud_wrap(canvas, g_hudStatus, room, status);
    if (status.size() > 4) {
        status.resize(4);
    }

    // The status sits at the bottom; the two blocks share what is above it.
    int statusHeight = hud_lines_height(status, status.size(), lineHeight);
    int bottom = surface->h - margin - statusHeight;
    if (!status.empty()) {
        hud_fill(canvas, margin, bottom - gap / 2, room, unit, kEdge);
        int y = bottom;
        for (size_t index = 0; index < status.size(); index++) {
            hud_draw_line(canvas, status[index], margin, y, kStatus);
            y += status[index].empty() ? lineHeight / 2 : lineHeight;
        }
        bottom -= gap;
    }

    int heads = 0;
    for (int block = 0; block < 2; block++) {
        heads += std::max(lineHeight, hud_lines_height(titles[block], titles[block].size(), lineHeight)) + gap;
    }
    int space = bottom - margin - heads - gap;
    if (space < 0) {
        space = 0;
    }

    // The character's block gets what it needs up to two fifths; the advice
    // takes the rest, and gives back what it does not use.
    int want[2];
    for (int block = 0; block < 2; block++) {
        want[block] = hud_lines_height(texts[block], texts[block].size(), lineHeight);
    }
    int share[2];
    share[1] = std::min(want[1], std::max(space * 2 / 5, space - want[0]));
    share[0] = std::min(want[0], space - share[1]);

    int y = margin;
    for (int block = 0; block < 2; block++) {
        int top = y;
        for (size_t index = 0; index < titles[block].size(); index++) {
            hud_draw_line(canvas, titles[block][index], margin, y, kTitle[block]);
            y += lineHeight;
        }
        // Never shorter than the buttons beside the first title.
        y = std::max(y, top + (block == 0 ? std::max(lineHeight, (side + 2) * unit) : lineHeight));
        hud_fill(canvas, margin, y + unit, room, unit, kRule[block]);
        y += gap;

        size_t shown = hud_lines_fit(texts[block], share[block], lineHeight);
        for (size_t index = 0; index < shown; index++) {
            HudLine line = texts[block][index];
            if (index + 1 == shown && shown < texts[block].size()) {
                // More text than room: say so on the last line shown.
                HudGlyph dot = { '.', HUD_MARK_NONE };
                int dots = 3 * hud_advance(canvas, dot);
                while (!line.empty() && hud_width(canvas, line) + dots > room) {
                    line.pop_back();
                }
                line.insert(line.end(), 3, dot);
            }
            hud_draw_line(canvas, line, margin, y, kText[block]);
            y += line.empty() ? lineHeight / 2 : lineHeight;
        }
        y += gap;
    }

    if (oldFont >= 0) {
        text_font(oldFont);
    }

    svga_panel_updated();
}

// Brings the window in line with what is wanted: panel there or not, and
// how wide.
void hud_apply()
{
    int width = 0;
    if (g_hudOn) {
        int gameWidth = screenGetWidth() * svga_window_scale();
        width = gameWidth * g_hudPercent / 100;
        if (!svga_window_fullscreen()) {
            int room = svga_panel_room();
            if (room > 0 && width > room) {
                width = room;
            }
        }
        if (width < 96) {
            width = 96;
        }
    }

    if (!svga_panel_set(width)) {
        return;
    }

    hud_draw();
    renderPresent();
}

// Tells the remote player what the person chose in the window, so that it
// can be kept for the next game.
void hud_changed()
{
    JsonWriter event;
    event.beginObject();
    event.kstr("type", "hud");
    event.kbool("enabled", g_hudOn);
    event.kint("size", g_hudSize);
    event.kint("percent", g_hudPercent);
    event.endObject();
    add_event(event.s);
}

void set_hud(bool on)
{
    if (g_hudOn == on) {
        return;
    }

    g_hudOn = on;
    hud_apply();
    hud_changed();
}

// Bigger or smaller letters; with `around` the biggest is followed by the
// smallest.
void hud_resize(int change, bool around)
{
    int size = g_hudSize + change;
    if (around && size > HUD_SIZES) {
        size = 1;
    }
    size = std::max(1, std::min(HUD_SIZES, size));
    if (size == g_hudSize || !g_hudOn) {
        return;
    }

    g_hudSize = size;
    hud_apply();
    hud_changed();
}

// ---------------------------------------------------------------------------
// Command dispatch (runs while the game is frozen)
// ---------------------------------------------------------------------------

void finish_action(bool timedOut);
void handle_request(const Request& request);

void show_who_plays()
{
    if (gSdlWindow != NULL) {
        SDL_SetWindowTitle(gSdlWindow, g_human
                ? "Fallout - YOU are playing (F9 gives the game back to the models, F8 side panel)"
                : "Fallout - the models are playing (F9 to take over, F8 side panel)");
    }
}

// Hands keyboard and mouse to the person, or back to the remote player.
void set_human(bool human)
{
    if (g_human == human) {
        return;
    }

    mouse_script_clear();
    key_script_clear();
    g_hasPending = false;
    g_worldmapRequest = AGENT_WM_REQUEST_NONE;
    g_wmWayActive = false;

    if (human) {
        // Whatever the remote player was doing ends here.
        if (g_running) {
            g_action.failed = true;
            g_action.error = "interrupted: a person took over the game";
            g_human = true;
            finish_action(false);
        }
        g_human = true;
        g_humanSince = SDL_GetTicks();
        // The usual way the game reads the mouse.
        SDL_SetRelativeMouseMode(SDL_TRUE);
        SDL_ShowCursor(SDL_DISABLE);
        SDL_GetRelativeMouseState(NULL, NULL);
        add_message("A person took over the game. F9 gives it back to the models.");
    } else {
        g_human = false;
        SDL_SetRelativeMouseMode(SDL_FALSE);
        SDL_ShowCursor(SDL_ENABLE);
        add_message("The person gave the game back to the models.");
    }

    show_who_plays();

    JsonWriter event;
    event.beginObject();
    event.kstr("type", "control");
    event.kbool("human", g_human);
    event.kint("played_ms", g_human ? 0 : (long long)(SDL_GetTicks() - g_humanSince));
    event.endObject();
    add_event(event.s);
}

// While a person plays the game is not paused, so requests are answered on
// the fly: looking is allowed, acting is not.
void serve_while_human()
{
    std::vector<std::string> lines;
    net_poll(0, lines);

    for (size_t index = 0; index < lines.size(); index++) {
        Request request;
        if (!parse_request(lines[index], request)) {
            send_error(0, "malformed request");
            continue;
        }

        // Looking, and a note for the person to read in the message window,
        // are harmless while the game runs; so is giving the game back.
        std::string cmd = request.str("cmd");
        if (cmd == "ping" || cmd == "observe" || cmd == "examine" || cmd == "note" || cmd == "hud" || cmd == "control") {
            handle_request(request);
            if (!g_human) {
                return;
            }
            continue;
        }

        JsonWriter w;
        w.beginObject();
        w.kint("id", request.num("id", 0));
        w.kbool("ok", false);
        w.kstr("error", "a person is playing (F9 in the game window gives the game back)");
        w.kbool("human", true);
        w.kstr("mode", kModeNames[current_mode()]);
        w.endObject();
        net_send(w.s);
    }
}

std::string base64(const unsigned char* data, size_t length)
{
    static const char kTable[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve((length + 2) / 3 * 4);

    for (size_t index = 0; index < length; index += 3) {
        unsigned int value = data[index] << 16;
        if (index + 1 < length) value |= data[index + 1] << 8;
        if (index + 2 < length) value |= data[index + 2];

        out.push_back(kTable[(value >> 18) & 0x3F]);
        out.push_back(kTable[(value >> 12) & 0x3F]);
        out.push_back(index + 1 < length ? kTable[(value >> 6) & 0x3F] : '=');
        out.push_back(index + 2 < length ? kTable[value & 0x3F] : '=');
    }

    return out;
}

void handle_request(const Request& request)
{
    int id = request.num("id", 0);
    std::string cmd = request.str("cmd");
    int mode = current_mode();
    std::string error;

    // ----- queries

    if (cmd == "ping") {
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("protocol", 1);
        w.kstr("mode", kModeNames[mode]);
        w.kbool("human", g_human);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "control") {
        // {"cmd": "control", "human": true}: the same as the key in the window.
        set_human(request.flag("human", !g_human));
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kbool("human", g_human);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "observe") {
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        build_observation(w, request);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "screenshot") {
        g_shotPath = request.str("path");
        g_shotOk = false;
        if (g_shotPath.empty()) {
            send_error(id, "path is required");
            return;
        }
        agent_capture_screen(capture_callback);
        if (!g_shotOk) {
            send_error(id, "cannot write the screenshot");
            return;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kstr("path", g_shotPath);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "examine") {
        Object* target = in_game() ? object_from_handle(request.num("obj", -1)) : NULL;
        if (target == NULL) {
            send_error(id, "no such object");
            return;
        }
        g_examineText.clear();
        obj_look_at_func(obj_dude, target, examine_sink);
        obj_examine_func(obj_dude, target, examine_sink);
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kstr("text", g_examineText);
        if (FID_TYPE(target->fid) == OBJ_TYPE_ITEM || (FID_TYPE(target->fid) == OBJ_TYPE_CRITTER && critter_is_dead(target))) {
            // What a search would show.
            w.kint("items", target->data.inventory.length);
        }
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "hud") {
        // {"cmd": "hud", "enabled": true, "strategist": "...", "pilot": "...",
        //  "status": "..."}: only what is given changes.
        if (request.has("percent")) {
            g_hudPercent = std::max(10, std::min(60, request.num("percent", 25)));
        }
        if (request.has("size")) {
            g_hudSize = std::max(1, std::min(HUD_SIZES, request.num("size", 1)));
        }
        if (request.has("font")) {
            g_hudFont = request.num("font", 1);
        }
        if (request.has("strategist_title")) {
            g_hudBlocks[0].title = request.str("strategist_title");
        }
        if (request.has("strategist")) {
            g_hudBlocks[0].text = request.str("strategist");
        }
        if (request.has("pilot_title")) {
            g_hudBlocks[1].title = request.str("pilot_title");
        }
        if (request.has("pilot")) {
            g_hudBlocks[1].text = request.str("pilot");
        }
        if (request.has("status")) {
            g_hudStatus = request.str("status");
        }
        if (request.has("enabled")) {
            g_hudOn = request.flag("enabled");
        }
        hud_apply();

        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kbool("enabled", g_hudOn);
        w.kint("size", g_hudSize);
        w.kint("percent", g_hudPercent);
        w.kint("width", svga_panel_width());
        w.kint("room", svga_panel_room());
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_click") {
        // Testing aid: a click in the window, as the mouse would report it.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL) {
            send_error(id, "debug commands are off");
            return;
        }
        int x = request.num("x", 0);
        if (request.flag("panel")) {
            x += svga_panel_left();
        }
        bool taken = agent_bridge_click(x, request.num("y", 0));
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kbool("taken", taken);
        w.kint("size", g_hudSize);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_window_shot") {
        // Testing aid: the window as it is shown, side panel included.
        std::string path = request.str("path");
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || path.empty()) {
            send_error(id, "debug commands are off");
            return;
        }
        bool saved = svga_save_window(path.c_str());
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", saved);
        if (!saved) {
            w.kstr("error", SDL_GetError());
        }
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "note") {
        std::string text = request.str("text");
        if (in_game() && !text.empty()) {
            if (text.size() > 250) {
                text.resize(250);
            }
            char buffer[260];
            snprintf(buffer, sizeof(buffer), "%s", text.c_str());
            g_suppressMessages = true;
            display_print(buffer);
            g_suppressMessages = false;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "skill_up") {
        int skill = find_skill(request.str("skill"));
        int points = request.num("points", 1);
        if (!in_game() || skill == -1) {
            send_error(id, "unknown skill");
            return;
        }
        int spent = 0;
        while (spent < points && skill_inc_point(obj_dude, skill) == 0) {
            spent++;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("spent", spent);
        w.kint("level", skill_level(obj_dude, skill));
        w.kint("unspent", stat_pc_get(PC_STAT_UNSPENT_SKILL_POINTS));
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "map_survey") {
        if (!in_game()) {
            send_error(id, "no map is loaded");
            return;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        write_survey(w);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "perk_plan") {
        g_perkPlan.clear();
        std::string list = request.str("names");
        size_t start = 0;
        while (start <= list.size()) {
            size_t comma = list.find(',', start);
            std::string name = lower_copy(list.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
            while (!name.empty() && name[0] == ' ') name.erase(0, 1);
            while (!name.empty() && name[name.size() - 1] == ' ') name.erase(name.size() - 1);
            if (!name.empty()) {
                g_perkPlan.push_back(name);
            }
            if (comma == std::string::npos) {
                break;
            }
            start = comma + 1;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("count", (long long)g_perkPlan.size());
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_gvar") {
        // Testing aid: reads a variable of the game, or sets it ("value";
        // "now" sets it to the game time in seconds, as the scripts that
        // start a countdown do).
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }
        int index = request.num("index", -1);
        if (index < 0 || index >= num_game_global_vars) {
            send_error(id, "no such variable");
            return;
        }
        if (request.has("now")) {
            game_global_vars[index] = (int)(game_time() / 10) - request.num("now", 0);
        } else if (request.has("value")) {
            game_global_vars[index] = request.num("value", 0);
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("value", game_global_vars[index]);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_xp") {
        // Testing aid, off unless the game was started with FALLOUT_AGENT_DEBUG.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }
        stat_pc_add_experience(request.num("amount", 0));
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("level", stat_pc_get(PC_STAT_LEVEL));
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_endgame") {
        // Testing aid: the ending of the game as its scripts start it (the
        // slides, the last movie, the credits, the main menu), to see what a
        // player goes through when the game is won.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game() || isInCombat()) {
            send_error(id, "not available");
            return;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.endObject();
        net_send(w.s);
        // part: "slides" (then the game goes on, as it does for its last
        // scene), "movie" (the last movie, the credits, the main menu), or
        // both. Started from the game's own loop, as its scripts do, not from
        // inside this command: the game has to go on answering meanwhile.
        std::string part = request.str("part");
        if (part != "movie") {
            scripts_request_endgame_slideshow();
        }
        if (part != "slides") {
            g_debugEndMovie = true;
        }
        return;
    }

    if (cmd == "debug_kill") {
        // Testing aid: a critter drops dead where it stands, with no fight
        // (to stage a body that can be searched).
        Object* who = request.has("obj") ? object_from_handle(request.num("obj")) : NULL;
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game() || who == NULL || who == obj_dude || FID_TYPE(who->fid) != OBJ_TYPE_CRITTER) {
            send_error(id, "not available");
            return;
        }
        critter_kill(who, -1, true);
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_hp") {
        // Testing aid: sets the character's hit points (to stage a death).
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }
        // Of the character, or of the critter given as "obj". "poison" and
        // "rads" add to the character's poison and radiation levels.
        Object* who = request.has("obj") ? object_from_handle(request.num("obj")) : obj_dude;
        if (who == NULL || FID_TYPE(who->fid) != OBJ_TYPE_CRITTER) {
            who = obj_dude;
        }
        if (request.has("hp")) {
            critter_adjust_hits(who, request.num("hp", 1) - critter_get_hits(who));
        }
        if (request.has("poison")) {
            critter_adjust_poison(obj_dude, request.num("poison", 0));
        }
        if (request.has("rads")) {
            critter_adjust_rads(obj_dude, request.num("rads", 0));
        }
        intface_update_hit_points(false);
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("hp", critter_get_hits(who));
        w.kint("poison", critter_get_poison(obj_dude));
        w.kint("rads", critter_get_rads(obj_dude));
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_place") {
        // Testing aid: puts a critter on a hex (to stage a blocked doorway).
        Object* critter = in_game() ? object_from_handle(request.num("obj", -1)) : NULL;
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || critter == NULL) {
            send_error(id, "not available");
            return;
        }
        Rect rect;
        register_clear(critter);
        obj_move_to_tile(critter, request.num("tile", critter->tile), critter->elevation, &rect);
        if (request.has("rotation")) {
            obj_set_rotation(critter, request.num("rotation", 0), &rect);
        }
        tile_refresh_display();
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "drop") {
        // {"cmd": "drop", "item": pid, "qty": n}: things from the bag go on
        // the ground at the character's feet, one by one as from the
        // inventory screen. Not what is in the hands or worn, and not money.
        if (!in_game() || mode != AGENT_MODE_MAP || isInCombat()) {
            send_error(id, "things are left on the ground on a map, outside a fight, with no other screen open");
            return;
        }
        int pid = request.num("item", -1);
        int wanted = request.num("qty", 1);
        if (wanted < 1) {
            wanted = 1;
        }
        if (pid == PROTO_ID_MONEY) {
            send_error(id, "money is not left on the ground");
            return;
        }

        int dropped = 0;
        std::string name;
        while (dropped < wanted) {
            Inventory* inventory = &(obj_dude->data.inventory);
            Object* item = NULL;
            int before = 0;
            for (int index = 0; index < inventory->length; index++) {
                Object* candidate = inventory->items[index].item;
                if (candidate->pid == pid && (candidate->flags & OBJECT_EQUIPPED) == 0) {
                    if (item == NULL) {
                        item = candidate;
                    }
                    before += inventory->items[index].quantity;
                }
            }
            if (item == NULL) {
                break;
            }
            if (name.empty()) {
                name = object_name(item);
            }
            obj_drop(obj_dude, item);
            // A script of the item may keep it where it is.
            int after = 0;
            for (int index = 0; index < inventory->length; index++) {
                Object* candidate = inventory->items[index].item;
                if (candidate->pid == pid && (candidate->flags & OBJECT_EQUIPPED) == 0) {
                    after += inventory->items[index].quantity;
                }
            }
            if (after >= before) {
                break;
            }
            dropped++;
        }

        if (dropped == 0) {
            send_error(id, name.empty() ? "you do not carry that item in the bag (what is in the hands or worn is not dropped)" : "the game does not let go of that item");
            return;
        }
        intface_update_items(false);
        tile_refresh_display();
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("dropped", dropped);
        w.kstr("name", name);
        w.kint("tile", obj_dude->tile);
        w.kint("carry_weight", item_total_weight(obj_dude));
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_item" || cmd == "debug_party") {
        // Testing aids, off unless the game was started with FALLOUT_AGENT_DEBUG.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }

        if (cmd == "debug_item") {
            Object* item = NULL;
            if (obj_pid_new(&item, request.num("pid", -1)) == -1 || item == NULL) {
                send_error(id, "no such item");
                return;
            }
            Object* owner = request.has("obj") ? object_from_handle(request.num("obj")) : obj_dude;
            if (owner == NULL) {
                owner = obj_dude;
            }
            obj_disconnect(item, NULL);
            if (item_add_force(owner, item, request.num("qty", 1)) != 0) {
                obj_erase_object(item, NULL);
                send_error(id, "cannot add that item");
                return;
            }
            intface_update_items(false);
        } else {
            Object* critter = object_from_handle(request.num("obj", -1));
            if (critter == NULL || FID_TYPE(critter->fid) != OBJ_TYPE_CRITTER) {
                send_error(id, "no such critter");
                return;
            }
            if (request.flag("remove", false)) {
                partyMemberRemove(critter);
            } else {
                partyMemberAdd(critter);
            }
        }

        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "watch_scripts") {
        // Which scripts' things every state is to list from now on, whatever
        // they are made from: their names in one string, commas between.
        g_watchedScripts.clear();
        std::string names = request.str("names");
        size_t at = 0;
        while (at < names.size() && g_watchedScripts.size() < 400) {
            size_t comma = names.find(',', at);
            std::string one = names.substr(at, comma == std::string::npos ? std::string::npos : comma - at);
            if (!one.empty()) {
                g_watchedScripts.insert(one);
            }
            if (comma == std::string::npos) {
                break;
            }
            at = comma + 1;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("watched", (long long)g_watchedScripts.size());
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "watch_gvars") {
        // Which variables of the game every state is to give by value from
        // now on: their numbers in one string, commas between.
        g_watchedGvars.clear();
        std::string numbers = request.str("index");
        size_t at = 0;
        while (at < numbers.size() && g_watchedGvars.size() < 64) {
            size_t comma = numbers.find(',', at);
            std::string one = numbers.substr(at, comma == std::string::npos ? std::string::npos : comma - at);
            if (!one.empty()) {
                g_watchedGvars.push_back(atoi(one.c_str()));
            }
            if (comma == std::string::npos) {
                break;
            }
            at = comma + 1;
        }
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("watched", (long long)g_watchedGvars.size());
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_find") {
        // A testing aid: where on the loaded map (all its levels) an item of
        // `pid` lies - on the floor, in a container or in somebody's bag -
        // and where the things stand whose script is `script`.
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }
        int wantedPid = request.num("pid", -1);
        std::string wantedScript = request.str("script");
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.key("found");
        w.beginArray();
        // (`script` "*": every thing that has a script at all.)
        static const int kinds[] = { OBJ_TYPE_CRITTER, OBJ_TYPE_ITEM, OBJ_TYPE_SCENERY, OBJ_TYPE_WALL, OBJ_TYPE_MISC };
        for (int elevation = 0; elevation < ELEVATION_COUNT; elevation++) {
            for (int kind = 0; kind < 5; kind++) {
                Object** list;
                int count = obj_create_list(-1, elevation, kinds[kind], &list);
                for (int index = 0; index < count; index++) {
                    Object* obj = list[index];
                    std::string scriptName = wantedScript.empty() ? std::string() : object_script_name(obj);
                    if (!wantedScript.empty() && !scriptName.empty() && (scriptName == wantedScript || wantedScript == "*")) {
                        w.beginObject();
                        w.kstr("what", "script");
                        w.kstr("script", scriptName.c_str());
                        w.kint("level", elevation + 1);
                        w.kint("tile", obj->tile);
                        w.kint("obj", handle_of(obj));
                        w.kstr("name", object_name(obj));
                        w.kint("pid", obj->pid);
                        w.endObject();
                    }
                    if (wantedPid < 0) {
                        continue;
                    }
                    if (kinds[kind] == OBJ_TYPE_ITEM && obj->pid == wantedPid) {
                        w.beginObject();
                        w.kstr("what", "floor");
                        w.kint("level", elevation + 1);
                        w.kint("tile", obj->tile);
                        w.kint("obj", handle_of(obj));
                        w.endObject();
                    }
                    bool holds = kinds[kind] == OBJ_TYPE_CRITTER
                        || (kinds[kind] == OBJ_TYPE_ITEM && item_get_type(obj) == ITEM_TYPE_CONTAINER);
                    if (!holds) {
                        continue;
                    }
                    Inventory* held = &(obj->data.inventory);
                    for (int item = 0; item < held->length; item++) {
                        if (held->items[item].item->pid != wantedPid) {
                            continue;
                        }
                        w.beginObject();
                        w.kstr("what", kinds[kind] == OBJ_TYPE_CRITTER ? "carried" : "container");
                        w.kint("level", elevation + 1);
                        w.kint("tile", obj->tile);
                        w.kint("obj", handle_of(obj));
                        w.kstr("holder", object_name(obj));
                        w.kstr("holder_script", object_script_name(obj).c_str());
                        w.kint("qty", held->items[item].quantity);
                        if (kinds[kind] == OBJ_TYPE_ITEM) {
                            w.kbool("locked", obj_is_locked(obj));
                        }
                        w.endObject();
                    }
                }
                if (count > 0) obj_delete_list(list);
            }
        }
        w.endArray();
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "debug_tile") {
        if (getenv("FALLOUT_AGENT_DEBUG") == NULL || !in_game()) {
            send_error(id, "not available");
            return;
        }
        int tile = request.num("tile", -1);
        int elevation = obj_dude->elevation;
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.key("tiles");
        w.beginArray();
        for (int rotation = -1; rotation < ROTATION_COUNT; rotation++) {
            int at = rotation == -1 ? tile : tile_num_in_direction(tile, rotation, 1);
            TileInfo info;
            classify_tile(at, elevation, &info);
            Object* blocker = obj_blocking_at(obj_dude, at, elevation);
            w.beginObject();
            w.kint("tile", at);
            w.kint("class", info.cls);
            w.kbool("inside", bounds_contain(at, elevation));
            w.kstr("blocked_by", blocker != NULL ? safe_name(blocker) : std::string());
            if (blocker != NULL) {
                w.kint("blocker_flags", blocker->flags);
                w.kint("blocker_tile", blocker->tile);
            }
            w.endObject();
        }
        w.endArray();
        w.endObject();
        net_send(w.s);
        return;
    }

    if (cmd == "barter_offer") {
        if (mode != AGENT_MODE_BARTER || agent_barter_merchant() == NULL) {
            send_error(id, "the barter screen is not open");
            return;
        }

        agent_barter_reset();

        // "pid:quantity,pid:quantity"
        bool failed = false;
        std::string problem;
        for (int side = 0; side < 2 && !failed; side++) {
            std::string list = request.str(side == 0 ? "give" : "take");
            size_t start = 0;
            while (start < list.size()) {
                size_t comma = list.find(',', start);
                std::string part = list.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
                size_t colon = part.find(':');
                int pid = atoi(part.substr(0, colon).c_str());
                int quantity = colon == std::string::npos ? 1 : atoi(part.substr(colon + 1).c_str());
                int rc = agent_barter_put(side == 0, pid, quantity);
                if (rc == -2) {
                    failed = true;
                    problem = "an item you offered is in your hands or worn; unequip it first (pid " + std::to_string(pid) + ")";
                } else if (rc < quantity) {
                    failed = true;
                    problem = std::string(side == 0 ? "you do not have" : "the merchant does not have") + " that many of pid " + std::to_string(pid);
                }
                if (comma == std::string::npos) {
                    break;
                }
                start = comma + 1;
            }
        }

        int asked = 0;
        int offered = 0;
        agent_barter_values(&asked, &offered);

        if (!failed && offered <= 0) {
            failed = true;
            problem = "you must give something (caps are pid " + std::to_string(PROTO_ID_MONEY) + ")";
        }
        if (!failed && asked <= 0) {
            failed = true;
            problem = "you must take something (to sell for caps, take caps: pid " + std::to_string(PROTO_ID_MONEY) + ")";
        }
        if (!failed && asked > offered) {
            failed = true;
            problem = "offer too low: what you take costs " + std::to_string(asked) + ", what you give is worth " + std::to_string(offered);
        }

        if (failed) {
            agent_barter_reset();
            agent_barter_refresh();
            send_error(id, problem);
            return;
        }

        agent_barter_refresh();

        // For the person watching: what is offered lies on the tables for a
        // moment, with the cursor on the button that seals the deal.
        unsigned int showMs = (unsigned int)request.num("show_ms", 0);
        if (showMs > 8000) showMs = 8000;
        mouse_script_clear();
        int pointX;
        int pointY;
        if (showMs > 0 && button_point('m', &pointX, &pointY)) {
            mouse_script_glide(pointX, pointY, 2);
        }

        key_script_clear();
        key_script_add('m', showMs > 0 ? showMs + 300 : 0);
        begin_action(request, 500, 8000 + showMs, 300);
        g_action.extra = "{\"asked\":" + std::to_string(asked) + ",\"offered\":" + std::to_string(offered) + "}";
        return;
    }

    if (cmd == "create_character") {
        if (mode != AGENT_MODE_CHARACTER_EDITOR) {
            send_error(id, "the character creation screen is not open (press 'c' on the character selection screen first)");
            return;
        }

        int special[7];
        for (int stat = 0; stat < 7; stat++) {
            special[stat] = request.num(kSpecialIds[stat], 5);
        }

        // "small_guns,lockpick,speech"
        int tags[3] = { -1, -1, -1 };
        int tagCount = 0;
        std::string list = request.str("tags");
        size_t start = 0;
        while (start <= list.size() && tagCount < 3) {
            size_t comma = list.find(',', start);
            std::string word = lower_copy(list.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
            word.erase(std::remove(word.begin(), word.end(), ' '), word.end());
            if (!word.empty()) {
                int skill = find_skill(word);
                if (skill == -1) {
                    send_error(id, "unknown skill: " + word);
                    return;
                }
                tags[tagCount++] = skill;
            }
            if (comma == std::string::npos) {
                break;
            }
            start = comma + 1;
        }

        // "gifted,fast shot": names as the game shows them, case and spacing aside.
        int traits[2] = { -1, -1 };
        int traitCount = 0;
        list = request.str("traits");
        start = 0;
        while (start <= list.size()) {
            size_t comma = list.find(',', start);
            std::string word = lower_copy(list.substr(start, comma == std::string::npos ? std::string::npos : comma - start));
            word.erase(std::remove_if(word.begin(), word.end(), [](char ch) { return ch == ' ' || ch == '_' || ch == '-'; }), word.end());
            if (!word.empty()) {
                int found = -1;
                std::string known;
                for (int trait = 0; trait < TRAIT_COUNT; trait++) {
                    std::string candidate = lower_copy(trait_name(trait));
                    if (!known.empty()) known += ", ";
                    known += trait_name(trait);
                    candidate.erase(std::remove_if(candidate.begin(), candidate.end(), [](char ch) { return ch == ' ' || ch == '_' || ch == '-'; }), candidate.end());
                    if (candidate == word) {
                        found = trait;
                    }
                }
                if (found == -1 || traitCount >= 2) {
                    send_error(id, found == -1 ? "unknown trait: " + word + " (known: " + known + ")" : std::string("at most two traits"));
                    return;
                }
                traits[traitCount++] = found;
            }
            if (comma == std::string::npos) {
                break;
            }
            start = comma + 1;
        }

        std::string name = request.str("name");
        std::string genderName = lower_copy(request.str("gender"));
        int gender = genderName == "female" ? GENDER_FEMALE : (genderName == "male" ? GENDER_MALE : -1);

        char problem[200];
        problem[0] = '\0';
        if (agent_editor_create(special, tags, traits, name.empty() ? NULL : name.c_str(), request.num("age", 0), gender, problem, sizeof(problem)) != 0) {
            send_error(id, problem);
            return;
        }

        // "Done": the screen runs its own checks and the game begins.
        unsigned int showMs = (unsigned int)request.num("show_ms", 0);
        if (showMs > 8000) showMs = 8000;
        key_script_clear();
        key_script_add(KEY_RETURN, showMs);
        begin_action(request, 600, 20000 + showMs, 400);
        return;
    }

    if (cmd == "steal_take" || cmd == "steal_plant") {
        if (mode != AGENT_MODE_LOOT || agent_steal_target() == NULL) {
            send_error(id, "no pickpocket window is open (use the steal skill on a person first)");
            return;
        }

        unsigned int messagesBefore = g_messageSeq;
        int moved = agent_steal_move(cmd == "steal_plant", request.num("pid", -1), request.num("qty", 1));
        if (moved == -1) {
            send_error(id, cmd == "steal_plant" ? "you do not carry that item, or it is in your hands (use a pid from YOUR ITEMS)" : "they do not carry that item (use a pid from THEIR ITEMS)");
            return;
        }

        bool caught = moved == -2;
        // Let the game react: getting caught closes the window and wakes the
        // victim's script, which may start a fight.
        unsigned int showMs = (unsigned int)request.num("show_ms", 0);
        if (showMs > 5000) showMs = 5000;
        unsigned int minMs = caught ? 700 : 150;
        if (showMs > minMs) {
            minMs = showMs;
        }
        begin_action(request, minMs, 8000 + showMs, caught ? 400 : 100);
        // What the game said about the move itself belongs to this action.
        g_action.messageSeq = messagesBefore;
        g_action.extra = std::string("{\"moved\":") + std::to_string(moved > 0 ? moved : 0) + ",\"caught\":" + (caught ? "true" : "false") + "}";
        return;
    }

    if (cmd == "list_files") {
        char** files;
        int count = db_get_file_list(request.str("pattern").c_str(), &files, NULL, 0);
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.key("files");
        w.beginArray();
        for (int index = 0; index < count; index++) {
            w.vstr(files[index]);
        }
        w.endArray();
        w.endObject();
        if (count > 0) {
            db_free_file_list(&files, NULL);
        }
        net_send(w.s);
        return;
    }

    if (cmd == "read_file") {
        DB_FILE* stream = db_fopen(request.str("path").c_str(), "rb");
        if (stream == NULL) {
            send_error(id, "cannot open that file");
            return;
        }
        long size = db_filelength(stream);
        std::vector<unsigned char> data;
        if (size > 0 && size < 32 * 1024 * 1024) {
            data.resize((size_t)size);
            size_t got = db_fread(&data[0], 1, (size_t)size, stream);
            data.resize(got);
        }
        db_fclose(stream);
        JsonWriter w;
        w.beginObject();
        w.kint("id", id);
        w.kbool("ok", true);
        w.kint("size", (long long)data.size());
        w.kstr("base64", base64(data.empty() ? NULL : &data[0], data.size()));
        w.endObject();
        net_send(w.s);
        return;
    }

    // ----- actions that do not depend on the screen

    if (cmd == "wait") {
        unsigned int ms = (unsigned int)request.num("ms", 500);
        if (ms > 60000) ms = 60000;
        begin_action(request, ms, ms + 30, 0);
        return;
    }

    if (cmd == "key" || cmd == "keys" || cmd == "type") {
        key_script_clear();
        if (cmd == "type") {
            std::string text = request.str("text");
            for (size_t index = 0; index < text.size(); index++) {
                key_script_add((unsigned char)text[index], 60);
            }
        } else {
            std::string list = request.str(cmd == "key" ? "key" : "keys");
            size_t start = 0;
            bool single = cmd == "key";
            while (start <= list.size()) {
                size_t comma = single ? std::string::npos : list.find(',', start);
                std::string name = list.substr(start, comma == std::string::npos ? std::string::npos : comma - start);
                while (!name.empty() && name[0] == ' ') name.erase(0, 1);
                int code = key_code_from_name(name);
                if (code == -1) {
                    key_script_clear();
                    send_error(id, "unknown key: " + name);
                    return;
                }
                if (code == KEY_ESCAPE && g_keySteps.empty() && current_mode() == AGENT_MODE_MAIN_MENU) {
                    // On the main menu Escape means one thing: leave the program.
                    key_script_clear();
                    send_error(id, "not pressed: on the main menu Escape closes the game. There is no screen to close here: start a new game or load one");
                    return;
                }
                key_script_add(code, (unsigned int)request.num("delay", 350));
                if (comma == std::string::npos) {
                    break;
                }
                start = comma + 1;
            }
        }
        if (g_keySteps.empty()) {
            send_error(id, "nothing to press");
            return;
        }
        g_keySteps[0].delay = 0;
        begin_action(request, 350, 8000 + 400 * (unsigned int)g_keySteps.size(), 200);
        return;
    }

    if (cmd == "click" || cmd == "mouse_move" || cmd == "drag") {
        mouse_script_clear();
        int x = request.num("x", -1);
        int y = request.num("y", -1);
        if (x < 0 || y < 0) {
            send_error(id, "x and y are required");
            return;
        }
        if (cmd == "mouse_move") {
            mouse_script_add(x, y, 0, 3);
        } else if (cmd == "click") {
            mouse_script_click(x, y, request.str("button") == "right" ? 2 : 1);
        } else {
            int x2 = request.num("x2", x);
            int y2 = request.num("y2", y);
            mouse_script_add(x, y, 0, 3);
            mouse_script_add(x, y, 1, 4);
            for (int step = 1; step <= 6; step++) {
                mouse_script_add(x + (x2 - x) * step / 6, y + (y2 - y) * step / 6, 1, 2);
            }
            mouse_script_add(x2, y2, 1, 4);
            mouse_script_add(x2, y2, 0, 3);
        }
        begin_action(request, 350, 8000, 250);
        return;
    }

    // ----- dialog

    if (cmd == "say") {
        AgentDialogInfo info;
        agent_gdialog_get(&info);
        if (!info.active || mode != AGENT_MODE_DIALOG) {
            send_error(id, "no conversation is open");
            return;
        }
        int option = request.num("option", 0);
        if (option < 1 || option > info.optionCount || option > 9) {
            send_error(id, "no such option");
            return;
        }
        // For the person watching: the cursor goes to the chosen line, which
        // lights up, and only after a moment the line is taken.
        unsigned int showMs = (unsigned int)request.num("show_ms", 0);
        if (showMs > 5000) showMs = 5000;
        mouse_script_clear();
        int pointX;
        int pointY;
        if (showMs > 0 && button_point('0' + option, &pointX, &pointY)) {
            mouse_script_glide(pointX, pointY, 2);
        } else {
            showMs = 0;
        }

        key_script_clear();
        key_script_add('0' + option, showMs > 0 ? showMs + 300 : 0);
        begin_action(request, 400, 8000 + showMs, 250);
        return;
    }

    // ----- world map

    if (cmd == "travel" || cmd == "enter" || cmd == "stop") {
        if (mode != AGENT_MODE_WORLDMAP || !g_worldmapValid) {
            send_error(id, "not on the world map");
            return;
        }

        if (cmd == "enter") {
            if (!g_worldmap.can_enter) {
                send_error(id, "cannot enter while travelling");
                return;
            }
            g_wmWayActive = false;
            g_worldmapRequest = AGENT_WM_REQUEST_ENTER;
            begin_action(request, 500, 10000, 300);
            return;
        }

        if (cmd == "stop") {
            g_wmWayActive = false;
            g_worldmapRequest = AGENT_WM_REQUEST_STOP;
            begin_action(request, 300, 4000, 200);
            return;
        }

        int x = request.num("x", -1);
        int y = request.num("y", -1);
        if (request.has("town")) {
            int town = request.num("town", -1);
            if (town < 0 || town >= TOWN_COUNT) {
                send_error(id, "no such town");
                return;
            }
            x = kTownGrid[town][0] * 50 + 25;
            y = kTownGrid[town][1] * 50 + 25;
        }
        if (x < 0 || y < 0 || x >= 1400 || y >= 1500) {
            send_error(id, "target is outside the world map (x 0-1399, y 0-1499)");
            return;
        }
        // Where the straight line there meets the sea the party walks round
        // it, corner by corner (the next corners are ordered as each is
        // reached: see agent_bridge_worldmap_publish).
        // Country not to be caught in by the day's roll for an ambush: the
        // tables of encounters given as "shun" (numbers, separated by commas).
        g_wmShun = 0;
        {
            std::string list = request.str("shun", "");
            size_t at = 0;
            while (at < list.size()) {
                size_t end = list.find(',', at);
                if (end == std::string::npos) {
                    end = list.size();
                }
                int table = atoi(list.substr(at, end - at).c_str());
                if (end > at && table >= 0 && table < 32) {
                    g_wmShun |= 1u << table;
                }
                at = end + 1;
            }
        }
        int legX = x;
        int legY = y;
        g_wmWayActive = false;
        if (!wm_next_leg(g_worldmap.x, g_worldmap.y, x, y, &legX, &legY)) {
            send_error(id, "no way there by land: the sea lies between, and the party does not cross water");
            return;
        }
        if (legX != x || legY != y) {
            g_wmWayActive = true;
            g_wmFinalX = x;
            g_wmFinalY = y;
            g_wmLegX = legX;
            g_wmLegY = legY;
        }
        g_worldmapRequest = AGENT_WM_REQUEST_GOTO;
        g_worldmapRequestX = legX;
        g_worldmapRequestY = legY;
        // Long trips are cut into legs so that the player can reconsider.
        begin_action(request, 500, (unsigned int)request.num("max_ms", 20000), 300);
        return;
    }

    if (cmd == "choose_entrance") {
        if (mode != AGENT_MODE_TOWNMAP || !g_townmapValid) {
            send_error(id, "not on the town map");
            return;
        }
        int option = request.num("n", 0);
        if (option < 1 || option > g_townmap.count) {
            send_error(id, "no such entrance");
            return;
        }
        key_script_clear();
        key_script_add(514 + option - 1, 0);
        begin_action(request, 500, 10000, 300);
        return;
    }

    // ----- save and load

    if (cmd == "save" || cmd == "load") {
        int slot = request.num("slot", 9);
        if (slot < 0 || slot > 9) {
            send_error(id, "slot must be 0-9");
            return;
        }

        if (cmd == "load" && !agent_save_slot_exists(slot)) {
            send_error(id, "there is no saved game in that slot");
            return;
        }

        key_script_clear();
        if (mode == AGENT_MODE_MAP || mode == AGENT_MODE_COMBAT) {
            if (cmd == "save" && isInCombat()) {
                send_error(id, "cannot save during combat");
                return;
            }
            agent_quick_slot_prepare(slot);
            key_script_add(cmd == "save" ? KEY_F6 : KEY_F7, 0);
        } else if (mode == AGENT_MODE_MAIN_MENU && cmd == "load") {
            // Load screen: pick the slot with Home + arrows, confirm with Enter.
            key_script_add('l', 0);
            key_script_add(KEY_HOME, 900);
            for (int index = 0; index < slot; index++) {
                key_script_add(KEY_ARROW_DOWN, 150);
            }
            key_script_add(KEY_RETURN, 400);
        } else {
            send_error(id, std::string("cannot ") + cmd + " on this screen");
            return;
        }
        begin_action(request, 600, 20000, 400);
        return;
    }

    // ----- world actions (run from the map loop)

    static const char* const kWorldCommands[] = {
        "move_to", "move_dir", "talk", "use", "loot", "pickup", "use_skill", "use_item_on", "attack",
        "end_turn", "end_combat", "start_combat", "switch_hand", "toggle_attack_mode", "sneak",
        "holster", "draw", "equip", "unequip", "use_item", "reload", "kb_load_map", "debug_map",
    };

    for (size_t index = 0; index < sizeof(kWorldCommands) / sizeof(kWorldCommands[0]); index++) {
        if (cmd == kWorldCommands[index]) {
            if (!world_ready(error)) {
                send_error(id, error);
                return;
            }
            mouse_script_clear();
            queue_world_action(request, (unsigned int)request.num("max_ms", cmd == "attack" ? 30000 : 15000));
            return;
        }
    }

    send_error(id, "unknown command: " + cmd);
}

// ---------------------------------------------------------------------------
// Pause loop
// ---------------------------------------------------------------------------

bool action_busy()
{
    int mode = current_mode();

    if (!g_action.executed) {
        return true;
    }

    if (mode == AGENT_MODE_MAP || mode == AGENT_MODE_COMBAT) {
        if (obj_dude != NULL && anim_busy(obj_dude) != 0) {
            return true;
        }
        if (g_action.target != NULL && anim_busy(g_action.target) != 0) {
            return true;
        }
        if (agent_combat_busy()) {
            return true;
        }
    } else if (mode == AGENT_MODE_WORLDMAP) {
        if (g_worldmapValid && g_worldmap.moving) {
            return true;
        }
        if (g_worldmapRequest != AGENT_WM_REQUEST_NONE) {
            return true;
        }
    }

    return false;
}

bool action_done(bool* timedOut)
{
    unsigned int now = agent_bridge_ticks();
    unsigned int elapsed = now - g_action.start;
    *timedOut = false;

    if (g_action.failed) {
        return true;
    }

    if (elapsed >= g_action.maxMs) {
        *timedOut = true;
        return true;
    }

    if (g_mouseIndex < g_mouseSteps.size() || g_keyIndex < g_keySteps.size()) {
        return false;
    }

    if (elapsed < g_action.minMs) {
        return false;
    }

    if (action_busy()) {
        g_action.idle = false;
        return false;
    }

    if (!g_action.idle) {
        g_action.idle = true;
        g_action.idleSince = now;
    }

    return now - g_action.idleSince >= g_action.settleMs;
}

void finish_action(bool timedOut)
{
    JsonWriter w;
    w.beginObject();
    w.kint("id", g_action.id);
    w.kbool("ok", !g_action.failed);
    w.kstr("cmd", g_action.cmd);
    if (g_action.failed) {
        w.kstr("error", g_action.error);
    }
    w.kint("elapsed_ms", agent_bridge_ticks() - g_action.start);
    w.kbool("timeout", timedOut);
    if (timedOut && !g_action.executed) {
        w.kstr("note", "the game never reached a point where this could be done");
    }
    w.kstr("mode", kModeNames[current_mode()]);
    w.kbool("human", g_human);
    if (g_action.legEnd >= 0 && !g_action.failed && obj_dude != NULL && current_mode() == AGENT_MODE_MAP && !isInCombat()
        && map_get_index_number() == g_action.legMap && obj_dude->elevation == g_action.legElevation
        && obj_dude->tile != g_action.legEnd) {
        // The leg was cut short: a blow (a trap in the floor, a field that
        // hurts) or somebody stepping into the way stops the game's walk
        // where it is, and the walk said "arrived" before it began. Told as
        // it is, so that the caller walks on instead of taking a hex in the
        // middle of the corridor for the place asked for.
        g_action.extra = std::string("{\"arrived\":false,\"cut_short\":true,\"remaining\":")
            + std::to_string(g_action.legLeft + tile_dist(obj_dude->tile, g_action.legEnd)) + "}";
    }
    g_action.legEnd = -1;
    if (!g_action.extra.empty()) {
        w.key("info");
        w.raw(g_action.extra);
    }
    w.key("messages");
    w.beginArray();
    for (size_t index = 0; index < g_messages.size(); index++) {
        if (g_messages[index].seq > g_action.messageSeq) {
            w.vstr(g_messages[index].text);
        }
    }
    w.endArray();
    w.endObject();
    net_send(w.s);

    mouse_script_clear();
    key_script_clear();
    g_hasPending = false;
    g_worldmapRequest = AGENT_WM_REQUEST_NONE;
    g_running = false;
}

// Keeps the character in view: re-centres the map when it leaves the middle
// part of the screen (`margin` is the share of the screen kept free on each side).
void follow_character(int marginPercent)
{
    int mode = current_mode();
    if ((mode != AGENT_MODE_MAP && mode != AGENT_MODE_COMBAT) || obj_dude == NULL || obj_dude->elevation != map_elevation) {
        return;
    }

    int x;
    int y;
    tile_center(obj_dude->tile, obj_dude->elevation, &x, &y);
    int width = scr_size.lrx - scr_size.ulx + 1;
    int height = scr_size.lry - scr_size.uly + 1 - 100;
    int marginX = width * marginPercent / 100;
    int marginY = height * marginPercent / 100;
    if (x < marginX || x > width - marginX || y < marginY || y > height - marginY) {
        tile_set_center(obj_dude->tile, TILE_SET_CENTER_REFRESH_WINDOW);
    }
}

void pause_loop()
{
    unsigned int began = SDL_GetTicks();
    unsigned int lastPresent = 0;

    follow_character(30);

    while (!g_running && !g_human) {
        std::vector<std::string> lines;
        net_poll(10, lines);

        for (size_t index = 0; index < lines.size() && !g_running && !g_human; index++) {
            Request request;
            if (!parse_request(lines[index], request)) {
                send_error(0, "malformed request");
                continue;
            }
            handle_request(request);
        }

        GNW95_process_message();

        unsigned int now = SDL_GetTicks();
        if (now - lastPresent >= 50) {
            renderPresent();
            lastPresent = now;
        }
    }

    g_pausedTotal += SDL_GetTicks() - began;
    g_action.start = agent_bridge_ticks();
    g_action.started = true;
    g_keyTime = g_action.start;
}

} // namespace

// ---------------------------------------------------------------------------
// Public interface
// ---------------------------------------------------------------------------

void agent_bridge_init()
{
    if (agent_bridge_active || g_listenFd != -1) {
        return;
    }

    const char* port = getenv("FALLOUT_AGENT_PORT");
    if (port == NULL || port[0] == '\0') {
        return;
    }

    if (!net_open(atoi(port))) {
        fprintf(stderr, "agent bridge: cannot listen on 127.0.0.1:%s\n", port);
        return;
    }

    g_action = ActionState();
    agent_bridge_active = true;
    // A click on the side panel should work even when the window is not the
    // one in front, which is the usual case while the models play.
    SDL_SetHint(SDL_HINT_MOUSE_FOCUS_CLICKTHROUGH, "1");
    fprintf(stderr, "agent bridge: listening on 127.0.0.1:%s\n", port);
}

unsigned int agent_bridge_ticks()
{
    return SDL_GetTicks() - g_pausedTotal;
}

void agent_bridge_push_mode(int mode)
{
    if (!agent_bridge_active) {
        return;
    }

    g_modes.push_back(mode);

    if (mode == AGENT_MODE_COMBAT) {
        g_combatTurn++;
    } else if (mode == AGENT_MODE_WORLDMAP || mode == AGENT_MODE_TOWNMAP) {
        // The cursor on a screen edge scrolls the world map.
        mouse_set_position(560, 300);
        g_worldmapValid = false;
        g_townmapValid = false;
    }
}

void agent_bridge_pop_mode()
{
    if (!agent_bridge_active || g_modes.empty()) {
        return;
    }

    int mode = g_modes.back();
    g_modes.pop_back();

    if (mode == AGENT_MODE_WORLDMAP) {
        g_worldmapValid = false;
    } else if (mode == AGENT_MODE_TOWNMAP) {
        g_townmapValid = false;
    }
}

void agent_bridge_tick()
{
    if (!agent_bridge_active || g_inTick) {
        return;
    }

    g_inTick = true;

    if (!g_titleSet && gSdlWindow != NULL) {
        g_titleSet = true;
        show_who_plays();
    }

    if (g_human) {
        // The game runs on; the remote player may only look.
        serve_while_human();
        g_inTick = false;
        return;
    }

    if (g_running) {
        unsigned int now = agent_bridge_ticks();
        if (g_keyIndex < g_keySteps.size() && now - g_keyTime >= g_keySteps[g_keyIndex].delay) {
            // Keys are pressed one after another over a second or more, and
            // the game can end in between (Vault 13 out of water while the
            // character sleeps): an Escape meant to close a screen would then
            // reach the main menu, where it closes the whole program.
            int code = g_keySteps[g_keyIndex].code;
            if (code != KEY_ESCAPE || current_mode() != AGENT_MODE_MAIN_MENU) {
                GNW_add_input_buffer(code);
            }
            g_keyIndex++;
            g_keyTime = now;
        }

        // The viewer should never lose sight of the character on a long walk.
        follow_character(22);

        bool timedOut = false;
        if (!action_done(&timedOut)) {
            g_inTick = false;
            return;
        }

        finish_action(timedOut);
    }

    pause_loop();

    g_inTick = false;
}

void agent_bridge_run_pending()
{
    if (agent_bridge_active && g_debugEndMovie && !scripts_endgame_requested()) {
        // Testing aid (debug_endgame): after the slides, if they were asked for.
        g_debugEndMovie = false;
        endgame_movie();
        return;
    }

    if (!agent_bridge_active || !g_running || !g_hasPending) {
        return;
    }

    // Clear first: the command may start a fight, whose loop comes back here.
    g_hasPending = false;
    g_action.executed = true;

    Request request = g_pending;
    execute_world(request);
}

void agent_bridge_mouse_state(int* dx, int* dy, int* buttons)
{
    *dx = 0;
    *dy = 0;
    *buttons = g_mouseButtons;

    if (!g_running || g_mouseIndex >= g_mouseSteps.size()) {
        g_mouseButtons = 0;
        *buttons = 0;
        return;
    }

    MouseStep& step = g_mouseSteps[g_mouseIndex];

    int x;
    int y;
    mouse_get_position(&x, &y);
    *dx = step.x - x;
    *dy = step.y - y;
    *buttons = step.buttons;
    g_mouseButtons = step.buttons;

    if (--step.polls <= 0) {
        g_mouseIndex++;
    }
}

void agent_bridge_on_display_print(const char* text)
{
    if (!agent_bridge_active || g_suppressMessages || text == NULL || text[0] == '\0') {
        return;
    }

    add_message(text);
}

void agent_bridge_on_float_text(Object* owner, const char* text)
{
    if (!agent_bridge_active || owner == NULL || text == NULL || text[0] == '\0') {
        return;
    }

    add_message(safe_name(owner) + " says: " + text);
}

void agent_bridge_on_attack(Object* attacker, Object* defender, int defenderDamage, int defenderFlags, int attackerDamage, int attackerFlags)
{
    if (!agent_bridge_active) {
        return;
    }

    JsonWriter w;
    w.beginObject();
    w.kstr("type", "attack");
    if (attacker != NULL) {
        w.kstr("attacker", safe_name(attacker));
        w.kbool("attacker_is_you", attacker == obj_dude);
        if (attacker != obj_dude && FID_TYPE(attacker->fid) == OBJ_TYPE_CRITTER) {
            w.kint("attacker_max_hp", stat_level(attacker, STAT_MAXIMUM_HIT_POINTS));
        }
    }
    if (defender != NULL) {
        w.kstr("defender", safe_name(defender));
        w.kbool("defender_is_you", defender == obj_dude);
        if (defender != obj_dude && FID_TYPE(defender->fid) == OBJ_TYPE_CRITTER) {
            w.kint("defender_max_hp", stat_level(defender, STAT_MAXIMUM_HIT_POINTS));
        }
    }
    w.kbool("hit", (attackerFlags & DAM_HIT) != 0);
    w.kint("damage", defenderDamage);
    w.kbool("critical", (defenderFlags & DAM_CRITICAL) != 0 || (attackerFlags & DAM_CRITICAL) != 0);
    w.kbool("killed", (defenderFlags & DAM_DEAD) != 0);
    w.kbool("knocked_out", (defenderFlags & DAM_KNOCKED_OUT) != 0);
    if (attackerDamage > 0) {
        w.kint("self_damage", attackerDamage);
    }
    w.endObject();
    add_event(w.s);
}

void agent_bridge_on_dose(int amount)
{
    if (!agent_bridge_active) {
        return;
    }
    g_doseMap = map_get_index_number();
    g_doseTime = game_time();
    g_doseSize = amount;
    g_doseInFight = isInCombat();
}

void agent_bridge_on_event(const char* type, const char* detail)
{
    if (!agent_bridge_active) {
        return;
    }

    JsonWriter w;
    w.beginObject();
    w.kstr("type", type);
    if (detail != NULL && detail[0] != '\0') {
        w.kstr("detail", detail);
    }
    w.endObject();
    add_event(w.s);
}

// What a line of a conversation leads to is often decided by a roll the
// player never sees: the script rolls a skill or a stat and goes one way or
// the other. The roll is told, so that a line that failed is known for what
// it was: a chance that did not come up, not a line that never works.
void agent_bridge_on_roll(bool isSkill, int which, int modifier, int level, int roll)
{
    if (!agent_bridge_active) {
        return;
    }

    int chance;
    const char* name;
    if (isSkill) {
        if (which < 0 || which >= SKILL_COUNT) {
            return;
        }
        name = kSkillIds[which];
        chance = level + modifier;
    } else {
        if (which < 0 || which >= 7) {
            return;
        }
        name = kSpecialIds[which];
        chance = (level + modifier) * 10;
    }
    chance = chance < 0 ? 0 : (chance > 100 ? 100 : chance);

    JsonWriter w;
    w.beginObject();
    w.kstr("type", "roll");
    w.kstr("kind", isSkill ? "skill" : "stat");
    w.kstr("name", name);
    w.kint("level", level);
    w.kint("mod", modifier);
    w.kint("chance", chance);
    w.kbool("passed", roll == ROLL_SUCCESS || roll == ROLL_CRITICAL_SUCCESS);
    w.kbool("critical", roll == ROLL_CRITICAL_SUCCESS || roll == ROLL_CRITICAL_FAILURE);
    w.kstr("screen", kModeNames[current_mode()]);
    w.endObject();
    add_event(w.s);
}

void agent_bridge_set_box(const char* title, const char** body, int bodyLength)
{
    if (!agent_bridge_active) {
        return;
    }

    g_boxActive = true;
    g_boxTitle = title != NULL ? title : "";
    g_boxBody.clear();
    for (int index = 0; index < bodyLength; index++) {
        if (body != NULL && body[index] != NULL) {
            g_boxBody.push_back(body[index]);
        }
    }

    std::string line = "[box] " + g_boxTitle;
    for (size_t index = 0; index < g_boxBody.size(); index++) {
        line += " " + g_boxBody[index];
    }
    add_message(line);
}

void agent_bridge_clear_box()
{
    g_boxActive = false;
}

int agent_bridge_called_shot()
{
    return g_calledShot;
}

bool agent_bridge_human()
{
    return g_human;
}

bool agent_bridge_hotkey(int scancode, bool down)
{
    if (scancode == SDL_SCANCODE_F8) {
        if (down) {
            set_hud(!g_hudOn);
        }
        return true;
    }
    if (scancode == SDL_SCANCODE_F11) {
        // The mouse belongs to the game while a person plays, so the letter
        // size has a key as well: bigger each time, then small again.
        if (down) {
            hud_resize(1, true);
        }
        return true;
    }
    if (scancode != SDL_SCANCODE_F9) {
        return false;
    }
    // Act on the press; swallow the release too.
    if (down) {
        set_human(!g_human);
    }
    return true;
}

bool agent_bridge_click(int x, int y)
{
    if (!agent_bridge_active || !g_hudOn || svga_panel_width() <= 0) {
        return false;
    }

    // While a person plays the mouse is the game's own: the pointer is
    // hidden and held, and where a click is reported says nothing.
    if (g_human) {
        return false;
    }

    x -= svga_panel_left();
    if (x < 0) {
        return false;
    }

    for (int index = 0; index < 2; index++) {
        const SDL_Rect& button = g_hudButtons[index];
        // A little slack around the button: it is small.
        if (x >= button.x - 3 && x < button.x + button.w + 3 && y >= button.y - 3 && y < button.y + button.h + 3) {
            hud_resize(index == 0 ? -1 : 1, false);
            break;
        }
    }
    return true;
}

void agent_bridge_attack_reset()
{
    // Back to the plain primary attack, so that the numbers reported next
    // are always those of the same mode.
    agent_intface_set_attack(false, false);
    g_calledShot = HIT_LOCATION_UNCALLED;
}

void agent_bridge_auto_loot(Object* looter, Object* target)
{
    Inventory* inventory = &(target->data.inventory);

    if (inventory->length == 0) {
        add_message("You search " + safe_name(target) + " and find nothing.");
        return;
    }

    // A corpse still "holds" what it had in hands.
    for (int index = 0; index < inventory->length; index++) {
        inventory->items[index].item->flags &= ~OBJECT_EQUIPPED;
    }

    std::string taken;
    std::string left;
    int index = 0;
    while (index < inventory->length) {
        Object* item = inventory->items[index].item;
        int quantity = inventory->items[index].quantity;
        std::string label = std::to_string(quantity) + "x " + safe_name(item);

        if (item_move(target, looter, item, quantity) == 0) {
            if (!taken.empty()) taken += ", ";
            taken += label;
            // The entry is gone; the same index now holds the next one.
        } else {
            if (!left.empty()) left += ", ";
            left += label;
            index++;
        }
    }

    if (!taken.empty()) {
        add_message("You search " + safe_name(target) + " and take: " + taken + ".");
    }
    if (!left.empty()) {
        add_message("Too heavy to carry, left behind: " + left + ".");
    }

    intface_update_items(false);
}

void agent_bridge_choose_perk()
{
    int available[PERK_COUNT];
    int count = perk_make_list(available);

    int chosen = -1;
    for (size_t wanted = 0; wanted < g_perkPlan.size() && chosen == -1; wanted++) {
        for (int index = 0; index < count; index++) {
            if (lower_copy(perk_name(available[index])) == g_perkPlan[wanted]) {
                chosen = available[index];
                break;
            }
        }
    }

    // Nothing from the plan is on offer: take the first ordinary perk rather
    // than leave the choice hanging. Tag! and Mutate! need a dialog of their own.
    for (int index = 0; index < count && chosen == -1; index++) {
        if (available[index] != PERK_TAG && available[index] != PERK_MUTATE) {
            chosen = available[index];
        }
    }

    if (chosen == -1 || perk_add(chosen) != 0) {
        return;
    }

    add_message(std::string("You gain the perk: ") + perk_name(chosen) + ".");

    JsonWriter w;
    w.beginObject();
    w.kstr("type", "perk");
    w.kstr("detail", perk_name(chosen));
    w.endObject();
    add_event(w.s);
}

void agent_bridge_worldmap_publish(const AgentWorldmapState* state)
{
    g_worldmap = *state;
    g_worldmapValid = true;

    // A way round the sea is walked corner by corner: the party has stopped
    // at the corner it was sent to, so the next one is ordered, until the
    // place asked for is reached. Stopped anywhere else (an encounter, the
    // shore after all), the walk is over.
    if (g_wmWayActive && !state->moving && g_worldmapRequest == AGENT_WM_REQUEST_NONE) {
        int legX = state->x;
        int legY = state->y;
        if (state->x == g_wmLegX && state->y == g_wmLegY
            && wm_next_leg(state->x, state->y, g_wmFinalX, g_wmFinalY, &legX, &legY)
            && (legX != state->x || legY != state->y)) {
            g_wmLegX = legX;
            g_wmLegY = legY;
            g_wmWayActive = legX != g_wmFinalX || legY != g_wmFinalY;
            g_worldmapRequest = AGENT_WM_REQUEST_GOTO;
            g_worldmapRequestX = legX;
            g_worldmapRequestY = legY;
        } else {
            g_wmWayActive = false;
        }
    }
}

bool agent_bridge_worldmap_shuns(int encounterTable)
{
    return !g_human && encounterTable >= 0 && encounterTable < 32 && (g_wmShun & (1u << encounterTable)) != 0;
}

bool agent_bridge_worldmap_take_request(int* type, int* x, int* y)
{
    if (g_worldmapRequest == AGENT_WM_REQUEST_NONE) {
        return false;
    }

    *type = g_worldmapRequest;
    *x = g_worldmapRequestX;
    *y = g_worldmapRequestY;
    g_worldmapRequest = AGENT_WM_REQUEST_NONE;
    return true;
}

void agent_bridge_townmap_publish(const AgentTownmapState* state)
{
    g_townmap = *state;
    g_townmapValid = true;
}

#endif // _WIN32

} // namespace fallout
