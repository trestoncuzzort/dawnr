"""One rule for what the interpreter could not judge in a contract (issue 67, fifth wave): a clause is true, false or not
judged; a contract is false if any clause is, else not judged if any is not, else true, in every order of its clauses; and
what was not judged never counts for the answer. No prover is called."""
import functools
import glob
import itertools
import json
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import certificate
import interp
import loop_filter
import prove
import py_sandbox
import rl_reward
import select_candidates
import spec_check
import spec_experiment as se
import spec_gate
import spec_quality
import surface
import to_python
import verify_py
from test_review_fresh3 import DEAR, INC, RUNS_OUT, SAYS_TEN, TEN, inc, tier
from test_review_grading import Second

HERE = Path(__file__).resolve().parent
NO_VALUE = "1 / 0 == 1"


def orders(clauses, most=24):
    """Every order of up to four clauses, and a sample past that."""
    if len(clauses) <= 4:
        return list(itertools.permutations(clauses))
    rnd = random.Random(len(clauses))
    return [tuple(reversed(clauses))] + [tuple(rnd.sample(clauses, len(clauses))) for _ in range(most - 1)]


def verdicts(task, env, most=24):
    funs = interp.funs_of(task, task["body"])
    return {(v, no_value) for v, _at, no_value in (spec_check.judge(list(o), env, funs) for o in orders(task["ensures"], most))}


# ------------------------------------------------------------------ the order of the clauses decides nothing --

@functools.lru_cache(maxsize=None)
def stored_contracts():
    """The recorded answers of two clauses or more, one of each contract, with their problem. Read once for all tests."""
    pool, seen, found = se.pool("v7"), set(), []
    for path in sorted(glob.glob(str(HERE / "runs" / "**" / "*.json"), recursive=True)):
        if Path(path).parent.name not in ("tasks", "grade-in"):
            continue
        task, tid = json.loads(Path(path).read_text(encoding="utf-8")), loop_filter.problem_id(Path(path).stem)
        key = json.dumps([tid, task.get("requires"), task.get("ensures")])
        if tid in pool and len(task.get("ensures", [])) > 1 and key not in seen:
            seen.add(key)
            found.append((task, pool[tid]))
    return found


@pytest.mark.parametrize("steps", [60_000, 300, 40])
def test_every_order_of_a_stored_contracts_clauses_says_the_same(monkeypatch, steps):
    # with few steps most contracts have a clause that runs out, which almost none does with the usual number
    monkeypatch.setattr(interp, "MAX_STEPS", steps)
    judged, said = 0, set()
    for task, entry in stored_contracts():
        env, refusal = se.bind_point(task, entry["points"][0])
        if refusal is not None:
            continue
        try:
            right = se.expected_value(task, entry["points"][0])
        except Exception:                                       # noqa: BLE001 (a test this answer's types do not fit)
            continue
        for result in [right, *spec_check.wrong_answers(right)[:1]]:
            got = verdicts(task, dict(env, **{task["returns"][0]["name"]: result}), 6)
            assert len(got) == 1, (task["name"], result, got)
            judged, said = judged + 1, said | {v for v, _ in got}
    assert judged > 800 and {True, False} <= said and (None in said or steps == 60_000), (judged, said)


CLAUSES = ["r == x + 1", f"r == x + 1 or {RUNS_OUT}", f"r == x + 1 or {NO_VALUE}", f"{DEAR} and r == x + 1", "r > x"]


@pytest.mark.parametrize("some", [c for n in (2, 3, 4) for c in itertools.combinations(CLAUSES, n)])
def test_every_order_of_clauses_that_run_out_have_no_value_or_are_dear_says_the_same(some):
    several, joined = surface.parse(inc(*some)), surface.parse(inc(" and ".join(f"({c})" for c in some)))
    for r in (2, 7):
        said = verdicts(several, {"x": 1, "r": r})
        assert len(said) == 1 and verdicts(joined, {"x": 1, "r": r}) == said     # one clause says what several do


