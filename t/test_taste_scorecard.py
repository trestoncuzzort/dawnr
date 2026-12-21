"""Controls for the scorecard and the measurement script: the share of shown findings that went unused, what a hold costs, and the runs that feed them.

Nothing here fetches a project, runs a build, calls CBMC or asks a model: fetching, counting, gating, triage and the model are passed in as fakes.
"""
import json
from pathlib import Path
import shlex
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import taste_measure as measure
import taste_scorecard as card

HERE = Path(__file__).resolve().parent
MANIFEST = HERE / "taste" / "measure.json"
FIXTURES = HERE / "native_fixtures"
REVISION = "0123456789abcdef0123456789abcdef01234567"


def row(id, set="pr", split="test", label="useful", decision="show", decided_by="none"):
    return {"id": id, "set": set, "split": split, "label": label, "decision": decision, "decided_by": decided_by}


def pool():
    """36 useful and 1 not useful pull request cards, and the 9 scan rows (not useful), all shown: 46 rows, 10 of them unused."""
    rows = [row(f"pr:{i}") for i in range(36)]
    rows.append(row("pr:bad", label="not_useful"))
    rows += [row(f"scan:{i}", set="scan", label="not_useful") for i in range(9)]
    return rows


def held(rows, ids, decided_by="rule"):
    out = []
    for item in rows:
        item = dict(item)
        if item["id"] in ids:
            item.update(decision="hold", decided_by=decided_by)
        out.append(item)
    return out


# ----- the scorecard -----

def test_showing_everything_leaves_ten_of_forty_six_unused():
    pooled = card.score(pool())["pooled_test"]
    assert pooled["show_all_unused_share"] == {"count": 10, "of": 46, "share": 10 / 46}
    assert pooled["unused_among_shown"] == {"count": 10, "of": 46, "share": 10 / 46}
    assert pooled["shown"] == 46 and pooled["held"] == 0 and pooled["unknown"] == 0


def test_holding_five_scan_rows_leaves_five_of_forty_one():
    pooled = card.score(held(pool(), {f"scan:{i}" for i in range(5)}))["pooled_test"]
    assert pooled["unused_among_shown"] == {"count": 5, "of": 41, "share": 5 / 41}
    assert pooled["show_all_unused_share"] == {"count": 10, "of": 46, "share": 10 / 46}
    assert pooled["rules_only_unused_share"] == {"count": 5, "of": 41, "share": 5 / 41}
    assert pooled["held"] == 5


def test_holding_two_useful_rows_costs_two_of_thirty_six():
    pooled = card.score(held(pool(), {"pr:0", "pr:1"}))["pooled_test"]
    assert pooled["useful_held"] == {"count": 2, "of": 36, "share": 2 / 36}


def test_unknown_counts_as_shown_and_is_counted_apart():
    rows = pool()
    rows[0]["decision"] = "unknown"
    rows[36]["decision"] = "unknown"
    pooled = card.score(rows)["pooled_test"]
    assert pooled["shown"] == 46 and pooled["unknown"] == 2 and pooled["held"] == 0
    assert pooled["unused_among_shown"]["count"] == 10


def test_a_weak_not_useful_row_is_never_unused():
    rows = pool() + [row("weak:1", label="weak_not_useful"), row("weak:2", label="weak_not_useful", decision="hold", decided_by="rule")]
    pooled = card.score(rows)["pooled_test"]
    assert pooled["weak_shown"] == 1 and pooled["weak_held"] == 1
    assert pooled["unused_among_shown"]["count"] == 10
    assert pooled["show_all_unused_share"]["count"] == 10
    assert pooled["show_all_unused_share"]["of"] == 48
    assert pooled["useful_held"]["of"] == 36


def test_rows_with_other_labels_are_ignored():
    rows = pool() + [row("x:1", label="excluded"), row("x:2", label="none", decision="hold", decided_by="rule"), row("x:3", label="mystery")]
    pooled = card.score(rows)["pooled_test"]
    assert pooled["shown"] == 46 and pooled["held"] == 0 and pooled["rows"] == 46


def test_the_rules_only_share_treats_a_model_hold_as_shown():
    rows = held(pool(), {f"scan:{i}" for i in range(5)}, decided_by="model")
    pooled = card.score(rows)["pooled_test"]
    assert pooled["unused_among_shown"] == {"count": 5, "of": 41, "share": 5 / 41}
    assert pooled["rules_only_unused_share"] == {"count": 10, "of": 46, "share": 10 / 46}


def test_a_hold_with_no_decider_is_not_a_rule_hold():
    rows = held(pool(), {"scan:0"}, decided_by="none")
    assert card.score(rows)["pooled_test"]["rules_only_unused_share"] == {"count": 10, "of": 46, "share": 10 / 46}


def test_the_pooled_test_set_leaves_out_fixtures_and_the_tuning_split():
    rows = pool() + [row(f"fix:{i}", set="fixture", decision="hold" if i == 0 else "show", decided_by="rule") for i in range(8)]
    rows += [row(f"old:{i}", split="train", label="not_useful") for i in range(3)]
    result = card.score(rows)
    assert result["pooled_test"]["rows"] == 46
    assert result["splits"]["test"]["fixture"]["rows"] == 8
    assert result["splits"]["test"]["fixture"]["useful_held"] == {"count": 1, "of": 8, "share": 1 / 8}
    assert result["splits"]["train"]["pr"]["rows"] == 3
    assert result["splits"]["test"]["pr"]["rows"] == 37
    assert result["splits"]["test"]["scan"]["rows"] == 9


def test_every_split_and_set_is_present_even_when_empty():
    result = card.score([])
    assert set(result["splits"]) == {"train", "test"}
    assert set(result["splits"]["train"]) == {"pr", "scan", "fixture"}
    empty = result["pooled_test"]
    assert empty["shown"] == 0 and empty["unused_among_shown"] == {"count": 0, "of": 0, "share": None}
    assert empty["useful_held"]["share"] is None and empty["show_all_unused_share"]["share"] is None
    assert empty["rules_only_unused_share"]["share"] is None


def test_a_row_the_scorecard_cannot_read_is_refused_with_its_id():
    with pytest.raises(ValueError, match="pr:1.*decision"):
        card.score([row("pr:1", decision="maybe")])
    with pytest.raises(ValueError, match="pr:2.*set"):
        card.score([row("pr:2", set="other")])
    with pytest.raises(ValueError, match="pr:3.*split"):
        card.score([row("pr:3", split="validation")])
    with pytest.raises(ValueError, match="pr:4.*decided_by"):
        card.score([row("pr:4", decided_by="oracle")])
    with pytest.raises(ValueError, match="missing"):
        card.score([{"id": "pr:5"}])


def model_rows(useful_held, not_useful_held):
    rows = [row(f"m:u{i}", decision="hold", decided_by="model") for i in range(useful_held)]
    rows += [row(f"m:n{i}", label="not_useful", decision="hold", decided_by="model") for i in range(not_useful_held)]
    return rows


def test_the_model_is_off_when_it_holds_more_useful_than_not_useful():
    assert card.model_default(model_rows(3, 1)) == "off"


def test_the_model_is_on_when_it_holds_more_not_useful_than_useful():
    assert card.model_default(model_rows(1, 2)) == "on"


def test_a_tie_and_an_empty_pool_leave_the_model_on():
    assert card.model_default(model_rows(1, 1)) == "on"
    assert card.model_default([]) == "on"


