"""Ways the grading path gave an answer more than it earned (issue 67). Each test failed before its fix.
No prover and no sandbox run here: a prover's cell and the second program are handed in."""
import json
import random
import types
from unittest.mock import patch

import pytest

import rl_reward
import spec_check
import spec_gate
import spec_scorecard
import surface
import verify_probes
from test_rl_reward import ADD_ONE, ENTRY

SQUARE = {"fn": "sq", "rec": {"code": "def sq(x):\n    return x * x\n"},
          "points": [{"args": [("int", x)], "expected": ("int", x * x)} for x in (2, 10, 56)]}


def reply(ensures: str, body: str, fn: str = "sq") -> str:
    return (f"```t\nt 1\ntask mbpp_1__{fn}(x: int) returns (r: int)\n  requires x >= 0\n{ensures}\n"
            f"{{\n  {body}\n}}\n```")


def signals(text: str, entry: dict) -> dict:
    return rl_reward.local_signals(1, text, entry)


# ------------------------------------------------------------- the strength of a specification --

# True of every positive answer. On a wrong one the interpreter follows the recursion and runs out of steps. Dafny 4
# reads `verified / refuted` for this contract over `r := x + 1`, so nothing after this check would have stopped it.
ACCEPTS_ANY_POSITIVE = ("  ensures r == x + 1 or (r > 0 and slow(100000) >= 0)\n"
                        "spec fun slow(n: int): int\n  decreases n\n= if n <= 0 then 0 else slow(n - 1)")


