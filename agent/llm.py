"""Model adapters: one calling convention for every provider.

Two wire formats are supported and both expose the same interface:
  - "openai":    POST {base_url}/chat/completions  (streamed)
  - "anthropic": POST {base_url}/messages

Tools are described once, in the OpenAI function format, and translated for
the Anthropic format. Every call is accounted against the model's budget.
"""

import http.client
import json
import os
import time
import urllib.error
import urllib.request


class BudgetExceeded(Exception):
    pass


class ModelError(Exception):
    pass


class ModelChanged(Exception):
    """Raised out of a wait when the program says the question should go to
    another model (the role was switched while this one could not be reached)."""


# How long a model call keeps trying when the network or the service is down:
# 0 means for as long as it takes. The game is frozen meanwhile, so waiting
# costs nothing but time. A model entry may set its own "patience_seconds".
PATIENCE_SECONDS = 0

# A streamed answer arrives in a steady flow (the longest silence measured
# with the models in use is under two seconds). Silence this long means the
# connection is dead; the call is then made again. "stall_seconds" per model.
STALL_SECONDS = 45

# Set by the program to hear about waiting: on_wait(model, error, seconds_so_far).
# Returning True ends the wait with ModelChanged.
on_wait = None


class Reply:
    def __init__(self):
        self.text = ""
        self.reasoning = ""
        self.tool_calls = []  # [{"name": str, "args": dict}]
        self.tokens_in = 0
        self.tokens_out = 0
        self.seconds = 0.0
        self.finish = None


