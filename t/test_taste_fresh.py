"""Controls for the fresh test of the taste filter (t/taste_fresh.py): fakes only, no network and no `gh`, except one test that runs in WSL with cbmc and bwrap."""
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_scaffold as scaffold
import taste_fresh as fresh

LOGIN = "me-the-user"


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class Runner:
    """A runner that records each call and answers by a handler: text, a Done, or an exception to raise."""

    def __init__(self, handler):
        self.handler, self.calls = handler, []

    def __call__(self, argv, cwd=None, timeout=None):
        self.calls.append((list(argv), cwd))
        answer = self.handler(list(argv), cwd)
        if isinstance(answer, BaseException):
            raise answer
        return answer if isinstance(answer, Done) else Done(answer)

    def argvs(self):
        return [argv for argv, _ in self.calls]


class Sleeps:
    def __init__(self):
        self.times = []

    def __call__(self, seconds):
        self.times.append(seconds)


def write_jsonl(path, rows):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


# ----- collect -----

def item(repo, number, *, login="someone", kind="User", association="NONE", closed="2026-11-02T10:00:00Z", title="fix overflow"):
    return {"html_url": f"https://github.com/{repo}/pull/{number}", "number": number, "state": "closed", "user": {"login": login, "type": kind},
            "author_association": association, "closed_at": closed, "title": title}


def search_handler(results, total=None):
    """results: {(term, state): [items]}; paged by 100."""
    def handle(argv, cwd):
        if argv[:3] == ["gh", "api", "user"]:
            return LOGIN + "\n"
        assert argv[:5] == ["gh", "api", "-X", "GET", "search/issues"], argv
        fields = {part.split("=", 1)[0]: part.split("=", 1)[1] for part in argv if re.match(r"^(q|per_page|page)=", part)}
        query = fields["q"]
        state = re.search(r"is:(merged|unmerged)", query).group(1)
        term = next((t for t in fresh.TERMS if t in query), None)
        items = results.get((term, state), [])
        page = int(fields["page"])
        chunk = items[(page - 1) * 100:page * 100]
        count = total.get((term, state), len(items)) if total else len(items)
        return json.dumps({"total_count": count, "incomplete_results": False, "items": chunk})
    return handle


def test_search_query_text_and_arguments():
    query = fresh.search_query('"out of bounds"', "unmerged", "2026-11-02")
    assert query == 'is:pr is:unmerged language:C "out of bounds" closed:2026-11-02..2026-11-02'
    assert fresh.search_args(query, 3) == ["-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=100", "-f", "page=3"]


def test_paging_stops_on_a_short_page_and_at_ten_pages():
    many = [item("a/b", n) for n in range(250)]
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): many}))
    sleeps = Sleeps()
    total, items, pages = fresh.search_all(runner, fresh.search_query(fresh.TERMS[0], "merged", "2026-11-02"), fresh.Pacer(sleeps), sleeps)
    assert (total, len(items), pages) == (250, 250, 3)
    assert sleeps.times == [fresh.SEARCH_GAP] * 2          # a gap between calls, none before the first
    full = [item("a/b", n) for n in range(1200)]
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): full}))
    total, items, pages = fresh.search_all(runner, fresh.search_query(fresh.TERMS[0], "merged", "2026-11-02"), fresh.Pacer(sleeps), sleeps)
    assert pages == fresh.SEARCH_PAGES and len(items) == 1000 and total == 1200


def test_collect_marks_a_truncated_query_and_resumes(tmp_path):
    results = {(fresh.TERMS[0], "merged"): [item("a/b", 1)]}
    runner = Runner(search_handler(results, total={(fresh.TERMS[0], "merged"): 1500, (fresh.TERMS[1], "unmerged"): 7}))
    summary = fresh.collect("2026-11-02", "2026-11-03", tmp_path / "out", runner=runner, sleep=Sleeps())
    queries = read_jsonl(tmp_path / "out" / "queries.jsonl")
    assert len(queries) == 2 * len(fresh.STATES) * len(fresh.TERMS) == summary["queries"]
    by_key = {(row["term"], row["state"], row["day"]): row for row in queries}
    assert by_key[(fresh.TERMS[0], "merged", "2026-11-02")]["truncated"] is True
    assert by_key[(fresh.TERMS[0], "merged", "2026-11-02")]["total_count"] == 1500
    assert by_key[(fresh.TERMS[1], "unmerged", "2026-11-02")]["truncated"] is False
    assert summary["truncated"] == 2          # the same term and state, on both days
    before = len(runner.calls)
    again = fresh.collect("2026-11-02", "2026-11-03", tmp_path / "out", runner=runner, sleep=Sleeps())
    assert again["asked_now"] == 0
    assert [argv for argv in runner.argvs()[before:] if argv[:3] != ["gh", "api", "user"]] == []


def test_collect_deduplicates_keeps_the_terms_and_makes_each_cheap_drop(tmp_path):
    corpus = tmp_path / "corpus.jsonl"
    write_jsonl(corpus, [{"project": "in/corpus"}])
    manifest = tmp_path / "measure.json"
    manifest.write_text(json.dumps({"scans": [{"repo": "in/scans"}], "fixtures": [{"repository": "in/fixtures"}]}), encoding="utf-8")
    both = item("keep/me", 5)
    results = {(fresh.TERMS[0], "merged"): [both, item("a/insider", 1, association="MEMBER"), item("a/bot", 2, kind="Bot"), item("a/mine", 3, login=LOGIN.upper()),
                                            item("In/Corpus", 4), item("in/scans", 6), item("in/fixtures", 7), item("by/flag", 8), item("a/owner", 9, association="OWNER"),
                                            item("a/collab", 10, association="COLLABORATOR")],
               (fresh.TERMS[2], "merged"): [both], (fresh.TERMS[3], "unmerged"): [item("only/unmerged", 11)]}
    runner = Runner(search_handler(results))
    summary = fresh.collect("2026-11-02", "2026-11-02", tmp_path / "out", exclude_corpus=corpus, exclude_manifest=manifest, exclude_repos=["by/flag"], runner=runner, sleep=Sleeps())
    frame = {row["id"]: row for row in read_jsonl(tmp_path / "out" / "frame.jsonl")}
    assert sorted(frame) == ["keep/me#5", "only/unmerged#11"]
    assert frame["keep/me#5"]["terms"] == [fresh.TERMS[0], fresh.TERMS[2]]
    assert frame["keep/me#5"]["stratum"] == "merged" and frame["only/unmerged#11"]["stratum"] == "unmerged"
    dropped = {row["id"]: row["reason"] for row in read_jsonl(tmp_path / "out" / "dropped.jsonl")}
    assert dropped == {"a/insider#1": "insider", "a/bot#2": "bot", "a/mine#3": "own", "In/Corpus#4": "excluded_repo", "in/scans#6": "excluded_repo",
                       "in/fixtures#7": "excluded_repo", "by/flag#8": "excluded_repo", "a/owner#9": "insider", "a/collab#10": "insider"}
    assert summary["dropped"] == {"insider": 3, "bot": 1, "own": 1, "excluded_repo": 4}


def test_the_login_is_never_in_a_search_query(tmp_path):
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): [item("a/mine", 3, login=LOGIN)]}))
    fresh.collect("2026-11-02", "2026-11-02", tmp_path / "out", runner=runner, sleep=Sleeps())
    searches = [argv for argv in runner.argvs() if "search/issues" in argv]
    assert len(searches) == len(fresh.STATES) * len(fresh.TERMS)
    assert not any(LOGIN in " ".join(argv) for argv in searches)
    assert [argv for argv in runner.argvs() if argv[:3] == ["gh", "api", "user"]] == [["gh", "api", "user", "--jq", ".login"]]


def test_gh_retries_a_failure_and_stops_at_a_missing_thing():
    answers = [Done("", 1, "HTTP 502"), Done("", 1, "rate limit"), Done('{"ok": 1}')]
    runner = Runner(lambda argv, cwd: answers.pop(0))
    sleeps = Sleeps()
    assert fresh.gh_json(runner, ["x"], sleep=sleeps) == {"ok": 1}
    assert sleeps.times == [fresh.GH_BACKOFF, 2 * fresh.GH_BACKOFF]
    with pytest.raises(fresh.GhNotFound):
        fresh.gh_json(Runner(lambda argv, cwd: Done("", 1, "gh: Not Found (HTTP 404)")), ["x"], sleep=sleeps)
    with pytest.raises(fresh.GhError):
        fresh.gh_json(Runner(lambda argv, cwd: Done("", 1, "boom")), ["x"], sleep=sleeps)


