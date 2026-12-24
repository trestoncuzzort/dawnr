"""The Frama-C adapter's solver handling, checked without a prover.

Three things. The adapter hands Why3 its own description of alt-ergo, so a version string Why3 cannot parse no
longer selects a file format the solver cannot read. A check the solver gave no answer on is never counted as
passed. A definedness predicate that recurses carries the same termination lemmas as its spec function.

The report entries below are what Frama-C writes for a smoke goal the solver could not read, a goal it could not
read, and a smoke goal that was proved (doomed).
"""
from __future__ import annotations

import shutil
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from verifiers import framac as f

ALT = "/opt/x/bin/alt-ergo"
PLAIN = "int one(void) { return 1; }\n"
RECURSIVE = r"""/*@ lemma z_terminates_1: \forall integer n; !(n <= 0) ==> n - 1 >= 0 && n - 1 < n; */
/*@ logic integer z(integer n) = n <= 0 ? 0 : z(n - 1); */
int one(void) { return 1; }
"""


def _entry(goal, fn, smoke=False, passed=True, verdict="valid"):
    return dict(goal=f.GOAL_PREFIX + goal, property=goal, function=fn, smoke=smoke, passed=passed, verdict=verdict)


MAIN_OK = [_entry("one_ensures", "one"),
           _entry("one_wp_smoke_default_requires", "one", smoke=True, verdict="timeout")]
UNREAD_SMOKE = _entry("one_wp_smoke_dead_code_s6", "one", smoke=True, verdict="failed")
PROBES = [_entry(f"t_vacuity_probe_{s}_0_wp_smoke_default_requires", f"t_vacuity_probe_{s}_0", smoke=True,
                 verdict="timeout") for s in ("pos", "neg")]
ALL_PROVED = "[wp] Proved goals: 2 / 2\n  Smoke Tests: 1 / 1\n"


# A run of a six-line array loop whose goal files the solver could not parse, trimmed to what the adapter reads.
RECORDED_OUT = """[wp] [Failure] typed_nat_z_ensures (Qed 5ms) (Alt-Ergo)
[wp] Proved goals:   13 / 16
  Alt-Ergo :       3
  Failed:          5
  Smoke Tests:     3 / 3
"""
RECORDED = [_entry("z_wp_smoke_default_requires", "z", smoke=True, verdict="timeout"),
            _entry("z_wp_smoke_dead_loop_s2", "z", smoke=True, verdict="failed"),
            _entry("z_wp_smoke_dead_code_s6", "z", smoke=True, verdict="failed"),
            _entry("z_ensures", "z", passed=False, verdict="failed"),
            _entry("z_loop_invariant_2_preserved", "z", passed=False, verdict="failed"),
            _entry("z_loop_assigns_part3", "z", passed=False, verdict="failed")]


def _verify(src, main_report=MAIN_OK, probe_report=PROBES, probe_times_out=False, version="2.4.3-free", calls=None,
            out=ALL_PROVED):
    """f.verify over a fake kernel; returns the Result."""
    import subprocess
    reports = {"report.json": main_report, "probe.json": probe_report}

    def run(cmd, wall):
        if calls is not None:
            calls.append(list(cmd))
        if "--version" in cmd:
            return 0, version + "\n"
        if "-print" in cmd:
            return 0, f._PRINT_MARK + "\n" + src
        if "-wp-fct" in cmd and probe_times_out:
            raise subprocess.TimeoutExpired(cmd, wall)
        return 0, out

    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "unit.c"
        p.write_text(src, encoding="utf-8")
        with patch.object(f, "FRAMAC", "frama-c"), patch.object(f, "_ver", return_value="test"), \
                patch.object(f, "_run", side_effect=run), patch.object(shutil, "which", return_value=ALT), \
                patch.object(f, "_load_report", side_effect=lambda rj: reports.get(Path(rj).name)):
            return f.verify(p)


def _wp_runs(calls):
    return [c for c in calls if "-wp" in c]


