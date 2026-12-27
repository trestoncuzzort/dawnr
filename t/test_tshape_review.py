import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Eleven findings of the GPT-6 Astra review of 2026-10-13 on tshape, each reproduced before its fix: locals inside parallel loops are declared types; operators in methods and lemmas count; the all-shapes wildcard does not carry the library; sequence-quantifier substitution avoids capture; membership typing uses each spec function's own scope; a repeated parallel index is renamed in its body and fresh in the task; a heap task with several results is refused; the heap postcondition rewrite stops at a binder of the result's name; a method-only exit is refused; every declared result types an empty display.


def test_declared_types_in_parallel_loop():
    import tshape
    ty = {'map': ['int', 'bool']}
    body = [{'par': {'var': 'i', 'lo': {'int': 0}, 'hi': {'int': 1}, 'invariants': [], 'body': [
        {'var': {'name': 'lookup', 'type': ty, 'init': {'op': 'mapdisp', 'args': []}}}
    ]}}, {'assign': ['r', {'int': 0}]}]
    task = {'params': [], 'returns': [{'name': 'r', 'type': 'int'}]}
    assert ty in tshape.declared_types(task, body)


def test_library_operator_in_method_is_refused():
    import unittest
    import tshape
    body = [{'return': ['r', {'int': 0}]}]
    task = {
        'params': [], 'returns': [{'name': 'r', 'type': 'int'}], 'body': body,
        'methods': [{'name': 'm', 'params': [{'name': 'x', 'type': 'int'}],
                     'returns': [{'name': 'y', 'type': 'int'}],
                     'body': [{'return': ['y', {'op': 'abs', 'args': [{'var': 'x'}]}]}]}]
    }
    with unittest.TestCase().assertRaisesRegex(NotImplementedError, 'abs'):
        tshape.abstain_on_library(task, body, 'K', frozenset({'in', 'maxs'}))


def test_all_shapes_does_not_imply_all_library_operations():
    import unittest
    import tshape
    body = [{'return': ['r', {'op': 'abs', 'args': [{'var': 'x'}]}]}]
    task = {'params': [{'name': 'x', 'type': 'int'}],
            'returns': [{'name': 'r', 'type': 'int'}], 'body': body}
    with unittest.TestCase().assertRaisesRegex(NotImplementedError, 'abs'):
        tshape.abstain_unless_carried(task, body, 'K', carried={'*'}, lib=frozenset())


def test_seq_quantifier_substitution_avoids_capture():
    import tshape

    def evaluate(e, env):
        if 'int' in e:
            return e['int']
        if 'var' in e:
            return env[e['var']]
        if 'op' in e:
            a = [evaluate(v, env) for v in e['args']]
            op = e['op']
            if op == 'seq':
                return a
            if op == 'len':
                return len(a[0])
            if op == 'at':
                return a[0][a[1]]
            if op == '==':
                return a[0] == a[1]
            raise AssertionError(op)
        kind = 'forall' if 'forall' in e else 'exists'
        q = e[kind]
        values = (evaluate(q['in'], env) if 'in' in q else
                  range(evaluate(q['lo'], env), evaluate(q['hi'], env)))
        results = (evaluate(q['body'], {**env, q['var']: v}) for v in values)
        return all(results) if kind == 'forall' else any(results)

    predicate = {'forall': {'var': 'x', 'in': {'op': 'seq', 'args': [{'var': 'j'}]},
        'body': {'exists': {'var': 'j', 'lo': {'int': 0}, 'hi': {'int': 1},
            'body': {'op': '==', 'args': [{'var': 'x'}, {'var': 'r'}]}}}}}
    body = [{'return': ['r', {'int': 0}]}]
    task = {'params': [{'name': 'j', 'type': 'int'}],
            'returns': [{'name': 'r', 'type': 'int'}], 'ensures': [predicate], 'body': body}
    rewritten, _ = tshape.desugar_seq_quants(task, body)
    env = {'j': 1, 'r': 0}
    assert evaluate(predicate, env) is False
    assert evaluate(rewritten['ensures'][0], env) is False