REVIEWED = [(f"x <= 10 or {RUNS_OUT}", SAYS_TEN, TEN), (f"r == x + 1 or {RUNS_OUT}", f"{DEAR} and r == x + 1", "r := x + 1;"),
            (f"x <= 10 or {RUNS_OUT}", f"{DEAR} and {SAYS_TEN}", TEN), (f"x <= 10 or {NO_VALUE}", SAYS_TEN, TEN)]


@pytest.mark.parametrize("first, last, body", REVIEWED)
def test_the_whole_check_says_the_same_in_both_orders_and_in_one_clause(first, last, body):
    def said(*ensures):
        task = surface.parse(inc(*ensures, body=body))
        r = spec_check.comparison(task, INC, 8, random.Random(1))
        r["larger"] = spec_check.larger_inputs(task, INC, 1, 6)
        for part in (r, r["larger"]):
            part.pop("ensures", None)                           # the number of the clause found false
        return r
    assert said(first, last) == said(last, first) == said(f"({first}) and ({last})") == said(f"({last}) and ({first})")


def test_the_requires_are_judged_by_the_same_rule():
    task = surface.parse(inc("r == x + 1").replace("  ensures", "  requires slow(100000) == 0\n  requires x > 3\n  ensures", 1))
    funs = interp.funs_of(task, task["body"])
    for clauses in (task["requires"], task["requires"][::-1]):
        assert [spec_check.judge(clauses, {"x": x}, funs)[0] for x in (1, 5)] == [False, None]


# ------------------------------------------------------------------ what was not judged never counts for the answer --

@pytest.mark.parametrize("unjudged", [RUNS_OUT, NO_VALUE, "(forall i in [0, 100000) . i >= 0)", "pow(2, 100000) > 0"])
def test_a_contract_with_no_verdict_on_larger_inputs_is_neither_admitted_nor_paid_in_full(unjudged):
    # out of steps, no value, a range the interpreter does not walk, a number past its size limit
    source = inc(f"if x <= 10 then r == x + 1 else ({unjudged} and r == 0)", body=TEN)
    assert tier(source) == "proved-weak"
    v = spec_gate.judge(surface.parse(source), INC, "", subject=Second(lambda x: x + 1))
    assert not v["passes"] and "larger than the examples" in v["why"], v["why"]


def test_a_crash_in_a_clause_is_not_a_verdict(monkeypatch):
    real = interp.ev

    def crashing(e, env, funs, st):
        if e.get("op") == "==" and env.get("x", 0) > 10:
            raise TypeError("the interpreter crashed")
        return real(e, env, funs, st)
    monkeypatch.setattr(interp, "ev", crashing)
    task = surface.parse(inc("r == x + 1"))
    result = spec_check.comparison(task, INC, 50, random.Random(1))
    result["larger"] = spec_check.larger_inputs(task, INC, 1, 20)
    assert result["larger"]["unjudged_draws"] > 0 and spec_check.admission(result) == "spec-larger-unmeasured"


def test_one_unjudged_ordinary_draw_is_held_against_the_contract_at_the_gate():
    # wrong at 3 and 4, which no example shows; it runs out exactly there, and on no larger input
    task = surface.parse(inc(f"if x == 3 or x == 4 then ({RUNS_OUT} and r == 0) else r == x + 1"))
    v = spec_gate.judge(task, INC, "", subject=Second(lambda x: x + 1))
    assert not v["passes"] and "could not be judged" in v["why"]
    # it is still asked whether it is false further out, and no wrong answer is tried there: nothing hangs on them
    assert v["larger"]["draws"] and "completeness" not in v["larger"]


@pytest.mark.parametrize("ordinary", [True, False])
def test_a_contract_slow_only_on_wrong_answers_is_not_admitted(ordinary):
    # judged, it accepts them; the solution's own answer never reaches the recursion
    where = "true" if ordinary else "(x > 10 or x < -6)"
    task = surface.parse(inc(f"r == x + 1 or ({where} and {RUNS_OUT})"))
    v = spec_gate.judge(task, INC, "", subject=Second(lambda x: x + 1), n=12, beyond=6)
    assert not v["passes"]
    assert ordinary or v["larger"]["unjudged_draws"] == 0 < v["larger"]["mutants_unjudged"]