def test_every_wp_run_gets_the_alt_ergo_description():
    for version in ("2.4.3-free", "2.4.3"):
        calls, seen = [], []
        real = f._why3_args

        def spy(td, _real=real):
            args = _real(td)
            if args:
                seen.append(Path(args[1]).read_text(encoding="utf-8"))
            return args

        with patch.object(f, "_why3_args", spy):
            _verify(RECURSIVE, version=version, calls=calls)
        assert len(_wp_runs(calls)) == 2, calls
        assert all("-wp-why3-config" in c for c in _wp_runs(calls)), calls
        # Frama-C resolves a prover name as it reads it: a configuration named later is not the one it uses.
        assert all(c.index("-wp-why3-config") < c.index("-wp-prover") for c in _wp_runs(calls)), calls
        for conf in seen:
            assert 'driver = "alt_ergo"' in conf and 'version = "2.4.3"' in conf, conf
            assert f'command = "{ALT} --timelimit %.t %f"' in conf, conf
            assert f'command_steps = "{ALT} --steps-bound=%S %f"' in conf, conf


def test_the_ship_check_gets_it_too():
    import subprocess
    import ship
    calls = []

    def run(cmd, **_):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "[wp] Proved goals: 1 / 1\n", "")

    with tempfile.TemporaryDirectory() as td, patch.object(f, "FRAMAC", "frama-c"), \
            patch.object(f, "_run", return_value=(0, "2.4.3-free\n")), patch.object(shutil, "which", return_value=ALT), \
            patch.object(ship.subprocess, "run", run):
        assert ship._wp(PLAIN, Path(td)) == (1, 1, [])
    assert calls[0].index("-wp-why3-config") < calls[0].index("-wp-prover"), calls


def test_another_version_or_prover_is_left_to_why3():
    calls = []
    _verify(PLAIN, version="2.6.0", calls=calls)
    assert _wp_runs(calls) and not any("-wp-why3-config" in c for c in calls), calls
    for prover in ("z3", "cvc5"):
        calls = []
        with patch.dict("os.environ", {"T_FRAMAC_PROVER": prover}):
            _verify(PLAIN, calls=calls)
        assert _wp_runs(calls) and not any("-wp-why3-config" in c for c in calls), calls


def test_an_unread_smoke_test_is_not_a_passed_one():
    r = _verify(PLAIN, main_report=MAIN_OK + [UNREAD_SMOKE])
    assert r.outcome == f.Outcome.TOOL_ERROR, (r.outcome, r.error)
    assert "could not read 1 " in r.error and "dead_code_s6" in r.error, r.error


def test_the_recorded_run_names_what_the_solver_could_not_read():
    r = _verify(PLAIN, main_report=RECORDED, out=RECORDED_OUT)
    assert r.outcome == f.Outcome.TOOL_ERROR, (r.outcome, r.error)
    assert "could not read 5 " in r.error and "dead_loop_s2" in r.error, r.error


def test_a_proved_smoke_test_still_reads_vacuous_beside_an_unread_one():
    doomed = _entry("one_wp_smoke_default_requires", "one", smoke=True, passed=False)
    r = _verify(PLAIN, main_report=[doomed, UNREAD_SMOKE])
    assert r.outcome == f.Outcome.VACUOUS, (r.outcome, r.error)


def test_no_report_means_no_verified():
    r = _verify(PLAIN, main_report=None)
    assert r.outcome == f.Outcome.TOOL_ERROR, (r.outcome, r.error)


def test_a_probe_that_did_not_run_is_not_consistent():
    assert _verify(RECURSIVE).outcome == f.Outcome.VERIFIED
    unread = [dict(PROBES[0], verdict="failed"), PROBES[1]]
    for kw in (dict(probe_report=unread), dict(probe_report=None), dict(probe_report=PROBES[:1]),
               dict(probe_times_out=True)):
        r = _verify(RECURSIVE, **kw)
        assert r.outcome == f.Outcome.TOOL_ERROR, (kw, r.outcome, r.error)
        assert "consistency probe" in r.error, r.error


def test_a_bool_definition_is_probed_as_the_kernel_prints_it():
    printed = f._PRINT_MARK + "\n/*@ logic 𝔹 b(ℤ n) = n ≤ 0 ? \\false : b(n - 1);\n */\n"
    defs, _ = f._recursive_defs(printed)
    assert [(d["restype"], d["typed"]) for d in defs] == [("bool", True)], defs


