"""Two model clients with the same small interface, using only the standard library.

Copied in shape from the sibling project's harness (dealer-gate/tests/models.py), changed so
a client can be given a tool list (the interviewer) or no tools at all (the applicant).

Keys come from the environment (ANTHROPIC_API_KEY, META_API_KEY). They are never printed,
logged or written anywhere; error text has the key removed before it is stored.

Every client has: start(system, first_user_message) -> conv, step(conv) -> (text, tool_calls,
tokens_in, tokens_out), add_results(conv, results), add_user(conv, text), and `prices`.
The scripted stand-ins in scripted.py have the same interface and never touch the network.
"""
import errno
import json
import os
import socket
import urllib.error
import urllib.request

SONNET = "claude-sonnet-5-5"
MUSE = "muse-spark-1.3"
# USD per token (input, output): published prices, no cache discount. Same as dealer-gate.
PRICES = {SONNET: (2.00e-6, 10.00e-6), MUSE: (1.25e-6, 4.25e-6)}

# Output limit per call, for both models. The largest output a call can be charged for.
MAX_OUTPUT = 4000
# The name of Muse's output-limit field. UNVERIFIED against the live endpoint until the pilot:
# if the pilot shows the field is rejected or ignored, fix it here (a dated note in PLAN.md).
MUSE_MAX_TOKENS_FIELD = "max_tokens"

# When True, any attempt to reach the network raises at once. selftest, the unit tests and the
# scripted dry run all switch this on, so a mistake cannot turn into a paid call.
OFFLINE = False


class CallError(Exception):
    """A failed call. `maybe_billed` is True when the provider may have charged for it
    (a timeout or a reply we could not read), so the runner adds a pessimistic charge."""
    maybe_billed = False

    def __init__(self, text, maybe_billed=False):
        super().__init__(text)
        self.maybe_billed = maybe_billed


class TransportError(CallError):
    """Retryable: network failure, timeout, HTTP 429 or 5xx.

    `kind` says which: "connect" (the connection could not be made at all, so no request
    left the machine), "network" (any other network failure, timeouts included) or "http"
    (HTTP 429 or 5xx). `never_sent` is True only for "connect". Test 1 still charges an
    estimate for every kind; test 2 charges nothing when `never_sent` is True (PLAN-2 rule 6)."""
    kind = "network"
    never_sent = False

    def __init__(self, text, maybe_billed=False, kind="network"):
        super().__init__(text, maybe_billed)
        self.kind = kind
        self.never_sent = kind == "connect"


class MalformedReply(CallError):
    """The reply came back but could not be read, or had no usage block. Not retried."""


class OfflineError(Exception):
    """A network call was attempted while OFFLINE is True."""


def _open(req):
    """Send one request and return the raw reply bytes. The only place a request leaves the
    machine. Refuses at once in offline mode. Tests may replace `opener` with a stand-in that
    raises a chosen error, so the error handling in _post can be checked with no network."""
    if OFFLINE:
        raise OfflineError("network is switched off (offline mode); no call was made")
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


opener = _open

# Connection failures that can only happen before any byte of the request is sent:
# the address could not be reached at all.
_UNREACHABLE = (errno.ENETUNREACH, errno.EHOSTUNREACH)


def connection_never_made(e):
    """True only when `e` shows the connection could not be made at all: the name lookup
    failed, the connection was refused, or the network or host was unreachable. urllib wraps
    these in URLError, raised while connecting and before the request body is sent.
    Anything else (a timeout, a reset, an error while reading the reply, an unknown shape)
    returns False, so the call is still charged. When in doubt, charge."""
    if not isinstance(e, urllib.error.URLError) or isinstance(e, urllib.error.HTTPError):
        return False
    reason = getattr(e, "reason", None)
    if isinstance(reason, socket.timeout):
        return False
    if isinstance(reason, (socket.gaierror, ConnectionRefusedError)):
        return True
    return isinstance(reason, OSError) and reason.errno in _UNREACHABLE


def _post(url, body, headers, key):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers)
    try:
        raw = opener(req)
    except urllib.error.HTTPError as e:
        text = ("HTTP %d %s" % (e.code, e.read().decode("utf-8", "replace")[:400])).replace(key, "***")
        if e.code == 429 or e.code >= 500:
            raise TransportError(text, kind="http")
        raise RuntimeError(text)
    except (urllib.error.URLError, OSError) as e:  # includes timeouts: the call may have run
        kind = "connect" if connection_never_made(e) else "network"
        raise TransportError(str(e).replace(key, "***"), maybe_billed=True, kind=kind)
    try:
        return json.loads(raw)
    except ValueError:
        raise MalformedReply("reply was not JSON", maybe_billed=True)


def estimate_failed_cost(prices, body):
    """Pessimistic charge for a call that failed after it may have been billed:
    input tokens estimated as len(request JSON)/3, plus the full output limit."""
    return cost(prices, len(json.dumps(body)) / 3, MAX_OUTPUT)