def test_a_draw_nobody_could_judge_does_not_hide_that_the_contract_is_false_further_out():
    # refused on the ordinary draws for want of steps: the larger ones are asked all the same, or 0.50 would be 0.75
    source = inc(f"if x == 4 then {RUNS_OUT} else {SAYS_TEN}", body=TEN)
    assert tier(source) == "tests"
    v = spec_gate.judge(surface.parse(source), INC, "", subject=Second(lambda x: x + 1), beyond=20)
    assert v["agreement"]["unjudged_draws"] and "is false at the Python's answer" in v["why"], v["why"]


def test_the_callers_clock_is_not_taken_for_a_limit_of_one_clause(monkeypatch):
    def rings(*_a):
        raise spec_check.Timeout()
    monkeypatch.setattr(interp, "ev", rings)
    task = surface.parse(inc("r == x + 1", "r > x"))
    with pytest.raises(spec_check.Timeout):
        spec_check.holds(task, {"x": 1, "r": 2}, {})


def test_a_recursion_of_a_few_hundred_calls_is_judged_from_a_deep_caller_and_from_threads():
    # at Python's own limit it ended at about 245 calls, and at fewer where the caller was deep
    task = surface.parse(inc("r == x + 1 and slow(350) == 0"))
    funs, usual = interp.funs_of(task, task["body"]), sys.getrecursionlimit()

    def deep(n):
        return deep(n - 1) if n else spec_check.judge(task["ensures"], {"x": 1, "r": 2}, funs)[0]
    assert deep(0) is True and deep(300) is True
    with ThreadPoolExecutor(4) as many:
        assert set(many.map(deep, [0, 300] * 8)) == {True}
    assert sys.getrecursionlimit() == usual


@pytest.mark.skipif(not py_sandbox.available(), reason="verify runs the person's function in the Python sandbox")
@pytest.mark.parametrize("past", ["x > 10", "x > 300", "x * x > 5000"])
def test_verify_admits_such_a_contract_and_still_catches_the_program_that_is_wrong_there(past):
    # there the proved program is compared with the person's own function, which is why the contract may pass
    contract = f"if {past} then ({RUNS_OUT} and r == 0) else r == x + 1"
    f = verify_py.read_function("def inc(x: int) -> int:\n    return x + 1\n")
    entry, _ = verify_py.entry_for(f, INC["rec"]["test_list"])
    task = surface.parse(inc(contract, body=f"if {past} {{\n    r := 0;\n  }} else {{\n    r := x + 1;\n  }}"))
    judged = spec_gate.judge(task, entry, f["code"], truth=True)
    assert judged["passes"] and (past != "x > 10" or judged["larger"]["unjudged_draws"])
    assert not spec_gate.judge(task, entry, f["code"])["passes"] or past != "x > 10"
    source, name = to_python.translate(task)
    assert to_python.check(task, source, name)["agrees"]        # the hand-back is right; the program is what differs
    replies = iter(["```t\n" + inc(contract, body="") + "```", "```t\n" + surface.print_task(task) + "```"])
    r = verify_py.by_specification(entry, f, lambda conversations, *_a: [[next(replies)] for _ in conversations], specs=1, answers=1, prover=proved)
    assert r["shown"] is None and any("does not answer as your function does" in why for why in r["refused"]), r["refused"]


# ------------------------------------------------------------------------------------- the other readers --

def test_the_score_on_the_examples_does_not_count_an_unjudged_wrong_answer_as_rejected():
    judged = spec_quality.scores(surface.parse(inc("r == x + 1", f"{DEAR} and r == x + 1")), INC)
    assert "unjudged" not in judged and spec_quality.keeps(judged)
    weak = spec_quality.scores(surface.parse(inc(f"r == x + 1 or (r > 0 and {RUNS_OUT})")), INC)
    assert weak["unjudged"] and weak["completeness"] is None and not spec_quality.keeps(weak)


def test_a_false_clause_at_an_example_is_found_after_one_that_runs_out():
    for ensures in ((RUNS_OUT, "r == x"), ("r == x", RUNS_OUT)):
        task = surface.parse(inc(*ensures))
        assert spec_check.check_points(task, INC)["points_failed"] == 3
        assert verify_py._unmet(task, INC)[0] == "false"
        assert "is false" in spec_quality.witnesses(task, INC)[0]