def test_an_unread_smoke_test_cannot_back_a_certificate():
    cert = _entry("t_certificate_assert_" + f.CERT_NAME, "t_certificate")
    bad = _entry("t_certificate_wp_smoke_dead_code_s1", "t_certificate", smoke=True, verdict="failed")
    assert f._cert_status([cert])[1]
    assert not f._cert_status([cert, bad])[1]


def test_the_recursive_definedness_predicate_owes_its_termination_lemmas():
    import surface
    import tlib
    task = surface.parse("t 1\ntask k(n: int) returns (r: int)\n  ensures r == z(0)\n"
                         "spec fun z(n: int): int decreases n = if n <= 0 then 0 else z(n / 2)\n{\n  r := 0;\n}\n")
    defs, flat = f._recursive_defs(tlib.lower(task, "framac"))
    assert {d["name"] for d in defs} == {"z", "t_defined_z"}, defs
    assert not [d["name"] for d in defs if not f._wf_obligation(flat, d["name"])]


def _lowered(spec: str, ensures: str = "r == 0", body: str = "r := 0;", params: str = "k: int") -> str:
    import surface
    import tlib
    task = surface.parse(f"t 1\ntask h({params}) returns (r: int)\n  ensures {ensures}\n{spec}\n{{\n  {body}\n}}\n")
    return tlib.lower(task, "framac")


def _lemmas_stand_alone(src: str, name: str):
    """Every termination lemma of `name` and of its predicate comes before `name` is defined and calls neither."""
    import re
    start = re.search(r"\blogic [^;=]*?\b" + name + r"(\{L\})?\(", src).start()
    lemmas = list(re.finditer(r"\blemma (?:t_defined_)?" + name + r"_terminates_\d+(\{L\})?:(.*?)\*/", src, re.S))
    assert lemmas, src
    for m in lemmas:
        assert m.start() < start, "a lemma stands after the definition:\n" + src
        assert not re.search(r"\b(t_defined_)?" + name + r"(\{L\})?\(", m.group(2)), "a lemma calls it:\n" + m.group(0)
    defs, flat = f._recursive_defs(src)
    assert not [d["name"] for d in defs if not f._wf_obligation(flat, d["name"])], src
    return [m.group(2) for m in lemmas]


ZERO = "spec fun g(k: int, n: int): int\n  decreases n\n= if n <= 0 or n > k then 0 else "


def test_a_lemma_holds_for_any_value_of_the_function_in_its_guard():
    lemmas = _lemmas_stand_alone(_lowered(ZERO + "(if g(k, n - 1) == 0 then g(k, n) + 1 else 0)"), "g")
    assert any("integer t_any1" in b for b in lemmas), lemmas


def test_a_call_in_an_argument_or_in_the_measure_is_any_value_too():
    lemmas = _lemmas_stand_alone(_lowered(ZERO + "g(k, g(k, n - 1))"), "g")
    assert any("t_any1" in b for b in lemmas), lemmas
    lemmas = _lemmas_stand_alone(_lowered(
        "spec fun g(k: int): int\n  decreases g(k)\n= if k > 5 then g(k) + 1 else 0"), "g")
    assert all("t_any1" in b for b in lemmas), lemmas


def test_a_bool_result_is_any_value_too():
    src = _lowered("spec fun p(k: int, n: int): bool\n  decreases n\n"
                   "= if n <= 0 or n > k then true else (if p(k, n - 1) then not p(k, n) else true)", "p(k, 0)")
    lemmas = _lemmas_stand_alone(src, "p")
    assert any("integer t_any1" in b and "t_any1 != 0" in b for b in lemmas), lemmas


def test_a_seq_result_that_no_lemma_can_speak_of_is_refused_by_name():
    spec = ("spec fun q(n: int): seq\n  decreases n\n"
            "= if n <= 0 then [] else (if len(q(n - 1)) == 0 then q(n) + [1] else [])")
    try:
        _lowered(spec, "len(q(0)) == 0")
    except NotImplementedError as e:
        assert "'q'" in str(e) and "lemma" in str(e), e
    else:
        raise AssertionError("lowered")


