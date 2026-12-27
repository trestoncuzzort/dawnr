"""Plain-python tests for ROADMAP 13.4, framac-axiom (2026-09-11):
lower_framac.py withholds the definition of a spec function a "measure"
witness names (harness.real_witness/interp.MeasureViolation), emitting a
bare ACSL declaration instead of the recursive `logic ... = ...` WP would
otherwise assume as an inconsistent axiom (`g(n) = g(n) + 1` at
`decreases 0` has no solution). See lower_framac.py's `spec_fun_acsl`
docstring and the module docstring's "THE WITHHELD-DEFINITION
CERTIFICATE" note for the full argument; this file measures it through
the real pipeline (fuzz_lower.py's committed probes and t/tasks), not a
reimplementation of any of it.

Run as: cd <repo>/t && python3 test_framac_measure_axiom.py

MEASURED 2026-09-11 by `python3 t/test_framac_measure_axiom.py`: see the
printed summary line for the exact pass/fail count this run produced.
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import check_wf                      # noqa: E402
import harness                       # noqa: E402
import fuzz_lower as fz              # noqa: E402
import lower_framac                  # noqa: E402
import spec_experiment               # noqa: E402
import surface                       # noqa: E402
import tasks_io                      # noqa: E402

UNIT_TESTS = []


def test(fn):
    UNIT_TESTS.append(fn)
    globals()["test_" + fn.__name__] = fn        # the name pytest collects (pytest.ini)
    return fn


def _refutes(caller, callee):
    """The certificate's assertion: the rule a call must keep, false at these two measures."""
    return (f"assert t_refutation_certificate: !(\\let t_refutation_clause = ((({caller} >= 0) && "
            f"({callee} < {caller}))); t_refutation_clause);")


def _probe(name):
    p = next(t for t in fz.probes() if t["name"] == name)
    return {k: v for k, v in p.items() if not k.startswith("_")}


@test
def declares_g_without_a_body_for_badrec():
    """fz_p_badrec's `g` gets a bare declaration (no `=`, no `g`-terminates
    lemma) in the real lowering; the task's own function (`fz_p_badrec_t`)
    and its `requires`/`ensures` are unaffected."""
    task = _probe("fz_p_badrec")
    w = harness.real_witness(task)
    assert w is not None and w.get("_kind") == "measure", w
    src = lower_framac.lower(task, task["body"], witness=w)
    assert "logic integer g(integer n);" in src, src
    assert "logic integer g(integer n) =" not in src, src
    assert "g_terminates" not in src, src
    assert "ensures (\\result == g(n));" in src, src


@test
def declares_g_without_a_body_for_badrec2():
    """Same shape, badrec2's increasing-measure variant."""
    task = _probe("fz_p_badrec2")
    w = harness.real_witness(task)
    assert w is not None and w.get("_kind") == "measure", w
    src = lower_framac.lower(task, task["body"], witness=w)
    assert "logic integer g(integer n);" in src, src
    assert "logic integer g(integer n) =" not in src, src
    assert "g_terminates" not in src, src


@test
def badvariant_has_no_spec_fun_to_withhold():
    """fz_p_badvariant's measure witness names a LOOP (`_site` becomes an
    int index, not a spec_fun name, in harness.py before this file ever
    sees it), so nothing here withholds anything for it -- confirmed by
    running the actual lowering rather than assumed from the shape."""
    task = _probe("fz_p_badvariant")
    w = harness.real_witness(task)
    assert w is not None and w.get("_kind") == "measure", w
    assert not isinstance(w.get("_site"), str), w
    src = lower_framac.lower(task, task["body"], witness=w)
    assert "logic" not in src        # no spec_funs on this task at all


@test
def certificate_still_refutes_with_the_definition_withheld():
    """The certificate function (the ground `caller_measure`/
    `callee_measure` comparison) is still emitted after the definition is
    withheld -- withholding the axiom does not withhold the proof
    obligation the witness itself grounds."""
    task = _probe("fz_p_badrec")
    w = harness.real_witness(task)
    src = lower_framac.lower(task, task["body"], witness=w)
    assert "t_refutation_certificate" in src, src
    # since 66be29b4 the clause has a name, so that Frama-C keeps the negation in sight
    assert _refutes(0, 0) in src, src


# What a measure witness may certify, on tasks of two specification functions: `g` breaks its measure or has none, `h` is
# in order. (requires, spec functions, ensures)
GOOD_H = "spec fun h(n: int): int\n  decreases n\n= if n <= 0 then 0 else h(n - 1)\n"
BAD_G = "spec fun g(n: int): int\n  decreases {}\n= if n <= 0 then 0 else g({})\n"


def _task(funs, ensures, body="r := 0;"):
    task = surface.parse("t 1\ntask q(n: int) returns (r: int)\n  requires n >= 0\n"
                         f"  ensures {ensures}\n{funs}{{\n  {body}\n}}\n")
    assert check_wf.check_wf(task) == []
    return task


def _certified(task, **witness):
    w = {"n": 1, "_kind": "measure", "_caller_measure": 1, "_callee_measure": 1, **witness}
    return "t_refutation_certificate" in lower_framac.lower(task, task["body"], witness=w)


