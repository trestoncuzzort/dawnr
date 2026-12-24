"""`verify(..., again=N)`: when both routes of dawnr verify have shown nothing, each reply the parser or the
well-formed check refused is handed back to the model with what was said of it, at most N times, and its correction
goes through every check a first reply goes through (t/verify_py.py, t/ask_again.py).

The rules held here are those of the translate stage in Microsoft's neuro-formal-verification (arXiv:2608.21516):
the model is told only what the parser and the well-formed check say, never what an example, the function or a
prover said, and it is asked a fixed number of times at most. Asking only after both routes have ended is this
change's own rule: what was shown without asking again is then shown the same with it.

These tests use the fake subject of t/test_subject_seam.py, so they need no sandbox."""
import contextlib
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import answer                                                   # noqa: E402
import ask_again                                                # noqa: E402
import py_sandbox                                               # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import spec_check                                               # noqa: E402
import spec_first_rows                                          # noqa: E402
import surface                                                  # noqa: E402
import to_python                                                # noqa: E402
import verify_probes                                            # noqa: E402
import verify_py                                                # noqa: E402
import verify_rs                                                # noqa: E402
import verify_rs_tally                                          # noqa: E402

needs_sandbox = pytest.mark.skipif(not py_sandbox.available(), reason="no sandbox for a person's Python here")
needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")

TESTS = ["assert double(3) == 6", "assert double(0) == 0"]
ENTRY = answer.entry_of("Twice the number.", TESTS, typed=True)
ALL = {k: "verified / refuted" for k in spec_check.KERNELS}
FUNCTION = {"fn": "double", "kinds": ["int"], "params": ["n"], "written": ["i64"], "doc": "Twice the number.",
            "code": "fn double", "shown": "fn double"}
ASK = "\n\nWrite the corrected task."


def t(ensures, body=""):                                        # as in t/test_verify_py.py
    return f"```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures {ensures}\n{{\n{body}}}\n```"


SPEC, WRONG_SPEC, SPEC_CARET = t("r == 2 * n"), t("r == 2 * n + 1"), t("r == 2 ^ n")
BODY = t("r == 2 * n", "  r := 2 * n;\n")
CARET = t("r == 2 ^ n", "  r := 2 * n;\n")                       # the parser refuses `^`
CARETS = t("r == 2 ^ n ^ 1", "  r := 2 * n;\n")                  # refused the same way, and not the same text
UNKNOWN = t("r == 2 * n", "  r := twice(n);\n")                  # parses; `twice` is not declared
BODY_CARET = t("r == 2 * n", "  r := 2 ^ n;\n")
WRONG = t("r == 2 * n + 1", "  r := 2 * n + 1;\n")               # fails the examples
WEAK = t("r >= n or r < n", "  r := 2 * n;\n")                   # passes them; its specification says nothing
OFF_BY_ONE = t("r == 2 * n", "  r := 2 * n + 1;\n")              # keeps the specification and fails the examples
ODD_ONE_OUT = t("r == 2 * n", "  if n == 7 {\n    r := 0;\n  } else {\n    r := 2 * n;\n  }\n")
NOTHING = "no t here"
DOUBLE_RS = "/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n"
DOUBLE_PY = "def double(n: int) -> int:\n    \"\"\"Twice the number.\"\"\"\n    return 2 * n\n"
NO_SPECIFICATION = "no specification the model wrote holds at your function's answers and pins them down"


def student(*replies):
    queue = list(replies)
    asked, how, seeds = [], [], []

    def decode(conversations, temperature, salt, first, max_new):
        asked.append(conversations[0])
        how.append((temperature, max_new))
        seeds.append(salt)
        return [(queue.pop(0) if queue else NOTHING, True, 0)]
    decode.asked, decode.how, decode.seeds = asked, how, seeds
    return decode


def prover(cells_for):
    return lambda tasks, jobs: {task["name"]: cells_for(task) for task in tasks}