def test_paginated_output_is_joined():
    assert fresh.parse_stream('[{"a": 1}][{"a": 2}]\n[{"a": 3}]') == [{"a": 1}, {"a": 2}, {"a": 3}]
    assert fresh.parse_stream('{"a": 1}') == {"a": 1}
    assert fresh.parse_stream("") == []


# ----- sample -----

def frame_rows(merged=30, unmerged=30):
    rows = [{"id": f"o/r{n}#{n}", "repo": f"o/r{n}", "number": n, "stratum": "merged", "url": f"https://github.com/o/r{n}/pull/{n}"} for n in range(merged)]
    rows += [{"id": f"p/s{n}#{100 + n}", "repo": f"p/s{n}", "number": 100 + n, "stratum": "unmerged", "url": f"https://github.com/p/s{n}/pull/{100 + n}"} for n in range(unmerged)]
    return rows


def pull_json(**changes):
    data = {"base": {"repo": {"private": False, "fork": False, "size": 1000, "stargazers_count": 50}}, "commits": 2, "changed_files": 3, "merged": True,
            "head": {"sha": "h" * 40}, "merged_at": "2026-11-01T00:00:00Z", "closed_at": "2026-11-01T00:00:00Z", "title": "fix", "html_url": "https://github.com/o/r/pull/1"}
    for key, value in changes.items():
        if key in ("private", "fork", "size"):
            data["base"]["repo"][key] = value
        else:
            data[key] = value
    return data


def files_json(*specs):
    return [{"filename": name, "status": status, **({"previous_filename": old} if old else {})} for name, status, old in specs]


def pr_handler(pulls=None, files=None, default_pull=None, default_files=None):
    pulls, files = pulls or {}, files or {}

    def handle(argv, cwd):
        path = argv[-1]
        found = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls/(\d+)(/files)?", path)
        assert found, argv
        key = (found.group(1), int(found.group(2)))
        if found.group(3):
            return json.dumps(files.get(key, default_files if default_files is not None else files_json(("src/a.c", "modified", None))))
        pull = pulls.get(key, default_pull or pull_json())
        return json.dumps(pull)
    return handle


def merged_pull(**changes):
    return pull_json(merged=True, **changes)


def test_the_same_seed_gives_the_same_order_and_another_seed_another(tmp_path):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows())
    orders = {}
    for name, seed in (("a", 7), ("b", 7), ("c", 8)):
        runner = Runner(pr_handler(default_pull=pull_json(merged=True)))
        fresh.sample(frame, seed, {"merged": 10, "unmerged": 0}, tmp_path / name, runner=runner, sleep=Sleeps())
        orders[name] = [row["id"] for row in read_jsonl(tmp_path / name / "sample.jsonl")]
    assert orders["a"] == orders["b"] and len(orders["a"]) == 10
    assert orders["a"] != orders["c"]
    assert [row["order"] for row in read_jsonl(tmp_path / "a" / "sample.jsonl")] == list(range(10))          # all pass, so the walk is the order


def test_quotas_fill_for_each_stratum_and_drops_are_skipped_in_walk_order(tmp_path):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows(12, 12))
    bad = {("o/r0", 0): "private", ("o/r1", 1): "fork", ("o/r2", 2): "size"}

    def handler(argv, cwd):
        path = argv[-1]
        found = re.fullmatch(r"repos/([^/]+/[^/]+)/pulls/(\d+)(/files)?", path)
        key = (found.group(1), int(found.group(2)))
        if found.group(3):
            return json.dumps(files_json(("src/a.c", "modified", None)))
        stratum_merged = key[0].startswith("o/")
        changes = {}
        if key in bad:
            changes = {bad[key]: True if bad[key] != "size" else fresh.MAX_REPO_KB + 1}
        return json.dumps(pull_json(merged=stratum_merged, **changes))
    runner = Runner(handler)
    counts = fresh.sample(frame, 1, {"merged": 5, "unmerged": 4}, tmp_path / "out", runner=runner, sleep=Sleeps())
    rows = read_jsonl(tmp_path / "out" / "sample.jsonl")
    assert sum(1 for row in rows if row["stratum"] == "merged") == 5 and sum(1 for row in rows if row["stratum"] == "unmerged") == 4
    assert counts["merged"]["passed"] == 5 and counts["unmerged"]["passed"] == 4
    checked = read_jsonl(tmp_path / "out" / "checked.jsonl")
    assert all(record["reason"] != "ok" for record in checked if record["id"] in {"o/r0#0", "o/r1#1", "o/r2#2"})
    assert {"order", "head_sha", "commits", "file", "merged_at", "closed_at", "stars", "size_kb", "title", "url", "id", "repo", "number", "stratum"} <= set(rows[0])
    # it stops walking once the quota has passed, so not every frame row was checked
    assert len(checked) == len({record["id"] for record in checked}) < 24
    # a second run with the same seed asks nothing, and another seed is refused in this folder
    before = len(runner.calls)
    fresh.sample(frame, 1, {"merged": 5, "unmerged": 4}, tmp_path / "out", runner=runner, sleep=Sleeps())
    assert len(runner.calls) == before
    with pytest.raises(fresh.FreshError):
        fresh.sample(frame, 2, {"merged": 5, "unmerged": 4}, tmp_path / "out", runner=runner, sleep=Sleeps())


@pytest.mark.parametrize("changes, stratum, reason", [
    ({"private": True}, "merged", "private"),
    ({"fork": True}, "merged", "fork"),
    ({"size": fresh.MAX_REPO_KB + 1}, "merged", "too_large"),
    ({"commits": fresh.MAX_COMMITS + 1}, "merged", "too_many_commits"),
    ({"changed_files": fresh.MAX_CHANGED_FILES + 1}, "merged", "too_many_files"),
    ({"merged": False}, "merged", "state_mismatch"),
    ({"merged": True}, "unmerged", "state_mismatch"),
    ({"size": fresh.MAX_REPO_KB, "commits": fresh.MAX_COMMITS, "changed_files": fresh.MAX_CHANGED_FILES}, "merged", "ok"),
])
def test_each_check_reason(changes, stratum, reason):
    row = {"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": stratum, "url": "u"}
    defaults = {"merged": stratum == "merged"}
    runner = Runner(pr_handler(default_pull=pull_json(**{**defaults, **changes})))
    record = fresh.check_pr(runner, row, 5, 0, Sleeps())
    assert record["reason"] == reason
    if reason == "ok":
        assert record["row"]["file"] == "src/a.c" and record["row"]["commits"] == fresh.MAX_COMMITS and record["row"]["stars"] == 50
    else:
        assert "row" not in record


def test_a_missing_pull_request_is_unavailable_and_files_are_not_read_after_a_drop():
    row = {"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": "merged", "url": "u"}
    gone = Runner(lambda argv, cwd: Done("", 1, "Not Found (HTTP 404)"))
    assert fresh.check_pr(gone, row, 1, 0, Sleeps())["reason"] == "unavailable"
    runner = Runner(pr_handler(default_pull=pull_json(private=True)))
    fresh.check_pr(runner, row, 1, 0, Sleeps())
    assert not any(argv[-1].endswith("/files") for argv in runner.argvs())


