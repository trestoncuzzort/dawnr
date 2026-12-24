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
RECURSIVE = r"""/*@ logic integer z(integer n) = n <= 0 ? 0 : z(n - 1); */
/*@ lemma z_terminates_1: \forall integer n; !(n <= 0) ==> n - 1 >= 0 && n - 1 < n; */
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
