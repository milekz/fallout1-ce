#!/usr/bin/env python3
"""Shows and changes which model plays which role - also while a game is running.

    switch.py                         who plays what, and the models to choose from
    switch.py strategist deepseek     the strategist becomes DeepSeek
    switch.py pilot kimi:high         the pilot becomes Kimi with reasoning effort "high"
    switch.py strategist=glm pilot=deepseek
    switch.py swap                    the two swap places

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
        raise ValueError("unknown model %r; to choose from: %s" % (name, ", ".join(sorted(catalog))))
    if effort and effort not in llm.EFFORTS:
        raise ValueError("unknown reasoning effort %r; to choose from: %s" % (effort, ", ".join(llm.EFFORTS)))
    return matches[0] + (":" + effort if effort else "")


def show(catalog, roles):
    print("Who plays:")
    for role in llm.ALL_ROLES:
        if role not in roles:
            if role in llm.OPTIONAL_ROLES:
                print("  %-10s (none - when the game is stuck, no stronger model is asked)" % role)
                continue
        choice = roles.get(role, "?")
        name, effort = llm.split_choice(choice)
        settings = catalog.get(name, {})
        effort = effort or settings.get("reasoning_effort")
        note = "  <- asked once when the game is stuck" if role == "escalation" else ""
        print("  %-10s %s (%s%s)%s" % (role, name, settings.get("model", "?"), ", effort: %s" % effort if effort else "", note))
    print("Models to choose from:")
    for name in sorted(catalog):
        settings = catalog[name]
        print("  %-10s %s%s" % (name, settings.get("model", "?"), "  - " + settings["note"] if settings.get("note") else ""))
    print("Change: switch-model.sh strategist <model>   |   switch-model.sh pilot <model>[:none|low|high|max]   |   switch-model.sh escalation <model>   |   switch-model.sh swap")


def main(argv):
    config_path = os.path.join(HERE, "config.json")
    roles_path = os.path.join(HERE, "roles.json")
    if "--config" in argv:
        index = argv.index("--config")
        config_path = argv[index + 1]
        argv = argv[:index] + argv[index + 2:]

    catalog, roles = catalog_of(config_path)
    if not catalog:
        print("No \"models\" section in %s" % config_path)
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
                raise ValueError("give pairs: role model (e.g. strategist deepseek)")
            for role_word, wanted in zip(words[::2], words[1::2]):
                role = ROLE_NAMES.get(role_word.lower())
                if role is None:
                    raise ValueError("unknown role %r; use: strategist, pilot or escalation" % role_word)
                changes[role] = resolve(catalog, wanted)
    except (ValueError, KeyError) as exc:
        print("Error: %s" % exc)
        return 1

    roles = write_roles(roles_path, changes)
    full = dict(catalog_of(config_path)[1])
    full.update(roles)
    show(catalog, full)
    print("Saved. A running game switches before its next question to a model.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