@test
def a_wrong_measure_is_certified_beside_a_right_one():
    """The witness names the function whose measure breaks, first or second
    of the two, and only that one's definition is withheld."""
    for measure, arg in (("0", "n - 1"), ("n", "n"), ("n", "n + 1"), ("0 - n", "n - 1")):
        g = BAD_G.format(measure, arg)
        for funs in (g + GOOD_H, GOOD_H + g):
            task = _task(funs, "g(n) == g(n) and h(n) == h(n)")
            w = harness.real_witness(task)
            assert w is not None and (w["_kind"], w["_site"]) == ("measure", "g"), (measure, arg, w)
            src = lower_framac.lower(task, task["body"], witness=w)
            assert _refutes(*(lower_framac._int_lit(w[k]) for k in ("_caller_measure", "_callee_measure"))) in src, src
            assert "logic integer g(integer n);" in src and "logic integer h(integer n) =" in src, src


@test
def a_right_measure_gives_no_witness_and_no_certificate():
    """Two functions in order, nested calls and a call of the other one
    between: nothing breaks, so nothing is refuted."""
    funs = GOOD_H + "spec fun g(n: int): int\n  decreases n\n= if n <= 0 then 0 else g(h(n - 1)) + h(n + 5)\n"
    task = _task(funs, "r == 0 or g(n) == h(n)")
    w = harness.real_witness(task)
    assert w is None, w
    assert "t_refutation_certificate" not in lower_framac.lower(task, task["body"], witness=w)


@test
def a_wrong_measure_the_task_never_uses_is_no_witness():
    """`g` breaks its measure and nothing calls it."""
    task = _task(BAD_G.format("0", "n - 1") + GOOD_H, "h(n) == h(n)")
    assert harness.real_witness(task) is None


@test
def a_measure_somewhere_else_does_not_certify_the_site_named():
    """A witness is certified by the measure of the site it names and by no
    other: not by another function's, a loop's or the task's own."""
    flat = "spec fun f(n: int): int = n + 1\n"
    loop = ("var i: int := 0; while i < n invariant 0 <= i and i <= n decreases n - i { i := i + 1; } r := 0;")
    calls_f = flat + GOOD_H.replace("h(n - 1)", "h(n - 1) + f(n)")
    two = _task(calls_f, "f(n) == f(n) and h(n) == h(n)")
    looped = _task(calls_f, "f(n) == f(n) and h(n) == h(n)", loop)
    for task in (two, looped):
        assert not _certified(task, _site="f")                    # no measure, beside a function and a loop with one
        assert not _certified(task, _site="missing")
        assert _certified(task, _site="h")                        # the control: the site has one
    assert _certified(looped, _site=0) and not _certified(two, _site=0)          # a loop's, and there is no loop
    own = {**two, "decreases": {"var": "n"}}
    assert _certified(own, _site="q") and not _certified(own, _site=0) and not _certified(own, _site="f")
    once = _task("spec fun f(n: int): int\n  decreases n\n= n + 1\n", "f(n) == f(n)")
    assert not _certified(once, _site="f")                        # a measure, and no call it could be broken at


@test
def committed_recursive_tasks_are_byte_identical():
    """Every committed task in t/tasks with a spec_fun (none of them has a
    measure witness: each is a correct, verified program) lowers to the
    EXACT same source as `lower()` with no witness at all -- the
    withholding path is reached only through a "measure"-kind witness,
    never merely through having a spec_fun."""
    taskdir = HERE / "tasks"
    names = sorted(p.stem for p in taskdir.glob("*.t"))
    # Every file there is read, so a new task is seen without a change here.
    # What must not happen is a silent shrink of what "every committed
    # task" means: each task t/AGREEMENT.md records is among them. (Until
    # 2026-12-27 the count was pinned at 35 for that, and failed from the
    # next task on.)
    _cols, recorded = spec_experiment.parse_kernel_table(HERE / "AGREEMENT.md")
    assert recorded and set(recorded) <= set(names), sorted(set(recorded) - set(names))
    checked_a_spec_fun_task = False
    for name in names:
        task = tasks_io.load_task(taskdir / f"{name}.t")
        try:
            w = harness.real_witness(task)
        except Exception:
            w = None
        assert w is None, f"{name}: unexpected witness on a committed task: {w}"
        if task.get("spec_funs"):
            checked_a_spec_fun_task = True
        try:
            with_witness_arg = lower_framac.lower(task, task["body"], witness=w)
        except NotImplementedError:
            continue                 # this file's own named abstains (unrelated)
        without_witness_arg = lower_framac.lower(task, task["body"])
        assert with_witness_arg == without_witness_arg, name
    assert checked_a_spec_fun_task, "no committed task with a spec_fun was checked"


def main() -> int:
    passed, failed = 0, 0
    for fn in UNIT_TESTS:
        try:
            fn()
        except AssertionError as e:
            failed += 1
            print(f"{fn.__name__}: FAIL: {e}")
        except Exception:                                    # noqa: BLE001
            failed += 1
            print(f"{fn.__name__}: ERROR")
            traceback.print_exc()
        else:
            passed += 1
            print(f"{fn.__name__}: pass")
    print(f"test_framac_measure_axiom: {passed} passed, {failed} failed "
          f"of {len(UNIT_TESTS)}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