@pytest.mark.parametrize("files, expected", [
    ([("src/a.c", "modified", None)], "src/a.c"),
    ([("src/a.c", "modified", None), ("src/a.h", "modified", None), ("README.md", "modified", None)], "src/a.c"),
    ([("src/a.c", "modified", None), ("tests/a_test.c", "modified", None), ("test/x.c", "added", None), ("fuzz/f.c", "modified", None)], "src/a.c"),
    ([("src/a.c", "modified", None), ("src/test_b.c", "added", None), ("examples/e.c", "removed", None)], "src/a.c"),
    ([("src/a.c", "modified", None), ("lib/Tests/z.c", "modified", None), ("a/Unittests/q.c", "modified", None)], "src/a.c"),
    ([("src/a.c", "renamed", "src/b.c")], None),
    ([("src/a.c", "added", None)], None),
    ([("src/a.c", "removed", None)], None),
    ([("src/a.c", "modified", None), ("src/b.c", "modified", None)], None),
    ([("src/a.c", "modified", None), ("src/c.c", "added", None)], None),
    ([("src/a.c", "modified", None), ("src/c.c", "removed", None)], None),
    ([("src/a.c", "modified", None), ("docs/c.txt", "renamed", "src/c.c")], None),
    ([("src/a.h", "modified", None)], None),
    ([("tests/a.c", "modified", None)], None),
    ([("src/a.cc", "modified", None)], None),
    ([("src/a.c", "modified", None), ("src/c.c", "renamed", "tests/c.c")], None),
])
def test_the_one_c_file_rule(files, expected):
    name, why = fresh.one_c_file(files_json(*files))
    assert name == expected
    assert why == ("ok" if expected else "not_one_c_file")


def test_test_like_paths():
    for path in ("test/a.c", "src/Tests/a.c", "x/testing/a.c", "a/fuzz/b.c", "examples/a.c", "a/b/demo/c.c", "src/test_a.c", "unittest/a.c", "BENCH/a.c", "a/samples/b.c"):
        assert fresh.test_like(path), path
    for path in ("src/a.c", "src/tester/a.c", "src/latest.c", "src/contest/a.c", "a.c"):
        assert not fresh.test_like(path), path


# ----- fetch -----

DIFF_ONE = """diff --git a/src/a.c b/src/a.c
index 1..2 100644
--- a/src/a.c
+++ b/src/a.c
@@ -10,2 +10,3 @@ int fill(unsigned char *buf, unsigned long n)
-    i <= n
+    i < n
@@ -30 +31 @@ int fill(unsigned char *buf, unsigned long n)
-x
+y
"""
DIFF_TWO = "@@ -10,2 +10,3 @@ int fill(unsigned char *buf)\n@@ -40,1 +41,1 @@ static void other(int a)\n"
DIFF_NONE = "@@ -1,2 +1,3 @@\n@@ -9,1 +9,1 @@ int fill(int n)\n"
DIFF_STATIC = "@@ -120,7 +120,8 @@ static const struct entry *lookup_entry(const struct table *t, size_t n)\n"
DIFF_GNU = "@@ -5 +5,2 @@ parse_header (struct hdr *h)\n"


def test_hunk_headers():
    hunks = fresh.parse_hunks(DIFF_ONE)
    assert [hunk["old"] for hunk in hunks] == [[10, 2], [30, 1]] and [hunk["new"] for hunk in hunks] == [[10, 3], [31, 1]]
    assert fresh.changed_function(hunks) == ("fill", "ok")
    assert fresh.changed_function(fresh.parse_hunks(DIFF_TWO)) == (None, "not_one_function")
    assert fresh.changed_function(fresh.parse_hunks(DIFF_NONE)) == (None, "not_one_function")
    assert fresh.changed_function(fresh.parse_hunks(DIFF_STATIC)) == ("lookup_entry", "ok")
    assert fresh.changed_function(fresh.parse_hunks(DIFF_GNU)) == ("parse_header", "ok")
    assert fresh.changed_function([]) == (None, "not_one_function")
    assert fresh.function_of("__attribute__((unused)) static int f(int a)") == "f"
    assert fresh.function_of("struct s") is None


SAMPLE_ROW = {"id": "o/r#7", "repo": "o/r", "number": 7, "stratum": "merged", "head_sha": "h" * 40, "commits": 3, "file": "src/a.c"}
BASE_SHA = "b" * 40


def fetch_handler(diff, head="h" * 40, merges="0", base_ok=True):
    def handle(argv, cwd):
        if argv[:2] == ["git", "rev-parse"] and argv[2] == "FETCH_HEAD":
            return head + "\n"
        if argv[:2] == ["git", "rev-parse"] and argv[2] == "HEAD~3":
            return BASE_SHA + "\n" if base_ok else Done("", 128, "fatal")
        if argv[:3] == ["git", "rev-list", "--count"]:
            return merges + "\n"
        if argv[:2] == ["git", "diff"]:
            return diff
        return ""
    return handle


def test_fetch_builds_the_base_with_these_commands(tmp_path):
    runner = Runner(fetch_handler(DIFF_ONE))
    assert fresh.fetch_pr(SAMPLE_ROW, tmp_path, runner) == "fetched"
    folder = tmp_path / "o__r__7"
    commands = runner.argvs()
    assert commands[0] == ["git", "init", "-q"]
    assert commands[1] == ["git", "fetch", "-q", "--depth", "4", "https://github.com/o/r.git", "pull/7/head"]
    assert ["git", "rev-parse", "HEAD~3"] in commands
    assert ["git", "rev-list", "--count", "--min-parents=2", f"{BASE_SHA}..HEAD"] in commands
    assert ["git", "archive", "--format=tar", "-o", (folder / "base.tar").as_posix(), BASE_SHA] in commands
    assert ["git", "archive", "--format=tar", "-o", (folder / "head.tar").as_posix(), "h" * 40] in commands
    assert ["tar", "-x", "--no-same-owner", "-C", (folder / "base").as_posix(), "-f", (folder / "base.tar").as_posix()] in commands
    assert ["git", "diff", "-U0", "--no-color", BASE_SHA, "HEAD", "--", "src/a.c"] in commands
    assert all(cwd == folder for _, cwd in runner.calls if _[0] == "git")
    assert (folder / ".git" / "info" / "attributes").read_text() == "*.c diff=cpp\n*.h diff=cpp\n"
    meta = json.loads((folder / "meta.json").read_text())
    assert meta == {"id": "o/r#7", "repo": "o/r", "number": 7, "base_sha": BASE_SHA, "head_sha": "h" * 40, "file": "src/a.c", "function": "fill", "commits": 3,
                    "hunks": [{"old": [10, 2], "new": [10, 3]}, {"old": [30, 1], "new": [31, 1]}]}
    # a second call changes nothing
    assert fresh.fetch_pr(SAMPLE_ROW, tmp_path, runner) == "skipped"


@pytest.mark.parametrize("handler, reason", [
    (fetch_handler(DIFF_ONE, head="x" * 40), "head_moved"),
    (fetch_handler(DIFF_ONE, merges="2"), "not_linear"),
    (fetch_handler(DIFF_ONE, base_ok=False), "not_linear"),
    (fetch_handler(DIFF_TWO), "not_one_function"),
    (fetch_handler(DIFF_NONE), "not_one_function"),
    (fetch_handler(""), "not_one_function"),
])
def test_fetch_drops(tmp_path, handler, reason):
    assert fresh.fetch_pr(SAMPLE_ROW, tmp_path, Runner(handler)) == reason
    dropped = json.loads((tmp_path / "o__r__7" / "dropped.json").read_text())
    assert dropped["reason"] == reason and dropped["stage"] == "fetch"
    assert not (tmp_path / "o__r__7" / "meta.json").exists()


def test_fetch_failure_and_timeout_are_drops(tmp_path):
    def failing(argv, cwd):
        return Done("", 128, "fatal: couldn't find remote ref pull/7/head") if argv[:2] == ["git", "fetch"] else ""
    assert fresh.fetch_pr(SAMPLE_ROW, tmp_path, Runner(failing)) == "fetch_failed"

    def slow(argv, cwd):
        return subprocess.TimeoutExpired(argv, 1) if argv[:2] == ["git", "fetch"] else ""
    assert fresh.fetch_pr({**SAMPLE_ROW, "id": "o/r#8", "number": 8}, tmp_path, Runner(slow)) == "fetch_failed"


def test_fetch_takes_merged_and_labelled_unmerged_only(tmp_path):
    rows = [{**SAMPLE_ROW, "id": "a/m#1"}, {**SAMPLE_ROW, "id": "a/u#2", "stratum": "unmerged"}, {**SAMPLE_ROW, "id": "a/v#3", "stratum": "unmerged"},
            {**SAMPLE_ROW, "id": "a/w#4", "stratum": "unmerged"}, {**SAMPLE_ROW, "id": "a/x#5", "stratum": "unmerged"}]
    labels = {"a/u#2": "useful", "a/v#3": "not_useful", "a/w#4": "unclear"}
    assert [row["id"] for row in fresh.wanted_for_fetch(rows, labels)] == ["a/m#1", "a/u#2", "a/v#3"]