def test_only_test_rows_the_model_held_decide_the_default():
    rows = model_rows(0, 1) + [row("t:1", split="train", decision="hold", decided_by="model"), row("t:2", decision="hold", decided_by="rule"),
                               row("t:3", decision="show", decided_by="model"), row("t:4", label="weak_not_useful", decision="hold", decided_by="model")]
    assert card.model_default(rows) == "on"


# ----- the manifest -----

def manifest():
    return measure.load_manifest(MANIFEST)


def test_the_manifest_holds_the_three_scans_and_the_eight_fixtures():
    data = manifest()
    assert data["split"] == "2026-12-01"
    assert [item["scan"] for item in data["scans"]] == ["libuv", "json-c", "libcoap"]
    assert len(data["fixtures"]) == 8 and "px4-wrap-bin" not in {item["case"] for item in data["fixtures"]}
    libcoap = data["scans"][2]
    assert libcoap["defines"] == ["HAVE_CONFIG_H=1"] and libcoap["includes"] == ["build", "build/include", "include"]
    assert data["scans"][0]["prepare"] is None and data["scans"][1]["prepare"].startswith("cmake -S . -B build")


def test_each_fixture_names_the_revision_and_function_of_its_case():
    for item in manifest()["fixtures"]:
        case = json.loads((FIXTURES / item["case"] / "case.json").read_text(encoding="utf-8"))
        assert case["sources"]["original"]["revision"] == item["revision"], item["case"]
        assert case["repository"] == item["repository"], item["case"]
        assert item["function"] in [d["name"] for d in case["sources"]["original"]["definitions"]], item["case"]


def test_the_manifest_names_no_private_repository_and_has_no_em_dash():
    text = MANIFEST.read_text(encoding="utf-8")
    assert "\u2014" not in text and "lab" not in text.lower().replace("label", "")


def test_a_manifest_that_is_not_this_format_is_refused(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"format": "other", "split": "2026-12-01", "scans": [], "fixtures": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="format"):
        measure.load_manifest(path)
    good = json.loads(MANIFEST.read_text(encoding="utf-8"))
    good["scans"][0]["revision"] = "main"
    path.write_text(json.dumps(good), encoding="utf-8")
    with pytest.raises(ValueError, match="revision"):
        measure.load_manifest(path)
    good = json.loads(MANIFEST.read_text(encoding="utf-8"))
    good["fixtures"][0]["repository"] = "x/y; rm -rf"
    path.write_text(json.dumps(good), encoding="utf-8")
    with pytest.raises(ValueError, match="repository"):
        measure.load_manifest(path)


# ----- fetching and preparing -----

class FakeGit:
    """Answers the git commands of a fetch the way git would, in a folder, and records every command."""

    def __init__(self, revision=REVISION):
        self.revision, self.calls, self.at = revision, [], {}

    def __call__(self, argv, cwd=None, timeout=None):
        self.calls.append((list(argv), cwd))
        cwd = Path(cwd)
        done = subprocess.CompletedProcess(argv, 0, "", "")
        if argv[:2] == ["git", "init"]:
            (cwd / ".git").mkdir(exist_ok=True)
        elif argv[:3] == ["git", "remote", "get-url"]:
            done.returncode = 0 if (cwd / ".git" / "remote").exists() else 2
        elif argv[:3] == ["git", "remote", "add"]:
            (cwd / ".git" / "remote").write_text(argv[-1])
        elif argv[:2] == ["git", "checkout"]:
            self.at[cwd] = self.revision
        elif argv[:3] == ["git", "rev-parse", "HEAD"]:
            done.stdout = self.at.get(cwd, "") + "\n"
            done.returncode = 0 if cwd in self.at else 128
        return done

    def words(self):
        return [" ".join(argv) for argv, _ in self.calls]


def test_fetch_gets_one_revision_into_the_work_folder(tmp_path):
    git = FakeGit()
    tree = measure.fetch("libuv/libuv", REVISION, tmp_path / "work", git, repo_root=tmp_path / "repo")
    assert tree == tmp_path / "work" / "libuv__libuv@0123456789ab"
    words = git.words()
    assert words[0] == "git init"
    assert "git remote add origin https://github.com/libuv/libuv.git" in words
    assert f"git fetch --depth 1 origin {REVISION}" in words
    assert "git checkout --detach FETCH_HEAD" in words
    assert all(cwd == tree for _, cwd in git.calls)


def test_fetch_reuses_a_tree_that_is_already_at_the_revision(tmp_path):
    git = FakeGit()
    measure.fetch("libuv/libuv", REVISION, tmp_path / "work", git, repo_root=tmp_path / "repo")
    before = len(git.calls)
    measure.fetch("libuv/libuv", REVISION, tmp_path / "work", git, repo_root=tmp_path / "repo")
    assert [argv for argv, _ in git.calls[before:]] == [["git", "rev-parse", "HEAD"]]


def test_fetch_fails_loudly_when_the_checkout_is_at_another_revision(tmp_path):
    git = FakeGit(revision="f" * 40)
    with pytest.raises(measure.MeasureError, match="revision"):
        measure.fetch("libuv/libuv", REVISION, tmp_path / "work", git, repo_root=tmp_path / "repo")


def test_a_failed_command_names_the_command_and_what_it_said(tmp_path):
    def broken(argv, cwd=None, timeout=None):
        return subprocess.CompletedProcess(argv, 128, "", "fatal: could not read from remote")
    with pytest.raises(measure.MeasureError, match="git init.*could not read"):
        measure.fetch("libuv/libuv", REVISION, tmp_path / "work", broken, repo_root=tmp_path / "repo")


def test_the_work_folder_is_refused_inside_the_repository(tmp_path):
    repo = tmp_path / "repo"
    (repo / "t").mkdir(parents=True)
    with pytest.raises(measure.MeasureError, match="inside the repository"):
        measure.check_work(repo / "t" / "work", repo_root=repo)
    with pytest.raises(measure.MeasureError, match="inside the repository"):
        measure.check_work(repo, repo_root=repo)
    assert measure.check_work(tmp_path / "elsewhere", repo_root=repo) == (tmp_path / "elsewhere").resolve()


def test_the_real_repository_is_known_to_the_check():
    assert measure.REPO_ROOT == HERE.parent
    with pytest.raises(measure.MeasureError):
        measure.check_work(HERE / "taste-work")


def test_prepare_runs_the_words_once_with_no_shell(tmp_path):
    seen = []

    def runner(argv, cwd=None, timeout=None):
        seen.append((argv, cwd))
        return subprocess.CompletedProcess(argv, 0, "", "")
    tree = tmp_path / "tree"
    tree.mkdir()
    command = "cmake -S . -B build -DENABLE_DOCS=OFF; echo done"
    measure.prepare(tree, command, runner)
    measure.prepare(tree, command, runner)
    assert seen == [(shlex.split(command), tree)]
    assert isinstance(seen[0][0], list)
    measure.prepare(tree, "cmake -S . -B build", runner)
    assert len(seen) == 2
    measure.prepare(tree, None, runner)
    assert len(seen) == 2


def test_a_failed_prepare_leaves_no_mark_and_is_run_again(tmp_path):
    calls = []

    def runner(argv, cwd=None, timeout=None):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1 if len(calls) == 1 else 0, "", "no generator")
    tree = tmp_path / "tree"
    tree.mkdir()
    with pytest.raises(measure.MeasureError, match="no generator"):
        measure.prepare(tree, "cmake -S . -B build", runner)
    measure.prepare(tree, "cmake -S . -B build", runner)
    assert len(calls) == 2


