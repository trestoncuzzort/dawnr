"""t/verify_rs_tally.py: the tables under a measured run of `t/verify_rs.py` come from the run's own folder, which
holds the functions asked, each one's exit code and the record `--json` wrote for it. A function is counted at the
furthest stage any of its candidates reached, and an end that is neither a twin nor a refusal is named, not
dropped."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_rs_tally                                          # noqa: E402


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
    """A run folder as the registered command leaves it. A row is (file, function, exit code, record); an exit code of
    None leaves the function out of exits.txt and a record of None writes no record."""
    root = tmp_path / name
    (root / "out").mkdir(parents=True)
    (root / "functions.txt").write_text("".join(f"{f} {fn}\n" for f, fn, _code, _r in rows), encoding="utf-8")
    (root / "exits.txt").write_text("".join(f"{f} {fn} {code}\n" for f, fn, code, _r in rows if code is not None),
                                    encoding="utf-8")
    for f, fn, _code, r in rows:
        if r is not None:
            (root / "out" / (f.replace("/", "_") + "__" + fn + ".json")).write_text(json.dumps(r), encoding="utf-8")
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
        ("a.rs", "unposed", 1, None),
        ("a.rs", "waiting", None, None),
        ("a.rs", "odd", 0, record(refusal("parse"))),
        ("a.rs", "fine", 1, record(refusal("examples"))),
    ])
    rows = verify_rs_tally.read(run)
    assert [r["end"] for r in rows] == ["stopped by the time limit", "exit 2", "refused before the model was asked",
                                        "not run", "exit 0 with no twin on record", "NO MATCH SHOWN"]
    t = verify_rs_tally.tally(rows)
    assert t["functions"] == 6 and t["without a twin"] == 1 and sum(t["ends"].values()) == 6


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


def test_parse_refusals_are_grouped_by_what_the_parser_said(tmp_path):
    run = folder(tmp_path, "run", [
        ("a.rs", "f", 1, record(refusal("parse", "does not parse (expected 'task', found 'spec' [Task])"),
                               refusal("parse", "it does not parse (expected 'eof', found 'spec' [Task])"),
                               refusal("parse", "does not parse (unexpected character '^' [Id])"),
                               refusal("parse", "does not parse (expected 'id', found 't' [Stmt])"),
                               refusal("parse", "does not parse ('end of input' does not start an expression [Expr])"),
                               refusal("parse", "does not parse (comparisons do not chain; parenthesise)"),
                               refusal("well formed", "not well formed (expected 'task', found 'spec')"))),
    ])
    kinds = dict(verify_rs_tally.parse_kinds(verify_rs_tally.read(run)))
    assert kinds["a specification function or a gate line where the task or the end is expected"] == 2
    assert kinds["the character ^ or &"] == 1 and kinds["the name t"] == 1
    assert kinds["ends early, or leaves a block or a text open"] == 1
    assert kinds["other"] == 1 and kinds["all"] == 6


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
    assert "1 of 1 without a `MATCH` have a refusal at the `prover` stage (100%)" in out
    assert "| `bit/count.rs` `bit_count` | specification | 6 | 47 | 2 |" in out
    assert "questions asked: 14" in out
    assert "| examples | 0 | 1 | 1 |" in out
    assert "further here on 2, further there on 0, the same stage on 0" in out
