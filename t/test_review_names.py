"""What a fresh review of the names a lowering writes (pull request 111) found: a place where a name of the task still
means something else in the prover text, and places a rename does not reach. Each test states what must hold and is a
strict expected failure until it does. Only the first asks a prover, and is skipped without F*."""
import importlib
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build                                                    # noqa: E402
import check_wf                                                 # noqa: E402
import harness                                                  # noqa: E402
import names                                                    # noqa: E402
import surface                                                  # noqa: E402
import tasks_io                                                 # noqa: E402
import tlib                                                     # noqa: E402

HERE = Path(__file__).resolve().parent
KERNELS = ("dafny", "verus", "framac", "spark", "rocq", "fstar", "lean")


def fails(reason):
    return pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason)


def renamed(task, old, new):
    """A committed task with one of its names spelled another way, declaration and uses, by the tokens of its text."""
    text = surface.print_task(tasks_io.load_task(HERE / "tasks" / f"{task}.t"))
    parts, at = [], 0
    for tok in surface.lex(text):
        if tok.kind == "id" and tok.text == old:
            parts += [text[at:tok.pos], new]
            at = tok.pos + len(old)
    out = surface.parse("".join(parts) + text[at:])
    assert check_wf.check_wf(out) == []
    return out


# ------------------------------------------------- a library function the text calls by its bare name --

# F* writes `p.0` as `(fst p)`, and `let fst` in the file hides the one of its prelude. The interpreter's search has no
# input with p.0 >= 1000000, so nothing but the proof stands between this contract and a pass.
FIRST = """t 1
task wanted(p: (int, int)) returns (r: int)
  ensures r == p.0
  ensures p.0 < 1000 * 1000
spec fun fst(q: (int, int)): int
= 0
{
  r := p.0;
}
"""


@pytest.mark.skipif(shutil.which("fstar.exe") is None, reason="F* is not installed")
@fails("F* calls the task's own `fst` for p.0: real verified, twin refuted")
def test_fstar_does_not_prove_a_false_contract_beside_a_spec_function_fst(tmp_path):
    task = surface.parse(FIRST)
    assert check_wf.check_wf(task) == []
    cell = tlib.verify(task, ["fstar"], flake=1, out_dir=tmp_path, cache_dir=tmp_path)["fstar"]
    assert cell["real"] != "verified", cell


@pytest.mark.parametrize("name, part", [("fst", 0), ("snd", 1)])
@fails("names.helpers knows the names F*'s text declares, not the ones of F*'s prelude it calls")
def test_a_spec_function_does_not_hide_the_projection_fstar_calls(name, part):
    task = surface.parse(f"t 1\ntask wanted(p: (int, int)) returns (r: int)\n  ensures r == {name}(p)\n"
                         f"spec fun {name}(q: (int, int)): int\n= 0\n{{\n  r := p.{part};\n}}\n")
    assert harness.real_witness(task) is not None               # the contract is false
    text = tlib.lower(task, "fstar")
    assert f"({name} p)" in text                                # the projection
    assert not re.search(rf"(?m)^let {name} ", text), text


# ------------------------------------------------------------ the refutation certificate of F* --

def certificate(task):
    text = tlib.lower(task, "fstar", twin_body=True)
    found = re.search(r"let t_refutation_certificate.*?(?=\n\n|\Z)", text, re.S)
    return text, found[0] if found else ""


@pytest.mark.parametrize("name", ["val", "t_sum", "is_ws"])
@fails("the certificate is rendered from the task before the renaming unless the task has a datatype")
def test_a_certificate_calls_the_spec_function_by_the_name_the_file_gives_it(name):
    """F* said malformed for `val` and unproved for the others, and refuted for `sum_of`. On main `is_ws` was not
    renamed here and its twin was refuted."""
    text, lemma = certificate(renamed("average", "sum_of", name))
    assert lemma and re.search(rf"\bt_{name}\b", text)
    assert not re.search(rf"(?<!\w){name}(?!\w)", lemma), lemma