# ----- scan-pair, with load_unit, draft and scan_one replaced -----

def make_pair(tmp_path, *, cmake=False, configure=False, file="src/f.c"):
    folder = tmp_path / "pair"
    for side in ("base", "head"):
        (folder / side / Path(file).parent).mkdir(parents=True)
        (folder / side / file).write_text("int f(int n) { return n; }\n", encoding="utf-8")
        for name in ("include", "lib/include", "deep/a/include", "src/x/include", "docs"):
            (folder / side / name).mkdir(parents=True)
        if cmake:
            (folder / side / "CMakeLists.txt").write_text("project(x)\n", encoding="utf-8")
        if configure:
            (folder / side / "configure").write_text("#!/bin/sh\n", encoding="utf-8")
    meta = {"id": "o/r#1", "repo": "o/r", "number": 1, "base_sha": "a" * 40, "head_sha": "b" * 40, "file": file, "function": "f", "hunks": [], "commits": 1}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return folder


def candidate_row(candidate: bool, function="f") -> dict:
    return {"function": function, "case": "x", "verdict": "counterexample" if candidate else "complete", "reason": "r", "failing": [], "witness_statuses": [], "candidate": candidate,
            "doubt": None, "project_assert": False}


class Scripted:
    """load_unit, draft and scan_one, replaced: each call takes the next answer for its side."""

    def __init__(self, monkeypatch, loads=None, drafts=None, scans=None):
        self.loads, self.drafts, self.scans = list(loads or []), list(drafts or []), list(scans or [])
        self.load_calls, self.draft_calls = [], []
        monkeypatch.setattr(scaffold, "load_unit", self.load_unit)
        monkeypatch.setattr(scaffold, "draft", self.draft)
        monkeypatch.setattr(scaffold, "scan_one", self.scan_one)

    def load_unit(self, source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        self.load_calls.append({"source": Path(source), "includes": list(includes), "defines": list(defines), "compiler": compiler, "machine": machine})
        answer = self.loads.pop(0) if self.loads else "ok"
        if isinstance(answer, BaseException):
            raise answer
        if answer == "ok":
            return {"own": {"f"}, "functions": {"f": 0}}
        return answer

    def draft(self, unit, target, root, source_name, machine="LP64", max_length=4, unwind=6, repository="unknown", revision="unpinned", allow_system=False):
        self.draft_calls.append({"target": target, "root": Path(root), "source_name": source_name, "machine": machine, "max_length": max_length, "unwind": unwind,
                                 "repository": repository, "revision": revision})
        answer = self.drafts.pop(0) if self.drafts else "ok"
        if isinstance(answer, BaseException):
            raise answer
        if answer == "ok":
            Path(root).mkdir(parents=True)
            return {"function": target, "case": str(root)}
        return answer

    def scan_one(self, entry, args):
        self.scan_args = args
        return self.scans.pop(0)


def includes_relative(call, tree):
    return [Path(item).relative_to(tree).as_posix() for item in call["includes"]]


def test_the_prepare_policy_runs_p0_then_p1_then_p2(tmp_path, monkeypatch):
    folder = make_pair(tmp_path, cmake=True, configure=True)

    def handler(argv, cwd):
        if argv[0] == "cmake":
            for name in ("_dawnr_build/gen", "_dawnr_build/empty", "_dawnr_build/a/b/c/d"):
                (Path(cwd) / name).mkdir(parents=True, exist_ok=True)
            (Path(cwd) / "_dawnr_build/gen/config.h").write_text("", encoding="utf-8")
            (Path(cwd) / "_dawnr_build/a/b/c/d/deep.h").write_text("", encoding="utf-8")
            (Path(cwd) / "_dawnr_build/a/b/c/ok.h").write_text("", encoding="utf-8")
        return ""
    runner = Runner(handler)
    script = Scripted(monkeypatch, loads=[ValueError("no such header\nsecond line"), ValueError("still no"), "ok"], scans=[candidate_row(False)])
    tree = folder / "base"
    log = []
    unit, step, includes = fresh.prepare_unit(tree, "src/f.c", "f", runner, log)
    assert step == "P2"
    assert [call["includes"] and includes_relative(call, tree) for call in script.load_calls] == [
        [".", "src", "include", "lib", "lib/include"],
        [".", "src", "include", "lib", "lib/include", "_dawnr_build", "_dawnr_build/a/b/c", "_dawnr_build/gen"],
        [".", "src", "include", "lib", "lib/include"]]
    assert runner.argvs() == [["cmake", "-S", ".", "-B", "_dawnr_build", "-DCMAKE_BUILD_TYPE=Debug"], ["sh", "./configure"]]
    assert [entry["step"] for entry in log] == ["P0", "P1", "P2"] and [entry["ok"] for entry in log] == [False, False, True]
    assert log[0]["error"] == "ValueError: no such header"
    assert all(call["defines"] == [] and call["machine"] == "LP64" for call in script.load_calls)


def test_the_policy_stops_at_the_first_step_that_works(tmp_path, monkeypatch):
    folder = make_pair(tmp_path, cmake=True, configure=True)
    runner = Runner(lambda argv, cwd: "")
    script = Scripted(monkeypatch)
    unit, step, includes = fresh.prepare_unit(folder / "base", "src/f.c", "f", runner, [])
    assert step == "P0" and len(script.load_calls) == 1 and runner.calls == []


def test_a_function_not_in_own_does_not_count_as_prepared(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=[{"own": set(), "functions": {"f": 0}}])
    with pytest.raises(fresh.Unprepared) as caught:
        fresh.prepare_unit(folder / "base", "src/f.c", "f", Runner(lambda argv, cwd: ""), [])
    assert "f is not a function src/f.c defines" in str(caught.value)


def test_p1_and_p2_only_run_when_their_file_is_at_the_root(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    assert fresh.policy_steps(folder / "base") == [("P0", None)]
    (folder / "base" / "src" / "CMakeLists.txt").write_text("", encoding="utf-8")
    (folder / "base" / "src" / "configure").write_text("", encoding="utf-8")
    assert fresh.policy_steps(folder / "base") == [("P0", None)]


def run_pair(folder, runner=None):
    return fresh.scan_pair(folder / "meta.json", folder / "result.json", runner or Runner(lambda argv, cwd: ""))


def test_scan_pair_drops_what_does_not_preprocess(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=[ValueError("fatal error: x.h: No such file\nmore")])
    result = run_pair(folder)
    assert (result["status"], result["reason"], result["detail"]) == ("dropped", "does_not_preprocess", "ValueError: fatal error: x.h: No such file")
    assert json.loads((folder / "result.json").read_text())["reason"] == "does_not_preprocess"


def test_scan_pair_drops_a_draft_refused_or_raised(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, drafts=[{"function": "f", "refused": "a parameter's type is not a plain name"}])
    result = run_pair(folder)
    assert (result["reason"], result["detail"]) == ("draft_refused", "a parameter's type is not a plain name")
    folder = make_pair(tmp_path / "again")
    Scripted(monkeypatch, drafts=[KeyError("f")])
    assert run_pair(folder)["reason"] == "draft_refused"


def test_scan_pair_drops_no_finding_at_base_and_never_scans_the_head(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    script = Scripted(monkeypatch, scans=[candidate_row(False)])
    result = run_pair(folder)
    assert (result["status"], result["reason"]) == ("dropped", "no_finding_at_base")
    assert len(script.draft_calls) == 1 and not (folder / "head" / "_dawnr_scan").exists()
    assert (folder / "base" / "_dawnr_scan" / "scan.json").is_file()


def test_scan_pair_drops_a_head_that_cannot_be_prepared_or_drafted(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=["ok", ValueError("gone")], scans=[candidate_row(True)])
    assert run_pair(folder)["reason"] == "head_not_comparable"
    folder = make_pair(tmp_path / "two")
    Scripted(monkeypatch, drafts=["ok", {"function": "f", "refused": "x"}], scans=[candidate_row(True)])
    assert run_pair(folder)["reason"] == "head_not_comparable"


def test_scan_pair_drops_a_finding_that_stays_at_head(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True), candidate_row(True)])
    assert run_pair(folder)["reason"] == "still_fails_at_head"


def test_scan_pair_keeps_a_finding_that_goes_away_and_writes_what_triage_reads(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    script = Scripted(monkeypatch, scans=[candidate_row(True), candidate_row(False)])
    result = run_pair(folder)
    assert result["status"] == "kept" and result["base_step"] == "P0" and result["head_step"] == "P0"
    assert result["defines"] == [] and result["includes"][:2] == [".", "src"] and result["base_row"]["candidate"] is True and result["head_row"]["candidate"] is False
    assert set(result["seconds"]) == {"base_prepare", "base_scan", "head_prepare", "head_scan"}
    # the draft is for the one function, in _dawnr_scan, with the settings the lab used
    first = script.draft_calls[0]
    assert first["root"] == folder / "base" / "_dawnr_scan" / "f" and first["source_name"] == "f.c"
    assert (first["machine"], first["max_length"], first["unwind"], first["repository"], first["revision"]) == ("LP64", 4, 6, "o/r", "a" * 40)
    assert script.draft_calls[1]["root"] == folder / "head" / "_dawnr_scan" / "f" and script.draft_calls[1]["revision"] == "b" * 40
    arguments = vars(script.scan_args)
    assert arguments == {"cbmc": "cbmc", "timeout": 60.0, "compiler": "gcc", "memory_limit_mb": 2048, "solver": "cadical", "sample": 20000}
    base_scan = json.loads((folder / "base" / "_dawnr_scan" / "scan.json").read_text())
    assert sorted(base_scan) == sorted(fresh.SCAN_KEYS)
    assert base_scan["format"] == "dawnr-native-scan" and base_scan["source"] == "f.c" and base_scan["candidates"] == [base_scan["rows"][0]]
    head_scan = json.loads((folder / "head" / "_dawnr_scan" / "scan.json").read_text())
    assert head_scan["candidates"] == [] and head_scan["revision"] == "b" * 40


def test_the_scan_keys_are_the_keys_native_scaffold_writes():
    source = (Path(scaffold.__file__)).read_text(encoding="utf-8")
    block = source[source.index('report = {"format": "dawnr-native-scan"'):source.index('(args.out / "scan.json")')]
    assert sorted(set(re.findall(r'"([a-z_]+)":', block))) == sorted(fresh.SCAN_KEYS)


def test_scan_pair_clears_a_scan_folder_left_by_a_stopped_run(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    (folder / "base" / "_dawnr_scan" / "f").mkdir(parents=True)
    Scripted(monkeypatch, scans=[candidate_row(False)])
    assert run_pair(folder)["reason"] == "no_finding_at_base"


# ----- table -----

def write_pair_result(work, pr_id, status, *, function="f", reason="x"):
    folder = Path(work) / fresh.slug(pr_id)
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"function": function, "file": "src/f.c", "base_sha": "a" * 40}), encoding="utf-8")
    (folder / "result.json").write_text(json.dumps({"status": status, "reason": reason, "includes": [".", "src"], "base_step": "P1"}), encoding="utf-8")