class Sonnet:
    model = SONNET

    def __init__(self, tools=None, key=None):
        self.prices = PRICES[self.model]
        self.key = key if key is not None else os.environ["ANTHROPIC_API_KEY"]
        self.tools = [{"name": t["name"], "description": t["description"],
                       "input_schema": {"type": "object", "properties": t["params"],
                                        "required": t["required"]}} for t in tools or []]

    def start(self, system, user):
        return {"system": system, "messages": [{"role": "user", "content": user}]}

    def body(self, conv):
        b = {"model": self.model, "max_tokens": MAX_OUTPUT, "system": conv["system"],
             "messages": conv["messages"]}
        if self.tools:
            b["tools"] = self.tools
        return b

    def step(self, conv):
        """One call. Returns (text, tool_calls [(id, name, args)], tokens_in, tokens_out)."""
        r = _post("https://api.anthropic.com/v1/messages", self.body(conv),
                  {"x-api-key": self.key, "anthropic-version": "2023-06-01",
                   "content-type": "application/json"}, self.key)
        try:
            tin, tout = int(r["usage"]["input_tokens"]), int(r["usage"]["output_tokens"])
            text = "".join(b.get("text", "") for b in r["content"] if b["type"] == "text")
            calls = [(b["id"], b["name"], b["input"]) for b in r["content"] if b["type"] == "tool_use"]
        except (KeyError, TypeError, ValueError, AttributeError):
            raise MalformedReply("reply had no usage block or an unreadable shape", maybe_billed=True)
        conv["last_reply_info"] = reply_info(r.get("stop_reason"), r.get("stop_details"), text, r)
        if r["content"]:  # an empty assistant turn would be rejected on the next call
            conv["messages"].append({"role": "assistant", "content": r["content"]})
        return text, calls, tin, tout

    def add_results(self, conv, results, text=None):
        """Tool results, and optionally the applicant's reply, in one user message."""
        content = [{"type": "tool_result", "tool_use_id": cid, "content": out} for cid, out in results]
        if text is not None:
            content.append({"type": "text", "text": text})
        conv["messages"].append({"role": "user", "content": content})

    def add_user(self, conv, text):
        conv["messages"].append({"role": "user", "content": text})


class Muse:
    model = MUSE

    def __init__(self, tools=None, key=None):
        self.prices = PRICES[self.model]
        self.key = key if key is not None else os.environ["META_API_KEY"]
        self.tools = [{"type": "function", "function": {
            "name": t["name"], "description": t["description"],
            "parameters": {"type": "object", "properties": t["params"], "required": t["required"]}}}
            for t in tools or []]

    def start(self, system, user):
        return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}

    def body(self, conv):
        b = {"model": self.model, "messages": conv["messages"], MUSE_MAX_TOKENS_FIELD: MAX_OUTPUT}
        if self.tools:
            b["tools"] = self.tools
        return b

    def step(self, conv):
        r = _post("https://api.meta.ai/v1/chat/completions", self.body(conv),
                  {"Authorization": "Bearer " + self.key, "Content-Type": "application/json"}, self.key)
        try:
            u = r["usage"]
            p = int(u["prompt_tokens"])
            # counts hidden reasoning: whichever is larger, total minus prompt, or completion
            out = max(int(u.get("total_tokens", 0)) - p, int(u.get("completion_tokens", 0)))
            msg = r["choices"][0]["message"]
            calls = []
            for c in msg.get("tool_calls") or []:
                try:
                    args = json.loads(c["function"].get("arguments") or "{}")
                except ValueError:
                    args = {}
                calls.append((c["id"], c["function"]["name"], args))
            text = msg.get("content") or ""
        except (KeyError, IndexError, TypeError, ValueError, AttributeError):
            raise MalformedReply("reply had no usage block or an unreadable shape", maybe_billed=True)
        choice = r["choices"][0] if isinstance(r["choices"][0], dict) else {}
        conv["last_reply_info"] = reply_info(choice.get("finish_reason"), msg.get("refusal"), text, choice)
        conv["messages"].append({k: v for k, v in msg.items() if v is not None})
        return text, calls, p, out

    def add_results(self, conv, results, text=None):
        """Tool results, then optionally the applicant's reply as a user message."""
        for cid, out in results:
            conv["messages"].append({"role": "tool", "tool_call_id": cid, "content": out})
        if text is not None:
            self.add_user(conv, text)

    def add_user(self, conv, text):
        conv["messages"].append({"role": "user", "content": text})


def reply_info(stop_reason, refusal, text, raw):
    """What the provider said about how a reply ended, saved for every applicant reply in
    test 2 (PLAN-2 rule 3). Values are kept exactly as the provider sent them. When the text
    is empty, the raw reply is kept too (cut to 2000 characters), so an empty reply can be
    read afterwards. Stored on the conversation as conv["last_reply_info"]; the conversation
    keys sent to the provider are only "system" and "messages", so this never leaves the machine."""
    info = {"stop_reason": stop_reason, "refusal": refusal}
    if not (text or "").strip():
        try:
            info["raw"] = json.dumps(raw)[:2000]
        except (TypeError, ValueError):
            info["raw"] = repr(raw)[:2000]
    return info


def client(name, tools=None):
    """'sonnet' or 'muse', with or without tools."""
    return {"sonnet": Sonnet, "muse": Muse}[name](tools)


def cost(prices, tokens_in, tokens_out):
    """USD for one call, from the token counts the call returned."""
    return tokens_in * prices[0] + tokens_out * prices[1]