class Model:
    def __init__(self, role, cfg, api_key):
        self.role = role
        self.cfg = dict(cfg)
        self.model = cfg["model"]
        self.api = cfg.get("api", "openai")
        self.base_url = cfg.get("base_url", "https://inference.verda.com/v1").rstrip("/")
        self.api_key = api_key
        self.max_tokens = int(cfg.get("max_tokens", 8192))
        self.stall_seconds = float(cfg.get("stall_seconds", STALL_SECONDS))
        self.reasoning_effort = cfg.get("reasoning_effort")
        self.price_in = float(cfg.get("usd_per_mtok_in", 0.0))
        self.price_out = float(cfg.get("usd_per_mtok_out", 0.0))
        self.budget_usd = cfg.get("budget_usd")
        self.budget_tokens = cfg.get("budget_tokens")
        # Some models refuse tool_choice "required"; they get "auto" plus a retry.
        self.forced_tools = bool(cfg.get("forced_tools", True))
        self.calls = 0
        self.tokens_in = 0
        self.tokens_out = 0
        self.seconds = 0.0

    # ----- accounting

    @property
    def cost_usd(self):
        return self.tokens_in / 1e6 * self.price_in + self.tokens_out / 1e6 * self.price_out

    def usage(self):
        return {"model": self.model, "calls": self.calls, "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out, "usd": round(self.cost_usd, 4), "seconds": round(self.seconds, 1)}

    def restore(self, usage):
        self.calls = usage.get("calls", 0)
        self.tokens_in = usage.get("tokens_in", 0)
        self.tokens_out = usage.get("tokens_out", 0)
        self.seconds = usage.get("seconds", 0.0)

    def check_budget(self):
        if self.budget_usd is not None and self.cost_usd >= float(self.budget_usd):
            raise BudgetExceeded("%s (%s): budget of $%.2f used up" % (self.role, self.model, float(self.budget_usd)))
        if self.budget_tokens is not None and self.tokens_in + self.tokens_out >= int(self.budget_tokens):
            raise BudgetExceeded("%s (%s): budget of %d tokens used up" % (self.role, self.model, int(self.budget_tokens)))

    # ----- public

    def chat(self, system, user, tools=None, force_tool=False, json_mode=False, images=None, patience=None):
        """One request. `user` is text; `images` is a list of PNG bytes.
        `patience`: give up after this many seconds of failed tries, for a
        question the game can do without (default: the model's own setting,
        which is to wait for as long as it takes)."""
        self.check_budget()
        started = time.time()
        last_error = None
        patience = float(patience if patience is not None else self.cfg.get("patience_seconds", PATIENCE_SECONDS))
        attempt = 0
        while True:
            attempt += 1
            try:
                if self.api == "anthropic":
                    reply = self._anthropic(system, user, tools, force_tool, images)
                else:
                    reply = self._openai(system, user, tools, force_tool, json_mode, images)
                reply.seconds = time.time() - started
                self.calls += 1
                self.tokens_in += reply.tokens_in
                self.tokens_out += reply.tokens_out
                self.seconds += reply.seconds
                return reply
            except urllib.error.HTTPError as exc:
                body = exc.read()[:400].decode("utf-8", "replace")
                last_error = "HTTP %d %s" % (exc.code, body)
                if exc.code == 400 and "tool_choice" in body and self.forced_tools:
                    self.forced_tools = False
                    continue
                if exc.code in (400, 401, 402, 403, 404):
                    raise ModelError("%s: %s" % (self.model, last_error))
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                pause = min(60.0, float(retry_after) if retry_after and retry_after.isdigit() else 2.0 * attempt)
            except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, OSError, ValueError) as exc:
                # No network, a dead or broken connection, an answer cut short.
                last_error = repr(exc)
                pause = min(30.0, 2.0 * attempt)
            # Rate limits, a busy service, no network: wait and try again.
            waited = time.time() - started
            if patience > 0 and waited + pause > patience:
                raise ModelError("%s: giving up after %.0f s of retries: %s" % (self.model, waited, last_error))
            if on_wait is not None and on_wait(self, last_error, waited):
                raise ModelChanged(self.model)
            time.sleep(pause)

    # ----- OpenAI chat completions (streamed, so long answers do not time out)

    def _openai(self, system, user, tools, force_tool, json_mode, images):
        content = user
        if images:
            import base64
            content = [{"type": "text", "text": user}]
            for image in images:
                content.append({"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(image).decode()}})

        body = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": content}],
            "max_tokens": self.max_tokens,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if self.reasoning_effort:
            body["reasoning_effort"] = self.reasoning_effort
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "required" if (force_tool and self.forced_tools) else "auto"
        if json_mode:
            body["response_format"] = {"type": "json_object"}

        request = urllib.request.Request(self.base_url + "/chat/completions", json.dumps(body).encode(),
                                         {"Authorization": "Bearer " + self.api_key, "Content-Type": "application/json",
                                          "Accept": "text/event-stream"})
        reply = Reply()
        calls = {}
        complete = False
        with urllib.request.urlopen(request, timeout=self.stall_seconds) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    complete = True
                    break
                chunk = json.loads(data)
                if chunk.get("error"):
                    raise ValueError("stream error: %s" % chunk["error"])
                usage = chunk.get("usage")
                if usage:
                    reply.tokens_in = usage.get("prompt_tokens", reply.tokens_in)
                    reply.tokens_out = usage.get("completion_tokens", reply.tokens_out)
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        reply.text += delta["content"]
                    if delta.get("reasoning_content"):
                        reply.reasoning += delta["reasoning_content"]
                    for call in delta.get("tool_calls") or []:
                        slot = calls.setdefault(call.get("index", 0), {"name": "", "args": ""})
                        function = call.get("function") or {}
                        if function.get("name"):
                            slot["name"] = function["name"]
                        if function.get("arguments"):
                            slot["args"] += function["arguments"]
                    if choice.get("finish_reason"):
                        reply.finish = choice["finish_reason"]

        # A stream that just stops is a lost connection, not an answer.
        if not complete and reply.finish is None:
            raise ConnectionError("the answer was cut off after %d characters" % (len(reply.text) + len(reply.reasoning)))

        for index in sorted(calls):
            slot = calls[index]
            try:
                args = json.loads(slot["args"]) if slot["args"].strip() else {}
            except ValueError:
                args = {"_raw": slot["args"]}
            reply.tool_calls.append({"name": slot["name"], "args": args if isinstance(args, dict) else {"_raw": args}})
        return reply

    # ----- Anthropic messages

    def _anthropic(self, system, user, tools, force_tool, images):
        content = [{"type": "text", "text": user}]
        if images:
            import base64
            for image in images:
                content.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": base64.b64encode(image).decode()}})

        body = {"model": self.model, "system": system, "max_tokens": self.max_tokens,
                "messages": [{"role": "user", "content": content}]}
        if tools:
            body["tools"] = [{"name": tool["function"]["name"], "description": tool["function"].get("description", ""),
                              "input_schema": tool["function"].get("parameters", {"type": "object", "properties": {}})} for tool in tools]
            body["tool_choice"] = {"type": "any" if force_tool else "auto"}

        request = urllib.request.Request(self.base_url + "/messages", json.dumps(body).encode(),
                                         {"x-api-key": self.api_key, "anthropic-version": "2023-06-01", "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=300) as response:
            data = json.load(response)

        reply = Reply()
        for block in data.get("content") or []:
            if block.get("type") == "text":
                reply.text += block.get("text", "")
            elif block.get("type") == "thinking":
                reply.reasoning += block.get("thinking", "")
            elif block.get("type") == "tool_use":
                reply.tool_calls.append({"name": block.get("name", ""), "args": block.get("input") or {}})
        usage = data.get("usage") or {}
        reply.tokens_in = usage.get("input_tokens", 0)
        reply.tokens_out = usage.get("output_tokens", 0)
        reply.finish = data.get("stop_reason")
        return reply


ROLES = ("strategist", "pilot")
# Roles a game can do without: "escalation" is the stronger model asked once
# when the two regular ones are stuck.
OPTIONAL_ROLES = ("escalation",)
ALL_ROLES = ROLES + OPTIONAL_ROLES
EFFORTS = ("none", "low", "medium", "high", "max")


def split_choice(choice):
    """'deepseek:low' -> ('deepseek', 'low'); 'glm' -> ('glm', None)."""
    name, _, effort = str(choice).partition(":")
    return name.strip(), (effort.strip().lower() or None)


class Pool:
    """Every model the game can be played with, and which of them plays which
    role right now. Both live in files that are read again whenever they
    change, so the models can be swapped while a game is running:

      config file   "models": {name: settings}, "roles": {role: name} (defaults)
      roles file    {role: name} or {role: "name:effort"} - the live choice
    """

    def __init__(self, config_path, roles_path, api_key):
        self.config_path = config_path
        self.roles_path = roles_path
        self.api_key = api_key
        self.catalog = {}
        self.roles = {}
        self.models = {}  # (role, name) -> Model
        self.saved = {}   # "role/name" -> counters carried over from an earlier run
        self._stamp = None
        problems = self.refresh()
        missing = [role for role in ROLES if role not in self.roles]
        if missing:
            raise ModelError("no model for %s: %s" % (", ".join(missing), "; ".join(problems) or "check \"models\" and \"roles\" in the config"))

    # ----- files

    @staticmethod
    def _mtime(path):
        try:
            return os.stat(path).st_mtime_ns
        except OSError:
            return None

    def _read(self):
        with open(self.config_path) as stream:
            cfg = json.load(stream)
        catalog = cfg.get("models")
        roles = dict(cfg.get("roles") or {})
        if not isinstance(catalog, dict) or not catalog:
            # Older configs: one section per role instead of a catalog.
            catalog = dict((role, cfg[role]) for role in ROLES if isinstance(cfg.get(role), dict))
            roles = dict((role, role) for role in catalog)
        if os.path.exists(self.roles_path):
            with open(self.roles_path) as stream:
                live = json.load(stream)
            roles.update((role, choice) for role, choice in live.items() if role in ALL_ROLES and choice)
        return catalog, roles

    def settings(self, catalog, choice):
        """Settings of a choice such as 'kimi' or 'kimi:high', or None."""
        name, effort = split_choice(choice)
        if name not in catalog or "model" not in catalog[name]:
            return None
        cfg = dict(catalog[name])
        if effort:
            cfg["reasoning_effort"] = None if effort == "none" else effort
        return cfg

    def refresh(self):
        """Reads the files again when they have changed. Returns what is
        different now, as lines of text (empty when nothing changed)."""
        stamp = (self._mtime(self.config_path), self._mtime(self.roles_path))
        if stamp == self._stamp:
            return []
        self._stamp = stamp
        try:
            catalog, roles = self._read()
        except (OSError, ValueError) as exc:
            return ["cannot read the model settings (%s); nothing changes" % exc]

        notes = []
        for role in ALL_ROLES:
            choice = roles.get(role)
            if choice is None and role in OPTIONAL_ROLES:
                continue
            if choice is None or self.settings(catalog, choice) is None:
                if role in self.roles:
                    notes.append("%s: unknown model %r, staying with %s (known: %s)" % (role, choice, self.roles[role], ", ".join(sorted(catalog))))
                    roles[role] = self.roles[role]
                else:
                    notes.append("%s: unknown model %r (known: %s)" % (role, choice, ", ".join(sorted(catalog))))
                    roles.pop(role, None)
        # The old catalog entry stays usable for a role that could not move.
        for role in ALL_ROLES:
            name = split_choice(roles.get(role, ""))[0]
            if name and name not in catalog and name in self.catalog:
                catalog[name] = self.catalog[name]

        before = dict(self.roles)
        self.catalog, self.roles = catalog, dict((role, roles[role]) for role in ALL_ROLES if role in roles)

        for role in ALL_ROLES:
            if role not in self.roles:
                continue
            old, new = before.get(role), self.roles[role]
            model = self.get(role)  # also picks up changed settings
            if old is not None and old != new:
                notes.append("%s: %s -> %s (%s)" % (role, old, new, model.model))
        return notes

    # ----- models

    def has(self, role):
        return role in self.roles

    def get(self, role):
        """The model that plays `role` now."""
        choice = self.roles[role]
        name = split_choice(choice)[0]
        cfg = self.settings(self.catalog, choice)
        model = self.models.get((role, name))
        if model is None or model.cfg != cfg:
            fresh = Model(role, cfg, self._key(cfg))
            fresh.restore(model.usage() if model is not None else self.saved.pop("%s/%s" % (role, name), {}))
            model = self.models[(role, name)] = fresh
        return model

    def _key(self, cfg):
        """A model may have a key of its own (a file or an environment variable)."""
        if cfg.get("api_key_env") and os.environ.get(cfg["api_key_env"]):
            return os.environ[cfg["api_key_env"]].strip()
        if cfg.get("api_key_file"):
            path = os.path.expanduser(cfg["api_key_file"])
            if os.path.exists(path):
                with open(path) as stream:
                    return stream.read().strip()
        return self.api_key

    def describe(self):
        """One line: who plays what."""
        parts = []
        for role in ALL_ROLES:
            if role not in self.roles:
                continue
            model = self.get(role)
            effort = ", effort %s" % model.reasoning_effort if model.reasoning_effort else ""
            parts.append("%s = %s (%s%s)" % (role, self.roles[role], model.model, effort))
        return " | ".join(parts)

    # ----- accounting

    def usage(self):
        """Counters of every model that has been used, keyed 'role/name'."""
        out = dict(self.saved)
        for (role, name), model in sorted(self.models.items()):
            if model.calls:
                out["%s/%s" % (role, name)] = model.usage()
        return out

    def restore(self, usage):
        """Counters from an earlier run (also in the older per-role layout)."""
        for key, counters in (usage or {}).items():
            if not isinstance(counters, dict):
                continue
            if "/" not in key:
                name = next((name for name, cfg in self.catalog.items() if cfg.get("model") == counters.get("model")), None)
                if name is None or key not in ROLES:
                    continue
                key = "%s/%s" % (key, name)
            role, name = key.split("/", 1)
            if (role, name) in self.models:
                self.models[(role, name)].restore(counters)
            else:
                self.saved[key] = counters


def extract_json(text):
    """Finds the first JSON object in a model answer."""
    if not text:
        return None
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for index in range(start, len(text)):
            ch = text[index]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(text[start:index + 1])
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None
