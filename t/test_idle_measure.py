"""A task-level `decreases` on a body that never calls itself: the line is dropped, not the program.

The measure is for a self-recursive body (SPEC.md), and the well-formed check refuses one that stands idle. Models write
it all the same, most often because the specification they were given carries it: 71 whole answers of three recorded
runs were refused for this line alone."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer                                                   # noqa: E402
import ask_again                                                # noqa: E402
import fuzz_lower                                               # noqa: E402
import proof_repair                                             # noqa: E402
import spec_first                                               # noqa: E402
import spec_given                                               # noqa: E402
import surface                                                  # noqa: E402

ENTRY = answer.entry_of("The sum 1 + ... + n.", ["assert adds_up(3) == 6", "assert adds_up(0) == 0", "assert adds_up(10) == 55"])
HEAD = "t 1\ngate loops\ntask adds_up(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == n * (n + 1) / 2\n"
LOOP = ("{\n  r := 0;\n  var i: int := 0;\n  while i < n\n    invariant 0 <= i and i <= n\n    invariant r == i * (i + 1) / 2\n"
        "    decreases n - i\n  {\n    i := i + 1;\n    r := r + i;\n  }\n}\n")
CALLS = "{\n  if n <= 0 {\n    r := 0;\n  } else {\n    var before: int := adds_up(n - 1);\n    r := before + n;\n  }\n}\n"
MEASURE = "  decreases n\n"


def reply(body, measure=MEASURE):
    return "```t\n" + HEAD + measure + body + "```"


SPEC = surface.parse(HEAD + MEASURE + "{\n}\n")


@pytest.mark.parametrize("gate", [lambda r: proof_repair.cheap(r, ENTRY, None)[0],
                                  lambda r: proof_repair.cheap(r, ENTRY, SPEC)[0],
                                  lambda r: (lambda text: surface.parse(text) if text else None)(spec_first.accept(r, SPEC, ENTRY)[0])],
                         ids=["a whole answer", "a repair", "a body for a specification"])
def test_a_loop_with_an_idle_measure_is_taken_without_it(gate):
    task = gate(reply(LOOP))
    assert task is not None and "decreases" not in task and not fuzz_lower.check_wf(task)
    assert task == surface.parse(HEAD + LOOP)                   # nothing else changed, the loop's own measure least of all


def test_a_body_that_calls_itself_keeps_its_measure():
    task, why = proof_repair.cheap(reply(CALLS).replace("gate loops", "gate recursion"), ENTRY, None)
    assert why == "ok" and surface.pexpr(task["decreases"]) == "n"


def test_a_body_that_calls_itself_without_one_is_still_refused():
    bare = reply(CALLS, measure="").replace("gate loops", "gate recursion")
    assert proof_repair.cheap(bare, ENTRY, None) == (None, "not well formed")


def test_a_call_to_a_spec_function_of_another_name_is_no_self_call():
    task = surface.parse(HEAD + MEASURE + "spec fun twice(i: int): int\n= i + i\n{\n  r := twice(n);\n}\n")
    assert "decreases" not in spec_given.without_idle_measure(task) and "decreases" in task


def test_the_model_is_told_the_rule_it_broke_and_not_the_idle_line():
    """Handed back with two complaints, it would mend the one that does not matter."""
    broken = reply(LOOP.replace("r := 0;", "r := missing;"))
    assert "missing" in ask_again.complaint(broken) and "decreases" not in ask_again.complaint(broken)
    assert "decreases" not in answer._detail(broken, ENTRY, "not well formed")
    said = spec_first.proof_witnesses(broken, SPEC, ENTRY, "not well formed")
    assert said and not any("decreases" in x for x in said)
    assert ask_again.complaint(reply(LOOP)) is None
