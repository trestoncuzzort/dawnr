"""Controls for the fresh test of the taste filter (t/taste_fresh.py): fakes only, no network and no `gh`, except one test that runs in WSL with cbmc and bwrap."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_run
import native_scaffold as scaffold
import taste_fresh as fresh

LOGIN = "me-the-user"


class Done:
    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr = stdout, returncode, stderr


class Runner:
    """A runner that records each call and answers by a handler: text, a Done, or an exception to raise."""

    def __init__(self, handler):
        self.handler, self.calls, self.envs = handler, [], []

    def __call__(self, argv, cwd=None, timeout=None, env=None):
        self.calls.append((list(argv), cwd))
        self.envs.append(env)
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


def search_handler(results, total=None, incomplete=()):
    """results: {(term, state): [items]}; paged by 100. `incomplete` names the (term, state) pairs whose answer says incomplete_results."""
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
        return json.dumps({"total_count": count, "incomplete_results": (term, state) in incomplete, "items": chunk})
    return handle


def test_search_query_text_and_arguments():
    query = fresh.search_query('"out of bounds"', "unmerged", "2026-11-02")
    assert query == 'is:pr is:unmerged language:C "out of bounds" closed:2026-11-02..2026-11-02'
    assert fresh.search_args(query, 3) == ["-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=100", "-f", "page=3"]


def test_paging_stops_on_a_short_page_and_at_ten_pages():
    many = [item("a/b", n) for n in range(250)]
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): many}))
    sleeps = Sleeps()
    total, items, pages, incomplete = fresh.search_all(runner, fresh.search_query(fresh.TERMS[0], "merged", "2026-11-02"), fresh.Pacer(sleeps), sleeps)
    assert (total, len(items), pages, incomplete) == (250, 250, 3, False)
    assert sleeps.times == [fresh.SEARCH_GAP] * 2          # a gap between calls, none before the first
    full = [item("a/b", n) for n in range(1200)]
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): full}))
    total, items, pages, _ = fresh.search_all(runner, fresh.search_query(fresh.TERMS[0], "merged", "2026-11-02"), fresh.Pacer(sleeps), sleeps)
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
        if path == "rate_limit":
            return RATE_LIMIT_BODY % (5000, 0)          # the check before the first pull request of a run: plenty left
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
        if path == "rate_limit":
            return RATE_LIMIT_BODY % (5000, 0)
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
    # the trees come from a separate index, not from `git archive | tar -x`
    index = (folder / ".git" / "dawnr-index").as_posix()
    for name, revision in (("base", BASE_SHA), ("head", "h" * 40)):
        assert ["git", "read-tree", revision] in commands
        assert ["git", "checkout-index", "-a", f"--prefix={(folder / name).as_posix()}/"] in commands
    assert not any(argv[:2] == ["git", "archive"] or argv[0] == "tar" for argv in commands)
    indexed = [argv[:2] for argv, env in zip(commands, runner.envs) if env == {"GIT_INDEX_FILE": index}]
    assert indexed == [["git", "read-tree"], ["git", "checkout-index"]] * 2
    assert all(env is None for argv, env in zip(commands, runner.envs) if argv[1] not in ("read-tree", "checkout-index"))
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


def candidate_row(candidate: bool, function="f", verdict=None, sample="default") -> dict:
    """A scan_one row: a candidate has a counterexample and a sanitizer report; a clean one is complete and its sampler found no failure."""
    if sample == "default":
        sample = {"status": "sanitizer_report" if candidate else "no_failure"}
    return {"function": function, "case": "x", "verdict": verdict or ("counterexample" if candidate else "complete"), "reason": "r", "failing": [], "witness_statuses": [],
            "candidate": candidate, "doubt": None, "project_assert": False, **({"sample": sample} if sample is not None else {})}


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

    before_scan = None

    def scan_one(self, entry, args):
        self.scan_args = args
        if self.before_scan:
            self.before_scan(len(self.draft_calls))
        answer = self.scans.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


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
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", runner, log)
    assert step == "P2" and defines == []
    assert [call["includes"] and includes_relative(call, tree) for call in script.load_calls] == [
        [".", "src", "include", "lib", "lib/include"],
        ["_dawnr_build", "_dawnr_build/a/b/c", "_dawnr_build/gen", ".", "src", "include", "lib", "lib/include"],          # no compile command for the file: the build's folders, then P0's
        [".", "src", "include", "lib", "lib/include"]]
    assert runner.argvs() == [["cmake", "-S", ".", "-B", "_dawnr_build", "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"], ["sh", "./configure"]]
    assert log[1]["note"] == "no compile command for the file" and log[2]["make"] == "no makefile"
    assert [entry["step"] for entry in log] == ["P0", "P1", "P2"] and [entry["ok"] for entry in log] == [False, False, True]
    assert log[0]["error"] == "ValueError: no such header"
    assert all(call["defines"] == [] and call["machine"] == "LP64" for call in script.load_calls)


def test_the_policy_stops_at_the_first_step_that_works(tmp_path, monkeypatch):
    folder = make_pair(tmp_path, cmake=True, configure=True)
    runner = Runner(lambda argv, cwd: "")
    script = Scripted(monkeypatch)
    unit, step, includes, defines = fresh.prepare_unit(folder / "base", "src/f.c", "f", runner, [])
    assert step == "P0" and len(script.load_calls) == 1 and runner.calls == []


def test_a_function_not_in_own_does_not_count_as_prepared(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=[{"own": set(), "functions": {"f": 0}}] * 2)
    with pytest.raises(fresh.Unprepared) as caught:
        fresh.prepare_unit(folder / "base", "src/f.c", "f", Runner(lambda argv, cwd: ""), [])
    assert "f is not a function src/f.c defines" in str(caught.value)


def test_p1_and_p2_only_run_when_their_file_is_at_the_root(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    assert fresh.policy_steps(folder / "base") == [("P0", [], None), ("P0s", [], None)]
    for name in ("CMakeLists.txt", "configure", "meson.build", "Makefile", "configure.ac"):
        (folder / "base" / "src" / name).write_text("", encoding="utf-8")
    assert fresh.policy_steps(folder / "base") == [("P0", [], None), ("P0s", [], None)]


CMAKE_COMMAND = ["cmake", "-S", ".", "-B", "_dawnr_build", "-DCMAKE_BUILD_TYPE=Debug", "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON"]


def test_the_step_order_and_each_steps_condition(tmp_path):
    made = []

    def steps(*names):
        tree = tmp_path / f"tree{len(made)}"
        made.append(tree)
        tree.mkdir()
        for name in names:
            (tree / name).write_text("", encoding="utf-8")
        return fresh.policy_steps(tree)
    last = ("P0s", [], None)          # P0 with the system folders: always the last step
    assert steps() == [("P0", [], None), last]
    assert steps("CMakeLists.txt") == [("P0", [], None), ("P1", [CMAKE_COMMAND], "compile_commands"), last]
    assert steps("meson.build") == [("P0", [], None), ("P1m", [["meson", "setup", "_dawnr_build", "--buildtype=debug"]], "compile_commands"), last]
    assert [step[0] for step in steps("CMakeLists.txt", "meson.build", "configure", "Makefile")] == ["P0", "P1", "P1m", "P2", "P0s"]          # P3 is skipped after P2
    assert steps("configure") == [("P0", [], None), ("P2", [["sh", "./configure"]], "make"), last]          # configure is there: no autoreconf
    assert steps("configure.ac")[1] == ("P2", [["autoreconf", "-fi"], ["sh", "./configure"]], "make")
    assert steps("configure.in")[1] == ("P2", [["autoreconf", "-fi"], ["sh", "./configure"]], "make")
    assert steps("configure", "configure.ac")[1] == ("P2", [["sh", "./configure"]], "make")
    for makefile in ("Makefile", "makefile", "GNUmakefile"):
        assert steps(makefile) == [("P0", [], None), ("P3", [], "make"), last]
    assert [step[0] for step in steps("meson.build", "Makefile")] == ["P0", "P1m", "P3", "P0s"]


def run_pair(folder, runner=None):
    return fresh.scan_pair(folder / "meta.json", folder / "result.json", runner or Runner(lambda argv, cwd: ""))


def test_scan_pair_drops_what_does_not_preprocess(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=[ValueError("fatal error: x.h: No such file\nmore")] * 2)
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


def test_a_base_failure_that_could_not_be_replayed_is_not_called_no_finding(tmp_path, monkeypatch):
    """The gate has a failure that nothing confirmed and nothing ruled out: the pair is dropped under its own reason, and scan.json names the function."""
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[{**candidate_row(False, verdict="counterexample"), "not_replayed": "the native replay did not compile or link"}])
    result = run_pair(folder)
    assert (result["status"], result["reason"], result["detail"]) == ("dropped", "base_failure_not_replayed", "the native replay did not compile or link")
    assert json.loads((folder / "base" / "_dawnr_scan" / "scan.json").read_text())["not_replayed"] == ["f"] and not (folder / "head" / "_dawnr_scan").exists()


def test_a_head_failure_that_could_not_be_replayed_is_not_clean_and_says_so(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True), {**candidate_row(False, verdict="counterexample"), "not_replayed": "wider than 64 bits"}])
    result = run_pair(folder)
    assert (result["reason"], result["detail"]) == ("head_not_clean", "head verdict counterexample, sample status no_failure, not replayed: wider than 64 bits")


def test_scan_pair_drops_a_head_that_cannot_be_prepared_or_drafted(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=["ok", ValueError("gone"), ValueError("gone")], scans=[candidate_row(True)])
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
    assert result["status"] == "kept" and result["reason"] == "candidate_at_base_clean_at_head" and result["base_step"] == "P0" and result["head_step"] == "P0"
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


def test_an_incomplete_head_with_no_failure_found_is_clean_and_kept(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True), candidate_row(False, verdict="incomplete")])
    assert run_pair(folder)["status"] == "kept"


@pytest.mark.parametrize("head, detail", [
    (candidate_row(False, verdict="out_of_memory", sample={"status": "no_failure"}), "head verdict out_of_memory, sample status no_failure"),
    (candidate_row(False, verdict="input_error", sample=None), "head verdict input_error, sample status None"),
    (candidate_row(False, verdict="complete", sample={"status": "timeout"}), "head verdict complete, sample status timeout"),
    (candidate_row(False, verdict="vacuous", sample={"status": "no_failure"}), "head verdict vacuous, sample status no_failure"),
    (candidate_row(False, verdict="counterexample", sample={"status": "no_failure"}), "head verdict counterexample, sample status no_failure"),
    (candidate_row(False, verdict="complete", sample={}), "head verdict complete, sample status None"),
])
def test_a_head_scan_that_did_not_run_clean_is_not_kept(tmp_path, monkeypatch, head, detail):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True), head])
    result = run_pair(folder)
    assert (result["status"], result["reason"], result["detail"]) == ("dropped", "head_not_clean", detail)
    assert result["head_row"] is not None          # the row stays in the result, for the count by head verdict


def test_the_base_row_is_written_before_the_head_side_starts(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    script = Scripted(monkeypatch, scans=[candidate_row(True), candidate_row(False)])
    seen = []
    script.before_scan = lambda draft_calls: seen.append(json.loads((folder / "result.json").read_text()) if (folder / "result.json").exists() else None)
    run_pair(folder)
    assert seen[0] is None and seen[1]["status"] == "partial" and seen[1]["base_row"]["candidate"] is True and seen[1]["head_row"] is None


def test_a_crash_in_the_head_scan_keeps_the_base_row_through_main(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True), RuntimeError("cbmc vanished\nsecond line")])
    assert fresh.main(["scan-pair", "--meta", str(folder / "meta.json"), "--out", str(folder / "result.json")]) == 0
    result = json.loads((folder / "result.json").read_text())
    assert (result["status"], result["reason"], result["detail"]) == ("dropped", "scan_pair_error", "RuntimeError: cbmc vanished")
    assert result["base_row"]["candidate"] is True


def test_a_crash_before_any_result_through_main_is_still_a_drop(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[RuntimeError("boom")])
    assert fresh.main(["scan-pair", "--meta", str(folder / "meta.json"), "--out", str(folder / "result.json")]) == 0
    assert json.loads((folder / "result.json").read_text())["reason"] == "scan_pair_error"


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

def write_pair_result(work, pr_id, status, *, function="f", reason="x", file="src/f.c", verdict="complete"):
    folder = Path(work) / fresh.slug(pr_id)
    folder.mkdir(parents=True)
    (folder / "meta.json").write_text(json.dumps({"function": function, "file": file, "base_sha": "a" * 40}), encoding="utf-8")
    (folder / "result.json").write_text(json.dumps({"status": status, "reason": reason, "includes": [".", "src"], "base_step": "P1", "head_row": {"verdict": verdict}}), encoding="utf-8")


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
    assert counts == {"kept": 2, "no_result": 1, "dropped": 2, "unlabelled": 1, "duplicate": 0}
    rows = read_jsonl(tmp_path / "rows.jsonl")
    assert [row["id"] for row in rows] == ["o/m#1", "o/u#2"]
    assert rows[0] == {"id": "o/m#1", "repo": "o/m", "number": 1, "stratum": "merged", "function": "f", "file": "src/f.c", "label": "useful", "base_sha": "a" * 40,
                       "project": (work / "o__m__1" / "base").as_posix(), "scan": (work / "o__m__1" / "base" / "_dawnr_scan").as_posix(), "includes": [".", "src"], "defines": [], "prepare_differs": False, "borrowed_from": None, "step": "P1", "head_verdict": "complete"}
    assert rows[1]["label"] == "not_useful"


def test_table_keeps_one_row_for_a_fix_in_the_sample_twice_and_copies_the_head_verdict(tmp_path):
    work = tmp_path / "work"
    sample = [{"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": "merged"}, {"id": "O/R#9", "repo": "O/R", "number": 9, "stratum": "unmerged"},
              {"id": "o/r#3", "repo": "o/r", "number": 3, "stratum": "merged"}, {"id": "o/r#4", "repo": "o/r", "number": 4, "stratum": "merged"}]
    write_jsonl(tmp_path / "sample.jsonl", sample)
    write_jsonl(tmp_path / "labels.jsonl", [{"id": "O/R#9", "label": "not_useful"}])
    write_pair_result(work, "o/r#1", "kept", verdict="incomplete")          # the first in sample order stays
    write_pair_result(work, "O/R#9", "kept")                                # the same repository (by case), file and function
    write_pair_result(work, "o/r#3", "kept", file="src/other.c")           # another file
    write_pair_result(work, "o/r#4", "kept", function="g")                 # another function
    counts = fresh.table(tmp_path / "sample.jsonl", tmp_path / "labels.jsonl", work, tmp_path / "rows.jsonl")
    assert counts["kept"] == 3 and counts["duplicate"] == 1
    rows = read_jsonl(tmp_path / "rows.jsonl")
    assert [row["id"] for row in rows] == ["o/r#1", "o/r#3", "o/r#4"] and rows[0]["head_verdict"] == "incomplete"
    assert read_jsonl(tmp_path / "rows.duplicates.jsonl") == [{"id": "O/R#9", "duplicate_of": "o/r#1"}]


# ----- the sandbox command lines -----

def test_the_rebuild_command_line(tmp_path):
    work, t_dir = tmp_path / "work", tmp_path / "wt" / "t"
    folder = work / "o__r__7"
    for side in ("base", "head"):          # each side has a sandbox that holds only its own tree and its own result folder
        argv = fresh.rebuild_command(work, t_dir, "o__r__7", side)
        assert argv[0] == "bash" and argv[1].endswith("recipes/taste_sandbox.sh")
        assert argv[2:] == ["--ro", t_dir.as_posix(), "/dawnr/t", "--rw", (folder / side).as_posix(), f"/w/{side}", "--ro", (folder / "meta.json").as_posix(), "/w/meta.json",
                            "--rw", (folder / f"out-{side}").as_posix(), "/out", "--seconds", "2400", "--",
                            "python3", "-B", "/dawnr/t/taste_fresh.py", "scan-pair", "--side", side, "--meta", "/w/meta.json", "--out", "/out/result.json"]
        other = "head" if side == "base" else "base"
        assert (folder / other).as_posix() not in argv and (folder / f"out-{other}").as_posix() not in argv
    assert fresh.REBUILD_SECONDS == 2400


def side_json(side, candidate=None, status="scanned", reason=None, head_sample="no_failure", verdict="complete"):
    """What one side's sandbox writes."""
    if status != "scanned":
        return {"side": side, "status": status, "reason": reason, "detail": "why", "step": None, "includes": [], "row": None, "seconds": {}, "prepare_log": []}
    row = {"candidate": bool(candidate), "verdict": verdict, "sample": {"status": "no_failure" if head_sample is None else head_sample}}
    return {"side": side, "status": "scanned", "reason": None, "detail": "", "step": "P0", "includes": ["."], "row": row, "seconds": {f"{side}_scan": 1.0}, "prepare_log": []}