class Fake:
    """A subject over a Python function `f`, as in t/test_subject_seam.py."""
    language, fence, LoadError, NoAnswer, adapters = "Rust", "rust", RuntimeError, (LookupError,), []

    def __init__(self, f):
        self.f = f

    def answer(self, args):
        return self.f(*args)

    def more_inputs(self, function, inputs):
        return inputs

    def more_examples(self, function, tests):
        return list(tests)

    def run_examples(self, asserts):
        return {"status": "ran", "verdicts": ["pass"] * len(asserts), "all_pass": True}

    def session(self, entry):
        return contextlib.nullcontext(), lambda *args: self.f(*args)

    def run_rows(self, rows):
        return ["pass" if to_python._t_same(self.f(*verify_probes.unpack(row["args"])), verify_probes.unpack(row["answer"]))
                else "fail" for row in rows]

    def seeds(self, src, fn):
        return {}, {}, None

    def texts(self, src, fn):
        return [], [], None


def verify(model, again=0, whole=1, specs=1, answers=1, proving=None):
    r = verify_py.verify(ENTRY, FUNCTION, model, specs=specs, answers=answers, whole=whole, again=again,
                         prover=proving or prover(lambda task: ALL), subject=Fake(lambda n: 2 * n))
    if again:                                                   # one entry in a chain for each question asked again
        assert sum(len(c["then"]) for c in r["asked again"]["chains"]) == r["asked again"]["questions"]
        assert len(r["refused"]) == len(r["stages"])
    return r


def as_counted(r, exit_code=1):
    """A record as t/verify_rs_tally.py reads it from a run's folder."""
    end = verify_rs_tally.MATCH if r["shown"] else verify_rs_tally.NO_MATCH
    return {"file": "math/double.rs", "fn": "double", "exit": 0 if r["shown"] else exit_code, "end": end, "record": r,
            "stopped at": None if r["shown"] else verify_rs_tally._stopped_at(r)}


def stages(r):
    return [(s["route"], s["source"], s["stage"], s.get("again")) for s in r["stages"]]


def test_nothing_is_asked_again_unless_it_is_asked_for():
    model = student(CARET, NOTHING)
    r = verify(model)
    assert r["shown"] is None and len(model.asked) == 2 and "asked again" not in r
    assert stages(r) == [("answers", "answer 1", "parse", None), ("specification", "specification 1", "reply", None)]


def test_a_whole_answer_the_parser_refused_is_handed_back_with_the_parsers_words_and_its_correction_is_shown():
    model = student(CARET, NOTHING, BODY)
    r = verify(model, again=1)
    assert r["shown"]["proved by"] == 7 and r["shown"]["specification"] == ["ensures r == 2 * n"]
    assert r["route"] == "answers" and "why" not in r
    # the second question: the first one, the model's own reply, and the parser's words with the line they are about
    assert len(model.asked) == 3
    said = model.asked[2][len(model.asked[0]):]
    assert model.asked[2][:len(model.asked[0])] == model.asked[0]
    assert said == [{"role": "assistant", "content": CARET}, {"role": "user", "content": ask_again.complaint(CARET) + ASK}]
    assert "line 3, column 18: unexpected character '^' [Id]\n      ensures r == 2 ^ n\n" in said[1]["content"]
    assert model.how[2] == (0.0, 1024)                           # one corrected reply, not a sample; the same room to answer
    # the record says what came of asking, and what it would have said without
    assert r["asked again"] == {"rounds": 1, "questions": 1, "bodies asked": 0, "shown": True, "without": NO_SPECIFICATION,
                                "source": "answer 1, asked again", "again": 1,
                                "chains": [{"source": "answer 1", "kind": "answer", "first": "parse", "then": ["taken"]}]}
    assert r["answers asked"] == 1 and r["specifications asked"] == 1
    assert r["candidates"][-1]["source"] == "answer 1, asked again" and r["candidates"][-1]["again"] == 1
    assert r["candidates"][-1]["function"]["passes"]
    # the first refusal stays on record as it was
    assert r["refused"][0].startswith("answer 1: does not parse (unexpected character '^'")
    assert stages(r) == [("answers", "answer 1", "parse", None), ("specification", "specification 1", "reply", None)]


