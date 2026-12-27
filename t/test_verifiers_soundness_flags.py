"""Each prover's soundness flags reach the prover.

The cloud review of 2026-12-09 (finding adapters-itp-F1) removed four of them from a copy of the adapters: F*'s
`--report_assumes error` and `--warn_error @296`, Frama-C's `Typed+nat` model and smoke tests, Lean's heartbeat budget,
and coqchk's `-o`. Every test still passed, because the tests stub the prover and never looked at its command line.
A test suite that cannot tell a program from a changed copy of it is not adequate for that change (mutation testing:
Y. Jia and M. Harman, "An Analysis and Survey of the Development of Mutation Testing", IEEE TSE 37(5), 2011). Each
test below runs one adapter on a stub prover, takes the command line the prover would have been given, and fails when
one of those flags is missing. What each flag is for is written beside it in the adapter. These tests need no prover,
so they run in CI.
"""
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def _pairs(argv):
    return list(zip(argv, argv[1:]))


def test_fstar_is_run_with_assumes_and_admitted_tactics_as_errors(tmp_path):
    import t.verifiers.fstar as f

    calls = []

    def stub(argv, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")
    path = tmp_path / "C.fst"
    path.write_text("module C\nlet x : int = 1\n")
    with patch.object(f, "FSTAR", "fstar"), patch.object(f, "version", return_value="test"), \
            patch.object(f, "run_tree", side_effect=stub):
        f.verify(path)
    runs = [argv for argv in calls if argv[0] == "fstar" and argv[-1].endswith(".fst")]
    assert runs, calls
    for argv in runs:
        # an `assume` is a proof of anything; "--report_assumes error" makes F* refuse the file that has one
        assert ("--report_assumes", "error") in _pairs(argv), argv
        # warning 296 is F*'s "Tactics admitted goal": a goal a tactic gave up on, which is not a proof
        assert ("--warn_error", f"@{f.TACTIC_ADMIT_NUM}") in _pairs(argv), argv


def test_framac_is_run_with_its_integer_model_and_smoke_tests(tmp_path):
    import t.verifiers.framac as fc

    calls = []

    def stub(argv, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, b"", b"")
    path = tmp_path / "unit.c"
    path.write_text("/*@ ensures \\result == 1; */\nint one(void) { return 1; }\n")
    with patch.object(fc, "FRAMAC", "frama-c"), patch.object(fc, "_ver", return_value="test"), \
            patch.object(fc, "run_tree", side_effect=stub):
        fc.verify(path)
    runs = [argv for argv in calls if "-wp" in argv and "-wp-report-json" in argv]
    assert runs, calls
    for argv in runs:
        # the model that says what a C int means: Typed+nat drops the hypotheses the plain model adds
        assert ("-wp-model", "Typed+nat") in _pairs(argv), argv
        # smoke tests find a precondition or a code path that is false, where every goal holds for no reason
        assert "-wp-smoke-tests" in argv and "-wp-smoke-dead-local-init" in argv, argv
        assert ("-wp-smoke-timeout", str(fc.SMOKE_TIMEOUT_S)) in _pairs(argv), argv


def test_lean_is_run_with_the_heartbeat_budget_it_was_given(tmp_path):
    import t.verifiers.lean as le

    calls = []

    def stub(argv, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 1, "", "")
    path = tmp_path / "unit.lean"
    path.write_text("theorem t_one : 1 = 1 := rfl\n")
    with patch.object(le, "LEAN", "lean"), patch.object(le, "version", return_value="test"), \
            patch.object(le, "run_tree", side_effect=stub):
        le.verify(path, budget=123457)
    runs = [argv for argv in calls if argv[0] == "lean"]
    assert runs, calls
    for argv in runs:
        # without it Lean runs to its own default, so the budget a verdict records is not the one that was used
        assert "-DmaxHeartbeats=123457" in argv, argv


def test_coqchk_is_asked_for_the_context_it_checked(tmp_path):
    import t.verifiers.rocq as r

    calls = []

    def stub(argv, **kwargs):
        calls.append(list(argv))
        if argv[0] == "coqc" and argv[-1] == "t_audit.v":
            return subprocess.CompletedProcess(argv, 0, r.CLOSED + "\n", "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    path = tmp_path / "unit.v"
    path.write_text("Theorem t_one : 1 = 1.\nProof. reflexivity. Qed.\n")
    with patch.object(r, "COQC", "coqc"), patch.object(r, "COQCHK", "coqchk"), \
            patch.object(r, "version", return_value="test"), patch.object(r.shutil, "which", return_value="coqc"), \
            patch.object(r, "run_tree", side_effect=stub):
        r.verify(path)
    runs = [argv for argv in calls if argv[0] == "coqchk"]
    assert runs, calls
    for argv in runs:
        # "-o" prints the CONTEXT SUMMARY: the axioms and unsafe definitions the unit uses. The adapter refuses a
        # unit that lists one of its own there; without the flag there is nothing to read and every unit passes
        assert "-o" in argv, argv
