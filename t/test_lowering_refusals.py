import re
from pathlib import Path

import pytest

import surface
import tasks_io
import tlib


FIXTURES = Path(__file__).with_name("lowering_refusals")


@pytest.mark.parametrize(("kernel", "probe", "twin", "construct", "section"), [
    ("lean", "method_field", False, "datatype", "Datatypes"),
    ("framac", "spec_pair", False, "spec_fun", "Compositional types"),
    ("framac", "spec_float", False, "float", "Compositional types"),
    ("framac", "record_loop", True, "datatype", "The twins"),
    ("rocq", "spec_pair", False, "pair", "Compositional types"),
    ("rocq", "spec_slice", False, "slice", "Compositional types"),
    ("rocq", "recursive_seq", False, "seq", "Gate 3"),
    ("rocq", "spec_set", False, "set-valued call", "Finite sets"),
    ("fstar", "spec_real", False, "rational literal", "Exact rationals"),
], ids=["lean_method_field", "framac_spec_pair", "framac_spec_float", "framac_record_twin",
        "rocq_spec_pair", "rocq_spec_slice", "rocq_recursive_seq", "rocq_spec_set", "fstar_spec_real"])
def test_lowering(kernel, probe, twin, construct, section):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []
    with pytest.raises(NotImplementedError) as caught:
        tlib.lower(task, kernel, twin_body=twin)
    reason = str(caught.value)
    assert construct in reason
    assert "SPEC.md" in reason
    assert section in reason


@pytest.mark.parametrize("probe", ["loop_once", "empty_forall"])
def test_well_formed_assignment(probe):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []


@pytest.mark.parametrize(("kernel", "probe", "definition"), [
    ("rocq", "pair_identity", "Definition sf_sf (a : (Z * Z)) : (Z * Z) :="),
    ("fstar", "real_identity", "let sf (a:real) : Tot real = a"),
])
def test_identity_spec_function(kernel, probe, definition):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert definition in tlib.lower(task, kernel).splitlines()


@pytest.mark.parametrize("probe", ["partial_return", "partial_loop"])
@pytest.mark.parametrize("kernel", [kernel for kernel, _, _ in tlib.BACKENDS])
@pytest.mark.parametrize("twin", [False, True], ids=["real", "twin"])
def test_partial_return(probe, kernel, twin):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []
    with pytest.raises(NotImplementedError) as caught:
        tlib.lower(task, kernel, twin_body=twin)
    reason = str(caught.value)
    assert "unassigned return 'r'" in reason
    assert "SPEC.md" in reason


@pytest.mark.parametrize(("kernel", "definition"), [
    ("rocq", "Definition partial_loop_t (n : Z) : Z :="),
    ("fstar", "let partial_loop (n:int)"),
])
def test_loop_that_must_enter_assigns_its_return(kernel, definition):
    task = tasks_io.load_task(FIXTURES / "partial_loop.t")
    task["requires"] = [{"op": ">=", "args": [{"var": "n"}, {"int": 1}]}]
    assert definition in tlib.lower(task, kernel).splitlines()


@pytest.mark.parametrize(("probe", "rule"), [
    ("missing_return", "return-unassigned"),
    ("read_return", "read-unassigned"),
], ids=["spark_missing_return", "spark_read_return"])
def test_assignment(probe, rule):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    errors = tlib.check_task(task, positions={})
    if not errors:
        tlib.lower(task, "spark")
        pytest.fail("an unassigned return reached the lowering")
    assert [error.rule for error in errors] == [rule]
    for kernel, _, _ in tlib.BACKENDS:
        with pytest.raises(ValueError, match="ill-formed task"):
            tlib.lower(task, kernel)


@pytest.mark.parametrize(("kernel", "probe", "name"), [
    ("verus", "u17b_array_partial_visible", "r"),
    ("spark", "u17b_array_partial_visible", "r"),
    ("spark", "a02_return_in_loop_seed_invariant", "r"),
    ("spark", "method_early_return_loop", "q"),
])
def test_unassigned_before_desugaring(kernel, probe, name):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []
    with pytest.raises(NotImplementedError, match=rf"unassigned return '{name}'.*SPEC\.md"):
        tlib.lower(task, kernel)