def test_membership_uses_each_spec_functions_scope():
    import tshape
    body = [{'return': ['r', {'bool': True}]}]
    task = {
        'params': [], 'returns': [{'name': 'r', 'type': 'bool'}], 'body': body,
        'spec_funs': [
            {'name': 'f', 'params': [{'name': 'x', 'type': 'set'}],
             'result': 'bool', 'body': {'bool': True}},
            {'name': 'g', 'params': [{'name': 'x', 'type': 'seq'}],
             'result': 'bool', 'body': {'op': 'in', 'args': [{'int': 0}, {'var': 'x'}]}}
        ]
    }
    assert tshape.seq_membership_used(task, body)


def test_repeated_parallel_index_is_renamed_in_body():
    import tshape
    body = [{'par': {'var': 'i', 'lo': {'int': 0}, 'hi': {'int': 1},
                     'invariants': [], 'body': [{'aset': ['a', {'var': 'i'}, {'var': 'i'}]}]}}
            for _ in range(2)]
    task = {'params': [{'name': 'a', 'type': 'array'}],
            'returns': [{'name': 'r', 'type': 'int'}], 'body': body}
    _, lowered = tshape.desugar_par(task, body)
    second_index = lowered[2]['var']['name']
    update = lowered[3]['while']['body'][0]['aset']
    assert update[1] == {'var': second_index}
    assert update[2] == {'var': second_index}


def test_parallel_index_name_is_fresh():
    import tshape
    body = [{'par': {'var': 'i', 'lo': {'int': 0}, 'hi': {'int': 1},
                     'invariants': [], 'body': []}} for _ in range(2)]
    task = {'params': [{'name': 'i_p2', 'type': 'int'}],
            'returns': [{'name': 'r', 'type': 'int'}], 'body': body}
    _, lowered = tshape.desugar_par(task, body)
    parameter_names = {p['name'] for p in task['params']}
    generated_names = [s['var']['name'] for s in lowered if 'var' in s]
    assert parameter_names.isdisjoint(generated_names)
    assert len(generated_names) == len(set(generated_names))


def test_heap_multiple_results_are_refused():
    import unittest
    import tshape
    body = [{'assign': ['r', {'int': 0}]}, {'assign': ['s', {'int': 1}]}]
    task = {'params': [{'name': 'm', 'type': 'array'}], 'modifies': ['m'],
            'returns': [{'name': 'r', 'type': 'int'}, {'name': 's', 'type': 'int'}],
            'ensures': [], 'body': body}
    with unittest.TestCase().assertRaisesRegex(NotImplementedError, 'return|result'):
        tshape.desugar_heap(task, body)


def test_heap_postcondition_preserves_bound_result_name():
    import tshape
    body = [{'return': ['r', {'int': 0}]}]
    task = {'params': [{'name': 'm', 'type': 'array'}], 'modifies': ['m'],
            'returns': [{'name': 'r', 'type': 'int'}], 'body': body,
            'ensures': [{'forall': {'var': 'r', 'lo': {'int': 0}, 'hi': {'int': 2},
                         'body': {'op': '==', 'args': [{'var': 'r'}, {'int': 0}]}}}]}
    rewritten, _, _ = tshape.desugar_heap(task, body)
    q = rewritten['ensures'][0]['forall']
    assert q['body']['args'][0] == {'var': q['var']}


def test_method_only_exit_is_refused():
    import unittest
    import tshape
    body = [{'return': ['r', {'int': 0}]}]
    task = {'params': [], 'returns': [{'name': 'r', 'type': 'int'}], 'body': body,
            'methods': [{'name': 'm', 'params': [],
                         'returns': [{'name': 'v', 'type': 'int'}],
                         'body': [
                             {'while': {'cond': {'bool': True}, 'invariants': [],
                                        'decreases': {'int': 0}, 'body': [{'break': True}]}},
                             {'return': ['v', {'int': 0}]}
                         ]}]}
    with unittest.TestCase().assertRaisesRegex(NotImplementedError, 'method'):
        tshape.desugar_exits(task, body)


def test_empty_display_uses_second_result_type():
    import tshape
    empty = {'op': 'seq', 'args': []}
    ty = {'seq': 'bool'}
    body = [{'assign': ['r', {'int': 0}]}, {'assign': ['flags', empty]}]
    task = {'params': [],
            'returns': [{'name': 'r', 'type': 'int'}, {'name': 'flags', 'type': ty}]}
    annotations = tshape.empty_display_types(task, body)
    assert annotations.get(id(empty)) == ty