def test_a_float_parameter_of_a_lemma_keeps_its_type():
    src = _lowered("spec fun c(x: float, n: int): int\n  decreases n\n= if n <= 0 then 0 else c(x, n - 1) + 1",
                   "r == c(x, 0)", params="x: float")
    lemmas = _lemmas_stand_alone(src, "c")
    assert all("\\forall double x, integer n;" in b for b in lemmas), lemmas


def test_the_preludes_have_the_shape_the_adapter_knows():
    import framac_lib
    import lower_framac as low
    for text in (low.T_WORDCOUNT_ACSL, low.T_SEQ_OF_RANGE_ACSL, low.T_STRFIND_ACSL,
                 low._lemmas_first(framac_lib.prelude(framac_lib.FRAMAC_LIB))):
        defs, flat = f._recursive_defs(text)
        assert defs, text
        assert not [d["name"] for d in defs if not f._wf_obligation(flat, d["name"])], text
        for d in defs:
            assert flat.index(f"lemma {d['name']}_terminates") < flat.index(f"{d['name']}{d['labels'] or ''}("), d


DEF = "logic integer g(integer n) = n <= 0 ? 0 : g(n - 1); "
FALLS = "n - 1 >= 0 && n - 1 < n"
GOOD = f"lemma g_terminates_1: \\forall integer n; n > 0 ==> {FALLS}; "


def test_the_adapter_wants_every_lemma_before_the_definition_and_silent_on_it():
    assert f._wf_obligation(GOOD + DEF, "g")
    assert not f._wf_obligation(DEF + GOOD, "g")
    own = f"lemma g_terminates_2: \\forall integer n; g(n) > 0 ==> {FALLS}; "
    assert not f._wf_obligation(own + DEF, "g")
    assert not f._wf_obligation(GOOD + own + DEF, "g")
    assert not f._wf_obligation(GOOD + DEF + GOOD.replace("_1", "_2"), "g")
    late = f"lemma g_terminates_2: \\forall integer n; n > 0 ==> \\forall integer k; k == g(k) ==> {FALLS}; "
    assert not f._wf_obligation(late + DEF, "g")
    pred = "predicate t_defined_g(integer n) = n <= 0 || t_defined_g(n - 1); "
    lemma = "lemma t_defined_g_terminates_1: \\forall integer n; "
    assert f._wf_obligation(f"{lemma}n > 0 ==> {FALLS}; " + DEF + pred, "t_defined_g")
    assert not f._wf_obligation(DEF + f"{lemma}g(n) > 0 ==> {FALLS}; " + pred, "t_defined_g")
    assert not f._wf_obligation(DEF + pred + f"{lemma}n > 0 ==> {FALLS}; ", "t_defined_g")


def test_self_calls_are_found_inside_match_arms():
    import lower_framac as low
    call = {"call": {"fun": "g", "args": [{"var": "n"}]}}
    e = {"match": {"scrutinee": {"var": "d"}, "arms": [{"ctor": "A", "binders": [], "body": call},
                                                       {"ctor": "B", "binders": [], "body": {"int": 0}}]}}
    found = low.self_calls(e, "g", [])
    assert [a for a, _ in found] == [[{"var": "n"}]] and len(found[0][1]) == 1, found
    assert low.self_calls({"field": {"of": call, "name": "x"}}, "g", [])


def test_a_float_or_double_parameter_can_be_probed():
    text = ("/*@ logic ℤ c(double x, float y, ℤ n) = n ≤ 0? 0: c(x, y, n - 1); */")
    defs, _ = f._recursive_defs(text)
    assert [d["typed"] for d in defs] == [True], defs
    src, pairs = f._probe_source("", defs)
    assert pairs and "(double t_p0, float t_p1, int t_p2)" in src, src


def test_an_empty_report_is_a_missing_report():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "report.json"
        p.write_text("[]", encoding="utf-8")
        assert f._load_report(p) is None


if __name__ == "__main__":
    failed = 0
    for name, test in sorted(globals().items()):
        if not name.startswith("test_"):
            continue
        try:
            test()
            print(f"{name}: ok")
        except Exception as e:                      # noqa: BLE001
            failed += 1
            print(f"{name}: FAIL {type(e).__name__}: {str(e)[:200]}")
    print(f"{failed} failed")
    sys.exit(1 if failed else 0)
