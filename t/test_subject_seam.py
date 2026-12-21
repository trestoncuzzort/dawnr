"""The seam that lets the checks behind dawnr verify hold a specification against a function in another language:
spec_gate.judge, verify_probes.check and verify_probes.measure take a `subject` (t/rust_subject.py is the real one)
and keep their Python path as it is. The person's own function is the oracle, as VERT checks a model-written Rust
program against an oracle program by property-based testing (arXiv:2404.18852), and an answer is kept only when the
independent artifacts agree, as in Clover (arXiv:2310.17807). Setting aside an input where the function gives no
answer is this check's own rule. These tests use a fake subject over a Python function."""
import contextlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer                                                   # noqa: E402
import python_seeds                                             # noqa: E402
import spec_check                                               # noqa: E402
import spec_first_rows                                          # noqa: E402
import spec_gate                                                # noqa: E402
import surface                                                  # noqa: E402
import to_python                                                # noqa: E402
import verify_probes                                            # noqa: E402
import verify_py                                                # noqa: E402

TASK = surface.parse("t 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 * n;\n}\n")
TESTS = ["assert double(3) == 6", "assert double(0) == 0"]
ENTRY = answer.entry_of("Twice the number.", TESTS, typed=True)
ALL = {k: "verified / refuted" for k in spec_check.KERNELS}


def t(ensures, body=""):                                        # as in t/test_verify_py.py
    return f"```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures {ensures}\n{{\n{body}}}\n```"


BODY = t("r == 2 * n", "  r := 2 * n;\n")


def student(*replies):
    queue = list(replies)
    asked = []

    def decode(conversations, temperature, salt, first, max_new):
        asked.append(conversations[0])
        return [(queue.pop(0) if queue else "no answer", True, 0)]
    decode.asked = asked
    return decode


def prover(cells_for):
    return lambda tasks, jobs: {task["name"]: cells_for(task) for task in tasks}


class Fake:
    """A subject over a Python function `f` that gives no answer where `none_when` holds."""
    language, fence, LoadError, NoAnswer, adapters = "Rust", "rust", RuntimeError, (LookupError,), []

    def __init__(self, f, none_when=None):
        self.f, self.none_when = f, none_when or (lambda *args: False)

    def answer(self, args):
        if self.none_when(*args):
            raise LookupError("no answer here")
        return self.f(*args)

    def more_inputs(self, function, inputs):
        return inputs

    def more_examples(self, function, tests):
        return list(tests)

    def run_examples(self, asserts):
        return {"status": "ran", "verdicts": ["pass"] * len(asserts), "all_pass": True}

    def session(self, entry):
        def oracle(*args):
            if self.none_when(*args):
                raise LookupError("no answer here")
            return self.f(*args)
        return contextlib.nullcontext(), oracle

    def run_rows(self, rows):
        verdicts = []
        for row in rows:
            args = verify_probes.unpack(row["args"])
            if self.none_when(*args):
                verdicts.append("none")
            else:
                verdicts.append("pass" if to_python._t_same(self.f(*args), verify_probes.unpack(row["answer"])) else "fail")
        return verdicts

    def seeds(self, src, fn):
        return {}, {}, None

    def texts(self, src, fn):
        return [], [], None


def test_a_specification_is_held_against_a_subject_instead_of_python():
    held = spec_gate.judge(TASK, ENTRY, "fn double", subject=Fake(lambda n: 2 * n))
    assert held["passes"] and held["agreement"]["draws"] >= spec_check.MIN_DRAWS
    assert not spec_gate.judge(TASK, ENTRY, "fn double", subject=Fake(lambda n: 2 * n + (n == 3)))["passes"]


def test_a_subject_that_does_not_load_is_said_in_its_own_language():
    class Broken(Fake):
        LoadError = KeyError

        def session(self, entry):
            raise KeyError("E0432")
    assert spec_gate.judge(TASK, ENTRY, "fn double", subject=Broken(None))["why"].startswith("the Rust does not load")


def test_inputs_with_no_answer_are_set_aside_and_counted():
    same = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Fake(lambda n: 2 * n, none_when=lambda n: n == 7))
    assert same["agrees"] and same["set aside"] == 1 and same["inputs"] == len(same["probes"]) >= verify_probes.MIN_COMPARED
    assert not any(verify_probes.unpack(row["args"]) == [7] for row in same["probes"])


