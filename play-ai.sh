#!/bin/sh
# Dwa modele graja w Fallouta: strateg (GLM) doradza, postac (Kimi) wykonuje.
# Przyklady:
#   ./play-ai.sh                     graj bez limitu
#   ./play-ai.sh --steps 50          zatrzymaj po 50 decyzjach
#   ./play-ai.sh --screenshots both  pokaz modelom takze obraz ekranu
#   ./play-ai.sh --resume agent/runs/<katalog>   kontynuuj wczesniejsza gre
set -e
cd "$(dirname "$0")"
exec python3 agent/play.py "$@"