def test_rebuild_runs_the_two_sides_in_two_sandboxes_and_joins_them_here(tmp_path):
    work, t_dir = tmp_path / "work", tmp_path / "t"
    names = ("a__a__1", "b__b__2", "c__c__3", "d__d__4", "e__e__5", "g__g__7", "h__h__8", "i__i__9", "j__j__10", "k__k__11")
    for name in names:
        (work / name).mkdir(parents=True)
        (work / name / "meta.json").write_text(json.dumps({"id": name, "function": "fn", "file": "f.c"}), encoding="utf-8")
    (work / "e__e__5" / "result.json").write_text(json.dumps({"status": "kept"}), encoding="utf-8")
    (work / "f__f__6").mkdir()          # fetched but dropped: no meta.json, never run
    seen = []

    def handler(argv, cwd):
        side = "head" if "/w/head" in argv else "base"
        folder = Path(argv[argv.index("/w/meta.json") - 1]).parent
        name = folder.name
        seen.append((name, side))
        assert argv[argv.index("/out") - 1] == (folder / f"out-{side}").as_posix() and (folder / f"out-{side}").is_dir()
        assert (folder / side).as_posix() in argv and (folder / ("head" if side == "base" else "base")).as_posix() not in argv
        out = folder / f"out-{side}" / "result.json"
        if name == "a__a__1":          # no finding at the base: the head side never runs
            assert side == "base"
            out.write_text(json.dumps(side_json("base", candidate=False)), encoding="utf-8")
            return Done("", 0, "")
        if name == "b__b__2":
            return Done("line1\nline2\nboom", 3, "bwrap: error")
        if name == "c__c__3":
            return subprocess.TimeoutExpired(argv, 1)
        if name == "g__g__7":          # the base is a candidate, the head sandbox is killed
            if side == "base":
                out.write_text(json.dumps(side_json("base", candidate=True)), encoding="utf-8")
                return Done("", 0, "")
            return Done("", 124, "")
        if name == "h__h__8":          # the head sandbox leaves a half-written result
            if side == "base":
                out.write_text(json.dumps(side_json("base", candidate=True)), encoding="utf-8")
                return Done("", 0, "")
            out.write_text('{"side": "head", "stat', encoding="utf-8")
            return Done("", 0, "")
        if name == "i__i__9":          # the base's project code wrote another side's name into its own result: not accepted
            out.write_text(json.dumps(side_json("head", candidate=True)), encoding="utf-8")
            return Done("", 0, "")
        if name == "j__j__10":          # head still a candidate
            out.write_text(json.dumps(side_json(side, candidate=True)), encoding="utf-8")
            return Done("", 0, "")
        out.write_text(json.dumps(side_json(side, candidate=side == "base")), encoding="utf-8")          # d and k: candidate at the base, clean at the head
        return Done("", 1, "exit code is ignored when the result exists")
    runner = Runner(handler)
    counts = fresh.run_rebuild(work, t_dir, jobs=3, runner=runner)
    assert counts == {"dropped": 5, "done": 4, "skipped": 1}
    assert ("a__a__1", "head") not in seen and ("b__b__2", "head") not in seen and ("c__c__3", "head") not in seen and ("i__i__9", "head") not in seen
    assert len(runner.calls) == len(seen) == 14
    result = json.loads((work / "a__a__1" / "result.json").read_text())
    assert (result["status"], result["reason"]) == ("dropped", "no_finding_at_base")
    assert json.loads((work / "b__b__2" / "result.json").read_text()) == {"status": "dropped", "reason": "sandbox: exit 3 (base)", "output_tail": "line1\nline2\nboom\nbwrap: error"}
    assert json.loads((work / "c__c__3" / "result.json").read_text())["reason"] == "sandbox: exit timeout (base)"
    kept = json.loads((work / "d__d__4" / "result.json").read_text())
    assert (kept["status"], kept["reason"], kept["id"]) == ("kept", "candidate_at_base_clean_at_head", "d__d__4") and kept["base_row"]["candidate"] and kept["head_row"]["candidate"] is False
    killed = json.loads((work / "g__g__7" / "result.json").read_text())
    assert (killed["status"], killed["reason"], killed["base_row"]["candidate"]) == ("dropped", "sandbox: exit 124 (head)", True)
    half = json.loads((work / "h__h__8" / "result.json").read_text())
    assert (half["status"], half["reason"], half["base_row"]["candidate"]) == ("dropped", "sandbox: exit 0 (head)", True)          # a result that does not parse is absent
    assert json.loads((work / "i__i__9" / "result.json").read_text())["reason"] == "sandbox: exit 0 (base)"
    assert json.loads((work / "j__j__10" / "result.json").read_text())["reason"] == "still_fails_at_head"
    only = Runner(handler)
    assert fresh.run_rebuild(work, t_dir, only="a/a#1", runner=only) == {"skipped": 1}          # a stopped run is resumed: that one already has its result
    assert only.calls == []


def test_join_pair_applies_the_keep_rule_and_names_a_function_not_found():
    meta = {"id": "o/r#1", "function": "fn", "file": "f.c"}
    base = side_json("base", candidate=True)
    assert fresh.join_pair(meta, base, None)["status"] == "partial"
    assert fresh.join_pair(meta, side_json("base", candidate=False), None)["reason"] == "no_finding_at_base"
    assert fresh.join_pair(meta, side_json("base", status="dropped", reason="does_not_preprocess"), None)["reason"] == "does_not_preprocess"
    assert fresh.join_pair(meta, side_json("base", status="dropped", reason="changed_function_not_found"), None)["reason"] == "changed_function_not_found"
    assert fresh.join_pair(meta, base, side_json("head", status="dropped", reason="does_not_preprocess"))["reason"] == "head_not_comparable"
    assert fresh.join_pair(meta, base, side_json("head", candidate=True))["reason"] == "still_fails_at_head"
    timeout = fresh.join_pair(meta, base, side_json("head", candidate=False, verdict="timeout"))
    assert (timeout["reason"], timeout["detail"]) == ("head_not_clean", "head verdict timeout, sample status no_failure")
    odd = fresh.join_pair(meta, base, side_json("head", candidate=False, head_sample="not_run"))
    assert odd["reason"] == "head_not_clean"
    assert fresh.join_pair(meta, base, side_json("head", candidate=False))["status"] == "kept"


def test_a_result_that_does_not_parse_is_absent(tmp_path):
    (tmp_path / "ok.json").write_text('{"a": 1}', encoding="utf-8")
    (tmp_path / "half.json").write_text('{"a": ', encoding="utf-8")
    (tmp_path / "list.json").write_text("[1]", encoding="utf-8")
    assert fresh.read_result(tmp_path / "ok.json") == {"a": 1}
    assert fresh.read_result(tmp_path / "half.json") is None and fresh.read_result(tmp_path / "list.json") is None and fresh.read_result(tmp_path / "none.json") is None


def test_write_json_goes_through_a_temporary_file_and_replaces(tmp_path, monkeypatch):
    target = tmp_path / "sub" / "r.json"
    fresh.write_json(target, {"a": 1})
    assert json.loads(target.read_text()) == {"a": 1} and [path.name for path in target.parent.iterdir()] == ["r.json"]
    calls = []
    real = os.replace
    monkeypatch.setattr(fresh.os, "replace", lambda source, dest: (calls.append((Path(source).name, Path(dest).name)), real(source, dest))[1])
    fresh.write_json(target, {"a": 2})
    assert len(calls) == 1 and calls[0][1] == "r.json" and calls[0][0] != "r.json" and json.loads(target.read_text()) == {"a": 2}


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
                        "--ro", (domains / "o__r__7.json").as_posix(), "/d.json", "--rw", (out / "r").as_posix(), "/r", "--ro", corpus.as_posix(), "/c.jsonl",
                        "--proxy", "8123", "--",
                        "python3", "-B", "/dawnr/t/triage.py", "/s", "/p", "-I", "/p/.", "-I", "/p/src", "-I", "/p/_dawnr_build/gen", "--source", "/p/src/f.c",
                        "--domain", "/d.json", "--date", "2026-12-17", "--out", "/o/o__r__7-gate", "--json", "/o/o__r__7.json",
                        "--model", "--student", "127.0.0.1:8123", "--student-name", "qwen", "--record", "/r/calls.jsonl", "--corpus", "/c.jsonl"]
    assert "ANTHROPIC" not in " ".join(argv) and "KEY" not in " ".join(argv).upper().replace("--STUDENT-NAME", "")
    assert ".sock" not in " ".join(argv)          # the socket is made by the sandbox script, in a short path of its own


def test_triage_all_skips_done_rows_writes_errors_and_the_run_record(tmp_path):
    rows = [{**triage_row(tmp_path), "id": f"o/r#{n}"} for n in (1, 2, 3)]
    write_jsonl(tmp_path / "rows.jsonl", rows)
    out = tmp_path / "out"
    out.mkdir()
    (out / "o__r__1.json").write_text("{}", encoding="utf-8")

    def handler(argv, cwd):
        if argv[:2] == ["git", "rev-parse"]:
            return "abc123\n"
        folder = Path(argv[argv.index("/o") - 1])          # each row has its own output folder, bound at /o
        assert folder.parent == out and folder.name.endswith(".out")
        key = argv[argv.index("--json") + 1]
        if key.endswith("o__r__2.json"):
            (folder / "o__r__2.json").write_text("{}", encoding="utf-8")
            return Done("", 0)
        return Done("", 2, "triage: boom")
    runner = Runner(handler)
    clock = iter(["t0", "t1"])
    counts = fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner, now=lambda: next(clock))
    assert counts == {"done": 1, "skipped": 1, "failed": 1}
    assert (out / "o__r__2.json").is_file() and not (out / "o__r__2.out" / "o__r__2.json").exists()          # the report is moved out of the row's folder
    assert not (out / "o__r__3.json").exists() and "exit 2" in (out / "o__r__3.error.txt").read_text() and "triage: boom" in (out / "o__r__3.error.txt").read_text()
    run = json.loads((out / "run.json").read_text())
    assert run["name"] == "old" and run["git_head"] == "abc123" and run["started"] == "t0" and run["ended"] == "t1" and run["options"]["model"] is False
    assert len([argv for argv in runner.argvs() if argv[0] == "bash"]) == 2
    # a rerun tries the failed row again, and keeps the first start
    fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner, now=lambda: "t2")
    assert json.loads((out / "run.json").read_text())["started"] == "t0"


def test_triage_all_refuses_to_add_to_a_folder_made_with_other_options_or_another_checkout(tmp_path):
    write_jsonl(tmp_path / "rows.jsonl", [{**triage_row(tmp_path), "id": "o/r#1"}])
    out = tmp_path / "out"
    runner = Runner(lambda argv, cwd: Done("", 2, "x"))
    fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner)
    fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "renamed", out, runner=runner)          # the same options and checkout: it goes on
    with pytest.raises(fresh.FreshError):
        fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "new" / "t", "old", out, runner=runner)
    with pytest.raises(fresh.FreshError):
        fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, seconds=900, runner=runner)
    with pytest.raises(fresh.FreshError):
        fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "old" / "t", "old", out, runner=runner, model={"port": 1, "name": "m", "record": tmp_path / "r.jsonl", "corpus": tmp_path / "c.jsonl"})
    code = fresh.main(["triage-all", "--rows", str(tmp_path / "rows.jsonl"), "--dawnr", str(tmp_path / "new" / "t"), "--name", "x", "--out", str(out), "--no-model"], runner=runner)
    assert code == 2


# ----- score -----

def decision_report(function, decision, *, used=False, model_error=None, parsed=None, reason="r", rule=None, overruled=None, gate="proved"):
    """A report row in the shape triage writes: `also`, `overruled`, `model_error` on every row, `taste` the checklist's result or None, `gate` with its outcome.
    `parsed` None means the model was not asked about this row."""
    taste = None if parsed is None else {"decision": decision, "answers": {}, "reason": "", "item": "C3", "nearest": [], "model": "qwen", "parsed": parsed}
    row = {"function": function, "decision": decision, "reason": reason, "rule": rule, "also": [], "overruled": overruled, "model_error": model_error, "taste": taste,
           "gate": {"outcome": gate}}
    return {"model": {"used": used, "name": "qwen" if used else None, "asked": 0}, "rows": [row]}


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


def score_files(tmp_path, rows, frame=None, checked=None, labels=None):
    if labels is None:          # the labels file agrees with every unmerged row
        labels = [(row["id"], row["label"]) for row in rows if row["stratum"] == "unmerged"]
    write_jsonl(tmp_path / "rows.jsonl", rows)
    write_jsonl(tmp_path / "frame.jsonl", frame or [])
    write_jsonl(tmp_path / "checked.jsonl", checked or [])
    write_jsonl(tmp_path / "labels.jsonl", [{"id": key, "label": value} for key, value in labels])
    (tmp_path / "work").mkdir(exist_ok=True)


def run_score(tmp_path, runs, accept=None):
    return fresh.score(tmp_path / "rows.jsonl", runs, tmp_path / "checked.jsonl", tmp_path / "frame.jsonl", tmp_path / "labels.jsonl", tmp_path / "work", accept)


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


@pytest.mark.parametrize("what", ["missing", "error", "failed_after_gate", "failed_before_gate", "model_error", "unparsed", "two_rows", "no_row", "bad_decision", "no_decision"])
def test_score_refuses_and_lists_the_ids(tmp_path, what, capsys):
    rows = small_rows(["useful", "not_useful"])
    score_files(tmp_path, rows)
    good, bad = rows[0]["id"], rows[1]["id"]
    entries = {good: decision_report("fn0", "show", used=True, parsed=True)}
    if what == "error":
        entries[bad] = decision_report("fn1", "show", used=True)
        (tmp_path / "run").mkdir()
        (tmp_path / "run" / f"{fresh.slug(bad)}.error.txt").write_text("exit 2", encoding="utf-8")
    elif what == "failed_after_gate":
        entries[bad] = decision_report("fn1", "unknown", used=True, reason="triage stopped on this row after the gate (X), so no decision was made")
    elif what == "failed_before_gate":
        entries[bad] = decision_report("fn1", "unknown", used=True, reason="triage failed on this row before the gate finished (X)")
    elif what == "model_error":
        entries[bad] = decision_report("fn1", "show", used=True, model_error="OSError: the server did not answer")
    elif what == "unparsed":          # a failed request is an empty reply: the checklist got no JSON object, and `unknown` counts as shown
        entries[bad] = decision_report("fn1", "unknown", used=True, parsed=False)
    elif what == "two_rows":
        report = decision_report("fn1", "show", used=True)
        report["rows"].append(dict(report["rows"][0]))
        entries[bad] = report
    elif what == "no_row":
        entries[bad] = decision_report("other", "show", used=True)
    elif what == "bad_decision":
        entries[bad] = decision_report("fn1", "maybe", used=True)
    elif what == "no_decision":
        report = decision_report("fn1", "show", used=True)
        del report["rows"][0]["decision"]
        entries[bad] = report
    write_run(tmp_path / "run", entries)
    with pytest.raises(fresh.ScoreRefused) as caught:
        run_score(tmp_path, {"new": tmp_path / "run"})
    assert [pr_id for _, pr_id, _ in caught.value.problems] == [bad]
    code = fresh.main(["score", "--rows", str(tmp_path / "rows.jsonl"), "--run", f"new={tmp_path / 'run'}", "--checked", str(tmp_path / "checked.jsonl"),
                       "--frame", str(tmp_path / "frame.jsonl"), "--labels", str(tmp_path / "labels.jsonl"), "--work", str(tmp_path / "work"), "--out", str(tmp_path / "score.json")])
    assert code == 1 and bad in capsys.readouterr().err and not (tmp_path / "score.json").exists()


