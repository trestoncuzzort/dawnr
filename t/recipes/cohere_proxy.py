#!/usr/bin/env python3
"""A chat-completions endpoint in front of Cohere's v2 Chat API, so the frozen route (t/recipes/v6_server_route.py)
can use a Cohere model as a teacher with no change to the route. Modelled on t/recipes/bedrock_proxy.py.

Used under the Cohere Labs Catalyst Grant, with Cohere's written permission (2026-10-24) to turn outputs that pass our
checks into training rows for dawnr (internal/COHERE-GRANT-UPDATES.md). Every call is priced from Cohere's billed
units and appended to the grant ledger (~/.config/cohere/ledger.jsonl, shared with ~/.local/bin/cohere); past the
ceiling the proxy answers every request with an empty "length" reply and calls nothing.

Mapping: messages pass through (string content); max_tokens -> max_tokens plus the thinking budget when thinking is
on; temperature -> temperature; top_p -> p (clamped to 0.01..0.99); seed -> seed. finish_reason COMPLETE or
STOP_SEQUENCE -> stop, MAX_TOKENS -> length; thinking blocks are dropped from the content. A call that fails after
every retry becomes an empty "length" reply: one bad call costs one candidate, never the chunk.
The opt-in JSON representation replaces the notation card and example syntax, then converts schema-checked,
statically valid contracts back to t for the same route. Raw provider replies and actual requests stay in the
private cache even when conversion refuses them. JSON calls with missing billed units stop further API calls.

    python3 t/recipes/cohere_proxy.py --port 8863 --model command-a-reasoning-08-2025 --think 2048 --log out/r61/cohere-proxy.jsonl
The key is COHERE_API_KEY when that is set, else the file ~/.config/cohere/api_key.
Sources: docs.cohere.com/reference/chat (v2 request and response fields, thinking.token_budget, billed_units);
t/recipes/bedrock_proxy.py (the reply fields the route checks, the failure policy).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API = "https://api.cohere.com/v2/chat"
LEDGER = os.path.expanduser("~/.config/cohere/ledger.jsonl")
KEY_FILE = "~/.config/cohere/api_key"
# USD per million billed tokens on this API route (in, out), not Model Vault charges.
# API evaluation of Reasoning and A+ is documented as free within rate limits on 2026-10-25:
# https://docs.cohere.com/docs/command-a-reasoning and https://docs.cohere.com/docs/command-a-plus
# Historical positive estimates remain in their original ledgers; they are not verified invoices.
PRICE = {"command-a-03-2025": (2.5, 10), "command-a-reasoning-08-2025": (0, 0), "command-a-plus-05-2026": (0, 0),
         "command-r-plus-08-2024": (2.5, 10), "command-r-08-2024": (0.15, 0.6), "command-r7b-12-2024": (0.0375, 0.15),
         "c4ai-aya-expanse-32b": (0.5, 1.5),
         # API evaluation is listed as free within rate limits on 2026-10-24; paid Model Vault is separate.
         # https://docs.cohere.com/docs/north-mini-code-1.0
         "north-mini-code-1-0": (0, 0)}


def codec_for(representation):
    if representation == "json":
        import cohere_task_json as codec
    elif representation == "json-v2":
        import cohere_task_json_v2 as codec
    else:
        raise ValueError("unknown JSON teacher representation")
    return codec


def to_cohere(body: dict, model: str, think: int, representation: str = "surface") -> dict:
    msgs = []
    for m in body.get("messages", []):
        text = m.get("content") if isinstance(m.get("content"), str) else "".join(
            c.get("text", "") for c in (m.get("content") or []) if isinstance(c, dict))
        if m.get("role") in ("system", "user", "assistant"):
            msgs.append({"role": m["role"], "content": text})
    max_new = int(body.get("max_tokens") or 1024)
    req = {"model": model, "messages": msgs, "stream": False}
    if representation in ("json", "json-v2"):
        codec = codec_for(representation)
        req["messages"] = codec.messages(msgs)
        req["response_format"] = {"type": "json_object", "schema": codec.schema()}
    elif representation != "surface":
        raise ValueError("unknown teacher representation")
    if think > 0:
        req["thinking"] = {"type": "enabled", "token_budget": think}
        req["max_tokens"] = max_new + think
    elif think < 0:
        req["thinking"] = {"type": "disabled"}
        req["max_tokens"] = max_new
    else:
        req["max_tokens"] = max_new
    if body.get("temperature") is not None:
        req["temperature"] = float(body["temperature"])
    if body.get("top_p") is not None:
        req["p"] = min(0.99, max(0.01, float(body["top_p"])))
    if body.get("seed") is not None:
        req["seed"] = int(body["seed"])
    return req


def from_cohere(result: dict, max_new: int, model: str) -> dict:
    blocks = (result.get("message") or {}).get("content") or []
    content = "".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
    fr = result.get("finish_reason")
    finish = "stop" if fr in ("COMPLETE", "STOP_SEQUENCE", "TOOL_CALL") else "length"
    tokens = (result.get("usage") or {}).get("tokens") or {}
    out_tokens = int(tokens.get("output_tokens", 0) or 0)
    return {"model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                                         "finish_reason": finish}],
            "usage": {"prompt_tokens": int(tokens.get("input_tokens", 0) or 0),
                      "completion_tokens": min(out_tokens, max_new),
                      "total_tokens": int(tokens.get("input_tokens", 0) or 0) + out_tokens},
            "stop_reason_raw": fr}


def structured_reply(result: dict, request: dict, max_new: int, model: str, representation="json") -> dict:
    """Keep the original wire evidence even when conversion refuses a paid answer."""
    codec = codec_for(representation)
    response = from_cohere(result, max_new, model)
    try:
        content, conversion = codec.reply(result)
    except Exception as error:  # malformed provider data is a refused candidate, retained privately
        content = ""
        conversion = {"status": "refused", "error_type": type(error).__name__, "reason": str(error)}
    response["choices"][0]["message"]["content"] = content
    response["cohere_source"] = {"representation": representation, "identity": codec.identity(),
                                 "request": request, "response": result, "conversion": conversion}
    return response


def call(key: str, req: dict, attempts: int = 7, timeout: int = 600) -> dict:
    data = json.dumps(req).encode()
    delay = 3.0
    for attempt in range(1, attempts + 1):
        r = urllib.request.Request(API, data=data, method="POST", headers={
            "Content-Type": "application/json", "Accept": "application/json"})
        r.add_unredirected_header("Authorization", "Bearer " + key)         # a redirect does not carry the key on
        try:
            with urllib.request.urlopen(r, timeout=timeout) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as e:
            msg = e.read().decode(errors="replace")[:300]
            if e.code not in (429, 500, 502, 503, 504) or attempt == attempts:
                raise RuntimeError(f"HTTP {e.code}: {msg}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == attempts:
                raise RuntimeError(f"network: {e}")
        time.sleep(delay)
        delay = min(delay * 2, 120)
    raise RuntimeError("unreachable")


class Handler(BaseHTTPRequestHandler):
    server_version = "dawnr-cohere-proxy/1"

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path.startswith("/health"):
            self._send(200, {"status": "ok", "model": self.server.model, "spent_usd": round(self.server.spent, 4),
                             "representation": self.server.representation})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self.path.endswith("/chat/completions"):
            return self._send(404, {"error": "not found"})
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        except Exception as e:                                  # noqa: BLE001
            return self._send(400, {"error": f"bad json: {e}"})
        max_new = int(body.get("max_tokens") or 1024)
        empty = {"model": self.server.model, "choices": [{"index": 0, "message": {"role": "assistant", "content": ""},
                                                          "finish_reason": "length"}],
                 "usage": {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}}
        if self.server.unaccounted_response:
            return self._send(200, {**empty, "error": "billing_unresolved"})
        if self.server.spent >= self.server.ceiling:
            self.server.log({"ok": False, "error": "ceiling", "spent_usd": round(self.server.spent, 4)})
            return self._send(200, {**empty, "error": "ceiling"})
        t0 = time.time()
        with self.server.gate:
            if self.server.unaccounted_response:
                return self._send(200, {**empty, "error": "billing_unresolved"})
            try:
                request = to_cohere(body, self.server.model, self.server.think, self.server.representation)
                result = call(self.server.key, request)
            except Exception as e:                              # noqa: BLE001
                self.server.log({"ok": False, "error": str(e)[:300], "seconds": round(time.time() - t0, 1)})
                return self._send(200, {**empty, "error": str(e)[:300]})
        billed = (result.get("usage") or {}).get("billed_units") or {}
        if self.server.representation in ("json", "json-v2") and any(
                type(billed.get(k)) is not int or billed[k] < 0 for k in ("input_tokens", "output_tokens")):
            with self.server.lock:
                self.server.unaccounted_response = True
            codec = codec_for(self.server.representation)
            self.server.log({"ok": False, "error": "billing_unresolved"})
            return self._send(200, {**empty, "error": "billing_unresolved", "cohere_source": {
                "representation": self.server.representation, "identity": codec.identity(), "request": request,
                "response": result, "conversion": {"status": "not_run", "reason": "billing_unresolved"}}})
        bi, bo = float(billed.get("input_tokens", 0) or 0), float(billed.get("output_tokens", 0) or 0)
        pi, po = PRICE.get(self.server.model, (5, 20))
        usd = bi * pi / 1e6 + bo * po / 1e6
        self.server.charge(usd, {"in": bi, "out": bo, "tag": self.server.tag})
        reply = (structured_reply(result, request, max_new, self.server.model, self.server.representation)
                 if self.server.representation in ("json", "json-v2") else from_cohere(result, max_new, self.server.model))
        self.server.log({"ok": True, "seconds": round(time.time() - t0, 1), "stop": reply["stop_reason_raw"],
                         "billed_in": bi, "billed_out": bo, "usd": round(usd, 6), **reply["usage"],
                         **({"conversion_status": reply["cohere_source"]["conversion"]["status"]}
                            if "cohere_source" in reply else {})})
        self._send(200, reply)

    def _send(self, code: int, payload: dict):
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def api_key() -> str:
    """Cohere's key: COHERE_API_KEY first (the name Cohere's own SDK also reads), so a machine can keep the key in
    this process's environment and out of every file; the key file only when the environment has none. A key with a
    space, a line break or a character outside plain ASCII inside it is refused here, by where it came from and
    never by its value: http.client refuses a header with a line break in it and its error quotes the whole value,
    which a failed call would then write to the log and send back."""
    key, source = os.environ.get("COHERE_API_KEY", "").strip(), "COHERE_API_KEY"
    if not key:
        key, source = open(os.path.expanduser(KEY_FILE)).read().strip(), KEY_FILE
    if not key.isascii() or not key.isprintable() or any(c.isspace() for c in key):
        raise SystemExit(f"cohere proxy: the key from {source} has a space, a line break or a character outside plain "
                         "ASCII inside it, so it was not used")
    return key


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, addr, model, think, concurrency, log_path, ceiling, tag, representation="surface"):
        key = api_key()                                         # before the port is taken: a refusal leaves nothing open
        super().__init__(addr, Handler)
        self.model, self.think, self.ceiling, self.tag = model, think, ceiling, tag
        self.representation = representation
        self.unaccounted_response = False
        self.key = key
        self.gate = threading.Semaphore(concurrency)
        self.lock = threading.Lock()
        self.log_path = log_path
        self.spent = 0.0
        self.calls = 0
        if os.path.exists(LEDGER):
            self.spent = sum(json.loads(l).get("usd", 0) for l in open(LEDGER) if l.strip())

    def charge(self, usd: float, meta: dict):
        with self.lock:
            # the folder may not exist yet on a new machine; it also holds the key file, so only its owner reads it
            os.makedirs(os.path.dirname(LEDGER), mode=0o700, exist_ok=True)
            with open(LEDGER, "a") as f:
                f.write(json.dumps({"t": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "kind": "chat-proxy",
                                    "model": self.model, "usd": round(usd, 6), **meta}) + "\n")
            self.calls += 1
            if self.calls % 25 == 0:        # other writers share the ledger: re-read it so the ceiling is the grant's
                self.spent = sum(json.loads(l).get("usd", 0) for l in open(LEDGER) if l.strip())
            else:
                self.spent += usd

    def log(self, record: dict):
        record["t"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        with self.lock, open(self.log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record) + "\n")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--port", type=int, default=8863)
    ap.add_argument("--model", default="command-a-reasoning-08-2025")
    ap.add_argument("--think", type=int, default=0, help="thinking budget in tokens; 0 = the model's default, -1 = off")
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--ceiling", type=float, default=float(os.environ.get("COHERE_CEILING_USD", "950")))
    ap.add_argument("--tag", default="teacher")
    ap.add_argument("--log", default="cohere-proxy.jsonl")
    ap.add_argument("--representation", choices=("surface", "json", "json-v2"), default="surface")
    a = ap.parse_args(argv)
    server = Server(("127.0.0.1", a.port), a.model, a.think, a.concurrency, a.log, a.ceiling, a.tag, a.representation)
    print(f"cohere proxy on 127.0.0.1:{a.port} -> {a.model} (think {a.think}), {a.concurrency} in flight, "
          f"ledger ${server.spent:.2f} of ${a.ceiling}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