# Method calls in a body with an early `return`, lowered to SPARK. A call owes the method's requires exactly on the
# runs that reach it. EARLY_RIGHT must lower (and prove); each EARLY_WRONG program has one input on which the
# interpreter finds it false, and must lower to text the prover refuses.
_DEC = """method dec(x: int) returns (z: int)
  requires x > 0
  ensures z == x - 1
{ z := x - 1; }
"""
_PAD = """method pad(x: int) returns (z: int)
  requires x >= 0
  ensures z >= x
{ z := x + 1; }
"""
_READ = """method mem_read(l: table, p: ref) returns (z: int)
  requires p != null
  requires l[p] != 0
  ensures z == 0
{ z := 0; }
"""


def _early(name, params, contract, body, method=_DEC, lemma=""):
    return f"t 1\ntask {name}({params}) returns (r: int)\n{contract}\n{lemma}{method}{{\n{body}\n}}\n"


EARLY_RIGHT = {
    "return_then_call": _early("p1", "x: int", "  requires x >= 0\n  ensures r >= 0", """
  if x == 0 { return 0; }
  r := dec(x);"""),
    "call_return_call": _early("p2", "x: int", "  requires x >= 2\n  ensures r >= 0", """
  var a: int := dec(x);
  if a == 1 { return 1; }
  var b: int := dec(a);
  r := b;"""),
    "nested_ifs": _early("p3", "x: int, y: int", "  requires x >= 0 and y >= 0\n  ensures r >= 0", """
  if x > 0 {
    if y > 0 {
      var a: int := dec(y);
      if a == 0 { return 0; }
      r := dec(a);
    } else {
      r := dec(x);
    }
  } else {
    if y == 0 { return 0; } else { r := dec(y); }
  }"""),
    "loop_before_and_after": _early("p4", "n: int", "  requires n >= 0\n  ensures r == 0", """
  var i: int := n;
  while i > 0
    invariant i >= 0
    decreases i
  {
    var a: int := dec(i);
    if a == 0 { return 0; }
    i := dec(a);
  }
  r := 0;"""),
    "loop_after_only": _early("p5", "n: int", "  requires n >= 0\n  ensures r == 0", """
  var i: int := n;
  var last: int := 0;
  while i > 0
    invariant i >= 0
    decreases i
  {
    if i == 1 { return 0; }
    last := dec(i - 1);
    i := i - 1;
  }
  r := 0;"""),
    "call_is_the_returned_value": _early("p6", "x: int", "  requires x >= 0\n  ensures r >= 0", """
  if x > 0 {
    var a: int := dec(x);
    return a;
  }
  r := x;"""),
    "result_decides_return": _early("p7", "x: int", "  requires x >= 1\n  ensures r >= 0", """
  var a: int := dec(x);
  if a == 0 { return 0; }
  var b: int := dec(a);
  if b == 0 { return 0; }
  r := dec(b);"""),
    "call_then_loop": _early("p8", "x: int", "  requires x >= 0\n  ensures r >= 0", """
  if x == 0 { return 0; }
  var h: int := dec(x);
  var i: int := 0;
  while i < h
    invariant 0 <= i and i <= h
    decreases h - i
  {
    i := i + 1;
    if i > x { return 0; }
  }
  r := i;"""),
    "lemma_after_call_return": _early("p9", "x: int", "  requires x >= 0\n  ensures r == 0", """
  if x > 0 {
    var a: int := dec(x);
    if a == 0 { return 0; }
    nonneg(a);
  }
  r := 0;""", lemma="lemma nonneg(k: int)\n  requires k >= 0\n  ensures k >= 0\n{\n}\n"),
}

