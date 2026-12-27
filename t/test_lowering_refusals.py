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


def _program(text, params="s: seq, n: int", ret="int"):
    task = surface.parse(f"t 1\ntask p({params}) returns (r: {ret})\n{text}\n")
    assert tlib.check_task(task) == []
    return task


def _in_range(index, seq):
    """The upper bound `index + 41 < len(seq)`, in any kernel's spelling of it."""
    return (rf"\b{index}\b[ ()]*\+[ ()]*41(?:int| : Int)?[ ()]*<[ ()]*"
            rf"(?:{seq}_len\b|{seq}_n\b|{seq}\.len\b|{seq}\)\.length\b)")


def _part(src, opening, closing):
    """The one stretch of `src` from a match of `opening` up to the next `closing`."""
    found = re.search(rf"(?:{opening}).*?(?={closing})", src, re.DOTALL)
    assert found, f"no {opening!r} in the output"
    return found.group(0)


_HINT = "lemma a(k: int)\n  ensures k == k\n{ }\n"
_IN_BODY = """  ensures r == 1
lemma lm(q: seq, k: int)
  ensures k == k
{ BODY }
{ lm(s, n); r := 1; }"""
_IF = _IN_BODY.replace("BODY", "if q[k + 41] > 0 { }")
_CALL = _IN_BODY.replace("lemma lm", _HINT + "lemma lm").replace("BODY", "a(q[k + 41]);")
_ASSERT = _IN_BODY.replace("BODY", "assert q[k + 41] == q[k + 41];")
_LEMMA_MEASURE = """  requires n >= 0
  ensures r == 1
lemma lm(q: seq, k: int)
  requires k >= 0
  ensures k == k
  decreases k + 0 * q[k + 41]
{ if k > 0 { lm(q, k - 1); } }
{ lm(s, n); r := 1; }"""
_TASK_MEASURE = """  requires n >= 0
  ensures r == 1
  decreases n + 0 * s[n + 41]
{ if n == 0 { r := 1; } else { r := p(s, n - 1); } }"""
_SPEC_MEASURE = """  requires n >= 0
  ensures f(s, n) == 7 or r == 1
spec fun f(q: seq, k: int): int
  decreases k + 0 * q[k + 41]
= if k <= 0 then 7 else f(q, k - 1)
{ r := 1; }"""
_ARG_TASK = "  ensures r == 1\n" + _HINT + "{ a(s[n + 41]); r := 1; }"
_ARG_LOOP = "  ensures r == 1\n" + _HINT + """{ var i: int := 0; r := 1;
  while i < 1 invariant 0 <= i invariant r == 1 decreases 1 - i { a(s[n + 41]); i := i + 1; } }"""
_ARG_METHOD = "  ensures r == 1\n" + _HINT + """method m(q: seq, k: int) returns (v: int)
  ensures v == 1
{ a(q[k + 41]); v := 1; }
{ r := m(s, n); }"""
_ARG_SELF = """  requires n >= 0
  ensures r == 1
  decreases n
""" + _HINT + "{ if n == 0 { r := 1; } else { a(s[n + 41]); r := p(s, n - 1); } }"