def test_table_has_one_row_for_each_kept_pair(tmp_path):
    work = tmp_path / "work"
    sample = [{"id": "o/m#1", "repo": "o/m", "number": 1, "stratum": "merged"}, {"id": "o/u#2", "repo": "o/u", "number": 2, "stratum": "unmerged"},
              {"id": "o/n#3", "repo": "o/n", "number": 3, "stratum": "unmerged"}, {"id": "o/d#4", "repo": "o/d", "number": 4, "stratum": "merged"},
              {"id": "o/x#5", "repo": "o/x", "number": 5, "stratum": "unmerged"}, {"id": "o/y#6", "repo": "o/y", "number": 6, "stratum": "merged"}]
    write_jsonl(tmp_path / "sample.jsonl", sample)
    write_jsonl(tmp_path / "labels.jsonl", [{"id": "o/u#2", "label": "not_useful"}, {"id": "o/n#3", "label": "useful"}, {"id": "o/x#5", "label": "unclear"}])
    write_pair_result(work, "o/m#1", "kept")
    write_pair_result(work, "o/u#2", "kept")
    write_pair_result(work, "o/n#3", "dropped")
    write_pair_result(work, "o/x#5", "kept")
    write_pair_result(work, "o/d#4", "dropped")
    counts = fresh.table(tmp_path / "sample.jsonl", tmp_path / "labels.jsonl", work, tmp_path / "rows.jsonl")
    assert counts == {"kept": 2, "no_result": 1, "dropped": 2, "unlabelled": 1}
    rows = read_jsonl(tmp_path / "rows.jsonl")
    assert [row["id"] for row in rows] == ["o/m#1", "o/u#2"]
    assert rows[0] == {"id": "o/m#1", "repo": "o/m", "number": 1, "stratum": "merged", "function": "f", "file": "src/f.c", "label": "useful", "base_sha": "a" * 40,
                       "project": (work / "o__m__1" / "base").as_posix(), "scan": (work / "o__m__1" / "base" / "_dawnr_scan").as_posix(), "includes": [".", "src"], "step": "P1"}
    assert rows[1]["label"] == "not_useful"


# ----- the sandbox command lines -----

def test_the_rebuild_command_line(tmp_path):
    work, t_dir = tmp_path / "work", tmp_path / "wt" / "t"
    argv = fresh.rebuild_command(work, t_dir, "o__r__7")
    assert argv[0] == "bash" and argv[1].endswith("recipes/taste_sandbox.sh")
    assert argv[2:] == ["--ro", t_dir.as_posix(), "/dawnr/t", "--rw", (work / "o__r__7").as_posix(), "/w", "--seconds", "1800", "--", "python3", "-B", "/dawnr/t/taste_fresh.py",
                        "scan-pair", "--meta", "/w/meta.json", "--out", "/w/result.json"]


def test_rebuild_runs_the_folders_with_meta_and_no_result_and_fills_a_missing_result(tmp_path):
    work, t_dir = tmp_path / "work", tmp_path / "t"
    for name in ("a__a__1", "b__b__2", "c__c__3", "d__d__4", "e__e__5"):
        (work / name).mkdir(parents=True)
        (work / name / "meta.json").write_text("{}", encoding="utf-8")
    (work / "e__e__5" / "result.json").write_text(json.dumps({"status": "kept"}), encoding="utf-8")
    (work / "f__f__6").mkdir()          # fetched but dropped: no meta.json, never run

    def handler(argv, cwd):
        name = argv[argv.index("--rw") + 1].rsplit("/", 1)[1]
        if name == "a__a__1":
            (work / name / "result.json").write_text(json.dumps({"status": "dropped", "reason": "no_finding_at_base"}), encoding="utf-8")
            return Done("", 0, "")
        if name == "b__b__2":
            return Done("line1\nline2\nboom", 3, "bwrap: error")
        if name == "c__c__3":
            return subprocess.TimeoutExpired(argv, 1)
        (work / name / "result.json").write_text(json.dumps({"status": "kept"}), encoding="utf-8")
        return Done("", 1, "exit code is ignored when the result exists")
    runner = Runner(handler)
    counts = fresh.run_rebuild(work, t_dir, jobs=3, runner=runner)
    assert len(runner.calls) == 4 and counts == {"dropped": 2, "done": 2, "skipped": 1}
    assert json.loads((work / "b__b__2" / "result.json").read_text()) == {"status": "dropped", "reason": "sandbox: exit 3", "output_tail": "line1\nline2\nboom\nbwrap: error"}
    assert json.loads((work / "c__c__3" / "result.json").read_text())["reason"] == "sandbox: exit timeout"
    assert json.loads((work / "d__d__4" / "result.json").read_text())["status"] == "kept"
    only = Runner(handler)
    assert fresh.run_rebuild(work, t_dir, only="a/a#1", runner=only) == {"skipped": 1}          # a stopped run is resumed: that one already has its result
    assert only.calls == []


