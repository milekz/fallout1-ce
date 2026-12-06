#!/bin/sh
# Pokazuje i zmienia, ktory model gra ktora role - takze w trakcie rozgrywki.
#   ./switch-model.sh                     kto gra i jakie sa modele
#   ./switch-model.sh strateg deepseek    zmiana stratega
#   ./switch-model.sh postac kimi:high    zmiana postaci (z poziomem myslenia)
#   ./switch-model.sh zamien              zamiana rol
cd "$(dirname "$0")"
exec python3 agent/switch.py "$@"
