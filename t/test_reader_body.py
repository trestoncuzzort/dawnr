"""t/reader_body.py: the body the Rust reader reads, under a contract a model wrote. The tests that read Rust need the
grammar helper, Dafny and a sandbox for Rust; they are skipped where one is missing."""
import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import fuzz_lower                                               # noqa: E402
import reader_body                                              # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import rust_syntax                                              # noqa: E402
import spec_check                                               # noqa: E402
import spec_experiment as se                                    # noqa: E402
import spec_given                                               # noqa: E402
import surface                                                  # noqa: E402
import verify_py                                                # noqa: E402
from verifiers import dafny                                     # noqa: E402

needs_reader = pytest.mark.skipif(not (rust_syntax.available() and dafny.DAFNY and rust_sandbox.available()),
                                  reason="the grammar helper, Dafny or a sandbox for Rust is missing here")
ALL = {k: "verified / refuted" for k in spec_check.KERNELS}

# what t/lift_rust.py gives for `fn down(n: u64, k: u64) -> u64`
LIFTED = surface.parse("""t 1
gate loops
task down__down(n: int, k: int) returns (result: int)
  requires n >= 0
  requires k >= 0
  ensures result >= 0
{
  var r: int := n;
  while r > 0
    invariant forall i in [0, r) . i >= 0
    decreases r
  {
    r := r - 1;
  }
  result := r + k;
}
""")


def contract(params="n: int, k: int", result="r: int", ensures="r == k", more=""):
    return surface.parse(f"t 1\ntask down({params}) returns ({result})\n  requires n >= 0\n  requires k >= 0\n"
                         f"  ensures {ensures}\n{more}{{\n}}\n")


def gives(task, **env):
    return se.run_point(task, {"args": [("int", v) for v in env.values()], "expected": ("int", env["k"])})


def test_the_body_goes_under_the_contract_and_the_contract_stays_as_it_was():
    spec = contract()
    before = copy.deepcopy(spec)
    task, why = reader_body.under(spec, LIFTED)
    assert why is None and spec == before and spec_given.kept(spec, task) is None and not fuzz_lower.check_wf(task)
    assert task["requires"] == spec["requires"] and task["ensures"] == spec["ensures"]        # none of the reader's own


def test_a_local_with_the_name_of_the_contracts_result_gets_another():
    """`r` is a local of the body and the result of the contract. Were they one variable, the program would be another."""
    task, _why = reader_body.under(contract(), LIFTED)
    local = task["body"][0]["var"]["name"]
    assert local != "r" and task["body"][-1]["assign"][0] == "r"
    assert gives(task, n=3, k=5)["verdict"] == "pass"


def test_parameters_are_matched_by_position_and_may_trade_names():
    """The examples give arguments by position, so a contract that swaps two names means the same two arguments."""
    swapped = contract(params="k: int, n: int", ensures="r == n")
    task, why = reader_body.under(swapped, LIFTED)
    assert why is None and surface.pexpr(task["body"][0]["var"]["init"]) == "k"
    assert surface.pexpr(task["body"][-1]["assign"][1]).endswith("+ n")


def test_a_spec_function_of_the_contract_is_not_taken_for_a_local():
    task, why = reader_body.under(contract(result="out: int", ensures="out == r(k)",
                                           more="spec fun r(i: int): int\n= i\n"), LIFTED)
    assert why is None and not fuzz_lower.check_wf(task) and task["body"][0]["var"]["name"] != "r"
    assert surface.pexpr(task["ensures"][0]) == "out == r(k)"


def test_a_measure_for_a_body_that_does_not_call_itself_is_left_out():
    """A model writes the task's `decreases` for the recursion it has in mind. It is part of the proof, not of the
    specification (t/spec_given.py), and a body that does not call itself may not carry one."""
    spec = dict(contract(), decreases={"var": "n"})
    task, why = reader_body.under(spec, LIFTED)
    assert why is None and "decreases" not in task and not fuzz_lower.check_wf(task) and spec_given.kept(spec, task) is None