def triage_row(tmp_path):
    return {"id": "o/r#7", "function": "fill", "file": "src/f.c", "project": (tmp_path / "work" / "o__r__7" / "base").as_posix(),
            "scan": (tmp_path / "work" / "o__r__7" / "base" / "_dawnr_scan").as_posix(), "includes": [".", "src", "_dawnr_build/gen"]}


def test_the_triage_command_line_without_a_model(tmp_path):
    row, t_dir, out = triage_row(tmp_path), tmp_path / "old" / "t", tmp_path / "out"
    argv = fresh.triage_command(row, t_dir, out)
    assert argv[2:] == ["--ro", t_dir.as_posix(), "/dawnr/t", "--ro", row["project"], "/p", "--ro", row["scan"], "/s", "--rw", out.as_posix(), "/o", "--",
                        "python3", "-B", "/dawnr/t/triage.py", "/s", "/p", "-I", "/p/.", "-I", "/p/src", "-I", "/p/_dawnr_build/gen", "--source", "/p/src/f.c",
                        "--date", "2026-12-17", "--out", "/o/o__r__7-gate", "--json", "/o/o__r__7.json", "--no-model"]


def test_the_triage_command_line_with_a_domain_and_a_model(tmp_path):
    row, t_dir, out, domains = triage_row(tmp_path), tmp_path / "new" / "t", tmp_path / "out", tmp_path / "domains"
    domains.mkdir()
    assert "--domain" not in fresh.triage_command(row, t_dir, out, domains=domains)          # no file for this row, so none is given
    (domains / "o__r__7.json").write_text("{}", encoding="utf-8")
    record, corpus = tmp_path / "rec" / "calls.jsonl", tmp_path / "corpus.jsonl"
    model = {"port": 8123, "name": "qwen", "record": record, "corpus": corpus}
    argv = fresh.triage_command(row, t_dir, out, domains=domains, model=model)
    assert argv[2:] == ["--ro", t_dir.as_posix(), "/dawnr/t", "--ro", row["project"], "/p", "--ro", row["scan"], "/s", "--rw", out.as_posix(), "/o",
                        "--ro", (domains / "o__r__7.json").as_posix(), "/d.json", "--rw", record.parent.as_posix(), "/r", "--ro", corpus.as_posix(), "/c.jsonl",
                        "--proxy", "8123", (out / ".proxy.sock").as_posix(), "--",
                        "python3", "-B", "/dawnr/t/triage.py", "/s", "/p", "-I", "/p/.", "-I", "/p/src", "-I", "/p/_dawnr_build/gen", "--source", "/p/src/f.c",
                        "--domain", "/d.json", "--date", "2026-12-17", "--out", "/o/o__r__7-gate", "--json", "/o/o__r__7.json",
                        "--model", "--student", "127.0.0.1:8123", "--student-name", "qwen", "--record", "/r/calls.jsonl", "--corpus", "/c.jsonl"]
    assert "ANTHROPIC" not in " ".join(argv) and "KEY" not in " ".join(argv).upper().replace("--STUDENT-NAME", "")


def test_triage_all_skips_done_rows_writes_errors_and_the_run_record(tmp_path):
    rows = [{**triage_row(tmp_path), "id": f"o/r#{n}"} for n in (1, 2, 3)]
    write_jsonl(tmp_path / "rows.jsonl", rows)
    out = tmp_path / "out"
    out.mkdir()
    (out / "o__r__1.json").write_text("{}", encoding="utf-8")

    def handler(argv, cwd):
        if argv[:2] == ["git", "rev-parse"]:
            return "abc123\n"
        key = argv[argv.index("--json") + 1]
        if key.endswith("o__r__2.json"):
            (out / "o__r__2.json").write_text("{}", encoding="utf-8")
            return Done("", 0)
        return Done("", 2, "triage: boom")
    runner = Runner(handler)
    clock = iter(["t0", "t1"])
    counts = fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner, now=lambda: next(clock))
    assert counts == {"done": 1, "skipped": 1, "failed": 1}
    assert not (out / "o__r__3.json").exists() and "exit 2" in (out / "o__r__3.error.txt").read_text() and "triage: boom" in (out / "o__r__3.error.txt").read_text()
    run = json.loads((out / "run.json").read_text())
    assert run["name"] == "old" and run["git_head"] == "abc123" and run["started"] == "t0" and run["ended"] == "t1" and run["options"]["model"] is False
    assert len([argv for argv in runner.argvs() if argv[0] == "bash"]) == 2
    # a rerun tries the failed row again, and keeps the first start
    fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner, now=lambda: "t2")
    assert json.loads((out / "run.json").read_text())["started"] == "t0"


# ----- score -----

def decision_report(function, decision, *, used=False, model_error="absent", reason="r", rule=None, overruled=None):
    row = {"function": function, "decision": decision, "reason": reason, "rule": rule, "overruled": overruled}
    if model_error != "absent":
        row["model_error"] = model_error
    return {"model": {"used": used}, "rows": [row]}


def write_run(directory, entries):
    Path(directory).mkdir(parents=True, exist_ok=True)
    for pr_id, report in entries.items():
        (Path(directory) / f"{fresh.slug(pr_id)}.json").write_text(json.dumps(report), encoding="utf-8")


def small_rows(labels):
    return [{"id": f"o/r{n}#{n}", "function": f"fn{n}", "label": label, "stratum": "merged" if label == "useful" else "unmerged"} for n, label in enumerate(labels)]


def test_the_measures_on_a_small_hand_made_set():
    pairs = [("useful", "show"), ("useful", "unknown"), ("useful", "hold"), ("not_useful", "show"), ("not_useful", "hold"), ("not_useful", "hold"), ("not_useful", "hold")]
    measures = fresh.metrics(pairs)
    assert (measures["n"], measures["useful"], measures["not_useful"], measures["shown"], measures["held"]) == (7, 3, 4, 3, 4)
    assert measures["unused_among_shown"] == pytest.approx(1 / 3)
    assert measures["sensitivity"] == pytest.approx(2 / 3)
    assert measures["specificity"] == pytest.approx(3 / 4)
    nothing = fresh.metrics([("useful", "hold"), ("not_useful", "hold")])
    assert nothing["unused_among_shown"] is None and nothing["sensitivity"] == 0 and nothing["specificity"] == 1


def test_the_verdict_is_too_few_below_eight_of_either_label():
    seven = [("useful", "show")] * 7 + [("not_useful", "hold")] * 8
    assert fresh.verdict_of(fresh.metrics(seven))["verdict"] == "too_few"
    seven_other = [("useful", "show")] * 8 + [("not_useful", "hold")] * 7
    assert fresh.verdict_of(fresh.metrics(seven_other))["verdict"] == "too_few"
    perfect = [("useful", "show")] * 8 + [("not_useful", "hold")] * 8
    verdict = fresh.verdict_of(fresh.metrics(perfect))
    assert verdict["verdict"] == "pass" and all(verdict["checks"].values())


@pytest.mark.parametrize("pairs, failing", [
    ([("useful", "show")] * 8 + [("not_useful", "show")] + [("not_useful", "hold")] * 7, "unused_below_bar"),          # 1 of 9 shown is unused: 0.111
    ([("useful", "show")] * 3 + [("useful", "hold")] * 5 + [("not_useful", "hold")] * 8, "sensitivity_at_least_half"),
    ([("useful", "show")] * 8 + [("not_useful", "show")] * 5 + [("not_useful", "hold")] * 3, "specificity_at_least_half"),
])
def test_each_pass_check_can_fail(pairs, failing):
    verdict = fresh.verdict_of(fresh.metrics(pairs))
    assert verdict["verdict"] == "fail" and verdict["checks"][failing] is False


def test_the_bar_is_strictly_under_ten_percent_and_half_is_enough():
    ten = [("useful", "show")] * 9 + [("not_useful", "show")] * 1 + [("not_useful", "hold")] * 7 + [("useful", "hold")] * 0
    measures = fresh.metrics(ten + [("useful", "show")] * 0)
    assert measures["unused_among_shown"] == pytest.approx(0.1) and fresh.verdict_of(measures)["checks"]["unused_below_bar"] is False
    half = [("useful", "show")] * 4 + [("useful", "hold")] * 4 + [("not_useful", "hold")] * 4 + [("not_useful", "show")] * 0 + [("not_useful", "hold")] * 4
    checks = fresh.verdict_of(fresh.metrics(half))["checks"]
    assert checks["sensitivity_at_least_half"] is True and checks["specificity_at_least_half"] is True


