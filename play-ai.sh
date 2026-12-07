#!/bin/sh
# Two language models play Fallout: the strategist advises, the pilot acts.
# Examples:
#   ./play-ai.sh                     play with no limit
#   ./play-ai.sh --steps 50          stop after 50 decisions
#   ./play-ai.sh --screenshots both  show the models the picture of the screen too
#   ./play-ai.sh --resume agent/runs/<folder>    go on with an earlier game
set -e
cd "$(dirname "$0")"
exec python3 agent/play.py "$@"
