#!/usr/bin/env python3
"""Shows and changes which model plays which role - also while a game is running.

    switch.py                         who plays what, and the models to choose from
    switch.py strateg deepseek        the strategist becomes DeepSeek
    switch.py postac kimi:high        the pilot becomes Kimi with reasoning effort "high"
    switch.py strateg=glm postac=deepseek
    switch.py zamien                  the two swap places

A running game picks the change up before its next question to a model.
The choice is kept in roles.json next to this file; the models themselves are
listed under "models" in config.json, where new ones can be added.
"""

import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import llm  # noqa: E402

ROLE_NAMES = {"strategist": "strategist", "strateg": "strategist", "s": "strategist",
              "pilot": "pilot", "postac": "pilot", "postać": "pilot", "p": "pilot",
              "escalation": "escalation", "eskalacja": "escalation", "ratunek": "escalation", "rescue": "escalation", "e": "escalation"}
LABELS = {"strategist": "strateg", "pilot": "postac", "escalation": "eskalacja"}


def read_json(path, default):
    try:
        with open(path) as stream:
            return json.load(stream)
    except (OSError, ValueError):
        return default


def write_roles(path, changes):
    """Merges `changes` ({role: choice}) into the roles file."""
    roles = read_json(path, {})
    roles = dict((role, choice) for role, choice in roles.items() if role in llm.ALL_ROLES)
    roles.update(changes)
    tmp = path + ".tmp"
    with open(tmp, "w") as stream:
        json.dump(roles, stream, indent=1)
        stream.write("\n")
    os.replace(tmp, path)
    return roles


def catalog_of(config_path):
    cfg = read_json(config_path, {})
    catalog = cfg.get("models")
    defaults = dict(cfg.get("roles") or {})
    if not isinstance(catalog, dict) or not catalog:
        catalog = dict((role, cfg[role]) for role in llm.ROLES if isinstance(cfg.get(role), dict))
        defaults = dict((role, role) for role in catalog)
    return catalog, defaults


def resolve(catalog, wanted):
    """A choice typed by a person -> 'name' or 'name:effort' as stored."""
    name, effort = llm.split_choice(wanted)
    lowered = name.lower()
    matches = [key for key in catalog if key.lower() == lowered or str(catalog[key].get("model", "")).lower() == lowered]
    if not matches:
        matches = [key for key in catalog if key.lower().startswith(lowered) or str(catalog[key].get("model", "")).lower().startswith(lowered)]
    if len(matches) != 1:
        raise ValueError("nieznany model %r; do wyboru: %s" % (name, ", ".join(sorted(catalog))))
    if effort and effort not in llm.EFFORTS:
        raise ValueError("nieznany poziom myslenia %r; do wyboru: %s" % (effort, ", ".join(llm.EFFORTS)))
    return matches[0] + (":" + effort if effort else "")


def show(catalog, roles):
    print("Kto gra:")
    for role in llm.ALL_ROLES:
        if role not in roles:
            if role in llm.OPTIONAL_ROLES:
                print("  %-9s (brak - gdy gra utknie, nikt mocniejszy nie zostanie zapytany)" % LABELS[role])
                continue
        choice = roles.get(role, "?")
        name, effort = llm.split_choice(choice)
        settings = catalog.get(name, {})
        effort = effort or settings.get("reasoning_effort")
        note = "  <- pytany raz, gdy gra utknie" if role == "escalation" else ""
        print("  %-9s %s (%s%s)%s" % (LABELS[role], name, settings.get("model", "?"), ", myslenie: %s" % effort if effort else "", note))
    print("Modele do wyboru:")
    for name in sorted(catalog):
        settings = catalog[name]
        print("  %-10s %s%s" % (name, settings.get("model", "?"), "  - " + settings["note"] if settings.get("note") else ""))
    print("Zmiana: switch-model.sh strateg <model>   |   switch-model.sh postac <model>[:none|low|high|max]   |   switch-model.sh eskalacja <model>   |   switch-model.sh zamien")


def main(argv):
    config_path = os.path.join(HERE, "config.json")
    roles_path = os.path.join(HERE, "roles.json")
    if "--config" in argv:
        index = argv.index("--config")
        config_path = argv[index + 1]
        argv = argv[:index] + argv[index + 2:]

    catalog, roles = catalog_of(config_path)
    if not catalog:
        print("Brak sekcji \"models\" w %s" % config_path)
        return 1
    roles.update((role, choice) for role, choice in read_json(roles_path, {}).items() if role in llm.ALL_ROLES)

    if not argv:
        show(catalog, roles)
        return 0

    changes = {}
    try:
        if argv[0] in ("zamien", "zamień", "swap"):
            changes = {"strategist": roles["pilot"], "pilot": roles["strategist"]}
        else:
            words = []
            for word in argv:
                words += word.split("=", 1) if "=" in word else [word]
            if len(words) % 2:
                raise ValueError("podaj pary: rola model (np. strateg deepseek)")
            for role_word, wanted in zip(words[::2], words[1::2]):
                role = ROLE_NAMES.get(role_word.lower())
                if role is None:
                    raise ValueError("nieznana rola %r; uzyj: strateg, postac albo eskalacja" % role_word)
                changes[role] = resolve(catalog, wanted)
    except (ValueError, KeyError) as exc:
        print("Blad: %s" % exc)
        return 1

    roles = write_roles(roles_path, changes)
    full = dict(catalog_of(config_path)[1])
    full.update(roles)
    show(catalog, full)
    print("Zapisane. Trwajaca rozgrywka przelaczy sie przed nastepnym pytaniem do modelu.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