@pytest.mark.parametrize(("kernel", "text", "opening", "closing", "index", "seq"), [
    ("verus", _IF, r"proof fn lm\(", r"\n\}", "k", "q"),
    ("verus", _CALL, r"proof fn lm\(", r"\n\}", "k", "q"),
    ("verus", _LEMMA_MEASURE, r"proof fn t_wf_\w*lm\w*\(", r"\n\}", "k", "q"),
    ("lean", _IF, r"theorem lm_l ", r"\ntheorem |\ndef |\Z", "k", "q"),
    ("lean", _CALL, r"theorem lm_l ", r"\ntheorem |\ndef |\Z", "k", "q"),
    ("lean", _ASSERT, r"theorem lm_l ", r"\ntheorem |\ndef |\Z", "k", "q"),
    ("lean", _ARG_TASK, r"theorem p_t_wf", r":= by", "n", "s"),
    ("lean", _ARG_LOOP, r"theorem p_t_wf", r":= by", "n", "s"),
    ("lean", _ARG_METHOD, r"theorem m_t_wf", r":= by", "k", "q"),
    ("lean", _SPEC_MEASURE, r"theorem f_s_wf", r":= by", "k", "q"),
    ("rocq", _ARG_TASK, r"Lemma p_def_", r"Proof", "n", "s"),
    ("rocq", _ARG_LOOP, r"Lemma p_\w*def_", r"Proof", "n", "s"),
    ("rocq", _ARG_METHOD, r"Lemma m_def_", r"Proof", "k", "q"),
    ("rocq", _ARG_SELF, r"Lemma p_def_", r"Proof", "n", "s"),
    ("rocq", _IF, r"Lemma tl_lm_def_", r"Proof", "k", "q"),
    ("rocq", _CALL, r"Lemma tl_lm_def_", r"Proof", "k", "q"),
    ("rocq", _ASSERT, r"Lemma tl_lm_def_", r"Proof", "k", "q"),
    ("rocq", _LEMMA_MEASURE, r"Lemma tl_lm_def_", r"Proof", "k", "q"),
    ("rocq", _TASK_MEASURE, r"Lemma p_def_", r"Proof", "n", "s"),
    ("rocq", _SPEC_MEASURE, r"Lemma p_def_", r"Proof", "k", "q"),
    ("framac", _SPEC_MEASURE, r"predicate t_defined_f", r"\*/", "k", "q"),
    ("framac", _LEMMA_MEASURE, r"void lm_t\(|/\*@ ghost\s+/@", r"void lm_entry_wf", "k", "q"),
], ids=["verus_lemma_if", "verus_lemma_argument", "verus_lemma_measure", "lean_lemma_if",
        "lean_lemma_argument", "lean_lemma_assert", "lean_argument", "lean_argument_in_loop",
        "lean_argument_in_method", "lean_spec_measure", "rocq_argument", "rocq_argument_in_loop",
        "rocq_argument_in_method", "rocq_argument_without_lemmas", "rocq_lemma_if", "rocq_lemma_argument",
        "rocq_lemma_assert", "rocq_lemma_measure", "rocq_task_measure", "rocq_spec_measure",
        "framac_spec_measure", "framac_lemma_entry"])
def test_what_is_evaluated_is_owed(kernel, text, opening, closing, index, seq):
    """SPEC.md "Definedness": each program reads one element past anything its facts allow, at one place."""
    src = tlib.lower(_program(text), kernel)
    stretches = re.findall(rf"(?:{opening}).*?(?={closing})", src, re.DOTALL)
    assert any(re.search(_in_range(index, seq), stretch) for stretch in stretches)


@pytest.mark.parametrize("kernel", ["lean", "rocq"])
def test_certificate_does_not_rest_on_a_lemma_argument(kernel):
    """A run skips a lemma call, so the twin's certificate is about the twin's own read of s[0] only."""
    import lower_lean
    import lower_rocq
    task = _program(_ARG_TASK)
    twin = [task["body"][0], {"assign": ["r", {"op": "at", "args": [{"var": "s"}, {"int": 0}]}]}]
    witness = {"s": [], "n": 0, "_kind": "undefined"}
    lower = {"lean": lower_lean, "rocq": lower_rocq}[kernel].lower
    src = lower(task, twin, witness)
    certificate = src[src.index("t_refutation_certificate"):]
    assert not re.search(r"\b41\b", certificate)


def test_an_argument_that_is_always_defined_leaves_nothing_behind():
    text = """  ensures r == 1
spec fun f(k: int): int
= k + 1
lemma a(k: int)
  ensures k == k
{ }
{ a(f(n / 2) + n % 3); r := 1; }"""
    import lower_lean
    task = _program(text)
    bare = dict(task, body=lower_lean.strip_lemma_calls(task["body"]))
    assert tlib.lower(task, "lean") == tlib.lower(bare, "lean")


