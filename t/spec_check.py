#!/usr/bin/env python3
"""t/spec_check.py -- does an accepted answer's specification agree with the problem's own solution? (2026-09-18)

    python3 t/spec_check.py [--pool v4] [--n 200] [--only clean] [tag ...]

The seven proof systems check a program against its specification. Nothing checks the specification against the
problem. The ablation of 2026-09-17 measured what that costs: on held-out answers, where the model writes its
own specification, every proof gate admits wrong answers about 97 percent of the time, and only the tests catch
it. The tests are three assertions.

This runs the missing check. For each task it draws random arguments of the shapes the problem's own assertions
use, calls the problem's reference solution on them, and evaluates the task's `ensures` with that result bound
to the return variable, using t's own interpreter. An `ensures` that reads false on an input the reference
solution answers is a specification that disagrees with the problem, and every answer it admits is a false
accept that seven provers and a refuted twin both missed.

Disagreements are reported with the input that shows them. The reference solutions come from the corpus records
(nl/), and they are executed in this process, so run it on a corpus you trust.
"""

from __future__ import annotations

import argparse
import ast
from collections import Counter
import contextlib
import datetime
import hashlib
import json
import re
import pprint
import random
import copy
import signal
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import harness                                                  # noqa: E402
import interp                                                   # noqa: E402
import loop_filter                                             # noqa: E402
import spec_experiment as se                                    # noqa: E402
import surface                                                 # noqa: E402
import typed_values                                             # noqa: E402

KERNELS = ["dafny", "verus", "spark", "framac", "lean", "rocq", "fstar"]


def task_sha256(task: dict) -> str:
    """Bind a check to the exact canonical program, including its specification."""
    return hashlib.sha256(surface.print_task(task).strip().encode("utf-8")).hexdigest()


def problem_id(name: str, extracted: dict) -> int | None:
    """Recover the pool ID, keeping HumanEval and APPS separate from MBPP."""
    ids = {int(tid) for tid, entry in extracted.items()
           if str(tid).isdigit() and entry.get("name") == name}
    if len(ids) > 1:
        raise ValueError(f"ambiguous problem IDs for {name}: {sorted(ids)}")
    # every name family a corpus or answer set uses, including the Dafny-dataset
    # lifts (dafny_synthesis_task_id_N__) that the old (mbpp|he|apps) pattern
    # missed; the same function the corpus builder and preflight use (A1)
    named = loop_filter.problem_id(name)
    if ids:
        tid = next(iter(ids))
        if named is not None and tid != named:
            raise ValueError(f"extract ID {tid} disagrees with task name {name}")
        return tid
    return named


class Timeout(Exception):
    pass


def _alarm(_sig, _frm):
    raise Timeout()


@contextlib.contextmanager
def _deadline_alarm(seconds: float, exc=Timeout):
    """Unix: the real-time interval timer (signal.setitimer, "Availability: Unix"), the same clock
    signal.alarm rang before 2026-09-30 and score_synthesis rang on its own; float seconds allowed."""
    def _raise(_sig, _frm):
        raise exc()
    prev_handler = signal.getsignal(signal.SIGALRM)
    prev_left, _prev_interval = signal.getitimer(signal.ITIMER_REAL)
    started = time.monotonic()
    signal.signal(signal.SIGALRM, _raise)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, prev_handler)
        if prev_left > 0:            # an enclosing deadline keeps what it had left (floored so it still fires)
            signal.setitimer(signal.ITIMER_REAL, max(prev_left - (time.monotonic() - started), 0.001))


@contextlib.contextmanager
def _deadline_thread(seconds: float, exc=Timeout):
    """Elsewhere: a watchdog thread raises `exc` in this thread with PyThreadState_SetAsyncExc
    (docs.python.org/3/c-api/threads.html), the mechanism stopit's ThreadingTimeout uses
    (github.com/glenfant/stopit) and pytest-timeout's thread method reaches for where SIGALRM is
    missing (pytest_timeout.py: HAVE_SIGALRM decides the method). It interrupts Python bytecode
    only: a reference stuck inside one C call ends when that call returns. A firing that has not
    landed when the block ends is cleared by passing NULL; one that lands in the same instant is
    reported as a timeout."""
    import ctypes
    target = ctypes.c_ulong(threading.get_ident())
    timer = threading.Timer(seconds, ctypes.pythonapi.PyThreadState_SetAsyncExc,
                            (target, ctypes.py_object(exc)))
    timer.daemon = True
    timer.start()
    try:
        yield
    finally:
        timer.cancel()
        ctypes.pythonapi.PyThreadState_SetAsyncExc(target, None)


def deadline(seconds: float, exc=Timeout):
    """Raise `exc` (default Timeout) in the calling thread if the block runs longer than `seconds`
    (2026-09-30: the evaluation path runs on Windows too). Unix keeps the real-time signal, so
    nothing measured there changes. `exc` lets a caller keep its own class: score_synthesis's
    Timeout is a BaseException on purpose, so an interpreter's `except Exception` cannot absorb it."""
    # the signal path works only in the main thread (signal.signal raises elsewhere); a worker thread gets the watchdog
    return (_deadline_alarm(seconds, exc)
            if hasattr(signal, "SIGALRM") and threading.current_thread() is threading.main_thread()
            else _deadline_thread(seconds, exc))


MAX_REFERENCE_TIMEOUTS = 5      # draws the reference did not finish before a check stops drawing
CROSS_PER_DRAW = 3              # earlier draws whose answers are put to the ensures as wrong ones
MIN_COMPLETENESS = 0.6          # SAFE's floor for a usable specification (arXiv:2410.15756, 3.2)


def reference_inputs(entry: dict) -> tuple:
    """The oracle, its call convention and every example used to check it."""
    rec = entry.get("rec", {})
    return entry["fn"], rec.get("code"), rec.get("test_list"), entry.get("points")


def reference_input(entry: dict) -> str:
    return hashlib.sha256(pprint.pformat(reference_inputs(entry)).encode()).hexdigest()


NOT_REPLAYED = "an earlier counterexample cannot be replayed"


def save_arguments(result: dict, saved: dict) -> dict:
    """`saved` (spec_gate.export_result of `result`) with each counterexample's arguments also as the text of a literal
    where JSON gives them back as other values: a tuple comes back as a list, which a reference may refuse."""
    for of, to in ((result, saved), (result.get("larger") or {}, saved.get("larger") or {})):
        if of.get("status") == "disagrees" and "args" in to and repr(json.loads(json.dumps(to["args"]))) != repr(of["args"]):
            to["args_literal"], = typed_values.encode(of["args"])
    return saved


def saved_arguments(sample: dict, entry: dict) -> list | None:
    """The arguments of a saved counterexample as they were drawn, or None when the record does not hold them."""
    if "args_literal" in sample:
        return list(typed_values.decode(sample["args_literal"]))
    args = sample.get("args")
    if not isinstance(args, list) or len(args) != len(entry["points"][0]["args"]):
        return None
    # saved before the literal was: a typed place written with a tuple may have been one
    lost = any(typed_values.is_typed(k) and has_tuple(s) for (k, _v), s in
               zip(entry["points"][0]["args"], argument_shapes(entry["points"])))
    return None if lost else args


def keep_witnesses(old: dict, new: dict) -> dict:
    """Verdicts after a re-check, where a disagreement found earlier is not forgotten.

    A `disagrees` verdict carries an input at which the specification is false of the
    problem's own answer: a counterexample, and it does not expire because a later check drew
    other inputs. EvalPlus grows a problem's tests and never drops one (gen/mut_gen.py appends
    to the seed pool). So where `new` reads `agrees`, or could not check the task, and `old` held
    a disagreement for the SAME task contents (task_sha256), the old verdict stands, marked as
    kept. Everything else is `new`'s."""
    out = dict(new)
    for key, n in new.items():
        o = old.get(key) or {}
        checked = n.get("status") == "agrees"
        # a run that never reached the reference (the wrong pool) names none, and says nothing against the old verdict
        same_reference = o.get("reference_input") == n.get("reference_input") or not (checked or n.get("reference_input"))
        if (n.get("status") == "disagrees" or o.get("reference_tests") != "pass"
                or not o.get("reference_input") or not same_reference
                or not o.get("task_sha256") or o["task_sha256"] != n.get("task_sha256")):
            continue
        if o.get("status") == NOT_REPLAYED:
            # it holds no input, so nothing in `new` shows that the counterexample is gone
            out[key] = dict(n if checked else o, status=NOT_REPLAYED, kept_from_an_earlier_check=True)
            continue
        larger = (o.get("larger") or {}).get("status") == "disagrees"
        if o.get("status") == "disagrees" or (larger and not checked):
            out[key] = dict(o, kept_from_an_earlier_check=True)
        elif larger:
            out[key] = dict(n, larger=o["larger"], kept_from_an_earlier_check=True)
    return out


def complete(result: dict, floor: float = MIN_COMPLETENESS) -> bool | None:
    """Does an agreeing specification also pin the answer down? False when either mutant family
    measured (outputs near the right one; other inputs' answers) is rejected less than `floor` of
    the time, True when every reported rate clears it, None when a usable measurement is missing or
    the wrong answers left unjudged could take a rate below the floor.

    None is not a pass. A specification none of whose wrong answers could be judged (`ensures true` on a task whose
    answer has no mutant, or every wrong answer undefined) has shown nothing about pinning the answer down, so a gate,
    a score or a reward asks `pins_down` (True only) and never reads None as "not failing"; `no_wrong_answer_judged`
    names the case."""
    shares = [result[k] for k in ("completeness", "cross_completeness") if result.get(k) is not None]
    valid = [x for x in shares if type(x) in (float, int) and 0 <= x <= 1]
    if any(x < floor for x in valid):
        return False
    if not valid or len(valid) != len(shares):
        return None
    # A wrong answer nobody could judge may be one the specification accepts, so the rejections shown must clear the
    # floor with it in the total: a contract that is cheap on the right answer and runs out of steps on the wrong ones
    # read as rejecting all of them.
    for family in ("mutants", "cross"):
        unjudged = result.get(f"{family}_unjudged")
        if unjudged:
            rejected, accepted = (result.get(f"{family}_{k}") or 0 for k in ("rejected", "accepted"))
            if rejected < floor * (rejected + accepted + unjudged):
                return None
    return True


