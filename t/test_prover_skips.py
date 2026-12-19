"""prover_skips.py tells a missing kernel from every other reason to skip."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import prover_skips


def report(tmp_path, *reasons, passed=1):
    cases = "".join('<testcase classname="a" name="ok"/>' for _ in range(passed))
    cases += "".join(f'<testcase classname="a" name="s{i}"><skipped message="{r}"/></testcase>'
                     for i, r in enumerate(reasons))
    path = tmp_path / "report.xml"
    path.write_text(f"<testsuites><testsuite>{cases}</testsuite></testsuites>")
    return ["prover_skips.py", str(path)]


def test_every_kernel_reason_in_the_test_files_fails(tmp_path):
    for reason in ("coqc not on PATH", "lean is not installed", "verus is not installed", "Dafny is not installed",
                   "dafny binary not on PATH", "GNATprove is not installed", "frama-c is not installed",
                   "Frama-C printer unavailable", "fstar.exe is not installed", "Lean is not installed"):
        assert prover_skips.main(report(tmp_path, reason)) == 1, reason


def test_other_reasons_pass(tmp_path, capsys):
    argv = report(tmp_path, "bubblewrap is not installed", "gcc is not installed", "lifted corpus not present here",
                  "set CBMC to run the native pilot")
    assert prover_skips.main(argv) == 0
    assert "5 tests, 4 skipped, 0 of them" in capsys.readouterr().out


def test_a_report_without_tests_fails(tmp_path):
    assert prover_skips.main(report(tmp_path, passed=0)) == 1