_LIST = "datatype L = Nil | Cons(h: int, rest: L)\n"


def _walk(step, extra=""):
    """A structural recursion over a list whose self-call passes `step` for the bounded `k`."""
    task = surface.parse(f"""{_LIST}t 1
gate recursion
task depth(l: L, k: int) returns (r: int)
  requires k >= 1
  ensures r >= 0
  decreases l
{{ r := case l {{ Nil => 0, Cons(h, rest) => if depth(rest, {step}) >= 0 then 1{extra} else 0 }}; }}
""")
    assert tlib.check_task(task) == []
    return task


def _claim(src, name):
    """The statement of the theorem `name`."""
    return _part(src, rf"theorem {name} ", r":= by")


def test_structural_self_call_owes_the_requires_where_it_is_made():
    """At a one-element list and k = 1 the call passes 0, which `requires k >= 1` excludes."""
    claim = _claim(tlib.lower(_walk("k - 1"), "lean"), "depth_t_wfbody")
    assert re.search(r"k ≥ \(1 : Int\).*?→.*?\| \.Cons h rest => .*\bk - \(1 : Int\)\) ≥ \(1 : Int\)",
                     claim, re.DOTALL)


def test_structural_twin_owes_the_requires_at_its_own_self_calls():
    import lower_lean
    src = lower_lean.lower(_walk("k"), _walk("k - 2")["body"])
    assert re.search(r"\bk - \(2 : Int\)\) ≥ \(1 : Int\)", _claim(src, "depth_t_wfbody"))


def test_structural_task_with_requires_states_what_its_body_owes():
    """A divisor in the body of a task that has requires: owed under them, not a refusal."""
    claim = _claim(tlib.lower(_walk("k", " + 0 * (7 / k)"), "lean"), "depth_t_wfbody")
    assert re.search(r"k ≥ \(1 : Int\).*?→.*?k ≠ \(0 : Int\)", claim, re.DOTALL)


def test_a_renamed_arm_name_is_bound_by_the_pattern_of_its_condition():
    """A local already holds the arm's field, so a second match on it renames its names; its divisor has to be
    the name its own pattern binds."""
    task = surface.parse(_LIST + """t 1
task p(l: L) returns (r: int)
  ensures true
{
  var first: int := case l { Nil => 0, Cons(h, rest) => h };
  r := case l { Nil => first, Cons(h, rest) => 100 / h };
}
""")
    assert tlib.check_task(task) == []
    claim = _claim(tlib.lower(task, "lean"), r"p_t_wfbody\w*")
    bound, divisor = re.search(r"\| \.Cons (\w+) \w+ => \(*(\w+) ≠", claim).groups()
    assert bound == divisor


_CALL_PAST = "p(n - 7)"     # for n from 1 to 6 this passes a negative number where `requires n >= 0`


def _counting(body, lemma=""):
    """A self-recursion on an int that requires it not to be negative."""
    return _program(f"""  requires n >= 0
  ensures r >= 0 or r < 0
  decreases n
{lemma}{{ {body} }}""", "n: int")


def _owed(src, kernel):
    """The conclusions this kernel's file states as obligations."""
    if kernel == "rocq":
        return [s.split("->")[-1] for s in re.findall(r"^Lemma \w*def\w* :(.*?)\nProof", src, re.DOTALL | re.MULTILINE)]
    return re.findall(r"^theorem \w+_t_wfbody\b(.*?):= by", src, re.DOTALL | re.MULTILINE)