@pytest.mark.parametrize("spec, word", [
    (contract(params="n: int, k: int, m: int"), "3 parameters"),
    (contract(params="n: int, k: bool"), "`k`"),
    (contract(result="r: bool", ensures="r == true"), "the result")], ids=["count", "parameter type", "result type"])
def test_a_contract_of_another_shape_is_refused_with_what_differs(spec, word):
    task, why = reader_body.under(spec, LIFTED)
    assert task is None and word in why


def test_a_reading_that_carries_more_than_a_body_is_refused_by_name():
    task, why = reader_body.under(contract(), dict(LIFTED, spec_funs=[{"name": "g"}]))
    assert task is None and "spec_funs" in why


def test_a_missing_helper_is_said_and_stops_nothing(monkeypatch, tmp_path):
    def missing(*_a, **_k):
        raise rust_syntax.Unavailable("the grammar helper is not built")
    monkeypatch.setattr(reader_body.lift_rust, "lift", missing)
    r = reader_body.read("pub fn f(n: u64) -> u64 { n }\n", "f")
    assert r == {"task": None, "why": "the grammar helper is not built"}


def test_a_fault_in_the_reader_is_recorded_and_stops_nothing(monkeypatch):
    """The step is an addition: a function `verify` can handle without it must not be lost to it."""
    def broken(*_a, **_k):
        raise KeyError("block")
    monkeypatch.setattr(reader_body.lift_rust, "lift", broken)
    r = reader_body.read("pub fn f(n: u64) -> u64 { n }\n", "f")
    assert r == {"task": None, "why": "the reader failed: KeyError: 'block'"}


def student(*replies):
    queue, asked = list(replies), []

    def decode(conversations, temperature, salt, first, max_new):
        asked.append(conversations[0])
        return [(queue.pop(0) if queue else "no answer", True, 0)]
    decode.asked = asked
    return decode


def prover(cells_for):
    return lambda tasks, jobs: {task["name"]: cells_for(task) for task in tasks}


DOUBLE = "/// Twice the number.\npub fn double(n: u32) -> u32 {\n    2 * n\n}\n"
SPEC = "```t\nt 1\ntask double(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == 2 * n\n{\n}\n```"
BODY = SPEC.replace("{\n}", "{\n  r := 2 * n;\n}")


def by_specification(model, reader, cells=ALL, source=DOUBLE, answers=1,
                     tests=("assert double(3) == 6", "assert double(0) == 0")):
    cells_for = cells if callable(cells) else lambda task: cells
    f = rust_read.read_function(source)
    with rust_subject.RustSubject(f) as subject:
        entry, _ = verify_py.entry_for(f, list(tests), subject=subject)
        return verify_py.by_specification(entry, f, model, specs=1, answers=answers, prover=prover(cells_for),
                                          subject=subject, reader=reader)


@needs_reader
def test_the_readers_body_is_proved_and_shown_without_asking_the_model_for_one():
    model = student(SPEC)
    r = by_specification(model, lambda: reader_body.read(DOUBLE, "double"))
    assert r["shown"] and len(model.asked) == 1 and r["bodies asked"] == 0, r["refused"]
    assert r["reader"] == {"read": True, "why": None, "shown": True} and r["shown"]["body"] == "read from your Rust"
    said = verify_py.render(r)
    assert "Its body was read from your Rust by rule; the model wrote only the specification." in said


@needs_reader
def test_the_readers_body_goes_through_every_check_a_models_body_goes_through():
    """A reading that answers otherwise than the compiled function is refused, whatever the provers say of it."""
    wrong = reader_body.read(DOUBLE.replace("2 * n", "if n == 7 { 0 } else { 2 * n }"), "double")
    model = student(SPEC, BODY)
    r = by_specification(model, lambda: wrong)
    assert r["shown"] and "body" not in r["shown"] and r["reader"]["shown"] is False and r["bodies asked"] == 1
    said = "specification 1, body read from your Rust: it does not answer as your function does (`double(*[7]) == 0`"
    assert any(x.startswith(said) for x in r["refused"]), r["refused"]
    assert "read from your Rust by rule" not in verify_py.render(r)