@pytest.mark.parametrize("replies, route, asked", [
    ((BODY,), "answers", 1),
    ((CARET, SPEC, BODY), "specification", 3),                  # an answer the parser refused, and the other route shows a twin
], ids=["answers", "specification"])
def test_what_was_shown_without_asking_again_is_shown_the_same_and_no_question_is_added(replies, route, asked):
    plain = verify(student(*replies))
    model = student(*replies, BODY, BODY, BODY)
    r = verify(model, again=2)
    assert plain["shown"] and plain["route"] == route
    assert len(model.asked) == asked
    assert r.pop("asked again") == {"rounds": 2, "questions": 0, "bodies asked": 0, "shown": False, "chains": []}
    assert r == plain


def test_a_run_that_shows_nothing_keeps_all_it_had_and_marks_what_asking_again_added():
    replies = (CARET, SPEC, BODY_CARET)
    plain = verify(student(*replies))
    r = verify(student(*replies, WRONG, ODD_ONE_OUT), again=1)
    assert plain["shown"] is None and r["shown"] is None and r["why"] == plain["why"]
    added = [s for s in r["stages"] if "again" in s]
    assert [(s["source"], s["stage"], s["again"]) for s in added] == [
        ("answer 1, asked again", "examples", 1), ("specification 1, body 1, asked again", "same as the function", 1)]
    assert [s for s in r["stages"] if "again" not in s] == plain["stages"]
    assert r["refused"][:len(plain["refused"])] == plain["refused"]
    assert [f"{s['source']}: {s['reason']}" for s in r["stages"]] == r["refused"]
    assert r["specifications"] == plain["specifications"] and r["candidates"] == plain["candidates"]
    assert r["bodies asked"] == plain["bodies asked"] == 1
    assert r["asked again"]["questions"] == 2 and r["asked again"]["shown"] is False and "without" not in r["asked again"]


def test_the_model_is_never_asked_about_a_reply_that_an_example_the_function_or_a_prover_refused():
    refuting = prover(lambda task: dict(ALL, dafny="refuted / refuted") if task["name"].startswith("answer_4") else ALL)
    model = student(WRONG, WEAK, ODD_ONE_OUT, BODY, SPEC, ODD_ONE_OUT)
    r = verify(model, again=2, whole=4, proving=refuting)
    assert r["shown"] is None and len(model.asked) == 6
    assert r["asked again"] == {"rounds": 2, "questions": 0, "bodies asked": 0, "shown": False, "chains": []}
    assert {s["stage"] for s in r["stages"]} == {"examples", "specification check", "same as the function", "prover"}
    assert not any("again" in s for s in r["stages"])


def test_the_stage_of_a_refusal_decides_what_is_asked_about_whatever_could_be_said_of_the_reply(monkeypatch):
    # were t/ask_again.py ever to say something of a reply an example refused, it would still not be handed back
    monkeypatch.setattr(ask_again, "complaint", lambda reply, spec=None: "something to say")
    model = student(WRONG, SPEC, OFF_BY_ONE)                     # an answer and a body the examples refuse
    r = verify(model, again=2)
    assert len(model.asked) == 3 and r["asked again"]["chains"] == []
    model = student(CARET, NOTHING, WRONG, BODY)                 # a correction the examples refuse
    r = verify(model, again=2)
    assert len(model.asked) == 3 and r["asked again"]["chains"][0]["then"] == ["examples"]
    model = student(SPEC, BODY_CARET, OFF_BY_ONE, BODY)          # the same for a body
    r = verify(model, again=2, whole=0)
    assert len(model.asked) == 3 and r["asked again"]["chains"][0]["then"] == ["examples"]


def test_a_corrected_reply_that_fails_an_example_is_refused_there_and_is_not_asked_about_again():
    model = student(CARET, NOTHING, WRONG, BODY)
    r = verify(model, again=3)
    assert r["shown"] is None and len(model.asked) == 3
    assert stages(r)[-1] == ("answers", "answer 1, asked again", "examples", 1)
    assert r["refused"][-1].startswith("answer 1, asked again: fails a test (`assert double(3) == 6`")
    assert r["asked again"]["chains"] == [{"source": "answer 1", "kind": "answer", "first": "parse", "then": ["examples"]}]
    # what the example showed never reaches the model
    assert not any("fails a test" in turn["content"] or "it returns" in turn["content"] for c in model.asked for turn in c)


