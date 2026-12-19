"""t/lift_rust_census.py: how far each free function of a folder of Rust files gets through the reader and the body
check. The stages are tested with stand-ins for the lifter, the compiled subject and the comparison, on small files made
here, so they run where there is no Rust and no Dafny; the last test of the full count needs both. The count of a
collection must be traceable function by function, as a front end's failures are listed by reason in the evaluation
at pereq.dev/hax/frontend/evaluation, and the reasons must add up to the functions counted."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import lift_check_rust                                          # noqa: E402
import lift_rust                                                # noqa: E402
import lift_rust_census as census_mod                           # noqa: E402
import run_record                                               # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                            # noqa: E402
import rust_subject                                             # noqa: E402
import rust_syntax                                              # noqa: E402
from verifiers import dafny                                     # noqa: E402

needs_rust = pytest.mark.skipif(not rust_sandbox.available(), reason="no sandbox for Rust here")
needs_dafny = pytest.mark.skipif(not dafny.DAFNY, reason="no Dafny here")
needs_helper = pytest.mark.skipif(not rust_syntax.available(), reason="the grammar helper is not built here")

ADD = "pub fn add(a: i64, b: i64) -> i64 { a + b }\n"


def verdict(outcome="agrees", why="", answered=40, aside=3, first=None):
    return {"outcome": outcome, "inputs": answered + aside, "answered": answered, "set aside": aside,
            "t out of steps": 0, "from": {}, "first": first, "why": why}


def refused(stage, reason, detail="seen", refusals=None, rewrites=None):
    return {"fn": "?", "outcome": "refused", "stage": stage, "reason": reason, "detail": detail,
            "refusals": [[reason, detail]] if refusals is None else refusals, "rewrites": rewrites or [],
            "dafny": None, "task": None, "params": [], "returns": {}}


LIFTED = {"fn": "?", "outcome": "lifted", "stage": None, "reason": None, "detail": None, "refusals": [],
          "rewrites": ["widen"], "dafny": "method m()", "task": {"task": "stand-in"}, "params": [], "returns": {}}


class World:
    """What the stand-ins were asked, and what they say for a function (by name; anything else is lifted and agrees)."""

    def __init__(self):
        self.parsed, self.lifted, self.built, self.compared, self.closed = [], [], [], [], []
        self.lift_says, self.load_fails, self.compare_says = {}, set(), {}


@pytest.fixture
def world(monkeypatch):
    w = World()

    def parse(source, timeout=20.0):
        w.parsed.append(source)
        if "BROKEN" in source:
            raise rust_syntax.NotParsed("expected an item", line=1)
        return {"source": source}

    def lift(source, fn, out_dir, timeout_s=120.0, tree=None):
        w.lifted.append((fn, Path(out_dir), tree))
        said = w.lift_says.get(fn, LIFTED)
        if isinstance(said, Exception):
            raise said
        return said

    class Subject:
        def __init__(self, function, edition="2021", per_call=3):
            self.fn = function["fn"]
            if self.fn in w.load_fails:
                raise rust_sandbox.LoadError("error[E0432]: unresolved import `rand`\n --> main.rs:1:5\nmore")
            w.built.append((self.fn, edition, per_call))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            w.closed.append(self.fn)

    def compare(task, function, subject, source="", n=200):
        w.compared.append(function["fn"])
        said = w.compare_says.get(function["fn"], verdict())
        if isinstance(said, Exception):
            raise said
        return said

    monkeypatch.setattr(rust_syntax, "parse", parse)
    monkeypatch.setattr(lift_rust, "lift", lift)
    monkeypatch.setattr(rust_subject, "RustSubject", Subject)
    monkeypatch.setattr(lift_check_rust, "compare", compare)
    monkeypatch.setattr(rust_sandbox, "toolchain", lambda: {"rustc": "rustc", "sysroot": "s", "version": "1.97.1"})
    return w


def put(folder: Path, name: str, text: str) -> None:
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def by_fn(c: dict) -> dict:
    return {r["fn"]: r for r in c["rows"]}


def sections(text: str) -> list:
    return text.split("\n\n")


def rows_of(section: str) -> list:
    """The cells of each row of a markdown table in `section`, without the header and the rule under it."""
    lines = [line for line in section.splitlines() if line.startswith("|")]
    return [[cell.strip() for cell in line.strip("|").split("|")] for line in lines[2:]]


STAGES = """\
pub fn nothing() -> i64 { 1 }
pub fn generic<T>(a: T) -> T { a }
pub fn bump(v: &mut i64) { *v += 1 }
pub fn fallible(a: i64) -> Result<i64, String> { Ok(a) }
pub fn macro_user(a: i64) -> i64 { a }
pub fn lifter_stop(a: i64) -> i64 { a }
pub fn no_build(a: i64) -> i64 { a }
pub fn differs(a: i64) -> i64 { a }
pub fn too_few(a: i64) -> i64 { a }
pub fn wrong(a: i64) -> i64 { a }
pub fn fine(a: i64) -> i64 { a }
"""


def test_every_function_is_one_row_in_file_order_and_each_agrees_when_nothing_stops_it(tmp_path, world):
    put(tmp_path, "a.rs", ADD + "pub fn sub(a: i64, b: i64) -> i64 { a - b }\n")
    put(tmp_path, "sub/b.rs", "pub fn mul(a: i64, b: i64) -> i64 { a * b }\n")
    c = census_mod.census(tmp_path, tmp_path / "out")
    assert [(r["file"], r["fn"]) for r in c["rows"]] == [("a.rs", "add"), ("a.rs", "sub"), ("sub/b.rs", "mul")]
    assert (c["files"], c["functions"], c["agrees"], c["past the signature"]) == (2, 3, 3, 3)
    assert c["by outcome"] == {"agrees": 3} and c["by stage"] == {"none": 3}
    assert c["rustc"] == "1.97.1" and c["edition"] == "2021" and c["files not read"] == []
    row = c["rows"][0]
    assert (row["outcome"], row["stage"], row["detail"], row["refusals"]) == ("agrees", None, None, [])
    assert (row["answered"], row["set aside"], row["first"]) == (40, 3, None)
    assert row["rewrites"] == ["widen"] and row["adapters"] == []


def test_the_stages_come_in_order_and_each_stops_the_function(tmp_path, world):
    put(tmp_path, "stages.rs", STAGES)
    put(tmp_path, "broken.rs", "pub fn broken(a: i64) -> i64 { a } // BROKEN\n")
    world.lift_says["macro_user"] = refused("reader", "macro", "println!", rewrites=["w"])
    world.lift_says["lifter_stop"] = refused("lifter", "no-ensures", "no postcondition")
    world.load_fails.add("no_build")
    world.compare_says["differs"] = verdict("signature differs", "a parameter is not carried", answered=0, aside=0)
    world.compare_says["too_few"] = verdict("too few answered", "answered 4 of 9", answered=4, aside=5)
    world.compare_says["wrong"] = verdict("disagrees", "at [3] rust 4 and t 5", answered=7, aside=0, first={"args": [3]})
    c = census_mod.census(tmp_path, tmp_path / "out")
    got = {fn: (r["outcome"], r["stage"]) for fn, r in by_fn(c).items()}
    assert got == {
        "nothing": ("no parameter", "signature"),
        "generic": ("adapter: generics", "reader"),
        "bump": ("adapter: mut-ref-param", "reader"),
        "fallible": ("adapter: error-result", "reader"),
        "broken": ("not-parsed", "syntax"),
        "macro_user": ("macro", "reader"),
        "lifter_stop": ("no-ensures", "lifter"),
        "no_build": ("does not compile alone", "compile"),
        "differs": ("signature differs", "compare"),
        "too_few": ("too few answered", "compare"),
        "wrong": ("disagrees", "compare"),
        "fine": ("agrees", None)}
    # no stand-in saw a function after the stage that stopped it
    lifted = {fn for fn, _, _ in world.lifted}
    assert lifted == {"macro_user", "lifter_stop", "no_build", "differs", "too_few", "wrong", "fine"}
    assert set(world.built) == {(fn, "2021", 1) for fn in ("differs", "too_few", "wrong", "fine")}
    assert set(world.compared) == {"differs", "too_few", "wrong", "fine"}
    assert sorted(world.closed) == sorted(world.compared)
    rows = by_fn(c)
    assert rows["no_build"]["detail"] == "error[E0432]: unresolved import `rand`"
    assert rows["macro_user"]["detail"] == "println!" and rows["macro_user"]["rewrites"] == ["w"]
    assert rows["broken"]["detail"] == "expected an item"
    assert rows["wrong"]["detail"] == "at [3] rust 4 and t 5" and rows["wrong"]["first"] == {"args": [3]}
    assert (rows["wrong"]["answered"], rows["wrong"]["set aside"]) == (7, 0)
    assert rows["nothing"]["answered"] is None and rows["macro_user"]["set aside"] is None
    assert rows["nothing"]["detail"] == "`nothing` takes no parameter"
    assert c["agrees"] == 1 and c["past the signature"] == 11     # every row but `nothing` (signature) is past it


def test_an_adapter_is_the_refusal_with_every_one_that_applies_in_order_and_the_reader_never_runs(tmp_path, world):
    put(tmp_path, "adapters.rs", "pub fn both<T>(v: &mut i64, t: T) -> Result<i64, String> { Ok(1) }\n"
                                 "pub fn only_generic<T, U>(a: T, b: U) -> T { a }\n")
    c = census_mod.census(tmp_path, tmp_path / "out")
    both, only = by_fn(c)["both"], by_fn(c)["only_generic"]
    assert both["outcome"] == "adapter: generics" and both["stage"] == "reader"
    assert both["refusals"] == [["adapter: generics", "type parameters: T"], ["adapter: mut-ref-param", "parameters: v"],
                                ["adapter: error-result", "returns Result<i64, String>"]]
    assert both["detail"] == "type parameters: T"
    assert both["adapters"] == ["posed with `i64` for `T`", "inputs where it returns an error are not covered",
                                "the answer is the returned value with the changed argument `v`"]
    assert only["refusals"] == [["adapter: generics", "type parameters: T, U"]]
    assert world.lifted == [] and world.parsed == [] and world.built == []


def test_the_tree_is_parsed_once_per_file_and_only_when_a_function_gets_that_far(tmp_path, world):
    put(tmp_path, "two.rs", ADD + "pub fn sub(a: i64, b: i64) -> i64 { a - b }\n")
    put(tmp_path, "signature_only.rs", "pub fn nothing() -> i64 { 1 }\n")
    put(tmp_path, "adapter_only.rs", "pub fn generic<T>(a: T) -> T { a }\n")
    census_mod.census(tmp_path, tmp_path / "out")
    assert len(world.parsed) == 1 and world.parsed[0].startswith("pub fn add")
    assert [tree for _, _, tree in world.lifted] == [{"source": world.parsed[0]}] * 2


def test_a_file_that_does_not_parse_is_asked_once_however_many_functions_and_jobs(tmp_path, world):
    put(tmp_path, "broken.rs", "".join(f"pub fn f{i}(a: i64) -> i64 {{ a }}\n" for i in range(20)) + "// BROKEN\n")
    c = census_mod.census(tmp_path, tmp_path / "out", jobs=4)
    assert len(world.parsed) == 1 and c["by outcome"] == {"not-parsed": 20}


def test_lift_gets_the_tree_and_a_folder_named_for_the_file_inside_the_output_folder(tmp_path, world):
    put(tmp_path, "deep/dir/x.rs", ADD)
    out = tmp_path / "out"
    census_mod.census(tmp_path, out)
    (fn, out_dir, tree), = world.lifted
    assert fn == "add" and out_dir == out / "lifted" / "deep__dir__x.rs" and tree == {"source": ADD}


def test_the_subject_gets_the_edition_and_one_second_a_call_and_is_closed_even_when_the_check_breaks(tmp_path, world):
    assert census_mod.CALL_SECONDS == 1
    put(tmp_path, "a.rs", ADD + "pub fn sub(a: i64, b: i64) -> i64 { a - b }\n")
    world.compare_says["sub"] = ValueError("the check broke")
    c = census_mod.census(tmp_path, tmp_path / "out", edition="2018")
    assert sorted(world.built) == [("add", "2018", 1), ("sub", "2018", 1)]
    assert sorted(world.closed) == ["add", "sub"]
    sub = by_fn(c)["sub"]
    assert (sub["outcome"], sub["stage"], sub["detail"]) == ("other", None, "ValueError: the check broke")
    assert c["edition"] == "2018"


def test_anything_else_that_is_raised_is_other_with_its_words_cut_at_240_and_the_count_goes_on(tmp_path, world):
    put(tmp_path, "a.rs", ADD + "pub fn sub(a: i64, b: i64) -> i64 { a - b }\n")
    world.lift_says["add"] = RuntimeError("x" * 500)
    c = census_mod.census(tmp_path, tmp_path / "out")
    add = by_fn(c)["add"]
    assert add["outcome"] == "other" and add["stage"] is None
    assert add["detail"] == ("RuntimeError: " + "x" * 500)[:240]
    assert by_fn(c)["sub"]["outcome"] == "agrees"
    assert c["functions"] == 2 and c["past the signature"] == 1   # `other` is not counted as past the signature


def test_a_name_an_earlier_function_of_the_file_has_is_other_and_is_not_posed(tmp_path, world):
    put(tmp_path, "a.rs", "pub fn same(a: i64) -> i64 { a }\npub fn same(b: i64) -> i64 { b }\n")
    c = census_mod.census(tmp_path, tmp_path / "out")
    first, again = c["rows"]
    assert first["outcome"] == "agrees"
    assert (again["outcome"], again["stage"]) == ("other", None)
    assert "earlier function" in again["detail"]
    assert [fn for fn, _, _ in world.lifted] == ["same"]
    assert c["functions"] == 2 and c["by outcome"] == {"agrees": 1, "other": 1}


def test_a_file_that_cannot_be_read_is_listed_by_name_and_is_not_a_function(tmp_path, world):
    put(tmp_path, "a.rs", ADD)
    (tmp_path / "bad.rs").write_bytes(b"pub fn f(a: i64) -> i64 { \xff }\n")
    c = census_mod.census(tmp_path, tmp_path / "out")
    assert c["files"] == 2 and c["functions"] == 1
    assert [f["file"] for f in c["files not read"]] == ["bad.rs"] and "UnicodeDecodeError" in c["files not read"][0]["why"]
    assert "bad.rs" in census_mod.table(c)


def test_the_rows_are_the_same_with_four_jobs_as_with_one(tmp_path, world):
    put(tmp_path, "stages.rs", STAGES)
    put(tmp_path, "b.rs", ADD)
    world.lift_says["macro_user"] = refused("reader", "macro")
    one = census_mod.census(tmp_path, tmp_path / "out1", jobs=1)
    many = census_mod.census(tmp_path, tmp_path / "out4", jobs=4)
    assert one == many


def test_a_folder_named_like_a_rust_file_is_not_a_file_so_an_output_folder_inside_the_collection_is_safe(tmp_path, world):
    put(tmp_path, "a.rs", ADD)
    first = census_mod.census(tmp_path, tmp_path / "out")
    assert world.lifted[0][1] == tmp_path / "out" / "lifted" / "a.rs"
    world.lifted[0][1].mkdir(parents=True)                      # as the real lift does
    again = census_mod.census(tmp_path, tmp_path / "out")
    assert (first["files"], first["functions"]) == (again["files"], again["functions"]) == (1, 1)


def test_by_outcome_is_in_falling_order_and_by_stage_adds_up(tmp_path, world):
    put(tmp_path, "stages.rs", STAGES)
    world.lift_says["macro_user"] = refused("reader", "macro")
    world.lift_says["lifter_stop"] = refused("lifter", "macro")
    c = census_mod.census(tmp_path, tmp_path / "out")
    counts = list(c["by outcome"].values())
    assert counts == sorted(counts, reverse=True) and sum(counts) == c["functions"]
    assert c["by outcome"]["macro"] == 2
    assert sum(c["by stage"].values()) == c["functions"] and c["by stage"]["reader"] == 4


def test_the_first_table_adds_up_to_the_functions_counted_and_names_the_stage(tmp_path, world):
    put(tmp_path, "stages.rs", STAGES)
    put(tmp_path, "b.rs", ADD)
    world.lift_says["macro_user"] = refused("reader", "macro")
    world.lift_says["lifter_stop"] = refused("lifter", "macro")
    c = census_mod.census(tmp_path, tmp_path / "out")
    text = census_mod.table(c)
    head = text.splitlines()[0]
    assert head == ("rustc 1.97.1, edition 2021: 2 files, 12 free functions outside tests, "
                    "11 past the signature, 6 agree")
    first = rows_of(sections(text)[1])
    assert first[0][0] == "agrees" and first[-1] == ["all", "", "12"]
    body = first[:-1]
    assert sum(int(r[2]) for r in body) == c["functions"] == 12
    assert ["macro", "reader", "1"] in body and ["macro", "lifter", "1"] in body
    assert ["no parameter", "signature", "1"] in body


def test_the_second_table_credits_a_reason_only_to_functions_whose_every_reader_refusal_has_it(tmp_path, world):
    put(tmp_path, "r.rs", "".join(f"pub fn {n}(a: i64) -> i64 {{ a }}\n" for n in
                                  ("one", "same_twice", "two_reasons", "lifter_one", "plain")) +
        "pub fn generic<T>(a: T) -> T { a }\npub fn generic_and_error<T>(a: T) -> Result<T, String> { Ok(a) }\n")
    world.lift_says["one"] = refused("reader", "macro", "println!")
    world.lift_says["same_twice"] = refused("reader", "macro", "a", refusals=[["macro", "a"], ["macro", "b"]])
    world.lift_says["two_reasons"] = refused("reader", "macro", "a", refusals=[["macro", "a"], ["loop-label", "b"]])
    world.lift_says["lifter_one"] = refused("lifter", "no-ensures")
    c = census_mod.census(tmp_path, tmp_path / "out")
    parts = sections(census_mod.table(c))
    assert rows_of(parts[2]) == [["macro", "2"]]
    assert "would be read with this one rule" in parts[2].splitlines()[0]
    # nobody asked the reader about the two with a type parameter, so no rule is credited with them
    assert parts[3].startswith("2 function(s) stopped at an adapter") and "--reading-only" in parts[3]


def test_a_reader_refusal_with_no_refusals_listed_is_credited_to_its_own_reason(tmp_path, world):
    put(tmp_path, "r.rs", ADD)
    world.lift_says["add"] = refused("reader", "macro", refusals=[])
    second = rows_of(sections(census_mod.table(census_mod.census(tmp_path, tmp_path / "out")))[2])
    assert second == [["macro", "1"]]


def test_the_table_is_ascii_and_has_no_second_table_rows_when_the_reader_refused_nothing(tmp_path, world):
    put(tmp_path, "a.rs", ADD)
    text = census_mod.table(census_mod.census(tmp_path, tmp_path / "out"))
    assert text.isascii() and rows_of(sections(text)[2]) == []


# ---------------------------------------------------------------- the command

def command(world, monkeypatch, tmp_path, *extra, rustc="1.97.1", sandbox=True, dafny_at="/somewhere/dafny"):
    monkeypatch.setattr(dafny, "DAFNY", dafny_at)
    monkeypatch.setattr(rust_sandbox, "available", lambda: sandbox)
    monkeypatch.setattr(rust_sandbox, "toolchain", lambda: {"rustc": "rustc", "sysroot": "s", "version": rustc})
    monkeypatch.setattr(rust_syntax, "available", lambda: True)
    monkeypatch.setattr(run_record, "commit_of", lambda folder: "c0ffee")
    return census_mod.main([str(tmp_path / "src"), "--out", str(tmp_path / "out"), *extra])


def test_the_command_writes_the_count_and_a_record_and_prints_the_table(tmp_path, world, monkeypatch, capsys):
    put(tmp_path, "src/a.rs", ADD)
    assert command(world, monkeypatch, tmp_path, "--jobs", "2", "--edition", "2018") == 0
    out = tmp_path / "out"
    c = json.loads((out / "census.json").read_text(encoding="utf-8"))
    assert c["functions"] == 1 and c["edition"] == "2018" and c["rows"][0]["outcome"] == "agrees"
    r = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert (r["collection commit"], r["rustc"], r["edition"], r["jobs"], r["exit"]) == ("c0ffee", "1.97.1", "2018", 2, 0)
    assert r["command"][1:] == [str(tmp_path / "src"), "--out", str(tmp_path / "out"), "--jobs", "2", "--edition", "2018"]
    assert "census.json" in r["sha256"]
    assert census_mod.table(c) in capsys.readouterr().out


def test_the_command_refuses_a_compiler_that_is_not_the_pinned_one_unless_told_otherwise(tmp_path, world, monkeypatch):
    put(tmp_path, "src/a.rs", ADD)
    with pytest.raises(SystemExit, match="not 1.97.1"):
        command(world, monkeypatch, tmp_path, rustc="1.80.0")
    assert not (tmp_path / "out" / "census.json").exists()
    assert command(world, monkeypatch, tmp_path, "--any-rustc", rustc="1.80.0") == 0


def test_the_command_says_so_when_there_is_no_sandbox_no_helper_or_no_folder(tmp_path, world, monkeypatch):
    put(tmp_path, "src/a.rs", ADD)
    with pytest.raises(SystemExit, match="sandbox"):
        command(world, monkeypatch, tmp_path, sandbox=False)
    monkeypatch.setattr(rust_syntax, "available", lambda: False)
    monkeypatch.setattr(rust_sandbox, "available", lambda: True)
    with pytest.raises(SystemExit, match="grammar helper"):
        census_mod.main([str(tmp_path / "src"), "--out", str(tmp_path / "out")])
    with pytest.raises(SystemExit, match="not a folder"):
        census_mod.main([str(tmp_path / "nowhere"), "--out", str(tmp_path / "out")])


def test_the_full_count_is_refused_where_dafny_is_not_installed(tmp_path, world, monkeypatch):
    put(tmp_path, "src/a.rs", ADD)
    with pytest.raises(SystemExit, match="--reading-only.*dafny"):
        command(world, monkeypatch, tmp_path, dafny_at="")
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("clean", [True, False, None])
def test_the_record_says_whether_the_collection_is_the_one_its_commit_names(tmp_path, world, monkeypatch, clean):
    put(tmp_path, "src/a.rs", ADD)
    monkeypatch.setattr(run_record, "clean_tree", lambda repo: clean)
    for out, extra in (("out", ()), ("read", ("--reading-only",))):
        monkeypatch.setattr(census_mod, "reading_only", lambda folder: {"files": 0, "functions": 0, "read": 0, "rows": [],
                            "first refusal": {}, "with this one rule": {}, "files not read": []})
        assert command(world, monkeypatch, tmp_path, "--out", str(tmp_path / out), *extra) == 0
        r = json.loads((tmp_path / out / "run.json").read_text(encoding="utf-8"))
        assert r["collection commit"] == "c0ffee" and r["collection tree clean"] is clean


# ---------------------------------------------------------------- the reading alone

CASES = Path(rust_syntax.CASES)


@pytest.fixture
def trees(monkeypatch):
    """The grammar helper's answer for a source text that is one of the recorded cases; no helper is run."""
    known, asked = {}, []

    def parse(source, timeout=20.0):
        asked.append(source)
        if "BROKEN" in source:
            raise rust_syntax.NotParsed("expected an item " + "z" * 300, line=1)
        return json.loads(json.dumps(known[source]))

    monkeypatch.setattr(rust_syntax, "parse", parse)

    def case(name: str) -> str:
        text = (CASES / f"{name}.rs").read_text(encoding="utf-8")
        known[text] = rust_syntax.recorded(name)
        return text

    case.asked, case.known = asked, known
    return case


