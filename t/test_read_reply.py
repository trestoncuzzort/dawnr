"""The task in a model's reply: which block holds it, and its declarations in any order (t/read_reply.py)."""
import itertools
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer                                                   # noqa: E402
import ask_again                                                # noqa: E402
import fuzz_lower                                               # noqa: E402
import proof_repair                                             # noqa: E402
import read_reply                                               # noqa: E402
import spec_first                                               # noqa: E402
import surface                                                  # noqa: E402
import verify_py                                                # noqa: E402

FORMAT, GATE = "t 1\n", "gate loops\n"
HEAD = "task tri(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == sum_to(n)\n"
SPEC = "spec fun sum_to(n: int): int\n  decreases n\n= if n <= 0 then 0 else n + sum_to(n - 1)\n"
BODY = ("{\n  r := 0;\n  var i: int := 0;\n  while i < n\n    invariant 0 <= i and i <= n\n    invariant r == sum_to(i)\n"
        "    decreases n - i\n  {\n    i := i + 1;\n    r := r + i;\n  }\n}\n")
WHOLE = FORMAT + GATE + HEAD + SPEC + BODY
ENTRY = answer.entry_of("1 + ... + n.", ["assert tri(3) == 6", "assert tri(0) == 0"])


def fence(text, name="t"):
    return f"```{name}\n{text}```\n"


def test_every_order_of_the_declarations_is_read_as_the_one_task():
    for order in itertools.permutations([FORMAT, GATE, HEAD, SPEC]):
        for at in range(5):
            pieces = list(order[:at]) + [BODY] + list(order[at:])
            assert read_reply.parse("".join(pieces)) == surface.parse(WHOLE), pieces


def test_a_datatype_below_the_format_line_or_the_task_is_read():
    data = "datatype Shape = Dot | Box(w: int)\n"
    head = "task f(s: Shape) returns (r: int)\n  ensures r == size(s)\n"
    size = "spec fun size(s: Shape): int\n= case s { Dot => 0, Box(w) => w }\n"
    body = "{\n  r := size(s);\n}\n"
    right = surface.parse(data + FORMAT + head + size + body)
    for text in (FORMAT + data + head + size + body, FORMAT + head + size + body + data, FORMAT + size + data + head + body):
        assert read_reply.parse(text) == right


TWICE = "spec fun twice(n: int): int\n= sum_to(n) + sum_to(n)\n"


def names(text):
    return [f["name"] for f in read_reply.parse(text)["spec_funs"]]


def test_a_spec_function_stands_below_those_it_calls():
    """The rule is SPEC.md's (a spec function calls itself and earlier ones), and in three recorded runs 56 of the 274
    specifications that broke a rule broke only this one."""
    assert names(FORMAT + HEAD + TWICE + SPEC + BODY) == ["sum_to", "twice"]
    assert names(FORMAT + HEAD + BODY + TWICE + SPEC) == ["sum_to", "twice"]
    assert not fuzz_lower.check_wf(read_reply.parse(FORMAT + GATE + HEAD + TWICE + SPEC + BODY))


def test_spec_functions_that_need_no_moving_keep_their_order():
    one = "spec fun one(n: int): int\n= 1\n"
    assert names(FORMAT + HEAD + one + SPEC + TWICE + BODY) == ["one", "sum_to", "twice"]
    assert names(FORMAT + HEAD + SPEC + one + TWICE + BODY) == ["sum_to", "one", "twice"]


def test_spec_functions_that_call_each_other_are_left_as_written_and_refused():
    a = "spec fun a(n: int): int\n  decreases n\n= if n <= 0 then 0 else b(n - 1)\n"
    b = "spec fun b(n: int): int\n  decreases n\n= if n <= 0 then 1 else a(n - 1)\n"
    task = read_reply.parse(FORMAT + HEAD.replace("sum_to(n)", "a(n)") + a + b + "{\n  r := a(n);\n}\n")
    assert [f["name"] for f in task["spec_funs"]] == ["a", "b"] and fuzz_lower.check_wf(task)


OPTION = ("datatype Option = Nothing | Some(v: int)\nt 1\ntask f(n: int) returns (r: Option)\n"
          "  ensures n <= 0 ==> r == {0}Nothing\n  ensures n > 0 ==> r == {0}Some(n)\n"
          "{{\n  if n <= 0 {{\n    r := {0}Nothing;\n  }} else {{\n    r := {0}Some(n);\n  }}\n}}\n")


