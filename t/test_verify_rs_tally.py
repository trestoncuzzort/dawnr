"""t/verify_rs_tally.py: the tables under a measured run of `t/verify_rs.py` come from the run's own folder, which
holds the functions asked, each one's exit code, what it printed and the record `--json` wrote for it. A function is
counted at the furthest stage any of its candidates reached, an end that is neither a twin nor a refusal is named, not
dropped, and a folder that does not add up stops the count. The test that runs the Rust command itself is skipped
where no sandbox for Rust runs."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_sandbox                                             # noqa: E402
import spec_check                                               # noqa: E402
import verify_py                                                # noqa: E402
import verify_rs                                                # noqa: E402
import verify_rs_tally                                          # noqa: E402

needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")


def refusal(stage, reason="", route="answers"):
    return {"route": route, "source": "answer 1", "stage": stage, "reason": reason}


def record(*stages, shown=None, route=None, asked=(5, 0, 0)):
    out = {"stages": list(stages), "shown": shown, "answers asked": asked[0]}
    if asked[1] or asked[2]:
        out.update({"specifications asked": asked[1], "bodies asked": asked[2]})
    if shown:
        out["route"] = route
    return out


TWIN = {"proved by": 6, "same as yours on": 47, "set aside": 2}


def folder(tmp_path, name, rows):
    """A run folder as the registered command leaves it. A row is (file, function, exit code, record) and, when the
    command printed something that matters, that text as a fifth part; an exit code of None leaves the function out
    of exits.txt and a record of None writes no record."""
    root = tmp_path / name
    (root / "out").mkdir(parents=True)
    (root / "functions.txt").write_text("".join(f"{row[0]} {row[1]}\n" for row in rows), encoding="utf-8")
    (root / "exits.txt").write_text("".join(f"{row[0]} {row[1]} {row[2]}\n" for row in rows if row[2] is not None),
                                    encoding="utf-8")
    for file, fn, _code, r, *said in rows:
        stem = file.replace("/", "_") + "__" + fn
        if r is not None:
            (root / "out" / (stem + ".json")).write_text(json.dumps(r), encoding="utf-8")
        if said:
            (root / "out" / (stem + ".txt")).write_text(said[0], encoding="utf-8")
    return root


def test_a_function_is_counted_at_the_furthest_stage_any_candidate_reached(tmp_path):
    run = folder(tmp_path, "run", [
        ("math/a.rs", "early", 1, record(refusal("parse"), refusal("parse"))),
        ("math/a.rs", "late", 1, record(refusal("parse"), refusal("prover"), refusal("examples"))),
        ("string/b.rs", "middle", 1, record(refusal("well formed"), refusal("specification check", route="specification"),
                                             asked=(5, 3, 0))),
    ])
    t = verify_rs_tally.tally(verify_rs_tally.read(run))
    assert t["stopped at"] == {"parse": 1, "specification check": 1, "prover": 1}
    assert t["without a twin"] == 3 and t["at the prover"] == 1


def test_refusals_are_counted_for_every_candidate_and_questions_are_summed(tmp_path):
    run = folder(tmp_path, "run", [
        ("math/a.rs", "early", 1, record(refusal("parse"), refusal("parse"))),
        ("math/a.rs", "late", 1, record(refusal("parse"), refusal("prover"), asked=(5, 3, 2))),
    ])
    t = verify_rs_tally.tally(verify_rs_tally.read(run))
    assert t["refusals"] == {"parse": 3, "prover": 1}
    assert t["asked"] == {"answers": 10, "specifications": 3, "bodies": 2, "all": 15}


def test_a_shown_twin_is_a_match_with_its_route_and_what_it_was_held_to(tmp_path):
    run = folder(tmp_path, "run", [
        ("bit/count.rs", "bit_count", 0, record(refusal("parse"), shown=TWIN, route="specification", asked=(5, 3, 1))),
        ("math/a.rs", "early", 1, record(refusal("parse"))),
    ])
    t = verify_rs_tally.tally(verify_rs_tally.read(run))
    assert t["ends"] == {"MATCH": 1, "NO MATCH SHOWN": 1}
    assert t["twins"] == [{"file": "bit/count.rs", "fn": "bit_count", "route": "specification", "proved by": 6,
                           "same as the function on": 47, "set aside": 2}]
    assert t["stopped at"] == {"parse": 1} and t["without a twin"] == 1


def test_an_end_that_is_neither_a_twin_nor_a_refusal_is_named(tmp_path):
    run = folder(tmp_path, "run", [
        ("a.rs", "slow", 124, None),
        ("a.rs", "broke", 2, None),
        ("a.rs", "waiting", None, None),
        ("a.rs", "odd", 0, record(refusal("parse"))),
        ("a.rs", "odder", 1, record(shown=TWIN, route="answers")),
        ("a.rs", "empty", 0, None),
        ("a.rs", "fine", 1, record(refusal("examples"))),
    ])
    rows = verify_rs_tally.read(run)
    assert [r["end"] for r in rows] == ["stopped by the time limit", "exit 2", "not run", "exit 0 with no twin on record",
                                        "exit 1 with a twin on record", "exit 0 with no record", "NO MATCH SHOWN"]
    t = verify_rs_tally.tally(rows)
    assert t["functions"] == 7 and t["without a twin"] == 1 and sum(t["ends"].values()) == 7


def test_an_exit_of_1_with_no_record_is_a_refusal_before_the_model_only_when_the_command_said_so(tmp_path):
    # verify_rs.py writes its record after the model was asked, so a refusal before that and a crash both leave exit
    # 1 and no record; only the refusal prints a line that starts `verify:`
    crash = ('Traceback (most recent call last):\n  File "t/verify_rs.py", line 121, in main\n'
             '    raise SystemExit(f"verify: {refused}")\nConnectionRefusedError: [Errno 111] Connection refused\n')
    run = folder(tmp_path, "run", [
        ("a.rs", "unposed", 1, None, "verify: the file does not compile alone: error[E0432]: unresolved import\n"),
        ("a.rs", "crashed", 1, None, crash),
        ("a.rs", "silent", 1, None, ""),
        ("a.rs", "unseen", 1, None),
    ])
    assert [r["end"] for r in verify_rs_tally.read(run)] == ["refused before the model was asked", "exit 1 with no record",
                                                             "exit 1 with no record", "exit 1 with no record"]


def test_a_run_in_which_no_function_reached_the_model_is_still_printed(tmp_path):
    refused = "verify: your Rust only compiles and runs in a sandbox here, and no Rust compiler was found\n"
    run = folder(tmp_path, "run", [("a.rs", "f", 1, None, refused), ("a.rs", "g", 1, None, refused)])
    out = verify_rs_tally.render(verify_rs_tally.read(run))
    assert "2 functions; 0 MATCH, 0 NO MATCH SHOWN, 2 refused before the model was asked" in out
    assert "questions asked: 0 (0 whole answers, 0 specifications, 0 bodies)" in out
    assert "0 of the 0 `NO MATCH SHOWN` have a refusal at the `prover` stage\n" in out


def test_only_the_records_of_functions_that_ended_in_a_twin_or_a_refusal_are_counted(tmp_path):
    run = folder(tmp_path, "run", [
        ("a.rs", "odd", 0, record(refusal("parse"), refusal("prover"))),
        ("a.rs", "fine", 1, record(refusal("examples"))),
    ])
    t = verify_rs_tally.tally(verify_rs_tally.read(run))
    assert t["refusals"] == {"examples": 1} and t["asked"]["all"] == 5 and t["at the prover"] == 0
    assert t["records not counted"] == 1
    assert "1 record of a function that ended another way is not counted below" in verify_rs_tally.render(verify_rs_tally.read(run))


def test_a_stage_the_stage_list_does_not_have_stops_the_count(tmp_path):
    # counted nowhere in the furthest-stage table and still in the refusals table, the two would disagree in silence
    run = folder(tmp_path, "run", [("a.rs", "f", 1, record(refusal("parse"), refusal("retry")))])
    with pytest.raises(SystemExit, match="'retry'"):
        verify_rs_tally.read(run)


def test_a_function_with_no_refusal_on_record_is_counted_as_none_and_is_not_past_the_examples(tmp_path):
    mine = folder(tmp_path, "mine", [("a.rs", "f", 1, record())])
    other = folder(tmp_path, "other", [("a.rs", "f", 1, record(refusal("parse")))])
    assert verify_rs_tally.tally(verify_rs_tally.read(mine))["stopped at"] == {"none": 1}
    c = verify_rs_tally.compare(verify_rs_tally.read(mine), verify_rs_tally.read(other))
    assert c["neither past the examples"] == 1 and c["further there"] == 1


def test_two_runs_are_read_function_by_function(tmp_path):
    mine = folder(tmp_path, "mine", [
        ("a.rs", "both", 0, record(shown=TWIN, route="answers")),
        ("a.rs", "only_mine", 0, record(shown=TWIN, route="answers")),
        ("a.rs", "only_other", 1, record(refusal("prover"))),
        ("a.rs", "further", 1, record(refusal("specification check"))),
        ("a.rs", "earlier", 1, record(refusal("parse"))),
        ("a.rs", "same", 1, record(refusal("examples"))),
    ])
    other = folder(tmp_path, "other", [
        ("a.rs", "both", 0, record(shown=TWIN, route="specification", asked=(5, 3, 1))),
        ("a.rs", "only_mine", 1, record(refusal("parse"))),
        ("a.rs", "only_other", 0, record(shown=TWIN, route="answers")),
        ("a.rs", "further", 1, record(refusal("examples"))),
        ("a.rs", "earlier", 1, record(refusal("well formed"))),
        ("a.rs", "same", 1, record(refusal("parse"), refusal("examples"))),
    ])
    c = verify_rs_tally.compare(verify_rs_tally.read(mine), verify_rs_tally.read(other))
    assert c["both"] == [("a.rs", "both")]
    assert c["only here"] == [("a.rs", "only_mine", "parse")]
    assert c["only there"] == [("a.rs", "only_other", "prover")]
    assert (c["further here"], c["further there"], c["same"]) == (2, 2, 2)
    assert c["cross"][("parse", "MATCH")] == 1 and c["cross"][("MATCH", "prover")] == 1
    assert c["cross"][("examples", "specification check")] == 1 and sum(c["cross"].values()) == 6
    assert c["neither past the examples"] == 2


def test_the_first_whole_answer_is_read_in_both_runs_as_the_same_request(tmp_path):
    # the first whole answer is asked for at temperature 0 with one seed, so with the same examples it is one request
    # in both runs; a refusal up to the examples is settled by the reply alone, so another end beside one means two
    # different replies, and two different ends after the examples can be one reply judged twice
    def said(stage, reason="", **more):
        return dict(refusal(stage, reason), **more)

    def asked(*stages, tests=("assert f(1) == 1",), **more):
        return dict(record(*stages, **more), tests=list(tests))

    mine = folder(tmp_path, "mine", [
        ("a.rs", "alike", 1, asked(said("parse", "expected ')'"))),
        ("a.rs", "other_words", 1, asked(said("parse", "expected ')'"))),
        ("a.rs", "other_stage", 1, asked(said("examples", "fails a test"))),
        ("a.rs", "one_early", 1, asked(said("prover", "no prover proved it"))),
        ("a.rs", "later", 1, asked(said("prover", "no prover proved it"))),
        ("a.rs", "twin_here", 0, asked(shown=TWIN, route="answers")),
        ("a.rs", "twin_both", 0, asked(shown=TWIN, route="answers")),
        ("a.rs", "twin_later", 0, asked(shown=TWIN, route="answers")),
        ("a.rs", "other_examples", 1, asked(said("parse", "x"))),
        ("a.rs", "asked_again", 1, asked(dict(said("examples", "fails a test", again=1), source="answer 1, asked again"),
                                         said("parse", "x"))),
        ("a.rs", "second_answer", 1, asked(dict(said("parse", "x"), source="answer 2"), said("well formed", "y"))),
        ("a.rs", "no_task", 1, asked(said("reply", "no task block"))),
        ("a.rs", "no_whole_answers", 1, asked(asked=(0, 3, 0))),
        ("a.rs", "not_asked", 1, None, "verify: no example could be taken from the function"),
    ])
    other = folder(tmp_path, "other", [
        ("a.rs", "alike", 1, asked(said("parse", "expected ')'"))),
        ("a.rs", "other_words", 1, asked(said("parse", "end of input"))),
        ("a.rs", "other_stage", 1, asked(said("parse", "end of input"))),
        ("a.rs", "one_early", 1, asked(said("well formed", "not well formed"))),
        ("a.rs", "later", 1, asked(said("specification check", "weak specification"))),
        ("a.rs", "twin_here", 1, asked(said("examples", "fails a test"))),
        ("a.rs", "twin_both", 0, asked(shown=TWIN, route="answers")),
        ("a.rs", "twin_later", 1, asked(said("prover", "no prover proved it"))),
        ("a.rs", "other_examples", 1, asked(said("parse", "x"), tests=("assert f(2) == 2",))),
        ("a.rs", "asked_again", 1, asked(said("parse", "x"))),
        ("a.rs", "second_answer", 1, asked(said("well formed", "y"))),
        ("a.rs", "no_task", 1, asked(said("prover", "no prover proved it"))),
        ("a.rs", "no_whole_answers", 1, asked(said("prover", "no prover proved it"))),
        ("a.rs", "not_asked", 1, None, "verify: no example could be taken from the function"),
    ])
    c = verify_rs_tally.compare(verify_rs_tally.read(mine), verify_rs_tally.read(other))
    assert c["first answer"] == {"one request": 11, "same end": 4, "two replies": 5, "another end later": 2}


def test_the_command_says_what_became_of_the_first_whole_answer_in_both_runs(tmp_path, capsys):
    mine = folder(tmp_path, "mine", [("a.rs", "f1", 1, record(refusal("parse", "x"))), ("a.rs", "f2", 1, record(refusal("prover"))),
                                     ("a.rs", "g", 1, record(refusal("parse", "x")))]
                  + [("a.rs", f"h{n}", 1, record(refusal("prover"))) for n in (1, 2, 3)]
                  + [("a.rs", "other_examples", 1, dict(record(refusal("parse")), tests=["assert f(1) == 1"]))])
    other = folder(tmp_path, "other", [("a.rs", "f1", 1, record(refusal("parse", "x"))), ("a.rs", "f2", 1, record(refusal("prover"))),
                                       ("a.rs", "g", 1, record(refusal("examples")))]
                   + [("a.rs", f"h{n}", 1, record(refusal("specification check"))) for n in (1, 2, 3)]
                   + [("a.rs", "other_examples", 1, dict(record(refusal("parse")), tests=["assert f(2) == 2"]))])
    assert verify_rs_tally.main([str(mine), "--against", str(other)]) == 0
    assert ("the first whole answer, one request in both runs (temperature 0, one seed, the same examples) for 6 functions: "
            "the same end on 2, two different replies on 1, another end after the examples on 3") in capsys.readouterr().out


def test_two_runs_over_different_functions_are_not_compared(tmp_path):
    mine = folder(tmp_path, "mine", [("a.rs", "f", 1, record(refusal("parse")))])
    other = folder(tmp_path, "other", [("a.rs", "g", 1, record(refusal("parse")))])
    with pytest.raises(SystemExit, match="not the same functions"):
        verify_rs_tally.compare(verify_rs_tally.read(mine), verify_rs_tally.read(other))


def test_a_function_named_twice_in_the_exits_stops_the_count(tmp_path):
    run = folder(tmp_path, "run", [("a.rs", "f", 1, record(refusal("parse")))])
    with (run / "exits.txt").open("a", encoding="utf-8") as exits:
        exits.write("a.rs f 0\n")
    with pytest.raises(SystemExit, match="twice"):
        verify_rs_tally.read(run)


def test_an_exit_code_for_a_function_that_was_not_asked_stops_the_count(tmp_path):
    run = folder(tmp_path, "run", [("a.rs", "f", 1, record(refusal("parse")))])
    with (run / "exits.txt").open("a", encoding="utf-8") as exits:
        exits.write("a.rs g 0\n")
    with pytest.raises(SystemExit, match="a.rs g, which functions.txt does not list"):
        verify_rs_tally.read(run)


def test_a_function_listed_twice_stops_the_count(tmp_path):
    run = folder(tmp_path, "run", [("a.rs", "f", 0, record(shown=TWIN, route="answers"))])
    with (run / "functions.txt").open("a", encoding="utf-8") as functions:
        functions.write("a.rs f\n")
    with pytest.raises(SystemExit, match="lists a.rs f twice"):
        verify_rs_tally.read(run)


def test_two_functions_whose_records_have_one_name_stop_the_count(tmp_path):
    # the registered command writes `/` as `_`, so these two would share one record and one twin would count twice
    run = folder(tmp_path, "run", [("a/b_c.rs", "f", 0, record(shown=TWIN, route="answers")), ("a_b/c.rs", "f", 0, None)])
    with pytest.raises(SystemExit, match="the same record"):
        verify_rs_tally.read(run)


def test_a_folder_without_the_run_s_two_lists_is_refused_by_name(tmp_path):
    run = folder(tmp_path, "run", [("a.rs", "f", 1, record(refusal("parse")))])
    (run / "exits.txt").unlink()
    with pytest.raises(SystemExit, match="no exits.txt"):
        verify_rs_tally.read(run)
    with pytest.raises(SystemExit, match="no functions.txt"):
        verify_rs_tally.read(tmp_path / "nowhere")


def test_parse_refusals_are_grouped_by_what_the_parser_said(tmp_path):
    run = folder(tmp_path, "run", [
        ("a.rs", "f", 1, record(refusal("parse", "does not parse (expected 'task', found 'spec' [Task])"),
                               refusal("parse", "it does not parse (expected 'eof', found 'spec' [Task])"),
                               refusal("parse", "it does not parse (expected 'task', found 'gate' [Task])"),
                               refusal("parse", "does not parse (unexpected character '^' [Id])"),
                               refusal("parse", "does not parse (expected 'id', found 't' [Task])"),
                               refusal("parse", "does not parse ('end of input' does not start an expression [Expr])"),
                               refusal("parse", "it does not parse (expected '{', found 'end of input' [Stmt])"),
                               refusal("parse", "does not parse ('forall' does not start an expression [Expr])"),
                               refusal("parse", "it does not parse ('exists' does not start an expression [Expr])"),
                               refusal("parse", "does not parse (expected 'task', found 'datatype' [Task])"),
                               refusal("parse", "does not parse (comparisons do not chain; parenthesise)"),
                               refusal("well formed", "not well formed (expected 'task', found 'spec')"))),
    ])
    kinds = dict(verify_rs_tally.parse_kinds(verify_rs_tally.read(run)))
    assert kinds["a specification function or a gate line where the task or the end is expected"] == 3
    assert kinds["the character ^ or &"] == 1 and kinds["the name t"] == 1
    assert kinds["ends early, or leaves a block or a text open"] == 2
    assert kinds["a quantifier, an if or a var where an expression must start"] == 2 and kinds["a datatype"] == 1
    assert kinds["other"] == 1 and kinds["all"] == 11


def test_the_command_prints_the_tables_and_the_reading(tmp_path, capsys):
    mine = folder(tmp_path, "mine", [
        ("bit/count.rs", "bit_count", 0, record(refusal("parse"), shown=TWIN, route="specification", asked=(5, 3, 1))),
        ("math/a.rs", "late", 1, record(refusal("parse"), refusal("prover"))),
    ])
    other = folder(tmp_path, "other", [
        ("bit/count.rs", "bit_count", 1, record(refusal("examples"))),
        ("math/a.rs", "late", 1, record(refusal("parse"))),
    ])
    assert verify_rs_tally.main([str(mine), "--against", str(other)]) == 0
    out = capsys.readouterr().out
    assert "2 functions; 1 MATCH, 1 NO MATCH SHOWN" in out
    assert "| prover | 1 |" in out
    assert "1 of the 1 `NO MATCH SHOWN` have a refusal at the `prover` stage (100%)" in out
    assert "| `bit/count.rs` `bit_count` | specification | 6 | 47 | 2 |" in out
    assert "questions asked: 14" in out
    assert "| examples | 0 | 1 | 1 |" in out
    assert "further here on 2, further there on 0, the same stage on 0" in out
    assert "not counted below" not in out


DOUBLE = "/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n"
TWICE = "```t\nt 1\ntask double(n: int) returns (r: int)\n  ensures r == 2 * n\n{\n  r := 2 * n;\n}\n```"
THRICE = TWICE.replace("2 * n", "3 * n")


def as_the_registered_command(run, corpus, file, fn):
    """One function through t/verify_rs.py as the registered command runs it: the record where `--json` puts it, what
    the command said in out/NAME.txt, and its exit code on a new line of exits.txt."""
    stem = file.replace("/", "_") + "__" + fn
    try:
        code, said = verify_rs.main(["--student", "127.0.0.1:1", "--file", str(corpus / file), "--fn", fn, "--whole", "1",
                                     "--json", str(run / "out" / (stem + ".json"))]), ""
    except SystemExit as stop:                                  # python prints the text and exits 1
        code, said = 1, f"{stop.code}\n"
    (run / "out" / (stem + ".txt")).write_text(said, encoding="utf-8")
    with (run / "exits.txt").open("a", encoding="utf-8") as exits:
        exits.write(f"{file} {fn} {code}\n")


@needs_rust
def test_the_records_the_rust_command_writes_are_the_ones_counted(tmp_path, monkeypatch, capsys):
    # the other tests write their records by hand; this one counts what verify_rs.py itself leaves, so a key renamed
    # there fails here and cannot print an empty column
    run, corpus = tmp_path / "run", tmp_path / "corpus"
    (run / "out").mkdir(parents=True)
    (corpus / "math").mkdir(parents=True)
    for name, source in (("double", DOUBLE), ("wrong", DOUBLE), ("broken", "use rand::Rng;\npub fn f(n: i64) -> i64 { n }\n")):
        (corpus / "math" / f"{name}.rs").write_text(source, encoding="utf-8")
    (run / "functions.txt").write_text("math/double.rs double\nmath/wrong.rs double\nmath/broken.rs f\n", encoding="utf-8")
    # the model is the replies listed for a function, then "no answer"; every prover agrees with every program
    replies, real = [], verify_py.verify
    agreed = {kernel: "verified / refuted" for kernel in spec_check.KERNELS}
    monkeypatch.setattr(verify_rs.python_beside, "api_decode", lambda *a, **k: (
        lambda conversations, temperature, salt, first, max_new: [(replies.pop(0) if replies else "no answer", True, 0)]))
    monkeypatch.setattr(verify_rs.verify_py, "verify", lambda *a, **k: real(
        *a, prover=lambda tasks, jobs: {task["name"]: agreed for task in tasks}, **k))
    for file, fn, said in (("math/double.rs", "double", [TWICE]), ("math/wrong.rs", "double", [THRICE]), ("math/broken.rs", "f", [])):
        replies[:] = said
        as_the_registered_command(run, corpus, file, fn)
    capsys.readouterr()
    rows = verify_rs_tally.read(run)
    assert [r["end"] for r in rows] == ["MATCH", "NO MATCH SHOWN", "refused before the model was asked"]
    t = verify_rs_tally.tally(rows)
    assert t["twins"] == [{"file": "math/double.rs", "fn": "double", "route": "answers", "proved by": len(spec_check.KERNELS),
                           "same as the function on": rows[0]["record"]["shown"]["same as yours on"], "set aside": 0}]
    assert t["twins"][0]["same as the function on"] >= 10
    assert t["stopped at"] == {"examples": 1} and t["refusals"]["examples"] == 1 and t["refusals"]["reply"] >= 1
    assert t["asked"]["answers"] == 2 and t["asked"]["specifications"] >= 1


EVIDENCE = Path(__file__).resolve().parent.parent / "release" / "evidence"
QWEN4, COMMAND_A = EVIDENCE / "verify-rs-run-2026-12-14-qwen4", EVIDENCE / "verify-rs-run-2026-12-12-command-a"


def test_the_two_measured_runs_count_from_their_records_in_the_repository_as_published():
    # the tables of t/PREDICT-2026-12-12-rust-verify-posing.md under "Result of the open model's run", "Result of the
    # second writer" and "The two runs read function by function", counted again from the records kept beside them
    qwen4, command_a = verify_rs_tally.read(QWEN4), verify_rs_tally.read(COMMAND_A)
    q, c = verify_rs_tally.tally(qwen4), verify_rs_tally.tally(command_a)
    assert (q["functions"], q["ends"]) == (161, {"MATCH": 14, "NO MATCH SHOWN": 147})
    assert q["stopped at"] == {"parse": 13, "well formed": 9, "examples": 55, "specification check": 40, "prover": 30}
    assert q["refusals"] == {"reply": 1, "parse": 648, "well formed": 160, "examples": 303, "specification check": 121,
                             "same as the function": 8, "prover": 80}
    assert (q["at the prover"], q["asked"]) == (30, {"answers": 805, "specifications": 462, "bodies": 151, "all": 1418})
    assert (c["functions"], c["ends"]) == (161, {"MATCH": 6, "NO MATCH SHOWN": 155})
    assert c["stopped at"] == {"parse": 31, "well formed": 12, "examples": 64, "specification check": 36,
                               "same as the function": 2, "prover": 10}
    assert c["refusals"] == {"parse": 771, "well formed": 152, "examples": 280, "specification check": 82,
                             "same as the function": 5, "prover": 30}
    assert (c["at the prover"], c["asked"]) == (10, {"answers": 805, "specifications": 477, "bodies": 100, "all": 1382})
    assert q["records not counted"] == c["records not counted"] == 0
    both = verify_rs_tally.compare(qwen4, command_a)
    assert (len(both["both"]), len(both["only here"]), len(both["only there"])) == (4, 10, 2)
    assert (both["further here"], both["further there"], both["same"], both["neither past the examples"]) == (68, 29, 64, 61)


def test_what_the_open_models_run_left_to_ask_about_counts_from_its_records_as_registered():
    # "What was known before" in t/PREDICT-2026-12-14-rust-ask-again.md: the first replies of the 147 functions with
    # no twin, and what another first reply to the same question did
    f = verify_rs_tally.first_replies(verify_rs_tally.read(QWEN4))
    assert f["answer"] == {"asked": 735, "no task": 1, "parse": 367, "well formed": 128, "past": 239, "examples": 137,
                           "others": pytest.approx(0.2096, abs=0.0001)}
    assert f["specification"] == {"asked": 441, "no task": 0, "parse": 225, "well formed": 0, "past": 216, "examples": 132,
                                  "others": pytest.approx(0.3422, abs=0.0001)}
    assert f["body"] == {"asked": 138, "no task": 0, "parse": 31, "well formed": 28, "past": 79, "examples": 18,
                         "others": pytest.approx(0.2847, abs=0.0001)}
    assert sum(f[kind][stage] for kind in f for stage in ("parse", "well formed")) == 779


# -- a run made with --ask-again: what asking again added is marked in each record, and both counts come from one run --

def again(stage, n, reason="", route="answers"):
    return dict(refusal(stage, reason, route), again=n)


def info(questions=0, shown=False, bodies=0, chains=(), rounds=2, **more):
    return {"rounds": rounds, "questions": questions, "bodies asked": bodies, "shown": shown, "chains": list(chains), **more}


def chain(kind, first, *then):
    return {"source": "answer 1", "kind": kind, "first": first, "then": list(then)}


def asked_run(tmp_path, name="again"):
    """Four functions: a twin without asking again; a twin only by asking again; no twin either way, further with it;
    nothing to ask about."""
    won = dict(record(refusal("parse"), refusal("parse", route="specification"), again("examples", 1), shown=TWIN,
                      route="specification", asked=(5, 3, 2)),
               refused=["answer 1: a", "answer 1: b", "answer 1: c"],
               specifications=[{"source": "specification 1, asked again", "verdict": "kept", "again": 1}],
               candidates=[{"source": "answer 2"}, {"source": "answer 1, asked again", "again": 1}])
    won["asked again"] = info(3, True, 2, [chain("answer", "parse", "examples"), chain("specification", "parse", "parse", "taken")],
                              source="specification 1, asked again 2 times, body 1", again=2, without="no specification held")
    lost = dict(record(refusal("well formed"), again("well formed", 1), again("prover", 2), asked=(5, 3, 0)))
    lost["asked again"] = info(4, False, 0, [chain("answer", "well formed", "well formed", "taken"), chain("body", "parse", "same"),
                                             chain("body", "well formed", "already tried")])
    return folder(tmp_path, name, [
        ("math/a.rs", "kept", 0, dict(record(refusal("parse"), shown=TWIN, route="answers"), **{"asked again": info()})),
        ("math/a.rs", "won", 0, won),
        ("math/b.rs", "lost", 1, lost),
        ("math/b.rs", "quiet", 1, dict(record(refusal("examples")), **{"asked again": info()})),
    ])


def test_a_run_made_with_asking_again_is_also_counted_as_it_would_stand_without(tmp_path):
    rows = verify_rs_tally.read(asked_run(tmp_path))
    with_it, without = verify_rs_tally.tally(rows), verify_rs_tally.tally(verify_rs_tally.without(rows))
    assert with_it["ends"] == {"MATCH": 2, "NO MATCH SHOWN": 2} and without["ends"] == {"MATCH": 1, "NO MATCH SHOWN": 3}
    assert with_it["stopped at"] == {"examples": 1, "prover": 1} and without["stopped at"] == {"parse": 1, "well formed": 1, "examples": 1}
    assert with_it["refusals"] == {"parse": 3, "well formed": 2, "examples": 2, "prover": 1}
    assert without["refusals"] == {"parse": 3, "well formed": 1, "examples": 1}
    assert with_it["asked"]["bodies"] == 2 and without["asked"]["bodies"] == 0     # the two bodies came of asking again
    assert [w["fn"] for w in without["twins"]] == ["kept"] and [w["fn"] for w in with_it["twins"]] == ["kept", "won"]
    won = next(r for r in verify_rs_tally.without(rows) if r["fn"] == "won")
    assert won["end"] == "NO MATCH SHOWN" and won["stopped at"] == "parse" and won["exit"] == 1
    assert with_it["asked"] == {"answers": 20, "specifications": 6, "bodies": 2, "again": 7, "all": 35}
    assert without["asked"] == {"answers": 20, "specifications": 6, "bodies": 0, "all": 26}
    assert won["record"]["shown"] is None and won["record"]["why"] == "no specification held" and "route" not in won["record"]
    assert "asked again" not in won["record"] and won["record"]["refused"] == ["answer 1: a", "answer 1: b"]
    assert won["record"]["specifications"] == [] and won["record"]["candidates"] == [{"source": "answer 2"}]
    assert rows[1]["record"]["shown"] == TWIN                    # the rows read are not changed


def test_a_run_made_without_asking_again_stands_as_it_is(tmp_path):
    run = folder(tmp_path, "run", [("math/a.rs", "early", 1, record(refusal("parse"))),
                                   ("math/a.rs", "twin", 0, record(shown=TWIN, route="answers"))])
    rows = verify_rs_tally.read(run)
    assert verify_rs_tally.without(rows) == rows and verify_rs_tally.asked_again(rows) is None
    assert "sked again" not in verify_rs_tally.render(rows)


def test_what_came_of_each_question_is_counted_by_the_kind_of_reply_and_the_try(tmp_path):
    a = verify_rs_tally.asked_again(verify_rs_tally.read(asked_run(tmp_path)))
    assert a["rounds"] == 2 and a["functions"] == 4 and a["asked about"] == 2
    assert a["questions"] == 7 and a["bodies asked"] == 2
    assert a["replies"] == {("answer", "parse"): 1, ("specification", "parse"): 1, ("answer", "well formed"): 1, ("body", "parse"): 1,
                            ("body", "well formed"): 1}
    assert a["tries"] == {("answer", 1, "examples"): 1, ("specification", 1, "parse"): 1, ("specification", 2, "taken"): 1,
                          ("answer", 1, "well formed"): 1, ("answer", 2, "taken"): 1, ("body", 1, "same"): 1,
                          ("body", 1, "already tried"): 1}
    assert a["won"] == [("math/a.rs", "won", "specification 1, asked again 2 times, body 1", 2)]


def test_records_that_do_not_agree_about_asking_again_stop_the_count(tmp_path):
    mixed = folder(tmp_path, "mixed", [("math/a.rs", "one", 1, dict(record(refusal("parse")), **{"asked again": info()})),
                                       ("math/a.rs", "two", 1, record(refusal("parse")))])
    with pytest.raises(SystemExit, match="1 of the 2 records were written with --ask-again"):
        verify_rs_tally.asked_again(verify_rs_tally.read(mixed))
    limits = folder(tmp_path, "limits", [("math/a.rs", "one", 1, dict(record(refusal("parse")), **{"asked again": info(rounds=1)})),
                                         ("math/a.rs", "two", 1, dict(record(refusal("parse")), **{"asked again": info(rounds=2)}))])
    with pytest.raises(SystemExit, match="different limits"):
        verify_rs_tally.asked_again(verify_rs_tally.read(limits))
    counts = folder(tmp_path, "counts", [("math/a.rs", "one", 1, dict(record(refusal("parse")), **{
        "asked again": info(3, chains=[chain("answer", "parse", "parse", "parse")])}))])
    with pytest.raises(SystemExit, match="math/a.rs one says the model was asked again 3 times and lists 2"):
        verify_rs_tally.asked_again(verify_rs_tally.read(counts))


def test_the_command_prints_both_counts_of_a_run_made_with_asking_again(tmp_path, capsys):
    run = asked_run(tmp_path)
    assert verify_rs_tally.main([str(run)]) == 0
    said = capsys.readouterr().out
    assert said.startswith("4 functions; 2 MATCH, 2 NO MATCH SHOWN\n")
    for line in ["questions asked: 35 (20 whole answers, 6 specifications, 2 bodies, 7 asked again)",
                 "| without asking again | 1 | 3 |", "| with asking again | 2 | 2 |",
                 "| refused by the parser | 1 | 1 | 1 | 3 |", "| refused by the well-formed check | 1 | 0 | 1 | 2 |",
                 "| whole answers, try 1 | 2 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 0 |", "| whole answers, try 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |",
                 "| specifications, try 1 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |", "| specifications, try 2 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |",
                 "| bodies, try 1 | 2 | 0 | 1 | 0 | 0 | 0 | 0 | 1 | 0 |", "| all | 7 | 2 | 1 | 1 | 1 | 1 | 0 | 1 | 0 |",
                 "| the first correction | 1 of 2 (50.0%) | 0 of 1 (0.0%) | 1 of 2 (50.0%) |",
                 "| a correction at any try | 2 of 2 (100.0%) | 1 of 1 (100.0%) | 1 of 2 (50.0%) |",
                 "| another first reply for the same function | 100.0% | 100.0% | - |",
                 "of the corrections that got past both checks, on the first try: 2 of 4 (50.0%)",
                 "of the corrected whole answers that got past both checks, refused by an example: 1 of 2 (50.0%)",
                 "questions asked again: 7, in 2 of the 3 functions with no twin before; first bodies asked for specifications that came of it: 2",
                 "a twin only with asking again: 1",
                 "  math/a.rs won (specification 1, asked again 2 times, body 1; without it, stopped at parse)"]:
        assert line in said.splitlines(), line
    assert verify_rs_tally.main([str(run), "--without-asking-again"]) == 0
    plain = capsys.readouterr().out
    assert plain.startswith("4 functions; 1 MATCH, 3 NO MATCH SHOWN\n") and "sked again" not in plain
    assert "questions asked: 26 (20 whole answers, 6 specifications, 0 bodies)" in plain.splitlines()


def test_the_two_shares_under_the_table_are_of_the_corrections_that_got_past_both_checks(tmp_path, capsys):
    # past both on the first try: two whole answers and a specification; on the second: one whole answer. Of the three
    # corrected whole answers past both, two failed an example and one was a program tried before. A body whose
    # correction held no task and a whole answer the parser refused twice count in neither share.
    chains = [chain("answer", "parse", "examples"), chain("answer", "well formed", "already tried"),
              chain("answer", "parse", "parse", "examples"), chain("answer", "parse", "parse", "parse"),
              chain("specification", "parse", "taken"), chain("body", "parse", "reply")]
    lost = dict(record(refusal("parse"), asked=(5, 3, 1)), **{"asked again": info(8, False, 0, chains)})
    assert verify_rs_tally.main([str(folder(tmp_path, "shares", [("math/a.rs", "lost", 1, lost)]))]) == 0
    said = capsys.readouterr().out.splitlines()
    assert "of the corrections that got past both checks, on the first try: 3 of 4 (75.0%)" in said
    assert "of the corrected whole answers that got past both checks, refused by an example: 2 of 3 (66.7%)" in said
    # and with no correction past both checks there is no share to give
    none = dict(record(refusal("parse")), **{"asked again": info(1, False, 0, [chain("answer", "parse", "parse")], rounds=1)})
    assert verify_rs_tally.main([str(folder(tmp_path, "none", [("math/a.rs", "lost", 1, none)]))]) == 0
    said = capsys.readouterr().out.splitlines()
    assert "of the corrections that got past both checks, on the first try: -" in said
    assert "of the corrected whole answers that got past both checks, refused by an example: -" in said


def test_a_run_as_it_would_stand_without_asking_again_is_read_beside_another_run(tmp_path, capsys):
    run = asked_run(tmp_path)
    earlier = folder(tmp_path, "earlier", [
        ("math/a.rs", "kept", 0, record(refusal("parse"), shown=TWIN, route="answers")),
        ("math/a.rs", "won", 1, record(refusal("parse"), refusal("parse", route="specification"), asked=(5, 3, 0))),
        ("math/b.rs", "lost", 1, record(refusal("well formed"), asked=(5, 3, 0))),
        ("math/b.rs", "quiet", 0, record(shown=TWIN, route="answers")),
    ])
    assert verify_rs_tally.main([str(run), "--without-asking-again", "--against", str(earlier)]) == 0
    said = capsys.readouterr().out
    assert "a twin in both: 1\n  math/a.rs kept" in said and "a twin here only: 0" in said
    assert "a twin there only: 1\n  math/b.rs quiet (here: examples)" in said


# -- the first replies of the functions with no twin: what a step that asks again has to work with --

def labelled(source, stage, route="answers", **more):
    return {"route": route, "source": source, "stage": stage, "reason": "", **more}


def first_run(tmp_path, name="first"):
    """Three functions. `a`: five whole answers (the parser refused two, the well-formed check one, an example one),
    three specifications (the parser refused one, the examples one) and three bodies (the well-formed check refused
    one, no prover proved another). `b`: five whole answers, all refused by the parser, and one with no task among
    three specifications. `c` shows a twin and is not counted."""
    a = record(labelled("answer 1", "parse"), labelled("answer 2", "parse"), labelled("answer 3", "well formed"),
               labelled("answer 4", "examples"),
               labelled("specification 1", "parse", "specification"), labelled("specification 2", "examples", "specification"),
               labelled("specification 3, body 1", "well formed", "specification"),
               labelled("specification 3, body 2", "prover", "specification"), asked=(5, 3, 3))
    b = record(*(labelled(f"answer {n}", "parse") for n in range(1, 6)), labelled("specification 2", "reply", "specification"),
               labelled("specification 1", "examples", "specification"), labelled("specification 3", "examples", "specification"),
               asked=(5, 3, 0))
    c = record(labelled("answer 1", "parse"), shown=TWIN, route="answers")
    return folder(tmp_path, name, [("math/a.rs", "a", 1, a), ("math/b.rs", "b", 1, b), ("math/c.rs", "c", 0, c)])


def test_the_first_replies_of_the_functions_with_no_twin_are_counted_by_kind(tmp_path):
    f = verify_rs_tally.first_replies(verify_rs_tally.read(first_run(tmp_path)))
    assert f["answer"] == {"asked": 10, "no task": 0, "parse": 7, "well formed": 1, "past": 2, "examples": 1,
                           "others": pytest.approx((3 * 2 / 4 + 5 * 0 / 4) / 8)}
    assert f["specification"] == {"asked": 6, "no task": 1, "parse": 1, "well formed": 0, "past": 4, "examples": 3,
                                  "others": pytest.approx(2 / 2)}
    assert f["body"] == {"asked": 3, "no task": 0, "parse": 0, "well formed": 1, "past": 2, "examples": 0,
                         "others": pytest.approx(2 / 2)}


def test_a_refused_reply_with_no_other_of_its_kind_is_left_out_of_the_share_of_the_others(tmp_path):
    lone = record(labelled("answer 1", "parse"), asked=(1, 0, 0))
    run = folder(tmp_path, "lone", [("math/a.rs", "a", 1, lone)])
    f = verify_rs_tally.first_replies(verify_rs_tally.read(run))
    assert f["answer"]["parse"] == 1 and f["answer"]["others"] is None
    assert f["specification"] == {"asked": 0, "no task": 0, "parse": 0, "well formed": 0, "past": 0, "examples": 0, "others": None}


def test_the_command_prints_the_first_replies_for_any_run(tmp_path, capsys):
    assert verify_rs_tally.main([str(first_run(tmp_path))]) == 0
    said = capsys.readouterr().out.splitlines()
    for line in ["| whole answers | 10 | 0 | 7 | 1 | 2 | 1 | 18.8% |", "| specifications | 6 | 1 | 1 | 0 | 4 | 3 | 100.0% |",
                 "| bodies | 3 | 0 | 0 | 1 | 2 | 0 | 100.0% |"]:
        assert line in said, line
    assert verify_rs_tally.main([str(folder(tmp_path, "lone", [("math/a.rs", "a", 1, record(labelled("answer 1", "parse"), asked=(1, 0, 0)))]))]) == 0
    assert "| whole answers | 1 | 0 | 1 | 0 | 0 | 0 | - |" in capsys.readouterr().out.splitlines()


def test_what_asking_again_is_held_against_is_counted_from_the_replies_before_it(tmp_path):
    # the first replies of a run made with --ask-again are the ones its routes got: nothing marked `again` is among them
    rows = verify_rs_tally.read(asked_run(tmp_path))
    before = verify_rs_tally.first_replies(verify_rs_tally.without(rows))
    assert before["answer"] == {"asked": 15, "no task": 0, "parse": 1, "well formed": 1, "past": 13, "examples": 1,
                                "others": pytest.approx(1.0)}
    assert before["body"]["asked"] == 0 and before["body"]["others"] is None
    assert verify_rs_tally.first_replies(rows) != before


AGAIN = EVIDENCE / "verify-rs-run-2026-12-14-qwen4-ask-again"


def test_the_run_made_with_asking_again_counts_from_its_records_in_the_repository_as_published():
    # the counts of t/PREDICT-2026-12-14-rust-ask-again.md under "Result", counted again from the records kept beside
    # the first run's: the run as it ran, what was asked again and what came of it, the same run as it would stand
    # without the step, and that read beside the first run
    rows = verify_rs_tally.read(AGAIN)
    t = verify_rs_tally.tally(rows)
    assert (t["functions"], t["ends"], t["records not counted"]) == (161, {"MATCH": 14, "NO MATCH SHOWN": 147}, 0)
    assert t["stopped at"] == {"well formed": 1, "examples": 54, "specification check": 48, "same as the function": 4, "prover": 40}
    assert t["refusals"] == {"reply": 1, "parse": 1142, "well formed": 430, "examples": 573, "specification check": 235,
                             "same as the function": 17, "prover": 146}
    assert (t["at the prover"], t["asked"]) == (40, {"answers": 805, "specifications": 459, "bodies": 219, "again": 1181,
                                                    "all": 2664})
    a = verify_rs_tally.asked_again(rows)
    assert (a["rounds"], a["functions"], a["asked about"], a["questions"], a["bodies asked"]) == (2, 161, 145, 1181, 64)
    assert a["replies"] == {("answer", "parse"): 372, ("answer", "well formed"): 113, ("specification", "parse"): 207,
                            ("body", "parse"): 59, ("body", "well formed"): 34}
    assert a["won"] == [("bit_manipulation/hamming_distance.rs", "bit_count", "answer 4, asked again", 1),
                        ("ciphers/base16.rs", "base16_encode", "answer 4, asked again 2 times", 2),
                        ("searching/linear_search.rs", "linear_search", "answer 1, asked again 2 times", 2),
                        ("string/isomorphism.rs", "is_isomorphic", "specification 1, asked again, body 1", 1)]
    said = verify_rs_tally.render(rows).splitlines()
    for line in ("| without asking again | 10 | 151 |", "| with asking again | 14 | 147 |",
                 "| whole answers, try 1 | 485 | 76 | 0 | 151 | 124 | 93 | 0 | 41 | 0 |",
                 "| all | 1181 | 274 | 0 | 361 | 217 | 158 | 0 | 171 | 0 |",
                 "| the first correction | 169 of 485 (34.8%) | 106 of 207 (51.2%) | 29 of 93 (31.2%) |",
                 "| a correction at any try | 254 of 485 (52.4%) | 143 of 207 (69.1%) | 35 of 93 (37.6%) |",
                 "| another first reply for the same function | 24.1% | 38.1% | 24.5% |",
                 "of the corrections that got past both checks, on the first try: 304 of 432 (70.4%)",
                 "of the corrected whole answers that got past both checks, refused by an example: 147 of 254 (57.9%)",
                 "| whole answers | 755 | 1 | 374 | 116 | 264 | 150 | 24.1% |"):
        assert line in said, line
    plain = verify_rs_tally.without(rows)
    p = verify_rs_tally.tally(plain)
    assert (p["ends"], p["at the prover"]) == ({"MATCH": 10, "NO MATCH SHOWN": 151}, 29)
    assert p["asked"] == {"answers": 805, "specifications": 459, "bodies": 155, "all": 1419}
    assert p["refusals"] == {"reply": 1, "parse": 648, "well formed": 143, "examples": 312, "specification check": 137,
                             "same as the function": 9, "prover": 77}
    c = verify_rs_tally.compare(plain, verify_rs_tally.read(QWEN4))
    assert len(c["both"]) == 8
    assert [fn for _file, fn, _where in c["only here"]] == ["has_subset_with_sum", "infix_to_postfix"]
    assert [fn for _file, fn, _where in c["only there"]] == ["bit_count", "base16_encode", "factors", "heapify",
                                                             "initialize_z_array_from_previous_match", "match_pattern"]
    assert (c["further here"], c["further there"], c["same"]) == (27, 27, 107)
    assert c["first answer"] == {"one request": 161, "same end": 48, "two replies": 101, "another end later": 12}