def test_reading_only_has_one_row_per_function_with_the_readers_own_words(tmp_path, trees):
    put(tmp_path, "basics.rs", trees("basics"))
    put(tmp_path, "refusals.rs", trees("refusals"))
    c = census_mod.reading_only(tmp_path)
    assert c["files"] == 2 and c["files not read"] == [] and c["functions"] == len(c["rows"]) > 5
    assert sum(c["first refusal"].values()) == c["functions"]
    assert c["read"] == c["first refusal"]["read"] > 0 and c["faults"] == []
    for row in c["rows"]:
        want = lift_rust.read(rust_syntax.recorded(Path(row["file"]).stem), row["fn"])
        assert (row["outcome"] == "read") == (want.dafny is not None), row["fn"]
        assert row["dafny"] == want.dafny and row["rewrites"] == list(want.rewrites)
        if want.dafny is None:
            assert (row["outcome"], row["detail"]) == want.refusal
            assert row["refusals"] == [list(r) for r in want.refusals]
    assert {r["fn"]: r["outcome"] for r in c["rows"]}["count_up"] == "read"
    assert all(set(r) == {"file", "fn", "outcome", "detail", "refusals", "rewrites", "dafny"} for r in c["rows"])


def test_reading_only_parses_each_file_once_and_only_a_file_with_functions(tmp_path, trees):
    put(tmp_path, "basics.rs", trees("basics"))
    put(tmp_path, "empty.rs", "// nothing here\n")
    census_mod.reading_only(tmp_path)
    assert len(trees.asked) == 1


