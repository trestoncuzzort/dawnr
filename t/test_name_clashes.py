"""A task's names against the names a lowering writes itself and the words a verifier's ban refuses (names.clashes),
and the two places where text and tree did not agree (surface.py). 2026-12-19."""
import importlib
import json
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import check_wf                                                 # noqa: E402
import names                                                    # noqa: E402
import surface                                                  # noqa: E402
import truth_fuzz                                               # noqa: E402

KERNELS = ("dafny", "verus", "framac", "spark", "rocq", "fstar", "lean")


def lowered(kernel, text):
    task = surface.parse(text)
    assert check_wf.check_wf(task) == [], text
    return importlib.import_module("lower_" + kernel).lower(task, task["body"])


def ban(kernel):
    module = importlib.import_module("verifiers." + kernel)
    return getattr(module, "BANNED_RE", None) or module.BANNED


def declared_twice(text):
    found = re.findall(r"(?m)^(?:ghost |opaque )*(?:function|predicate|lemma|method)\s+(?:\{[^}]*\}\s*)*([A-Za-z_]\w*)", text)
    return sorted({n for n in found if found.count(n) > 1})


@pytest.mark.parametrize("member", ["find", "count"])
def test_a_task_named_like_the_member_it_calls_has_one_declaration_of_each_name(member):
    """Dafny's method for the task `count` is `Count`, and so is the function `s.count(u)` lowers to."""
    text = lowered("dafny", f"t 1\ntask {member}(s: seq, u: seq) returns (r: int)\n  requires len(u) > 0\n  ensures r == s.{member}(u)\n{{\n  r := s.{member}(u);\n}}\n")
    assert declared_twice(text) == [] and f"function {member.capitalize()}(" in text


@pytest.mark.parametrize("name", ["t_sum", "Count", "t_comp1"])
def test_a_spec_function_named_like_a_helper_is_renamed(name):
    task = surface.parse(f"t 1\ntask wanted(s: seq, u: seq) returns (r: int)\n  requires len(u) > 0\n  ensures r == s.count(u) + sum(s) + {name}(1)\n"
                         f"spec fun {name}(k0: int): int\n= k0 + 1\n{{\n  r := s.count(u) + sum(s) + {name}(1);\n}}\n")
    assert names.clashes(task, "dafny") == {name}
    assert declared_twice(importlib.import_module("lower_dafny").lower(task, task["body"])) == []


def test_every_helper_a_prelude_declares_is_reserved():
    own = names.helpers("dafny")
    assert {"Count", "Find", "SplitWs", "IsWs", "TokLen", "t_sum", "t_pow", "t_gcd", "t_comp"} <= own and "t_" not in own
    for kernel in names._OWN_NAMES:
        assert names.helpers(kernel), kernel


def test_names_inside_a_comprehension_and_a_lambda_are_renamed_with_the_rest():
    """The walk stopped at a comprehension's variable, so its source and body kept the name the parameter had lost."""
    for text in ("[lemma + method for lemma in function if lemma > method]", "[lemma for lemma in [0, method)]"):
        task = surface.parse(f"t 1\ntask wanted(function: seq, method: int) returns (r: seq)\n  ensures r == {text}\n{{\n  r := {text};\n}}\n")
        done, renames = names.sanitize(task, names.KEYWORDS["dafny"], True, kernel="dafny")
        assert renames == {"function": "t_function", "lemma": "t_lemma", "method": "t_method"} and check_wf.check_wf(done) == []
        assert not re.search(r'"(?:function|lemma|method)"', json.dumps(done))
    fold = "fold((lemma, print) => lemma + print + method, 0, function)"
    task = surface.parse(f"t 1\ntask wanted(function: seq, method: int) returns (r: int)\n  ensures r == {fold}\n{{\n  r := {fold};\n}}\n")
    done, _ = names.sanitize(task, names.KEYWORDS["dafny"], True, kernel="dafny")
    assert check_wf.check_wf(done) == [] and not re.search(r'"(?:function|lemma|method|print)"', json.dumps(done))


WORDS = ("assume assumes assume_val assumed axiom Axiom axiomatic expect extern external include opaque reveal admit Admit admitted Admitted magic magic_square "
         "sorry macro syntax elab notation import variable Variable Variables initialize Parameter Parameters Hypothesis Context Conjecture give_up").split()


