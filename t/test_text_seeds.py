"""Compared inputs for a text parameter, built from what the person's file holds (t/text_seeds.py): its texts whole,
and the function's characters set into a text the function answers. A fuzzer is given the same help as a dictionary of
the tokens its target reads (https://llvm.org/docs/LibFuzzer.html#dictionaries); which places a character is set at,
and in what order, is this check's own rule."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import python_seeds                                             # noqa: E402
import text_seeds                                               # noqa: E402

NAMES, KINDS = [("s", "seq")], ["str"]


def codes(text):
    return tuple(ord(c) for c in text)


def written(envs, name="s"):
    return ["".join(map(chr, env[name])) for env in envs]


def test_the_files_texts_come_first_and_whole():
    envs = list(text_seeds.inputs(NAMES, KINDS, [{"s": codes("ab")}], ["+"], ["x+y", "(x)"]))
    assert written(envs)[:2] == ["x+y", "(x)"]


def test_a_character_is_set_inside_before_and_behind_a_text_the_function_answers_then_alone():
    # the empty example is no text to set a character into
    envs = list(text_seeds.inputs(NAMES, KINDS, [{"s": codes("")}, {"s": codes("ab")}], ["+", "-"], []))
    assert written(envs) == ["a+b", "a-b", "+ab", "-ab", "ab+", "ab-", "+", "-"]


def test_every_character_has_its_place_in_the_first_example_before_the_next_example_is_used():
    envs = list(text_seeds.inputs(NAMES, KINDS, [{"s": codes("ab")}, {"s": codes("hello")}], ["+", "-"], []))
    assert written(envs) == ["a+b", "a-b", "+ab", "-ab", "ab+", "ab-", "+", "-",
                             "h+ello", "h-ello", "+hello", "-hello", "hello+", "hello-"]


def test_each_text_parameter_takes_its_turn_and_the_others_stay_as_in_the_example():
    names, kinds = [("s", "seq"), ("n", "int"), ("w", "seq")], ["str", "value", "list"]
    envs = list(text_seeds.inputs(names, kinds, [{"s": codes("ab"), "n": 3, "w": (1, 2)}], [], ["x+y"]))
    assert envs == [{"s": codes("x+y"), "n": 3, "w": (1, 2)}]
    envs = list(text_seeds.inputs([("s", "seq"), ("u", "seq")], ["str", "str"], [{"s": codes("ab"), "u": codes("cd")}], [], ["x+y"]))
    assert envs == [{"s": codes("x+y"), "u": codes("cd")}, {"s": codes("ab"), "u": codes("x+y")}]


def test_no_text_parameter_or_no_example_gives_no_input():
    assert list(text_seeds.inputs([("n", "int")], ["value"], [{"n": 3}], ["+"], ["x"])) == []
    assert list(text_seeds.inputs(NAMES, KINDS, [], ["+"], ["x"])) == []


def probe(env):
    text = "".join(map(chr, env["s"]))
    if text == "x":
        raise ValueError("outside requires")
    return text, {"args": text}


def test_the_additions_are_new_distinct_and_bounded_and_the_report_counts_them():
    seeds = lambda src, fn: (["+"], ["ab", "x", "x+y", "x+y"], None)        # noqa: E731
    rows, report = text_seeds.additions("fn f", "f", NAMES, KINDS, [{"s": codes("ab")}], seeds, {"ab"}, probe, limit=3)
    assert [row["args"] for row in rows] == ["x+y", "a+b", "+ab"]
    assert report == {"characters": 1, "texts": 4, "attempted": 6, "already drawn": 2, "added": 3,
                      "skipped inputs": {"outside requires": 1}}


def test_a_function_that_takes_no_text_has_no_report_and_its_file_is_not_read():
    def seeds(src, fn):
        raise AssertionError("read")
    assert text_seeds.additions("fn f", "f", [("n", "int")], ["value"], [{"n": 3}], seeds, set(), probe) == ([], {})


def test_a_file_that_cannot_be_read_for_texts_adds_nothing_and_says_so():
    def seeds(src, fn):
        raise KeyError("x")
    rows, report = text_seeds.additions("fn f", "f", NAMES, KINDS, [{"s": codes("ab")}], seeds, set(), probe)
    assert rows == [] and report == {"characters": 0, "texts": 0, "attempted": 0, "already drawn": 0, "added": 0,
                                     "skipped inputs": {}, "mining error": "KeyError"}


def test_an_answer_that_cannot_be_recorded_ends_the_additions_and_is_reported():
    def unrecordable(env):
        if env["s"] == codes("zz"):
            raise python_seeds.Unrecordable("the Python call cannot represent complex")
        return probe(env)
    seeds = lambda src, fn: ([], ["x+y", "zz", "yy"], None)                 # noqa: E731
    rows, report = text_seeds.additions("fn f", "f", NAMES, KINDS, [{"s": codes("ab")}], seeds, set(), unrecordable)
    assert rows == [] and report["unrecordable"] == "the Python call cannot represent complex" and report["attempted"] == 2


def test_no_more_inputs_are_tried_than_four_times_the_limit():
    def never(env):
        raise ValueError("outside requires")
    examples = [{"s": codes("ab" + chr(97 + i))} for i in range(12)]
    seeds = lambda src, fn: (list("+-*/^()#"), [], None)                    # noqa: E731
    rows, report = text_seeds.additions("fn f", "f", NAMES, KINDS, examples, seeds, set(), never, limit=5)
    assert rows == [] and report["attempted"] == 20 and report["skipped inputs"] == {"outside requires": 20}