def test_an_unparsed_reply_scores_only_in_a_run_that_used_the_model_and_is_not_refused_without_one(tmp_path):
    rows = small_rows(["useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show", used=False, parsed=False)})          # the model was not used: nothing was asked of it
    assert run_score(tmp_path, {"old": tmp_path / "run"})["runs"]["old"]["shown"] == 1
    write_run(tmp_path / "run2", {rows[0]["id"]: decision_report("fn0", "show", used=True)})          # the model was used, but R4 did not show this row: not asked
    assert run_score(tmp_path, {"new": tmp_path / "run2"})["runs"]["new"]["shown"] == 1
    write_run(tmp_path / "run3", {rows[0]["id"]: decision_report("fn0", "hold", used=True, parsed=True)})
    assert run_score(tmp_path, {"new": tmp_path / "run3"})["runs"]["new"]["held"] == 1


def test_accept_unparsed_scores_the_row_as_triage_decided_it_and_lists_it(tmp_path, capsys):
    rows = small_rows(["useful", "not_useful", "not_useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show", used=True, parsed=True), rows[1]["id"]: decision_report("fn1", "show", used=True, parsed=False),
                                 rows[2]["id"]: decision_report("fn2", "hold", used=True, parsed=True)})
    with pytest.raises(fresh.ScoreRefused):
        run_score(tmp_path, {"new": tmp_path / "run"})
    summary = run_score(tmp_path, {"new": tmp_path / "run"}, accept=[rows[1]["id"], "x/never#9"])
    assert summary["runs"]["new"]["shown"] == 2 and summary["accepted_unparsed"] == {"new": [rows[1]["id"]]} and summary["accepted_unparsed_not_used"] == ["x__never__9"]
    code = fresh.main(["score", "--rows", str(tmp_path / "rows.jsonl"), "--run", f"new={tmp_path / 'run'}", "--checked", str(tmp_path / "checked.jsonl"),
                       "--frame", str(tmp_path / "frame.jsonl"), "--labels", str(tmp_path / "labels.jsonl"), "--work", str(tmp_path / "work"), "--out", str(tmp_path / "score.json"),
                       "--accept-unparsed", f"{fresh.slug(rows[1]['id'])},{rows[0]['id']}", "--accept-unparsed", "x/never#9"])
    assert code == 0
    out = capsys.readouterr().out
    assert "accepted by hand: " + rows[1]["id"] in out and "matched no unparsed row: o__r0__0, x__never__9" in out
    assert json.loads((tmp_path / "score.json").read_text())["accepted_unparsed"] == {"new": [rows[1]["id"]]}
    # a model_error is never accepted
    write_run(tmp_path / "run", {rows[1]["id"]: decision_report("fn1", "show", used=True, model_error="OSError: x", parsed=False)})
    with pytest.raises(fresh.ScoreRefused):
        run_score(tmp_path, {"new": tmp_path / "run"}, accept=[rows[1]["id"]])


def test_gate_errors_are_counted_and_not_refused(tmp_path):
    rows = small_rows(["useful", "not_useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "unknown", gate="gate_error"), rows[1]["id"]: decision_report("fn1", "show")})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    assert summary["runs"]["new"]["gate_errors"] == 1 and summary["runs"]["new"]["shown"] == 2
    assert "gate_errors" in fresh.summary_table(summary)


def test_score_refuses_when_an_unmerged_label_differs_from_the_labels_file(tmp_path):
    rows = small_rows(["useful", "not_useful"])
    score_files(tmp_path, rows, labels=[(rows[1]["id"], "useful")])          # the labels file was edited after `table`
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show"), rows[1]["id"]: decision_report("fn1", "show")})
    with pytest.raises(fresh.ScoreRefused) as caught:
        run_score(tmp_path, {"new": tmp_path / "run"})
    assert caught.value.problems == [("rows", rows[1]["id"], "label differs from the labels file")]


def test_kept_rows_are_counted_by_head_verdict_and_a_head_complete_subset_is_scored(tmp_path):
    rows = small_rows(["useful", "useful", "not_useful", "not_useful"])
    for row, verdict in zip(rows, ("complete", "incomplete", "complete", "incomplete")):
        row["head_verdict"] = verdict
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {row["id"]: decision_report(row["function"], decision) for row, decision in zip(rows, ("show", "show", "hold", "show"))})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    assert summary["kept_by_head_verdict"] == {"complete": 2, "incomplete": 2}
    complete = summary["runs"]["new"]["head_complete"]
    assert (complete["n"], complete["useful"], complete["not_useful"], complete["shown"], complete["held"]) == (2, 1, 1, 1, 1)
    assert complete["unused_among_shown"] == 0 and complete["specificity"] == 1
    assert "verdict" not in complete and "checks" not in complete
    assert complete["baselines"]["show_all"]["unused_among_shown"] == 0.5 and complete["baselines"]["hide_all"]["sensitivity"] == 0
    text = fresh.summary_table(summary)
    assert "rows whose head verdict is complete (exploratory; the verdict above governs): n=2" in text and "show_all unused=0.500" in text


def test_wilson_intervals():
    low, high = fresh.wilson(0, 10)
    assert low == 0 and high == pytest.approx(3.8416 / 13.8416, abs=1e-4)
    low, high = fresh.wilson(5, 10)
    assert (low, high) == (pytest.approx(0.2366, abs=1e-3), pytest.approx(0.7634, abs=1e-3))
    assert fresh.wilson(10, 10)[1] == 1 and fresh.wilson(0, 0) is None
    measures = fresh.metrics([("useful", "show")] * 3 + [("not_useful", "show")] + [("not_useful", "hold")] * 2)
    assert measures["unused_among_shown_ci"] == fresh.wilson(1, 4) and measures["sensitivity_ci"] == fresh.wilson(3, 3) and measures["specificity_ci"] == fresh.wilson(2, 3)
    assert fresh.metrics([("useful", "hold")])["unused_among_shown_ci"] is None


def test_the_pass_rate_is_unbiased_only_when_the_passes_equal_the_quota():
    def records(reasons, quota):
        return [{"id": "x", "stratum": "merged", "reason": reason, "quota": quota} for reason in reasons]
    stopped = records(("ok", "fork", "ok", "fork", "ok"), 3)          # 3 passes in 5 checks, equal to the quota: the walk stopped there
    rate = fresh.pass_rates(stopped)["merged"]
    assert (rate["plain"], rate["unbiased"], rate["used"], rate["basis"]) == (0.6, 0.5, 0.5, "(k-1)/(n-1)")
    exhausted = records(("ok", "fork", "ok", "fork", "ok"), 4)          # 3 passes under a quota of 4: the frame ran out, so the plain share is right
    rate = fresh.pass_rates(exhausted)["merged"]
    assert (rate["plain"], rate["unbiased"], rate["used"], rate["basis"]) == (0.6, None, 0.6, "k/n")
    no_quota = [{"id": "x", "stratum": "merged", "reason": reason} for reason in ("ok", "fork", "ok")]          # no quota written: plain
    assert fresh.pass_rates(no_quota)["merged"]["basis"] == "k/n"
    assert fresh.pass_rates([])["merged"]["used"] is None


def test_a_check_github_would_not_answer_is_left_out_of_n_and_counted_beside_the_rate():
    records = [{"id": "x", "stratum": "merged", "reason": reason, "quota": 3} for reason in ("ok", "gh_error", "ok", "unavailable", "fork", "ok")]
    rate = fresh.pass_rates(records)["merged"]
    assert (rate["passed"], rate["checked"], rate["unanswered"]) == (3, 4, 2)
    assert (rate["plain"], rate["unbiased"]) == (0.75, pytest.approx(2 / 3))


def test_sample_writes_the_quota_into_each_record(tmp_path):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows(6, 6))
    fresh.sample(frame, 3, {"merged": 2, "unmerged": 3}, tmp_path / "out", runner=Runner(pr_handler(default_pull=pull_json(merged=True))), sleep=Sleeps())
    quotas = {record["stratum"]: record["quota"] for record in read_jsonl(tmp_path / "out" / "checked.jsonl")}
    assert quotas == {"merged": 2, "unmerged": 3}


def test_label_counts_and_a_cell_with_no_fetched_rows_are_printed(tmp_path):
    rows = small_rows(["useful"])
    merged = {"id": rows[0]["id"], "repo": "o/r0", "number": 0, "stratum": "merged"}
    unmerged = [{"id": f"u/u{n}#{n}", "repo": f"u/u{n}", "number": n, "stratum": "unmerged"} for n in range(1, 5)]
    checked = [{"id": merged["id"], "stratum": "merged", "reason": "ok", "row": merged}] + [{"id": row["id"], "stratum": "unmerged", "reason": "ok", "row": row} for row in unmerged]
    score_files(tmp_path, rows, frame=[{"id": "f#1", "stratum": "merged"}, {"id": "f#2", "stratum": "unmerged"}], checked=checked,
                labels=[(unmerged[0]["id"], "useful"), (unmerged[1]["id"], "not_useful"), (unmerged[2]["id"], "unclear")])          # the fourth has no label at all
    write_run(tmp_path / "run", {rows[0]["id"]: decision_report("fn0", "show")})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    assert summary["labels"] == {"merged": {"useful": 1, "not_useful": 0, "other": 0}, "unmerged": {"useful": 1, "not_useful": 1, "other": 2}}
    assert summary["estimate_inputs"]["unmerged_useful"]["frame_weight_without_fetched_rows"] is True
    text = fresh.summary_table(summary)
    assert "estimate cell unmerged_useful: the frame has its stratum, but no pull request of this cell was fetched" in text and "labels: " in text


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
    assert inputs["merged_useful"] == {"frame_count": 100, "pass_rate": 0.5, "pass_rate_plain": 0.5, "pass_rate_basis": "k/n", "unanswered_checks": 0, "label_share": 1.0, "sampled": 5, "fetched": 5,
                                       "kept": 4, "yield": 0.8, "weight": pytest.approx(40), "frame_weight_without_fetched_rows": False}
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
        if path == "rate_limit":
            return RATE_LIMIT_BODY % (5000, 0)
        if path == "repos/o/s/pulls/2":
            return json.dumps({"title": "T", "user": {"login": "a"}, "author_association": "NONE", "state": "closed", "merged": False, "body": "b"})
        return "[]"
    runner = Runner(handler)
    assert fresh.threads(tmp_path / "sample.jsonl", tmp_path / "out", runner=runner, sleep=Sleeps()) == {"written": 1, "skipped": 0, "stubs": 0}
    assert (tmp_path / "out" / "o__s__2.md").read_text().startswith("# T")
    paths = [argv[-1] for argv in runner.argvs()]
    assert paths == ["rate_limit", "repos/o/s/pulls/2", "repos/o/s/issues/2/comments", "repos/o/s/pulls/2/reviews", "repos/o/s/pulls/2/comments", "repos/o/s/issues/2/events"]
    assert fresh.threads(tmp_path / "sample.jsonl", tmp_path / "out", runner=runner, sleep=Sleeps()) == {"written": 0, "skipped": 1, "stubs": 0}


def test_threads_writes_a_stub_for_a_missing_or_failing_conversation_and_goes_on(tmp_path):
    write_jsonl(tmp_path / "sample.jsonl", [{"id": "o/a#1", "repo": "o/a", "number": 1, "stratum": "unmerged", "title": "Gone one"},
                                            {"id": "o/b#2", "repo": "o/b", "number": 2, "stratum": "unmerged", "title": "Blocked one"},
                                            {"id": "o/c#3", "repo": "o/c", "number": 3, "stratum": "unmerged", "title": "Fine one"}])

    def handler(argv, cwd):
        path = argv[-1]
        if path == "rate_limit":
            return RATE_LIMIT_BODY % (5000, 0)
        if path.startswith("repos/o/a/"):
            return Done("", 1, "gh: Not Found (HTTP 404)")
        if path.startswith("repos/o/b/"):
            return Done("", 1, "gh: Unavailable For Legal Reasons (HTTP 451)")
        if path == "repos/o/c/pulls/3":
            return json.dumps({"title": "Fine one", "user": {"login": "a"}, "author_association": "NONE", "state": "closed", "merged": False, "body": ""})
        return "[]"
    result = fresh.threads(tmp_path / "sample.jsonl", tmp_path / "out", runner=Runner(handler), sleep=Sleeps())
    assert result == {"written": 1, "skipped": 0, "stubs": 2}
    gone = (tmp_path / "out" / "o__a__1.md").read_text()
    blocked = (tmp_path / "out" / "o__b__2.md").read_text()
    assert "could not be read (unavailable)" in gone and "could not be read (gh_error)" in blocked and "451" in blocked and gone.startswith("# Gone one")
    assert (tmp_path / "out" / "o__c__3.md").read_text().startswith("# Fine one")


# ----- gh errors, bad names, resuming, the other collect marks -----

def test_a_github_error_after_the_retries_is_a_drop_and_the_sample_goes_on(tmp_path):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows(6, 0))

    def handler(argv, cwd):
        if argv[-1].startswith("repos/o/r2/") or argv[-1].startswith("repos/o/r3/"):
            return Done("", 1, "gh: HTTP 502 bad gateway")
        return pr_handler(default_pull=pull_json(merged=True))(argv, cwd)
    sleeps = Sleeps()
    runner = Runner(handler)
    counts = fresh.sample(frame, 3, {"merged": 4, "unmerged": 0}, tmp_path / "out", runner=runner, sleep=sleeps)
    checked = read_jsonl(tmp_path / "out" / "checked.jsonl")
    bad = [record for record in checked if record["reason"] == "gh_error"]
    assert counts["merged"]["passed"] == 4 and len(bad) == 2 and all("502" in record["detail"] for record in bad)
    assert sleeps.times.count(fresh.GH_BACKOFF) >= 2
    before = len(runner.calls)
    fresh.sample(frame, 3, {"merged": 4, "unmerged": 0}, tmp_path / "out", runner=runner, sleep=sleeps)          # a rerun does not ask them again
    assert len(runner.calls) == before
    summary = fresh.drop_counts(frame, checked, tmp_path / "nowork")
    assert summary["checked"] == {"gh_error": 2}


def test_a_repository_name_that_is_not_a_plain_name_is_dropped_as_bad_name(tmp_path):
    results = {(fresh.TERMS[0], "merged"): [item("good/name", 1), item("bad/na$me", 2), item("we ird/x", 3)]}
    runner = Runner(search_handler(results))
    fresh.collect("2026-11-02", "2026-11-02", tmp_path / "out", runner=runner, sleep=Sleeps())
    assert [row["id"] for row in read_jsonl(tmp_path / "out" / "frame.jsonl")] == ["good/name#1"]
    assert {row["id"]: row["reason"] for row in read_jsonl(tmp_path / "out" / "dropped.jsonl")} == {"bad/na$me#2": "bad_name"}


