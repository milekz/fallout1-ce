#!/usr/bin/env python3
"""Hands the running game to a person, or back to the models.

    control.py human          you play; the models wait
    control.py llm            the models play again
    control.py advice on|off  while you play, the strategist keeps giving advice (to you), or not
    control.py hud on|off     the panel beside the game picture (the same as F8 in the game window)
    control.py hud + | -      bigger or smaller letters in the panel (F11, or the buttons in its corner)
    control.py                says how to use it

The same thing is done at once by the F9 key in the game window. This command
leaves a note that the running player picks up within a second or two, or
before its next decision when it is waiting for a model.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
WORDS = {"human": "human", "czlowiek": "human", "człowiek": "human", "ja": "human", "me": "human",
         "llm": "llm", "model": "llm", "modele": "llm", "bot": "llm", "ai": "llm"}


ON_OFF = {"on": True, "off": False, "tak": True, "nie": False, "wlacz": True, "wylacz": False}


def leave_note(note):
    tmp = os.path.join(HERE, "control.json.tmp")
    with open(tmp, "w") as stream:
        json.dump(note, stream)
    os.replace(tmp, os.path.join(HERE, "control.json"))


def main(argv):
    words = [word.lower() for word in argv]
    if len(words) == 2 and words[0] in ("advice", "rady", "podpowiedzi") and words[1] in ON_OFF:
        leave_note({"advice": ON_OFF[words[1]]})
        print("Saved: the strategist's advice for the person is %s." % ("on" if ON_OFF[words[1]] else "off"))
        return 0
    if len(words) == 2 and words[0] in ("hud", "panel") and words[1] in ON_OFF:
        leave_note({"hud": ON_OFF[words[1]]})
        print("Saved: the panel beside the game picture is %s." % ("on" if ON_OFF[words[1]] else "off"))
        return 0
    if len(words) == 2 and words[0] in ("hud", "panel") and words[1] in ("+", "-", "plus", "minus"):
        bigger = words[1] in ("+", "plus")
        leave_note({"hud_size": 1 if bigger else -1})
        print("Saved: %s letters in the panel." % ("bigger" if bigger else "smaller"))
        return 0
    who = WORDS.get(words[0]) if len(words) == 1 else None
    if who is None:
        print("Usage: control.sh human  (you play)  |  control.sh llm  (the models play)  |  control.sh advice on|off  (the strategist's advice while you play)")
        print("       control.sh hud on|off  (the panel beside the game picture)  |  control.sh hud + or -  (letter size)")
        print("The keys in the game window do the same at once: F9 takes the game over, F8 the panel, F11 the letter size.")
        return 0 if not argv else 1
    leave_note({"who": who})
    print("Saved: %s. A running game switches in a moment." % ("a person plays" if who == "human" else "the models play"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
