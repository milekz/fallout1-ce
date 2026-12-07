#!/bin/sh
# Shows and changes which model plays which role - also while a game is running.
#   ./switch-model.sh                         who plays, and the models to choose from
#   ./switch-model.sh strategist deepseek     another strategist
#   ./switch-model.sh pilot kimi:high         another pilot (with its reasoning effort)
#   ./switch-model.sh swap                    the two swap places
cd "$(dirname "$0")"
exec python3 agent/switch.py "$@"