def test_collect_resumes_in_the_middle_of_a_query_without_a_duplicate(tmp_path):
    out = tmp_path / "out"
    first = fresh.hit_of(item("x/y", 9), fresh.TERMS[0], "merged", "2026-11-02")
    write_jsonl(out / "hits.jsonl", [first])          # the hits of this query were written, and the run stopped before the query was recorded
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): [item("x/y", 9), item("x/y", 10)]}))
    summary = fresh.collect("2026-11-02", "2026-11-02", out, runner=runner, sleep=Sleeps())
    assert sorted(row["id"] for row in read_jsonl(out / "frame.jsonl")) == ["x/y#10", "x/y#9"]
    assert [row["terms"] for row in read_jsonl(out / "frame.jsonl") if row["id"] == "x/y#9"] == [[fresh.TERMS[0]]]
    queries = read_jsonl(out / "queries.jsonl")
    assert len(queries) == len(fresh.STATES) * len(fresh.TERMS) and summary["asked_now"] == len(queries)


def test_collect_records_an_incomplete_result_and_counts_it(tmp_path):
    runner = Runner(search_handler({(fresh.TERMS[1], "unmerged"): [item("a/b", 1)]}, incomplete={(fresh.TERMS[1], "unmerged")}))
    summary = fresh.collect("2026-11-02", "2026-11-02", tmp_path / "out", runner=runner, sleep=Sleeps())
    flagged = [row for row in read_jsonl(tmp_path / "out" / "queries.jsonl") if row["incomplete"]]
    assert [(row["term"], row["state"]) for row in flagged] == [(fresh.TERMS[1], "unmerged")] and summary["incomplete"] == 1


def test_function_of_skips_keywords_and_type_words():
    assert fresh.function_of("int (*get_op(int k))(int)") == "get_op"
    assert fresh.function_of("static void (*signal(int s, void (*h)(int)))(int)") == "signal"
    assert fresh.function_of("if (x) foo(") == "foo"
    assert fresh.function_of("unsigned long sizeof_it(int)") == "sizeof_it"
    assert fresh.function_of("static inline const char *name_of(enum kind k)") == "name_of"
    assert fresh.function_of("struct s") is None and fresh.function_of("while (x)") is None


# ----- in WSL only: the sandbox and a real scan -----

BWRAP, CBMC_PATH = shutil.which("bwrap"), shutil.which("cbmc")
NATIVE_REASON = native_run.unavailable()
in_wsl = pytest.mark.skipif(sys.platform != "linux" or not BWRAP or not CBMC_PATH or not shutil.which("gcc") or bool(NATIVE_REASON),
                            reason=f"needs linux with bwrap, cbmc, gcc (WSL) and native jobs ({NATIVE_REASON or 'ready'})")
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


@needs_sandbox
def test_the_base_sandbox_cannot_see_the_head_tree_or_the_head_result(tmp_path):
    work = tmp_path / "work"
    folder = work / "o__r__1"
    for name in ("base", "head", "out-base", "out-head"):
        (folder / name).mkdir(parents=True)
    (folder / "head" / "secret.c").write_text("head", encoding="utf-8")
    (folder / "meta.json").write_text("{}", encoding="utf-8")
    for side, other in (("base", "head"), ("head", "base")):
        script = f"import os\nprint(os.path.exists('/w/{other}'), os.path.exists('/w/{side}'), os.path.exists('/w/meta.json'), os.path.exists('/out'))\nopen('/out/x','w').write('1')\n"
        argv = fresh.rebuild_command(work, tmp_path, "o__r__1", side)
        argv = argv[:argv.index("--")] + ["--", "python3", "-B", "-c", script]
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        assert done.returncode == 0, done.stderr
        assert done.stdout.split() == ["False", "True", "True", "True"], done.stdout          # the other side is not there; this side, meta and /out are
        assert (folder / f"out-{side}" / "x").is_file()          # the sandbox wrote into its own result folder (the other side's folder is not bound, so it was not touched by this run)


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


HAS_SOCAT = shutil.which("socat") is not None
needs_proxy = pytest.mark.skipif(sys.platform != "linux" or not BWRAP or not HAS_SOCAT, reason="needs linux with bwrap and socat (WSL)")