def pins_down(result: dict, floor: float = MIN_COMPLETENESS) -> bool:
    """True only when a wrong answer was judged and every family measured rejected at least `floor` of them.
    No wrong answer judged is not evidence that the specification pins the answer down, so it is False here."""
    return complete(result, floor) is True


def no_wrong_answer_judged(result: dict) -> bool:
    """No mutant of either family was judged for this result. `complete` says None for that, and also where some were
    judged and too many were not, so the measurements themselves are asked."""
    return (complete(result) is None and not any(result.get(f"{family}_{k}") for family in ("mutants", "cross")
                                                 for k in ("rejected", "accepted"))
            and all(result.get(k) is None for k in ("completeness", "cross_completeness")))


# How many times interp.MAX_STEPS judging one contract on one input may take. INVENTED: measured 2026-12-27 on 565 stored
# answers that pass their tests. With 1, seven of them have a clause that no longer gets the steps it needs on some input;
# with 2, one has. A full budget for each clause would let a contract of 24 clauses take 24 times what one clause may.
CONTRACT_BUDGETS = 2


# Python frames a clause may recurse through, on top of the interpreter's usual limit. Python's 1,000 frames cut a step
# budget off after about 4,000 of 60,000 steps, sooner where the caller is deep already, and left right recursive contracts
# unjudged at inputs of a few hundred. INVENTED: measured 2026-12-27 on the 16 stored answers that would have lost full pay.
# 1,000 more frames give 8 of them a verdict for twice the time of a clause that never ends, 3,000 give 10 for four times.
# Thirteen recursive forms of a spec function were run to 16,000 frames on Python 3.11 and 3.12, in the main thread and in
# another, without exhausting the C stack.
JUDGE_FRAMES = 1_000


class _Deeper:
    """Room for JUDGE_FRAMES while any thread judges: the limit is the process's, so the last one out puts it back."""
    lock, inside, usual = threading.Lock(), 0, 0

    def __enter__(self):
        with _Deeper.lock:
            if not _Deeper.inside:
                _Deeper.usual = sys.getrecursionlimit()
                sys.setrecursionlimit(_Deeper.usual + JUDGE_FRAMES)
            _Deeper.inside += 1

    def __exit__(self, *_error):
        with _Deeper.lock:
            _Deeper.inside -= 1
            if not _Deeper.inside:
                sys.setrecursionlimit(_Deeper.usual)


def conjuncts(clauses: list) -> list[tuple[int, dict]]:
    """(the clause it is part of, a part) for the parts that must all hold: `A and B` in one clause says what `A` and `B`
    say in two, so it is judged like two."""
    def parts(e) -> list:
        return [p for a in e["args"] for p in parts(a)] if e.get("op") == "and" else [e]
    return [(i, p) for i, clause in enumerate(clauses) for p in parts(clause)]