def test_a_candidate_whose_contract_was_not_judged_at_the_shown_example_is_not_preferred():
    shown = INC["points"][:1]
    said = [select_candidates.spec_holds_at_shown(surface.parse(inc(e)), shown) for e in ("r == x + 1", RUNS_OUT, "r == x")]
    assert said == [True, False, False]


def proved(tasks, jobs=2, **_kw):
    return {t["name"]: {k: "verified / refuted" for k in spec_check.KERNELS} for t in tasks}


def test_a_replay_that_judges_fewer_or_more_results_is_skipped_and_a_forged_share_fails(monkeypatch):
    measure = prove.pins_down
    monkeypatch.setattr(prove, "pins_down", lambda task: measure(task, 3))
    made = certificate.from_proof(prove.prove(prove.read_spec(inc("r > x", f"r == x + 1 or r == x + 2 or {DEAR.split(' and ')[0]}")), None, prover=proved))
    full = made["predicate"]["measured"]
    task = prove.read_spec(made["predicate"]["program"])

    def replay(said):
        return certificate._measured_again({"kind": "prove", "measured": said}, task, None)[0]
    assert full["mutants"] and "unjudged" not in full and replay(full) == certificate.OK
    accepted = full["mutants"] - full["rejected"]
    fewer = dict(full, mutants=accepted, rejected=0, completeness=None, unjudged=full["rejected"])
    assert replay(fewer) == certificate.SKIPPED                 # recorded when less could be judged
    assert replay(dict(full, completeness=1.0)) == certificate.BAD
    assert replay(dict(full, rejected=full["mutants"], completeness=1.0)) == certificate.BAD
    assert replay(dict(full, rejected=full["mutants"] - 1, mutants=full["mutants"] - 1, completeness=1.0, unjudged=1)) == certificate.BAD
    monkeypatch.setattr(interp, "MAX_STEPS", 300)
    assert replay(full) == certificate.SKIPPED                  # recorded when more could be judged
    assert replay(dict(full, rejected=full["mutants"], completeness=1.0)) == certificate.BAD


def test_an_older_certificate_of_a_question_is_skipped_where_its_contract_can_no_longer_be_judged(monkeypatch):
    said = {"agrees with the Python on": 50}
    for unjudged, result in ((3, certificate.SKIPPED), (0, certificate.BAD)):
        agreement = {"reference_tests": "pass", "status": "agrees", "exploited_by": None, "points_total": 1, "points_held": 1,
                     "points_failed": 0, "points_excluded": 0, "draws": 47, "outside_requires": 3 - unjudged, "unjudged_draws": unjudged,
                     "completeness": 1.0}
        monkeypatch.setattr(certificate.spec_gate, "judge", lambda *_a, a=agreement: {
            "agreement": a, "passes": spec_gate.passes(a), "why": spec_gate.reason(a)})
        monkeypatch.setattr(certificate.py_sandbox, "available", lambda: True)
        got = certificate._measured_again({"kind": "ask", "reference python": "x", "measured": said}, {}, INC)
        assert got[0] == result, got


@pytest.mark.parametrize("left, shares, result", [(4, {"mutated outputs rejected": 0.9}, certificate.SKIPPED), (0, {"mutated outputs rejected": 0.9}, certificate.BAD),
                                                  (4, {"agrees with the Python on": 60}, certificate.BAD), (4, {}, certificate.OK)])
def test_a_recorded_share_is_only_let_go_where_that_share_has_results_left_unjudged(monkeypatch, left, shares, result):
    agreement = {"draws": 50, "unjudged_draws": 0, "completeness": 1.0, "mutants_unjudged": left}
    monkeypatch.setattr(certificate.spec_gate, "judge", lambda *_a: {"agreement": agreement, "passes": True})
    monkeypatch.setattr(certificate.py_sandbox, "available", lambda: True)
    said = {"agrees with the Python on": 50, "mutated outputs rejected": 1.0, **shares}
    assert certificate._measured_again({"kind": "ask", "reference python": "x", "measured": said}, {}, INC)[0] == result


def test_the_reward_version_says_the_rule_changed():
    assert rl_reward.REWARD_VERSION >= 12