def test_a_reply_is_asked_about_at_most_as_often_as_was_said_and_each_question_carries_the_ones_before():
    model = student(CARET, NOTHING, CARETS, UNKNOWN, BODY)
    r = verify(model, again=2)
    assert r["shown"] is None and len(model.asked) == 4          # BODY, the third correction, is never asked for
    assert stages(r)[2:] == [("answers", "answer 1, asked again", "parse", 1),
                             ("answers", "answer 1, asked again 2 times", "well formed", 2)]
    assert r["refused"][-1] == ("answer 1, asked again 2 times: not well formed (call of unknown fun twice; "
                                "declare it as a spec_fun above the body, or check the spelling)")
    assert r["asked again"]["chains"] == [{"source": "answer 1", "kind": "answer", "first": "parse", "then": ["parse", "well formed"]}]
    assert r["asked again"]["questions"] == 2 and r["asked again"]["rounds"] == 2
    second = model.asked[3]
    assert second == model.asked[0] + [{"role": "assistant", "content": CARET},
                                       {"role": "user", "content": ask_again.complaint(CARET) + ASK},
                                       {"role": "assistant", "content": CARETS},
                                       {"role": "user", "content": ask_again.complaint(CARETS) + ASK}]


def test_a_task_that_parses_and_breaks_a_rule_is_asked_about_with_the_rule():
    model = student(UNKNOWN, NOTHING, BODY)
    r = verify(model, again=1)
    assert r["shown"] and r["asked again"]["chains"][0]["first"] == "well formed"
    assert model.asked[2][-1]["content"] == ask_again.complaint(UNKNOWN) + ASK
    assert "- call of unknown fun twice" in model.asked[2][-1]["content"]


def test_the_same_task_sent_back_ends_the_asking():
    model = student(CARET, NOTHING, "Sorry. Again:\n" + CARET, BODY)
    r = verify(model, again=3)
    assert r["shown"] is None and len(model.asked) == 3
    assert stages(r)[-1] == ("answers", "answer 1, asked again", "parse", 1)
    assert r["refused"][-1] == "answer 1, asked again: the same task came back"
    assert r["asked again"]["chains"][0]["then"] == ["same"]


def test_a_reply_that_never_came_or_holds_no_task_ends_the_asking():
    model = student(CARET, NOTHING, "", BODY)
    r = verify(model, again=3)
    assert len(model.asked) == 3 and stages(r)[-1] == ("answers", "answer 1, asked again", "reply", 1)
    assert r["refused"][-1].startswith("answer 1, asked again: no reply from the model")
    model = student(CARET, NOTHING, "I cannot.", BODY)
    r = verify(model, again=3)
    assert len(model.asked) == 3 and stages(r)[-1] == ("answers", "answer 1, asked again", "reply", 1)
    assert r["refused"][-1] == "answer 1, asked again: no task block" and r["asked again"]["chains"][0]["then"] == ["reply"]


def test_a_correction_that_is_an_answer_already_tried_is_not_tried_twice():
    refuting = prover(lambda task: dict(ALL, dafny="refuted / refuted"))
    model = student(BODY, CARET, NOTHING, BODY)
    r = verify(model, again=1, whole=2, proving=refuting)
    assert r["shown"] is None and len(model.asked) == 4
    assert [s["source"] for s in r["stages"] if s["stage"] == "prover"] == ["answer 1"]
    assert r["asked again"]["chains"] == [{"source": "answer 2", "kind": "answer", "first": "parse", "then": ["already tried"]}]
    assert len(r["stages"]) == 3 and len(r["candidates"]) == 1  # and nothing more is recorded of it