_PAST = {"rocq": r"\(n - 7\)\)* >= 0", "lean": r"\(n - \(7 : Int\)\)\)* ≥ \(0 : Int\)"}
_SELF_CALL_ROUTES = {
    "tail": f"if n > 0 {{ r := {_CALL_PAST}; }} else {{ r := 0; }}",
    "value_dropped": f"if n > 0 {{ var x: int := {_CALL_PAST}; x := 0; r := x; }} else {{ r := 0; }}",
    "value_used_on_one_side": f"if n > 0 {{ var x: int := {_CALL_PAST}; if n > 7 {{ r := x; }} else {{ r := 0; }} }} "
                              "else { r := 0; }",
    "condition_of_equal_arms": f"if n > 0 {{ if {_CALL_PAST} > 0 {{ r := 1; }} else {{ r := 1; }} }} "
                               "else { r := 0; }",
    "after_and": f"var c: bool := n > 0 and {_CALL_PAST} == 0; r := 0;",
    "comprehension": f"var c: seq := [{_CALL_PAST} for k in [0, n)]; r := 0;",
}


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
@pytest.mark.parametrize("route", [*_SELF_CALL_ROUTES, "lemma_argument"])
def test_every_self_call_owes_the_requires(kernel, route):
    if route == "lemma_argument":
        task = _counting(f"if n > 0 {{ a({_CALL_PAST}); r := 0; }} else {{ r := 0; }}", _HINT)
    else:
        task = _counting(_SELF_CALL_ROUTES[route])
    assert any(re.search(_PAST[kernel], claim) for claim in _owed(tlib.lower(task, kernel), kernel))


def test_rocq_structural_self_call_owes_the_requires():
    claims = _owed(tlib.lower(_walk("k - 1"), "rocq"), "rocq")
    assert any(re.search(r"\(k - 1\)\)* >= 1", claim) for claim in claims)


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
def test_a_method_that_calls_itself_owes_its_requires(kernel):
    task = _program("""  requires n >= 0
  ensures r == r
method s(k: int) returns (v: int)
  requires k >= 0
  ensures v == v
  decreases k
{ if k > 0 { var x: int := s(k - 7); x := 0; v := x; } else { v := 0; } }
{ r := 0; }""")
    src = tlib.lower(task, kernel)
    spelled = r"\(k - 7\)\)* >= 0" if kernel == "rocq" else r"\(k - \(7 : Int\)\)\)* ≥ \(0 : Int\)"
    if kernel == "rocq":
        claims = _owed(src, kernel)
    else:
        claims = re.findall(r"^theorem s_t_wfbody\b(.*?):= by", src, re.DOTALL | re.MULTILINE)
    assert any(re.search(spelled, claim) for claim in claims)


def test_lean_states_an_obligation_under_a_self_calls_result_without_a_proof_of_the_call():
    """A theorem statement has no path fact to give the call's own proof argument, so it may not ask for one."""
    task = _counting(f"if n > 0 {{ var x: int := {_CALL_PAST}; if x > 0 {{ r := {_CALL_PAST}; }} else {{ r := 0; }} }} "
                     "else { r := 0; }")
    claim = _claim(tlib.lower(task, "lean"), "p_t_wfbody")
    assert "by first" not in claim and "(n - (7 : Int))" in claim


def test_lean_refuses_a_self_call_inside_a_lambda():
    task = _counting(f"var c: int := fold((acc, e) => acc + {_CALL_PAST}, 0, [1]); r := 0;")
    with pytest.raises(NotImplementedError, match=r"lambda calls 'p'.*SPEC\.md"):
        tlib.lower(task, "lean")


def _walk_twice():
    """The second call's argument is the first call's result, which only the contract says anything about."""
    return surface.parse(_LIST + """t 1
gate recursion
task depth(l: L, k: int) returns (r: int)
  requires k >= 0
  ensures r >= 0
  decreases l
{ r := case l { Nil => 0, Cons(h, rest) => depth(rest, depth(rest, k)) }; }
""")


def test_rocq_gives_an_obligation_about_a_result_the_contract():
    src = tlib.lower(_walk_twice(), "rocq")
    proof = _part(src, r"\(\(\(depth_t rest k\) >= 0\)\)\.\nProof\.", r"Qed\.")
    assert "pose proof (depth_t_spec a0 a1)" in proof
    assert src.index("Theorem depth_t_spec") < src.index("pose proof (depth_t_spec")