def test_reading_only_counts_a_file_that_does_not_parse_by_its_functions(tmp_path, trees):
    put(tmp_path, "broken.rs", "pub fn a(x: i64) -> i64 { x }\npub fn b(x: i64) -> i64 { x }\n// BROKEN\n")
    c = census_mod.reading_only(tmp_path)
    assert c["first refusal"] == {"not-parsed": 2} and c["read"] == 0
    row = c["rows"][0]
    assert row["detail"] == ("expected an item " + "z" * 300)[:240]
    assert row["refusals"] == [["not-parsed", row["detail"]]] and row["rewrites"] == [] and row["dafny"] is None


def test_reading_only_counts_a_repeated_name_as_other(tmp_path, trees):
    text = trees("basics") + "\npub fn add(c: i64) -> i64 { c }\n"
    trees.known[text] = rust_syntax.recorded("basics")      # the added function is not in the tree, and is never read
    put(tmp_path, "basics.rs", text)
    c = census_mod.reading_only(tmp_path)
    again = [r for r in c["rows"] if r["fn"] == "add"]
    assert [r["outcome"] for r in again] == ["read", "other"]
    assert again[1]["detail"] == "an earlier function in the file has the same name" and again[1]["refusals"] == []


def test_reading_only_one_rule_table_credits_a_function_only_when_every_refusal_has_the_reason(tmp_path, trees, monkeypatch):
    put(tmp_path, "basics.rs", trees("basics"))
    names = [f["name"] for f in rust_read.functions(trees("basics"))]
    said = {names[0]: [("a", "x")], names[1]: [("a", "x"), ("a", "y")], names[2]: [("a", "x"), ("b", "y")],
            names[3]: [("b", "z")]}

    def fake(tree, fn):
        refusals = said.get(fn, [])
        return lift_rust.Reading(fn, None if refusals else "method m()", refusals[0] if refusals else None, refusals)

    monkeypatch.setattr(lift_rust, "read", fake)
    c = census_mod.reading_only(tmp_path)
    assert c["with this one rule"] == {"a": 2, "b": 1}
    assert c["functions with the reason anywhere"] == {"a": 3, "b": 2}
    assert c["details"]["a"] == {"x": 3, "y": 1} and c["details"]["b"] == {"y": 1, "z": 1}
    assert c["first refusal"]["a"] == 3 and c["first refusal"]["b"] == 1
    assert c["read"] == c["functions"] - 4


