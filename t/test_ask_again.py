"""The second question of `dawnr verify --ask-again`: a refused reply and what the parser or the well-formed check
said of it (t/ask_again.py). Nothing here runs a person's code or a prover."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import ask_again                                                # noqa: E402
import spec_experiment as se                                    # noqa: E402
import surface                                                  # noqa: E402


def t(ensures, body="", before=""):
    return f"```t\nt 1\n{before}task double(n: int) returns (r: int)\n  ensures {ensures}\n{{\n{body}}}\n```"


FINE = t("r == 2 * n", "  r := 2 * n;\n")
CARET = t("r == 2 ^ n", "  r := 2 * n;\n")
SPEC_FUN_FIRST = "Here it is.\n" + t("r == twice(n)", "  r := 2 * n;\n", before="spec fun twice(n: int): int = 2 * n;\n") + "\nDone."
UNKNOWN_FUN = t("r == 2 * n", "  r := twice(n);\n")
CUT_SHORT = "```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 *"
GIVEN = surface.parse(se.find_block(t("r == 2 * n")))


def test_a_reply_the_parser_refuses_is_told_the_parsers_own_words_the_place_and_the_line():
    said = ask_again.complaint(CARET)
    assert said == ("The parser refused the t task in your reply, so nothing in it was checked:\n\n"
                    "line 3, column 18: unexpected character '^' [Id]\n"
                    "      ensures r == 2 ^ n\n"
                    "                     ^")
    # the line quoted is the line of the task, wherever the task sits in the reply
    moved = ask_again.complaint(SPEC_FUN_FIRST)
    assert "line 2, column 1: expected 'task', found 'spec' [Task]\n    spec fun twice(n: int): int = 2 * n;\n    ^" in moved


def test_a_reply_cut_short_is_told_where_the_text_ended():
    said = ask_again.complaint(CUT_SHORT)
    assert "line 5, column 11: 'end of input' does not start an expression [Expr]" in said
    assert said.endswith("\n      r := 2 *\n              ^")


def test_a_task_that_parses_and_breaks_a_rule_is_told_the_rules_without_the_checks_own_notes():
    said = ask_again.complaint(UNKNOWN_FUN)
    assert said == ("The t task in your reply parses, but it breaks a rule of the language, so nothing in it was run:\n\n"
                    "- call of unknown fun twice; declare it as a spec_fun above the body, or check the spelling")
    assert "[SPEC:" not in said


def test_a_body_that_changes_the_specification_it_was_given_is_told_so_before_any_rule():
    changed = t("r >= 0", "  r := twice(n);\n")                 # the specification is not the given one, and a rule is broken too
    said = ask_again.complaint(changed, GIVEN)
    assert said == ("The t task in your reply does not keep the specification it was given, so nothing in it was run:\n\n"
                    "- a given ensures is missing or altered")
    assert ask_again.complaint(FINE, GIVEN) is None


def test_nothing_is_said_of_a_reply_with_no_task_or_of_one_both_checks_take():
    assert ask_again.complaint("I cannot write that.") is None
    assert ask_again.complaint("") is None and ask_again.complaint(None) is None
    assert ask_again.complaint(FINE) is None


def test_the_mark_stands_under_its_column_in_a_line_indented_with_a_tab_and_no_line_end_is_quoted():
    reply = "```t\r\nt 1\r\ntask double(n: int) returns (r: int)\r\n  ensures r == 2 * n\r\n{\r\n\tr := 2 ^ n;\r\n}\r\n```"
    said = ask_again.complaint(reply)
    assert "\r" not in said and "unexpected character '^'" in said
    lines = said.split("\n")
    at = next(i for i, line in enumerate(lines) if line.endswith("r := 2 ^ n;"))
    assert lines[at] == "    \tr := 2 ^ n;" and lines[at + 1] == "    \t       ^"


def test_what_is_handed_back_is_cut_at_the_limit():
    many = t("r == 2 * n", "".join(f"  r := unknown_function_number_{i}(n);\n" for i in range(400)))
    said = ask_again.complaint(many)
    assert said.count("\n- ") == ask_again.LINES == 6           # the first rules only
    long_line = t("r == 2 ^ " + "n + " * 3000 + "n")
    assert len(ask_again.complaint(long_line)) == ask_again.CUT == 4000


def test_the_second_question_is_the_first_the_models_own_reply_and_what_was_said_of_it():
    first = [{"role": "system", "content": "S"}, {"role": "user", "content": "Write double."}]
    asked = ask_again.question(first, CARET, "the parser's words")
    assert asked == first + [{"role": "assistant", "content": CARET},
                             {"role": "user", "content": "the parser's words\n\nWrite the corrected task."}]
    assert first == [{"role": "system", "content": "S"}, {"role": "user", "content": "Write double."}]   # not changed in place
    # a writer that has never seen t still gets the language's reference first, and the turns after it in order
    with_reference = se.with_reference(asked)
    assert [m["role"] for m in with_reference] == ["system", "user", "assistant", "user"]
    assert with_reference[0]["content"].endswith("S") and with_reference[2:] == asked[2:]


def test_the_same_task_sent_back_is_seen_whatever_is_written_around_it():
    assert ask_again.same("Sorry, here it is again:\n" + CARET + "\n", CARET)
    assert not ask_again.same(FINE, CARET)
    assert ask_again.same("no task here", "no task here ") and not ask_again.same("no task here", CARET)


def test_how_often_a_reply_was_asked_about_is_said_in_words():
    assert [ask_again.times(k) for k in (1, 2, 3)] == ["asked again", "asked again 2 times", "asked again 3 times"]