def test_rocq_puts_the_constructor_in_place_to_show_what_the_requires_says_of_a_field():
    src = tlib.lower(tasks_io.load_task(FIXTURES.parent / "tasks" / "tree_insert.t"), "rocq")
    proof = _part(src, r"Lemma tree_insert_def_1 ", r"Qed\.")
    assert "apply andb_true_iff" in proof and "cbn [sf_in_tree sf_size sf_bst]" in proof


def test_rocq_numbers_the_obligations_of_a_recursion_once():
    """A requires that itself owes something and a body that does: two lemmas of one name do not compile."""
    task = _program("""  requires len(s) > 0
  requires s[0] >= 0
  requires n >= 0
  ensures r == 0
  decreases n
{ if n > 0 { r := p(s, n - 1); } else { r := 0; } }""")
    names = re.findall(r"^Lemma (\w+_def_\d+) :", tlib.lower(task, "rocq"), re.MULTILINE)
    assert len(names) > 1 and len(names) == len(set(names))


def test_rocq_states_a_recursions_obligations_without_the_fuel():
    task = _counting(f"if n > 0 {{ var x: int := {_CALL_PAST}; if x > 0 {{ r := {_CALL_PAST}; }} else {{ r := 0; }} }} "
                     "else { r := 0; }")
    lemmas = re.findall(r"^Lemma p_def_\d+ :(.*?)\nProof", tlib.lower(task, "rocq"), re.DOTALL | re.MULTILINE)
    assert lemmas and not any(re.search(r"\bfu\b", lemma) for lemma in lemmas)


_GROWS = {"rocq": r"\(n \+ 1\)\)* < n", "lean": r"\(n \+ \(1 : Int\)\)\)* < n"}
_NEVER_ENDS = {
    "value_dropped": "r := 0; if n >= 0 { var x: int := p(n + 1); x := 0; r := x; }",
    "condition_of_equal_arms": "r := 0; if n >= 0 { if p(n + 1) > 0 { r := 1; } else { r := 1; } }",
    "after_and": "var c: bool := n >= 0 and p(n + 1) == 0; r := 0;",
    "value_used_on_one_side": "r := 0; if n >= 0 { var x: int := p(n + 1); if n > 5 { r := x; } }",
    "lemma_argument": "r := 0; if n >= 0 { a(p(n + 1)); }",
}


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
@pytest.mark.parametrize("route", _NEVER_ENDS)
def test_every_self_call_owes_a_smaller_measure(kernel, route):
    """`p(n + 1)` under `requires n >= 0` meets the requires and never ends."""
    task = _counting(_NEVER_ENDS[route], _HINT if route == "lemma_argument" else "")
    assert any(re.search(_GROWS[kernel], claim) for claim in _owed(tlib.lower(task, kernel), kernel))


@pytest.mark.parametrize(("kernel", "bound"), [
    ("rocq", r"0 <= \(n - 7\)"), ("lean", r"\(0 : Int\) ≤ \(n - \(7 : Int\)\)"),
])
def test_the_measure_at_a_self_call_may_not_be_negative(kernel, bound):
    task = _program("""  ensures r == r
  decreases n
{ r := 0; if n > 0 { var x: int := p(n - 7); x := 0; r := x; } }""", "n: int")
    assert any(re.search(bound, claim) for claim in _owed(tlib.lower(task, kernel), kernel))


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
def test_a_method_that_calls_itself_owes_a_smaller_measure(kernel):
    task = _program("""  ensures r == r
method s(k: int) returns (v: int)
  ensures v == v
  decreases k
{ v := 0; if k >= 0 { var x: int := s(k + 1); x := 0; v := x; } }
{ r := 0; }""")
    src = tlib.lower(task, kernel)
    if kernel == "rocq":
        claims, grows = _owed(src, kernel), r"\(k \+ 1\)\)* < k"
    else:
        claims = re.findall(r"^theorem s_t_wfbody\b(.*?):= by", src, re.DOTALL | re.MULTILINE)
        grows = r"\(k \+ \(1 : Int\)\)\)* < k"
    assert any(re.search(grows, claim) for claim in claims)


