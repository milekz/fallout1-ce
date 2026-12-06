"""Model adapters: one calling convention for every provider.

Two wire formats are supported and both expose the same interface:
  - "openai":    POST {base_url}/chat/completions  (streamed)
  - "anthropic": POST {base_url}/messages

Tools are described once, in the OpenAI function format, and translated for
the Anthropic format. Every call is accounted against the model's budget.
"""

import json
import time
import urllib.error
import urllib.request


class BudgetExceeded(Exception):
    pass


class ModelError(Exception):
    pass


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
        self.model = cfg["model"]
        self.api = cfg.get("api", "openai")
        self.base_url = cfg.get("base_url", "https://inference.verda.com/v1").rstrip("/")
        self.api_key = api_key
        self.max_tokens = int(cfg.get("max_tokens", 8192))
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

    def chat(self, system, user, tools=None, force_tool=False, json_mode=False, images=None):
        """One request. `user` is text; `images` is a list of PNG bytes."""
        self.check_budget()
        started = time.time()
        last_error = None
        for attempt in range(5):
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
                time.sleep(min(60.0, float(retry_after) if retry_after and retry_after.isdigit() else 2.0 * (attempt + 1)))
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
                last_error = repr(exc)
                time.sleep(2.0 * (attempt + 1))
        raise ModelError("%s: giving up after retries: %s" % (self.model, last_error))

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
        with urllib.request.urlopen(request, timeout=300) as response:
            for raw in response:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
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