def test_a_correction_that_is_a_body_already_tried_is_not_tried_twice():
    refuting = prover(lambda task: dict(ALL, dafny="refuted / refuted"))
    model = student(SPEC, BODY, BODY_CARET, BODY)
    r = verify(model, again=1, whole=0, answers=2, proving=refuting)
    assert r["shown"] is None and len(model.asked) == 4
    assert [s["source"] for s in r["stages"] if s["stage"] == "prover"] == ["specification 1, body 1"]
    assert r["asked again"]["chains"] == [{"source": "specification 1, body 2", "kind": "body", "first": "parse",
                                           "then": ["already tried"]}]
    # the same for a body asked for a specification that itself came of asking again
    model = student(SPEC_CARET, SPEC, BODY, BODY_CARET, BODY)
    r = verify(model, again=1, whole=0, answers=2, proving=refuting)
    assert r["shown"] is None and len(model.asked) == 5
    assert r["asked again"]["chains"][1] == {"source": "specification 1, asked again, body 2", "kind": "body", "first": "parse",
                                             "then": ["already tried"]}


def test_a_refused_reply_that_came_twice_is_asked_about_once():
    model = student(CARET, CARET, NOTHING, WRONG, BODY)          # BODY would be shown, were answer 2 asked about too
    r = verify(model, again=2, whole=2)
    assert r["shown"] is None and len(model.asked) == 4
    assert [s["stage"] for s in r["stages"][:2]] == ["parse", "parse"]
    assert r["asked again"]["questions"] == 1 and [c["source"] for c in r["asked again"]["chains"]] == ["answer 1"]


def test_the_same_text_in_reply_to_another_question_is_asked_about_in_its_own_right():
    model = student(BODY_CARET, SPEC, BODY_CARET, WRONG, WRONG)
    r = verify(model, again=1)
    assert r["shown"] is None and len(model.asked) == 5
    assert [(c["source"], c["kind"]) for c in r["asked again"]["chains"]] == [("answer 1", "answer"),
                                                                             ("specification 1, body 1", "body")]


def test_a_question_asked_again_is_asked_at_temperature_0_with_the_try_as_its_seed():
    model = student(CARET, NOTHING, CARETS, BODY)
    r = verify(model, again=2)
    assert r["shown"] and model.how[2:] == [(0.0, 1024), (0.0, 1024)] and model.seeds[2:] == [1, 2]


def test_asking_again_fewer_than_no_times_is_refused():
    with pytest.raises(ValueError, match="again"):
        verify(student(CARET), again=-1)


@pytest.mark.parametrize("replies, whole, answers", [
    ((CARET, NOTHING, BODY), 1, 1),                              # a whole answer mended and shown
    ((CARET, NOTHING, CARETS, UNKNOWN), 1, 1),                   # asked twice, nothing shown
    ((SPEC, BODY_CARET, t("r >= 0", "  r := 2 * n;\n"), BODY), 0, 1),
    ((SPEC_CARET, SPEC, BODY_CARET, BODY), 0, 1),                # a specification mended, then its body
    ((SPEC_CARET, SPEC, BODY_CARET, ODD_ONE_OUT), 0, 1),
    ((BODY, CARET, NOTHING, BODY), 2, 1),                        # a correction already tried
    ((CARET, WRONG, SPEC, BODY_CARET, WRONG, WRONG, BODY), 2, 1),
])
def test_counted_as_it_would_stand_without_the_record_is_the_one_made_without_asking_again(replies, whole, answers):
    refuting = prover(lambda task: dict(ALL, dafny="refuted / refuted"))
    for proving in (None, refuting):
        r = verify(student(*replies), again=2, whole=whole, answers=answers, proving=proving)
        plain = verify(student(*replies), whole=whole, answers=answers, proving=proving)
        counted = verify_rs_tally.without([as_counted(r)])[0]
        assert counted["record"] == plain and counted == as_counted(plain)