# name -> (text, one input the interpreter refutes)
EARLY_WRONG = {
    "after_return_not_taken": (_early("w1", "x: int", "  requires x >= 0\n  ensures r == 0", """
  if x > 5 { return 0; }
  var a: int := dec(x);
  r := 0;"""), (0,)),
    "branch_that_did_not_return": (_early("w2", "x: int, y: int",
                                          "  requires x >= 0 and y >= 0\n  ensures r == 0", """
  if x > 0 {
    if y > 0 { return 0; }
  } else {
    return 0;
  }
  var a: int := dec(y);
  r := 0;"""), (1, 0)),
    "second_round": (_early("w3", "n: int", "  requires n >= 0\n  ensures r == 0", """
  var k: int := 1;
  var i: int := 0;
  while i < 2
    invariant 0 <= i and i <= 2 and k >= 0 and (i == 0 ==> k == 1)
    decreases 2 - i
  {
    var a: int := dec(k);
    if i > 5 { return 0; }
    k := a;
    i := i + 1;
  }
  r := 0;"""), (0,)),
    "condition_needs_pre": (_early("w4", "x: int", "  requires x >= 0\n  ensures r == 0", """
  var a: int := dec(x);
  if a == 5 { return 0; }
  r := 0;"""), (0,)),
    "returned_value_needs_pre": (_early("w5", "x: int", "  requires x >= 0\n  ensures r >= 0", """
  if x > 9 { return 0; } else {
    var a: int := dec(x);
    return a;
  }"""), (0,)),
    "before_the_return": (_early("w6", "x: int", "  requires x >= 0\n  ensures r == 0", """
  var a: int := dec(x);
  if x == 0 { return 0; }
  r := 0;"""), (0,)),
    "more_than_the_post": (_early("w7", "x: int", "  requires x >= 0\n  ensures r == x", """
  var a: int := pad(x);
  if a < 0 { return 0; }
  r := a;""", method=_PAD), (0,)),
    "value_after_return_leaks": (_early("w8", "x: int", "  requires x >= 0\n  ensures x > 0 ==> r == 9", """
  var a: int := 7;
  if x > 0 { return a; }
  a := dec(10);
  r := a;"""), (1,)),
    "loop_value_after_return_leaks": (_early("w9", "n: int", "  requires n >= 0\n  ensures n > 0 ==> r == 4", """
  var v: int := 5;
  var i: int := 0;
  while i < 1
    invariant 0 <= i and i <= 1 and (i == 0 ==> v == 5) and (i == 1 ==> v == 4 and n <= 0)
    decreases 1 - i
  {
    if n > 0 { return v; }
    v := dec(v);
    i := i + 1;
  }
  r := v;"""), (1,)),
    "loop_after_return": (_early("w10", "n: int", "  requires n >= 2\n  ensures r == 0", """
  var i: int := n;
  while i > 0
    invariant i >= 0
    decreases i
  {
    if i == 1 { return 0; }
    var a: int := dec(i - 2);
    i := i - 1;
  }
  r := 0;"""), (2,)),
    "dead_object": (_early("w11", "p: ref, live: table, flag: int", "  requires p != null\n  ensures r == 0", """
  if flag == 0 { return 0; }
  var a: int := mem_read(live, p);
  r := 0;""", method=_READ), ("p", "dead", 1)),
}


def _early_lowered(text):
    import surface
    import tlib
    task = surface.parse(text)
    return task, tlib.lower(task, "spark")     # tlib also refuses an ill-formed program


def _refuted(task, args):
    import interp
    funs = interp.funs_of(task, task["body"])
    env = {p["name"]: v for p, v in zip(task["params"], args)}
    env[task["returns"][0]["name"]] = None
    assert all(interp.ev(c, env, funs, interp.St()) for c in task["requires"]), "input outside requires"
    try:
        interp.exec_body(task["body"], env, funs, interp.St())
    except interp.Undef:
        return True
    return not all(interp.ev(c, env, funs, interp.St()) for c in task["ensures"])


def test_method_calls_with_early_return_lower():
    for name, text in EARLY_RIGHT.items():
        _, src = _early_lowered(text)
        assert " F (" in src, name


def test_wrong_early_return_programs_lower_and_are_false():
    import interp
    for name, (text, args) in EARLY_WRONG.items():
        if args[0] == "p":
            args = (interp.Ref(1), interp.Table.of(0, {}), args[2])
        task, _ = _early_lowered(text)
        assert _refuted(task, args), name


def test_call_obligation_is_guarded_by_no_earlier_return():
    _, src = _early_lowered(EARLY_WRONG["after_return_not_taken"][0])
    escaped = "(if (X > Big_Integer'(5)) then True else False)"
    assert f"(if (not ({escaped})) then Dec (X) = Dec (X) else True)" in src


def test_loop_exit_by_return_evaluates_no_later_call():
    _, src = _early_lowered(EARLY_RIGHT["loop_after_only"])
    exit_arm = [line for line in src.splitlines() if "Esc => True" in line]
    assert exit_arm and not any("Dec (" in line for line in exit_arm)


def test_value_after_return_is_not_a_loop_precondition():
    _, src = _early_lowered(EARLY_RIGHT["call_then_loop"])
    pre = src[src.index("Pre  => ", src.index("function W_1")):]
    assert "Dec (" not in pre[:pre.index("Post =>")]
