"""A key goes to the address it was given for and nowhere else. urllib repeats a request's headers at the address a
redirect names, on any host (Lib/urllib/request.py, HTTPRedirectHandler.redirect_request), except those added with
`add_unredirected_header` (docs.python.org/3/library/urllib.request.html). RFC 9110 section 15.4 asks a client to
consider dropping Authorization when the target changes."""
import http.server
import json
import pathlib
import re
import sys
import threading

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "locallm"))
sys.path.insert(0, str(ROOT / "t"))


def _serve(answer):
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            self.do_GET()

        def do_GET(self):
            seen.append(self.headers.get("Authorization"))
            answer(self)

        def log_message(self, *args):
            pass
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, seen


def test_a_writers_key_is_not_carried_to_the_address_a_redirect_names():
    import dawnr_teach
    import python_beside

    def reply(handler):
        body = json.dumps({"ok": 1}).encode()
        handler.send_response(200)
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        handler.wfile.write(body)
    other, at_other = _serve(reply)

    def move(handler):
        handler.send_response(302)
        handler.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/elsewhere")
        handler.send_header("Content-Length", "0")
        handler.end_headers()
    named, at_named = _serve(move)
    url = f"http://127.0.0.1:{named.server_address[1]}/v1/chat/completions"
    try:
        assert python_beside._post(url, {}, 10, "canary") == {"ok": 1}
        assert dawnr_teach.hosted("canary")(url, {}, 10) == {"ok": 1}
    finally:
        for server in (named, other):
            server.shutdown()
            server.server_close()
    assert at_named == ["Bearer canary"] * 2 and at_other == [None] * 2


def test_no_request_is_built_with_the_key_among_its_ordinary_headers():
    found = [str(p.relative_to(ROOT)) for folder in ("t", "locallm", "tup") for p in sorted((ROOT / folder).rglob("*.py"))
             if not p.name.startswith("test_") and "runs" not in p.parts and re.search(r"""["']Authorization["']\s*:""", p.read_text(encoding="utf-8"))]
    assert found in ([], [str(pathlib.Path("t", "spec_experiment.py"))]), found          # the engine's own file comes with its next sync