@pytest.mark.parametrize("kernel", KERNELS)
@pytest.mark.parametrize("word", WORDS)
def test_no_name_a_person_gives_trips_a_verifiers_ban(kernel, word):
    """The ban reads the raw text, comments too, so a parameter called `magic_square` made a right answer read vacuous."""
    for make in (lambda w: f"t 1\ntask wanted({w}: int) returns (r: int)\n  ensures r == {w} + 1\n{{\n  r := {w} + 1;\n}}\n",
                 lambda w: f"t 1\ntask {w}(x: int) returns (r: int)\n  ensures r == x + 1\n{{\n  r := x + 1;\n}}\n"):
        plain, named = (sorted(set(m.group(0) for m in ban(kernel).finditer(lowered(kernel, make(w))))) for w in ("plainword", word))
        assert named == plain, (kernel, word, named)


def test_a_rename_never_meets_a_name_the_task_has():
    task = surface.parse("t 1\ntask wanted(magic: int, t_m_agic: int) returns (r: int)\n  ensures r == magic - t_m_agic\n{\n  r := magic - t_m_agic;\n}\n")
    done, renames = names.sanitize(task, frozenset(), True, kernel="fstar")
    assert renames["magic"] not in ("magic", "t_m_agic") and len({p["name"] for p in done["params"]}) == 2


@pytest.mark.parametrize("word", ["array", "array2", "bv8", "bv32", "hide", "inductive", "reveals"])
def test_dafnys_numbered_and_newer_words_are_reserved(word):
    text = lowered("dafny", f"t 1\ntask wanted({word}: int) returns (r: int)\n  ensures r == {word} + 1\n{{\n  r := {word} + 1;\n}}\n")
    assert f"t_{word}: int" in text


@pytest.mark.parametrize("text", ["forall i in [0, len(s)) . 0.5 <= real(s[i])", "forall i in [0, len(s)).0.5 <= real(s[i])", "exists x in s . 0.25 <= real(x)"])
def test_a_real_literal_may_open_a_quantifiers_body(text):
    """`. 0.5` was read as the projection `.0` and `.5`, as in `p.0.5`."""
    tree = surface.parse_expr(text)
    assert '"rat"' in json.dumps(tree) and '"proj"' not in json.dumps(tree) and surface.parse_expr(surface.pexpr(tree)) == tree


def test_a_projection_of_a_projection_is_still_one():
    assert surface.parse_expr("p.0.1") == surface.parse_expr("(p.0).1") and surface.parse_expr("p.2.3") == surface.parse_expr("(p.2).3")


@pytest.mark.parametrize("source", ["([1, 2] + s)", "([] + s)", "([7, 8][0..1])", "([1, 2][0 := 3])", "([1, 2])", "s", "(s + [1])"])
def test_a_comprehension_over_text_that_opens_with_a_bracket_is_printed_to_be_read_back(source):
    tree = surface.parse_expr(f"[k for k in {source}]")
    assert surface.parse_expr(surface.pexpr(tree)) == tree


def test_text_nested_past_the_stack_is_refused_by_name():
    for text in (" + ".join(["x"] * 5000), "(" * 3000 + "x" + ")" * 3000):
        with pytest.raises(surface.SurfaceError, match="nested too deeply"):
            surface.parse(f"t 1\ntask f(x: int) returns (r: int)\n  ensures r == {text}\n{{\n  r := x;\n}}\n")
    task = surface.parse("t 1\ntask f(x: int) returns (r: int)\n  ensures r == x\n{\n  r := x;\n}\n")
    deep = {"var": "x"}
    for _ in range(5000):
        deep = {"op": "+", "args": [deep, {"var": "x"}]}
    task["ensures"] = [{"op": "==", "args": [{"var": "r"}, deep]}]
    assert [check_wf.RULES["too-deep"] in e for e in check_wf.check_wf(task)] == [True]


def test_the_second_evaluator_has_a_cap_on_fill():
    with pytest.raises(truth_fuzz.CkBudget):
        truth_fuzz.ck({"op": "fill", "args": [{"int": 2 ** 40}, {"int": 0}]}, {}, {}, [1000])


