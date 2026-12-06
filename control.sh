#!/bin/sh
# Oddaje dzialajaca gre czlowiekowi albo z powrotem modelom (to samo robi F9 w oknie gry).
#   ./control.sh human    sterujesz Ty, modele czekaja
#   ./control.sh llm      steruja znowu modele
cd "$(dirname "$0")"
exec python3 agent/control.py "$@"