def test_reading_only_puts_equal_counts_in_the_order_of_their_names(tmp_path, trees, monkeypatch):
    put(tmp_path, "basics.rs", trees("basics"))
    names = [f["name"] for f in rust_read.functions(trees("basics"))]
    many = [("a", f"seen {i:02d}") for i in range(60)] + [(r, "x") for r in "zyxwv"]

    def fake(tree, fn):
        refusals = many if fn == names[0] else [("a", "seen 59")] if fn == names[1] else []
        return lift_rust.Reading(fn, None if refusals else "method m()", refusals[0] if refusals else None, refusals)

    monkeypatch.setattr(lift_rust, "read", fake)
    c = census_mod.reading_only(tmp_path)
    assert list(c["functions with the reason anywhere"]) == ["a", "v", "w", "x", "y", "z"]
    shown = list(c["details"]["a"])
    assert shown == ["seen 59"] + [f"seen {i:02d}" for i in range(census_mod.DETAILS - 1)]
    assert c["details not shown"] == {"a": 60 - census_mod.DETAILS}


def test_reading_only_lists_a_difference_with_the_self_checks_on_and_a_reader_fault_and_puts_the_switch_back(
        tmp_path, trees, monkeypatch):
    put(tmp_path, "basics.rs", trees("basics"))
    names = [f["name"] for f in rust_read.functions(trees("basics"))]
    odd, boom, fault = names[0], names[1], names[2]

    def fake(tree, fn):
        if fn == odd and lift_rust.SELF_CHECK:
            return lift_rust.Reading(fn, "method different()", None)
        if fn == boom and lift_rust.SELF_CHECK:
            raise AssertionError("the two typings differ")
        if fn == fault:
            return lift_rust.Reading(fn, None, ("reader-fault", "walk broke"), [("reader-fault", "walk broke")])
        return lift_rust.Reading(fn, "method m()", None)

    monkeypatch.setattr(lift_rust, "read", fake)
    c = census_mod.reading_only(tmp_path)
    faults = {f["fn"]: f["fault"] for f in c["faults"]}
    assert set(faults) == {odd, boom, fault}
    assert "differs with the self-checks on" in faults[odd]
    assert "AssertionError" in faults[boom] and "walk broke" in faults[fault]
    assert lift_rust.SELF_CHECK is False
    assert c["read"] == c["functions"] - 1 and by_fn(c)[odd]["outcome"] == "read"


