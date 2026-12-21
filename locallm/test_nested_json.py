"""JSON nested past the parser's own recursion, from each peer that can send it. `json` raises RecursionError for it, not
a ValueError (https://docs.python.org/3/library/json.html; uncontrolled recursion is CWE-674,
https://cwe.mitre.org/data/definitions/674.html): it ended the MCP server, the thread that reads an MCP server's
answers, and a planner's turn."""
import io
import json
import sys

import pytest

from locallm import bedrock_proxy, calc, cite_docs, extract_docs, tool_check
from locallm.dawnr_agent.loop import Budget, LoopState, ModelPlanner
from locallm.dawnr_agent.plan import PlanError
from locallm.dawnr_harness import hooks, mcp_client, mcp_server, tools
from locallm.dawnr_memory import extract

DEEP = "[" * 200_000 + "]" * 200_000
OBJECT = '{"a":' * 200_000 + "1" + "}" * 200_000


def test_the_mcp_server_answers_the_next_message():
    first = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}})
    unhashable = json.dumps({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": ["t_check"]}})
    last = json.dumps({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
    out = io.BytesIO()
    mcp_server.Server().serve(io.BytesIO("\n".join([first, DEEP, unhashable, last, ""]).encode()), out)
    replies = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [r.get("id") for r in replies] == [1, None, 2, 3]
    assert replies[1]["error"]["code"] == mcp_server.PARSE_ERROR and replies[2]["error"]["code"] == mcp_server.INVALID_PARAMS
    assert replies[3]["result"]["tools"]


def test_the_mcp_client_still_hears_the_answer_after_it(tmp_path):
    server = tmp_path / "server.py"
    server.write_text("""import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" in m:
        print("[" * 200000 + "]" * 200000, flush=True)
        print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": {
            "protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "deep", "version": "1"},
            "tools": [{"name": "survived", "inputSchema": {"type": "object"}}]}}), flush=True)
""", encoding="utf-8")
    with mcp_client.StdioClient([sys.executable, str(server)], name="deep", probe_timeout=5) as c:
        assert [t["name"] for t in c.list_tools()] == ["survived"] and c.stray


def test_a_models_reply_is_unusable_and_not_a_crash():
    def post(_url, _body):
        return {"choices": [{"message": {"content": DEEP}}]}
    field = {"name": "due", "kind": "text", "description": "when it is due"}
    assert calc.ask("h", "q", 0, 0, post=post) == ""
    assert cite_docs.ask("h", "when?", [{"title": "a", "sentences": ["It is due on Friday."]}], post=post) is None
    assert extract_docs.ask("h", field, ["It is due on Friday."], post=post) == ""
    assert extract_docs.ask_value("h", field, ["It is due on Friday."], post=post) == ""
    assert tool_check.read_call({"function": {"name": "f", "arguments": OBJECT}}) == ("f", None)
    assert extract.proposals_from_json(OBJECT)[0] == []
    assert bedrock_proxy.usage_cost("any", DEEP.encode()) == {"usage_status": "missing_or_invalid"}
    with pytest.raises(tools.CallError):
        tools.parse_call("f " + OBJECT)
    with pytest.raises(PlanError):
        ModelPlanner(lambda _conversation: "plan " + OBJECT)(LoopState("task", "", Budget()))


def test_a_hook_that_prints_it_is_a_hook_that_printed_no_json(tmp_path):
    (tmp_path / "hook.py").write_text("print('{\"a\":' * 200000 + '1' + '}' * 200000)\n", encoding="utf-8")
    handler = {"type": "command", "command": sys.executable, "args": [str(tmp_path / "hook.py")]}
    made = hooks.Hooks({"hooks": {"PreToolUse": [{"hooks": [handler]}]}}, base_dir=tmp_path)
    assert [o.error.startswith("stdout is not JSON") for o in made.run("PreToolUse", {})] == [True]