@needs_proxy
def test_the_proxy_reaches_one_server_outside_and_nothing_else(tmp_path):
    import glob
    import socket
    import time
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    (tmp_path / "www").mkdir()
    (tmp_path / "www" / "x").write_text("model says hi", encoding="utf-8")
    server = subprocess.Popen([sys.executable, "-m", "http.server", str(port), "--bind", "127.0.0.1", "-d", str(tmp_path / "www")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.1)
        other = port + 1 if port < 65000 else port - 1
        code = ("import urllib.request,socket\n"
                f"print(urllib.request.urlopen('http://127.0.0.1:{port}/x', timeout=5).read().decode())\n"
                "s = socket.socket(); s.settimeout(3)\n"
                f"try:\n s.connect(('127.0.0.1', {other}))\n print('reached other port')\nexcept OSError: print('other port refused')\n")
        before = set(glob.glob("/tmp/taste.*"))
        done = subprocess.run(fresh.sandbox_command([], ["python3", "-B", "-c", code], proxy=port, seconds=60), capture_output=True, text=True, timeout=90)
        assert done.returncode == 0, done.stderr
        assert done.stdout.splitlines() == ["model says hi", "other port refused"]
        assert set(glob.glob("/tmp/taste.*")) == before          # the socket folder was removed at exit
    finally:
        server.terminate()
        server.wait(timeout=10)


@in_wsl
def test_rebuild_table_triage_all_and_score_end_to_end_with_the_real_triage(tmp_path):
    here = Path(fresh.__file__).resolve().parent
    work = tmp_path / "work"
    folder = work / "o__r__1"
    for side, source in (("base", BASE_C), ("head", BASE_C.replace("i <= n", "i < n"))):
        (folder / side).mkdir(parents=True)
        (folder / side / "f.c").write_text(source, encoding="utf-8")
    meta = {"id": "o/r#1", "repo": "o/r", "number": 1, "base_sha": "a" * 40, "head_sha": "b" * 40, "file": "f.c", "function": "fill", "hunks": [], "commits": 1}
    (folder / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    assert fresh.run_rebuild(work, here, jobs=1, seconds=900) == {"done": 1}
    result = json.loads((folder / "result.json").read_text())
    assert result["status"] == "kept" and result["head_row"]["verdict"] in fresh.CLEAN_VERDICTS and not (folder / "out" / "result.json").exists()
    write_jsonl(tmp_path / "sample.jsonl", [{"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": "merged"}])
    write_jsonl(tmp_path / "labels.jsonl", [])
    assert fresh.table(tmp_path / "sample.jsonl", tmp_path / "labels.jsonl", work, tmp_path / "rows.jsonl")["kept"] == 1
    rows = read_jsonl(tmp_path / "rows.jsonl")
    assert rows[0]["head_verdict"] == result["head_row"]["verdict"] and rows[0]["function"] == "fill"
    out = tmp_path / "triage"
    counts = fresh.triage_all(tmp_path / "rows.jsonl", here, "new", out, seconds=900)
    assert counts == {"done": 1, "skipped": 0, "failed": 0}, (out / "o__r__1.error.txt").read_text() if (out / "o__r__1.error.txt").exists() else counts
    report = json.loads((out / "o__r__1.json").read_text())
    assert [row["function"] for row in report["rows"]] == ["fill"] and report["rows"][0]["decision"] in ("show", "unknown", "hold") and report["model"]["used"] is False
    write_jsonl(tmp_path / "frame.jsonl", [])
    write_jsonl(tmp_path / "checked.jsonl", [])
    summary = fresh.score(tmp_path / "rows.jsonl", {"new": out}, tmp_path / "checked.jsonl", tmp_path / "frame.jsonl", tmp_path / "labels.jsonl", work)
    assert summary["runs"]["new"]["n"] == 1 and summary["runs"]["new"]["verdict"] == "too_few" and summary["kept_by_head_verdict"] == {result["head_row"]["verdict"]: 1}


# ----- fix round 2 -----

def test_gh_does_not_retry_a_4xx_that_waiting_cannot_change():
    for said in ("gh: blocked (HTTP 451)", "gh: Unprocessable (HTTP 422)", "gh: Conflict (HTTP 409)", "gh: Forbidden (HTTP 403)"):
        sleeps, runner = Sleeps(), Runner(lambda argv, cwd, said=said: Done("", 1, said))
        with pytest.raises(fresh.GhError):
            fresh.gh_run(runner, ["x"], sleep=sleeps)
        assert sleeps.times == [] and len(runner.calls) == 1
    for said in ("gh: Too Many Requests (HTTP 429)", "gh: You have exceeded a secondary rate limit (HTTP 403)", "gh: bad gateway (HTTP 502)"):
        answers = [Done("", 1, said), Done("[1]")]
        sleeps = Sleeps()
        assert fresh.gh_run(Runner(lambda argv, cwd: answers.pop(0)), ["x"], sleep=sleeps) == "[1]" and sleeps.times == [fresh.GH_BACKOFF]


def test_a_451_is_a_gh_error_drop_at_once_and_a_5xx_waits_first(tmp_path):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows(3, 0))
    sleeps = Sleeps()
    runner = Runner(lambda argv, cwd: Done("", 1, "gh: blocked (HTTP 451)") if "r0/" in argv[-1] else pr_handler(default_pull=pull_json(merged=True))(argv, cwd))
    # the check before the first pull request reads the limit through the same handler
    fresh.sample(frame, 3, {"merged": 2, "unmerged": 0}, tmp_path / "out", runner=runner, sleep=sleeps)
    bad = [record for record in read_jsonl(tmp_path / "out" / "checked.jsonl") if record["reason"] == "gh_error"]
    assert len(bad) <= 1 and sleeps.times == []


def test_a_gh_error_at_the_files_call_is_a_gh_error_drop(tmp_path):
    def handler(argv, cwd):
        if argv[-1].endswith("/files"):
            return Done("", 1, "gh: server error (HTTP 502)")
        return json.dumps(pull_json(merged=True))
    row = {"id": "o/r#1", "repo": "o/r", "number": 1, "stratum": "merged", "url": "u"}
    sleeps = Sleeps()
    record = fresh.check_pr(Runner(handler), row, 3, 0, sleep=sleeps)
    assert record["reason"] == "gh_error" and "502" in record["detail"] and len(sleeps.times) == fresh.GH_TRIES - 1


def test_a_function_that_is_not_among_the_files_functions_is_changed_function_not_found(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, loads=[{"own": {"other"}, "functions": {"other": 0}}] * 3)
    result = run_pair(folder)
    assert (result["status"], result["reason"]) == ("dropped", "changed_function_not_found") and "f is not a function" in result["detail"]
    folder = make_pair(tmp_path / "again")
    Scripted(monkeypatch, loads=[ValueError("fatal error: x.h: No such file")] * 3)
    assert run_pair(folder)["reason"] == "does_not_preprocess"


def test_scan_pair_on_one_side_writes_that_sides_result_and_a_crash_is_that_sides_drop(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    Scripted(monkeypatch, scans=[candidate_row(True)])
    assert fresh.main(["scan-pair", "--side", "base", "--meta", str(folder / "meta.json"), "--out", str(folder / "result.json")]) == 0
    result = json.loads((folder / "result.json").read_text())
    assert (result["side"], result["status"], result["row"]["candidate"]) == ("base", "scanned", True) and (folder / "base" / "_dawnr_scan" / "scan.json").is_file()
    assert not (folder / "head" / "_dawnr_scan").exists()          # the other side is not touched
    Scripted(monkeypatch, scans=[RuntimeError("cbmc vanished\nmore")])
    assert fresh.main(["scan-pair", "--side", "head", "--meta", str(folder / "meta.json"), "--out", str(folder / "result.json")]) == 0
    result = json.loads((folder / "result.json").read_text())
    assert (result["side"], result["status"], result["reason"], result["detail"]) == ("head", "dropped", "scan_pair_error", "RuntimeError: cbmc vanished")


def test_a_model_run_gives_each_row_its_own_empty_record_folder_and_appends_its_calls(tmp_path):
    rows = [{**triage_row(tmp_path), "id": f"o/r#{n}"} for n in (1, 2, 3)]
    write_jsonl(tmp_path / "rows.jsonl", rows)
    out, record = tmp_path / "out", tmp_path / "rec" / "calls.jsonl"
    seen = []

    def handler(argv, cwd):
        if argv[:2] == ["git", "rev-parse"]:
            return "abc123\n"
        folder = Path(argv[argv.index("/r") - 1])
        assert folder.parent.parent == out and folder.name == "r" and list(folder.iterdir()) == []          # empty at the start, and not the shared record folder
        assert folder != record.parent
        key = argv[argv.index("--json") + 1]
        seen.append(folder)
        (folder / "calls.jsonl").write_text(json.dumps({"call": key}) + "\n", encoding="utf-8")
        if key.endswith("o__r__2.json"):
            return Done("", 3, "boom")          # a failed row's calls still count
        (folder.parent / Path(key).name).write_text("{}", encoding="utf-8")
        return Done("", 0)
    model = {"port": 8123, "name": "qwen", "record": record, "corpus": tmp_path / "c.jsonl"}
    counts = fresh.triage_all(tmp_path / "rows.jsonl", tmp_path / "new" / "t", "new", out, model=model, runner=Runner(handler))
    assert counts == {"done": 2, "skipped": 0, "failed": 1} and len(set(seen)) == 3
    assert [json.loads(line)["call"].rsplit("/", 1)[-1] for line in record.read_text().splitlines()] == ["o__r__1.json", "o__r__2.json", "o__r__3.json"]


def test_triage_all_refuses_a_folder_made_at_another_commit_of_the_same_path(tmp_path):
    write_jsonl(tmp_path / "rows.jsonl", [{**triage_row(tmp_path), "id": "o/r#1"}])
    out, t_dir = tmp_path / "out", tmp_path / "old" / "t"
    runner = Runner(lambda argv, cwd: Done("", 2, "x"))
    fresh.triage_all(tmp_path / "rows.jsonl", t_dir, "old", out, head="aaa", runner=runner)
    fresh.triage_all(tmp_path / "rows.jsonl", t_dir, "old", out, head="aaa", runner=runner)          # the same commit: it goes on
    with pytest.raises(fresh.FreshError, match="another commit"):
        fresh.triage_all(tmp_path / "rows.jsonl", t_dir, "old", out, head="bbb", runner=runner)
    unknown = tmp_path / "unknown"
    fresh.triage_all(tmp_path / "rows.jsonl", t_dir, "old", unknown, head="", runner=runner)          # a commit that is not known on either side does not refuse
    fresh.triage_all(tmp_path / "rows.jsonl", t_dir, "old", unknown, head="ccc", runner=runner)


def test_score_leaves_duplicates_out_of_fetched_and_prints_their_count(tmp_path):
    first = {"id": "m/m1#1", "repo": "m/m1", "number": 1, "stratum": "merged"}
    second = {"id": "m/m2#2", "repo": "m/m2", "number": 2, "stratum": "merged"}
    rows = [{"id": first["id"], "function": "fn0", "label": "useful", "stratum": "merged"}]
    checked = [{"id": row["id"], "stratum": "merged", "reason": "ok", "quota": 2, "row": row} for row in (first, second)]
    score_files(tmp_path, rows, [{"id": f"f#{n}", "stratum": "merged"} for n in range(4)], checked, [])
    write_jsonl(tmp_path / "rows.duplicates.jsonl", [{"id": second["id"], "duplicate_of": first["id"]}])
    for row in (first, second):
        folder = tmp_path / "work" / fresh.slug(row["id"])
        folder.mkdir(parents=True)
        (folder / "meta.json").write_text("{}", encoding="utf-8")
    write_run(tmp_path / "run", {first["id"]: decision_report("fn0", "show")})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    cell = summary["estimate_inputs"]["merged_useful"]
    assert (cell["sampled"], cell["fetched"], cell["kept"], cell["yield"]) == (2, 1, 1, 1.0) and summary["duplicates"] == 1
    assert "duplicates left out of the rows: 1" in fresh.summary_table(summary)


def test_the_summary_prints_the_upper_bound_beside_each_verdict_and_the_pass_rate_basis(tmp_path):
    rows = small_rows(["useful", "useful", "not_useful", "not_useful"])
    score_files(tmp_path, rows)
    write_run(tmp_path / "run", {row["id"]: decision_report(row["function"], decision) for row, decision in zip(rows, ("show", "show", "hold", "show"))})
    summary = run_score(tmp_path, {"new": tmp_path / "run"})
    text = fresh.summary_table(summary)
    upper = summary["runs"]["new"]["unused_among_shown_ci"][1]
    assert f"{summary['runs']['new']['verdict']} (unused upper bound {upper:.2f})" in text
    assert "estimate pass rates: merged_useful - by k/n" in text and "checks unanswered" in text
    assert "no estimate_interval" not in text


def test_a_hit_is_not_written_twice_when_collect_resumes_in_the_middle_of_a_query(tmp_path):
    out = tmp_path / "out"
    write_jsonl(out / "hits.jsonl", [fresh.hit_of(item("x/y", 9), fresh.TERMS[0], "merged", "2026-11-02")])
    runner = Runner(search_handler({(fresh.TERMS[0], "merged"): [item("x/y", 9), item("x/y", 10)]}))
    fresh.collect("2026-11-02", "2026-11-02", out, runner=runner, sleep=Sleeps())
    hits = [(row["term"], row["stratum"], row["day"], row["html_url"]) for row in read_jsonl(out / "hits.jsonl")]
    assert len(hits) == len(set(hits)) == 2


# ----- prepare policy v2 -----

def touch(root, relative, text=""):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_a_header_is_found_in_the_tree_and_its_folder_is_the_path_less_the_name(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "ldap/servers/slapd/slapi-private.h")
    touch(tree, "compat/sys/queue.h")
    touch(tree, "top.h")
    touch(tree, ".git/hooks/ignored.h")
    touch(tree, "_dawnr_scan/f/ignored2.h")
    touch(tree, "_dawnr_build/gen/generated.h")
    including = str(tree / "ldap" / "servers" / "slapd" / "csnpl.h")
    assert fresh.find_header(tree, "slapi-private.h", including, roots=()) == "ldap/servers/slapd"
    assert fresh.find_header(tree, "sys/queue.h", including, roots=()) == "compat"
    assert fresh.find_header(tree, "top.h", including, roots=()) == "."
    assert fresh.find_header(tree, "ignored.h", including, roots=()) is None and fresh.find_header(tree, "ignored2.h", including, roots=()) is None
    assert fresh.find_header(tree, "generated.h", including, roots=()) is None          # a build folder is never searched: see the P0 test below
    assert fresh.find_header(tree, "queue.h", including, roots=()) == "compat/sys"
    assert fresh.find_header(tree, "ue.h", including, roots=()) is None          # a match is the whole name or ends with "/NAME", not a tail of a file name
    assert fresh.find_header(tree, "absent.h", including, roots=()) is None


def test_a_header_is_found_in_a_system_root_only_when_the_tree_has_none(tmp_path):
    tree, first, second = tmp_path / "tree", tmp_path / "usr_include", tmp_path / "usr_lib"
    touch(tree, "src/f.c")
    touch(first, "net/if.h")
    touch(second, "sub/only_here.h")
    touch(tree, "mine/net/if.h")
    including = str(tree / "src" / "f.c")
    assert fresh.find_header(tree, "net/if.h", including, roots=(str(first), str(second))) == "mine"          # the tree first
    (tree / "mine" / "net" / "if.h").unlink()
    assert fresh.find_header(tree, "net/if.h", including, roots=(str(first), str(second))) == (first).as_posix()
    assert fresh.find_header(tree, "only_here.h", including, roots=(str(first), str(second))) == (second / "sub").as_posix()
    assert fresh.find_header(tree, "only_here.h", including, roots=(str(first), str(tmp_path / "no_such_root"))) is None
    assert fresh.SYSTEM_ROOTS == ("/usr/include", "/usr/local/include", "/usr/lib/x86_64-linux-gnu")


def test_the_choice_among_matches_is_most_shared_parts_then_shortest_then_first(tmp_path):
    tree = tmp_path / "tree"
    for relative in ("a/x/h.h", "b/y/h.h", "b/h.h"):
        touch(tree, relative)
    assert fresh.find_header(tree, "h.h", str(tree / "b" / "y" / "z.c"), roots=()) == "b/y"          # shares b/y
    assert fresh.find_header(tree, "h.h", str(tree / "b" / "z.c"), roots=()) == "b"          # b/y shares b, b shares b: the shorter path wins
    assert fresh.find_header(tree, "h.h", str(tree / "c" / "z.c"), roots=()) == "b"          # none shares: the shortest path
    other = tmp_path / "other"
    for relative in ("q/h.h", "p/h.h"):
        touch(other, relative)
    assert fresh.find_header(other, "h.h", str(other / "c" / "z.c"), roots=()) == "p"          # as short as each other: the first in sorted order


MISSING = "In file included from {path}:3:\n{path}:19:10: fatal error: {name}: No such file or directory\n   19 | #include \"{name}\"\ncompilation terminated.\n"


def preprocessor_failed(text="x"):
    return ValueError(f"the preprocessor failed: {text}")


def test_the_search_stops_when_the_same_name_comes_back_after_its_folder_was_added(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "src/f.c")
    touch(tree, "deps/pkg/h.h")
    calls, found = [], []

    def loader(source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        calls.append(list(includes))
        raise preprocessor_failed()
    with pytest.raises(ValueError) as caught:
        fresh.load_with_search(tree, "src/f.c", ["."], [], found, roots=(), loader=loader, stderr_of=lambda *a: MISSING.format(path=tree / "src" / "f.c", name="h.h"))
    assert len(calls) == 2 and calls[1] == [str(tree / "."), str(tree / "deps/pkg")] and found == [{"added": "deps/pkg", "for": "h.h"}]
    assert "fatal error: h.h: No such file or directory" in str(caught.value)


def test_the_search_stops_when_the_error_is_not_a_missing_header_or_the_header_is_not_found(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "src/f.c")
    calls = []

    def loader(*args, **kwargs):
        calls.append(1)
        raise preprocessor_failed()
    for stderr in ("src/f.c:3:2: error: #error \"no locking method selected\"\n", MISSING.format(path="src/f.c", name="absent.h"), ""):
        calls.clear()
        with pytest.raises(ValueError):
            fresh.load_with_search(tree, "src/f.c", ["."], [], [], roots=(), loader=loader, stderr_of=lambda *a, stderr=stderr: stderr)
        assert len(calls) == 1
    other = ValueError("some other failure")          # not the preprocessor's: raised as it is, without running it again
    with pytest.raises(ValueError, match="some other failure"):
        fresh.load_with_search(tree, "src/f.c", ["."], [], [], roots=(), loader=lambda *a, **k: (_ for _ in ()).throw(other), stderr_of=lambda *a: pytest.fail("not asked"))


def test_the_search_adds_at_most_64_folders_in_a_step(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "src/f.c")
    for number in range(80):
        touch(tree, f"d{number:02d}/h{number:02d}.h")
    found, calls = [], []

    def loader(source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        calls.append(len(includes))
        raise preprocessor_failed()
    with pytest.raises(ValueError):
        fresh.load_with_search(tree, "src/f.c", ["."], [], found, roots=(), loader=loader,
                               stderr_of=lambda source, includes, defines: MISSING.format(path=tree / "src" / "f.c", name=f"h{len(includes) - 1:02d}.h"))
    assert fresh.HEADER_FOLDER_CAP == 64 and len(found) == 64 and len(calls) == 65
    assert found[0] == {"added": "d00", "for": "h00.h"} and found[-1] == {"added": "d63", "for": "h63.h"}


def test_a_step_adds_the_folder_for_a_missing_header_logs_it_and_returns_it(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    tree = folder / "base"
    touch(tree, "deps/pkg/x.h")
    script = Scripted(monkeypatch, loads=[preprocessor_failed(), "ok"])
    monkeypatch.setattr(fresh, "preprocess_stderr", lambda source, includes, defines, *a, **k: MISSING.format(path=tree / "src" / "f.c", name="x.h"))
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: ""), log, roots=())
    assert step == "P0" and defines == [] and includes[-1] == "deps/pkg" and includes[:2] == [".", "src"]
    assert [call["includes"][-1] for call in script.load_calls] == [str(tree / "lib" / "include"), str(tree / "deps/pkg")]
    assert len(script.load_calls[1]["includes"]) == len(script.load_calls[0]["includes"]) + 1
    assert log[0]["header_search"] == [{"added": "deps/pkg", "for": "x.h"}] and log[0]["ok"] is True


def test_a_system_header_is_added_by_its_absolute_folder_and_triage_gets_it_as_is(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    tree = folder / "base"
    system = tmp_path / "usr"
    touch(system, "sub/sys_only.h")
    Scripted(monkeypatch, loads=[preprocessor_failed(), preprocessor_failed(), "ok"])
    monkeypatch.setattr(fresh, "preprocess_stderr", lambda *a, **k: MISSING.format(path=tree / "src" / "f.c", name="sys_only.h"))
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: ""), [], roots=(str(system),))
    assert step == "P0s" and includes[-1] == (system / "sub").as_posix()          # P0 looks in the tree only; P0s adds the system folder
    row = {**triage_row(tmp_path), "includes": ["src", "/usr/include/x86_64-linux-gnu"], "defines": ["A", "B=2"]}
    argv = fresh.triage_command(row, tmp_path / "t", tmp_path / "out")
    assert argv[argv.index("/dawnr/t/triage.py") + 3:argv.index("--source")] == ["-I", "/p/src", "-I", "/usr/include/x86_64-linux-gnu", "-D", "A", "-D", "B=2"]


def flags_database(tmp_path, entries):
    path = tmp_path / "compile_commands.json"
    path.write_text(json.dumps(entries), encoding="utf-8")
    return path


def test_compile_commands_arguments_and_command_give_the_same_flags(tmp_path):
    tree = tmp_path / "tree"
    build = tree / "_dawnr_build"
    arguments = ["/usr/bin/cc", "-I", "../include", "-I../src/x", "-isystem", "/opt/sys", "-iquote", "q", "-DPLAIN", "-D", "WITH=3", "-DNAME=a b", "-c", "-o", "f.o", "../src/f.c"]
    expected = {"includes": ["include", "src/x", Path("/opt/sys").as_posix() if os.path.isabs("/opt/sys") else "/opt/sys", "_dawnr_build/q"], "defines": ["PLAIN", "WITH=3", "NAME=a b"], "ignored": []}
    by_arguments = flags_database(tmp_path, [{"directory": str(build), "file": "../src/f.c", "arguments": arguments}])
    flags = fresh.database_flags(by_arguments, tree, "src/f.c")
    assert flags["includes"][:3] == ["_dawnr_build/q", "include", "src/x"] and len(flags["includes"]) == 4          # gcc's order: -iquote, -I, then -isystem
    assert flags["includes"][3].endswith("/opt/sys") and flags["defines"] == expected["defines"] and flags["ignored"] == []
    command = " ".join(["/usr/bin/cc", "-I", "../include", "-I../src/x", "-isystem", "/opt/sys", "-iquote", "q", "-DPLAIN", "-D", "WITH=3", "'-DNAME=a b'", "-c", "-o", "f.o", "../src/f.c"])
    by_command = flags_database(tmp_path, [{"directory": str(build), "file": "../src/f.c", "command": command}])
    assert fresh.database_flags(by_command, tree, "src/f.c") == flags


def test_a_relative_include_is_made_absolute_from_the_directory_and_written_relative_to_the_tree(tmp_path):
    tree = tmp_path / "tree"
    database = flags_database(tmp_path, [{"directory": str(tree / "sub" / "dir"), "file": "f.c", "arguments": ["gcc", "-I.", "-I..", "-Iinc", "-I", "../other", "-I" + str(tree / "abs"), "-c", "f.c"]}])
    assert fresh.database_flags(database, tree, "sub/dir/f.c")["includes"] == ["sub/dir", "sub", "sub/dir/inc", "sub/other", "abs"]
    outside = tmp_path / "elsewhere"
    database = flags_database(tmp_path, [{"directory": str(tree), "file": "f.c", "arguments": ["gcc", "-I" + str(outside), "f.c"]}])
    assert fresh.database_flags(database, tree, "f.c")["includes"] == [outside.as_posix()]


def test_include_and_u_cannot_be_passed_and_are_logged_as_ignored(tmp_path):
    tree = tmp_path / "tree"
    database = flags_database(tmp_path, [{"directory": str(tree), "file": "f.c",
                                          "arguments": ["gcc", "-include", "config.h", "-U", "NDEBUG", "-UOLD", "-DKEEP", "-isystem", "sys", "f.c"]}])
    assert fresh.database_flags(database, tree, "f.c") == {"includes": ["sys"], "defines": ["KEEP"], "ignored": ["-include config.h", "-U NDEBUG", "-UOLD"]}


def test_no_entry_for_the_file_or_a_bad_database_gives_none(tmp_path):
    tree = tmp_path / "tree"
    database = flags_database(tmp_path, [{"directory": str(tree), "file": "other.cpp", "arguments": ["g++", "-DX", "other.cpp"]}, "junk", {"directory": "d"}])
    assert fresh.database_flags(database, tree, "f.c") is None          # no entry, and no other .c file to borrow from
    assert fresh.database_flags(flags_database(tmp_path, [{"directory": str(tree), "file": "other.c", "arguments": ["gcc", "-DX", "other.c"]}]), tree, "f.c", borrow=False) is None
    (tmp_path / "bad.json").write_text("{not json", encoding="utf-8")
    assert fresh.database_flags(tmp_path / "bad.json", tree, "f.c") is None and fresh.database_flags(tmp_path / "none.json", tree, "f.c") is None


def dry_run(tree, *lines):
    return "\n".join(line.replace("TREE", Path(tree).as_posix()) for line in lines) + "\n"


def test_the_make_dry_run_takes_the_first_compile_line_for_the_file_inside_entering_directory(tmp_path):
    tree = tmp_path / "tree"
    output = dry_run(tree, "make: Entering directory 'TREE'", "echo hi", "make[1]: Entering directory 'TREE/lib'",
                     "gcc -c -DONLY_LIB -o other.o other.c", "make[1]: Leaving directory 'TREE/lib'",
                     "make[1]: Entering directory 'TREE/src'", "gcc -DFOO=1 -I../include -Iinc -I. -c -o f.o f.c", "gcc -DSECOND -c f.c", "make[1]: Leaving directory 'TREE/src'",
                     "make: Leaving directory 'TREE'")
    flags = fresh.make_flags(output, tree, "src/f.c")
    assert flags == {"includes": ["include", "src/inc", "src"], "defines": ["FOO=1"], "ignored": []}


def test_the_make_dry_run_takes_a_relative_path_a_cd_in_the_line_and_any_c_compiler_name(tmp_path):
    tree = tmp_path / "tree"
    assert fresh.make_flags("cc -DA -c src/f.c\n", tree, "src/f.c")["defines"] == ["A"]          # run in the tree itself, the file named from there
    assert fresh.make_flags("cd src && gcc -DB -c f.c\n", tree, "src/f.c")["defines"] == ["B"]
    assert fresh.make_flags("echo x; (cd src && clang -DC -c f.c)\n", tree, "src/f.c")["defines"] == ["C"]
    assert fresh.make_flags("/opt/bin/arm-none-eabi-gcc -DD -mcpu=cortex-m4 -c src/f.c\n", tree, "src/f.c")["defines"] == ["D"]
    assert fresh.make_flags("x86_64-linux-gnu-gcc -DE '-DQ=\"a b\"' -c src/f.c\n", tree, "src/f.c")["defines"] == ["E", 'Q="a b"']
    assert fresh.make_flags("g++ -DF -c src/f.c\n", tree, "src/f.c") is None          # not a C compiler by the rule
    assert fresh.make_flags("ld -o f src/f.c\n", tree, "src/f.c") is None


def test_the_make_dry_run_skips_a_line_for_another_file_and_gives_none_when_no_line_names_the_file(tmp_path):
    tree = tmp_path / "tree"
    output = dry_run(tree, "make: Entering directory 'TREE'", "gcc -DOTHER -c src/g.c", "gcc -DNOTHERE -c elsewhere/f.c", "gcc -c -DNO_SUCH_FILE src/ff.c")
    assert fresh.make_flags(output, tree, "src/f.c", borrow=False) is None
    assert fresh.make_flags("", tree, "src/f.c") is None
    stats = {}
    assert fresh.make_flags("gcc -c 'unbalanced\ngcc -DOK -c src/f.c\n", tree, "src/f.c", stats)["defines"] == ["OK"] and stats == {"unparsed": 1}


def test_p1_reads_the_compile_command_and_puts_its_flags_before_the_build_folders_and_p0(tmp_path, monkeypatch):
    folder = make_pair(tmp_path, cmake=True)
    tree = folder / "base"

    def handler(argv, cwd):
        assert argv == CMAKE_COMMAND
        touch(tree, "_dawnr_build/gen/config.h")
        (tree / "_dawnr_build" / "compile_commands.json").write_text(json.dumps([{"directory": str(tree / "_dawnr_build"), "file": "../src/f.c", "arguments":
                                                                                  ["cc", "-I../third", "-DUSE_IT=1", "-include", "pre.h", "-c", "../src/f.c"]}]), encoding="utf-8")
        return Done("", 0)
    script = Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(handler), log)
    assert step == "P1" and defines == ["USE_IT=1"] and includes[:3] == ["third", "_dawnr_build", "_dawnr_build/gen"]
    assert script.load_calls[1]["defines"] == ["USE_IT=1"] and script.load_calls[0]["defines"] == []
    assert log[1]["defines"] == ["USE_IT=1"] and log[1]["ignored"] == ["-include pre.h"] and log[1]["note"] is None and log[1]["prepare"] == "exit 0"


def test_p1m_runs_meson_into_a_clean_build_folder_and_reads_the_same_database(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    tree = folder / "base"
    touch(tree, "meson.build")
    touch(tree, "_dawnr_build/left_by_p1.txt")

    def handler(argv, cwd):
        assert argv == ["meson", "setup", "_dawnr_build", "--buildtype=debug"] and not (tree / "_dawnr_build" / "left_by_p1.txt").exists()
        touch(tree, "_dawnr_build/compile_commands.json", json.dumps([{"directory": str(tree / "_dawnr_build"), "file": "../src/f.c", "arguments": ["cc", "-DMESON", "../src/f.c"]}]))
        return Done("", 0)
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(handler), [])
    assert step == "P1m" and defines == ["MESON"]


def test_p2_runs_autoreconf_only_without_configure_then_the_make_dry_run_and_p3_does_not_follow(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    tree = folder / "base"
    touch(tree, "configure.ac")
    touch(tree, "Makefile.in")

    def handler(argv, cwd):
        if argv[0] == "autoreconf":
            touch(tree, "configure")
        if argv == ["sh", "./configure"]:
            touch(tree, "Makefile")
        if argv[0] == "make":
            return Done(dry_run(tree, "make: Entering directory 'TREE'", "gcc -DFROM_MAKE -Iconf -c src/f.c"), 0)
        return Done("", 0)
    runner = Runner(handler)
    script = Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", runner, log)
    assert step == "P2" and defines == ["FROM_MAKE"] and includes[0] == "conf"
    assert runner.argvs() == [["autoreconf", "-fi"], ["sh", "./configure"], ["make", "-n", "-B", "-k", "-w"]]          # one make run: P3 does not follow P2
    assert [entry["step"] for entry in log] == ["P0", "P2"] and log[1]["prepare"] == "autoreconf: exit 0; sh: exit 0"
    runner = Runner(handler)
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", runner, [])          # configure is there now: no autoreconf
    assert runner.argvs()[0] == ["sh", "./configure"]


def test_p3_runs_the_make_dry_run_alone_and_a_missing_line_uses_p0_with_a_note(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    tree = folder / "base"
    touch(tree, "Makefile")
    runner = Runner(lambda argv, cwd: Done("make: Nothing to be done\n", 0))
    script = Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", runner, log)
    assert step == "P3" and runner.argvs() == [["make", "-n", "-B", "-k", "-w"]] and defines == []
    assert log[1]["note"] == "no compile command for the file" and log[1]["make"] == "exit 0"
    assert includes_relative(script.load_calls[1], tree) == [".", "src", "include", "lib", "lib/include"]


def test_a_make_dry_run_that_times_out_or_is_cut_is_the_steps_outcome(tmp_path, monkeypatch):
    tree = make_pair(tmp_path) / "base"
    touch(tree, "Makefile")
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: subprocess.TimeoutExpired(argv, 120)), log)
    assert log[1]["make"] == "timeout after 120 seconds" and log[1]["note"] == "no compile command for the file" and fresh.MAKE_SECONDS == 120
    big = "x" * (fresh.MAKE_OUTPUT_BYTES + 10) + "\ngcc -DLATE -c src/f.c\n"
    assert fresh.make_flags(big[:fresh.MAKE_OUTPUT_BYTES], tree, "src/f.c") is None


def test_the_decisive_line_is_the_first_with_error_else_the_first_line():
    assert fresh.decisive_line("In file included from a.c:3:\nb.h:19:10: fatal error: x.h: No such file or directory\nerror: later") == "b.h:19:10: fatal error: x.h: No such file or directory"
    assert fresh.decisive_line("\n\nfirst\nsecond") == "first" and fresh.decisive_line("") == ""
    assert fresh.decisive_line("note\n" + "y" * 400 + " error: z", width=50) == "y" * 50


def test_the_step_log_and_the_drop_detail_keep_the_decisive_line(tmp_path, monkeypatch):
    folder = make_pair(tmp_path)
    message = "the preprocessor failed: In file included from f.c:2:\nlock_ops.h:298:2: error: #error \"no locking method selected\"\n"
    Scripted(monkeypatch, loads=[ValueError(message)] * 2)
    monkeypatch.setattr(fresh, "preprocess_stderr", lambda *a, **k: "")
    log = []
    with pytest.raises(fresh.Unprepared) as caught:
        fresh.prepare_unit(folder / "base", "src/f.c", "f", Runner(lambda argv, cwd: ""), log)
    assert log[0]["error"] == caught.value.args[0]
    assert "error: #error" in log[0]["error"] and "In file included" not in log[0]["error"]
    folder = make_pair(tmp_path / "again")
    Scripted(monkeypatch, loads=[ValueError(message)] * 2)
    result = run_pair(folder)
    assert result["reason"] == "does_not_preprocess" and "error: #error" in result["detail"] and "In file included" not in result["detail"]
    Scripted(monkeypatch, drafts=[RuntimeError("Traceback noise\nreal error: the thing")])
    refused = run_pair(make_pair(tmp_path / "third"))
    assert refused["reason"] == "draft_refused" and refused["detail"] == "real error: the thing"


RATE_LIMIT_BODY = '{"resources": {"core": {"limit": 5000, "remaining": %d, "reset": %d}}}'


def test_a_primary_rate_limit_waits_for_the_reset_and_does_not_count_a_try(capsys):
    answers = [Done("", 1, "gh: API rate limit exceeded for user ID 1. (HTTP 403)"), Done(RATE_LIMIT_BODY % (0, 5000)),
               Done("", 1, "gh: API rate limit exceeded (HTTP 429)"), Done(RATE_LIMIT_BODY % (0, 5600)),
               Done("", 1, "gh: bad gateway (HTTP 502)"), Done("", 1, "gh: bad gateway (HTTP 502)"), Done("", 1, "gh: bad gateway (HTTP 502)"), Done("[1]")]
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0)), Sleeps()
    assert fresh.gh_run(runner, ["x"], sleeps, lambda: 4900) == "[1]"          # two waits, three failures, then success: the waits were not tries
    assert sleeps.times == [110, 710, fresh.GH_BACKOFF, 2 * fresh.GH_BACKOFF, 3 * fresh.GH_BACKOFF]
    assert [argv for argv in runner.argvs() if argv[-1] == "rate_limit"] == [["gh", "api", "rate_limit"]] * 2
    err = capsys.readouterr().err
    assert err.count("waiting") == 2 and "API rate limit exceeded" in err