@pytest.mark.parametrize("result", [
    "if k <= 0 then 0 else f(k + 1) * 0",
    "if k <= 0 then 0 else if f(k + 1) == 0 then 1 else 1",
], ids=["multiplied_away", "condition_of_equal_arms"])
def test_rocq_spec_function_owes_a_smaller_measure(result):
    """Its fuel lemmas go through where the call's value is not needed, so the measure is a lemma of its own."""
    task = _program(f"""  ensures f(n) == f(n)
spec fun f(k: int): int
  decreases k
= {result}
{{ r := 1; }}""", "n: int")
    claims = _owed(tlib.lower(task, "rocq"), "rocq")
    assert any(re.search(r"\(k \+ 1\)\)* < k", claim) for claim in claims)


@pytest.mark.parametrize(("call", "goal"), [
    ("lm(k + 1)", r"\(k \+ 1\)\)* < k"),
    ("a(k - 1)", r"\(k - 1\)\)* >= 0"),
], ids=["measure", "requires"])
def test_rocq_call_in_a_lemma_body_owes_what_it_owes_where_it_stands(call, goal):
    measure = "  decreases k\n" if call.startswith("lm") else ""
    task = _program(f"""  ensures r == 1
lemma a(k: int)
  requires k >= 0
  ensures k == k
{{ }}
lemma lm(k: int)
  requires k >= 0
  ensures k == k
{measure}{{ {call}; }}
{{ if n >= 0 {{ lm(n); }} r := 1; }}""", "n: int")
    src = tlib.lower(task, "rocq")
    asserted = re.findall(r"assert \(tl_O\w+ : (.*?)\) by", src)
    assert any(re.search(goal, text) for text in asserted)


@pytest.mark.parametrize("reduction", ["any([p(n + 1, s) == 0 for e in s])", "sum([p(n + 1, s) for e in s])"],
                         ids=["any", "sum"])
def test_rocq_self_call_under_a_reduction_owes_a_smaller_measure(reduction):
    kind = "bool" if reduction.startswith("any") else "int"
    task = _program(f"""  requires len(s) == 1
  ensures r == 0
  decreases n
{{ var c: {kind} := {reduction}; r := 0; }}""", "n: int, s: seq")
    claims = _owed(tlib.lower(task, "rocq"), "rocq")
    assert any(re.search(r"\(n \+ 1\)\)* < n", claim) for claim in claims)


def _descent(body):
    task = surface.parse(f"""datatype L = Nil | Cons(h: int, rest: L)
t 1
gate recursion
task depth(l: L) returns (r: int)
  ensures r >= 0
  decreases l
{{ {body} }}
""")
    assert tlib.check_task(task) == []
    return task


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
@pytest.mark.parametrize("argument", ["l", "L.Cons(0, rest)"], ids=["the_parameter", "a_bigger_value"])
def test_a_dropped_call_on_a_datatype_must_take_a_part(kernel, argument):
    task = _descent(f"r := 0; var x: int := case l {{ Nil => 0, Cons(h, rest) => depth({argument}) }}; x := 0;")
    with pytest.raises(NotImplementedError, match=r"not a part of it.*SPEC\.md"):
        tlib.lower(task, kernel)


@pytest.mark.parametrize("kernel", ["rocq", "lean"])
def test_a_part_is_followed_through_names_and_further_arms(kernel):
    task = _descent("""r := case l { Nil => 0, Cons(h, rest) => 0 };
  var next: L := case l { Nil => L.Nil, Cons(h2, more) => more };
  var x: int := case l { Nil => 0, Cons(h3, tail) => case tail { Nil => 0, Cons(h4, after) => depth(after) } };""")
    import lower_lean
    lower_lean.require_structural_descent(task, task["body"], kernel)