def test_a_different_answer_is_named_and_nothing_agrees():
    same = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Fake(lambda n: 0 if n == 7 else 2 * n))
    assert not same["agrees"] and not same.get("abstained") and "double(*[7])" in same["first"]


def test_too_few_answers_after_setting_some_aside_is_an_abstention():
    same = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Fake(lambda n: 2 * n, none_when=lambda n: n not in (0, 3)))
    assert not same["agrees"] and same["abstained"] and "too few to compare" in same["why"]


def test_an_example_that_gets_no_answer_is_an_abstention_that_says_so():
    class Flaky(Fake):                                          # answers everything except the example rows
        def run_rows(self, rows):
            return ["none" if "example" in row else "pass" for row in rows]
    same = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Flaky(lambda n: 2 * n))
    assert not same["agrees"] and same["abstained"] and "gave no answer at its own example `double(3) == 6`" in same["why"]


def test_the_integers_to_try_come_from_the_subject():
    class Seeded(Fake):
        def seeds(self, src, fn):
            return {123456: None}, {0: {123456: None}}, None
    same = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Seeded(lambda n: 7 if n == 123456 else 2 * n))
    assert not same["agrees"] and "double(*[123456])" in same["first"] and same["seeding"]["mined literals"] == 1


def test_the_characters_and_texts_to_try_come_from_the_subject():
    # a program that returns its text is held against a function that moves every plus sign behind the letters and
    # digits and answers on nothing else; the ordinary inputs are control characters, which it does not answer on
    unchanged = surface.parse("t 1\ntask pluses_last(s: seq) returns (r: seq)\n  ensures r == s\n{\n  r := s;\n}\n")
    tests = ["assert pluses_last('ab') == 'ab'", "assert pluses_last('') == ''", "assert pluses_last('hello') == 'hello'"]

    def pluses_last(s):
        return "".join(c for c in s if c != "+") + "+" * s.count("+")

    def unknown(s):
        return not all(c.isalnum() or c == "+" for c in s)

    class Written(Fake):
        def texts(self, src, fn):
            return ["+"], [], None
    same = verify_probes.check(unchanged, "fn pluses_last", "pluses_last", tests, subject=Written(pluses_last, none_when=unknown))
    assert not same["agrees"] and not same.get("abstained") and same["first"] == "assert pluses_last(*['a+b']) == 'a+b'"
    tried = same["seeding"]["text inputs"]
    assert tried["characters"] == 1 and tried["texts"] == 0 and tried["attempted"] == 7 and tried["skipped inputs"] == {}
    assert tried["added"] + tried["already drawn"] == 7 and tried["added"] >= 6


def test_a_function_that_takes_no_text_is_not_asked_for_its_texts():
    class Unasked(Fake):
        def texts(self, src, fn):
            raise AssertionError("asked")
    plain = verify_probes.check(TASK, "fn double", "double", TESTS, subject=Unasked(lambda n: 2 * n))
    assert plain["agrees"] and "text inputs" not in plain["seeding"]


UNCHANGED = surface.parse("t 1\ntask same(s: seq) returns (r: seq)\n  ensures r == s\n{\n  r := s;\n}\n")
SAME_TESTS = ["assert same('ab') == 'ab'", "assert same('') == ''"]


def test_a_file_whose_texts_cannot_be_read_is_said_and_the_comparison_goes_on():
    class Broken(Fake):
        def texts(self, src, fn):
            raise KeyError("x")
    same = verify_probes.check(UNCHANGED, "fn same", "same", SAME_TESTS, subject=Broken(lambda s: s))
    # verify_py.render prints the top one as "Rust seed mining failed (KeyError)."
    assert same["agrees"] and same["seeding"]["mining error"] == "KeyError" == same["seeding"]["text inputs"]["mining error"]


def test_a_text_input_whose_answer_cannot_be_recorded_is_an_abstention_that_keeps_its_report(monkeypatch):
    class Written(Fake):
        def texts(self, src, fn):
            return ["+"], [], None
    probe = verify_probes.Comparison.probe

    def odd(self, env, *budget):
        if env.get("s") == tuple(map(ord, "a+b")):
            raise python_seeds.Unrecordable("the Python call cannot represent complex")
        return probe(self, env, *budget)
    monkeypatch.setattr(verify_probes.Comparison, "probe", odd)
    same = verify_probes.check(UNCHANGED, "fn same", "same", SAME_TESTS, subject=Written(lambda s: s))
    assert not same["agrees"] and same["abstained"] and same["why"] == "the Python call cannot represent complex"
    assert same["seeding"]["unrecordable"] == same["why"] == same["seeding"]["text inputs"]["unrecordable"]


