"""SAFE's test-based specification scores (arXiv:2410.15756, 3.2), on the problem's own tests."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mbpp_dfy                                                 # noqa: E402
import spec_experiment as se                                    # noqa: E402
import spec_quality                                             # noqa: E402
import surface                                                  # noqa: E402


def _entry(*asserts):
    pts = [mbpp_dfy.parse_assertion(a, strings=True, nested_strings=True) for a in asserts]
    return se.mark_characters({"rec": {"test_list": list(asserts)}, "points": pts, "fn": "f"})


ENTRY = _entry("assert f(3) == 9", "assert f(4) == 16", "assert f(0) == 0")


def _task(ensures, requires=""):
    return surface.parse(f"t 1\ntask f(n: int) returns (r: int)\n{requires}  ensures {ensures}\n{{\n}}\n")


def test_the_right_specification_holds_on_every_test_and_rejects_every_mutant():
    s = spec_quality.scores(_task("r == n * n"), ENTRY)
    assert s["correctness"] == 1.0 and s["completeness"] == 1.0 and s["tests"] == 3 and s["mutants"] > 0
    assert spec_quality.keeps(s)


def test_a_wrong_specification_fails_correctness():
    s = spec_quality.scores(_task("r == n + n"), ENTRY)            # true only at 0
    assert s["correctness"] < 0.8 and not spec_quality.keeps(s)


def test_a_vacuous_specification_fails_completeness():
    s = spec_quality.scores(_task("r >= 0"), ENTRY)
    assert s["correctness"] == 1.0 and s["completeness"] < 0.6 and not spec_quality.keeps(s)


def test_a_test_outside_the_requires_is_not_counted():
    s = spec_quality.scores(_task("r == n * n", "  requires n > 0\n"), ENTRY)
    assert s["tests"] == 2 and s["correctness"] == 1.0


def test_a_signature_the_tests_do_not_fit_is_unscorable_and_not_kept():
    task = surface.parse("t 1\ntask f(n: int, m: int) returns (r: int)\n  ensures r == n\n{\n}\n")
    s = spec_quality.scores(task, ENTRY)
    assert "unscorable" in s and not spec_quality.keeps(s)


def test_a_specification_no_test_reaches_is_unscorable():
    s = spec_quality.scores(_task("r == n * n", "  requires n > 100\n"), ENTRY)
    assert s == {"unscorable": "no test inside the requires"}


def _fib(step):
    return surface.parse("t 1\ngate recursion\ntask f(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == fibs(n)\n"
                         f"spec fun fibs(n: int): int\n  decreases n\n= if n <= 1 then 1 else {step}\n{{\n}}\n")


FIB_ENTRY = _entry("assert f(0) == 1", "assert f(4) == 5", "assert f(20) == 10946", "assert f(60) == 2504730781961")


def test_a_specification_that_repeats_its_calls_is_worked_out():
    s = spec_quality.scores(_fib("fibs(n - 1) + fibs(n - 2)"), FIB_ENTRY)
    assert s["correctness"] == 1.0 and s["completeness"] == 1.0 and spec_quality.keeps(s)
    assert spec_quality.witnesses(_fib("fibs(n - 1) + fibs(n - 2)"), FIB_ENTRY) == []


def test_one_that_never_ends_is_not_kept_and_the_model_is_not_told_it_is_undefined():
    endless = _fib("fibs(n + 1)")
    assert not spec_quality.keeps(spec_quality.scores(endless, FIB_ENTRY))
    (said,) = spec_quality.witnesses(endless, FIB_ENTRY)
    assert "could not be worked out" in said and "undefined" not in said and "false" not in said


def test_one_with_no_value_at_a_test_is_told_so():
    (said, *_rest) = spec_quality.witnesses(_task("r * (6 / n) == n * 6"), _entry("assert f(0) == 0", "assert f(3) == 9"))
    assert "`ensures r * (6 / n) == n * 6` is undefined on it" in said


def test_a_wrong_answer_the_check_ran_out_of_steps_on_is_no_rejection():
    """This contract is true of every answer: the second half always holds, and takes more steps than there are. Read
    as a rejection, running out made it look like a contract that refuses every wrong answer."""
    import random

    import answer
    import spec_check
    import surface
    task = surface.parse("t 1\ntask double(n: int) returns (r: int)\n"
                         "  ensures r == 2 * n or (forall i in [0, 100000) . i >= 0)\n{\n  r := 2 * n;\n}\n")
    entry = answer.entry_of("Twice n.", ["assert double(3) == 6", "assert double(5) == 10"])
    s = spec_quality.scores(task, entry)
    assert s["correctness"] == 1.0 and s["completeness"] is None and s["mutants"] == 0
    assert not spec_quality.keeps(s)
    found = spec_check.check_task(task, entry, 20, random.Random(1), oracle=lambda n: 2 * n)
    assert found["status"] == "agrees" and found["mutants_unjudged"] > 0
    assert not found.get("mutants_rejected") and "completeness" not in found
    assert spec_check.admission(found) is not None