# ----- the scans -----

def small_manifest():
    return {"format": measure.FORMAT, "split": "2026-12-01", "scans": [
        {"scan": "alpha", "repo": "o/alpha", "revision": REVISION, "date": "2026-12-11", "includes": ["include", "."], "defines": ["X=1"], "prepare": "cmake -S . -B build",
         "label": "not_useful"},
        {"scan": "beta", "repo": "o/beta", "revision": REVISION, "date": "2026-11-20", "includes": [], "defines": [], "prepare": None, "label": "not_useful"}],
        "fixtures": [{"case": name, "repository": "o/x", "revision": REVISION, "function": "f"} for name in ("a", "b", "c", "d")]}


def triage_report(rows, counts=None):
    counts = counts or {name: sum(1 for r in rows if r["decision"] == name) for name in ("show", "hold", "unknown")}
    return {"format": "dawnr-triage/1", "scans": [], "project": "p", "domain": {}, "model": {"used": False, "name": None, "asked": 0}, "rows": rows,
            "counts": counts, "limits": []}


def triage_row(function, decision="show", rule=None, taste=None, reason="no rule applied; shown"):
    return {"id": f"scan:o/x@012345678901:{function}", "function": function, "source": "a.c", "scan": {}, "count": {}, "gate": {}, "rule": rule, "taste": taste,
            "decision": decision, "reason": reason, "sources": []}


class Scans:
    """Fake fetch, prepare and triage that record what they were asked."""

    def __init__(self, rows=None):
        self.fetched, self.prepared, self.triaged, self.rows = [], [], [], rows

    def fetcher(self, repo, revision, work, runner, **_):
        self.fetched.append((repo, revision, Path(work)))
        return Path(work) / f"{repo.replace('/', '__')}@{revision[:12]}"

    def preparer(self, tree, command, runner):
        self.prepared.append((tree, command))

    def triager(self, scan, project, **options):
        self.triaged.append((Path(scan), Path(project), options))
        rows = self.rows if self.rows is not None else [triage_row("f1"), triage_row("f2", "hold", rule="R1", reason="held")]
        return triage_report(rows)


def scan_dirs(tmp_path, names=("alpha", "beta")):
    scans = tmp_path / "scans"
    for name in names:
        (scans / name / "out").mkdir(parents=True, exist_ok=True)
    domains = tmp_path / "domains"
    domains.mkdir(exist_ok=True)
    return scans, domains


def run_scans(tmp_path, fake, **options):
    scans, domains = scan_dirs(tmp_path)
    args = {"scans": scans, "work": tmp_path / "work", "domains": domains, "out": tmp_path / "out", "with_domain": False, "runner": None,
            "fetcher": fake.fetcher, "preparer": fake.preparer, "triager": fake.triager, "repo_root": tmp_path / "repo"}
    args.update(options)
    return measure.run_scans(small_manifest(), **args)


def test_scans_triage_each_project_with_no_domain_file_and_no_model(tmp_path):
    fake = Scans()
    done = run_scans(tmp_path, fake)
    assert [path for _, _, path in fake.fetched] == [(tmp_path / "work").resolve()] * 2
    assert [(r, v) for r, v, _ in fake.fetched] == [("o/alpha", REVISION), ("o/beta", REVISION)]
    assert [command for _, command in fake.prepared] == ["cmake -S . -B build", None]
    scan, project, options = fake.triaged[0]
    work = (tmp_path / "work").resolve()
    assert scan == tmp_path / "scans" / "alpha" / "out"
    assert project == work / "o__alpha@0123456789ab"
    assert options["domain_path"] is None and options["use_model"] is False and options["corpus"] is None
    assert options["includes"] == [str(project / "include"), str(project / ".")] and options["defines"] == ["X=1"]
    assert options["date"] == "2026-12-11" and fake.triaged[1][2]["date"] == "2026-11-20"
    assert options["out"] == tmp_path / "out" / "alpha-without"
    assert options["record"] == tmp_path / "out" / "alpha-calls.jsonl"
    assert (tmp_path / "out" / "alpha-without.json").is_file() and (tmp_path / "out" / "beta-without.json").is_file()
    saved = json.loads((tmp_path / "out" / "alpha-without.json").read_text(encoding="utf-8"))
    assert saved["format"] == "dawnr-triage/1" and len(saved["rows"]) == 2
    assert [item["scan"] for item in done] == ["alpha", "beta"] and done[0]["counts"] == {"show": 1, "hold": 1, "unknown": 0}


def test_scans_with_domain_files_pass_each_scans_own_file(tmp_path):
    fake = Scans()
    scans, domains = scan_dirs(tmp_path)
    for name in ("alpha", "beta"):
        (domains / f"{name}.json").write_text("{}", encoding="utf-8")
    measure.run_scans(small_manifest(), scans=scans, work=tmp_path / "work", domains=domains, out=tmp_path / "out", with_domain=True, runner=None,
                      fetcher=fake.fetcher, preparer=fake.preparer, triager=fake.triager, repo_root=tmp_path / "repo")
    assert [options["domain_path"] for _, _, options in fake.triaged] == [domains / "alpha.json", domains / "beta.json"]
    assert fake.triaged[0][2]["out"] == tmp_path / "out" / "alpha-with"
    assert (tmp_path / "out" / "alpha-with.json").is_file()


def test_scans_with_domain_refuse_a_missing_file_before_fetching_anything(tmp_path):
    fake = Scans()
    scans, domains = scan_dirs(tmp_path)
    (domains / "alpha.json").write_text("{}", encoding="utf-8")
    with pytest.raises(measure.MeasureError, match="beta.*domain file"):
        measure.run_scans(small_manifest(), scans=scans, work=tmp_path / "work", domains=domains, out=tmp_path / "out", with_domain=True, runner=None,
                          fetcher=fake.fetcher, preparer=fake.preparer, triager=fake.triager, repo_root=tmp_path / "repo")
    assert fake.fetched == [] and fake.triaged == []


def test_scans_refuse_a_missing_scan_folder_before_fetching_anything(tmp_path):
    fake = Scans()
    scans, domains = scan_dirs(tmp_path, names=("alpha",))
    with pytest.raises(measure.MeasureError, match="beta"):
        measure.run_scans(small_manifest(), scans=scans, work=tmp_path / "work", domains=domains, out=tmp_path / "out", with_domain=False, runner=None,
                          fetcher=fake.fetcher, preparer=fake.preparer, triager=fake.triager, repo_root=tmp_path / "repo")
    assert fake.fetched == []


def test_scans_refuse_a_work_folder_inside_the_repository(tmp_path):
    fake = Scans()
    with pytest.raises(measure.MeasureError, match="inside the repository"):
        run_scans(tmp_path, fake, work=tmp_path / "repo" / "t" / "work")
    assert fake.fetched == []


def test_scans_with_the_model_name_their_reports_and_pass_the_model_options(tmp_path):
    fake = Scans()
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("", encoding="utf-8")
    record = tmp_path / "calls.jsonl"
    run_scans(tmp_path, fake, use_model=True, student="localhost:8000", student_name="qwen", corpus=corpus, record=record)
    options = fake.triaged[0][2]
    assert options["use_model"] is True and options["student"] == "localhost:8000" and options["student_name"] == "qwen"
    assert options["corpus"] == corpus and options["record"] == record
    assert (tmp_path / "out" / "alpha-without-model.json").is_file()
    assert not (tmp_path / "out" / "alpha-without.json").exists()