def judge(clauses: list, env: dict, funs: dict) -> tuple[bool | None, int | None, bool]:
    """What the clauses (`requires` or `ensures`) say at the values in `env`: (the verdict, the clause found false or None,
    has a clause no value there).

    Each clause is true, false, or not judged: it has no value there, or the interpreter reached a limit or crashed. The
    verdict is False where a clause is false, else None where one is not judged, else True, and it is the same in every
    order of the clauses. That is conjunction in Kleene's strong three-valued logic. Short-circuit evaluation, which this
    was, is McCarthy's, "whose conjunction, unlike the strong Kleene conjunction, is non-commutative" (arXiv:2612.05899).

    So no clause may take from another: each has a memo of its own and an equal share of CONTRACT_BUDGETS step budgets, and
    never more than one. Before, the clauses after one that ran out shared half of what it had taken, and a dear one was
    judged or not according to where it stood."""
    parts = conjuncts(clauses)
    share = min(interp.MAX_STEPS, CONTRACT_BUDGETS * interp.MAX_STEPS // max(1, len(parts)) - 1)     # the step past it is taken too
    judged, no_value = True, False
    for i, part in parts:
        st = interp.St(memo=True)
        st.n = ahead = interp.MAX_STEPS - share                 # the interpreter stops at MAX_STEPS
        try:
            with _Deeper():
                value = interp.ev(part, env, funs, st)
            if value is not True:
                return False, i, False
        except Timeout:                                         # the caller's clock, which rings once: not this clause's limit
            raise
        except (interp.Undef, ZeroDivisionError):
            judged, no_value = False, True
        except Exception:                                       # noqa: BLE001  (Budget, RecursionError, a crash)
            judged = False
        finally:
            st.n -= ahead                                       # what this part really took
    return (True if judged else None), None, no_value


def holds(task: dict, env: dict, funs: dict, undefined=False):
    """Do the `ensures` accept the wrong result bound in `env`? None where that was not judged. `undefined` is the answer
    where a clause has no value there and none is false. That rejects the result, unless the caller counts it apart: a
    program that returns it is refuted (t/SPEC.md, "The ensures-level undefined witness"), whatever the clauses that ran
    out would have said. Of the solution's own answer it is no verdict, and those callers ask `judge`."""
    verdict, _at, no_value = judge(task.get("ensures", []), env, funs)
    return undefined if verdict is None and no_value else verdict


# Ten draws and half the answered domain allow real preconditions while excluding example lookups.
MIN_DRAWS = 10
MIN_DOMAIN = 0.5


def _domain_bounds(result: dict) -> tuple[float, float] | None:
    """Bound the admitted share when an unjudged call may be inside or outside the domain."""
    inside, outside, unjudged = (result.get(k) for k in ("draws", "outside_requires", "unjudged_draws"))
    counts = (inside, outside, unjudged)
    if any(type(n) is not int or n < 0 for n in counts) or not sum(counts):
        return None
    total = sum(counts)
    return inside / total, (inside + unjudged) / total


def domain(result: dict) -> float | None:
    """Share of answered draws demonstrated inside the domain, when the counts are known."""
    bounds = _domain_bounds(result)
    return bounds[0] if bounds is not None else None


def draw_assessment(result: dict, minimum: int, floor: float) -> tuple[bool | None, str | None]:
    """Report support, a measured failure, or an incomplete measurement for a draw population."""
    inside = result.get("draws")
    bounds = _domain_bounds(result)
    if bounds is not None:
        total = inside + result["outside_requires"] + result["unjudged_draws"]
        if total >= minimum and bounds[1] < MIN_DOMAIN:
            return False, "spec-insufficient-domain"
    if type(inside) is not int or inside <= 0:
        return None, "spec-no-valid-draws"
    if inside < minimum:
        return None, "spec-agrees-on-too-few-draws"
    measured = complete(result, floor)
    if measured is False:
        return False, "spec-too-weak"
    if bounds is None or bounds[0] < MIN_DOMAIN or result["unjudged_draws"]:
        return None, "spec-domain-unmeasured"           # one draw nobody could judge may be the one the contract is wrong on
    if measured is None:
        return None, "spec-no-wrong-answer-judged"
    return True, None


def not_judged(result: dict | None) -> int:
    """How many judgements of this population the interpreter could not make: draws, and wrong answers put to them."""
    return sum((result or {}).get(k) or 0 for k in ("unjudged_draws", "mutants_unjudged", "cross_unjudged"))


EXPLOIT_UNJUDGED = "spec-exploit-unjudged"      # a lazy wrong program the interpreter had no steps to judge


def admission(result: dict, floor: float = MIN_COMPLETENESS, *, require_larger: bool = False) -> str | None:
    """Require ordinary agreement, tested reference, example and domain coverage, an exploit check
    and measured mutant rejection. A larger-input failure vetoes admission, and so does a larger measurement that is
    unusable because the contract was not judged somewhere: what was not judged never counts for the answer.
    `program_compared` (spec_gate.judge, `truth`) says the proved program is itself held against the solution. Only
    require_larger asks for a usable larger measurement when those probes are inconclusive for another reason."""
    if result.get("reference_tests") == "reference does not reproduce its tests":
        return "spec-reference-failed"
    if result.get("status") == "disagrees":
        return "spec-not-agrees"
    floor = max(MIN_COMPLETENESS, floor)
    supported, larger = larger_assessment(result.get("larger"), floor, result)
    found = larger if supported is False else None      # said before any "not measured", which must not hide it
    if result.get("status") != "agrees":
        return found or "spec-unchecked"
    if result.get("reference_tests") != "pass":
        return "spec-reference-unchecked"
    if result.get("ambiguous"):
        return "spec-solutions-disagree"
    if result.get("exploited_by") is not None:
        return "spec-exploited"
    if result.get("points_failed"):
        return "spec-contradicts-example"
    if result.get("over_constrained"):
        return "spec-refuses-every-example"
    if result.get("points_excluded"):
        return "spec-examples-excluded"
    total, held = result.get("points_total"), result.get("points_held")
    if (type(total) is not int or total <= 0 or type(held) is not int or held != total
            or any(type(result.get(k)) is not int or result[k] != 0 for k in ("points_failed", "points_excluded"))):
        return found or "spec-examples-unchecked"
    if "exploited_by" not in result:
        return "spec-exploit-unchecked"
    judged, refusal = draw_assessment(result, MIN_DRAWS, floor)
    if judged is False:
        return refusal
    if found or refusal:
        return found or refusal
    if result.get("exploit_unjudged"):
        return EXPLOIT_UNJUDGED
    if supported is None and not_judged(result.get("larger")) and not result.get("program_compared"):
        return larger
    # Recorded by spec_gate.judge, where the oracle is a model's program. It says how little was compared, so whatever
    # the comparison did find, an input above all, is said first.
    if result.get("oracle_refuses_domain"):
        return "spec-oracle-refuses-domain"
    return larger if require_larger else None


# What `admission` says where evidence is missing, not where something was found.
_UNMEASURED = {EXPLOIT_UNJUDGED, "spec-unchecked", "spec-examples-unchecked", "spec-no-valid-draws", "spec-agrees-on-too-few-draws",
               "spec-domain-unmeasured", "spec-no-wrong-answer-judged", "spec-larger-unmeasured"}


def refused_unjudged(result: dict) -> bool:
    """Is a contract refused with nothing found against it, and some judgement of it not made? Then the refusal says as
    much of the interpreter's limits as of the contract: its larger inputs are still asked, since they may find it false,
    and a certificate that recorded more is not contradicted."""
    return (admission(result) in _UNMEASURED
            and bool(result.get("exploit_unjudged") or result.get("points_unjudged")
                     or not_judged(result) or not_judged(result.get("larger"))))


# "in a sorted array", "from the given two sorted arrays", "multiple sorted inputs": the input is sorted. "Return a sorted
# list", "generate a sorted array" and "whether a list is sorted" say nothing of the input and do not match.
STATES_SORTED = re.compile(r"\b(?:in|of|from|for|given|two|three|multiple|input)\s+(?:(?!return|generate|into)\w+\s+){0,2}?"
                           r"sorted\s+(?:and\s+\w+\s+)?(?:arrays?|lists?|sequences?|inputs?|tuples?)\b", re.IGNORECASE)
STATES_ROTATED = re.compile(r"\b(?:rotated|circularly)\b", re.IGNORECASE)


class Rotated(list):
    """An example of a problem whose input is a sorted and rotated sequence, held in order (`shapes`)."""


def _in_order(v, turned: bool = False) -> bool:
    """Is this sequence sorted, or with `turned` a rotation of a sorted one: at most one step down, going round?"""
    down = sum(x > y for x, y in zip(v, v[1:]))
    return down == 0 or turned and down == 1 and v[-1] <= v[0]


def shapes(entry: dict, unstated: bool = False) -> list[list]:
    """The arguments of the examples a draw is shaped like, the first example first: those whose kinds match its kinds.

    A draw may be held against a program or a specification only where the reference's answer is the problem's, and the
    reference may rely on what the problem's inputs satisfy. EvalPlus filters out "any invalid inputs which violate the
    input precondition required by the ground-truth implementation" (arXiv:2305.01210), with contracts written by hand.
    Here the statement is what states one. MBPP 550 asks for the maximum of "a sorted and rotated array", its second
    example is [3, 4, 5, 2, 1], and on the unsorted draws shaped like it the reference's binary search is wrong. So where
    the statement says its input is sorted, and the first example at that place is, every example there is put in order,
    and `draw` keeps the order. Where the first is not, the problem itself allows unsorted input, whatever its statement
    says (MBPP 108, "multiple sorted inputs", whose reference sorts them), and nothing is put in order. Where it says the
    input is also rotated, what is drawn like an example that is not in order is a rotation (`Rotated`), and where all of
    them are in order (MBPP 225), what is drawn like every second one: sorted draws alone let through programs wrong
    only on a rotated array. No other problem's draws change.

    An unsorted example is not enough to go by without the statement: whether an array is a min heap (MBPP 751) is also
    shown on a sorted example first, and there the unsorted draws catch wrong programs. `unstated` says what to do for an
    entry with no statement at all (no pool has one): keep the first example's order."""
    points = entry["points"]
    kinds = [k for k, _v in points[0]["args"]]
    seeds = [[v for _k, v in p["args"]] for p in points if [k for k, _v in p.get("args", [])] == kinds]
    rec = entry.get("rec", {})
    statement = rec.get("text") or rec.get("prompt") or ""
    if not (STATES_SORTED.search(statement) or unstated and not statement):
        return seeds
    rotated = bool(STATES_ROTATED.search(statement))
    if len(seeds) < 2:
        if not rotated:
            return seeds
        seeds.append(list(seeds[0]))             # one example: drawn from in order, and rotated

    def numbers(v) -> bool:
        return isinstance(v, (list, tuple)) and len(v) > 1 and all(type(x) is int for x in v)

    strings = string_positions(entry)
    for i in range(len(kinds)):
        shown = [s[i] for s in (seeds if statement else seeds[:1]) if numbers(s[i])]
        turned = rotated and kinds[i] == "seq"
        if i in strings or not shown or not (any(_in_order(v, True) for v in shown) if turned else _in_order(shown[0])):
            continue
        unordered = [s for s in seeds if numbers(s[i]) and not _in_order(s[i])]
        for s in unordered or (seeds[1::2] if turned else []):          # the others still give draws with equal elements
            if numbers(s[i]):
                s[i] = (Rotated if turned else type(s[i]))(sorted(s[i]))
    return seeds


def _ordered(vals: list, like, rnd: random.Random) -> list:
    """Drawn numbers in the order of the example: a sorted example stays sorted, a rotated one is sorted and rotated."""
    if isinstance(like, Rotated):
        vals = sorted(vals)
        for i in range(1, len(vals)):            # a binary search in a rotated array needs its elements distinct; a
            vals[i] = max(vals[i], vals[i - 1] + 1)     # shorter one would leave the drawn bounds outside it
        turn = rnd.randrange(len(vals)) if vals else 0
        return vals[turn:] + vals[:turn]
    return sorted(vals) if list(like) == sorted(like) else vals


def draw(kind: str, rnd: random.Random, like=None, strings: bool = False):
    """A random value of the kind a problem's own assertions use, shaped like the problem's own example.

    `strings` (2026-10-01, t/PREDICT-2026-10-01-spec-check-coverage.md): the position is one where
    the assertion passes a LIST OF STRINGS. Its rows are then drawn in the example's shape, as every
    other kind is: about as many rows, about as long, code points near the example's. Without it a
    nested value is drawn as it always was (integers from -4 to 4), so no other draw moves.

    2026-09-18: drawing freely finds disagreements that are the REFERENCE's fault, not the specification's.
    mbpp_733's reference is a binary search, so it answers -1 on an unsorted array although the element is
    there; the problem never says its inputs are sorted. An example argument from the problem's own assertions
    carries those unstated preconditions, so a draw copies its shape: a sorted example stays sorted, an example
    of characters stays characters, a positive example stays positive.

    A kind the reader typed (t/typed_values.py) is drawn in the example's shape. None is then a value it may draw
    (an option's), so a draw that fails there is `typed_values.NO_VALUE`, not None."""
    if typed_values.is_typed(kind):
        return typed_values.draw(typed_values.type_of_kind(kind), like, rnd)
    if kind == "int":
        if isinstance(like, int) and not isinstance(like, bool):
            lo, hi = (0, max(2, abs(like) * 2)) if like >= 0 else (-max(2, abs(like) * 2), 0)
            return rnd.randint(lo, hi)
        return rnd.choice([rnd.randint(-8, 8), rnd.randint(0, 40)])
    if kind == "bool":
        return rnd.random() < 0.5
    if kind == "seq":
        ex = list(like) if isinstance(like, (list, tuple)) else []
        n = rnd.randint(0, max(3, len(ex) + 2))
        if ex and all(isinstance(x, int) for x in ex):
            lo, hi = min(ex), max(ex)
            lo, hi = (lo - 2, hi + 2) if lo != hi else (lo - 2, lo + 2)
            vals = [rnd.randint(lo, hi) for _ in range(n)]
            return _ordered(vals, like, rnd)
        return [rnd.randint(-6, 6) for _ in range(n)]
    if kind == "seq-of-seq":
        rows = [list(r) for r in like if isinstance(r, (list, tuple))] if isinstance(like, (list, tuple)) else []
        points = [x for r in rows for x in r if isinstance(x, int) and not isinstance(x, bool)]
        if strings and points:
            lo, hi = max(0, min(points) - 2), max(points) + 2
            longest = max(len(r) for r in rows)
            return [[rnd.randint(lo, hi) for _ in range(rnd.randint(0, longest + 2))]
                    for _ in range(rnd.randint(0, len(rows) + 2))]
        return [[rnd.randint(-4, 4) for _ in range(rnd.randint(0, 3))] for _ in range(rnd.randint(0, 3))]
    return None


FAR = 0.15                     # of the larger draws, the share drawn far past the examples


def draw_beyond(kind: str, rnd: random.Random, like=None, strings: bool = False, share: float = 0.7):
    """A value in the example's style and LARGER than any `draw` makes of it (2026-10-05).

    `draw` stops at the longest example plus two elements, and at twice the example for an integer. A larger writer
    found what that leaves open: a specification that spells out the cases up to that size and says nothing after
    them (`if len(s) == 0 then ... else if len(s) == 6 then ... else r`) held on every draw and rejected every wrong
    output, because no draw was longer than six. QuickCheck grows its test size to 100 as a run proceeds
    (Test/QuickCheck/Test.hs, `maxSize`), and EvalPlus (arXiv:2305.01210) found tests the size of a benchmark's own
    missing a fifth to a quarter of wrong programs. Research receipt 5deec846ed0c.

    A `share` of the draws are larger: most from just past `draw`'s bound to about three times it, and FAR of them
    far past it (sequences of 28 to 40, integers to twenty times the bound), because a case-by-case specification
    costs its writer text that grows with the size it covers, and an answer has a budget. The style is the
    example's (a sorted example stays sorted, code points stay near the example's). The rest are ordinary draws, so a
    problem whose arguments constrain each other still gets inputs it defines; with one argument every draw is
    larger (`beyond_drawer`)."""
    if kind == "bool" or rnd.random() >= share:
        return draw(kind, rnd, like, strings)
    if typed_values.is_typed(kind):
        return typed_values.draw(typed_values.type_of_kind(kind), like, rnd, larger=True)
    far = rnd.random() < FAR
    if kind == "int":
        if isinstance(like, int) and not isinstance(like, bool):
            top = max(2, abs(like) * 2)
            x = rnd.randint(4 * top, 20 * top) if far else rnd.randint(top + 1, max(top * 3, top + 12))
            return x if like >= 0 else -x
        return rnd.choice([rnd.randint(41, 160), -rnd.randint(9, 40)]) if not far else rnd.randint(161, 800)
    if kind == "seq":
        ex = list(like) if isinstance(like, (list, tuple)) else []
        top = max(3, len(ex) + 2)
        n = rnd.randint(max(28, top + 1), max(40, top + 12)) if far else rnd.randint(top + 1, max(top * 3, 12))
        if ex and all(isinstance(x, int) for x in ex):
            lo, hi = min(ex), max(ex)
            lo, hi = (lo - 2, hi + 2) if lo != hi else (lo - 2, lo + 2)
            vals = [rnd.randint(lo, hi) for _ in range(n)]
            return _ordered(vals, like, rnd)
        return [rnd.randint(-6, 6) for _ in range(n)]
    if kind == "seq-of-seq":
        rows = [list(r) for r in like if isinstance(r, (list, tuple))] if isinstance(like, (list, tuple)) else []
        points = [x for r in rows for x in r if isinstance(x, int) and not isinstance(x, bool)]
        count = (rnd.randint(max(16, len(rows) + 3), max(24, len(rows) + 12)) if far
                 else rnd.randint(max(4, len(rows) + 3), max(8, 3 * (len(rows) + 2))))
        if strings and points:
            lo, hi = max(0, min(points) - 2), max(points) + 2
            longest = max(len(r) for r in rows)
            return [[rnd.randint(lo, hi) for _ in range(rnd.randint(0, longest + 2))] for _ in range(count)]
        return [[rnd.randint(-4, 4) for _ in range(rnd.randint(0, 3))] for _ in range(count)]
    return None


LARGER_DRAWS = 200             # larger inputs a scored verdict is held to (the product's gate asks 60, for its latency)
MIN_LARGER = 5                 # of them inside the `requires` before the measurement counts
# INVENTED: no published number. A `requires` may rightly exclude inputs (a problem's unstated precondition), and
# larger inputs fall outside a right one more often than ordinary inputs do: measured 2026-10-05, a floor on the share
# of larger inputs admitted refused two right specifications (every character a hexadecimal digit, where the
# reference answers any string and a longer random string is less often all digits; one length argument not above
# another). So the share is held against the share of ordinary draws admitted, and only for a `requires` that itself
# puts a number above a length or a parameter (`len(s) <= 6`, `n < 5`): under half is a `requires` that stops at
# the size of the examples.
LARGER_DOMAIN_RATIO = 0.5


def caps_size(task: dict) -> bool:
    """Does a `requires` bound a parameter, or the length of one, from above by a number?"""
    names = {p["name"] for p in task.get("params", [])}

    def sized(e) -> bool:
        return isinstance(e, dict) and (e.get("var") in names or (e.get("op") == "len" and len(e.get("args", [])) == 1
                                                                 and isinstance(e["args"][0], dict) and e["args"][0].get("var") in names))

    def walk(e) -> bool:
        if isinstance(e, list):
            return any(walk(x) for x in e)
        if not isinstance(e, dict):
            return False
        a = e.get("args")
        if e.get("op") in ("<", "<=", "==") and isinstance(a, list) and len(a) == 2 and sized(a[0]) and "int" in (a[1] or {}):
            return True
        if e.get("op") in (">", ">=", "==") and isinstance(a, list) and len(a) == 2 and sized(a[1]) and "int" in (a[0] or {}):
            return True
        return any(walk(v) for v in e.values())
    return walk(task.get("requires", []))


def larger_assessment(larger: dict | None, floor: float = MIN_COMPLETENESS,
                      ordinary: dict | None = None) -> tuple[bool | None, str | None]:
    """Distinguish a usable larger comparison, an observed failure and insufficient evidence."""
    unknown = None, "spec-larger-unmeasured"
    if not isinstance(larger, dict):
        return unknown
    status = larger.get("status")
    if status == "disagrees":
        return False, "the specification is false at the solution's answer on an input larger than the examples"
    outside = larger.get("outside_requires")
    if larger.get("requires_caps_size") and type(outside) is int and outside >= 0:
        bounds = _domain_bounds(larger)
        if status == "no valid draws" and outside >= MIN_LARGER and bounds == (0.0, 0.0):
            return False, "the requires closes off inputs larger than the examples"
        before = _domain_bounds(ordinary or {})
        if (status == "agrees" and bounds is not None and before is not None
                and larger["draws"] + outside >= MIN_LARGER and bounds[1] < LARGER_DOMAIN_RATIO * before[0]):
            return False, "the requires closes off inputs larger than the examples"
    if status not in ("agrees", "no valid draws"):
        return unknown
    supported, why = draw_assessment(larger, MIN_LARGER, floor)
    if why == "spec-too-weak":
        return False, "the specification says too little about inputs larger than the examples"
    if supported is None or (supported and status != "agrees"):
        return unknown
    return supported, why


def larger_reason(larger: dict | None, floor: float = MIN_COMPLETENESS, ordinary: dict | None = None) -> str | None:
    """Return a reason only for an observed failure on larger inputs."""
    supported, reason = larger_assessment(larger, floor, ordinary)
    return reason if supported is False else None


_LARGER_KEEP = ("status", "draws", "outside_requires", "unjudged_draws", "completeness", "cross_completeness", "mutants_rejected",
                "mutants_accepted", "cross_rejected", "cross_accepted", "skipped", "args", "reference_said", "ensures",
                "weak_witness", "cross_witness", "mutants_unjudged", "cross_unjudged", "oracle_refused_admitted")


def larger_inputs(task: dict, entry: dict, seed, n: int = LARGER_DRAWS, oracle=None, drawer=None, *, evidence=None,
                  wrong: bool = True) -> dict:
    """The check on `n` inputs larger than the examples, from a generator of its own (seeded by `seed`), so asking
    for it moves no other draw. What a verdict stores under "larger". Without `wrong` no wrong answer is tried: a contract
    refused already for what could not be judged is only asked whether it is false further out."""
    try:
        r = check_task(task, entry, n, random.Random(f"larger:{seed}"), oracle=oracle,
                       drawer=drawer or beyond_drawer(len(task["params"])), evidence=evidence, wrong=wrong)
    except Exception as error:
        # Keep a failed probe local to the larger population so the ordinary evidence survives.
        return {"status": f"not measured ({type(error).__name__})"}
    return {**{k: r[k] for k in _LARGER_KEEP if k in r}, "requires_caps_size": caps_size(task)}


def beyond_drawer(arguments: int):
    """`draw_beyond` for a problem of that many arguments: every draw larger when there is one argument, seven in ten
    of each argument's draws when there are several."""
    share = 1.0 if arguments == 1 else 0.7
    return lambda kind, rnd, like=None, strings=False: draw_beyond(kind, rnd, like, strings, share)


def to_t(value, kind: str | None = None):
    """A Python value from the reference solution as an interpreter value, read the way the pool
    reads the problem's own assertions (t/mbpp_dfy.py `_literal`, SPEC.md "Strings as sequences of
    code points"). A string is a seq of code points; where the declared `kind` is int, a
    one-character string is that character, as the notation's 'a' is sugar for 97; a list whose
    every element is a one-character string is a flat seq of code points (`split('python') ==
    ['p', 'y', ...]`), as the assertion parser reads that literal, unless the kind is seq-of-seq."""
    if kind is None:
        if isinstance(value, bool):
            kind = "bool"
        elif isinstance(value, str):
            kind = "seq"
        elif isinstance(value, (tuple, list)):
            if any(isinstance(x, (tuple, list)) or isinstance(x, str) and len(x) != 1 for x in value):
                return tuple(to_t(x) for x in value)
            kind = "seq"
        else:
            kind = "int"
    try:
        return typed_values.read_at(value, kind)
    except typed_values.Unreadable as why:
        raise TypeError(str(why)) from None


def string_positions(entry: dict) -> list[int]:
    """The argument positions that are str literals in the problem's first parseable assertion:
    the positions where the reference expects a str, which t represents as a seq of code points
    (a one-character str as an int)."""
    for src in entry.get("rec", {}).get("test_list", []) or []:
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == entry.get("fn"):
                return [i for i, a in enumerate(node.args)
                        if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return []


def bound_inputs(params, args, positions, *, datatypes=None, kinds=None):
    """Use the example binder for the drawn arguments as well."""
    if kinds is None:
        kinds = ["int" if isinstance(v, int) else None for v in args]
    return {p["name"]: se.argument_value(kind, value, p["type"], datatypes, i in positions)
            for i, (p, kind, value) in enumerate(zip(params, kinds, args))}


def nested_string_positions(entry: dict) -> list[int]:
    """The argument positions that are a list of str literals in the problem's first parseable
    assertion: where the reference expects a list of str. t holds such a value as a seq<seq> of
    code points, or as a flat seq when every string is one character."""
    for src in entry.get("rec", {}).get("test_list", []) or []:
        try:
            tree = ast.parse(src)
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", None) == entry.get("fn"):
                return [i for i, a in enumerate(node.args)
                        if isinstance(a, (ast.List, ast.Tuple)) and a.elts
                        and all(isinstance(x, ast.Constant) and isinstance(x.value, str) for x in a.elts)]
    return []


def argument_shapes(points: list[dict]) -> list:
    """For each argument, how the examples write it: (is it a tuple, the shape of what it holds), or None where it is
    neither a list nor a tuple. A place written both ways is a list. The reader makes one sequence of both, so this is
    what is left to say which the function was written for."""
    def shape(values: list):
        held = [v for v in values if isinstance(v, (list, tuple))]
        return (all(isinstance(v, tuple) for v in held), shape([x for v in held for x in v])) if held else None
    written = [p["raw"]["args"] for p in points if (p.get("raw") or {}).get("args") is not None]
    return [shape(list(place)) for place in zip(*written)]


def has_tuple(shape) -> bool:
    return shape is not None and (shape[0] or has_tuple(shape[1]))


def _fixed_lengths(draw_one):
    """The drawer for a function whose annotation fixes the length of a tuple: `arity` is (the length of the value,
    the length of each row), None where it is free. What was drawn is cut, or filled from the example's own places.
    The random numbers are used as without it."""
    def to_length(value, length, like):
        if length is None or not isinstance(value, (list, tuple)):
            return value
        example = list(like) if isinstance(like, (list, tuple)) else []
        out = (list(value) + example[len(value):] + [0] * length)[:length]
        return sorted(out) if example and example == sorted(example) else out

    def one(kind, rnd, like=None, strings=False, arity=(None, None)):
        value, (length, inside) = draw_one(kind, rnd, like, strings=strings), arity
        if inside is not None and isinstance(value, (list, tuple)):
            rows = [r for r in like or [] if isinstance(r, (list, tuple))] or [[]]
            value = [to_length(row, inside, rows[i % len(rows)]) for i, row in enumerate(value)]
        return to_length(value, length, like)
    return one


def python_arguments(args: list, positions: list[int], nested: list[int] | tuple = (), typed: list[int] | tuple = ()) -> list:
    """The drawn arguments as the reference's own assertions pass them (2026-09-30, receipt
    ad806d032e1a): a str where the assertion passed a str literal, joined from the code points,
    a one-character str for a character argument, a list elsewhere. Before this the reference was
    handed a list of integers for every string, and a solution that compares against character
    literals then ran and computed another function without raising (MBPP 771's bracket balancer
    answered "the length is even"). EvalPlus keeps a str a str when it grows test inputs
    (arXiv:2305.01210); this is the same rule for the reference call."""
    out = []
    for i, a in enumerate(args):
        if i in typed:
            out.append(a)                   # drawn in the example's own Python shape (t/typed_values.py): as it is
            continue
        if i in nested and isinstance(a, (list, tuple)):
            # 2026-10-01: a list of strings stays a list of strings (EvalPlus's typed mutation keeps
            # types element by element, evalplus/gen/type_mut.py). Until now the rows went over as
            # lists of integers and MBPP 91's `any(sub in s for s in words)` asked whether a string
            # is an element of a list of numbers. chr() raises on a value that is no code point,
            # and the caller treats that draw as one the problem does not define.
            out.append(["".join(chr(c) for c in row) if isinstance(row, (list, tuple)) else chr(row) for row in a])
        elif i in positions and isinstance(a, (list, tuple)):
            out.append("".join(chr(c) for c in a))
        elif i in positions and isinstance(a, int) and not isinstance(a, bool):
            out.append(chr(a))
        else:
            out.append(list(a) if isinstance(a, (list, tuple)) else a)
    return out


def mutations(value):
    """Wrong outputs derived from a right one, deterministically.

    The completeness half of the check, after arXiv 2603.17150: a specification
    that is true of the right answer and also true of a wrong one does not say
    what the problem asked. arXiv 2608.13077 makes the same measurement its
    primary metric and finds it separates models where acceptance metrics do
    not (28.05% against 4.27%).

    Deterministic on purpose. This file threads one seeded generator through
    every task in order, so consuming a draw here would change every downstream
    verdict and every report already cited. Mutations come from the value.
    """
    out = []
    if isinstance(value, bool):
        out.append(not value)
    elif isinstance(value, int):
        # A neighbourhood, not four guesses. CLEVER (arXiv:2505.13938) and
        # VeriEquivBench (arXiv:2510.06296) both state the strong form of this
        # as a proof obligation -- no output other than the right one may
        # satisfy the specification -- and score a spec zero when it is merely
        # sound. We cannot prove that against a Python reference, so we search:
        # the wider the search that finds nothing, the stronger the negative.
        out += [value + d for d in range(-4, 5) if d]
        out += [0, 1, -1, -value, value * 2, value // 2 if value else 7]
    elif isinstance(value, tuple):
        rows = all(isinstance(x, tuple) for x in value) and bool(value)
        if value:
            out.append(value[:-1])                                  # dropped the last element
            head = value[0]
            if isinstance(head, bool):
                out.append((not head,) + value[1:])
            elif isinstance(head, int):
                out.append((head + 1,) + value[1:])
            if len(value) > 1:
                out.append(tuple(reversed(value)))
                out.append(value[1:])                       # dropped the first
                out.append((value[1], value[0]) + value[2:])  # swapped the first two
            if isinstance(head, int) and not isinstance(head, bool):
                out.append((head - 1,) + value[1:])
                out.append((0,) + value[1:])
        out.append(value + ((),) if rows else value + (0,))          # one element too many
    seen, unique = set(), []
    for candidate in out:
        if candidate == value:
            continue                       # not a wrong answer; says nothing either way
        key = interp._tv(candidate)
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def wrong_answers(value, datatypes: dict | None = None, ty=None) -> list:
    """`mutations` of a right answer, plus wrong answers of the same type for a value of a compound type the reader
    typed (a pair, a tuple, a set, a map, a datatype value, a seq of them: t/typed_values.py), which `mutations` has
    none of. `ty`, the declared type of a result whose kind the reader typed, also gives an empty value wrong
    answers; without them no mutant would be judged and a specification that says nothing would pass. Every value
    `mutations` handles keeps its `mutations` result."""
    if ty is not None or typed_values.compound(value):
        wrong = typed_values.mutations(value, datatypes, ty=ty)
        if ty is None:
            return wrong
        valid = []
        for candidate in wrong:
            try:
                typed_values.runtime_value(candidate, ty, datatypes)
            except typed_values.Unreadable:
                continue
            if not typed_values.same_value(candidate, value):
                valid.append(candidate)
        return valid
    return mutations(value)


def with_reference_plus(pool: dict, path) -> tuple[dict, int]:
    """The pool with MBPP+'s solutions (EvalPlus, arXiv:2305.01210; huggingface.co/datasets/evalplus/mbppplus) in
    place of MBPP's own, for every MBPP problem MBPP+ holds whose solution defines the same function. EvalPlus
    corrected MBPP solutions that disagree with their own task (2026-10-02: 605's primality test checked only the
    divisor 2). Returns (pool, number swapped); the input pool is not changed."""
    import copy
    plus = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            plus[int(r["task_id"])] = r["code"]
    out, swapped = dict(pool), 0
    for tid, entry in pool.items():
        code = plus.get(int(tid)) if int(tid) < 100000 else None
        # EvalPlus also changed some tasks' contract (454 returns a bool where MBPP's own tests expect the strings
        # 'Found a match!' and 'Not matched!'), so MBPP+'s solution replaces MBPP's only where it passes the
        # problem's own test assertions (found on the first re-score, 2026-10-02)
        if code and re.search(rf"\bdef\s+{re.escape(entry['fn'])}\s*\(", code) and passes_own_tests(code, entry):
            e = copy.deepcopy(entry)
            e["rec"]["code"] = code
            out[tid] = e
            swapped += 1
    return out, swapped


def passes_own_tests(code: str, entry: dict) -> bool:
    """Does this solution pass the problem's own `assert` lines (MBPP's test_list)?"""
    tests = entry.get("rec", {}).get("test_list") or []
    if not tests:
        return False
    g: dict = {"__builtins__": __builtins__}
    try:
        exec("import math, collections, itertools, functools, re, heapq, bisect, string\n"
             "from typing import List, Dict, Tuple, Set, Optional, Any\n", g)
        with deadline(5):
            exec(compile(code, "<reference-plus>", "exec"), g)        # noqa: S102  (EvalPlus's reference solution)
            for t in tests:
                exec(compile(t, "<test>", "exec"), g)                 # noqa: S102  (the problem's own assertion)
        return True
    except BaseException:                                           # noqa: BLE001  (an assertion, an error, a timeout)
        return False


def reference(rec: dict, fn: str):
    """The problem's own solution as a callable, or None when it will not run."""
    code = rec.get("code") or ""
    if not code.strip():
        return None
    # the corpus's own solutions assume the imports their site had: APPS solutions are LeetCode-shaped and
    # annotate with List and Dict, MBPP's use math and collections (2026-09-18)
    g: dict = {"__builtins__": __builtins__}
    try:
        exec("import math, collections, itertools, functools, re, heapq, bisect, string\n"
             "from typing import List, Dict, Tuple, Set, Optional, Any\n", g)
    except Exception:                                           # noqa: BLE001
        pass
    try:
        exec(compile(code, f"<{fn}>", "exec"), g)                # noqa: S102  (corpus reference solution)
    except Exception:                                           # noqa: BLE001
        return None
    f = g.get(fn)
    return f if callable(f) else None


def lazy_functions():
    """The laziest programs anyone could write, as callables over the arguments.

    AlphaVerus (arXiv:2412.06176, github.com/cmu-l3/alphaverus) calls this the
    **exploit model**: write the laziest program that satisfies the
    specification, and if it verifies, the specification is broken. They report
    that without this filter `assume(false)` snowballed across every program and
    progress plateaued.

    Enumerating the lazy programs is stronger than perturbing one output,
    because it asks whether an entire wrong *function* satisfies the spec rather
    than whether one wrong *answer* does. It needs no model and no prover: the
    interpreter evaluates the ensures with the lazy program's result in place of
    the real one.
    """
    def first(args):
        return args[0] if args else None

    return [
        ("constant zero", lambda args: 0),
        ("constant one", lambda args: 1),
        ("constant false", lambda args: False),
        ("constant true", lambda args: True),
        ("empty sequence", lambda args: ()),
        ("returns its first argument", first),
        ("first argument plus one",
         lambda args: first(args) + 1 if isinstance(first(args), int)
         and not isinstance(first(args), bool) else None),
        ("length of the first argument",
         lambda args: len(first(args)) if isinstance(first(args), tuple) else None),
        ("the larger of the first two",
         lambda args: max(args[0], args[1]) if len(args) > 1
         and all(isinstance(a, int) and not isinstance(a, bool) for a in args[:2]) else None),
        ("the first argument, reversed",
         lambda args: tuple(reversed(first(args))) if isinstance(first(args), tuple) else None),
    ]


def exploit(task: dict, entry: dict) -> dict:
    """Does a lazy program satisfy this specification and still fail the problem?

    A specification that a constant or an identity function satisfies has not
    described the problem, however many provers discharge it. Returns the first
    lazy program that gets away with it, or nothing. A lazy program no example rejects, wrong at one of them, that the
    interpreter had no steps to judge everywhere is neither: it is named under `exploit_unjudged`.
    """
    funs = interp.funs_of(task, task["body"])
    name = task["returns"][0]["name"]
    points = se.mark_characters(dict(entry, points=[dict(p) for p in entry.get("points", [])]))["points"]
    if not points:
        return {"exploited_by": None, "lazy_programs_tried": 0}
    tried = 0
    unknown = None
    for label, lazy in lazy_functions():
        tried += 1
        satisfied = disagreed = unjudged = 0
        for point in points:
            try:
                env, refusal = se.bind_point(task, point)
                if refusal:
                    satisfied = -1
                    break
                guess = lazy(list(env.values()))
                env[name] = se.result_value(task, guess, runtime=True)
                expected = se.expected_value(task, point)
            except (TypeError, KeyError, IndexError, ValueError, typed_values.Unreadable):
                satisfied = -1
                break
            inside = judge(task.get("requires", []), env, funs)[0]
            if inside is False:
                continue
            accepted = holds(task, env, funs)
            if accepted and inside is None:
                accepted = None                # the example may be inside
            if accepted is False:
                satisfied = -1
                break                          # the spec catches it, which is the point
            unjudged += accepted is None
            satisfied += 1
            disagreed += int(not typed_values.same_value(env[name], expected))
        if satisfied > 0 and disagreed > 0 and unjudged:
            unknown = unknown or label
        elif satisfied > 0 and disagreed > 0:
            # It satisfied the specification everywhere the precondition allowed
            # and still answered the problem wrongly at least once.
            return {"exploited_by": label, "lazy_programs_tried": tried,
                    "wrong_at_points": disagreed}
    return {"exploited_by": None, "lazy_programs_tried": tried, **({"exploit_unjudged": unknown} if unknown else {})}


def fits_type(v, ty) -> bool:
    """Whether the complete value reads at the declared type."""
    return typed_values.fits(v, ty)


def check_points(task: dict, entry: dict) -> dict:
    """Does the specification hold at the problem's OWN examples?

    Clover (arXiv 2310.17807, https://github.com/ChuyueSun/Clover) reduces
    correctness to consistency between three artifacts: the code, the docstring
    and the formal annotation, checking every pair. It reports 87% acceptance on
    correct instances with no false positives.

    This project already has two of those edges. The seven verifiers check code
    against annotation, and `check_task` above checks annotation against the
    problem by running its reference solution. The edge measured here is the one
    nobody was checking: the annotation against the problem's own assertions,
    which are ground-truth input/output pairs shipped with every problem.

    It needs no reference solution, no random draws and no language model, so it
    reaches the answers `check_task` must give up on: on 2026-09-20 that was 78
    of 149 in one arm, where the reference would not run or the drawn shapes did
    not fit. A specification false at an example the problem itself states is
    wrong, and no amount of proving can fix it.
    """
    funs = interp.funs_of(task, task["body"])
    name = task["returns"][0]["name"]
    held = failed = excluded = unjudged = 0
    skipped = Counter()
    first = None
    examples = [dict(p) for p in entry.get("points", [])]
    se.mark_characters(dict(entry, points=examples))
    for point in examples:
        env, refusal = se.bind_point(task, point)
        if refusal is not None:
            skipped[refusal.get("reason", refusal["verdict"])] += 1
            continue
        env[name] = se.expected_value(task, point)
        if len(env) != len(task["params"]) + 1:
            continue                       # duplicate parameter names collapsed the env
        inside = judge(task.get("requires", []), env, funs)[0]
        if inside is False:
            # NOT nothing: the problem supplied this input, and the
            # specification's own precondition refuses it. That is the
            # over-constrained failure mode, which vACT/Spec-Harness
            # (github.com/Mondego/vACT) is the one published artifact to
            # score, and which is invisible to every check that only asks
            # whether a spec is too weak. A spec that narrows the problem
            # makes correct programs unprovable rather than wrong.
            excluded += 1
            continue
        ok = judge(task.get("ensures", []), env, funs)[0] if inside else None
        if ok is None:
            unjudged += 1
        elif ok:
            held += 1
        else:
            failed += 1
            if first is None:
                first = {"args": [v for _k, v in point["args"]], "expected": point["expected"][1]}
    out = {"points_held": held, "points_failed": failed, "points_excluded": excluded}
    if skipped:
        out["points_skipped"] = dict(skipped)
    if unjudged:
        out["points_unjudged"] = unjudged
    if excluded and not held and not failed:
        out["over_constrained"] = True     # it refused every example it was given
    if first is not None:
        out["contradicts_example"] = first
    return out


def reference_tests(fn, entry: dict, task: dict) -> str:
    """Replay every example through the oracle with the argument shapes used on draws."""
    if fn is None:
        return "no reference"
    if not entry.get("points"):
        return "no examples extracted"
    positions, nested = string_positions(entry), nested_string_positions(entry)
    for point in se.mark_characters(dict(entry, points=[dict(p) for p in entry["points"]]))["points"]:
        try:
            kinds, args = zip(*point["args"]) if point["args"] else ((), ())
            typed = [i for i, k in enumerate(kinds) if typed_values.is_typed(k)]
            with deadline(2):
                got = fn(*python_arguments(copy.deepcopy(list(args)), positions, nested, typed))
            same = typed_values.same_value(se.result_value(task, got), se.expected_value(task, point))
        except typed_values.Unreadable:
            return "reference does not reproduce its tests"
        except Exception:
            return "reference does not run"
        if not same:
            return "reference does not reproduce its tests"
    return "pass"


def tested_reference(task: dict, entry: dict, oracle=None, tests_passed=None):
    """Check the corpus source or sandboxed oracle and its draw-time call convention."""
    if oracle is None:
        rec = entry.get("rec", {})
        oracle = reference(rec, entry["fn"])
        if oracle and rec.get("test_list"):
            tests_passed = passes_own_tests(rec["code"], entry)
    elif entry.get("rec", {}).get("test_list") and tests_passed is None:
        return oracle, "reference tests unchecked"
    if tests_passed is False:
        return oracle, "reference does not reproduce its tests"
    return oracle, reference_tests(oracle, entry, task)


def comparison(task: dict, entry: dict, n: int, rnd: random.Random, *, oracle=None, tests_passed=None, evidence=None) -> dict:
    """Collect the independent evidence used for admission, including failures at supplied examples."""
    points = check_points(task, entry)
    result = dict(points, points_total=len(entry.get("points", [])), **exploit(task, entry))
    if oracle is None:
        result["reference_input"] = reference_input(entry)
    oracle, tested = tested_reference(task, entry, oracle, tests_passed)
    result["reference_tests"] = tested
    if tested != "pass":
        return dict(result, status=tested)
    return dict(result, **check_task(task, entry, n, rnd, oracle=oracle, evidence=evidence))


def check_task(task: dict, entry: dict, n: int, rnd: random.Random, oracle=None, drawer=None, *, evidence=None,
               wrong: bool = True) -> dict:
    """One task against its problem's solution: how many draws agreed, and the first that did not.

    `oracle`, when given, is called in place of the problem's reference solution, with the same
    arguments (t/spec_gate.py passes a sandboxed Python function the model itself wrote: Clover's
    doc2code edge, arXiv:2310.17807, which compares two artifacts by their outputs on inputs).
    Nothing else changes: the draws, the mutants and the statuses are the reference check's.

    `drawer`, when given, makes the inputs in place of `draw` (`draw_beyond`: the same check on inputs
    larger than the examples). Without it every draw is the one it has always been. `wrong` is off where only the
    solution's own answers are to be asked about."""
    draw_one = drawer or draw
    fn = oracle if oracle is not None else reference(entry["rec"], entry["fn"])
    if fn is None:
        return {"status": "no reference"}
    if not entry.get("points"):
        return {"status": "no examples extracted"}
    arity = entry.get("arity") or []        # t/verify_py.py `entry_for`, from the person's annotations; no other entry has it
    if arity:
        draw_one = _fixed_lengths(draw_one)
    if evidence is not None:
        draw_one = evidence.drawer(draw_one)
        fn = evidence.oracle(fn)
    kinds = [k for k, _v in entry["points"][0]["args"]]
    if len(kinds) != len(task["params"]):
        return {"status": "arity differs from the problem"}
    # 2026-10-01 (t/PREDICT-2026-10-01-spec-check-inputs.md): every draw is shaped like ONE example,
    # and until now that was always the problem's first assertion. MBPP 67 (bell_number) tests
    # n = 2, 10 and 56; every draw fell in [0, 4], and a lookup-table answer that is wrong for every
    # n from 11 to 55 read "agrees on 100 draws". EvalPlus seeds its input generation with ALL of
    # a problem's inputs and mutates a random one each time (gen/__init__.py `seed_pool`,
    # gen/mut_gen.py `random.choice(self.seed_pool)`); so does this, over the points whose kinds
    # match the first point's.
    seeds = shapes(entry)
    positions = string_positions(entry)
    nested = nested_string_positions(entry)
    # Typed literal arguments retain their Python shape when passed to the reference.
    typed = [i for i, k in enumerate(kinds) if typed_values.is_typed(k)]
    dts = typed_values.datatypes_of(task)
    funs = interp.funs_of(task, task["body"])
    agreed = 0
    # 2026-10-01 (t/PREDICT-2026-10-01-spec-check-coverage.md): one draw the reference could not
    # finish, or whose result t cannot represent, used to end the whole check, and the answer was
    # then never counted. EvalPlus drops such an input and goes on (gen/util/__init__.py,
    # trusted_check_exec); so does this, counting what it dropped. A check stops early after
    # MAX_REFERENCE_TIMEOUTS draws the reference did not finish, so one task costs seconds.
    skipped = Counter()
    rejected = accepted = 0            # the completeness half: wrong outputs the ensures catches
    weak_witness = None
    # 2026-10-01: the mutants above are wrong outputs NEAR the right one, so a specification that
    # never ties the result to the input ("r is one of these eleven numbers") rejects most of them.
    # nl2postcond (arXiv:2310.01831) measures completeness against the outputs of whole buggy
    # programs; the simplest buggy program answers a different question. So the solution's answers
    # to the last CROSS_PER_DRAW earlier draws, where they differ from this one's, are put to the
    # ensures as wrong answers for this input, and counted apart (`cross_completeness`).
    answered = []
    cross_rejected = cross_accepted = cross_unjudged = 0
    cross_witness = None
    # 2026-10-01: inputs the solution answers and the task's `requires` excludes. They say nothing
    # about the `ensures`, and they were not counted, so a task whose `requires` admits little more
    # than the problem's own examples read "agrees" on the few draws that landed inside. Counted
    # now and reported (`outside_requires`); t/spec_gate.py decides on it, this check does not.
    outside = unjudged = 0
    # The fourth quadrant. vACT's four-way split (arXiv:2604.00280) wants inputs
    # the problem REJECTS, and this corpus ships none, which is why
    # spec_scorecard.py has printed "pre-completeness NOT MEASURED" since it was
    # written. It does not need shipped negatives: the problem's own reference
    # solution is the oracle for the problem's DOMAIN exactly as it is already
    # the oracle for its outputs. An input the reference refuses to compute is
    # an input the problem does not define, and a requires that still admits it
    # is claiming ground the problem never gave it.
    #
    # This is the admissibility half of the admissibility / soundness /
    # uniqueness triad that property-based spec validation uses (VERINA
    # arXiv:2505.23135, CLEVER arXiv:2505.13938), where the same three cheap
    # random checks found underspecification in about 10% of specifications.
    # The signal was already being computed in the loop below and thrown away.
    #
    # AUDITED BEFORE IT WAS BELIEVED, and the first version was wrong. On the
    # 27B set, 97 answers produced domain probes and **54 of them came from a
    # reference that never succeeded on any draw at all**: t represents a string
    # as a sequence of ints, the corpus's Python solution wants a `str`, and
    # every call raises TypeError. Those refusals say nothing about the
    # specification, only that the harness cannot hand this problem a value it
    # accepts. Counting them scored a confident 0.000 on exactly the answers the
    # instrument cannot evaluate at all, which is the false precision this
    # project refuses everywhere else. The probes are therefore only reported
    # when the reference is known to RUN on this problem.
    unjudged_mutants = 0
    domain_probes = domain_admitted = 0
    no_answer = 0                      # inputs the requires admits and the oracle gave no answer to, in any way

    def admitted(env) -> bool | None:
        """Does the `requires` admit this input? None where it has no value or was not judged."""
        return judge(task.get("requires", []), env, funs)[0]
    reference_ran = 0                  # draws where the reference returned a value
    domain_witness = None
    for _ in range(n):
        if skipped["reference did not finish"] >= MAX_REFERENCE_TIMEOUTS:
            break
        examples = seeds[0] if len(seeds) == 1 else rnd.choice(seeds)
        args = [draw_one(k, rnd, ex, strings=i in nested, **({"arity": arity[i]} if arity else {}))
                for i, (k, ex) in enumerate(zip(kinds, examples))]
        if any(a is None for i, a in enumerate(args) if i not in typed) or any(a is typed_values.NO_VALUE for a in args):
            return {"status": f"cannot draw {kinds}"}
        try:
            env = bound_inputs(task["params"], args, positions, datatypes=dts, kinds=kinds)
        except typed_values.Unreadable:
            skipped["input has no t value"] += 1
            continue
        try:
            with deadline(5):
                out = fn(*python_arguments(copy.deepcopy(args), positions, nested, typed))   # a deep copy shields the draw from a mutating reference
        except Timeout:
            skipped["reference did not finish"] += 1
            no_answer += admitted(env) is True
            continue
        except Exception:                                       # noqa: BLE001
            # The reference refuses this input, so the problem does not define
            # it. Does the specification exclude it too? A requires that admits
            # it is incomplete on the input side. Timeouts are handled above and
            # deliberately do not reach here: not finishing is a different
            # failure from not being defined.
            admits = admitted(env)
            if admits is None:
                continue                     # undefined on this input is a rejection by refusal
            domain_probes += 1
            if admits:
                no_answer += 1
                domain_admitted += 1
                if domain_witness is None:
                    domain_witness = {"args": args, "reference_raised": True}
            continue
        reference_ran += 1
        try:
            env[task["returns"][0]["name"]] = se.result_value(task, out)
        except (TypeError, typed_values.Unreadable):
            skipped["reference result has no t value"] += 1
            no_answer += admitted(env) is True
            continue
        inside = admitted(env)
        if inside is False:
            outside += 1                                        # outside the precondition, says nothing
            continue
        agrees, bad, _no_value = judge(task.get("ensures", []), env, funs) if inside else (None, None, False)
        if agrees is None:
            unjudged += 1
            continue
        if not agrees:
            return {"status": "disagrees", "ensures": bad, "args": args,
                    "reference_said": out, "agreed_before": agreed}
        agreed += 1
        if not wrong:
            continue
        # The ensures is true of the right answer. Is it also true of a wrong
        # one? Nothing else in this project asks, and a specification that
        # cannot tell them apart is what the proven-but-wrong column is made of.
        for mutant in wrong_answers(env[task["returns"][0]["name"]], dts,
                                    task["returns"][0]["type"]):
            probe = dict(env)
            probe[task["returns"][0]["name"]] = mutant
            verdict = holds(task, probe, funs)   # undefined on a wrong answer is a rejection by refusal
            if verdict is None:
                unjudged_mutants += 1
            elif verdict:
                accepted += 1
                if weak_witness is None:
                    weak_witness = {"args": args, "reference_said": out, "also_accepts": mutant}
            else:
                rejected += 1
        right = env[task["returns"][0]["name"]]
        for other_args, other_out, other in answered[-CROSS_PER_DRAW:]:
            if typed_values.same_value(other, right):
                continue                   # the same answer is not a wrong one here
            probe = dict(env)
            probe[task["returns"][0]["name"]] = other
            verdict = holds(task, probe, funs, undefined="no value")
            if verdict == "no value":
                continue                   # not counted: the contract need not speak of another input's answer
            if verdict is None:
                cross_unjudged += 1
            elif verdict:
                cross_accepted += 1
                if cross_witness is None:
                    cross_witness = {"args": args, "reference_said": out, "also_accepts": other_out,
                                     "which_is_the_answer_for": other_args}
            else:
                cross_rejected += 1
        answered.append((args, out, right))
    status = ("agrees" if agreed else
              "reference result has no t value" if skipped["reference result has no t value"] else
              "reference did not finish" if skipped["reference did not finish"] else
              "input has no t value" if skipped["input has no t value"] else "no valid draws")
    result = {"status": status, "draws": agreed, "outside_requires": outside, "unjudged_draws": unjudged}
    if any(skipped.values()):
        result["skipped"] = {k: v for k, v in skipped.items() if v}
    if rejected or accepted:
        # Reported, never silently turned into a failure: a problem with more
        # than one right answer can accept a mutated output legitimately, so
        # this is evidence with a witness attached, for a human or a later gate.
        result.update(mutants_rejected=rejected, mutants_accepted=accepted,
                      completeness=round(rejected / (rejected + accepted), 3),
                      weak=accepted > 0)
        if weak_witness is not None:
            result["weak_witness"] = weak_witness
    if unjudged_mutants:
        result["mutants_unjudged"] = unjudged_mutants
    if cross_unjudged:
        result["cross_unjudged"] = cross_unjudged
    if no_answer:
        # inputs the requires admits and the oracle did not answer: it raised, did not finish, or gave no value of the type
        result["oracle_refused_admitted"] = no_answer
    if cross_rejected or cross_accepted:
        result.update(cross_rejected=cross_rejected, cross_accepted=cross_accepted,
                      cross_completeness=round(cross_rejected / (cross_rejected + cross_accepted), 3))
        if cross_witness is not None:
            result["cross_witness"] = cross_witness
    if domain_probes and not reference_ran:
        # The reference refused every draw, so this problem has no measurable
        # domain boundary here and the refusals are the harness's, not the
        # specification's. Said out loud rather than dropped.
        result["pre_completeness_unmeasurable"] = "reference never ran"
    if domain_probes and reference_ran:
        # Evidence with a witness, never an automatic failure, for the same
        # reason the output half is: a problem can legitimately be total, and a
        # reference that raises can be a bug in the reference rather than a
        # boundary of the problem. A human or a later gate decides.
        result.update(domain_probes=domain_probes, domain_admitted=domain_admitted,
                      reference_ran=reference_ran,
                      pre_completeness=round(1 - domain_admitted / domain_probes, 3),
                      pre_incomplete=domain_admitted > 0)
        if domain_witness is not None:
            result["domain_witness"] = domain_witness
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("tags", nargs="*")
    ap.add_argument("--pool", default="v4")
    ap.add_argument("--n", type=int, default=200)
    ap.add_argument("--only", choices=["clean", "all"], default="clean")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--per-task-seed", action="store_true",
                    help="each task's own generator, seeded from the task's sha256 (verdicts independent of the run)")
    ap.add_argument("--reference-plus", type=Path, default=None,
                    help="MBPP+ rows (JSONL): use EvalPlus's corrected solution where it has the problem")
    ap.add_argument("--out", type=Path, default=HERE / "SPEC-CHECK-2026-09-18.md")
    a = ap.parse_args()
    if a.n < 1:
        ap.error("--n must be positive")
    pool = se.pool(a.pool)
    if a.reference_plus:
        pool, swapped = with_reference_plus(pool, a.reference_plus)
        print(f"spec_check: MBPP+ references in place of the original for {swapped} problems", flush=True)
    # ONE generator, threaded through every task in order, so task N's arguments
    # depend on tasks 1..N-1. That is what makes `--seed 1` reproduce a report
    # exactly, and it is also why this loop cannot be parallelized for speed:
    # any concurrency changes the draw order and therefore the verdicts, and
    # this file's output is cited evidence (t/SPEC-CHECK-*.md, the README's
    # 650-answer figure, and t/out/spec-disagree.json, which the training gate
    # reads). Considered and rejected on 2026-09-20.
    #
    # The safe route, if the runtime ever matters: seed per task from the task's
    # own sha256 instead of sharing this generator, which makes tasks
    # independent and parallelizable. That is a change to the instrument, not an
    # optimization of it -- every existing report would have to be regenerated
    # and the change registered before anyone compares old numbers with new.
    rnd = random.Random(a.seed)
    # --per-task-seed (2026-10-03, the remedy named above): each task draws from its own generator, seeded from the
    # run's seed and the task's sha256, so its verdict no longer depends on which tasks were checked before it
    # (between two runs of the same answers six verdicts flipped). A different instrument: its reports are not
    # compared with the shared-generator ones.
    root = HERE / "out" / "spec-experiment"
    out_path = HERE / "out" / "spec-disagree.json"
    try:
        prev = json.loads(out_path.read_text())
    except (OSError, ValueError):
        prev = {}
    tags = a.tags or sorted(p.name for p in root.glob("*") if (p / "kernels.md").exists())
    rows, tally = [], {"agrees": 0, "disagrees": 0, "other": 0}
    for tag in tags:
        d = root / tag
        cols, cells = se.parse_kernel_table(d / "kernels.md")
        try:
            extracted = json.loads((d / "extract.json").read_text())
        except (OSError, ValueError):
            extracted = {}
        try:
            tests = {v.get("name"): v.get("overall") for v in json.loads((d / "tests.json").read_text()).values()}
        except (OSError, ValueError):
            tests = {}
        for name, row in cells.items():
            clean = (tests.get(name) == "pass"
                     and all(row.get(k) == "verified / refuted" for k in KERNELS))       # not `... (FLAKED)`
            if a.only == "clean" and not clean:
                continue
            path = d / "tasks" / f"{name}.json"
            if not path.exists():
                continue
            task = harness.load(path)
            try:
                tid = problem_id(name, extracted)
                entry = pool.get(tid)
                trnd = random.Random(f"{a.seed}:{task_sha256(task)}") if a.per_task_seed else rnd
                r = (comparison(task, entry, a.n, trnd) if entry is not None
                     else {"status": "problem not in pool"})
                if r.get("status") == "agrees":
                    # 2026-10-05: the same check on inputs larger than the examples, from the task's own generator
                    # (no draw above moves); t/score_levels.py --larger reads it (larger_reason). A failure to
                    # measure is recorded and never ends the run or changes the verdict above.
                    try:
                        r["larger"] = larger_inputs(task, entry, f"{a.seed}:{task_sha256(task)}")
                    except Exception as e:                      # noqa: BLE001
                        r["larger"] = {"status": f"not measured ({type(e).__name__})"}
            except ValueError as e:
                tid = None
                r = {"status": "problem mapping refused", "reason": str(e)}
            try:
                sha = task_sha256(task)
            except Exception as e:                              # noqa: BLE001
                # An answer written before a word became a keyword of the surface syntax (`card`,
                # 2026-10-01, in a train-side set) no longer prints, so it has no identity to bind
                # a verdict to. It is not a valid program today: recorded, never admitted, and the
                # other answers are still checked (the run used to end here with a traceback).
                r, sha = {"status": "task no longer prints", "reason": f"{type(e).__name__}: {e}"}, None
            prior = (prev.get("results") or {}).get(f"{tag}/{name}") or {}
            if (r.get("status") == "agrees" and sha and prior.get("task_sha256") == sha
                    and prior.get("reference_input") != r.get("reference_input")):
                # Replay stored counterexamples when their oracle identity is missing or changes.
                for sample in (prior, prior.get("larger") or {}):
                    if sample.get("status") != "disagrees":
                        if sample.get("status") == NOT_REPLAYED:
                            r["status"] = NOT_REPLAYED
                            break
                        continue
                    args = saved_arguments(sample, entry)
                    if args is None:
                        r["status"] = NOT_REPLAYED
                        break
                    values = iter(args)
                    witness = check_task(task, entry, 1, random.Random(0), drawer=lambda *a, **kw: next(values))
                    if witness["status"] == "disagrees":
                        r.update(witness)
                        break
                    if witness["status"] not in ("agrees", "no valid draws") or witness.get("unjudged_draws"):
                        r["status"] = NOT_REPLAYED        # nothing was compared at that input
                        break
            r.update(task_id=tid, task_sha256=sha, pool=a.pool,
                     seed=a.seed, attempts=a.n)
            key = "agrees" if r["status"] == "agrees" else ("disagrees" if r["status"] == "disagrees" else "other")
            tally[key] += 1
            rows.append((tag, name, r))
            if key == "disagrees":
                print(f"DISAGREES {tag}/{name}: ensures[{r['ensures']}] is false at args={r['args']}, "
                      f"the problem's solution answers {r['reference_said']!r}")
    print(f"\n{sum(tally.values())} tasks checked against their problem's own solution, {a.n} draws each: "
          f"{tally['agrees']} agree, {tally['disagrees']} disagree, {tally['other']} could not be checked")
    # A tag that produced no rows was NOT checked, whatever the command asked for,
    # and it must not enter the cumulative "tags" list below. This is the same
    # failure CORRECTIONS.md records for score_heldout.py, in a second place: on
    # 2026-09-20 two runs named 42 tags, five of them arms graded on the v3
    # held-out split, and asked for --pool v5. Every answer in those five was
    # skipped for being outside the pool, both runs reported the same counts as
    # the 37-tag run before them, and all five were still recorded as checked --
    # so the README's "3 against 2 after the specification check" had no evidence
    # in the tree for a day. Silence about a tag now says nothing about it.
    empty = [t for t in tags if t not in {tag for tag, _n, _r in rows}]
    if empty:
        # INVENTED, and the search that says so is recorded rather than implied.
        # No paper was found covering this case in program verification. The
        # nearest prior art is in supply-chain provenance, where SLSA draws the
        # same line between a manifest, which lists what claims to be present, and
        # a signed attestation, which asserts what a pipeline actually consumed --
        # and notes that confirming each input met its requirements "is the piece
        # that doesn't exist yet, and this is the step most pipelines skip"
        # (slsa.dev/spec/v1.0/verifying-artifacts). The cumulative "tags" list here
        # is the manifest and the "results" rows are the attestation, and they had
        # drifted apart by 30 tags. The in-repo precedent is CORRECTIONS.md's first
        # entry, the same mistake in score_heldout.py.
        #
        # Say only what is established. Reaching the checker needs a kernels.md,
        # a tasks/<name>.json, and -- under --only clean -- a row whose tests pass
        # AND whose seven kernels all read verified / refuted. A task id outside
        # the pool is NOT one of the reasons: that case still writes a row, with
        # status "problem not in pool". Naming a cause this loop cannot tell apart
        # would be a false verdict, which is the one thing this file must not emit.
        print(f"\nNOT CHECKED, no answer of theirs reached the checker under --only {a.only}: "
              f"{', '.join(empty)}")
        print("  Left out of the checked list, because a tag nothing was checked for must not "
              "read as a tag that passed. Look for a missing kernels.md or tasks/ directory, "
              "no row that is both test-passing and clean in all seven, or a pool the arm was "
              "not graded against.")
    lines = ["# Specifications against the problems' own solutions, 2026-09-18", "",
             f"`python3 t/spec_check.py --pool {a.pool} --n {a.n} --only {a.only}`, seed {a.seed}. Each task's",
             "`ensures` is evaluated with the problem's reference solution supplying the result, on random",
             "arguments of the shapes the problem's own assertions use. A disagreement is a specification the",
             "seven proof systems proved and the twin rule accepted that does not say what the problem asked.", "",
             f"- checked: {sum(tally.values())}", f"- agree on every draw: {tally['agrees']}",
             f"- disagree: {tally['disagrees']}", f"- could not be checked: {tally['other']}", ""]
    for tag, name, r in rows:
        if r["status"] == "disagrees":
            lines.append(f"- `{tag}/{name}`: ensures[{r['ensures']}] false at `{r['args']}`, "
                         f"the problem's solution answers `{r['reference_said']!r}`")
    a.out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    # machine-readable, so loop_dataset.py can keep these out of a pool and preflight.py can count them
    # the program itself, not only its name: two tags can answer the same problem, and only the answer whose
    # specification disagrees must be kept out of a pool (2026-09-18)
    disagree, texts = [], {}
    for tag, name, r in rows:
        if r["status"] != "disagrees":
            continue
        disagree.append(f"{tag}/{name}")
        try:
            texts[f"{tag}/{name}"] = surface.print_task(
                harness.load(root / tag / "tasks" / f"{name}.json")).strip()
        except (OSError, ValueError):
            pass
    # Merge rather than overwrite, and record WHICH tags were checked. Without that list a reader cannot tell
    # "this answer set was checked and nothing disagreed" from "nobody ever checked this answer set", and
    # score_heldout.py was silently reading the second as the first: every tag absent from the disagreement
    # list scored full marks in its "clean, spec checked" column, checked or not (2026-09-19).
    checked_tags = sorted(set(prev.get("tags", [])) | ({tag for tag, _n, _r in rows} & set(tags)))
    from spec_gate import export_result           # imported here: spec_gate imports this module
    # A witness JSON would change (a map's int keys come back as text) or refuse (a set) is named as omitted.
    results = {f"{tag}/{name}": save_arguments(result, export_result(result)) for tag, name, result in rows}
    results = keep_witnesses(prev.get("results") or {}, results)     # an earlier counterexample on the same task stands
    kept = [k for k, r in results.items() if r.get("kept_from_an_earlier_check") and r["status"] == "disagrees"]
    disagree = sorted(set(disagree) | set(kept))
    texts.update({k: v for k, v in (prev.get("programs") or {}).items() if k in kept and k not in texts})
    keep = [x for x in prev.get("disagree", []) if x not in results]
    keep_texts = {k: v for k, v in (prev.get("programs") or {}).items()
                  if k not in results}
    updated = {**prev, "checked": int(prev.get("checked", 0)) + sum(tally.values()),
               "tags": checked_tags, "disagree": sorted(keep + disagree),
               "programs": {**keep_texts, **texts},
               "results": {**prev.get("results", {}), **results},
               "runs": [*prev.get("runs", []),
                        {"tags": tags, "pool": a.pool, "seed": a.seed, "attempts": a.n,
                         "only": a.only, "counts": tally, "checked_nothing": empty,
                         "when": datetime.datetime.now(datetime.timezone.utc).isoformat()}]}
    temp = out_path.with_suffix(".tmp")
    temp.write_text(json.dumps(updated, indent=1) + "\n", encoding="utf-8")
    temp.replace(out_path)
    # relative_to raises when --out is outside the repository or given as a
    # relative path from elsewhere, which failed a run on 2026-09-19 AFTER the
    # report had been written: the work was done and the command still exited
    # nonzero. Report the path we can, never crash on the way out.
    try:
        shown = a.out.resolve().relative_to(HERE.parent)
    except ValueError:
        shown = a.out.resolve()
    print(f"written to {shown}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