def test_each_of_two_text_parameters_gets_the_written_texts():
    joined = surface.parse("t 1\ntask joined(s: seq, u: seq) returns (r: seq)\n  ensures r == s + u\n{\n  r := s + u;\n}\n")
    tests = ["assert joined('ab', 'cd') == 'abcd'", "assert joined('', 'x') == 'x'"]

    class Written(Fake):
        def texts(self, src, fn):
            return [], ["x+y"], None
    # the function differs from the program only where its second text is the one its file holds
    same = verify_probes.check(joined, "fn joined", "joined", tests,
                               subject=Written(lambda s, u: u + s if u == "x+y" else s + u))
    assert not same["agrees"] and same["first"] == "assert joined(*['ab', 'x+y']) == 'abx+y'"
    assert same["seeding"]["text inputs"]["attempted"] == 2


def test_the_questions_show_rust_in_a_rust_fence_and_python_as_before():
    assert "A Rust function:\n```rust\nfn double" in spec_first_rows.spec_question(ENTRY, "fn double", language="rust")[1]["content"]
    assert "A Rust function for the same problem:\n```rust\n" in spec_first_rows.proof_question(TASK, "fn double", language="rust")[1]["content"]
    assert "A Python solution:\n```python\ndef double" in spec_first_rows.spec_question(ENTRY, "def double")[1]["content"]
    assert "A Python solution to the same problem:\n```python\ndef double" in spec_first_rows.proof_question(TASK, "def double")[1]["content"]


def test_a_python_result_prints_as_before():                    # passes before this task and after it
    shown = {"program": "t 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 * n;\n}",
             "proved by": 7, "provers": ["dafny", "lean"], "undecided": [], "same as yours on": 12, "seeding": {},
             "behind the specification": {"tests passed": 2, "agrees with the Python on": 100, "mutated outputs rejected": 1.0, "cross outputs rejected": None}}
    text = verify_py.render({"fn": "double", "tests": [], "refused": [], "stages": [], "shown": shown})
    assert text.splitlines()[0] == "MATCH: t program proved by 7 of 7 provers. Python `double` matched it on 12 compared inputs."
    assert text.splitlines()[-1].endswith("The Python function can differ on other inputs.")
    assert "set aside" not in text and "adapter" not in text and "Rust" not in text


def test_examples_are_drawn_through_a_subject_and_an_input_with_no_answer_is_passed_over():
    function = {"fn": "double", "kinds": ["int"], "params": ["n"], "written": ["i64"], "doc": "", "code": "fn double"}
    tests = verify_py.drawn_tests(function, subject=Fake(lambda n: 2 * n, none_when=lambda n: n == 0))
    assert tests[0] == "assert double(2) == 4" and len(tests) == verify_py.EXAMPLES and not any("double(0)" in line for line in tests)
    entry, drawn = verify_py.entry_for(function, [], subject=Fake(lambda n: 2 * n))
    assert drawn and entry["rec"]["text"] == "Write `double`, the function the Rust solution below computes."


def test_the_whole_route_runs_on_a_subject_and_the_result_says_what_it_was():
    function = {"fn": "double", "kinds": ["int"], "params": ["n"], "written": ["i64"], "doc": "Twice the number.", "code": "fn double", "shown": "fn double"}
    subject = Fake(lambda n: 2 * n, none_when=lambda n: n == 7)
    subject.adapters = ["posed with `i64` for `T`"]
    r = verify_py.by_answers(ENTRY, function, student(BODY), answers=1, prover=prover(lambda task: ALL), subject=subject)
    shown = r["shown"]
    assert r["language"] == "Rust" and r["adapters"] == ["posed with `i64` for `T`"]
    assert shown["language"] == "Rust" and shown["set aside"] == 1 and "agrees with the Rust on" in shown["behind the specification"]
    text = verify_py.render(r)
    assert text.splitlines()[0] == f"MATCH: t program proved by 7 of 7 provers. Rust `double` matched it on {shown['same as yours on']} compared inputs."
    assert ("Your function gave no answer on 1 more inputs (a panic, an overflow, an error result, a value its parameter type "
            "cannot hold, or the time limit); those were set aside.") in text
    assert "Posed with an adapter: posed with `i64` for `T`." in text and text.splitlines()[-1].endswith("The Rust function can differ on other inputs.")