def test_scans_with_the_model_need_a_corpus_and_a_student(tmp_path):
    fake = Scans()
    with pytest.raises(measure.MeasureError, match="corpus"):
        run_scans(tmp_path, fake, use_model=True, student="localhost:8000", corpus=tmp_path / "missing.jsonl")
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("", encoding="utf-8")
    with pytest.raises(measure.MeasureError, match="student"):
        run_scans(tmp_path, fake, use_model=True, corpus=corpus)
    assert fake.fetched == []


def test_a_replay_answers_from_the_record_only_and_a_row_it_cannot_answer_is_an_error(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("", encoding="utf-8")
    seen = {}

    def triager(scan, project, **options):
        seen.update(options)
        with pytest.raises(LookupError, match="replay"):
            options["decode_factory"]()([[{"role": "user", "content": "x"}]], 0.0, 0, None, 10)
        return triage_report([triage_row("f1", "unknown", reason="triage stopped on this row after the gate (LookupError: replay), so no decision was made")])

    fake = Scans()
    fake.triager = triager
    with pytest.raises(measure.MeasureError, match="no recorded answer"):
        run_scans(tmp_path, fake, use_model=True, replay=True, student_name="qwen", corpus=corpus, record=tmp_path / "calls.jsonl")
    assert seen["student"] is None


def test_a_row_that_failed_is_reported_in_the_summary(tmp_path):
    fake = Scans(rows=[triage_row("f1", "unknown", reason="triage failed on this row before the gate finished (ValueError: x), so no decision was made")])
    done = run_scans(tmp_path, fake)
    assert done[0]["failed"] == 1


# ----- the fixtures -----

def fixture_case(tmp_path, harness, inputs, function="f", revision=REVISION):
    """A fixture folder under tmp_path: the real libuv case with its harness and inputs swapped for a small one."""
    root = tmp_path / "fixtures" / "toy"
    root.mkdir(parents=True)
    case = json.loads((FIXTURES / "libuv-utf8-decode1" / "case.json").read_text(encoding="utf-8"))
    case.update(id="toy", repository="o/toy", path="src/toy.c", harness=harness, inputs=[{"name": n, "type": t} for n, t in inputs],
                assumptions=harness.count("__CPROVER_assume("))
    case["sources"]["original"]["revision"] = revision
    case["sources"]["original"]["definitions"] = [{"name": function, "line": 1, "end_line": 3, "starts_with": f"int {function}("}]
    del case["sources"]["fixed"]
    (root / "case.json").write_text(json.dumps(case), encoding="utf-8")
    return tmp_path / "fixtures"


def toy_manifest(function="f"):
    return {"format": measure.FORMAT, "split": "2026-12-01", "scans": [],
            "fixtures": [{"case": "toy", "repository": "o/toy", "revision": REVISION, "function": function}]}


def counted(parameters):
    return {"function": "f", "public": True, "static": False, "definition": "src/toy.c:1", "parameters": parameters, "limits": ["counted by text"]}


def parameter(position, belief=None, sites=()):
    return {"position": position, "sites": list(sites), "counts": {}, "belief": belief, "deviant": [], "senders": [], "note": ""}


def at_most(parameter_name, value):
    return {"op": "<=", "value": value, "parameter": parameter_name}


def run_fixtures(tmp_path, harness, count, gate_outcome="survives", inputs=(("len", "unsigned int"), ("b0", "unsigned char")), function="f"):
    directory = fixture_case(tmp_path, harness, inputs, function)
    fetched, gated, counted_with = [], [], []

    def fetcher(repo, revision, work, runner, **_):
        fetched.append((repo, revision))
        tree = Path(work) / "tree"
        (tree / "src").mkdir(parents=True, exist_ok=True)
        (tree / "include").mkdir(parents=True, exist_ok=True)
        return tree

    def counter(project, name, **options):
        counted_with.append((Path(project), name, options))
        if isinstance(count, Exception):
            raise count
        return count

    def gater(case_dir, name, assumptions, out, **options):
        gated.append((Path(case_dir), name, assumptions, Path(out), options))
        return {"outcome": gate_outcome, "assumptions": assumptions, "case": str(case_dir), "receipt": None, "vacuous_control": None, "sample": None,
                "note": f"gate said {gate_outcome}"}

    rows = measure.run_fixtures(toy_manifest(function), fixtures=directory, work=tmp_path / "work", out=tmp_path / "out", runner=None, fetcher=fetcher,
                                counter=counter, gater=gater, repo_root=tmp_path / "repo")
    return rows, gated, counted_with, fetched


HARNESS = "    __CPROVER_assume(len <= 8);\n    int r = f(len, b0);\n"


def test_a_belief_on_a_plain_input_is_assumed_and_the_fixture_checked_again(tmp_path):
    count = counted({"n": parameter(0, [at_most("n", 5)], sites=[{"file": "src/a.c", "line": 9, "caller": "g"}]), "x": parameter(1)})
    rows, gated, counted_with, fetched = run_fixtures(tmp_path, HARNESS, count, "held_by_domain")
    assert rows[0]["outcome"] == "lost" and rows[0]["case"] == "toy" and rows[0]["function"] == "f"
    assert rows[0]["mapped"] == [{"line": "len <= 5", "parameter": "n", "input": "len", "source": "src/a.c:9"}]
    assert rows[0]["beliefs"] == {"n": [at_most("n", 5)]}
    assert "gate said held_by_domain" in rows[0]["note"]
    case_dir, name, assumptions, out, options = gated[0]
    assert name == "f" and case_dir == tmp_path / "fixtures" / "toy" and out == tmp_path / "out" / "toy"
    assert [item["line"] for item in assumptions] == ["len <= 5"] and assumptions[0]["kind"] == "callers"
    assert options["redraft"] is None
    tree, counted_name, count_options = counted_with[0]
    assert counted_name == "f" and count_options["defines"] == []
    assert count_options["includes"] == [str(tree / "src"), str(tree / "include")]
    assert count_options["machine"] == "LP64" and "domain" in count_options
    assert fetched == [("o/toy", REVISION)]
    saved = json.loads((tmp_path / "out" / "fixtures.json").read_text(encoding="utf-8"))
    assert saved == rows


def test_the_parameter_name_is_replaced_as_a_whole_word_only(tmp_path):
    count = counted({"n": parameter(0, [{"op": "real", "value": "n < n_max && (n & 1) == 0 && x.n == 0", "parameter": "n"}], sites=[])})
    rows, gated, *_ = run_fixtures(tmp_path, HARNESS, count)
    assert [item["line"] for item in gated[0][2]] == ["len < n_max && (len & 1) == 0 && x.n == 0"]


def test_several_beliefs_on_one_parameter_are_one_assumption_joined_with_or(tmp_path):
    count = counted({"n": parameter(0, [at_most("n", 5), {"op": ">=", "value": 9, "parameter": "n"}])})
    rows, gated, *_ = run_fixtures(tmp_path, HARNESS, count, "survives")
    assert [item["line"] for item in gated[0][2]] == ["(len <= 5) || (len >= 9)"]
    assert rows[0]["outcome"] == "kept"


def test_two_parameters_give_two_lines_in_one_gate_call(tmp_path):
    count = counted({"n": parameter(0, [at_most("n", 5)]), "c": parameter(1, [{"op": "!=", "value": 0, "parameter": "c"}])})
    rows, gated, *_ = run_fixtures(tmp_path, HARNESS, count)
    assert len(gated) == 1 and [item["line"] for item in gated[0][2]] == ["len <= 5", "b0 != 0"]


def test_no_belief_means_not_exercised_and_no_gate_run(tmp_path):
    rows, gated, *_ = run_fixtures(tmp_path, HARNESS, counted({"n": parameter(0, None), "c": parameter(1, None)}))
    assert rows[0]["outcome"] == "not_exercised" and gated == [] and rows[0]["mapped"] == []
    assert "no belief" in rows[0]["note"]


def test_a_belief_on_an_argument_that_is_not_a_plain_input_is_not_mapped(tmp_path):
    for harness in ("    int r = f(len + 1, b0);\n", "    int r = f((int)len, b0);\n", "    int r = f(&len, b0);\n", "    int r = f(other, b0);\n", "    int r = 5;\n"):
        rows, gated, *_ = run_fixtures(tmp_path / str(abs(hash(harness))), harness, counted({"n": parameter(0, [at_most("n", 5)])}))
        assert rows[0]["outcome"] == "not_exercised" and gated == [], harness
        assert rows[0]["beliefs"] == {"n": [at_most("n", 5)]} and rows[0]["mapped"] == []


def test_any_other_gate_outcome_is_reported_by_its_name(tmp_path):
    for outcome in ("vacuous_domain", "unknown_at_bound", "no_assumption", "gate_error"):
        rows, *_ = run_fixtures(tmp_path / outcome, HARNESS, counted({"n": parameter(0, [at_most("n", 5)])}), outcome)
        assert rows[0]["outcome"] == outcome


def test_a_count_that_fails_is_a_row_and_the_others_go_on(tmp_path):
    rows, gated, *_ = run_fixtures(tmp_path, HARNESS, OSError("gcc is missing"))
    assert rows[0]["outcome"] == "count_error" and "gcc is missing" in rows[0]["note"] and gated == []


def test_a_fixture_that_disagrees_with_its_manifest_entry_is_refused(tmp_path):
    directory = fixture_case(tmp_path, HARNESS, (("len", "unsigned int"),), revision="e" * 40)
    with pytest.raises(measure.MeasureError, match="revision"):
        measure.run_fixtures(toy_manifest(), fixtures=directory, work=tmp_path / "work", out=tmp_path / "out", runner=None, fetcher=None, counter=None,
                             gater=None, repo_root=tmp_path / "repo")
    directory = fixture_case(tmp_path / "again", HARNESS, (("len", "unsigned int"),))
    with pytest.raises(measure.MeasureError, match="no_such"):
        measure.run_fixtures(toy_manifest("no_such"), fixtures=directory, work=tmp_path / "work", out=tmp_path / "out", runner=None, fetcher=None,
                             counter=None, gater=None, repo_root=tmp_path / "repo")


# ----- the cards -----

def corpus_row(id, created, label, title="", where="", input="", sender="program", wrong="", twin_of=None, project="o/p"):
    return {"format": "dawnr-taste-corpus/1", "id": id, "url": "https://example.test/" + id, "project": project, "created": created, "closed": created,
            "label": label, "basis": "merged", "twin_of": twin_of, "card": {"title": title, "where": where, "input": input, "sender": sender, "wrong": wrong},
            "card_model": "m"}


CORPUS = [
    corpus_row("pr:a", "2026-10-01", "useful", title="buffer read past the end", where="parse in a.c", input="length zero"),
    corpus_row("pr:b", "2026-10-05", "not_useful", title="speculative check", where="check in b.c", input="null", sender="program"),
    corpus_row("pr:c", "2026-10-13", "weak_not_useful", title="closed in a sweep", where="px4 thing"),
    corpus_row("pr:d", "2026-11-30", "useful", title="fix length in parse", where="parse in a.c", input="length zero"),
    corpus_row("pr:e", "2026-12-01", "useful", title="length zero in parse", where="parse in a.c", input="length zero"),
    corpus_row("pr:f", "2026-12-03", "not_useful", title="another parse", where="parse in a.c", input="length zero", twin_of="pr:e"),
    corpus_row("pr:g", "2026-12-04", "excluded", title="withdrawn", where="parse"),
    corpus_row("pr:h", "2026-12-05", "none", title="open", where="parse"),
]


class Model:
    def __init__(self, reply):
        self.reply, self.asked = reply, []

    def decode(self, batches, temperature, seed, stop, max_new):
        self.asked.append(batches[0])
        return [[self.reply if isinstance(self.reply, str) else self.reply(batches[0])]]


SHOW = json.dumps({"C1": "person", "C2": "yes", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", "reason": "a person sends it"})
HOLD = json.dumps({"C1": "program", "C2": "no", "C3": "yes", "C4": "no", "C5": "no", "C6": "no", "reason": "no real sender"})


def run_cards(tmp_path, split, model, private=None, replay=False):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("".join(json.dumps(item) + "\n" for item in CORPUS), encoding="utf-8")
    return measure.run_cards(corpus=corpus, split_name=split, split_date="2026-12-01", private=private, record=tmp_path / "calls.jsonl", out=tmp_path / "cards.jsonl",
                             student=None if replay else "localhost:1", student_name="qwen", replay=replay, decode_factory=lambda: model.decode)


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def test_the_test_split_judges_labelled_cards_dated_on_or_after_the_split(tmp_path):
    model = Model(SHOW)
    rows = run_cards(tmp_path, "test", model)
    assert [r["id"] for r in rows] == ["pr:e", "pr:f"]
    assert read_jsonl(tmp_path / "cards.jsonl") == rows
    first = rows[0]
    assert first["set"] == "pr" and first["split"] == "test" and first["label"] == "useful" and first["decided_by"] == "model"
    assert first["decision"] == "show" and first["taste"]["decision"] == "show" and first["taste"]["model"] == "qwen"
    assert rows[1]["label"] == "not_useful"


def test_the_train_split_judges_the_cards_before_the_split_including_weak_ones(tmp_path):
    rows = run_cards(tmp_path, "train", Model(HOLD))
    assert [r["id"] for r in rows] == ["pr:a", "pr:b", "pr:c", "pr:d"]
    assert {r["label"] for r in rows} == {"useful", "not_useful", "weak_not_useful"}
    assert all(r["decision"] == "hold" and r["split"] == "train" for r in rows)


def test_each_card_carries_its_own_fields_and_the_private_text(tmp_path):
    private = tmp_path / "bodies.jsonl"
    private.write_text(json.dumps({"id": "pr:e", "text": "the first body of the pull request"}) + "\n", encoding="utf-8")
    model = Model(SHOW)
    run_cards(tmp_path, "test", model, private=private)
    prompt_e, prompt_f = (m[1]["content"] for m in model.asked[:2])
    assert "project: o/p" in prompt_e and "title: length zero in parse" in prompt_e
    assert "evidence: a pull request; no proof result is attached" in prompt_e
    assert "Pull request text:\nthe first body of the pull request" in prompt_e
    assert "Pull request text:" not in prompt_f
    assert "callers: \n" in prompt_e and "gate: \n" in prompt_e


def test_the_nearest_examples_come_from_before_the_card_and_never_its_twin(tmp_path):
    model = Model(SHOW)
    run_cards(tmp_path, "test", model)
    prompt_e = model.asked[0][1]["content"]
    prompt_f = model.asked[1][1]["content"]
    assert "fix length in parse" in prompt_e and "buffer read past the end" in prompt_e
    assert "length zero in parse" not in prompt_f.split("Finding:")[0]
    assert "withdrawn" not in prompt_e


def test_a_second_run_asks_the_model_nothing_the_record_holds(tmp_path):
    first = Model(SHOW)
    run_cards(tmp_path, "test", first)
    second = Model("not json at all")
    rows = run_cards(tmp_path, "test", second)
    assert second.asked == [] and [r["decision"] for r in rows] == ["show", "show"]


def test_a_replay_with_no_record_is_refused_not_answered(tmp_path):
    with pytest.raises(LookupError, match="no recorded reply"):
        run_cards(tmp_path, "test", Model(SHOW), replay=True)


def test_an_unknown_split_and_a_missing_private_file_are_refused(tmp_path):
    with pytest.raises(measure.MeasureError, match="split"):
        run_cards(tmp_path, "validation", Model(SHOW))
    with pytest.raises(measure.MeasureError, match="private"):
        run_cards(tmp_path, "test", Model(SHOW), private=tmp_path / "missing.jsonl")


# ----- the score -----

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def write_lines(path, rows):
    path.write_text("".join(json.dumps(item) + "\n" for item in rows), encoding="utf-8")
    return path


def card_row(id, split="test", label="useful", decision="show"):
    return {"id": id, "set": "pr", "split": split, "label": label, "decision": decision, "decided_by": "model", "taste": {"decision": decision}}


def fixture_rows(lost=0):
    names = ["a", "b", "c", "d"]
    return [{"case": n, "function": "f", "beliefs": {}, "mapped": [], "outcome": "lost" if i < lost else ("kept" if i == 3 else "not_exercised"), "note": ""}
            for i, n in enumerate(names)]


def test_score_joins_cards_scans_and_fixtures_into_the_scorecard(tmp_path):
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards_path = write_lines(tmp_path / "cards-test.jsonl", [card_row("pr:1"), card_row("pr:2", decision="unknown"), card_row("pr:3", label="not_useful", decision="hold")])
    train_path = write_lines(tmp_path / "cards-train.jsonl", [card_row("pr:0", split="train", label="weak_not_useful")])
    without = [write(tmp_path / "s" / "alpha-without.json", triage_report([triage_row("a1"), triage_row("a2", "hold", rule="R1"), triage_row("a3", "unknown", taste={"decision": "unknown"})])),
               write(tmp_path / "s" / "beta-without.json", triage_report([triage_row("b1", "show")]))]
    with_domain = [write(tmp_path / "s" / "alpha-with.json", triage_report([triage_row("a1", "hold", rule="R2"), triage_row("a2", "hold", rule="R1"), triage_row("a3", "hold", taste={"decision": "hold"})])),
                   write(tmp_path / "s" / "beta-with.json", triage_report([triage_row("b1", "hold", rule="R1")]))]
    fixtures_path = write(tmp_path / "fixtures.json", fixture_rows(lost=1))
    out = tmp_path / "scorecard.json"
    result = measure.run_score(cards=[cards_path, train_path], scans_without=without, scans_with=with_domain, fixtures=fixtures_path, manifest=manifest_path, out=out)
    assert json.loads(out.read_text(encoding="utf-8")) == result
    plain = result["without_domain"]
    assert "no domain file" in plain["label"]
    scans = plain["score"]["splits"]["test"]["scan"]
    assert scans["rows"] == 3 and scans["held"] == 1 and scans["unknown"] == 1
    assert plain["score"]["splits"]["train"]["scan"]["rows"] == 1
    assert plain["score"]["pooled_test"]["rows"] == 6
    assert "after the outcomes were known" in result["with_domain"]["label"]
    assert result["with_domain"]["score"]["splits"]["test"]["scan"]["held"] == 3
    assert result["with_domain"]["score"]["splits"]["test"]["scan"]["rules_only_unused_share"] == {"count": 1, "of": 1, "share": 1.0}
    fixtures = plain["score"]["splits"]["test"]["fixture"]
    assert fixtures["rows"] == 4 and fixtures["useful_held"] == {"count": 1, "of": 4, "share": 0.25}
    assert result["fixture_outcomes"] == fixture_rows(lost=1)
    assert result["fixtures"] == {"lost": 1, "kept": 1, "not_exercised": 2, "other": {}}
    assert result["unknown_test_pr_cards"] == {"count": 1, "of": 3, "share": 1 / 3}
    assert result["model_default"] == "on"
    assert result["format"] == "dawnr-taste-scorecard/1" and result["split"] == "2026-12-01"
    assert any("thin" in note for note in result["notes"]) and any("not a clean held-out" in note for note in result["notes"])


def test_score_decided_by_follows_the_rule_then_the_taste_check(tmp_path):
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards_path = write_lines(tmp_path / "cards.jsonl", [card_row("pr:1")])
    reports = [write(tmp_path / "alpha-without-model.json", triage_report([
        triage_row("by_rule", "hold", rule="R3", taste=None), triage_row("by_model", "hold", rule=None, taste={"decision": "hold"}),
        triage_row("by_neither", "show")])),
        write(tmp_path / "beta-without-model.json", triage_report([]))]
    result = measure.run_score(cards=[cards_path], scans_without=reports, scans_with=[], fixtures=write(tmp_path / "f.json", fixture_rows()), manifest=manifest_path,
                               out=tmp_path / "out.json")
    scan = result["without_domain"]["score"]["splits"]["test"]["scan"]
    assert scan["held"] == 2 and scan["rows"] == 3
    # the model held one not useful scan row and no useful ones
    assert result["model_default"] == "on"
    assert result["with_domain"] is None
    assert scan["rules_only_unused_share"] == {"count": 2, "of": 2, "share": 1.0}


def test_score_turns_the_model_off_when_it_holds_useful_cards(tmp_path):
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards_path = write_lines(tmp_path / "cards.jsonl", [card_row("pr:1", decision="hold"), card_row("pr:2", decision="hold"), card_row("pr:3", label="not_useful", decision="hold")])
    reports = [write(tmp_path / "alpha-without.json", triage_report([])), write(tmp_path / "beta-without.json", triage_report([]))]
    result = measure.run_score(cards=[cards_path], scans_without=reports, scans_with=[], fixtures=write(tmp_path / "f.json", fixture_rows()), manifest=manifest_path,
                               out=tmp_path / "out.json")
    assert result["model_default"] == "off"


def test_score_refuses_a_report_whose_name_is_not_a_scan_of_the_manifest(tmp_path):
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards_path = write_lines(tmp_path / "cards.jsonl", [card_row("pr:1")])
    stray = write(tmp_path / "gamma-without.json", triage_report([]))
    with pytest.raises(measure.MeasureError, match="gamma"):
        measure.run_score(cards=[cards_path], scans_without=[stray], scans_with=[], fixtures=write(tmp_path / "f.json", fixture_rows()), manifest=manifest_path,
                          out=tmp_path / "out.json")
    odd = write(tmp_path / "alpha.json", triage_report([]))
    with pytest.raises(measure.MeasureError, match="alpha.json"):
        measure.run_score(cards=[cards_path], scans_without=[odd], scans_with=[], fixtures=write(tmp_path / "f.json", fixture_rows()), manifest=manifest_path,
                          out=tmp_path / "out.json")


def test_score_refuses_a_scan_missing_from_the_reports(tmp_path):
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards_path = write_lines(tmp_path / "cards.jsonl", [card_row("pr:1")])
    only = write(tmp_path / "alpha-without.json", triage_report([]))
    with pytest.raises(measure.MeasureError, match="beta"):
        measure.run_score(cards=[cards_path], scans_without=[only], scans_with=[], fixtures=write(tmp_path / "f.json", fixture_rows()), manifest=manifest_path,
                          out=tmp_path / "out.json")


# ----- the command line -----

def test_the_command_line_names_its_four_subcommands_and_has_no_em_dash(capsys):
    with pytest.raises(SystemExit) as stop:
        measure.main(["--help"])
    assert stop.value.code == 0
    text = capsys.readouterr().out
    for name in ("scans", "fixtures", "cards", "score"):
        assert name in text
    assert "\u2014" not in text


def test_scans_need_one_of_with_domain_and_without_domain(capsys):
    with pytest.raises(SystemExit) as stop:
        measure.main(["scans", "--scans", "x", "--out", "y"])
    assert stop.value.code == 2
    assert "--with-domain" in capsys.readouterr().err
    with pytest.raises(SystemExit):
        measure.main(["scans", "--with-domain", "--without-domain", "--scans", "x", "--out", "y"])


def test_the_command_line_reports_a_refusal_on_stderr_and_exits_two(tmp_path, capsys):
    code = measure.main(["scans", "--without-domain", "--scans", str(tmp_path / "none"), "--out", str(tmp_path / "out"), "--work", str(HERE / "inside")])
    assert code == 2
    assert "taste_measure:" in capsys.readouterr().err


def test_the_defaults_are_the_ones_the_rulings_name():
    assert measure.DEFAULT_WORK == Path("/root/taste-work")
    assert measure.DEFAULT_DOMAINS == HERE / "taste" / "domains"
    assert measure.DEFAULT_CORPUS == HERE / "taste" / "corpus.jsonl"
    assert measure.DEFAULT_MANIFEST == MANIFEST


def test_the_new_files_have_no_em_dash_and_the_modules_use_only_the_standard_library():
    import ast
    local = {path.stem for path in HERE.glob("*.py")}
    for name in ("taste_scorecard.py", "taste_measure.py", "test_taste_scorecard.py"):
        text = (HERE / name).read_text(encoding="utf-8")
        assert "\u2014" not in text, name
        for node in ast.walk(ast.parse(text)):
            modules = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module] if isinstance(node, ast.ImportFrom) and node.module else []
            for module in modules:
                top = module.split(".")[0]
                assert top in sys.stdlib_module_names or top in local or top == "pytest", f"{name} imports {module}"


# ----- fix round 1: failed rows, mismatched inputs, the fixtures tally, the private count, the fixtures file kept row by row -----

def score_with(tmp_path, *, cards=None, without=None, with_domain=(), fixtures=None):
    """run_score on files made from the arguments, with defaults that are all well formed."""
    manifest_path = write(tmp_path / "manifest.json", small_manifest())
    cards = cards or [write_lines(tmp_path / "cards.jsonl", [card_row("pr:1")])]
    if without is None:
        without = [write(tmp_path / "alpha-without.json", triage_report([triage_row("a1")])), write(tmp_path / "beta-without.json", triage_report([triage_row("b1")]))]
    fixtures = fixtures or write(tmp_path / "fixtures.json", fixture_rows())
    return measure.run_score(cards=cards, scans_without=without, scans_with=list(with_domain), fixtures=fixtures, manifest=manifest_path, out=tmp_path / "out.json")


FAILED_REASONS = ("triage failed on this row before the gate finished (OSError: x), so no decision was made",
                  "triage stopped on this row after the gate (LookupError: replay), so no decision was made")


def test_score_refuses_a_row_that_failed_and_names_the_row_and_the_file(tmp_path):
    for number, reason in enumerate(FAILED_REASONS):
        folder = tmp_path / str(number)
        bad = write(folder / "alpha-without.json", triage_report([triage_row("ok"), triage_row("boom", "unknown", reason=reason)]))
        good = write(folder / "beta-without.json", triage_report([triage_row("b1")]))
        with pytest.raises(measure.MeasureError, match=r"alpha-without\.json.*scan:o/x@012345678901:boom"):
            score_with(folder, without=[bad, good])
        assert not (folder / "out.json").exists()


def test_score_refuses_a_failed_row_in_a_report_with_domain_files_too(tmp_path):
    bad = write(tmp_path / "alpha-with.json", triage_report([triage_row("boom", "unknown", reason=FAILED_REASONS[0])]))
    good = write(tmp_path / "beta-with.json", triage_report([triage_row("b1")]))
    with pytest.raises(measure.MeasureError, match=r"alpha-with\.json.*boom"):
        score_with(tmp_path, with_domain=[bad, good])


def test_scans_exit_non_zero_when_a_row_failed_and_zero_when_none_did(tmp_path, monkeypatch, capsys):
    def summary(failed):
        return lambda *_a, **_k: [{"scan": "alpha", "variant": "without", "model": True, "report": "r.json", "counts": {"show": 0, "unknown": 1, "hold": 0}, "failed": failed}]
    argv = ["scans", "--without-domain", "--scans", str(tmp_path), "--out", str(tmp_path / "out"), "--work", str(tmp_path / "work")]
    monkeypatch.setattr(measure, "run_scans", summary(1))
    assert measure.main(argv) != 0
    seen = capsys.readouterr()
    assert "1 failed" in seen.out and "alpha" in seen.err
    monkeypatch.setattr(measure, "run_scans", summary(0))
    assert measure.main(argv) == 0


def test_score_refuses_a_card_id_that_appears_twice_across_the_files(tmp_path):
    first = write_lines(tmp_path / "cards-test.jsonl", [card_row("pr:1"), card_row("pr:2")])
    second = write_lines(tmp_path / "cards-again.jsonl", [card_row("pr:2"), card_row("pr:3")])
    with pytest.raises(measure.MeasureError, match=r"pr:2.*cards-test\.jsonl.*cards-again\.jsonl"):
        score_with(tmp_path, cards=[first, second])
    twice = write_lines(tmp_path / "cards-twice.jsonl", [card_row("pr:9"), card_row("pr:9")])
    with pytest.raises(measure.MeasureError, match="pr:9"):
        score_with(tmp_path, cards=[twice])


def test_score_refuses_fixtures_that_are_not_the_manifests_fixtures(tmp_path):
    short = write(tmp_path / "short.json", fixture_rows()[:3])
    with pytest.raises(measure.MeasureError, match=r"missing.*\bd\b"):
        score_with(tmp_path, fixtures=short)
    extra = write(tmp_path / "extra.json", fixture_rows() + [{**fixture_rows()[0], "case": "zzz"}])
    with pytest.raises(measure.MeasureError, match=r"zzz.*not in the manifest"):
        score_with(tmp_path, fixtures=extra)
    twice = write(tmp_path / "twice.json", fixture_rows() + [fixture_rows()[0]])
    with pytest.raises(measure.MeasureError, match="more than once"):
        score_with(tmp_path, fixtures=twice)


def test_score_refuses_a_mix_of_model_and_no_model_reports_in_one_list(tmp_path):
    mixed = [write(tmp_path / "alpha-without-model.json", triage_report([triage_row("a1")])), write(tmp_path / "beta-without.json", triage_report([triage_row("b1")]))]
    with pytest.raises(measure.MeasureError, match=r"model.*alpha-without-model\.json.*beta-without\.json"):
        score_with(tmp_path, without=mixed)
    mixed_with = [write(tmp_path / "alpha-with.json", triage_report([])), write(tmp_path / "beta-with-model.json", triage_report([]))]
    with pytest.raises(measure.MeasureError, match="model"):
        score_with(tmp_path, with_domain=mixed_with)


def test_score_accepts_a_model_list_and_a_no_model_list_side_by_side(tmp_path):
    with_model = [write(tmp_path / "alpha-with-model.json", triage_report([triage_row("a1")])), write(tmp_path / "beta-with-model.json", triage_report([triage_row("b1")]))]
    result = score_with(tmp_path, with_domain=with_model)
    assert result["with_domain"] is not None


def test_the_fixtures_tally_counts_lost_kept_not_exercised_and_the_rest_by_name(tmp_path):
    names = ["a", "b", "c", "d"]
    rows = [{**fixture_rows()[i], "case": name, "outcome": outcome} for i, (name, outcome) in enumerate(zip(names, ["lost", "kept", "gate_error", "gate_error"]))]
    result = score_with(tmp_path, fixtures=write(tmp_path / "f.json", rows))
    assert result["fixtures"] == {"lost": 1, "kept": 1, "not_exercised": 0, "other": {"gate_error": 2}}
    assert result["fixture_outcomes"] == rows


def test_the_cards_count_the_ids_the_private_file_lacks_and_say_so_on_stderr(tmp_path, capsys):
    private = tmp_path / "bodies.jsonl"
    private.write_text(json.dumps({"id": "pr:e", "text": "a body"}) + "\n", encoding="utf-8")
    rows = run_cards(tmp_path, "test", Model(SHOW), private=private)
    assert [r["private_text"] for r in rows] == [True, False]
    assert read_jsonl(tmp_path / "cards.jsonl")[1]["private_text"] is False
    err = capsys.readouterr().err
    assert "1 of 2" in err and "pr:f" in err
    # a run with no private file lacks every id
    (tmp_path / "again").mkdir()
    run_cards(tmp_path / "again", "test", Model(SHOW))
    assert "2 of 2" in capsys.readouterr().err


def test_the_cards_say_nothing_about_the_private_file_when_none_is_missing(tmp_path, capsys):
    private = tmp_path / "bodies.jsonl"
    private.write_text("".join(json.dumps({"id": i, "text": "a body"}) + "\n" for i in ("pr:e", "pr:f")), encoding="utf-8")
    run_cards(tmp_path, "test", Model(SHOW), private=private)
    assert "private" not in capsys.readouterr().err


def test_the_scorecard_reports_how_many_test_cards_had_no_private_text(tmp_path):
    cards = write_lines(tmp_path / "c.jsonl", [{**card_row("pr:1"), "private_text": True}, {**card_row("pr:2"), "private_text": False}, card_row("pr:3")])
    result = score_with(tmp_path, cards=[cards])
    assert result["cards_without_private_text"] == {"count": 1, "of": 2, "share": 0.5}


def test_the_fixtures_file_is_written_after_each_fixture_so_a_crash_keeps_the_rows_before_it(tmp_path):
    directory = fixture_case(tmp_path, HARNESS, (("len", "unsigned int"), ("b0", "unsigned char")))
    second = directory / "toy2"
    second.mkdir()
    case = json.loads((directory / "toy" / "case.json").read_text(encoding="utf-8"))
    case["id"] = "toy2"
    (second / "case.json").write_text(json.dumps(case), encoding="utf-8")
    manifest = toy_manifest()
    manifest["fixtures"].append({**manifest["fixtures"][0], "case": "toy2"})
    asked = []

    def counter(project, name, **options):
        asked.append(name)
        if len(asked) == 2:
            raise RuntimeError("the machine went away")
        return counted({"n": parameter(0, None)})

    def fetcher(repo, revision, work, runner, **_):
        return Path(work) / "tree"

    with pytest.raises(RuntimeError, match="went away"):
        measure.run_fixtures(manifest, fixtures=directory, work=tmp_path / "work", out=tmp_path / "out", runner=None, fetcher=fetcher, counter=counter,
                             gater=None, repo_root=tmp_path / "repo")
    kept = json.loads((tmp_path / "out" / "fixtures.json").read_text(encoding="utf-8"))
    assert [row["case"] for row in kept] == ["toy"] and kept[0]["outcome"] == "not_exercised"


# a row the model could not check (triage keeps R4's show and sets model_error) counts as failed for the measurement

CHECK_ERROR = "ConnectionError: the model server went away"


def unchecked_row(function: str) -> dict:
    row = triage_row(function, "show", rule="R4", reason="A sender can send any value. The checklist could not run (" + CHECK_ERROR + "), so R4's show stands unchecked.")
    row["model_error"] = CHECK_ERROR
    return row


def test_a_row_with_a_model_error_is_a_failed_row_and_is_counted_in_the_summary(tmp_path):
    assert measure.row_failed(unchecked_row("u1")) and not measure.row_failed(triage_row("ok"))
    assert measure._failed(triage_report([triage_row("ok"), unchecked_row("u1"), unchecked_row("u2")])) == 2
    done = run_scans(tmp_path, Scans(rows=[unchecked_row("u1")]))
    assert done[0]["failed"] == 1


def test_score_refuses_a_row_with_a_model_error_and_names_the_row_and_the_file(tmp_path):
    bad = write(tmp_path / "alpha-without.json", triage_report([triage_row("ok"), unchecked_row("u1")]))
    good = write(tmp_path / "beta-without.json", triage_report([triage_row("b1")]))
    with pytest.raises(measure.MeasureError, match=r"alpha-without\.json.*scan:o/x@012345678901:u1.*could not be checked"):
        score_with(tmp_path, without=[bad, good])
    assert not (tmp_path / "out.json").exists()


def test_a_replay_that_meets_a_model_error_raises(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("", encoding="utf-8")
    fake = Scans(rows=[unchecked_row("u1")])
    with pytest.raises(measure.MeasureError, match="replay"):
        run_scans(tmp_path, fake, use_model=True, replay=True, student_name="qwen", corpus=corpus, record=tmp_path / "calls.jsonl")


def test_the_score_refusal_prints_the_model_error_and_the_replay_message_says_could_not_be_checked(tmp_path):
    row = unchecked_row("u1")
    row["reason"] = "x" * 400 + " the end"
    bad = write(tmp_path / "alpha-without.json", triage_report([row]))
    good = write(tmp_path / "beta-without.json", triage_report([triage_row("b1")]))
    with pytest.raises(measure.MeasureError, match=r"u1 failed or could not be checked \(ConnectionError: the model server went away\)"):
        score_with(tmp_path, without=[bad, good])
    corpus = tmp_path / "corpus.jsonl"
    corpus.write_text("", encoding="utf-8")
    with pytest.raises(measure.MeasureError, match="or could not be checked"):
        run_scans(tmp_path, Scans(rows=[unchecked_row("u1")]), use_model=True, replay=True, student_name="qwen", corpus=corpus, record=tmp_path / "calls.jsonl")