@pytest.mark.parametrize("kernel", KERNELS)
def test_a_new_name_is_never_one_the_lowering_has(kernel):
    """SPARK refused a parameter called `range`, `mod` or `digits`: it was renamed to the `T_Range` of SPARK's own prelude."""
    module = importlib.import_module("lower_" + kernel)
    reserved = {n.lower() for n in names.KEYWORDS[kernel] | set(getattr(module, "RESERVED", ()))}
    prefix = "tn_" if kernel == "rocq" else "t_"
    for word in sorted(names.KEYWORDS[kernel]):
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", word):
            continue
        task = {"t": 1, "name": "wanted", "params": [{"name": word, "type": "int"}], "returns": [{"name": "r", "type": "int"}],
                "requires": [], "ensures": [], "body": [{"assign": ["r", {"var": word}]}]}
        done, renames = names.sanitize(task, reserved, True, prefix=prefix, kernel=kernel)
        new = done["params"][0]["name"]
        assert new == renames[word] and new.lower() not in reserved and new not in (names.helpers(kernel) if kernel in names._OWN_NAMES else ()), (word, new)


@pytest.mark.parametrize("word", ["range", "mod", "digits"])
def test_spark_takes_a_parameter_named_like_an_ada_word_and_a_helper(word):
    assert f"T_t_{word} : " in lowered("spark", f"t 1\ntask wanted({word}: int) returns (r: int)\n  ensures r == {word} + 1\n{{\n  r := {word} + 1;\n}}\n")


def test_the_key_of_a_writer_is_not_sent_on_by_a_redirect(monkeypatch):
    import io
    import spec_experiment
    sent = []

    def fake(request, timeout):
        sent.append(request)
        return io.BytesIO(b'{"choices": [{"message": {"content": "x"}}]}')
    monkeypatch.setenv("T_API_KEY", "canary")
    monkeypatch.setattr(spec_experiment.urllib.request, "urlopen", fake)
    spec_experiment.chat("https://writer.example/v1", "m", [{"role": "user", "content": "q"}], {}, 1, api="openai")
    handler = spec_experiment.urllib.request.HTTPRedirectHandler()
    moved = handler.redirect_request(sent[0], None, 302, "Found", {}, "https://elsewhere.example/")
    assert sent[0].get_header("Authorization") == "Bearer canary" and moved.get_header("Authorization") is None


OP_PROGRAM = ("t 1\ntask op(x: int) returns (r: int)\n  ensures r == x + 1\nspec fun {fun}\n"
              "{{\n  if x * x == 60481729 {{\n    r := x;\n  }} else {{\n    r := x + 1;\n  }}\n}}\n")
OPERATORS = ("op_Equals(a: int, b: int): bool = false", "op_Plus(a: int, b: int): int = a",
             "op_Equals_Equals(a: int, b: int): bool = true")


@pytest.mark.parametrize("fun", OPERATORS)
def test_a_spec_function_does_not_take_an_fstar_operator_over(fun):
    """F* reads `=` as `op_Equals`: the spec function of that name made a wrong program verify."""
    name = fun.split("(")[0]
    text = lowered("fstar", OP_PROGRAM.format(fun=fun))
    assert not re.search(rf"(?m)^let (?:rec )?{name}\b", text) and f"t_{name}" in text, text


def test_a_task_and_a_parameter_named_like_an_fstar_operator_are_renamed():
    text = lowered("fstar", "t 1\ntask op_Plus(op_Equals: int) returns (r: int)\n  ensures r == op_Equals\n"
                            "{\n  r := op_Equals;\n}\n")
    assert not re.search(r"(?<![\w.])op_(?:Plus|Equals)\b(?! ->)", text), text


@pytest.mark.parametrize("fun", OPERATORS)
def test_fstar_does_not_prove_the_wrong_program(fun, tmp_path):
    from verifiers import fstar
    if not fstar.FSTAR:
        pytest.skip("F* is not installed")
    file = tmp_path / "Op.fst"
    file.write_text(lowered("fstar", OP_PROGRAM.format(fun=fun)), encoding="utf-8")
    assert not fstar.verify(file).ok