def test_a_primary_rate_limit_wait_is_at_most_3700_seconds_and_three_waits_for_a_call(capsys):
    limited = Done("", 1, "gh: API rate limit exceeded (HTTP 403)")
    far = Done(RATE_LIMIT_BODY % (0, 10 ** 9))
    answers = [limited, far] * 3
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0) if answers else Done("", 1, "gh: API rate limit exceeded (HTTP 403)")), Sleeps()
    with pytest.raises(fresh.GhError):
        fresh.gh_run(runner, ["x"], sleeps, lambda: 0)
    waits = [seconds for seconds in sleeps.times if seconds == 3700]
    assert len(waits) == fresh.GH_RATE_WAITS == 3          # the fourth is a try like any other, so the backoff follows
    assert sleeps.times[3:] == [fresh.GH_BACKOFF, 2 * fresh.GH_BACKOFF, 3 * fresh.GH_BACKOFF]
    assert capsys.readouterr().err.count("waiting") == 3


def test_a_secondary_limit_keeps_the_backoff_and_reads_no_rate_limit():
    answers = [Done("", 1, "gh: You have exceeded a secondary rate limit. (HTTP 403)"), Done("[2]")]
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0)), Sleeps()
    assert fresh.gh_run(runner, ["x"], sleeps, lambda: 0) == "[2]" and sleeps.times == [fresh.GH_BACKOFF] and ["gh", "api", "rate_limit"] not in runner.argvs()


def test_an_unreadable_rate_limit_waits_a_fixed_time(capsys):
    answers = [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done("", 1, "boom"), Done("[3]")]
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0)), Sleeps()
    assert fresh.gh_run(runner, ["x"], sleeps, lambda: 0) == "[3]" and sleeps.times == [fresh.RATE_WAIT_UNKNOWN]


def test_the_periodic_check_sleeps_only_when_fewer_than_400_calls_are_left(capsys):
    remaining = {"value": 399}
    runner = Runner(lambda argv, cwd: Done(RATE_LIMIT_BODY % (remaining["value"], 2000)))
    sleeps = Sleeps()
    watch = fresh.RateWatch(runner, sleeps, lambda: 1000)
    watch.before_next()          # before the first of a run
    assert runner.argvs() == [["gh", "api", "rate_limit"]] and sleeps.times == [1010]
    assert "399 calls left" in capsys.readouterr().err
    remaining["value"] = 400
    for _ in range(99):
        watch.before_next()
    assert len(runner.calls) == 1          # none until 100 are asked
    watch.before_next()          # before the 101st
    assert len(runner.calls) == 2 and sleeps.times == [1010]          # 400 left: no sleep
    remaining["value"] = 5
    for _ in range(100):
        watch.before_next()
    assert len(runner.calls) == 3 and sleeps.times == [1010, 1010]


def test_sample_reads_the_limit_every_hundred_and_threads_does_too(tmp_path, capsys):
    frame = tmp_path / "frame.jsonl"
    write_jsonl(frame, frame_rows(130, 0))
    inner = pr_handler(default_pull=pull_json(merged=True))

    def handler(argv, cwd):
        if argv[-1] == "rate_limit":
            return RATE_LIMIT_BODY % (50, 3000)
        return inner(argv, cwd)
    sleeps, runner = Sleeps(), Runner(handler)
    fresh.sample(frame, 3, {"merged": 120, "unmerged": 0}, tmp_path / "out", runner=runner, sleep=sleeps, clock=lambda: 2000)
    assert [argv for argv in runner.argvs() if argv[-1] == "rate_limit"] == [["gh", "api", "rate_limit"]] * 2          # before the first, and before the 101st
    assert runner.argvs()[0] == ["gh", "api", "rate_limit"] and sleeps.times == [1010, 1010]
    rows = [{"id": f"o/r{n}#{n}", "repo": f"o/r{n}", "number": n, "stratum": "unmerged", "title": "t"} for n in range(102)]
    write_jsonl(tmp_path / "sample.jsonl", rows)
    seen = []

    def thread_handler(argv, cwd):
        seen.append(argv[-1])
        if argv[-1] == "rate_limit":
            return RATE_LIMIT_BODY % (10, 5000)
        return json.dumps(pull_json(merged=False)) if re.fullmatch(r"repos/[^/]+/[^/]+/pulls/\d+", argv[-1]) else "[]"
    sleeps = Sleeps()
    counts = fresh.threads(tmp_path / "sample.jsonl", tmp_path / "threads", runner=Runner(thread_handler), sleep=sleeps, clock=lambda: 4000)
    assert counts["written"] == 102 and seen[0] == "rate_limit" and seen.count("rate_limit") == 2 and sleeps.times == [1010, 1010]


needs_gcc = pytest.mark.skipif(bool(NATIVE_REASON), reason=NATIVE_REASON or "native execution is ready")


@needs_gcc
def test_a_real_tree_preprocesses_with_a_header_found_by_the_search_and_a_define_from_compile_commands(tmp_path):
    folder = tmp_path / "pair"
    tree = folder / "base"
    touch(tree, "CMakeLists.txt", "project(x)\n")
    touch(tree, "deps/pkg/mylib.h", "#define LIMIT 7\nint helper(int);\n")
    touch(tree, "src/f.c", '#include "mylib.h"\n#ifndef USE_IT\n#error "USE_IT is not defined"\n#endif\nint f(int n) { return n < LIMIT ? n : helper(n); }\n')
    log = []

    def handler(argv, cwd):
        assert argv == CMAKE_COMMAND
        touch(tree, "_dawnr_build/compile_commands.json", json.dumps([{"directory": str(tree / "_dawnr_build"), "command": f"cc -DUSE_IT=1 -c ../src/f.c", "file": "../src/f.c"}]))
        return Done("", 0)
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(handler), log)
    assert step == "P1" and defines == ["USE_IT=1"] and "deps/pkg" in includes and "f" in unit["own"]
    assert log[0]["ok"] is False and "error: #error" in log[0]["error"] and log[0]["header_search"] == [{"added": "deps/pkg", "for": "mylib.h"}]
    assert log[1]["ok"] is True and log[1]["header_search"] == [{"added": "deps/pkg", "for": "mylib.h"}]


# ----- prepare policy v2, fix round 1 -----

def test_a_dry_run_line_that_ends_in_a_backslash_is_joined_to_the_next_one(tmp_path):
    tree = tmp_path / "tree"
    automake = dry_run(tree, "make: Entering directory 'TREE'", "gcc -DHAVE_CONFIG_H -I. -c -o f.o src/f.c &&\\", "mv -f .deps/f.Tpo .deps/f.Po")
    assert fresh.make_flags(automake, tree, "src/f.c", borrow=False) == {"includes": ["."], "defines": ["HAVE_CONFIG_H"], "ignored": []}
    split_arguments = dry_run(tree, "make: Entering directory 'TREE'", "gcc -DX -I. \\", "  -c -o f.o src/f.c &&\\", "mv -f f.Tpo f.Po")
    assert fresh.make_flags(split_arguments, tree, "src/f.c", borrow=False)["defines"] == ["X"]          # the file name is on the next line
    assert fresh.make_flags("gcc -DEND -c src/f.c &&\\", tree, "src/f.c", borrow=False)["defines"] == ["END"]          # a backslash at the very end
    assert fresh.make_flags("gcc -DCRLF \\\r\n -c src/f.c\r\n", tree, "src/f.c", borrow=False)["defines"] == ["CRLF"]
    assert fresh.logical_lines("a \\\nb\nc") == ["a b", "c"]
    assert fresh.split_line("gcc -DX \\") == ["gcc", "-DX"] and fresh.split_line("gcc 'open") is None