def test_a_body_the_parser_refused_is_asked_again_with_its_specification_in_force():
    model = student(SPEC, BODY_CARET, t("r >= 0", "  r := 2 * n;\n"), BODY)
    r = verify(model, again=2, whole=0)
    assert r["shown"]["proved by"] == 7 and r["route"] == "specification" and len(model.asked) == 4
    given = surface.parse("t 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n}\n")
    first = spec_first_rows.proof_question(given, "fn double", language="rust")
    assert model.asked[1] == first
    assert model.asked[2] == first + [{"role": "assistant", "content": BODY_CARET},
                                      {"role": "user", "content": ask_again.complaint(BODY_CARET, given) + ASK}]
    # the first correction changed the specification; it is told so, and nothing about the body
    assert model.asked[3][-1]["content"].startswith("The t task in your reply does not keep the specification it was given")
    assert stages(r) == [("specification", "specification 1, body 1", "parse", None),
                         ("specification", "specification 1, body 1, asked again", "well formed", 1)]
    assert r["asked again"]["chains"] == [{"source": "specification 1, body 1", "kind": "body", "first": "parse",
                                           "then": ["well formed", "taken"]}]
    assert r["asked again"]["shown"] is True and r["asked again"]["bodies asked"] == 0 and r["bodies asked"] == 1
    assert (r["asked again"]["source"], r["asked again"]["again"]) == ("specification 1, body 1, asked again 2 times", 2)
    assert r["asked again"]["without"] == "no body the model wrote answered as your function does and was proved"


def test_a_specification_the_parser_refused_is_asked_again_and_bodies_are_then_written_for_it():
    model = student(SPEC_CARET, SPEC, BODY_CARET, BODY)
    r = verify(model, again=1, whole=0)
    assert r["shown"]["proved by"] == 7 and r["route"] == "specification" and len(model.asked) == 4
    first = spec_first_rows.spec_question(ENTRY, "fn double", language="rust")
    assert model.asked[0] == first
    assert model.asked[1] == first + [{"role": "assistant", "content": SPEC_CARET},
                                      {"role": "user", "content": ask_again.complaint(SPEC_CARET) + ASK}]
    # a body for a specification that came from asking again is asked for as any body is, and asked about again at once
    given = surface.parse("t 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n}\n")
    body_question = spec_first_rows.proof_question(given, "fn double", language="rust")
    assert model.asked[2] == body_question and model.asked[3][:len(body_question)] == body_question
    assert model.how[2] == (0.0, 1024)
    assert stages(r) == [("specification", "specification 1", "parse", None),
                         ("specification", "specification 1, asked again, body 1", "parse", 1)]
    assert [(x["source"], x["verdict"], x.get("again")) for x in r["specifications"]] == [("specification 1, asked again", "kept", 1)]
    assert r["specifications"][0]["function"]["passes"]
    assert r["asked again"] == {
        "rounds": 1, "questions": 2, "bodies asked": 1, "shown": True, "without": NO_SPECIFICATION,
        "source": "specification 1, asked again, body 1, asked again", "again": 2,
        "chains": [{"source": "specification 1", "kind": "specification", "first": "parse", "then": ["taken"]},
                   {"source": "specification 1, asked again, body 1", "kind": "body", "first": "parse", "then": ["taken"]}]}
    assert r["bodies asked"] == 1 and r["specifications asked"] == 1


def test_what_comes_of_a_body_asked_about_under_a_specification_that_was_asked_about_counts_both_askings():
    r = verify(student(SPEC_CARET, SPEC, BODY_CARET, ODD_ONE_OUT), again=1, whole=0)
    assert r["shown"] is None
    assert stages(r)[1:] == [("specification", "specification 1, asked again, body 1", "parse", 1),
                             ("specification", "specification 1, asked again, body 1, asked again", "same as the function", 2)]
    r = verify(student(SPEC_CARET, SPEC, BODY_CARET, t("r == 2 * n", "  r := 2 ^ n ^ 1;\n")), again=1, whole=0)
    assert stages(r)[1:] == [("specification", "specification 1, asked again, body 1", "parse", 1),
                             ("specification", "specification 1, asked again, body 1, asked again", "parse", 2)]