def test_the_baselines():
    base = fresh.baselines(10, 30)
    assert base["show_all"]["unused_among_shown"] == pytest.approx(0.75) and base["show_all"]["sensitivity"] == 1 and base["show_all"]["specificity"] == 0
    assert base["hide_all"]["unused_among_shown"] is None and base["hide_all"]["sensitivity"] == 0 and base["hide_all"]["specificity"] == 1
    assert base["show_all"]["verdict"] == "fail" and base["hide_all"]["verdict"] == "fail"


def score_files(tmp_path, rows, frame=None, checked=None, labels=()):
    write_jsonl(tmp_path / "rows.jsonl", rows)
    write_jsonl(tmp_path / "frame.jsonl", frame or [])
    write_jsonl(tmp_path / "checked.jsonl", checked or [])
    write_jsonl(tmp_path / "labels.jsonl", [{"id": key, "label": value} for key, value in labels])
    (tmp_path / "work").mkdir(exist_ok=True)


def run_score(tmp_path, runs):
    return fresh.score(tmp_path / "rows.jsonl", runs, tmp_path / "checked.jsonl", tmp_path / "frame.jsonl", tmp_path / "labels.jsonl", tmp_path / "work")


def test_score_reads_each_row_by_its_function(tmp_path):
    rows = small_rows(["useful", "useful", "not_useful", "not_useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show"), rows[1]["id"]: decision_report("fn1", "hold"), rows[2]["id"]: decision_report("fn2", "unknown"),
                                 rows[3]["id"]: decision_report("fn3", "hold")})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    run = summary["runs"]["new"]
    assert (run["n"], run["useful"], run["not_useful"], run["shown"], run["held"]) == (4, 2, 2, 2, 2)
    assert run["unused_among_shown"] == 0.5 and run["sensitivity"] == 0.5 and run["specificity"] == 0.5 and run["verdict"] == "too_few"
    assert summary["baselines"]["show_all"]["unused_among_shown"] == 0.5
    assert "ids" not in json.dumps(summary["drops"])


@pytest.mark.parametrize("what", ["missing", "error", "failed_after_gate", "failed_before_gate", "model_error", "two_rows", "no_row"])
def test_score_refuses_and_lists_the_ids(tmp_path, what, capsys):
    rows = small_rows(["useful", "not_useful"])
    score_files(tmp_path, rows)
    good, bad = rows[0]["id"], rows[1]["id"]
    entries = {good: decision_report("fn0", "show", used=True, model_error=None)}
    if what == "error":
        entries[bad] = decision_report("fn1", "show", used=True, model_error=None)
        (tmp_path / "run").mkdir()
        (tmp_path / "run" / f"{fresh.slug(bad)}.error.txt").write_text("exit 2", encoding="utf-8")
    elif what == "failed_after_gate":
        entries[bad] = decision_report("fn1", "unknown", used=True, model_error=None, reason="triage stopped on this row after the gate (X), so no decision was made")
    elif what == "failed_before_gate":
        entries[bad] = decision_report("fn1", "unknown", used=True, model_error=None, reason="triage failed on this row before the gate finished (X)")
    elif what == "model_error":
        entries[bad] = decision_report("fn1", "unknown", used=True, model_error="the server did not answer")
    elif what == "two_rows":
        report = decision_report("fn1", "show", used=True, model_error=None)
        report["rows"].append(dict(report["rows"][0]))
        entries[bad] = report
    elif what == "no_row":
        entries[bad] = decision_report("other", "show", used=True, model_error=None)
    write_run(tmp_path / "run", entries)
    with pytest.raises(fresh.ScoreRefused) as caught:
        run_score(tmp_path, {"new": tmp_path / "run"})
    assert [pr_id for _, pr_id, _ in caught.value.problems] == [bad]
    code = fresh.main(["score", "--rows", str(tmp_path / "rows.jsonl"), "--run", f"new={tmp_path / 'run'}", "--checked", str(tmp_path / "checked.jsonl"),
                       "--frame", str(tmp_path / "frame.jsonl"), "--labels", str(tmp_path / "labels.jsonl"), "--work", str(tmp_path / "work"), "--out", str(tmp_path / "score.json")])
    assert code == 1 and bad in capsys.readouterr().err and not (tmp_path / "score.json").exists()


def test_a_row_without_model_error_scores_in_a_run_without_a_model(tmp_path):
    rows = small_rows(["useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show", used=False)})
    assert run_score(tmp_path, {"old": tmp_path / "run"})["runs"]["old"]["shown"] == 1
    write_run(tmp_path / "run2", {rows[0]["id"]: decision_report("fn0", "show", used=True)})          # a model run whose rows lack the field: nothing to refuse
    assert run_score(tmp_path, {"new": tmp_path / "run2"})["runs"]["new"]["shown"] == 1


def test_the_estimate_matches_a_value_worked_out_by_hand(tmp_path):
    """Frame: 100 merged, 400 unmerged. Checked: merged 10 with 5 passing, unmerged 20 with 10 passing. Of the 10 unmerged that passed, 4 are useful and 6 not useful.
    Kept: merged 4 of 5 (yield 0.8), unmerged useful 2 of 4 (0.5), unmerged not useful 3 of 6 (0.5).
    W = 100*0.5*1*0.8 = 40, 400*0.5*0.4*0.5 = 40, 400*0.5*0.6*0.5 = 60.
    Shown: merged 3 of 4 (0.75), unmerged useful 1 of 2 (0.5), unmerged not useful 2 of 3 (2/3).
    Estimate = 60*(2/3) / (40*0.75 + 40*0.5 + 60*(2/3)) = 40 / 90."""
    merged = [{"id": f"m/m{n}#{n}", "repo": f"m/m{n}", "number": n, "stratum": "merged"} for n in range(1, 6)]
    unmerged = [{"id": f"u/u{n}#{n}", "repo": f"u/u{n}", "number": n, "stratum": "unmerged"} for n in range(1, 11)]
    labels = [(row["id"], "useful" if index < 4 else "not_useful") for index, row in enumerate(unmerged)]
    checked = [{"id": row["id"], "stratum": "merged", "reason": "ok", "row": row} for row in merged] + [{"id": f"m/bad{n}#{n}", "stratum": "merged", "reason": "fork"} for n in range(5)]
    checked += [{"id": row["id"], "stratum": "unmerged", "reason": "ok", "row": row} for row in unmerged] + [{"id": f"u/bad{n}#{n}", "stratum": "unmerged", "reason": "private"} for n in range(10)]
    frame = [{"id": f"f/m{n}#{n}", "stratum": "merged"} for n in range(100)] + [{"id": f"f/u{n}#{n}", "stratum": "unmerged"} for n in range(400)]
    kept = [(merged[n], "useful", "show" if n < 3 else "hold") for n in range(4)]
    kept += [(unmerged[0], "useful", "show"), (unmerged[1], "useful", "hold")]
    kept += [(unmerged[4], "not_useful", "show"), (unmerged[5], "not_useful", "unknown"), (unmerged[6], "not_useful", "hold")]
    rows = [{"id": row["id"], "function": f"fn{index}", "label": label, "stratum": row["stratum"]} for index, (row, label, _) in enumerate(kept)]
    score_files(tmp_path, rows, frame, checked, labels)
    for row in merged + unmerged:          # every sampled pull request was fetched; some were dropped there
        folder = tmp_path / "work" / fresh.slug(row["id"])
        folder.mkdir(parents=True)
        (folder / "dropped.json").write_text(json.dumps({"reason": "head_moved"}), encoding="utf-8")
    write_run(tmp_path / "run", {row["id"]: decision_report(f"fn{index}", decision) for index, (row, _, decision) in enumerate(kept)})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    inputs = summary["estimate_inputs"]
    assert inputs["merged_useful"] == {"frame_count": 100, "pass_rate": 0.5, "label_share": 1.0, "sampled": 5, "fetched": 5, "kept": 4, "yield": 0.8, "weight": pytest.approx(40)}
    assert inputs["unmerged_useful"]["weight"] == pytest.approx(40) and inputs["unmerged_useful"]["label_share"] == pytest.approx(0.4)
    assert inputs["unmerged_not_useful"]["weight"] == pytest.approx(60) and inputs["unmerged_not_useful"]["yield"] == pytest.approx(0.5)
    estimate = summary["runs"]["new"]["estimate"]
    assert estimate["shown_share"] == {"merged_useful": pytest.approx(0.75), "unmerged_useful": pytest.approx(0.5), "unmerged_not_useful": pytest.approx(2 / 3)}
    assert estimate["value"] == pytest.approx(40 / 90)
    assert summary["baselines"]["show_all"]["estimate"]["value"] == pytest.approx(60 / 140)
    assert summary["baselines"]["hide_all"]["estimate"]["value"] is None
    assert summary["drops"]["checked"] == {"fork": 5, "private": 10} and summary["drops"]["fetch"] == {"head_moved": 15}
    table_text = fresh.summary_table(summary)
    assert "new" in table_text and "show_all" in table_text and "hide_all" in table_text


