"""t/answer.py: one question through the whole gate. Nothing is shown unless it passed the
question's tests, the specification stage (Clover's consistency check, arXiv:2310.17807) and a
proof with no prover refuting; a refusal names the gate that stopped each attempt."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer                                                   # noqa: E402
import py_sandbox                                               # noqa: E402
import spec_check                                               # noqa: E402

pytestmark = pytest.mark.skipif(not py_sandbox.available(), reason="bubblewrap is not installed")

ENTRY = answer.entry_of("Double a number.", ["assert double(3) == 6", "assert double(0) == 0"])


def task(ensures, body="r := 2 * n;"):
    return f"```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures {ensures}\n{{\n  {body}\n}}\n```"


RIGHT, WEAK, OTHER = task("r == 2 * n"), task("n >= 0 ==> r >= n"), task("r == n * n - n", "r := n * n - n;")
PYTHON = "```python\ndef double(n):\n    return 2 * n\n```"
ALL = {k: "verified / refuted" for k in spec_check.KERNELS}


def student(*replies):
    queue = list(replies)

    def decode(conversations, temperature, salt, first, max_new):
        return [(queue.pop(0) if queue else "no answer", True, 0)]
    return decode


def python(reply=PYTHON):
    return lambda conversations, temperature, salt, first, max_new: [(reply, True, 0)]


def prover(cells_for):
    return lambda tasks, jobs: {t["name"]: cells_for(t) for t in tasks}


def test_a_right_answer_is_shown_with_its_level_and_what_stood_behind_the_specification():
    r = answer.answer(ENTRY, student(RIGHT), python(), answers=1, prover=prover(lambda t: dict(ALL, lean="timeout / refuted")))
    s = r["shown"]
    assert s["proved by"] == 6 and s["undecided"] == ["lean"]
    assert s["specification"] == ["ensures r == 2 * n"]
    assert s["behind the specification"]["agrees with the Python on"] >= 10
    assert s["behind the specification"]["mutated outputs rejected"] == 1.0
    assert "SHOWN: proved by 6 of 7 provers" in answer.render(r)


def test_a_weak_specification_is_never_sent_to_the_provers_and_the_refusal_says_why():
    called = []
    r = answer.answer(ENTRY, student(WEAK), python(), answers=1, prover=lambda tasks, jobs: called.append(tasks) or {})
    assert r["shown"] is None and not called
    assert r["refused"] == ["answer 1: weak specification"]
    assert answer.render(r).startswith("REFUSED: no answer's specification could be supported")


def test_another_function_that_fits_the_tests_is_refused_and_the_right_sample_is_shown():
    # n*n - n is 6 at 3 and 0 at 0: it passes both tests and is not doubling
    r = answer.answer(ENTRY, student(OTHER, RIGHT), python(), answers=2, prover=prover(lambda t: ALL))
    assert r["shown"]["answer"] == 2 and r["shown"]["proved by"] == 7
    assert "answer 1: the specification is false at the Python's answer" in r["refused"]


def test_without_a_tested_python_nothing_is_shown():
    r = answer.answer(ENTRY, student(RIGHT), python("```python\ndef double(n):\n    return n\n```"), answers=1,
                      prover=prover(lambda t: ALL))
    assert r["shown"] is None and r["refused"] == ["answer 1: no test-passing Python beside it"]


def test_an_answer_a_prover_refutes_or_none_proves_is_not_shown():
    r = answer.answer(ENTRY, student(RIGHT), python(), answers=1, prover=prover(lambda t: dict(ALL, dafny="refuted / refuted")))
    assert r["shown"] is None and r["refused"] == ["answer 1: refuted by dafny"]
    r = answer.answer(ENTRY, student(RIGHT), python(), answers=1,
                      prover=prover(lambda t: {k: "timeout / refuted" for k in spec_check.KERNELS}))
    assert r["shown"] is None and r["refused"] == ["answer 1: no prover proved it"]


def test_replies_that_do_not_parse_or_fail_a_test_are_named_and_duplicates_count_once():
    bad = task("r == 2 * n", "r := n;")                              # fails the first test
    r = answer.answer(ENTRY, student("prose only", bad, RIGHT, RIGHT), python(), answers=4, prover=prover(lambda t: ALL))
    assert r["pass the tests"] == 1 and r["shown"]["answer"] == 3
    assert r["refused"][0] == "answer 1: no task block"
    # the refusal says which of the question's tests failed and what the answer returned there (2026-10-05)
    assert r["refused"][1].startswith("answer 2: fails a test (`assert double(3) == 6`: it returns ")


def test_tests_that_are_not_plain_assertions_are_refused_before_anything_is_asked():
    with pytest.raises(ValueError):
        answer.entry_of("x", ["assert f(1) == 2", "assert g(1) == 2"])
    with pytest.raises(ValueError):
        answer.entry_of("x", [])


PARITY = answer.entry_of("Check for odd parity of a number.",
                         ["assert odd_parity(13) == True", "assert odd_parity(21) == True", "assert odd_parity(18) == False"])
IS_ODD = "```t\nt 1\ntask odd_parity(n: int) returns (r: bool)\n  ensures r == (n % 2 == 1)\n{\n  r := n % 2 == 1;\n}\n```"


def two_readings(conversations, temperature, salt, first, max_new):
    """The greedy Python reads 'odd parity' as 'odd'; the sampled ones as an odd count of one bits."""
    code = ("def odd_parity(n):\n    return n % 2 == 1\n" if temperature == 0.0
            else "def odd_parity(n):\n    return bin(n).count('1') % 2 == 1\n")
    return [(f"```python\n{code}```", True, 0)]


def test_a_question_two_test_passing_solutions_read_differently_is_refused_with_the_input_that_settles_it():
    """ClarifyGPT's consistency check (arXiv:2310.10996): with one Python the misreading is shown; with sampled
    solutions that read the question the other way it is refused, and the refusal asks for the deciding test."""
    shown = answer.answer(PARITY, student(IS_ODD), two_readings, answers=1, prover=prover(lambda t: ALL))
    assert shown["shown"] is not None                                    # one Python shares the misreading
    r = answer.answer(PARITY, student(IS_ODD), two_readings, answers=1, prover=prover(lambda t: ALL), consistency=2)
    assert r["shown"] is None and r["refused"] == ["answer 1: the Python solutions read the question differently"]
    assert r["ambiguous"]["another_solution_said"] in (True, False)
    text = answer.render(r)
    assert text.startswith("REFUSED: the question can be read more than one way.")
    assert "Another solution that passes the same tests answers odd_parity(" in text and "--test" in text


def test_a_reply_that_never_came_is_named_as_that():
    r = answer.answer(ENTRY, student("", RIGHT), python(), answers=2, prover=prover(lambda t: ALL))
    assert r["refused"][0] == "answer 1: no reply from the model (it did not answer in time, or the request failed)"
    assert r["shown"] is not None


# ---- 2026-10-05: the shown answer handed back as Python, checked against the proved program (t/to_python.py) ----

def shown(**kw):
    return answer.answer(ENTRY, student(RIGHT), python(), answers=1, prover=prover(lambda t: dict(ALL)), **kw)


def test_the_shown_answer_comes_back_as_python_under_the_questions_name_checked_against_the_proved_program():
    r = shown()
    py = r["shown"]["python"]
    assert py["source"].startswith("def double(n):") and py["inputs"] > len(ENTRY["points"])
    scope = {}
    exec(py["source"], scope)                                   # noqa: S102 -- the translator's own output
    assert scope["double"](21) == 42
    text = answer.render(r)
    assert "The same function in Python" in text and "tested against it, not proved" in text


def test_a_translation_that_disagrees_is_not_shown_and_the_proved_answer_still_is(monkeypatch):
    monkeypatch.setattr(answer.to_python, "check", lambda *a, **k: {"agrees": False, "inputs": 12, "why": "differs"})
    r = shown()
    assert r["shown"]["proved by"] == 7 and r["shown"]["python"]["source"] is None
    text = answer.render(r)
    assert "No Python version is shown" in text and "def double" not in text


def test_what_the_translation_does_not_write_is_said_by_name(monkeypatch):
    def refuse(*a, **k):
        raise answer.to_python.Unsupported("datatypes")
    monkeypatch.setattr(answer.to_python, "translate", refuse)
    r = shown()
    assert r["shown"]["proved by"] == 7 and "datatypes" in r["shown"]["python"]["why"]


def test_a_fault_in_the_translator_costs_the_python_and_not_the_answer(monkeypatch):
    monkeypatch.setattr(answer.to_python, "translate", lambda *a, **k: 1 / 0)
    r = shown()
    assert r["shown"]["proved by"] == 7 and r["shown"]["python"]["source"] is None
    assert "ZeroDivisionError" in r["shown"]["python"]["why"]


def test_save_python_writes_the_checked_function_and_nothing_when_there_is_none(tmp_path, monkeypatch, capsys):
    result = shown()
    monkeypatch.setattr(answer, "answer", lambda *a, **k: result)
    monkeypatch.setattr(answer.python_beside, "api_decode", lambda *a, **k: None)
    out = tmp_path / "double.py"
    argv = ["--student", "h:1", "--python", "h:2", "--text", "Double a number.", "--test", "assert double(3) == 6",
            "--save-python", str(out)]
    assert answer.main(argv) == 0
    scope = {}
    exec(out.read_text(), scope)                                # noqa: S102
    assert scope["double"](4) == 8
    out.unlink()
    result["shown"]["python"] = {"source": None, "why": "it uses datatypes"}
    assert answer.main(argv) == 0 and not out.exists()
    assert "Nothing written" in capsys.readouterr().err


def test_a_refusal_names_the_rule_the_answer_broke_or_what_the_parser_found():
    not_wf = task("r == 2 * n").replace("r := 2 * n;", "r := 2 * m;")
    no_parse = "```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 ** n;\n}\n```"
    r = answer.answer(ENTRY, student(not_wf, no_parse), python(), answers=2, prover=prover(lambda t: dict(ALL)))
    assert r["shown"] is None
    assert r["refused"][0].startswith("answer 1: not well formed (unbound var m")
    assert r["refused"][1].startswith("answer 2: does not parse (") and len(r["refused"][1]) < 160


# ---- a writer that is not the installed student (2026-10-05): any model may write, the gate decides ----

def test_a_writer_named_by_a_base_url_gets_the_key_and_a_local_server_does_not(monkeypatch):
    import python_beside
    seen = []

    class Reply:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b'{"choices": [{"message": {"content": "ok"}}]}'

    def urlopen(request, timeout):
        seen.append((request.full_url, request.get_header("Authorization")))
        return Reply()
    monkeypatch.setattr(python_beside.urllib.request, "urlopen", urlopen)
    monkeypatch.setenv("T_API_KEY", "secret")
    remote = python_beside.api_decode("openai", ["https://writer.example/v1"], "big-model")
    local = python_beside.api_decode("openai", ["127.0.0.1:8711"], "student")
    assert remote([[{"role": "user", "content": "q"}]], 0.0, 0, "q", 64)[0][0] == "ok"
    assert local([[{"role": "user", "content": "q"}]], 0.0, 0, "q", 64)[0][0] == "ok"
    assert seen == [("https://writer.example/v1/chat/completions", "Bearer secret"),
                    ("http://127.0.0.1:8711/v1/chat/completions", None)]


def test_a_writer_that_has_never_seen_t_is_given_the_languages_reference_before_the_question():
    import python_beside
    import spec_experiment as se
    asked = []

    def decode(conversations, temperature, salt, first, max_new):
        asked.append(conversations[0])
        return [("no answer", True, 0)]
    question = [{"role": "system", "content": "Reply with one fenced t task."}, {"role": "user", "content": "Complete this t task."}]
    python_beside.referenced(decode)([question], 0.0, 0, "q", 64)
    system, user = asked[0]
    assert system["role"] == "system" and system["content"].startswith(se.GRAMMAR_V5[:200])
    assert "Examples of complete t tasks:" in system["content"] and system["content"].endswith("Reply with one fenced t task.")
    assert user == question[1] and len(asked[0]) == 2


# Three defects the GPT-6 Astra review of 2026-10-13 named, each reproduced here before the fix.

def test_a_prover_timeout_is_a_refusal_not_a_crash(monkeypatch):
    import subprocess
    monkeypatch.setattr(answer.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("run_par.py", 1800)))
    monkeypatch.setattr(answer.spec_first, "written_python", lambda *a, **k: ({"q": "def double(n):\n    return 2 * n\n"}, {}))
    monkeypatch.setattr(answer.spec_gate, "judge_all", lambda *a, **k: {"passes": True, "agreement": {"draws": 20, "completeness": 0.8}})
    r = answer.answer(ENTRY, student(RIGHT), python(), answers=1, prover=answer.prove)
    assert r["shown"] is None
    assert "did not finish" in r["why"]
    assert r["refused"] == ["answer 1: the provers did not finish within the time budget"]
    assert answer.render(r).startswith("REFUSED: the provers did not finish")


def test_an_ambiguity_is_not_hidden_by_a_broader_candidate(monkeypatch):
    broad = task("(r - 2 * n) * (r - (n * n - n)) == 0")
    verdicts = iter([
        {"passes": False, "why": "the Python solutions read the question differently",
         "ambiguous": {"args": [2], "another_solution_said": 2}},
        {"passes": True, "agreement": {"draws": 20, "completeness": 0.8}},
    ])
    monkeypatch.setattr(answer.spec_first, "written_python", lambda *a, **k: ({"q": "def double(n):\n    return 2 * n\n"}, {}))
    monkeypatch.setattr(answer.spec_first, "sampled_python", lambda *a, **k: {"q": ["def double(n):\n    return n * n - n\n"]})
    monkeypatch.setattr(answer.spec_gate, "judge_all", lambda *a, **k: next(verdicts))
    r = answer.answer(ENTRY, student(RIGHT, broad), python(), answers=2, consistency=1, prover=prover(lambda t: ALL))
    assert r["shown"] is None
    assert r["why"] == "the question can be read more than one way"
    assert r["ambiguous"]["args"] == [2]
    assert any("read the question differently" in x for x in r["refused"])


def test_a_nonpositive_answer_count_is_refused_before_the_model_is_asked():
    calls = []

    def decode(conversations, temperature, salt, first, max_new):
        calls.append(1)
        return [(RIGHT, True, 0)]
    with pytest.raises(ValueError):
        answer.answer(ENTRY, decode, decode, answers=0)
    assert not calls


def test_an_answer_all_seven_prove_stops_the_provers_there():
    # 2026-10-24: four answers to one question took 92 of the command's 121 s of provers on the laptop
    sent = []
    twin = task("r == 2 * n", "r := n + n;")                     # a second right answer, another program
    r = answer.answer(ENTRY, student(RIGHT, twin), python(), answers=2,
                      prover=lambda tasks, jobs: sent.append([t["name"] for t in tasks]) or {t["name"]: ALL for t in tasks})
    assert len(sent) == 1 and r["shown"]["answer"] == 1 and r["shown"]["proved by"] == 7
    assert "answer 2: not sent to the provers; answer 1 was proved by all seven" in r["refused"]


def test_an_answer_fewer_than_seven_prove_still_sends_the_next_and_the_better_one_is_shown():
    sent = []
    twin = task("r == 2 * n", "r := n + n;")

    def cells(tasks, jobs):
        sent.append([t["name"] for t in tasks])
        first = len(sent) == 1
        return {t["name"]: (dict(ALL, lean="timeout / refuted") if first else ALL) for t in tasks}
    r = answer.answer(ENTRY, student(RIGHT, twin), python(), answers=2, prover=cells)
    assert len(sent) == 2 and r["shown"]["answer"] == 2 and r["shown"]["proved by"] == 7


FIB = ("```t\nt 1\ngate recursion\ntask fib(n: int) returns (r: int)\n  requires n >= 0\n  ensures r == f(n)\n%s"
       "spec fun f(n: int): int\n  decreases n\n= if n <= 1 then 1 else f(n - 1) + f(n - 2)\n{\n%s}\n```")
TWICE = ("  if n <= 1 {\n    r := 1;\n  } else {\n    var a: int := fib(n - 1);\n    var b: int := fib(n - 2);\n"
         "    r := a + b;\n  }\n")


@pytest.mark.parametrize("decreases, body", [("", "  r := f(n);\n"), ("  decreases n\n", TWICE)],
                         ids=["calls the spec function", "calls itself twice"])
def test_a_right_program_that_repeats_its_calls_passes_its_examples(decreases, body):
    """108 refusals of three recorded runs were `fails a test (...: budget)`, at a Fibonacci number from the 18th on."""
    import certificate
    import proof_repair
    import prove
    import spec_first
    entry = answer.entry_of("The n-th Fibonacci number.", ["assert fib(25) == 121393", "assert fib(3) == 3"])
    reply = FIB % (decreases, body)
    kept, refused = answer.candidates([reply, reply.replace("then 1 else", "then 2 else").replace("r := 1;", "r := 2;")], entry)
    assert [k["n"] for k in kept] == [1] and "it returns 242786" in refused[0]
    assert proof_repair.cheap(reply, entry, None)[1] == "ok" and prove.failing(kept[0]["task"], entry) == []
    assert spec_first.accept(reply, dict(kept[0]["task"], body=[]), entry)[0] is not None


@pytest.mark.parametrize("body, said", [
    ("  r := 0;\n  while r < 121393\n    decreases 121393 - r\n  {\n    r := r + 1;\n  }\n", "it ran out of steps before it answered"),
    ("  r := n / (n - 25);\n", "it has no value there"),
    ("  r := n;\n", "it returns 25")], ids=["budget", "undefined", "wrong"])
def test_a_refusal_at_an_example_says_what_happened_there(body, said):
    """Only the last of the three gave a wrong answer. The first may be a right program."""
    entry = answer.entry_of("The n-th Fibonacci number.", ["assert fib(25) == 121393"])
    (line,) = answer.candidates([FIB % ("", body)], entry)[1]
    assert line == f"answer 1: fails a test (`assert fib(25) == 121393`: {said})"