def test_the_record_names_the_candidate_that_was_shown_and_how_often_the_model_was_asked_on_the_way_to_it():
    r = verify(student(SPEC_CARET, SPEC, BODY), again=2, whole=0)
    assert r["shown"] and (r["asked again"]["source"], r["asked again"]["again"]) == ("specification 1, asked again, body 1", 1)
    assert "source" not in verify(student(BODY), again=2)["asked again"]


def test_a_specification_from_asking_again_is_held_to_the_function_like_any_other():
    model = student(SPEC_CARET, WRONG_SPEC, BODY)
    r = verify(model, again=1, whole=0)
    assert r["shown"] is None and len(model.asked) == 2          # no body is asked for a specification false of the function
    assert stages(r)[-1][:3] == ("specification", "specification 1, asked again", "examples") and stages(r)[-1][3] == 1
    assert "is false at your function's own answer" in r["refused"][-1]
    assert r["why"] == NO_SPECIFICATION


def test_whole_answers_are_asked_about_first_then_bodies_then_specifications_and_all_of_it_after_both_routes():
    model = student(CARET, SPEC_CARET, SPEC, BODY_CARET,         # the two routes: nothing is shown
                    WRONG, ODD_ONE_OUT, WRONG_SPEC)              # what asking again gets
    r = verify(model, again=1, specs=2)
    assert r["shown"] is None and len(model.asked) == 7
    assert [c["kind"] for c in r["asked again"]["chains"]] == ["answer", "body", "specification"]
    assert [c["source"] for c in r["asked again"]["chains"]] == ["answer 1", "specification 2, body 1", "specification 1"]
    # the first four questions are the routes' own: none carries a reply of the model
    assert all(turn["role"] != "assistant" for c in model.asked[:4] for turn in c)
    assert [c[-2]["content"] for c in model.asked[4:]] == [CARET, BODY_CARET, SPEC_CARET]
    assert [s.get("again") for s in r["stages"]] == [None, None, None, 1, 1, 1]


def test_what_a_person_reads_says_when_the_model_was_asked_again_and_what_came_of_it():
    nothing = verify_py.render(verify(student(CARET, NOTHING, CARETS, CARET), again=2))
    assert nothing.splitlines()[0].startswith("NO MATCH SHOWN: ")
    assert ("The model was asked again 2 times about replies the parser or the well-formed check refused. "
            "Nothing came of it.") in nothing.splitlines()
    assert "  answer 1, asked again 2 times: " in nothing
    shown = verify_py.render(verify(student(CARET, NOTHING, BODY), again=2))
    assert shown.splitlines()[0].startswith("MATCH: ")
    assert ("The model was asked again 1 time about a reply the parser or the well-formed check refused, "
            "and this program came of it.") in shown.splitlines()
    assert "asked again" not in verify_py.render(verify(student(BODY), again=2)).replace("answer 1, asked again", "")
    assert "The model was asked again" not in verify_py.render(verify(student(CARET, NOTHING)))


def test_an_error_while_asking_again_carries_what_was_reached_before_it():
    def failing(tasks, jobs):
        raise answer.ProverTimeout("the provers did not finish within 1 s")
    model = student(CARET, NOTHING, BODY)
    with pytest.raises(answer.ProverTimeout) as stopped:
        verify(model, again=1, proving=failing)
    reached = stopped.value.reached
    assert [s["source"] for s in reached["stages"]] == ["answer 1", "specification 1"]
    assert reached["refused"][0].startswith("answer 1: does not parse")


@needs_sandbox
def test_a_python_function_is_asked_about_the_same_way():
    function = verify_py.read_function(DOUBLE_PY)
    entry, _ = verify_py.entry_for(function, TESTS)
    model = student(CARET, NOTHING, BODY)
    r = verify_py.verify(entry, function, model, specs=1, answers=1, whole=1, again=1, prover=prover(lambda task: ALL))
    assert r["shown"]["proved by"] == 7 and r["route"] == "answers" and r["asked again"]["shown"] is True
    assert "language" not in r and len(model.asked) == 3