_EXECUTED_SPEC_FUN = """  ensures r == 1
spec fun f(k: int): int
= 100 / k
{ var c: int := f(n + 41); c := 0; r := 1; }"""


def test_framac_owes_the_domain_where_c_runs_a_spec_fun():
    src = tlib.lower(_program(_EXECUTED_SPEC_FUN, "n: int"), "framac")
    body = _part(src, r"int p_t\(", r"return r;")
    assert body.index("assert t_defined_f(") < body.index("f_c(")


def test_framac_mirror_requires_the_domain():
    src = tlib.lower(_program(_EXECUTED_SPEC_FUN, "n: int"), "framac")
    contract = src[:src.index("int f_c(")].rsplit("/*@", 1)[1]
    assert re.search(r"requires t_defined_f\(k\)", contract)


@pytest.mark.parametrize(("requires", "guarded"), [
    (["0 <= n and n + 41 < len(s)", "s[n + 41] == s[n + 41]"], True),
    (["s[n + 41] == s[n + 41]", "0 <= n and n + 41 < len(s)"], False),
], ids=["bound_first", "bound_second"])
def test_framac_entry_clause_assumes_only_the_earlier_ones(requires, guarded):
    text = "".join(f"  requires {c}\n" for c in requires) + "  ensures r == 1\n{ r := 1; }"
    src = tlib.lower(_program(text), "framac")
    obligation = _part(_part(src, r"/\*@ ghost", r"void p_entry_wf"), r"ensures ", r";")
    assert ("==>" in obligation) is guarded


@pytest.mark.parametrize("body", [
    "var i: int := 0; while i < 5 invariant 0 <= i decreases 5 - i { if b { break; } r := 1; i := i + 1; }",
    "var i: int := 0; while i < 1 invariant 0 <= i decreases 1 - i { i := i + 1; if b { continue; } r := 1; }",
    "var c: bool := forall k in [0, n) . r == k; r := 1;",
    "var i: int := 0; while i < 1 invariant 0 <= i invariant r == r decreases 1 - i { r := 1; i := i + 1; }",
    "var c: bool := true; c := b; if c { r := 1; }",
    "var i: int := 0; var c: bool := true; while i < 2 invariant 0 <= i decreases 2 - i "
    "{ if c { c := false; } else { var x: int := r; } i := i + 1; } r := 1;",
], ids=["break_exit", "continue", "quantifier_read", "invariant_read", "fact_after_a_write",
        "second_time_round"])
def test_a_path_with_no_result_is_refused(body):
    """Each program has an input or a step at which `r` is returned or read before anything assigns it."""
    task = _program(f"  ensures r == r\n{{ {body} }}", "n: int, b: bool")
    with pytest.raises(NotImplementedError, match="unassigned return 'r'"):
        tlib.lower(task, "dafny")


@pytest.mark.parametrize("body", [
    "var c: bool := false and r == 0; r := 1;",
    "var c: bool := forall k in [0, 0) . r == k; r := 1;",
    "if false { var x: int := r; } r := 1;",
    "if b { return 1; } if not b { return 2; }",
], ids=["read_after_a_false_and", "read_under_an_empty_range", "read_in_dead_code",
        "return_on_every_live_path"])
def test_spark_refuses_by_name_what_it_cannot_render(body):
    task = _program(f"  ensures r == r\n{{ {body} }}", "n: int, b: bool")
    with pytest.raises(NotImplementedError, match="unassigned return 'r'"):
        tlib.lower(task, "spark")


def test_a_specification_alone_is_read_and_a_missing_body_is_still_refused():
    verify_py = pytest.importorskip("verify_py")
    task = surface.parse("t 1\ntask p(n: int) returns (r: int)\n  ensures r == n\n{\n}\n")
    assert verify_py._rule_broken(task) is None
    assert any("never assigns return" in error for error in tlib.check_task(task))
    wrong = surface.parse("t 1\ntask p(n: int) returns (r: int)\n  ensures r\n{\n}\n")
    assert verify_py._rule_broken(wrong) is not None

