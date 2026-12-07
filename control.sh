#!/bin/sh
# Hands the running game to a person, or back to the models (F9 in the game window does the same).
#   ./control.sh human    you play, the models wait
#   ./control.sh llm      the models play again
cd "$(dirname "$0")"
exec python3 agent/control.py "$@"