@needs_reader
def test_when_the_body_is_not_proved_the_model_is_asked_as_before():
    model = student(SPEC, BODY)
    r = by_specification(model, lambda: reader_body.read(DOUBLE, "double"), cells={k: "unproved / unproved" for k in ALL})
    assert r["shown"] is None and len(model.asked) == 2 and r["reader"]["shown"] is False
    assert "specification 1, body read from your Rust: no prover proved it" in r["refused"]


@needs_reader
def test_a_function_the_reader_cannot_read_goes_on_as_before_and_the_record_says_why():
    model = student(SPEC, BODY)
    r = by_specification(model, lambda: {"task": None, "why": "bitvector: `^`"})
    assert r["shown"] and r["reader"] == {"read": False, "why": "bitvector: `^`", "shown": False} and len(model.asked) == 2


@needs_reader
def test_the_file_is_not_read_before_a_contract_is_supported():
    """Reading takes a run of Dafny, so it waits until there is a contract to put the body under."""
    read = []
    r = by_specification(student(SPEC.replace("2 * n", "3 * n")), lambda: read.append(1) or {"task": None, "why": "x"})
    assert r["shown"] is None and not read and "reader" not in r


ADDS_UP = ("/// 1 + 2 + ... + n.\npub fn adds_up(n: u32) -> u32 {\n    let mut s: u32 = 0;\n    let mut i: u32 = 0;\n"
           "    while i < n {\n        i = i + 1;\n        s = s + i;\n    }\n    s\n}\n")
ADDS_UP_SPEC = "```t\nt 1\ntask adds_up(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == n * (n + 1) / 2\n{\n}\n```"
ADDS_UP_TESTS = ("assert adds_up(3) == 6", "assert adds_up(0) == 0", "assert adds_up(10) == 55")


@needs_reader
def test_a_loop_dafny_does_not_prove_as_read_costs_no_run_of_the_other_provers():
    """Nobody has written the loop's invariants, so seven provers would each spend their time on a proof that is not
    there. Dafny answers for them in seconds."""
    proved = []
    r = by_specification(student(ADDS_UP_SPEC), lambda: reader_body.read(ADDS_UP, "adds_up"), source=ADDS_UP, answers=0,
                         tests=ADDS_UP_TESTS, cells=lambda task: proved.append(task["name"]) or ALL)
    assert r["shown"] is None and r["reader"]["read"] and not proved
    assert r["refused"] == ["specification 1, body read from your Rust: "
                            "Dafny does not prove it with the loop's invariants still missing"]


@needs_reader
def test_a_loop_dafny_proves_as_read_goes_to_all_the_provers(monkeypatch):
    monkeypatch.setattr(reader_body.invariant_repair, "diagnose", lambda task: {"verified": True})
    r = by_specification(student(ADDS_UP_SPEC), lambda: reader_body.read(ADDS_UP, "adds_up"), source=ADDS_UP, answers=0,
                         tests=ADDS_UP_TESTS)
    assert r["shown"] and r["shown"]["proved by"] == 7


@needs_reader
def test_a_loop_read_wrongly_is_told_apart_from_one_that_is_not_proved():
    """The comparison with the compiled function comes before any prover: a fault of the reader must not hide behind a
    missing invariant."""
    wrong = reader_body.read(ADDS_UP.replace("    s\n}", "    if n == 7 { 0 } else { s }\n}"), "adds_up")
    r = by_specification(student(ADDS_UP_SPEC), lambda: wrong, source=ADDS_UP, answers=0, tests=ADDS_UP_TESTS)
    said = "it does not answer as your function does (`adds_up(*[7]) == 0`"
    assert wrong["task"] and any(said in x for x in r["refused"]), r["refused"]