def test_a_constructor_named_without_its_type_is_that_constructor():
    """As in Dafny, where the name of a constructor is enough when only one datatype has it."""
    assert read_reply.parse(OPTION.format("")) == surface.parse(OPTION.format("Option."))


@pytest.mark.parametrize("more", ["spec fun Some(n: int): Option\n= Option.Nothing\n", "spec fun g(Nothing: int): int\n= Nothing\n"],
                         ids=["a spec function of that name", "a parameter of that name"])
def test_a_name_that_is_declared_is_what_it_is_declared_to_be(more):
    text = OPTION.format("Option.").replace("{\n  if", more + "{\n  if", 1).replace("r == Option.Some(n)", "r == Some(n)", 1)
    said = read_reply.parse(text)
    if "fun Some" in more:
        assert said == surface.parse(text)
    else:
        assert said["spec_funs"][0]["body"] == {"var": "Nothing"}


def test_a_constructor_two_datatypes_have_is_left_for_the_check_to_refuse():
    text = "datatype Other = Nothing | Full\n" + OPTION.format("")
    assert read_reply.parse(text)["ensures"][0] == surface.parse(text)["ensures"][0]
    assert fuzz_lower.check_wf(read_reply.parse(text))


def test_a_task_the_check_takes_is_never_touched():
    for text in (WHOLE, OPTION.format("Option."), FORMAT + HEAD + SPEC + TWICE + BODY):
        assert not fuzz_lower.check_wf(surface.parse(text)) and read_reply.parse(text) == surface.parse(text)


@pytest.mark.parametrize("text", [
    SPEC + FORMAT + HEAD + BODY + BODY, FORMAT + HEAD + BODY + HEAD + BODY, HEAD + SPEC + BODY, SPEC, FORMAT + SPEC + HEAD, "",
    SPEC + FORMAT + HEAD + BODY.replace("r := r + i", "r := r ** i")],
    ids=["two bodies", "two tasks", "no format line", "only a spec function", "no body", "nothing", "a fault in the body"])
def test_what_is_no_task_in_any_order_is_refused_with_the_parsers_first_words(text):
    with pytest.raises(surface.SurfaceError) as first:
        surface.parse(text)
    with pytest.raises(surface.SurfaceError) as said:
        read_reply.parse(text)
    assert str(said.value) == str(first.value)


def test_the_whole_task_in_a_later_block_is_read_when_the_first_is_a_fragment():
    reply = "First the sum:\n" + fence(SPEC) + "Now the task:\n" + fence(WHOLE) + "In Python:\n" + fence("def tri(n): ...\n", "python")
    assert surface.parse(read_reply.block(reply)) == surface.parse(WHOLE)


def test_a_first_block_that_is_a_task_is_read_as_before_and_so_is_a_reply_with_none():
    other = WHOLE.replace("n >= 0", "n >= 1")
    assert read_reply.block(fence(WHOLE) + fence(other)) == WHOLE
    assert read_reply.block(fence(SPEC) + fence("not t\n")) == SPEC
    assert read_reply.block("no block here") is None and read_reply.block(None) is None


SHUFFLED = fence(SPEC) + "and so\n" + fence(FORMAT + GATE + SPEC + HEAD + BODY)


def test_every_gate_reads_a_reply_this_way():
    spec = surface.parse(FORMAT + HEAD + SPEC + "{\n}\n")
    assert proof_repair.cheap(SHUFFLED, ENTRY, None)[1] == "ok" and proof_repair.cheap(SHUFFLED, ENTRY, spec)[1] == "ok"
    assert spec_first.accept(SHUFFLED, spec, ENTRY)[0] is not None
    assert verify_py._specification_in(SHUFFLED)[0] == surface.parse(WHOLE)
    assert ask_again.complaint(SHUFFLED) is None
    broken = SHUFFLED.replace("r := 0;", "r := missing;")
    assert "missing" in ask_again.complaint(broken) and "missing" in answer._detail(broken, ENTRY, "not well formed")
    assert "missing" in spec_first.proof_witnesses(broken, spec, ENTRY, "not well formed")[0]