def test_a_dry_run_line_that_cannot_be_split_is_counted_in_the_step_entry(tmp_path, monkeypatch):
    tree = make_pair(tmp_path) / "base"
    touch(tree, "Makefile")
    output = "gcc -DBAD '-c src/f.c\ngcc -DBAD2 \"x\ngcc -DGOOD -c src/f.c\n"
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: Done(output, 0)), log)
    assert defines == ["GOOD"] and log[1]["unparsed_lines"] == 2 and log[0]["unparsed_lines"] == 0


def test_a_wrapper_before_the_compiler_is_taken_off(tmp_path):
    tree = tmp_path / "tree"
    cases = ["/bin/bash ../libtool --tag=CC --mode=compile gcc -DW -c -o f.lo src/f.c", "sh ./libtool --mode=compile --tag=CC gcc -DW -c src/f.c",
             "libtool --tag=CC --mode=compile ccache gcc -DW -c src/f.c", "ccache gcc -DW -c src/f.c", "distcc /usr/bin/gcc -DW -c src/f.c",
             "/bin/bash ../libtool --mode=compile gcc -DW -MT f.lo -MD -c src/f.c -fPIC && mv -f .deps/f.Tpo .deps/f.Plo"]
    for line in cases:
        assert fresh.make_flags(line + "\n", tree, "src/f.c", borrow=False)["defines"] == ["W"], line
    for line in ("libtool --mode=link gcc -o x f.o src/f.c", "bash -c 'gcc -DNO -c src/f.c'", "sh configure gcc -c src/f.c", "ccache"):
        assert fresh.make_flags(line + "\n", tree, "src/f.c", borrow=False) is None, line
    assert fresh.compiler_words(["ccache", "gcc", "-c"]) == ["gcc", "-c"] and fresh.compiler_words([]) is None


def test_includes_are_in_gccs_search_order(tmp_path):
    tree = tmp_path / "tree"
    flags = fresh.compile_flags(["gcc", "-isystem", "s1", "-I", "i1", "-iquote", "q1", "-Is2x", "-isystem", "s2", "-iquote", "q2", "-Ii2", "-c", "f.c"], tree, tree)
    assert flags["includes"] == ["q1", "q2", "i1", "s2x", "i2", "s1", "s2"]


def search_body(core_remaining, core_reset, search_remaining, search_reset):
    return json.dumps({"resources": {"core": {"remaining": core_remaining, "reset": core_reset}, "search": {"remaining": search_remaining, "reset": search_reset}}})


def test_a_search_call_waits_for_the_search_limits_reset_not_the_cores(capsys):
    answers = [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done(search_body(4000, 1000 + 3000, 0, 1000 + 60)), Done('{"items": []}')]
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0)), Sleeps()
    assert fresh.gh_run(runner, ["-X", "GET", "search/issues", "-f", "q=x"], sleeps, lambda: 1000) == '{"items": []}'
    assert sleeps.times == [70]          # the search reset plus 10 seconds, not the core's
    answers = [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done(search_body(0, 1000 + 3000, 25, 1000 + 60)), Done("[1]")]
    sleeps = Sleeps()
    assert fresh.gh_run(Runner(lambda argv, cwd: answers.pop(0)), ["repos/o/r/pulls/1"], sleeps, lambda: 1000) == "[1]"
    assert sleeps.times == [3010]          # a core call reads the core's reset
    assert fresh.limit_resource(["--paginate", "search/issues"]) == "search" and fresh.limit_resource(["repos/o/search/issues"]) == "core"


def test_the_words_with_calls_left_are_a_secondary_limit_and_keep_the_backoff(capsys):
    answers = [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done(search_body(4000, 5000, 12, 1060)), Done("[4]")]
    runner, sleeps = Runner(lambda argv, cwd: answers.pop(0)), Sleeps()
    assert fresh.gh_run(runner, ["-X", "GET", "search/issues"], sleeps, lambda: 1000) == "[4]"
    assert sleeps.times == [fresh.GH_BACKOFF] and "waiting" not in capsys.readouterr().err
    answers = [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done(search_body(7, 5000, 30, 1060))] + [Done("", 1, "gh: API rate limit exceeded (HTTP 403)"), Done(search_body(7, 5000, 30, 1060))] * 3
    sleeps = Sleeps()
    with pytest.raises(fresh.GhError):
        fresh.gh_run(Runner(lambda argv, cwd: answers.pop(0)), ["repos/o/r/pulls/1"], sleeps, lambda: 1000)
    assert sleeps.times == [fresh.GH_BACKOFF, 2 * fresh.GH_BACKOFF, 3 * fresh.GH_BACKOFF]          # four tries, each with calls left: only the backoff


def test_the_dry_run_is_cut_at_the_last_newline_before_8_mb_and_the_entry_says_so(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "Makefile")
    junk = "y" * (fresh.MAKE_OUTPUT_BYTES + 10)
    early = f"make: Entering directory '{tree.as_posix()}'\ngcc -DEARLY -c src/f.c\n"
    entry = {}
    flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: Done(early + junk + "\ngcc -DLATE -c src/g.c\ngcc -DLATE2 -c src/f.c\n", 0)), entry)
    assert flags["defines"] == ["EARLY"] and entry["make"] == "exit 0; output cut at 8 MB"          # the line before the cut is read, the one after is not
    entry = {}
    flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: Done(junk + "\ngcc -DLATE -c src/f.c\n", 0)), entry)
    assert flags["defines"] == [] and entry["note"] == "no compile command for the file" and "output cut at 8 MB" in entry["make"]
    entry = {}
    fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: Done("gcc -DOK -c src/f.c\n", 0)), entry)
    assert entry["make"] == "exit 0"


def test_a_dry_run_that_times_out_gives_the_output_it_had_written(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "Makefile")
    line = "gcc -DPARTIAL -c src/f.c\n"
    for partial in (line.encode(), line):
        entry = {}
        flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd, partial=partial: subprocess.TimeoutExpired(argv, 120, output=partial)), entry)
        assert flags["defines"] == ["PARTIAL"] and entry["make"] == "timeout after 120 seconds, partial output used"
    entry = {}
    flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: subprocess.TimeoutExpired(argv, 120)), entry)
    assert entry["make"] == "timeout after 120 seconds" and entry["note"] == "no compile command for the file"


def test_the_head_step_includes_and_defines_are_kept_and_a_difference_is_flagged(tmp_path):
    meta = {"id": "o/r#1", "function": "f", "file": "f.c"}
    base = {**side_json("base", candidate=True), "step": "P1", "includes": [".", "src"], "defines": ["A"]}
    same = {**side_json("head", candidate=False), "step": "P1", "includes": [".", "src"], "defines": ["A"]}
    result = fresh.join_pair(meta, base, same)
    assert result["status"] == "kept" and result["prepare_differs"] is False
    assert (result["head_step"], result["head_includes"], result["head_defines"]) == ("P1", [".", "src"], ["A"])
    for change in ({"step": "P0"}, {"includes": ["."]}, {"defines": ["B"]}):
        result = fresh.join_pair(meta, base, {**same, **change})
        assert result["prepare_differs"] is True and result["status"] == "kept"
    assert fresh.join_pair(meta, base, None)["prepare_differs"] is False


def test_table_copies_prepare_differs_into_the_row(tmp_path):
    work = tmp_path / "work"
    write_jsonl(tmp_path / "sample.jsonl", [{"id": "o/m#1", "repo": "o/m", "number": 1, "stratum": "merged"}])
    write_jsonl(tmp_path / "labels.jsonl", [])
    write_pair_result(work, "o/m#1", "kept")
    result_file = work / "o__m__1" / "result.json"
    result_file.write_text(json.dumps({**json.loads(result_file.read_text()), "prepare_differs": True}), encoding="utf-8")
    fresh.table(tmp_path / "sample.jsonl", tmp_path / "labels.jsonl", work, tmp_path / "rows.jsonl")
    assert read_jsonl(tmp_path / "rows.jsonl")[0]["prepare_differs"] is True


def test_the_closest_command_is_chosen_by_shared_folders_then_stem_then_shortest_then_sorted():
    def pick(file, *paths):
        chosen = fresh.closest_command([(path, ["gcc"], "d") for path in paths], file)
        return None if chosen is None else chosen[0]
    assert pick("src/a/f.c", "src/b/y.c", "src/a/x.c", "lib/f.c") == "src/a/x.c"          # shares src/a
    assert pick("src/a/f.c", "src/a/x.c", "src/a/sub/f.c") == "src/a/sub/f.c"          # the same name without its extension beats a shorter path
    assert pick("src/a/f.c", "src/a/yy.c", "src/a/x.c") == "src/a/x.c"          # the shortest path
    assert pick("src/a/f.c", "src/a/q.c", "src/a/p.c") == "src/a/p.c"          # the first in sorted order
    assert pick("src/a/f.c", "src/a/f.cc", "src/a/f.h", "src/a/f.cpp", "elsewhere.c") == "elsewhere.c"          # only .c files
    assert pick("src/a/f.c", "src/a/f.cc", "/abs/other.c") is None and pick("src/a/f.c") is None
    assert pick("src/a/f.c", "src/a/f.c", "src/z.c") == "src/z.c"          # the file itself is not a candidate


def test_the_compile_database_lends_the_closest_command_when_the_file_has_no_entry(tmp_path):
    tree = tmp_path / "tree"
    build = tree / "_dawnr_build"
    database = flags_database(tmp_path, [{"directory": str(build), "file": "../src/modules/other/o.c", "arguments": ["gcc", "-I../src/core", "-DNEAR", "../src/modules/other/o.c"]},
                                         {"directory": str(build), "file": "../src/core/c.c", "arguments": ["gcc", "-DFAR", "../src/core/c.c"]}])
    flags = fresh.database_flags(database, tree, "src/modules/locks/f.c")
    assert flags == {"includes": ["src/core"], "defines": ["NEAR"], "ignored": [], "borrowed_from": "src/modules/other/o.c"}
    assert fresh.database_flags(database, tree, "src/modules/locks/f.c", borrow=False) is None
    own = flags_database(tmp_path, [{"directory": str(tree), "file": "src/modules/locks/f.c", "arguments": ["gcc", "-DOWN", "src/modules/locks/f.c"]}])
    assert fresh.database_flags(own, tree, "src/modules/locks/f.c") == {"includes": [], "defines": ["OWN"], "ignored": []}          # its own entry: nothing is borrowed


def test_the_dry_run_lends_the_closest_command_and_the_step_logs_where_it_came_from(tmp_path, monkeypatch):
    tree = make_pair(tmp_path) / "base"
    touch(tree, "Makefile")
    output = dry_run(tree, "make: Entering directory 'TREE'", "gcc -DFAR -c lib/z.c", "make: Entering directory 'TREE/src'", "gcc -DNEAR -I../inc -c -o g.o g.c")
    script = Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: Done(output, 0)), log)
    assert step == "P3" and defines == ["NEAR"] and includes[0] == "inc" and log[1]["borrowed_from"] == "src/g.c" and log[1]["note"] is None and script.load_calls[1]["defines"] == ["NEAR"]
    log = []
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: Done("echo nothing\n", 0)), log)
    assert log[1]["borrowed_from"] is None and log[1]["note"] == "no compile command for the file"


# ----- prepare policy v2, fix round 2 -----

def test_borrowing_never_takes_a_generated_source_or_a_git_file():
    def pick(file, *paths):
        chosen = fresh.closest_command([(path, ["gcc"], "d") for path in paths], file)
        return None if chosen is None else chosen[0]
    assert pick("f.c", "src/f2.c", "_dawnr_build/f.c") == "src/f2.c"          # the generated file would win on the same stem
    assert pick("f.c", "_dawnr_build/x.c") is None and pick("f.c", "_dawnr_scan/f/x.c", ".git/x.c") is None
    assert pick("f.c", "src/_dawnr_build/x.c") == "src/_dawnr_build/x.c"          # only the first part of a path is checked: a source folder may have any name


def test_a_command_for_another_language_is_not_lent(tmp_path):
    tree = tmp_path / "tree"
    for flag in (["-x", "c++"], ["-xc++"], ["-x", "assembler-with-cpp"]):
        assert fresh.make_flags(f"gcc {' '.join(flag)} -DCC -c src/g.c\n", tree, "src/f.c") is None
    for flag in (["-x", "c"], ["-xc"], ["-x", "none"], ["-x", "c-header"], []):
        assert fresh.make_flags(f"gcc {' '.join(flag)} -DCC -c src/g.c\n", tree, "src/f.c")["defines"] == ["CC"]
    assert fresh.other_language(["gcc", "-x", "c++"]) is True and fresh.other_language(["gcc", "-x"]) is False and fresh.other_language(["gcc", "-c"]) is False


def test_an_option_value_is_never_taken_as_a_source(tmp_path):
    tree = tmp_path / "tree"
    line = "gcc -DX -c -MF .deps/g.c -o g.o src/g.cc\n"
    assert fresh.make_flags(line, tree, "src/f.c") is None          # nothing lent: .deps/g.c is the value of -MF
    assert fresh.make_flags("gcc -c -o src/f.c src/g.c\n", tree, "src/f.c")["borrowed_from"] == "src/g.c"          # the value of -o is not the file: it is lent, not an own command
    for option in fresh.VALUE_OPTIONS:
        assert fresh.source_words(["gcc", option, "v.c", "w.c"]) == ["w.c"], option
    assert fresh.source_words(["gcc", "-c", "-DA", "a.c", "b.c"]) == ["a.c", "b.c"]
    assert fresh.make_flags("gcc -MF dep.c -c src/f.c\n", tree, "src/f.c")["defines"] == []


def test_joining_lines_never_swallows_a_directory_line_and_counts_backslashes(tmp_path):
    tree = tmp_path / "tree"
    assert fresh.logical_lines("a\\\nb") == ["ab"]          # joined with nothing, as sh does
    assert fresh.logical_lines("-DA=x\\\ny") == ["-DA=xy"]
    assert fresh.logical_lines("echo a\\\\\ngcc -c f.c") == ["echo a\\\\", "gcc -c f.c"]          # two backslashes: one escaped backslash, not a continuation
    assert fresh.logical_lines("x\\\\\\\ny") == ["x\\\\y"]          # three: an escaped one and a continuation
    assert fresh.logical_lines("gcc -c lib/z.c \\\nmake[1]: Entering directory '/t/src'\ngcc -c f.c") == ["gcc -c lib/z.c ", "make[1]: Entering directory '/t/src'", "gcc -c f.c"]
    output = dry_run(tree, "gcc -DA -c lib/z.c \\", "make[1]: Entering directory 'TREE/src'", "gcc -DB -c f.c")
    assert fresh.make_flags(output, tree, "src/f.c", borrow=False)["defines"] == ["B"]          # the directory still counts


def test_a_half_line_after_the_cut_or_the_timeout_never_gives_flags(tmp_path):
    tree = tmp_path / "tree"
    touch(tree, "Makefile")
    head = f"make: Entering directory '{tree.as_posix()}'\n"
    half = "gcc -c src/f.c"          # complete up to the file name; -DLATE would follow
    cap_text = head + "z" * (fresh.MAKE_OUTPUT_BYTES - len(head) - len(half) - 1) + "\n" + half + " -DLATE\n"
    entry = {}
    flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: Done(cap_text, 0)), entry)
    assert flags["defines"] == [] and "output cut at 8 MB" in entry["make"] and entry["note"] == "no compile command for the file"
    cut = fresh.cut_output(cap_text, {"make": ""})
    assert cut.endswith("\n") and half not in cut and len(cut.encode()) <= fresh.MAKE_OUTPUT_BYTES
    killed = "gcc -DEARLY -c src/g.c\n" + half          # the process was killed after the file name, before -DLATE
    for partial in (killed.encode(), killed):
        entry = {}
        flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd, partial=partial: subprocess.TimeoutExpired(argv, 120, output=partial)), entry)
        assert flags["defines"] == ["EARLY"] and flags["borrowed_from"] == "src/g.c" and entry["make"] == "timeout after 120 seconds, partial output used"
    entry = {}
    flags = fresh.step_flags("P3", "make", tree, "src/f.c", Runner(lambda argv, cwd: subprocess.TimeoutExpired(argv, 120, output=half)), entry)
    assert flags["defines"] == [] and entry["make"] == "timeout after 120 seconds" and entry["note"] == "no compile command for the file"