def test_score_counts_every_drop_reason(tmp_path):
    rows = small_rows(["useful"])
    score_files(tmp_path, rows, checked=[{"id": "a/b#1", "stratum": "merged", "reason": "private"}])
    write_jsonl(tmp_path / "dropped.jsonl", [{"reason": "bot"}, {"reason": "bot"}, {"reason": "own"}])
    folder = tmp_path / "work" / "x__y__1"
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(json.dumps({"status": "dropped", "reason": "no_finding_at_base"}), encoding="utf-8")
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show")})
    drops = run_score(tmp_path, {"old": tmp_path / "run"})["drops"]
    assert drops == {"frame": {"bot": 2, "own": 1}, "checked": {"private": 1}, "fetch": {}, "rebuild": {"no_finding_at_base": 1}}


# ----- threads -----

def test_a_thread_text_names_who_closed_it_and_their_standing():
    pull = {"title": "Fix off by one", "user": {"login": "outsider"}, "author_association": "FIRST_TIME_CONTRIBUTOR", "state": "closed", "merged": False, "body": "x" * 5000}
    comments = [{"user": {"login": "maint"}, "author_association": "MEMBER", "created_at": "2026-11-01", "body": "not needed, the caller checks " + "y" * 4000}]
    reviews = [{"user": {"login": "maint"}, "author_association": "MEMBER", "state": "CHANGES_REQUESTED", "body": "no"}]
    review_comments = [{"user": {"login": "other"}, "author_association": "CONTRIBUTOR", "path": "src/a.c", "body": "z" * 2000}]
    events = [{"event": "closed", "actor": {"login": "maint"}}, {"event": "reopened", "actor": {"login": "outsider"}}, {"event": "closed", "actor": {"login": "stranger"}}]
    text = fresh.thread_text(pull, comments, reviews, review_comments, events)
    assert "Author: outsider (FIRST_TIME_CONTRIBUTOR)" in text and "[cut at 4000 characters]" in text and "[cut at 3000 characters]" in text and "[cut at 1500 characters]" in text
    assert "maint (MEMBER), CHANGES_REQUESTED" in text and "src/a.c" in text
    assert text.rstrip().endswith("stranger (association not shown)")
    assert fresh.thread_text(pull, comments, [], [], events[:1]).rstrip().endswith("maint (MEMBER)")


def test_threads_writes_one_file_for_each_unmerged_pull_request_and_resumes(tmp_path):
    write_jsonl(tmp_path / "sample.jsonl", [{"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": "merged"}, {"id": "o/s#2", "repo": "o/s", "number": 2, "stratum": "unmerged"}])

    def handler(argv, cwd):
        path = argv[-1]
        if path == "repos/o/s/pulls/2":
            return json.dumps({"title": "T", "user": {"login": "a"}, "author_association": "NONE", "state": "closed", "merged": False, "body": "b"})
        return "[]"
    runner = Runner(handler)
    assert fresh.threads(tmp_path / "sample.jsonl", tmp_path / "out", runner=runner, sleep=Sleeps()) == {"written": 1, "skipped": 0}
    assert (tmp_path / "out" / "o__s__2.md").read_text().startswith("# T")
    paths = [argv[-1] for argv in runner.argvs()]
    assert paths == ["repos/o/s/pulls/2", "repos/o/s/issues/2/comments", "repos/o/s/pulls/2/reviews", "repos/o/s/pulls/2/comments", "repos/o/s/issues/2/events"]
    assert fresh.threads(tmp_path / "sample.jsonl", tmp_path / "out", runner=runner, sleep=Sleeps()) == {"written": 0, "skipped": 1}


# ----- in WSL only: the sandbox and a real scan -----

BWRAP, CBMC_PATH = shutil.which("bwrap"), shutil.which("cbmc")
in_wsl = pytest.mark.skipif(sys.platform != "linux" or not BWRAP or not CBMC_PATH or not shutil.which("gcc"), reason="needs linux with bwrap, cbmc and gcc (WSL)")
needs_sandbox = pytest.mark.skipif(sys.platform != "linux" or not BWRAP, reason="needs linux with bwrap (WSL)")


@needs_sandbox
def test_the_sandbox_has_no_mnt_no_network_and_a_read_only_mount(tmp_path):
    (tmp_path / "ro").mkdir()
    (tmp_path / "ro" / "f").write_text("hi", encoding="utf-8")
    script = ("import os,socket,sys\nprint(os.path.exists('/mnt'))\nprint(open('/a/f').read())\n"
              "try:\n open('/a/g','w')\nexcept OSError as e: print('ro', e.errno)\n"
              "s=socket.socket(); s.settimeout(3)\n"
              "try:\n s.connect(('1.1.1.1',443))\nexcept OSError as e: print('net', e.errno)\n"
              "print(sorted(os.environ))\n")
    argv = fresh.sandbox_command([("ro", str(tmp_path / "ro"), "/a")], ["python3", "-B", "-c", script])
    done = subprocess.run(argv, capture_output=True, text=True, timeout=60, env={"PATH": "/usr/bin:/bin", "SECRET_TOKEN": "leak"})
    lines = done.stdout.splitlines()
    assert done.returncode == 0, done.stderr
    assert lines[0] == "False" and lines[1] == "hi" and lines[2].startswith("ro ") and lines[3].startswith("net ")
    assert "SECRET_TOKEN" not in lines[4]


BASE_C = """int fill(unsigned char *buf, unsigned long n)
{
    unsigned long i;
    for (i = 0; i <= n; i++)
        buf[i] = 1;
    return 0;
}
"""


@in_wsl
def test_scan_pair_for_real_keeps_a_write_past_the_buffer_that_the_head_checks(tmp_path):
    folder = tmp_path / "pair"
    for side, source in (("base", BASE_C), ("head", BASE_C.replace("i <= n", "i < n"))):
        (folder / side).mkdir(parents=True)
        (folder / side / "f.c").write_text(source, encoding="utf-8")
    meta = {"id": "o/r#1", "repo": "o/r", "number": 1, "base_sha": "a" * 40, "head_sha": "b" * 40, "file": "f.c", "function": "fill", "hunks": [], "commits": 1}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    here = Path(fresh.__file__).resolve().parent
    argv = fresh.sandbox_command([("ro", str(here), "/dawnr/t"), ("rw", str(folder), "/w")],
                                 ["python3", "-B", "/dawnr/t/taste_fresh.py", "scan-pair", "--meta", "/w/meta.json", "--out", "/w/result.json"], seconds=900)
    done = subprocess.run(argv, capture_output=True, text=True, timeout=1000)
    assert (folder / "result.json").is_file(), done.stdout + done.stderr
    result = json.loads((folder / "result.json").read_text())
    assert result["status"] == "kept", json.dumps(result, indent=1)[:3000]
    assert result["base_row"]["candidate"] is True and result["head_row"]["candidate"] is False
    scan = json.loads((folder / "base" / "_dawnr_scan" / "scan.json").read_text())
    assert scan["format"] == "dawnr-native-scan" and [row["function"] for row in scan["candidates"]] == ["fill"]