@needs_rust
def test_a_rust_function_is_asked_about_the_same_way_and_the_result_says_what_it_was():
    function = rust_read.read_function(DOUBLE_RS)
    with rust_subject.RustSubject(function) as subject:
        entry, _ = verify_py.entry_for(function, TESTS, subject=subject)
        model = student(CARET, SPEC_CARET, BODY)
        r = verify_py.verify(entry, function, model, specs=1, answers=1, whole=1, again=1, prover=prover(lambda task: ALL),
                             subject=subject)
    # the whole answer came back corrected, and the function itself held it: nothing else had to be asked about
    assert r["shown"]["proved by"] == 7 and r["route"] == "answers" and r["language"] == "Rust" and len(model.asked) == 3
    assert r["asked again"]["chains"] == [{"source": "answer 1", "kind": "answer", "first": "parse", "then": ["taken"]}]
    assert "A Rust function:\n```rust\n" in model.asked[1][-1]["content"]         # the routes showed the Rust as before
    assert "Rust `double` matched it on" in verify_py.render(r)


@needs_rust
def test_a_specification_for_a_rust_function_is_asked_about_again_and_its_body_is_held_to_the_rust():
    function = rust_read.read_function(DOUBLE_RS)
    with rust_subject.RustSubject(function) as subject:
        entry, _ = verify_py.entry_for(function, TESTS, subject=subject)
        model = student(SPEC_CARET, SPEC, ODD_ONE_OUT, BODY)
        r = verify_py.verify(entry, function, model, specs=1, answers=2, whole=0, again=1, prover=prover(lambda task: ALL),
                             subject=subject)
    assert r["shown"]["proved by"] == 7 and r["route"] == "specification" and len(model.asked) == 4
    assert [(s["source"], s["stage"], s["again"]) for s in r["stages"] if "again" in s] == [
        ("specification 1, asked again, body 1", "same as the function", 1)]
    assert "A Rust function for the same problem:\n```rust\n" in model.asked[2][-1]["content"]
    assert r["asked again"]["bodies asked"] == 2 and r["bodies asked"] == 2

def _command(module, monkeypatch, said):
    def stand_in(entry, *a, **k):
        said.append(k.get("again"))
        return {"fn": "double", "tests": entry["rec"]["test_list"], "refused": [], "stages": [], "shown": None,
                "why": "nothing shown"}
    monkeypatch.setattr(module.python_beside, "api_decode", lambda *a, **k: student())
    monkeypatch.setattr(verify_py, "verify", stand_in)


@pytest.mark.parametrize("command", [verify_py, verify_rs])
def test_the_commands_refuse_to_ask_again_fewer_than_no_times(command, capsys):
    with pytest.raises(SystemExit) as stopped:
        command.main(["--student", "127.0.0.1:1", "--file", "nowhere", "--ask-again", "-1"])
    assert stopped.value.code == 2 and "--ask-again" in capsys.readouterr().err


@needs_rust
def test_the_rust_command_asks_again_as_often_as_it_is_told_and_never_unless_told(tmp_path, monkeypatch, capsys):
    path, said = tmp_path / "double.rs", []
    path.write_text(DOUBLE_RS, encoding="utf-8")
    _command(verify_rs, monkeypatch, said)
    base = ["--student", "127.0.0.1:1", "--file", str(path), "--test", "assert_eq!(double(3), 6);", "--test", "assert_eq!(double(0), 0);"]
    assert verify_rs.main(base) == 1 and verify_rs.main(base + ["--ask-again", "2"]) == 1
    assert said == [0, 2]


@needs_sandbox
def test_the_python_command_asks_again_as_often_as_it_is_told_and_never_unless_told(tmp_path, monkeypatch, capsys):
    path, said = tmp_path / "double.py", []
    path.write_text(DOUBLE_PY, encoding="utf-8")
    _command(verify_py, monkeypatch, said)
    base = ["--student", "127.0.0.1:1", "--file", str(path), "--test", "assert double(3) == 6", "--test", "assert double(0) == 0"]
    assert verify_py.main(base) == 1 and verify_py.main(base + ["--ask-again", "2"]) == 1
    assert said == [0, 2]