def test_wrong_answers_the_check_could_not_judge_are_not_counted_as_rejected():
    s = signals(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc"), ENTRY)
    assert s["spec"]["mutants_unjudged"] > s["spec"]["mutants_rejected"]
    assert not spec_check.pins_down(s["spec"])
    assert spec_check.admission(s["spec"]) == "spec-no-wrong-answer-judged"
    # until reward version 11 this read `proved-weak`, 0.75; without the recursion a constant one satisfies it, 0.50
    assert rl_reward.tier(s, rl_reward.CLEAN) == "tests"
    judged = signals(reply("  ensures r == x + 1 or r > 0", "r := x + 1;", "inc"), ENTRY)
    assert rl_reward.tier(judged, rl_reward.CLEAN) == "tests"


def test_the_larger_measurement_keeps_its_count_of_unjudged_wrong_answers():
    task = surface.parse(rl_reward.se.find_block(reply(ACCEPTS_ANY_POSITIVE, "r := x + 1;", "inc")))
    larger = spec_check.larger_inputs(task, ENTRY, 1, 20)
    assert larger["mutants_unjudged"] > 0 and larger["cross_unjudged"] > 0
    assert spec_check.larger_assessment(larger)[0] is not True


def test_a_few_unjudged_wrong_answers_do_not_undo_a_measured_rejection():
    counts = {"completeness": 1.0, "mutants_rejected": 90, "mutants_accepted": 0}
    assert spec_check.complete(dict(counts, mutants_unjudged=10)) is True
    assert spec_check.complete(dict(counts, mutants_unjudged=100)) is None


# --------------------------------------------------------------------------------- the reward --

def test_a_program_wrong_between_the_examples_fails_the_drawn_tests():
    # the draws were shaped like the first example only (x = 2, so 0..4); the examples reach 56
    s = signals(reply("  ensures x <= 4 ==> r == x * x",
                      "if x <= 4 or x == 10 or x == 56 { r := x * x; } else { r := 0; }"), SQUARE)
    assert s["tests"] == "pass"
    assert s["drawn"]["status"] == "fail"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "typed"


def test_a_program_with_no_value_on_a_drawn_input_fails_the_drawn_tests():
    s = signals(reply("  ensures r == x + 1",
                      "if x == 1 { r := 2; } else { if x == 5 { r := 6; } else { r := x / 0; } }", "inc"), ENTRY)
    assert s["tests"] == "pass"
    assert (s["drawn"]["status"], s["drawn"]["witness"]["verdict"]) == ("fail", "undefined")
    assert rl_reward.tier(s) == "typed"


def test_a_requires_with_no_value_is_not_held_against_the_program():
    text = reply("  requires 10 / x > 0\n  ensures r == x + 1", "r := x + 1;", "inc")
    s = signals(text, ENTRY)
    assert s["drawn"]["status"] == "pass" and s["drawn"]["other"] > 0


def test_a_specification_false_at_a_larger_answer_is_a_counterexample():
    first = dict(SQUARE, points=SQUARE["points"][:1])
    s = signals(reply("  ensures x <= 4 ==> r == x * x\n  ensures x > 4 ==> r == 0",
                      "if x <= 4 { r := x * x; } else { r := 0; }"), first)
    assert s["spec"]["status"] == "agrees" and s["spec"]["larger"]["status"] == "disagrees"
    assert rl_reward.tier(s, rl_reward.CLEAN) == "tests"
    assert not rl_reward.needs_proof(s)


def test_an_answer_the_prover_never_graded_is_asked_again(tmp_path):
    path, asked = tmp_path / "rewards.jsonl", []

    def prover(cell):
        def prove(tasks, **_kw):
            asked.append(cell)
            return {name: cell for name in tasks}
        return prove
    score = lambda cell: rl_reward.score_many([(1, ADD_ONE)], {1: ENTRY}, rl_reward.RewardCache(path),
                                              prove_fn=prover(cell))[0]["tier"]
    assert score("missing") == "tests"
    assert score(rl_reward.CLEAN) == "proved"
    assert score("refuted / refuted") == "proved"             # a real cell is still asked for once
    assert asked == ["missing", rl_reward.CLEAN]


def test_a_prover_run_that_wrote_no_table_is_an_error_and_not_a_grade():
    crashed = types.SimpleNamespace(returncode=1, stdout="", stderr="Traceback: no such module")
    with patch.object(rl_reward.subprocess, "run", return_value=crashed), pytest.raises(RuntimeError, match="no table"):
        rl_reward.prove({"t": {"name": "t"}}, host="local")


# ----------------------------------------------------------------------------------- the gate --

CUBE = {"fn": "cube", "rec": {"test_list": ["assert cube(3) == 27"]},
        "points": [{"args": [("int", x)], "expected": ("int", x ** 3)} for x in (3, 2, 5)]}
CUBE_TABLE = surface.parse("t 1\ntask cube(x: int) returns (r: int)\n  requires x >= 0\n"
                           + "".join(f"  ensures x == {i} ==> r == {i ** 3}\n" for i in range(11))
                           + "{\n  r := x * x * x;\n}\n")
CUBE_FULL = surface.parse("t 1\ntask cube(x: int) returns (r: int)\n  requires x >= 0\n  ensures r == x * x * x\n"
                          "{\n  r := x * x * x;\n}\n")


class Second:
    """The model's own second program, called here and not in the sandbox (spec_gate.judge's `subject`)."""
    language = "Python"

    class LoadError(Exception):
        pass

    def __init__(self, fn):
        self.fn = fn

    def run_examples(self, _asserts):
        return {"all_pass": True}

    def session(self, _entry):
        import contextlib
        return contextlib.nullcontext(), self.fn


def test_a_table_specification_beside_a_table_program_does_not_pass_the_gate():
    # the table raises on every input above 10, the requires admits them all, and nothing counted them
    table = {i: i ** 3 for i in range(11)}
    v = spec_gate.judge(CUBE_TABLE, CUBE, "", subject=Second(lambda x: table[x]))
    assert not v["passes"]
    assert v["why"] == "the Python refuses most of the inputs the requires admits"
    # the saved record says it to every reader that asks for admission again
    saved = json.loads(json.dumps(spec_gate.export_result(v)))
    assert spec_check.admission(saved["agreement"]) == "spec-oracle-refuses-domain"


def test_a_program_that_refuses_a_few_admitted_inputs_still_passes_the_gate():
    def cube(x):
        if x == 7:
            raise ValueError
        return x ** 3
    v = spec_gate.judge(CUBE_FULL, CUBE, "", subject=Second(cube))
    assert v["passes"], v["why"]


def only_a_few(x):
    """The cube at three small inputs and a wrong value above 10; it refuses the rest, most of what is drawn."""
    if x in (2, 3, 5):
        return x ** 3
    if x > 10:
        return 0
    raise ValueError


def test_an_input_that_contradicts_the_specification_is_named_before_the_refused_inputs():
    v = spec_gate.judge(CUBE_FULL, CUBE, "", subject=Second(only_a_few))
    assert not v["passes"] and v["agreement"]["oracle_refuses_domain"]
    assert v["why"] == "the specification is false at the Python's answer on an input larger than the examples"
    assert v["larger"]["args"][0] > 10 and v["larger"]["reference_said"] == 0


def test_another_solution_that_contradicts_the_specification_is_named_before_the_refused_inputs():
    programs = {"first": {i: i ** 3 for i in range(11)}.__getitem__, "second": lambda x: x ** 3 if x < 6 else 0}
    judge = spec_gate.judge
    with patch.object(spec_gate, "judge", lambda task, entry, code, *a: judge(task, entry, code, *a, subject=Second(programs[code]))):
        alone = spec_gate.judge_all(CUBE_TABLE, CUBE, "first", [])
        beside = spec_gate.judge_all(CUBE_TABLE, CUBE, "first", ["second"])
    assert not alone["passes"] and alone["why"] == "the Python refuses most of the inputs the requires admits"
    assert not beside["passes"] and beside["ambiguous"]["args"][0] >= 6


def test_verify_does_not_refuse_a_specification_for_the_inputs_the_persons_function_refuses():
    # there the function is the ground truth, and the program is compared with it afterwards
    table = {i: i ** 3 for i in range(11)}
    v = verify_probes.measure(CUBE_FULL, CUBE, "", subject=Second(lambda x: table[x]))
    assert v["passes"], v["why"]
    assert v["larger"]["oracle_refused_admitted"] > v["larger"]["draws"]       # still counted in the record


# ------------------------------------------------------------------------- the saved verdicts --

FOUND = {"status": "disagrees", "task_sha256": "x", "reference_tests": "pass", "reference_input": "r", "args": [3]}


def test_a_counterexample_outlives_a_run_that_could_not_check_the_task():
    between = spec_check.keep_witnesses({"a": FOUND}, {"a": {"status": "problem not in pool", "task_sha256": "x"}})
    after = spec_check.keep_witnesses(between, {"a": dict(FOUND, status="agrees")})
    assert after["a"]["status"] == "disagrees"


def test_a_counterexample_is_dropped_when_the_task_or_the_reference_changed():
    for changed in ({"task_sha256": "y"}, {"reference_input": "other"}):
        new = {"status": "reference does not run", "task_sha256": "x", "reference_input": "r", **changed}
        assert spec_check.keep_witnesses({"a": FOUND}, {"a": new})["a"] == new


def answer_set(root, task, tests=None, cell="verified / refuted"):
    """One answer on disk as extract, tests and run_par leave it; returns its folder."""
    d = root / "out" / "spec-experiment" / "arm"
    (d / "tasks").mkdir(parents=True)
    name = task["name"]
    (d / "tasks" / f"{name}.json").write_text(json.dumps(task))
    (d / "extract.json").write_text("{}")
    (d / "tests.json").write_text(json.dumps({"1": {"name": name, "overall": "pass"}} if tests is None else tests))
    kernels = spec_check.KERNELS
    (d / "kernels.md").write_text("| task | " + " | ".join(kernels) + " |\n| " + name + " | "
                                  + " | ".join([cell] + ["verified / refuted"] * 6) + " |\n")
    return d


INC = surface.parse(rl_reward.se.find_block(ADD_ONE))


def run_main(root, pool, *argv):
    with patch.object(spec_check, "HERE", root), patch.object(spec_check.se, "pool", return_value=pool), \
            patch("sys.argv", ["spec_check.py", "--n", "20", "--out", str(root / "r.md"), *argv, "arm"]):
        assert spec_check.main() == 0
    return json.loads((root / "out" / "spec-disagree.json").read_text())


def test_a_proof_the_prover_did_not_repeat_is_not_clean(tmp_path):
    answer_set(tmp_path, INC, cell="verified / refuted (FLAKED)")
    assert run_main(tmp_path, {1: ENTRY})["results"] == {}
    score = spec_scorecard.score("arm", {1: ENTRY}, 20, tmp_path / "out" / "spec-experiment")
    assert score["populations"] == {}


def test_a_counterexample_json_cannot_carry_is_not_forgotten(tmp_path):
    # a map's int keys come back from JSON as text, so the input that showed the disagreement cannot be replayed
    task = surface.parse("t 1\ntask mbpp_1__f(m: map<int, int>) returns (r: int)\n  ensures r == card(m)\n"
                         "{\n  r := card(m);\n}\n")
    typed = rl_reward.typed_values
    entry = {"fn": "f", "rec": {"code": "def f(m):\n    return len(m) + 1\n"},
             "points": typed.settle([{"args": [(typed.PENDING, {1: 2})], "expected": ("int", 2),
                                      "raw": {"args": [{1: 2}], "expected": 2}}])}
    assert typed.is_typed(entry["points"][0]["args"][0][0])
    answer_set(tmp_path, task)
    assert run_main(tmp_path, {1: entry})["results"]["arm/mbpp_1__f"]["status"] == "disagrees"
    fixed = {**entry, "rec": {"code": "def f(m):\n    return len(m)\n"},
             "points": [dict(entry["points"][0], expected=("int", 1))]}
    again = run_main(tmp_path, {1: fixed})["results"]["arm/mbpp_1__f"]
    assert again["status"] != "agrees", again


def test_an_answer_with_no_test_result_is_not_called_wrong(tmp_path):
    answer_set(tmp_path, INC, tests={})
    score = spec_scorecard.score("arm", {1: ENTRY}, 20, tmp_path / "out" / "spec-experiment")
    assert score["populations"] == {} and score["not_scored"] == {"no test result": 1}


# --------------------------------------------------------------------------------- not fixed --

@pytest.mark.xfail(strict=True, reason="a right specification is refused; dropping the floor would admit a requires "
                                       "that closes off size in a form caps_size does not read (x * x <= 100)")
def test_a_right_precondition_longer_inputs_seldom_meet_is_not_refused():
    task = surface.parse("t 1\ntask f(s: seq) returns (r: int)\n"
                         "  requires forall i in [0, len(s)) . s[i] >= 48 and s[i] <= 57\n  ensures r == len(s)\n"
                         "{\n  r := len(s);\n}\n")
    entry = {"fn": "f", "rec": {"code": "def f(s):\n    return len(s)\n", "test_list": ["assert f('5678') == 4"]},
             "points": [{"args": [("seq", [ord(c) for c in s])], "expected": ("int", len(s))} for s in ("5678",)]}
    result = spec_check.comparison(task, entry, 100, random.Random(1))
    assert spec_check.admission(result) is None, "the case needs a specification the ordinary draws admit"
    result["larger"] = spec_check.larger_inputs(task, entry, 1)
    assert spec_check.admission(result) is None