def test_reading_only_reads_each_function_from_its_own_copy_of_the_tree(tmp_path, trees, monkeypatch):
    put(tmp_path, "basics.rs", trees("basics"))
    seen = []                                                   # kept, so that no id is used twice

    def fake(tree, fn):
        assert "spoiled" not in tree
        seen.append(tree)
        tree["spoiled"] = True
        return lift_rust.Reading(fn, "method m()", None)

    monkeypatch.setattr(lift_rust, "read", fake)
    c = census_mod.reading_only(tmp_path)
    assert len({id(t) for t in seen}) == len(seen) > c["functions"] and c["faults"] == []


def test_reading_only_table_adds_up_and_has_the_one_rule_table(tmp_path, trees):
    put(tmp_path, "basics.rs", trees("basics"))
    put(tmp_path, "refusals.rs", trees("refusals"))
    c = census_mod.reading_only(tmp_path)
    text = census_mod.reading_table(c)
    first = rows_of(sections(text)[1])
    assert first[-1] == ["all", str(c["functions"])] and first[0][0] == "read"
    assert sum(int(r[1]) for r in first[:-1]) == c["functions"]
    assert "would be read with this one rule" in sections(text)[2].splitlines()[0]
    assert text.isascii()


def test_the_command_with_reading_only_needs_the_helper_and_nothing_else_and_writes_reading_json(
        tmp_path, trees, monkeypatch, capsys):
    put(tmp_path, "src/basics.rs", trees("basics"))
    monkeypatch.setattr(rust_syntax, "available", lambda: True)
    monkeypatch.setattr(rust_sandbox, "available", lambda: False)
    monkeypatch.setattr(run_record, "commit_of", lambda folder: None)
    assert census_mod.main([str(tmp_path / "src"), "--out", str(tmp_path / "out"), "--reading-only"]) == 0
    out = tmp_path / "out"
    c = json.loads((out / "reading.json").read_text(encoding="utf-8"))
    r = json.loads((out / "run.json").read_text(encoding="utf-8"))
    assert c["functions"] == len(c["rows"]) and not (out / "census.json").exists()
    assert "reading.json" in r["sha256"] and r["exit"] == 0 and r["collection commit"] is None
    assert "reading-only" in " ".join(r["command"]) and "rustc" not in r
    assert census_mod.reading_table(c) in capsys.readouterr().out


# ---------------------------------------------------------------- the whole thing, on the machine

@needs_rust
@needs_dafny
@needs_helper
def test_a_small_folder_end_to_end(tmp_path):
    put(tmp_path, "src/small.rs",
        "pub fn count_up(n: u64) -> u64 {\n    let mut total = 0;\n    let mut i = 0;\n    while i < n {\n"
        "        total += i;\n        i += 1;\n    }\n    total\n}\n"
        "pub fn identity<T>(x: T) -> T { x }\n"
        "pub fn loud(n: i64) -> i64 {\n    println!(\"{}\", n);\n    n\n}\n"
        "pub fn first_char(s: &str) -> Option<char> { s.chars().next() }\n")
    c = census_mod.census(tmp_path / "src", tmp_path / "out")
    got = {fn: (r["outcome"], r["stage"]) for fn, r in by_fn(c).items()}
    assert got["count_up"] == ("agrees", None)
    assert got["identity"] == ("adapter: generics", "reader")
    assert got["loud"][0] == "macro"
    assert got["first_char"] == ("type not read", "signature")
    assert c["functions"] == 4 and sum(c["by outcome"].values()) == 4