@pytest.mark.parametrize(("kernel", "probe", "obligation"), [
    ("lean", "h_at_lemma_ens", r"theorem lm_l_wf\w* [^:]*.*?\+ \(41 : Int\)\) <"),
    ("lean", "h_div_lemma_req", r"theorem lm_l_wf\w* .*?≠ \(0 : Int\)"),
    ("verus", "h_at_lemma_ens", r"proof fn t_wf_\w*lm\w*\([^}]*assert\([^}]*< \(s\.len\("),
    ("verus", "h_div_lemma_req", r"proof fn t_wf_\w*lm\w*\([^}]*assert\([^}]*!= \(0int\)"),
    ("spark", "h_div_ifcond", r"T_Div \(Big_Integer'\(7\), \(Z - Big_Integer'\(1\)\)\)"),
    ("fstar", "h_div_ifcond", r"7 / \(z - 1\)"),
    ("spark", "h_at_overwritten", r"Elem \(S, \(X \+ Big_Integer'\(41\)\)\)"),
    ("framac", "h_at_decreases", r"(?:assert|loop invariant) [^;]*x \+ 41[^;]*< s_n"),
    ("framac", "h_at_requires", r"(?:assert|ensures) [^;]*x \+ 41[^;]*< s_n"),
])
def test_partial_operation_obligation(kernel, probe, obligation):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []
    assert re.search(obligation, tlib.lower(task, kernel), re.DOTALL)


@pytest.mark.parametrize(("probe", "function"), [
    ("spec_fun_partial_reflexive", "head"),
    ("spec_fun_recursive_partial_reflexive", "first_after"),
])
def test_spec_function_domain_at_call(probe, function):
    task = tasks_io.load_task(FIXTURES / (probe + ".t"))
    assert tlib.check_task(task) == []
    src = tlib.lower(task, "framac")
    domain = f"t_defined_{function}"
    assert re.search(rf"predicate {domain}[^;]+< a_n", src, re.DOTALL)
    assert re.search(rf"ensures [^;]*{domain}[^;]*\(s, s_n", src)
    if function == "first_after":
        assert re.search(rf"==> {domain}[^;]*\(a, a_n, \(k - 1\)\)", src)


@pytest.mark.parametrize(("kernel", "guarded"), [
    ("spark", r"\(if \(Elem \(S, I\) = Elem \(S, I\)\)"),
    ("fstar", r"let _ = \(Seq.index s i\) in"),
])
def test_an_overwritten_index_keeps_its_check(kernel, guarded):
    task = surface.parse("""t 1
task read_before_branch(s: seq, i: int, b: bool) returns (r: int)
  ensures true
{
  r := s[i];
  if not b { r := 0; }
}
""")
    assert re.search(guarded, tlib.lower(task, kernel))


def _fstar(params, body):
    task = surface.parse(f"t 1\ntask probe({params}) returns (r: int)\n  ensures true\n{{\n{body}\n}}\n")
    assert tlib.check_task(task) == []
    return tlib.lower(task, "fstar")


@pytest.mark.parametrize(("body", "check"), [
    ("var x: int := s[i]; var y: int := x + 1; y := 0; r := y;", "let _ = (Seq.index s i) in"),
    ("r := 0; if s[i] > 0 { r := 1; } else { r := 1; }", "let _ = ((Seq.index s i) > 0) in"),
], ids=["read_into_a_discarded_value", "condition_of_equal_arms"])
def test_fstar_checks_what_the_result_does_not_evaluate(body, check):
    assert check in _fstar("s: seq, i: int", body)


def test_fstar_adds_no_check_for_what_the_result_evaluates():
    assert "let _ =" not in _fstar("s: seq, i: int, b: bool", "r := 0; if b { r := s[i] + 1; }")


def test_fstar_checks_before_an_inner_loop_gives_a_name_a_new_value():
    src = _fstar("s: seq, n: int", """
  var i: int := 0;
  var j: int := 0;
  r := 0;
  while i < n
    invariant 0 <= i
    decreases n - i
  {
    var x: int := s[j];
    x := 0;
    while j < n
      invariant 0 <= j
      decreases n - j
    {
      j := j + 1;
    }
    i := i + 1;
  }
""")
    check, call = src.index("let _ = (Seq.index s j) in"), re.search(r"let j\w* = probe_inner", src)
    assert call and check < call.start()