@pytest.mark.parametrize("task, old", [("some_negative", "k"), ("bag_size", "items")])
@fails("no certificate is written at all once this name is renamed, so the twin reads unproved")
def test_a_renamed_local_or_field_keeps_its_certificate(task, old):
    assert certificate(renamed(task, old, "plain"))[1]
    assert certificate(renamed(task, old, "val"))[1]


@pytest.mark.parametrize("name", ["Count", "refines"])
@fails("the witness keeps the final contents of a modified array under the array's old name")
def test_a_renamed_array_keeps_the_certificate_of_dafny(name):
    """Dafny refuted the twin with the array named `a`, and `Count` too on main, where it was not renamed; both names
    read unproved now."""
    assert "lemma t_refutation_certificate" in tlib.lower(renamed("relu_all", "a", "plain"), "dafny", twin_body=True)
    assert "lemma t_refutation_certificate" in tlib.lower(renamed("relu_all", "a", name), "dafny", twin_body=True)


# ------------------------------------------------------------- the hypotheses of the Lean text --

@pytest.mark.parametrize("task, old, name", [("all_nonneg", "i", "hinv1"), ("clamp", "x", "hpre"),
                                             ("clamp_all", "a", "hfr1")])
@fails("names.helpers does not know the names the Lean text gives its hypotheses")
def test_a_hypothesis_of_the_lean_text_does_not_hide_a_variable(task, old, name):
    """Lean verified each of these true contracts with the name the task gives and with `zed`, and said unproved for
    these: `theorem clamp_t_spec (hpre : Int) ... (hpre : (lo ≤ hi))`. The same on main."""
    text = tlib.lower(renamed(task, old, name), "lean")
    twice = [part.split()[1] for part in re.split(r"(?m)^(?=theorem |def )", text) if part.count(f"({name} :") > 1]
    assert twice == []


# ------------------------------------------------------- the list of renamed names, read back by build.py --

@fails("`axiom` is written `a_xiom` in the list, which is the other parameter's name")
def test_build_passes_each_parameter_its_own_value(monkeypatch):
    """Which of the two wins hangs on the order of a set, so on PYTHONHASHSEED: wrong for 4 of the 8 seeds tried."""
    task = surface.parse("t 1\ntask wanted(axiom: int, a_xiom: int) returns (r: int)\n  ensures r == axiom - a_xiom\n"
                         "{\n  r := axiom - a_xiom;\n}\n")
    declared = names._declared_names

    class Reference:
        mods = []

        @staticmethod
        def _start(env):
            return env

    calls = []
    for backwards in (False, True):
        class Ordered(set):
            def __iter__(self, backwards=backwards):
                return iter(sorted(set.__iter__(self), reverse=backwards))
        monkeypatch.setattr(names, "_declared_names", lambda *a, **k: Ordered(declared(*a, **k)))
        program, _ = build.c_program(task, Reference, [(0, ({"axiom": 7, "a_xiom": 2}, 5))])
        calls.append(re.search(r"wanted_t\((-?\d+, -?\d+)\)", program)[1])
    assert calls == ["7, 2", "7, 2"]


# ------------------------------------------------------------------------------- too-deep --

@fails("five lowerings need more of the stack than check_wf does")
def test_an_expression_the_check_can_follow_does_not_end_a_lowering_in_a_recursion_error():
    def accepted(terms):
        try:
            task = surface.parse("t 1\ntask f(x: int) returns (r: int)\n  ensures r == " + " + ".join(["x"] * terms)
                                 + "\n{\n  r := x;\n}\n")
        except surface.SurfaceError:
            return None
        return None if check_wf.check_wf(task) else task
    low, high = 1, 1000
    while high - low > 1:
        middle = (low + high) // 2
        low, high = (middle, high) if accepted(middle) else (low, middle)
    task, ended = accepted(low), []
    for kernel in KERNELS:
        try:
            importlib.import_module("lower_" + kernel).lower(task, task["body"])
        except NotImplementedError:
            pass                                                # refused by name
        except RecursionError:
            ended.append(kernel)
    assert ended == [], low


def test_the_helpers_of_this_file_rename_a_whole_task():
    assert '"sum_of"' not in json.dumps(renamed("average", "sum_of", "plain"))