def test_the_cap_counts_bytes_not_characters(tmp_path):
    entry = {"make": "exit 0"}
    wide = "\u00e9" * (fresh.MAKE_OUTPUT_BYTES // 2 + 5) + "\n"          # 2 bytes each: over the cap in bytes, under it in characters
    assert len(wide) < fresh.MAKE_OUTPUT_BYTES < len(wide.encode())
    assert fresh.cut_output(wide, entry) == "" and entry["make"] == "exit 0; output cut at 8 MB"
    entry = {"make": "exit 0"}
    fits = "\u00e9" * (fresh.MAKE_OUTPUT_BYTES // 2 - 10) + "\n"
    assert fresh.cut_output(fits, entry) == fits and entry["make"] == "exit 0"


def test_an_own_entry_that_cannot_be_split_is_logged_when_a_neighbour_is_borrowed(tmp_path, monkeypatch):
    tree = make_pair(tmp_path, cmake=True) / "base"
    build = tree / "_dawnr_build"

    def handler(argv, cwd):
        touch(tree, "_dawnr_build/compile_commands.json", json.dumps([
            {"directory": str(build), "file": "../src/f.c", "command": "cc -DOWN 'unbalanced ../src/f.c"},
            {"directory": str(build), "file": "../src/g.c", "arguments": ["cc", "-DNEIGHBOUR", "../src/g.c"]}]))
        return Done("", 0)
    Scripted(monkeypatch, loads=[ValueError("first"), "ok"])
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(handler), log)
    assert step == "P1" and defines == ["NEIGHBOUR"] and log[1]["own_command"] == "own command unparsed" and log[1]["borrowed_from"] == "src/g.c"
    assert log[0]["own_command"] is None


def test_step_flags_with_a_database_that_lacks_the_file_logs_where_it_borrowed_from(tmp_path):
    tree = tmp_path / "tree"
    build = tree / "_dawnr_build"
    build.mkdir(parents=True)
    (build / "compile_commands.json").write_text(json.dumps([{"directory": str(build), "file": "../src/g.c", "arguments": ["cc", "-DNEAR", "../src/g.c"]}]), encoding="utf-8")
    entry = {}
    flags = fresh.step_flags("P1", "compile_commands", tree, "src/f.c", Runner(lambda argv, cwd: ""), entry)
    assert flags["defines"] == ["NEAR"] and entry["borrowed_from"] == "src/g.c" and "note" not in entry
    entry = {}
    (build / "compile_commands.json").write_text(json.dumps([{"directory": str(build), "file": "../src/f.c", "arguments": ["cc", "-DOWN", "../src/f.c"]}]), encoding="utf-8")
    flags = fresh.step_flags("P1", "compile_commands", tree, "src/f.c", Runner(lambda argv, cwd: ""), entry)
    assert flags["defines"] == ["OWN"] and entry["borrowed_from"] is None


def test_table_copies_the_borrowed_from_of_the_base_sides_chosen_step(tmp_path):
    work = tmp_path / "work"
    write_jsonl(tmp_path / "sample.jsonl", [{"id": "o/m#1", "repo": "o/m", "number": 1, "stratum": "merged"}, {"id": "o/n#2", "repo": "o/n", "number": 2, "stratum": "merged"}])
    write_jsonl(tmp_path / "labels.jsonl", [])
    write_pair_result(work, "o/m#1", "kept")
    write_pair_result(work, "o/n#2", "kept")
    log = {"base": [{"step": "P0", "ok": False, "borrowed_from": "src/wrong.c"}, {"step": "P1", "ok": True, "borrowed_from": "src/g.c"}], "head": [{"step": "P1", "ok": True, "borrowed_from": "src/head.c"}]}
    result_file = work / "o__m__1" / "result.json"
    result_file.write_text(json.dumps({**json.loads(result_file.read_text()), "prepare_log": log}), encoding="utf-8")
    fresh.table(tmp_path / "sample.jsonl", tmp_path / "labels.jsonl", work, tmp_path / "rows.jsonl")
    rows = read_jsonl(tmp_path / "rows.jsonl")
    assert [row["borrowed_from"] for row in rows] == ["src/g.c", None]


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


def test_funnel_counts_each_stage_from_the_files_fetch_and_rebuild_wrote(tmp_path):
    work = tmp_path / "work"
    _write(work / "a" / "dropped.json", {"status": "dropped", "reason": "not_one_function", "stage": "fetch"})
    _write(work / "b" / "dropped.json", {"status": "dropped", "reason": "not_linear", "stage": "fetch"})
    for name in "cdefghi":
        _write(work / name / "meta.json", {"id": name})
    _write(work / "c" / "result.json", {"status": "dropped", "reason": "does_not_preprocess"})
    _write(work / "d" / "result.json", {"status": "dropped", "reason": "draft_refused", "detail": "takes a pointer to an aggregate (dev: struct nvm)"})
    _write(work / "e" / "result.json", {"status": "dropped", "reason": "no_finding_at_base", "base_row": {"verdict": "complete", "candidate": False}})
    _write(work / "f" / "result.json", {"status": "kept", "reason": "kept", "base_row": {"verdict": "counterexample", "candidate": True}})
    _write(work / "g" / "result.json", {"status": "dropped", "reason": "still_fails_at_head", "base_row": {"verdict": "counterexample", "candidate": True}})
    _write(work / "h" / "result.json", {"status": "dropped", "reason": "sandbox: exit 124 (base)"})
    summary = fresh.funnel([work])
    assert summary["fetch_drops"] == {"not_linear": 1, "not_one_function": 1}
    assert summary["stages"] == {"base_candidate": 2, "drafted": 3, "fetched": 7, "kept": 1, "not_rebuilt": 1, "preprocessed": 4, "sandbox_error": 1}
    assert summary["prepare_drops"] == {"does_not_preprocess": 1}
    assert summary["draft_refusals"] == {"takes a pointer to an aggregate": 1}
    assert summary["base_verdicts"] == {"complete": 1, "counterexample": 2}
    assert summary["candidate_not_kept"] == {"still_fails_at_head": 1}
    assert "whole_files" not in summary


def test_funnel_sums_the_draft_counts_of_scan_reports_and_skips_other_json(tmp_path):
    scans = tmp_path / "scans"
    _write(scans / "p" / "out" / "scan-a_c" / "scan.json", {"format": "dawnr-native-scan", "functions": 5, "drafted": 2, "refused": [{"function": "x"}] * 3})
    _write(scans / "q" / "scan.json", {"format": "dawnr-native-scan", "functions": 4, "drafted": 1, "refused": [{"function": "y"}] * 3})
    _write(scans / "q" / "other" / "scan.json", {"format": "something-else", "functions": 99})
    (scans / "r").mkdir()
    (scans / "r" / "scan.json").write_text("not json", encoding="utf-8")
    work = tmp_path / "work"
    work.mkdir()
    summary = fresh.funnel([work], [scans])
    assert summary["whole_files"] == {"drafted": 3, "functions": 9, "refused": 6, "reports": 2}
    assert summary["stages"] == {}


def test_the_funnel_command_prints_the_summary(tmp_path, capsys):
    work = tmp_path / "work"
    _write(work / "a" / "dropped.json", {"status": "dropped", "reason": "not_one_function"})
    assert fresh.main(["funnel", "--work", str(work)]) == 0
    assert json.loads(capsys.readouterr().out)["fetch_drops"] == {"not_one_function": 1}


# ----- prepare_unit with no function, and with a cache (whole-file scans, t/taste_marks.py) -----

def test_prepare_unit_with_no_function_succeeds_when_the_file_preprocesses(tmp_path, monkeypatch):
    tree = make_pair(tmp_path) / "base"
    Scripted(monkeypatch, loads=[{"own": set(), "functions": {}}])
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", None, Runner(lambda argv, cwd: ""), [])
    assert step == "P0" and unit["own"] == set()
    Scripted(monkeypatch, loads=[ValueError("fatal error: x.h: No such file or directory")] * 2)
    with pytest.raises(fresh.Unprepared) as caught:
        fresh.prepare_unit(tree, "src/f.c", None, Runner(lambda argv, cwd: ""), [])          # a file that does not preprocess still fails
    assert "x.h" in str(caught.value) and not isinstance(caught.value, fresh.FunctionNotFound)


def test_a_cache_keeps_the_configure_and_the_make_dry_run_of_a_tree_for_its_next_file(tmp_path, monkeypatch):
    tree = make_pair(tmp_path, configure=True) / "base"
    touch(tree, "Makefile")
    touch(tree, "src/g.c", "int g(int n) { return n; }\n")
    runner = Runner(lambda argv, cwd: Done(dry_run(tree, "gcc -DFROM_MAKE -c src/g.c"), 0) if argv[0] == "make" else Done("", 0))
    Scripted(monkeypatch, loads=[ValueError("first"), "ok", ValueError("first"), "ok"])
    cache: dict = {}
    first = fresh.prepare_unit(tree, "src/f.c", None, runner, [], cache=cache)
    log = []
    second = fresh.prepare_unit(tree, "src/g.c", None, runner, log, cache=cache)
    assert first[1] == second[1] == "P2" and second[3] == ["FROM_MAKE"]
    assert runner.argvs() == [["sh", "./configure"], ["make", "-n", "-B", "-k", "-w"]]          # once, not twice
    assert log[1]["prepare"] == "exit 0" and log[1]["make"] == "exit 0"          # the second file's log says what the kept run gave


def test_without_a_cache_each_file_configures_and_runs_make_again(tmp_path, monkeypatch):
    tree = make_pair(tmp_path, configure=True) / "base"
    touch(tree, "Makefile")
    runner = Runner(lambda argv, cwd: Done("", 0))
    Scripted(monkeypatch, loads=[ValueError("first"), "ok", ValueError("first"), "ok"])
    fresh.prepare_unit(tree, "src/f.c", "f", runner, [])
    fresh.prepare_unit(tree, "src/f.c", "f", runner, [])
    assert runner.argvs() == [["sh", "./configure"], ["make", "-n", "-B", "-k", "-w"]] * 2


def test_a_cache_keeps_a_make_dry_run_that_timed_out(tmp_path, monkeypatch):
    tree = make_pair(tmp_path) / "base"
    touch(tree, "Makefile")

    def handler(argv, cwd):
        return subprocess.TimeoutExpired(argv, 120, output=b"gcc -DPARTIAL -c src/f.c\nhalf a li")
    runner = Runner(handler)
    Scripted(monkeypatch, loads=[ValueError("first"), "ok", ValueError("first"), "ok"])
    cache: dict = {}
    fresh.prepare_unit(tree, "src/f.c", None, runner, [], cache=cache)
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", None, runner, log, cache=cache)
    assert len(runner.calls) == 1 and step == "P3" and defines == ["PARTIAL"] and "timeout after 120 seconds" in log[1]["make"]


def fido_world(tmp_path, monkeypatch, *, makefile):
    """A file whose header `config.h` is found only in a system root (another package's), as json-c's did in /usr/include/fido: the preprocessor fails until the
    system folder is on the include path."""
    tree = make_pair(tmp_path) / "base"
    if makefile:
        touch(tree, "Makefile")
    system = tmp_path / "usr"
    touch(system, "fido/config.h")
    wanted = (system / "fido").as_posix()
    calls = []

    def load_unit(source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        calls.append(list(includes))
        if wanted not in [Path(item).as_posix() for item in includes]:
            raise preprocessor_failed()
        return {"own": {"f"}, "functions": {"f": 0}}
    monkeypatch.setattr(scaffold, "load_unit", load_unit)
    monkeypatch.setattr(fresh, "preprocess_stderr", lambda source, includes, defines, *a, **k: "" if wanted in [Path(item).as_posix() for item in includes]
                        else MISSING.format(path=tree / "src" / "f.c", name="config.h"))
    return tree, system, wanted


def test_p0_does_not_take_a_header_of_another_package_from_a_system_folder_and_p0s_does_when_nothing_else_works(tmp_path, monkeypatch):
    tree, system, wanted = fido_world(tmp_path, monkeypatch, makefile=False)
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: ""), log, roots=(str(system),))
    assert step == "P0s" and includes[-1] == wanted          # no build system: the old coverage is kept, at the last step
    assert [entry["step"] for entry in log] == ["P0", "P0s"] and log[0]["ok"] is False and log[0]["header_search"] == [] and log[1]["header_search"] == [{"added": wanted, "for": "config.h"}]


def test_a_build_step_is_tried_before_the_system_folders_are_searched_by_p0s(tmp_path, monkeypatch):
    tree, system, wanted = fido_world(tmp_path, monkeypatch, makefile=True)
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: Done("make: Nothing to be done\n", 0)), log, roots=(str(system),))
    assert step == "P3" and [entry["step"] for entry in log] == ["P0", "P3"] and log[0]["ok"] is False and log[0]["header_search"] == []          # P0 did not take the system header
    # with no root, a build step has no better luck, and P0s is the last step tried, with the same search as P0 has had
    Scripted(monkeypatch, loads=[preprocessor_failed()] * 3)
    log = []
    with pytest.raises(fresh.Unprepared):
        fresh.prepare_unit(tree, "src/f.c", "f", Runner(lambda argv, cwd: Done("", 0)), log, roots=())
    assert [entry["step"] for entry in log] == ["P0", "P3", "P0s"]


def test_a_header_left_in_the_build_folder_does_not_satisfy_p0_and_p1_keeps_its_defines(tmp_path, monkeypatch):
    """json-c: the first file's P1 left `_dawnr_build/config.h`; for the next file P0 found it and succeeded with none of the build's defines."""
    folder = make_pair(tmp_path, cmake=True)
    tree = folder / "base"
    touch(tree, "_dawnr_build/config.h")
    assert fresh.find_header(tree, "config.h", str(tree / "src" / "f.c"), roots=()) is None
    calls = []

    def load_unit(source, includes, defines, compiler="gcc", machine="LP64", timeout=120):
        calls.append((list(includes), list(defines)))
        if not any(Path(item).name == "_dawnr_build" for item in includes):          # the leftover folder is what lets the file preprocess
            raise preprocessor_failed()
        return {"own": {"f"}, "functions": {"f": 0}}
    monkeypatch.setattr(scaffold, "load_unit", load_unit)
    monkeypatch.setattr(fresh, "preprocess_stderr", lambda source, includes, defines, *a, **k: MISSING.format(path=tree / "src" / "f.c", name="config.h"))

    def handler(argv, cwd):
        touch(tree, "_dawnr_build/compile_commands.json", json.dumps([{"directory": str(tree / "_dawnr_build"), "file": "../src/f.c", "arguments": ["cc", "-D_GNU_SOURCE", "-c", "../src/f.c"]}]))
        return Done("", 0)
    log = []
    unit, step, includes, defines = fresh.prepare_unit(tree, "src/f.c", "f", Runner(handler), log, roots=())
    assert step == "P1" and defines == ["_GNU_SOURCE"] and "_dawnr_build" in includes          # not P0 with the leftover folder and no defines
    assert log[0]["ok"] is False and log[0]["header_search"] == [] and log[1]["ok"] is True and log[1]["defines"] == ["_GNU_SOURCE"]
