#!/usr/bin/env python3
"""A fresh test of the taste filter (`dawnr triage`), on other people's closed C pull requests that fix bounds defects.

    taste_fresh.py collect   --since DAY --until DAY --out DIR [--exclude-corpus FILE] [--exclude-manifest FILE] [--exclude-repo OWNER/NAME]...
    taste_fresh.py sample    --frame FILE --seed N --merged N --unmerged N --out DIR
    taste_fresh.py threads   --sample FILE --out DIR
    taste_fresh.py fetch     --sample FILE --labels FILE --work DIR
    taste_fresh.py rebuild   --work DIR --dawnr T_DIR [--jobs 3] [--only ID]
    taste_fresh.py scan-pair --meta FILE --out FILE
    taste_fresh.py table     --sample FILE --labels FILE --work DIR --out FILE
    taste_fresh.py triage-all --rows FILE --dawnr T_DIR --name NAME --out DIR [--domains DIR] (--no-model | --model --student-port PORT ...)
    taste_fresh.py score     --rows FILE --run NAME=DIR... --checked FILE --frame FILE --labels FILE --work DIR --out FILE

The first measurement of the filter could not test it: every raw scan finding was unused and almost every pull request card was useful, so the
source decided the label. This script builds a test with real outcomes. It takes closed pull requests that change exactly one non-test C file,
rebuilds dawnr's raw finding for the changed function at the commit before the change, keeps the pair only when the finding is a candidate there and the head
scan ran clean (not a candidate, a verdict of complete or incomplete, and a sampler that found no failure), and labels the finding by what the maintainers did:
a merged pull request is useful, and one a maintainer closed as not needed is not useful. The labels of the closed ones are written by a reader of
`threads` output and given back as a JSONL of `id` and `label`; this script never labels. Then it runs the filter's triage on those findings and scores it.

Everything that runs a project's code (its build steps and its functions, natively) runs in bubblewrap, in WSL, through
t/recipes/taste_sandbox.sh: no network, a read-only system, and the model's key outside. The base and the head of a pair are scanned in two separate
sandboxes (`scan-pair --side base`, then `--side head` only when the base gave a candidate), each holding only its own tree and its own result folder; the
parts of a pair are joined, and the keep rule applied, by this script outside any sandbox. A triage run with the model gives each row its own empty record
folder, and the row's calls are appended to the run's record file afterwards. The subcommands that reach GitHub run on Windows where `gh`
is signed in (collect, sample, threads); `fetch` runs git with network in WSL and runs no project code. `fetch` writes each tree from a separate index
(`GIT_INDEX_FILE=... git read-tree SHA`, then `git checkout-index -a --prefix=DIR/`), not from `git archive | tar -x`: the tree's own `export-ignore` does not take
files out, and no setuid bit is written. A pull request GitHub will not give after the retries (451, 409, a persistent 5xx) is dropped as `gh_error` and not
asked again on a rerun; `threads` writes a stub that says the conversation could not be read. Every subcommand that loops over pull
requests skips what it already wrote, so it can be run again after a stop. No input and no per-row output of this script is published: the pull
requests, labels and rows are private files, and only counts leave them.

Prior work. D2A (Zheng et al., ICSE-SEIP 2021, https://arxiv.org/abs/2102.07995) labels a static analysis finding by whether a later fix commit makes it
go away, which is the label taken here from the fix: the finding at the commit before, and gone at the commit after. Kang, Aw and Lo (ICSE 2022,
https://arxiv.org/abs/2202.05982) show that labels of that kind need a check, and that a filter has to be compared with plain baselines: this script
scores `show_all` and `hide_all` beside the filter, and keeps the finding only when the head scan ran clean and shows it gone. The estimate for all pull requests is
stratified sampling with known stratum sizes (Cochran, Sampling Techniques, 3rd ed., 1977, chapter 5). The search windows and the 1000-result cap are
from GitHub's search documentation (https://docs.github.com/en/rest/search/search#search-issues-and-pull-requests).

INVENTED: the day-split queries (one search per term, state and day, so each stays under the 1000-result cap), the prepare policy (P0, P1 and P2, in
that order, stopping at the first that preprocesses), the keep rule's exact form (a candidate at the base, and a head row that is not a candidate, has a
verdict of complete or incomplete and a sampler status of no_failure), the estimate's three cells (merged-useful, unmerged-useful, unmerged-not-useful), and
the head-complete subset kept as an exploratory view. The pass rate (k - 1) / (n - 1) of inverse binomial sampling is Haldane's (Haldane 1945, "On a method of
estimating frequencies", Biometrika 33:222-225, https://doi.org/10.1093/biomet/33.3.222); using it only where a stratum's passes equal its quota is this script's
condition. The 95% intervals are Wilson's (Wilson 1927,
https://doi.org/10.1080/01621459.1927.10502953). Searched t/ for a script that rebuilds a finding at a pull request's base:
none (t/taste_measure.py fetches one revision and scans nothing).
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import datetime as dt
import json
import os
from pathlib import Path
import random
import re
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

TERMS = ('"buffer overflow"', '"out of bounds"', '"heap-buffer-overflow"', '"stack-buffer-overflow"', '"off-by-one"', '"bounds check"', '"integer overflow"', "overread")
STATES = ("merged", "unmerged")
INSIDERS = {"OWNER", "MEMBER", "COLLABORATOR"}
TEST_SEGMENTS = {"test", "tests", "testing", "testsuite", "fuzz", "fuzzing", "fuzzer", "fuzzers", "example", "examples", "sample", "samples",
                 "unittest", "unittests", "bench", "benchmark", "benchmarks", "demo", "demos"}
MAX_REPO_KB = 300000
MAX_COMMITS = 20
MAX_CHANGED_FILES = 30
SCAN_SETTINGS = {"machine": "LP64", "max_length": 4, "unwind": 6, "timeout": 60.0, "sample": 20000, "compiler": "gcc", "memory_limit_mb": 2048, "solver": "cadical"}
PREPARE_SECONDS = 300
MIN_ROWS = 8
PASS_UNUSED_BELOW = 0.10
PASS_SENSITIVITY = 0.5
PASS_SPECIFICITY = 0.5

SEARCH_GAP = 2.2          # seconds between search calls: GitHub allows 30 a minute
SEARCH_PAGES = 10
SEARCH_PAGE_SIZE = 100
SEARCH_CAP = 1000
GH_SECONDS = 120
GH_TRIES = 4
GH_BACKOFF = 30
FETCH_SECONDS = 900
GIT_SECONDS = 300
SANDBOX_SECONDS = 1800
REBUILD_SECONDS = 2400
TRIAGE_DATE = "2026-12-17"
SANDBOX_SCRIPT = HERE / "recipes" / "taste_sandbox.sh"
DEFAULT_CORPUS = HERE / "taste" / "corpus.jsonl"
DEFAULT_MANIFEST = HERE / "taste" / "measure.json"
CLEAN_VERDICTS = ("complete", "incomplete")
UNANSWERED = ("gh_error", "unavailable")
USEFUL, NOT_USEFUL = "useful", "not_useful"
LABELLED = (USEFUL, NOT_USEFUL)
CELLS = ("merged_useful", "unmerged_useful", "unmerged_not_useful")
SHOWN = ("show", "unknown")
FAILED_ROW = ("triage failed on this row", "triage stopped on this row")
SCAN_KEYS = ("candidates", "drafted", "format", "functions", "project_asserts", "reminder", "refused", "repository", "revision", "rows", "source", "verdicts")

REPOSITORY = re.compile(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+")
PULL_URL = re.compile(r"github\.com/([^/\s]+/[^/\s]+)/pull/(\d+)")
NOT_FOUND = re.compile(r"HTTP 404|HTTP 410|Not Found|\bGone\b")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: ?(.*))?$")
CALLED = re.compile(r"([A-Za-z_][A-Za-z0-9_]*)\s*\(")
NOT_FUNCTIONS = {"__attribute__", "__declspec", "__asm__", "__asm", "_Alignas", "if", "while", "for", "switch", "return", "sizeof", "int", "void", "char", "long", "short",
                 "unsigned", "signed", "float", "double", "struct", "union", "enum", "const", "static", "inline", "extern"}


class FreshError(Exception):
    """A run that cannot go on, with the reason in words."""


class GhError(FreshError):
    """A `gh api` call that failed every try."""


class GhNotFound(GhError):
    """The pull request, or what it holds, is gone."""


class Unprepared(Exception):
    """No prepare step let the file be read and the function be found."""


class FunctionNotFound(Unprepared):
    """The file preprocessed at some step, but the changed function is not one the file defines (a name the diff's hunk header gave wrongly)."""


class Refused(Exception):
    """The draft was refused, or raised."""


# ----- small helpers -----

def run_command(argv, cwd=None, timeout=None, env=None):
    """Run a command with no shell and no prompt; returns the finished process. The only runner a test replaces. `env` adds to the environment."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}
    return subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace", env=env, stdin=subprocess.DEVNULL)


def read_jsonl(path: Path) -> list[dict]:
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError as error:
            raise FreshError(f"{path} line {number} is not JSON: {error}") from error
    return rows


def append_jsonl(path: Path, row: dict) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def write_jsonl(path: Path, rows: list[dict]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, sort_keys=True, ensure_ascii=False) + "\n")


def write_json(path: Path, data) -> None:
    """Write through a temporary file in the same folder, then `os.replace`, so a stop in the middle leaves no half file."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp{os.getpid()}")
    temporary.write_text(json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def read_result(path: Path) -> dict | None:
    """A result file a sandbox left, or None when it is absent or does not parse as a JSON object (project code can write into the folder)."""
    try:
        data = read_json(path)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read_json(path: Path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def slug(pr_id: str) -> str:
    """`owner/name#7` as the folder and file name `owner__name__7`."""
    return pr_id.replace("/", "__").replace("#", "__")


def make_id(repo: str, number) -> str:
    return f"{repo}#{number}"


def first_line(text, width: int = 300) -> str:
    for line in str(text).splitlines():
        if line.strip():
            return line.strip()[:width]
    return ""


def tail(text: str, lines: int = 12, width: int = 1500) -> str:
    return "\n".join((text or "").strip().splitlines()[-lines:])[-width:]


def posix(path) -> str:
    return Path(path).as_posix()


def load_labels(path: Path) -> dict[str, str]:
    labels = {}
    for row in read_jsonl(path):
        if isinstance(row.get("id"), str) and isinstance(row.get("label"), str):
            labels[row["id"]] = row["label"]
    return labels


# ----- GitHub, through `gh api` -----

def retryable(code: int, said: str) -> bool:
    """A 4xx that waiting can change: 429, and a 403 that says it is a rate limit. Any other 4xx (451, 422, 409) is final."""
    return code == 429 or (code == 403 and bool(re.search(r"rate limit|abuse|secondary", said, re.I)))


def gh_run(runner, args: list[str], sleep=time.sleep) -> str:
    """The text a `gh api` call prints. A missing thing raises GhNotFound at once, and so does a 4xx that waiting cannot change (see `retryable`); any
    other failure (a 5xx, a timeout, a rate limit) is tried again after a wait."""
    argv = ["gh", "api", *args]
    said = ""
    for attempt in range(GH_TRIES):
        try:
            done = runner(argv, timeout=GH_SECONDS)
        except subprocess.TimeoutExpired:
            said = f"`gh api` did not finish in {GH_SECONDS} seconds"
        else:
            if done.returncode == 0:
                return done.stdout
            said = " ".join(((done.stderr or "") + " " + (done.stdout or "")).split())[-400:]
            if NOT_FOUND.search(said):
                raise GhNotFound(said)
            status = re.search(r"HTTP (4\d\d)", said)
            if status and not retryable(int(status.group(1)), said):
                raise GhError(f"gh api {' '.join(args[:3])} failed: {said}")
        if attempt + 1 < GH_TRIES:
            sleep(GH_BACKOFF * (attempt + 1))
    raise GhError(f"gh api {' '.join(args[:3])} failed {GH_TRIES} times: {said}")


def parse_stream(text: str):
    """The JSON a `gh api --paginate` call prints: one value, or one list after another (joined into one list)."""
    decoder, values, position, text = json.JSONDecoder(), [], 0, (text or "").strip()
    while position < len(text):
        value, position = decoder.raw_decode(text, position)
        values.append(value)
        while position < len(text) and text[position].isspace():
            position += 1
    if not values:
        return []
    if all(isinstance(value, list) for value in values):
        return [item for value in values for item in value]
    return values[0] if len(values) == 1 else values


def gh_json(runner, args: list[str], *, paginate: bool = False, sleep=time.sleep):
    return parse_stream(gh_run(runner, (["--paginate"] if paginate else []) + args, sleep))


# ----- collect -----

def days_between(since: str, until: str) -> list[str]:
    start, end = dt.date.fromisoformat(since), dt.date.fromisoformat(until)
    if end < start:
        raise FreshError(f"--until {until} is before --since {since}")
    return [(start + dt.timedelta(days=offset)).isoformat() for offset in range((end - start).days + 1)]


def search_query(term: str, state: str, day: str) -> str:
    return f"is:pr is:{state} language:C {term} closed:{day}..{day}"


def search_args(query: str, page: int) -> list[str]:
    return ["-X", "GET", "search/issues", "-f", f"q={query}", "-f", f"per_page={SEARCH_PAGE_SIZE}", "-f", f"page={page}"]


class Pacer:
    """Sleeps the search gap before every search call but the first."""

    def __init__(self, sleep):
        self.sleep, self.used = sleep, False

    def wait(self) -> None:
        if self.used:
            self.sleep(SEARCH_GAP)
        self.used = True


def pull_of(item: dict) -> tuple[str, int] | None:
    found = PULL_URL.search(str(item.get("html_url") or ""))
    if found:
        return found.group(1), int(found.group(2))
    return None


def search_all(runner, query: str, pacer: Pacer, sleep) -> tuple[int, list[dict], int, bool]:
    """Pages 1 to 10 of one query, stopping on a short page: its total_count, its items, the pages read, and whether GitHub said the result was incomplete."""
    items, total, pages, incomplete = [], 0, 0, False
    for page in range(1, SEARCH_PAGES + 1):
        pacer.wait()
        data = gh_json(runner, search_args(query, page), sleep=sleep)
        pages += 1
        if page == 1:
            total = int(data.get("total_count", 0))
        incomplete = incomplete or bool(data.get("incomplete_results"))
        got = data.get("items") or []
        items += got
        if len(got) < SEARCH_PAGE_SIZE:
            break
    return total, items, pages, incomplete


def hit_of(item: dict, term: str, state: str, day: str) -> dict | None:
    pull = pull_of(item)
    if pull is None:
        return None
    user = item.get("user") or {}
    return {"html_url": item["html_url"], "repo": pull[0], "number": pull[1], "state": item.get("state"), "stratum": state, "term": term, "day": day,
            "login": user.get("login"), "user_type": user.get("type"), "association": item.get("author_association"), "closed_at": item.get("closed_at"),
            "title": item.get("title")}


def excluded_repositories(corpus: Path | None, manifest: Path | None, extra: list[str]) -> set[str]:
    names = set(extra)
    if corpus is not None:
        names |= {row["project"] for row in read_jsonl(corpus) if isinstance(row.get("project"), str)}
    if manifest is not None:
        data = read_json(manifest)
        names |= {item["repo"] for item in data.get("scans") or [] if isinstance(item.get("repo"), str)}
        names |= {item["repository"] for item in data.get("fixtures") or [] if isinstance(item.get("repository"), str)}
    return {name.lower() for name in names}


def drop_reason(row: dict, login: str | None, excluded: set[str]) -> str | None:
    if row.get("association") in INSIDERS:
        return "insider"
    if row.get("user_type") == "Bot":
        return "bot"
    if login and (row.get("login") or "").lower() == login.lower():
        return "own"
    if row["repo"].lower() in excluded:
        return "excluded_repo"
    if not REPOSITORY.fullmatch(row["repo"]):
        return "bad_name"
    return None


def build_frame(out: Path, login: str | None, excluded: set[str]) -> dict:
    """The frame and the drops from the hits of every query: one row for each pull request, the first term first, the others listed."""
    seen: dict[str, dict] = {}
    for hit in read_jsonl(out / "hits.jsonl"):
        known = seen.get(hit["html_url"])
        if known is not None:
            if hit["term"] not in known["terms"]:
                known["terms"].append(hit["term"])
            continue
        seen[hit["html_url"]] = {"id": make_id(hit["repo"], hit["number"]), "url": hit["html_url"], "repo": hit["repo"], "number": hit["number"], "stratum": hit["stratum"],
                                 "state": hit["state"], "login": hit["login"], "user_type": hit["user_type"], "association": hit["association"], "closed_at": hit["closed_at"],
                                 "title": hit["title"], "terms": [hit["term"]]}
    kept, dropped = [], []
    for row in seen.values():
        reason = drop_reason(row, login, excluded)
        if reason:
            dropped.append({**row, "reason": reason})
        else:
            kept.append(row)
    write_jsonl(out / "frame.jsonl", kept)
    write_jsonl(out / "dropped.jsonl", dropped)
    reasons: dict[str, int] = {}
    for row in dropped:
        reasons[row["reason"]] = reasons.get(row["reason"], 0) + 1
    return {"seen": len(seen), "frame": len(kept), "dropped": reasons}


def collect(since: str, until: str, out: Path, *, exclude_corpus: Path | None = None, exclude_manifest: Path | None = None, exclude_repos: list[str] | None = None,
            runner=run_command, sleep=time.sleep) -> dict:
    """Search by term, state and day (resumable by queries.jsonl), then build the frame and the drops."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    excluded = excluded_repositories(exclude_corpus, exclude_manifest, list(exclude_repos or []))
    done = {(row["term"], row["state"], row["day"]) for row in read_jsonl(out / "queries.jsonl")}
    written = {(row["term"], row["stratum"], row["day"], row["html_url"]) for row in read_jsonl(out / "hits.jsonl")}          # a stop in the middle of a query leaves its hits
    pacer = Pacer(sleep)
    asked = 0
    for day in days_between(since, until):
        for state in STATES:
            for term in TERMS:
                if (term, state, day) in done:
                    continue
                total, items, pages, incomplete = search_all(runner, search_query(term, state, day), pacer, sleep)
                for item in items:
                    hit = hit_of(item, term, state, day)
                    if hit is not None and (term, state, day, hit["html_url"]) not in written:
                        append_jsonl(out / "hits.jsonl", hit)
                        written.add((term, state, day, hit["html_url"]))
                append_jsonl(out / "queries.jsonl", {"term": term, "state": state, "day": day, "total_count": total, "items": len(items), "pages": pages,
                                                     "truncated": total > SEARCH_CAP, "incomplete": incomplete})
                asked += 1
    login = gh_run(runner, ["user", "--jq", ".login"], sleep).strip() or None
    summary = build_frame(out, login, excluded)
    queries = read_jsonl(out / "queries.jsonl")
    return {**summary, "queries": len(queries), "asked_now": asked, "truncated": sum(1 for row in queries if row.get("truncated")),
            "incomplete": sum(1 for row in queries if row.get("incomplete"))}


# ----- sample -----

def test_like(path: str) -> bool:
    segments = path.lower().split("/")
    return any(segment in TEST_SEGMENTS or segment.startswith("test_") for segment in segments)


def one_c_file(files: list[dict]) -> tuple[str | None, str]:
    """The one non-test .c file a pull request changes and why not otherwise. Test-like .c files and non-.c files may change too; a non-test .c
    file that is added, removed or renamed (by either of its names) is refused."""
    counted = []
    for item in files:
        names = [name for name in (item.get("filename"), item.get("previous_filename")) if isinstance(name, str)]
        if any(name.endswith(".c") and not test_like(name) for name in names):
            counted.append(item)
    if len(counted) != 1:
        return None, "not_one_c_file"
    item = counted[0]
    if item.get("status") != "modified" or not str(item.get("filename", "")).endswith(".c"):
        return None, "not_one_c_file"
    return item["filename"], "ok"


def check_pr(runner, row: dict, seed, order: int, sleep=time.sleep) -> dict:
    """The record of checking one frame row: `reason` is `ok` or why not, and an ok record carries the sample row."""
    record = {"id": row["id"], "stratum": row["stratum"], "order": order, "seed": str(seed)}
    repo, number = row["repo"], row["number"]
    try:
        pull = gh_json(runner, [f"repos/{repo}/pulls/{number}"], sleep=sleep)
        base = (pull.get("base") or {}).get("repo") or {}
        merged = bool(pull.get("merged"))
        if base.get("private"):
            return {**record, "reason": "private"}
        if base.get("fork"):
            return {**record, "reason": "fork"}
        if int(base.get("size") or 0) > MAX_REPO_KB:
            return {**record, "reason": "too_large"}
        if int(pull.get("commits") or 0) > MAX_COMMITS:
            return {**record, "reason": "too_many_commits"}
        if int(pull.get("changed_files") or 0) > MAX_CHANGED_FILES:
            return {**record, "reason": "too_many_files"}
        if merged != (row["stratum"] == "merged"):
            return {**record, "reason": "state_mismatch"}
        files = gh_json(runner, [f"repos/{repo}/pulls/{number}/files"], paginate=True, sleep=sleep)
        name, why = one_c_file(files)
        if name is None:
            return {**record, "reason": why}
    except GhNotFound:
        return {**record, "reason": "unavailable"}
    except GhError as error:
        # after the retries: a pull request GitHub will not give (451, 409, a persistent 5xx) is a drop, and a rerun does not ask it again
        return {**record, "reason": "gh_error", "detail": first_line(error)}
    sample_row = {"id": row["id"], "repo": repo, "number": number, "stratum": row["stratum"], "order": order, "head_sha": (pull.get("head") or {}).get("sha"),
                  "commits": int(pull.get("commits") or 0), "file": name, "merged_at": pull.get("merged_at"), "closed_at": pull.get("closed_at"),
                  "stars": base.get("stargazers_count"), "size_kb": base.get("size"), "title": pull.get("title"), "url": pull.get("html_url") or row["url"]}
    return {**record, "reason": "ok", "row": sample_row}


def sample(frame: Path, seed, quotas: dict[str, int], out: Path, *, runner=run_command, sleep=time.sleep) -> dict:
    """Walk each stratum's shuffled frame, checking one pull request after another until its quota has passed. Resumable: a recorded check is reused."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows = read_jsonl(frame)
    recorded = read_jsonl(out / "checked.jsonl")
    other = sorted({row.get("seed") for row in recorded} - {str(seed)})
    if other:
        raise FreshError(f"{out} holds checks made with seed {', '.join(map(str, other))}; use a new --out for seed {seed}")
    known = {row["id"]: row for row in recorded}
    passed_rows, counts = [], {}
    for stratum in STATES:
        ids = sorted(row["id"] for row in rows if row["stratum"] == stratum)
        random.Random(f"{seed}:{stratum}").shuffle(ids)
        by_id = {row["id"]: row for row in rows if row["stratum"] == stratum}
        passed, checked_now = 0, 0
        for order, pr_id in enumerate(ids):
            if passed >= quotas[stratum]:
                break
            record = known.get(pr_id)
            if record is None:
                record = {**check_pr(runner, by_id[pr_id], seed, order, sleep), "quota": quotas[stratum]}
                append_jsonl(out / "checked.jsonl", record)
                known[pr_id] = record
                checked_now += 1
            if record["reason"] == "ok":
                passed += 1
                passed_rows.append({**record["row"], "order": order})
        counts[stratum] = {"quota": quotas[stratum], "passed": passed, "available": len(ids), "checked_now": checked_now}
    write_jsonl(out / "sample.jsonl", passed_rows)
    return counts


# ----- threads -----

def associations(*lists) -> dict[str, str]:
    found = {}
    for items in lists:
        for item in items:
            login = (item.get("user") or {}).get("login")
            if login and item.get("author_association"):
                found.setdefault(login, item["author_association"])
    return found


def cut(text, width: int) -> str:
    text = text or ""
    return text if len(text) <= width else text[:width] + f"\n[cut at {width} characters]"


def thread_text(pull: dict, comments: list, reviews: list, review_comments: list, events: list) -> str:
    """The pull request as one readable text: what was said, by whom and with what standing, and who closed it."""
    who = associations(comments, reviews, review_comments)
    author = (pull.get("user") or {}).get("login")
    lines = [f"# {pull.get('title')}", "", f"Author: {author} ({pull.get('author_association')})", f"State: {'merged' if pull.get('merged') else pull.get('state')}", "",
             "## Description", "", cut(pull.get("body"), 4000), "", "## Comments", ""]
    for item in comments:
        lines += [f"- {(item.get('user') or {}).get('login')} ({item.get('author_association')}), {item.get('created_at')}:", "", cut(item.get("body"), 3000), ""]
    lines += ["## Reviews", ""]
    for item in reviews:
        lines += [f"- {(item.get('user') or {}).get('login')} ({item.get('author_association')}), {item.get('state')}:", "", item.get("body") or "", ""]
    lines += ["## Review comments", ""]
    for item in review_comments:
        lines += [f"- {(item.get('user') or {}).get('login')} ({item.get('author_association')}) on {item.get('path')}:", "", cut(item.get("body"), 1500), ""]
    closers = [event for event in events if event.get("event") == "closed"]
    closer = (closers[-1].get("actor") or {}).get("login") if closers else None
    standing = who.get(closer, "association not shown") if closer else "association not shown"
    lines += ["## Closed by", "", f"{closer or 'not shown'} ({standing})", ""]
    return "\n".join(lines)


def threads(sample_file: Path, out: Path, *, runner=run_command, sleep=time.sleep) -> dict:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = skipped = stubs = 0
    for row in read_jsonl(sample_file):
        if row["stratum"] != "unmerged":
            continue
        path = out / f"{slug(row['id'])}.md"
        if path.exists():
            skipped += 1
            continue
        base = f"repos/{row['repo']}"
        number = row["number"]
        try:
            pull = gh_json(runner, [f"{base}/pulls/{number}"], sleep=sleep)
            comments = gh_json(runner, [f"{base}/issues/{number}/comments"], paginate=True, sleep=sleep)
            reviews = gh_json(runner, [f"{base}/pulls/{number}/reviews"], paginate=True, sleep=sleep)
            review_comments = gh_json(runner, [f"{base}/pulls/{number}/comments"], paginate=True, sleep=sleep)
            events = gh_json(runner, [f"{base}/issues/{number}/events"], paginate=True, sleep=sleep)
        except GhError as error:
            kind = "unavailable" if isinstance(error, GhNotFound) else "gh_error"
            path.write_text(f"# {row.get('title') or row['id']}\n\nThe conversation could not be read ({kind}): {first_line(error)}\n\nLabel this pull request `unclear`.\n", encoding="utf-8", newline="\n")
            stubs += 1
            continue
        path.write_text(thread_text(pull, comments, reviews, review_comments, events), encoding="utf-8", newline="\n")
        written += 1
    return {"written": written, "skipped": skipped, "stubs": stubs}


# ----- fetch -----

def parse_hunks(diff: str) -> list[dict]:
    hunks = []
    for line in diff.splitlines():
        found = HUNK.match(line)
        if found:
            old_start, old_count, new_start, new_count, context = found.groups()
            hunks.append({"old": [int(old_start), int(old_count if old_count is not None else 1)], "new": [int(new_start), int(new_count if new_count is not None else 1)],
                          "context": (context or "").strip()})
    return hunks


def function_of(context: str) -> str | None:
    """The first identifier in a hunk header's context that is followed by `(`."""
    for found in CALLED.finditer(context or ""):
        if found.group(1) not in NOT_FUNCTIONS:
            return found.group(1)
    return None


def changed_function(hunks: list[dict]) -> tuple[str | None, str]:
    if not hunks:
        return None, "not_one_function"
    names = {function_of(hunk["context"]) for hunk in hunks}
    if len(names) != 1 or None in names:
        return None, "not_one_function"
    return names.pop(), "ok"


def drop_fetch(folder: Path, row: dict, reason: str, detail: str = "") -> str:
    write_json(folder / "dropped.json", {"id": row["id"], "stage": "fetch", "status": "dropped", "reason": reason, "detail": detail[:400]})
    return reason


def fetch_pr(row: dict, work: Path, runner=run_command) -> str:
    """One pull request at its base and head, with the one changed function. Returns `skipped`, `fetched` or the reason it was dropped."""
    folder = Path(work) / slug(row["id"])
    if (folder / "meta.json").exists() or (folder / "dropped.json").exists():
        return "skipped"
    folder.mkdir(parents=True, exist_ok=True)

    def git(*args, timeout=GIT_SECONDS):
        return runner(["git", *args], cwd=folder, timeout=timeout)

    try:
        for command, seconds in ((["init", "-q"], GIT_SECONDS),
                                 (["fetch", "-q", "--depth", str(row["commits"] + 1), f"https://github.com/{row['repo']}.git", f"pull/{row['number']}/head"], FETCH_SECONDS)):
            done = git(*command, timeout=seconds)
            if done.returncode != 0:
                return drop_fetch(folder, row, "fetch_failed", f"git {command[0]}: {first_line(done.stderr or done.stdout)}")
        head = git("rev-parse", "FETCH_HEAD").stdout.strip()
        if head != row["head_sha"]:
            return drop_fetch(folder, row, "head_moved", f"fetched {head}, the sample has {row['head_sha']}")
        git("update-ref", "HEAD", "FETCH_HEAD")
        done = git("rev-parse", f"HEAD~{row['commits']}")
        base = done.stdout.strip()
        if done.returncode != 0 or not base:
            return drop_fetch(folder, row, "not_linear", f"no commit {row['commits']} back from the head")
        merges = git("rev-list", "--count", "--min-parents=2", f"{base}..HEAD").stdout.strip()
        if merges != "0":
            return drop_fetch(folder, row, "not_linear", f"{merges} merge commits between base and head")
        index = folder / ".git" / "dawnr-index"
        for name, revision in (("base", base), ("head", head)):
            target = folder / name
            if target.exists():
                shutil.rmtree(target)
            target.mkdir()
            index.unlink(missing_ok=True)
            for command in (["git", "read-tree", revision], ["git", "checkout-index", "-a", f"--prefix={posix(target)}/"]):
                done = runner(command, cwd=folder, timeout=FETCH_SECONDS, env={"GIT_INDEX_FILE": posix(index)})
                if done.returncode != 0:
                    return drop_fetch(folder, row, "fetch_failed", f"git {command[1]}: {first_line(done.stderr or done.stdout)}")
            index.unlink(missing_ok=True)
        attributes = folder / ".git" / "info" / "attributes"
        attributes.parent.mkdir(parents=True, exist_ok=True)
        attributes.write_text("*.c diff=cpp\n*.h diff=cpp\n", encoding="utf-8", newline="\n")
        done = git("diff", "-U0", "--no-color", base, "HEAD", "--", row["file"])
        if done.returncode != 0:
            return drop_fetch(folder, row, "fetch_failed", f"git diff: {first_line(done.stderr)}")
    except subprocess.TimeoutExpired as error:
        return drop_fetch(folder, row, "fetch_failed", f"timeout: {' '.join(map(str, error.cmd))[:120]}")
    hunks = parse_hunks(done.stdout)
    function, why = changed_function(hunks)
    if function is None:
        return drop_fetch(folder, row, why, "; ".join(hunk["context"] or "(no context)" for hunk in hunks)[:300])
    write_json(folder / "meta.json", {"id": row["id"], "repo": row["repo"], "number": row["number"], "base_sha": base, "head_sha": head, "file": row["file"], "function": function,
                                      "hunks": [{"old": hunk["old"], "new": hunk["new"]} for hunk in hunks], "commits": row["commits"]})
    return "fetched"


def wanted_for_fetch(rows: list[dict], labels: dict[str, str]) -> list[dict]:
    return [row for row in rows if row["stratum"] == "merged" or labels.get(row["id"]) in LABELLED]


def run_fetch(sample_file: Path, labels_file: Path, work: Path, runner=run_command) -> dict:
    rows = wanted_for_fetch(read_jsonl(sample_file), load_labels(labels_file))
    counts: dict[str, int] = {}
    for row in rows:
        result = fetch_pr(row, work, runner)
        counts[result] = counts.get(result, 0) + 1
    return counts


# ----- the sandbox command lines -----

def sandbox_command(binds: list[tuple[str, str, str]], command: list[str], *, seconds: int | None = None, proxy: int | None = None) -> list[str]:
    """`bash taste_sandbox.sh` with its binds, its time limit and its proxy port, then `--` and the command. The script sits beside this file, whatever T_DIR is."""
    argv = ["bash", posix(SANDBOX_SCRIPT)]
    for mode, source, target in binds:
        argv += [f"--{mode}", source, target]
    if proxy is not None:
        argv += ["--proxy", str(proxy)]
    if seconds is not None:
        argv += ["--seconds", str(seconds)]
    return [*argv, "--", *command]


def rebuild_command(work: Path, t_dir: Path, pr_slug: str, side: str, seconds: int = REBUILD_SECONDS) -> list[str]:
    """One side of one pair in its own sandbox: that side's tree read-write, meta.json read-only, and its own result folder. The project's code at the base
    cannot reach the head tree or the head's result, nor any other pair's files."""
    folder = Path(work) / pr_slug
    return sandbox_command([("ro", posix(t_dir), "/dawnr/t"), ("rw", posix(folder / side), f"/w/{side}"), ("ro", posix(folder / "meta.json"), "/w/meta.json"),
                            ("rw", posix(folder / f"out-{side}"), "/out")],
                           ["python3", "-B", "/dawnr/t/taste_fresh.py", "scan-pair", "--side", side, "--meta", "/w/meta.json", "--out", "/out/result.json"], seconds=seconds)


def drop_rebuild(folder: Path, reason: str, output: str = "", partial: dict | None = None) -> None:
    """A result for a pair whose sandbox ended without a usable one. What the other side gave (the base result) is kept inside."""
    write_json(Path(folder) / "result.json", {**(partial or {}), "status": "dropped", "reason": reason, "output_tail": tail(output)})


def run_side(work: Path, t_dir: Path, pr_slug: str, side: str, runner, seconds: int) -> tuple[dict | None, object, str]:
    """Run one side's sandbox: its result (None when it left none, or one that does not parse or is not this side's), the exit code and the output."""
    out = Path(work) / pr_slug / f"out-{side}"
    out.mkdir(exist_ok=True)
    (out / "result.json").unlink(missing_ok=True)
    code, output = None, ""
    try:
        done = runner(rebuild_command(work, t_dir, pr_slug, side, seconds), timeout=seconds + 120)
        code, output = done.returncode, (done.stdout or "") + "\n" + (done.stderr or "")
    except subprocess.TimeoutExpired:
        code = "timeout"
    result = read_result(out / "result.json")
    if result is not None and (result.get("side") != side or result.get("status") not in ("scanned", "dropped")):
        result = None
    return result, code, output


def rebuild_one(work: Path, t_dir: Path, pr_slug: str, runner=run_command, seconds: int = REBUILD_SECONDS) -> str:
    """Scan a pair: the base in one sandbox, and, only when the base gave a candidate, the head in another; then join them here and apply the keep rule."""
    folder = Path(work) / pr_slug
    if (folder / "result.json").exists():
        return "skipped"
    meta = read_result(folder / "meta.json") or {}
    base, code, output = run_side(work, t_dir, pr_slug, "base", runner, seconds)
    if base is None:
        drop_rebuild(folder, f"sandbox: exit {code} (base)", output)
        return "dropped"
    result = join_pair(meta, base, None)
    if result["status"] == "partial":
        head, code, output = run_side(work, t_dir, pr_slug, "head", runner, seconds)
        if head is None:
            drop_rebuild(folder, f"sandbox: exit {code} (head)", output, result)
            return "dropped"
        result = join_pair(meta, base, head)
    write_json(folder / "result.json", result)
    return "done"


def run_rebuild(work: Path, t_dir: Path, jobs: int = 3, only: str | None = None, runner=run_command, seconds: int = REBUILD_SECONDS) -> dict:
    wanted = slug(only) if only else None
    folders = sorted(path.name for path in Path(work).iterdir() if (path / "meta.json").is_file() and (wanted is None or path.name == wanted))
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        results = list(pool.map(lambda name: rebuild_one(work, t_dir, name, runner, seconds), folders))
    return {outcome: results.count(outcome) for outcome in sorted(set(results))}


# ----- scan-pair (runs inside the sandbox) -----

def p0_includes(tree: Path, file: str) -> list[str]:
    """The project's root, the file's folder, and every folder named include, inc, src or lib at depth 1 or 2, as paths relative to the root."""
    found = {"."}
    found.add(Path(file).parent.as_posix())
    skip = {".git", "_dawnr_build", "_dawnr_scan"}
    for first in sorted(path for path in Path(tree).iterdir() if path.is_dir() and path.name not in skip):
        if first.name in ("include", "inc", "src", "lib"):
            found.add(first.name)
        for second in sorted(path for path in first.iterdir() if path.is_dir()):
            if second.name in ("include", "inc", "src", "lib"):
                found.add(f"{first.name}/{second.name}")
    rest = sorted(found - {".", Path(file).parent.as_posix()})
    return list(dict.fromkeys([".", Path(file).parent.as_posix(), *rest]))


def build_includes(tree: Path) -> list[str]:
    """_dawnr_build, and every folder under it, up to depth 3, that holds a .h file."""
    build = Path(tree) / "_dawnr_build"
    if not build.is_dir():
        return []
    found = ["_dawnr_build"]
    for root, dirs, files in os.walk(build):
        depth = len(Path(root).relative_to(build).parts)
        dirs.sort()
        if depth >= 3:
            dirs[:] = []
        if depth and any(name.endswith(".h") for name in files):
            found.append(Path(root).relative_to(tree).as_posix())
    return found


def policy_steps(tree: Path) -> list[tuple[str, list[str] | None]]:
    steps: list[tuple[str, list[str] | None]] = [("P0", None)]
    if (Path(tree) / "CMakeLists.txt").is_file():
        steps.append(("P1", ["cmake", "-S", ".", "-B", "_dawnr_build", "-DCMAKE_BUILD_TYPE=Debug"]))
    if (Path(tree) / "configure").is_file():
        steps.append(("P2", ["sh", "./configure"]))
    return steps


def prepare_unit(tree: Path, file: str, function: str, runner=run_command, log: list | None = None):
    """The first step of the prepare policy where the file preprocesses and the function is the file's own: (unit, step, relative includes)."""
    import native_scaffold as scaffold
    tree, log = Path(tree), log if log is not None else []
    last, loaded_without = "no prepare step ran", False
    for step, command in policy_steps(tree):
        note = None
        if command is not None:
            try:
                note = f"exit {runner(command, cwd=tree, timeout=PREPARE_SECONDS).returncode}"
            except subprocess.TimeoutExpired:
                note = f"timeout after {PREPARE_SECONDS} seconds"
            except OSError as error:
                note = f"{type(error).__name__}: {error}"
        includes = p0_includes(tree, file) + (build_includes(tree) if step == "P1" else [])
        try:
            unit = scaffold.load_unit(tree / file, [str(tree / item) for item in includes], [], SCAN_SETTINGS["compiler"], SCAN_SETTINGS["machine"], 120)
            if function not in unit["own"] or function not in unit["functions"]:
                loaded_without = True
                raise ValueError(f"{function} is not a function {file} defines, after preprocessing")
        except Exception as error:      # noqa: BLE001  any failure of one step is that step's outcome, and the next step may work
            last = first_line(f"{type(error).__name__}: {error}")
            log.append({"step": step, "ok": False, "error": last, "prepare": note})
            continue
        log.append({"step": step, "ok": True, "error": None, "prepare": note})
        return unit, step, includes
    raise (FunctionNotFound if loaded_without else Unprepared)(last)


def scan_arguments() -> SimpleNamespace:
    return SimpleNamespace(cbmc="cbmc", timeout=SCAN_SETTINGS["timeout"], compiler=SCAN_SETTINGS["compiler"], memory_limit_mb=SCAN_SETTINGS["memory_limit_mb"],
                           solver=SCAN_SETTINGS["solver"], sample=SCAN_SETTINGS["sample"])


def scan_report(row: dict, file: str, repo: str, revision: str) -> dict:
    """What native_scaffold.scan writes, for one function, so that triage reads it."""
    return {"format": "dawnr-native-scan", "source": Path(file).name, "repository": repo, "revision": revision, "functions": 1, "drafted": 1, "refused": [],
            "verdicts": {row["verdict"]: 1}, "candidates": [row] if row["candidate"] else [], "project_asserts": [row["function"]] if row.get("project_assert") else [],
            "rows": [row], "reminder": "a candidate is not a bug until someone has read it"}


def scan_side(tree: Path, meta: dict, revision: str, runner, log: list, seconds: dict, label: str) -> tuple[dict, str, list[str]]:
    """Prepare the tree, draft the one function and scan it; writes TREE/_dawnr_scan/scan.json. Raises Unprepared or Refused."""
    import native_scaffold as scaffold
    tree = Path(tree)
    started = time.monotonic()
    try:
        unit, step, includes = prepare_unit(tree, meta["file"], meta["function"], runner, log)
    finally:
        seconds[f"{label}_prepare"] = round(time.monotonic() - started, 1)
    root = tree / "_dawnr_scan"
    shutil.rmtree(root, ignore_errors=True)
    started = time.monotonic()
    try:
        try:
            drafted = scaffold.draft(unit, meta["function"], root / meta["function"], Path(meta["file"]).name, SCAN_SETTINGS["machine"], SCAN_SETTINGS["max_length"],
                                     SCAN_SETTINGS["unwind"], meta["repo"], revision)
        except Exception as error:      # noqa: BLE001  a draft that raises is a draft refused
            raise Refused(first_line(f"{type(error).__name__}: {error}")) from error
        if "refused" in drafted:
            raise Refused(str(drafted["refused"]))
        row = scaffold.scan_one(drafted, scan_arguments())
    finally:
        seconds[f"{label}_scan"] = round(time.monotonic() - started, 1)
    write_json(root / "scan.json", scan_report(row, meta["file"], meta["repo"], revision))
    return row, step, includes


def head_clean(row: dict) -> tuple[bool, str]:
    """A head scan that ran clean: not a candidate, a verdict of complete or incomplete, and a sampler that found no failure. Anything else (a timeout, an
    input error, out of memory, a sampler that did not run) proves nothing about the fix, and the pair is not kept."""
    verdict, status = row.get("verdict"), (row.get("sample") or {}).get("status")
    clean = not row.get("candidate") and verdict in CLEAN_VERDICTS and status == "no_failure"
    return clean, f"head verdict {verdict}, sample status {status}"


def side_result(tree: Path, meta: dict, side: str, runner=run_command) -> dict:
    """One side of a pair (`base` or `head`) scanned: its row, its step and its includes, or why it could not be scanned (`does_not_preprocess`,
    `changed_function_not_found` or `draft_refused`). This is all that runs inside a sandbox, and the sandbox holds only that side's tree."""
    seconds: dict[str, float] = {}
    log: list = []
    result = {"side": side, "status": "scanned", "reason": None, "detail": "", "step": None, "includes": [], "row": None, "seconds": seconds, "prepare_log": log}
    try:
        row, result["step"], result["includes"] = scan_side(tree, meta, meta[f"{side}_sha"], runner, log, seconds, side)
    except FunctionNotFound as error:
        result.update(status="dropped", reason="changed_function_not_found", detail=str(error))
    except Unprepared as error:
        result.update(status="dropped", reason="does_not_preprocess", detail=str(error))
    except Refused as error:
        result.update(status="dropped", reason="draft_refused", detail=str(error))
    else:
        result["row"] = row
    return result


def join_pair(meta: dict, base: dict, head: dict | None) -> dict:
    """The result of a pair from its two side results, which is where the keep rule is applied. `head` is None when the head side has not run: a base
    candidate then gives status `partial`, which is never final."""
    result = {"id": meta.get("id"), "function": meta.get("function"), "file": meta.get("file"), "includes": base.get("includes") or [], "defines": [], "base_step": base.get("step"),
              "head_step": None, "base_row": base.get("row"), "head_row": None, "seconds": {**base.get("seconds", {}), **(head or {}).get("seconds", {})},
              "prepare_log": {"base": base.get("prepare_log", []), "head": (head or {}).get("prepare_log", [])}}

    def done(status: str, reason: str, detail: str = "") -> dict:
        result.update(status=status, reason=reason, detail=detail)
        return result

    if base.get("status") != "scanned":
        return done("dropped", base.get("reason") or "scan_pair_error", base.get("detail", ""))
    if not base["row"]["candidate"]:
        return done("dropped", "no_finding_at_base")
    if head is None:
        return done("partial", "head_scan_unfinished")
    if head.get("status") != "scanned":
        return done("dropped", "head_not_comparable", head.get("detail", ""))
    result.update(head_step=head.get("step"), head_includes=head.get("includes"), head_row=head["row"])
    if head["row"]["candidate"]:
        return done("dropped", "still_fails_at_head")
    clean, why = head_clean(head["row"])
    if not clean:
        return done("dropped", "head_not_clean", why)
    return done("kept", "candidate_at_base_clean_at_head")


def scan_pair(meta_file: Path, out: Path, runner=run_command) -> dict:
    """Both sides of a pair in one process: the base, then, when it is a candidate, the head. Writes `out` and returns it. The base result is written (status
    `partial`) before the head side starts. The rebuild does not use this: it runs each side in its own sandbox (`side_result`) and joins them itself."""
    meta = read_json(meta_file)
    folder = Path(meta_file).parent
    base = side_result(folder / "base", meta, "base", runner)
    result = join_pair(meta, base, None)
    write_json(out, result)
    if result["status"] != "partial":
        return result
    result = join_pair(meta, base, side_result(folder / "head", meta, "head", runner))
    write_json(out, result)
    return result


# ----- table -----

def table(sample_file: Path, labels_file: Path, work: Path, out: Path) -> dict:
    """One row for each pair the rebuild kept, with its head verdict. A fix that is in the sample more than once (the same repository, file and function) is one row,
    the first in sample order; the others are written to `OUT.duplicates.jsonl` with `duplicate_of`."""
    labels, rows, counts = load_labels(labels_file), [], {"kept": 0, "no_result": 0, "dropped": 0, "unlabelled": 0, "duplicate": 0}
    first_of: dict[tuple, str] = {}
    duplicates = []
    for row in read_jsonl(sample_file):
        folder = Path(work) / slug(row["id"])
        if not (folder / "result.json").is_file():
            counts["no_result"] += 1
            continue
        result = read_json(folder / "result.json")
        if result.get("status") != "kept":
            counts["dropped"] += 1
            continue
        label = USEFUL if row["stratum"] == "merged" else labels.get(row["id"])
        if label not in LABELLED:
            counts["unlabelled"] += 1
            continue
        meta = read_json(folder / "meta.json")
        group = (row["repo"].lower(), meta["file"], meta["function"])
        if group in first_of:
            duplicates.append({"id": row["id"], "duplicate_of": first_of[group]})
            counts["duplicate"] += 1
            continue
        first_of[group] = row["id"]
        rows.append({"id": row["id"], "repo": row["repo"], "number": row["number"], "stratum": row["stratum"], "function": meta["function"], "file": meta["file"], "label": label,
                     "base_sha": meta["base_sha"], "project": posix(folder / "base"), "scan": posix(folder / "base" / "_dawnr_scan"), "includes": result["includes"],
                     "step": result["base_step"], "head_verdict": (result.get("head_row") or {}).get("verdict")})
        counts["kept"] += 1
    write_jsonl(out, rows)
    write_jsonl(Path(out).with_name(Path(out).stem + ".duplicates.jsonl"), duplicates)
    return counts


# ----- triage-all -----

def triage_command(row: dict, t_dir: Path, out: Path, *, domains: Path | None = None, model: dict | None = None, seconds: int | None = None) -> list[str]:
    """The sandbox line that runs one row's triage with the checkout in T_DIR. `model` is None for --no-model, else
    {"port", "name", "record", "corpus"}. `out` is this row's own output folder, bound at /o; its `r` folder, bound at /r, holds this row's model calls, which
    `triage_all` appends to the run's record file afterwards."""
    name = slug(row["id"])
    binds = [("ro", posix(t_dir), "/dawnr/t"), ("ro", row["project"], "/p"), ("ro", row["scan"], "/s"), ("rw", posix(out), "/o")]
    domain = Path(domains) / f"{name}.json" if domains is not None else None
    use_domain = domain is not None and domain.is_file()
    if use_domain:
        binds.append(("ro", posix(domain), "/d.json"))
    proxy = None
    if model is not None:
        binds += [("rw", posix(Path(out) / "r"), "/r"), ("ro", posix(model["corpus"]), "/c.jsonl")]          # an empty record folder for this row alone
        proxy = int(model["port"])
    command = ["python3", "-B", "/dawnr/t/triage.py", "/s", "/p"]
    for include in row["includes"]:
        command += ["-I", f"/p/{include}"]
    command += ["--source", f"/p/{row['file']}"]
    if use_domain:
        command += ["--domain", "/d.json"]
    command += ["--date", TRIAGE_DATE, "--out", f"/o/{name}-gate", "--json", f"/o/{name}.json"]
    if model is None:
        command.append("--no-model")
    else:
        command += ["--model", "--student", f"127.0.0.1:{int(model['port'])}", "--student-name", model["name"], "--record", f"/r/{Path(model['record']).name}", "--corpus", "/c.jsonl"]
    return sandbox_command(binds, command, seconds=seconds, proxy=proxy)


def git_head(runner, folder: Path) -> str | None:
    try:
        done = runner(["git", "rev-parse", "HEAD"], cwd=Path(folder).parent, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else None


def append_record(source: Path, record: Path) -> None:
    """Add one row's model calls to the run's record file, outside the sandbox."""
    if not source.is_file() or not source.stat().st_size:
        return
    text = source.read_text(encoding="utf-8")
    record.parent.mkdir(parents=True, exist_ok=True)
    with open(record, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(text if text.endswith("\n") else text + "\n")


def triage_all(rows_file: Path, t_dir: Path, name: str, out: Path, *, domains: Path | None = None, model: dict | None = None, seconds: int | None = None,
               head: str | None = None, runner=run_command, now=lambda: dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")) -> dict:
    """Run the triage of one filter's checkout on each row, one sandbox after another. A row with a report is skipped; one whose sandbox fails gets an .error.txt."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    previous = read_json(out / "run.json") if (out / "run.json").is_file() else {}
    options = {"model": model is not None, "student_port": model["port"] if model else None, "student_name": model["name"] if model else None,
               "record": posix(model["record"]) if model else None, "corpus": posix(model["corpus"]) if model else None, "domains": posix(domains) if domains else None,
               "date": TRIAGE_DATE, "seconds": seconds or SANDBOX_SECONDS}
    run = {"name": name, "t_dir": posix(t_dir), "git_head": head or git_head(runner, t_dir), "options": options, "started": previous.get("started") or now(), "ended": None}
    moved = bool(previous.get("git_head") and run["git_head"] and previous["git_head"] != run["git_head"])          # the same path, another commit
    if previous and (previous.get("options") != options or previous.get("t_dir") != posix(t_dir) or moved):
        raise FreshError(f"{out} holds a run with other options, another --dawnr or another commit of it (its run.json); old and new reports must not mix, so use a new --out")
    write_json(out / "run.json", run)
    counts = {"done": 0, "skipped": 0, "failed": 0}
    for row in read_jsonl(rows_file):
        key = slug(row["id"])
        if (out / f"{key}.json").is_file():
            counts["skipped"] += 1
            continue
        (out / f"{key}.error.txt").unlink(missing_ok=True)
        folder = out / f"{key}.out"          # this row's own output folder: one row's code cannot reach another row's files
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        if model is not None:
            (folder / "r").mkdir()
        argv = triage_command(row, t_dir, folder, domains=domains, model=model, seconds=seconds)
        try:
            done = runner(argv, timeout=(seconds or SANDBOX_SECONDS) + 120)
            code, output = done.returncode, (done.stdout or "")[-600:] + "\n" + (done.stderr or "")
        except subprocess.TimeoutExpired:
            code, output = "timeout", ""
        if model is not None:
            append_record(folder / "r" / Path(model["record"]).name, Path(model["record"]))
        if code == 0 and (folder / f"{key}.json").is_file():
            shutil.move(str(folder / f"{key}.json"), str(out / f"{key}.json"))
        if code != 0 or not (out / f"{key}.json").is_file():
            (out / f"{key}.error.txt").write_text(f"exit {code}\n{tail(output, 30, 3000)}\n", encoding="utf-8", newline="\n")
            counts["failed"] += 1
        else:
            counts["done"] += 1
    run["ended"] = now()
    write_json(out / "run.json", run)
    return counts


# ----- score -----

def shares(count: int, of: int) -> float | None:
    return count / of if of else None


def wilson(successes: int, total: int, z: float = 1.96) -> list[float] | None:
    """The 95% Wilson score interval for a share (Wilson 1927, https://doi.org/10.1080/01621459.1927.10502953); None when there is nothing to divide."""
    if not total:
        return None
    p = successes / total
    denominator = 1 + z * z / total
    centre = (p + z * z / (2 * total)) / denominator
    half = z * ((p * (1 - p) / total + z * z / (4 * total * total)) ** 0.5) / denominator
    return [max(0.0, centre - half), min(1.0, centre + half)]


def metrics(labelled: list[tuple[str, str]]) -> dict:
    """The measures of one filter from (label, decision) pairs, each share with its Wilson interval. Shown is show plus unknown."""
    useful = sum(1 for label, _ in labelled if label == USEFUL)
    not_useful = sum(1 for label, _ in labelled if label == NOT_USEFUL)
    shown = [(label, decision) for label, decision in labelled if decision in SHOWN]
    held = [(label, decision) for label, decision in labelled if decision == "hold"]
    useful_shown = sum(1 for label, _ in shown if label == USEFUL)
    not_useful_shown = sum(1 for label, _ in shown if label == NOT_USEFUL)
    not_useful_held = sum(1 for label, _ in held if label == NOT_USEFUL)
    return {"n": len(labelled), "useful": useful, "not_useful": not_useful, "shown": len(shown), "held": len(held), "useful_shown": useful_shown, "not_useful_shown": not_useful_shown,
            "not_useful_held": not_useful_held, "unused_among_shown": shares(not_useful_shown, len(shown)), "sensitivity": shares(useful_shown, useful),
            "specificity": shares(not_useful_held, not_useful), "unused_among_shown_ci": wilson(not_useful_shown, len(shown)), "sensitivity_ci": wilson(useful_shown, useful),
            "specificity_ci": wilson(not_useful_held, not_useful)}


def verdict_of(measures: dict) -> dict:
    """Pass (pre-registered): unused_among_shown under 0.10, sensitivity and specificity at least 0.5. Too few rows of either label states nothing."""
    unused, sensitivity, specificity = measures["unused_among_shown"], measures["sensitivity"], measures["specificity"]
    checks = {"unused_below_bar": unused is not None and unused < PASS_UNUSED_BELOW, "sensitivity_at_least_half": sensitivity is not None and sensitivity >= PASS_SENSITIVITY,
              "specificity_at_least_half": specificity is not None and specificity >= PASS_SPECIFICITY}
    if measures["useful"] < MIN_ROWS or measures["not_useful"] < MIN_ROWS:
        verdict = "too_few"
    else:
        verdict = "pass" if all(checks.values()) else "fail"
    return {"verdict": verdict, "checks": checks, "min_rows": MIN_ROWS}


def baselines(useful: int, not_useful: int) -> dict:
    total = useful + not_useful
    show_all = {"n": total, "useful": useful, "not_useful": not_useful, "shown": total, "held": 0, "unused_among_shown": shares(not_useful, total), "sensitivity": 1.0 if useful else None,
                "specificity": 0.0 if not_useful else None, "unused_among_shown_ci": wilson(not_useful, total)}
    hide_all = {"n": total, "useful": useful, "not_useful": not_useful, "shown": 0, "held": total, "unused_among_shown": None, "sensitivity": 0.0 if useful else None,
                "specificity": 1.0 if not_useful else None, "unused_among_shown_ci": None}
    return {"show_all": {**show_all, **verdict_of(show_all)}, "hide_all": {**hide_all, **verdict_of(hide_all)}}


def cell_of(row: dict) -> str | None:
    cell = f"{row['stratum']}_{row['label']}"
    return cell if cell in CELLS else None


def pass_rates(checked: list[dict]) -> dict:
    """The share of a stratum's checks that passed. A check that GitHub would not answer (`gh_error`, `unavailable`) says nothing about whether the pull request
    would have passed, so it is left out of n and counted beside the rate. The walk stops at the check that fills the quota, which is inverse binomial sampling
    (Haldane 1945, https://doi.org/10.1093/biomet/33.3.222), under which k / n is biased upward and (k - 1) / (n - 1) is unbiased: it is used when the stratum's
    passes equal its quota (written in each record), and the plain share otherwise."""
    out = {}
    for stratum in STATES:
        records = [record for record in checked if record["stratum"] == stratum]
        counted = [record for record in records if record["reason"] not in UNANSWERED]
        passed = sum(1 for record in counted if record["reason"] == "ok")
        quota = records[-1].get("quota") if records else None
        plain = shares(passed, len(counted))
        unbiased = (passed - 1) / (len(counted) - 1) if quota is not None and passed == quota and passed > 1 and len(counted) > 1 else None
        out[stratum] = {"passed": passed, "checked": len(counted), "unanswered": len(records) - len(counted), "quota": quota, "plain": plain, "unbiased": unbiased,
                        "used": unbiased if unbiased is not None else plain, "basis": "(k-1)/(n-1)" if unbiased is not None else "k/n"}
    return out


def label_counts(sampled: dict, labels: dict[str, str]) -> dict:
    """The useful, not_useful and other labels of each stratum's sample. A merged pull request is useful by its outcome; an unmerged one has the labeller's word."""
    counts = {"merged": {"useful": len(sampled["merged"]), "not_useful": 0, "other": 0}}
    unmerged = [labels.get(row["id"]) for row in sampled["unmerged"]]
    counts["unmerged"] = {"useful": unmerged.count(USEFUL), "not_useful": unmerged.count(NOT_USEFUL), "other": sum(1 for label in unmerged if label not in LABELLED)}
    return counts


def estimate_inputs(rows: list[dict], frame: list[dict], checked: list[dict], labels: dict[str, str], work: Path, duplicates: set[str] | None = None) -> dict:
    """Everything the all-pull-requests estimate takes from outside a run: for each cell, W = frame count * pass rate * label share * yield. The pass rate is the
    unbiased one where the walk stopped at its quota (M10); every input is written beside the estimate."""
    frame_count = {stratum: sum(1 for row in frame if row["stratum"] == stratum) for stratum in STATES}
    rates = pass_rates(checked)
    sampled = {stratum: [record["row"] for record in checked if record["stratum"] == stratum and record["reason"] == "ok"] for stratum in STATES}
    unmerged_labelled = [row for row in sampled["unmerged"] if labels.get(row["id"]) in LABELLED]
    label_share = {"merged_useful": 1.0}
    for label in LABELLED:
        label_share[f"unmerged_{label}"] = shares(sum(1 for row in unmerged_labelled if labels[row["id"]] == label), len(unmerged_labelled))

    def folder_fetched(row):
        if row["id"] in (duplicates or set()):          # a second copy of a fix was fetched but is not a row: it is not a try at a new one
            return False
        folder = Path(work) / slug(row["id"])
        return (folder / "meta.json").exists() or (folder / "dropped.json").exists()

    cells = {"merged_useful": [row for row in sampled["merged"]], "unmerged_useful": [row for row in unmerged_labelled if labels[row["id"]] == USEFUL],
             "unmerged_not_useful": [row for row in unmerged_labelled if labels[row["id"]] == NOT_USEFUL]}
    out = {"_pass_rates": rates, "_labels": label_counts(sampled, labels)}
    for cell, members in cells.items():
        stratum = "merged" if cell.startswith("merged") else "unmerged"
        fetched = sum(1 for row in members if folder_fetched(row))
        kept = sum(1 for row in rows if cell_of(row) == cell)
        yield_ = shares(kept, fetched)
        parts = (frame_count[stratum], rates[stratum]["used"], label_share[cell], yield_)
        weight = None if any(part is None for part in parts) else parts[0] * parts[1] * parts[2] * parts[3]
        out[cell] = {"frame_count": frame_count[stratum], "pass_rate": rates[stratum]["used"], "pass_rate_plain": rates[stratum]["plain"], "pass_rate_basis": rates[stratum]["basis"], "unanswered_checks": rates[stratum]["unanswered"],
                     "label_share": label_share[cell], "sampled": len(members), "fetched": fetched, "kept": kept, "yield": yield_, "weight": weight,
                     "frame_weight_without_fetched_rows": bool(frame_count[stratum] and not fetched)}
    return out


def estimate(inputs: dict, shown_share: dict[str, float | None]) -> dict:
    """The unused share among shown findings at the mix of all pull requests in the frame: W(unmerged, not useful) * s / sum(W * s)."""
    parts = {}
    for cell in CELLS:
        share_shown = shown_share.get(cell)
        weight = inputs[cell]["weight"]
        parts[cell] = 0.0 if not weight or share_shown is None else weight * share_shown
    total = sum(parts.values())
    return {"value": parts["unmerged_not_useful"] / total if total else None, "shown_share": shown_share, "weighted_shown": parts, "inputs": inputs}


class ScoreRefused(FreshError):
    def __init__(self, problems: list[tuple[str, str, str]]):
        self.problems = problems
        super().__init__("; ".join(f"{run}: {pr_id}: {why}" for run, pr_id, why in problems))


def read_run(name: str, directory: Path, rows: list[dict], accept: set[str] | None = None) -> tuple[list[dict], list[tuple[str, str, str]]]:
    """Each row's decision in one run, and the problems that make the run unscorable. In a run that used the model, a row whose checklist got no JSON object
    (`taste.parsed` false, which is what a failed request gives, since a failed request is an empty reply) or whose `model_error` is set is refused. A row
    in `accept` (by id or folder name) was read by hand in the record, the model did answer, and it scores as triage decided it."""
    accept = accept or set()
    problems, scored = [], []
    for row in rows:
        key = slug(row["id"])
        if (Path(directory) / f"{key}.error.txt").is_file():
            problems.append((name, row["id"], "error.txt"))
            continue
        path = Path(directory) / f"{key}.json"
        if not path.is_file():
            problems.append((name, row["id"], "report missing"))
            continue
        report = read_json(path)
        entries = [entry for entry in report.get("rows") or [] if entry.get("function") == row["function"]]
        if len(entries) != 1:
            problems.append((name, row["id"], f"{len(entries)} report rows for the function"))
            continue
        entry = entries[0]
        if str(entry.get("reason", "")).startswith(FAILED_ROW):
            problems.append((name, row["id"], "triage failed on the row"))
            continue
        decision = entry.get("decision")
        if decision not in ("show", "unknown", "hold"):
            problems.append((name, row["id"], f"decision {decision!r} is not show, unknown or hold"))
            continue
        used = bool((report.get("model") or {}).get("used"))
        accepted = False
        if used:
            if entry.get("model_error") is not None:
                problems.append((name, row["id"], "model_error"))
                continue
            taste = entry.get("taste")
            if isinstance(taste, dict) and taste.get("parsed") is False:
                if key not in accept:
                    problems.append((name, row["id"], "model reply held no JSON"))
                    continue
                accepted = True
        scored.append({"id": row["id"], "label": row["label"], "stratum": row["stratum"], "decision": decision, "rule": entry.get("rule"), "overruled": entry.get("overruled"),
                       "model_used": used, "accepted_unparsed": accepted, "gate_error": (entry.get("gate") or {}).get("outcome") == "gate_error",
                       "head_verdict": row.get("head_verdict")})
    return scored, problems


def drop_counts(frame_file: Path, checked: list[dict], work: Path) -> dict:
    counts: dict[str, dict[str, int]] = {"frame": {}, "checked": {}, "fetch": {}, "rebuild": {}}

    def add(section, reason):
        counts[section][reason] = counts[section].get(reason, 0) + 1

    for row in read_jsonl(Path(frame_file).parent / "dropped.jsonl"):
        add("frame", row.get("reason", "?"))
    for record in checked:
        if record["reason"] != "ok":
            add("checked", record["reason"])
    for folder in sorted(Path(work).iterdir()) if Path(work).is_dir() else []:
        if (folder / "dropped.json").is_file():
            add("fetch", read_json(folder / "dropped.json").get("reason", "?"))
        if (folder / "result.json").is_file():
            result = read_json(folder / "result.json")
            if result.get("status") == "dropped":
                add("rebuild", result.get("reason", "?"))
            else:
                add("rebuild", "kept")
    return counts


def score(rows_file: Path, runs: dict[str, Path], checked_file: Path, frame_file: Path, labels_file: Path, work: Path, accept_unparsed: list[str] | None = None) -> dict:
    rows = read_jsonl(rows_file)
    checked, frame, labels = read_jsonl(checked_file), read_jsonl(frame_file), load_labels(labels_file)
    accept = {slug(item.strip()) for item in accept_unparsed or [] if item.strip()}
    results, problems = {}, [("rows", row["id"], "label differs from the labels file") for row in rows if row["stratum"] == "unmerged" and labels.get(row["id"]) != row["label"]]
    for name, directory in runs.items():
        results[name], found = read_run(name, directory, rows, accept)
        problems += found
    if problems:
        raise ScoreRefused(problems)
    duplicates = {row["id"] for row in read_jsonl(Path(rows_file).with_name(Path(rows_file).stem + ".duplicates.jsonl"))}
    inputs = estimate_inputs(rows, frame, checked, labels, work, duplicates)
    summary = {"runs": {}, "rows": len(rows), "duplicates": len(duplicates), "estimate_inputs": inputs, "drops": drop_counts(frame_file, checked, work), "labels": inputs["_labels"],
               "kept_by_head_verdict": {}, "accepted_unparsed": {}}
    for row in rows:
        verdict = row.get("head_verdict") or "unknown"
        summary["kept_by_head_verdict"][verdict] = summary["kept_by_head_verdict"].get(verdict, 0) + 1
    used_accept = set()
    for name, scored in results.items():
        measures = metrics([(item["label"], item["decision"]) for item in scored])
        shown_share = {}
        for cell in CELLS:
            members = [item for item in scored if cell_of(item) == cell]
            shown_share[cell] = shares(sum(1 for item in members if item["decision"] in SHOWN), len(members))
        complete = [item for item in scored if item["head_verdict"] == "complete"]
        complete_measures = metrics([(item["label"], item["decision"]) for item in complete])
        complete_base = baselines(complete_measures["useful"], complete_measures["not_useful"])
        summary["runs"][name] = {**measures, **verdict_of(measures), "estimate": estimate(inputs, shown_share),
                                 "model_used": any(item["model_used"] for item in scored), "gate_errors": sum(1 for item in scored if item["gate_error"]),
                                 "head_complete": {**complete_measures, "baselines": {key: {name: value[name] for name in ("unused_among_shown", "sensitivity", "specificity")} for key, value in complete_base.items()}},
                                 "decisions": {item["id"]: {"label": item["label"], "decision": item["decision"], "rule": item["rule"], "overruled": item["overruled"],
                                                            "head_verdict": item["head_verdict"], "gate_error": item["gate_error"]} for item in scored}}
        summary["accepted_unparsed"][name] = [item["id"] for item in scored if item["accepted_unparsed"]]
        used_accept |= {slug(item["id"]) for item in scored if item["accepted_unparsed"]}
    summary["accepted_unparsed_not_used"] = sorted(accept - used_accept)
    any_run = next(iter(results.values()), [])
    useful = sum(1 for item in any_run if item["label"] == USEFUL)
    not_useful = sum(1 for item in any_run if item["label"] == NOT_USEFUL)
    summary["baselines"] = baselines(useful, not_useful)
    for name, base in summary["baselines"].items():
        base["estimate"] = estimate(inputs, {cell: 1.0 if name == "show_all" else 0.0 for cell in CELLS})
    return summary


def fmt(value) -> str:
    return "-" if value is None else (f"{value:.3f}" if isinstance(value, float) else str(value))


def fmt_ci(share, interval) -> str:
    return fmt(share) if interval is None else f"{fmt(share)} [{interval[0]:.2f},{interval[1]:.2f}]"


def verdict_text(run: dict) -> str:
    """The verdict with the upper end of the unused share's interval, which is the number a pass has to be read with."""
    interval = run.get("unused_among_shown_ci")
    return run["verdict"] if interval is None else f"{run['verdict']} (unused upper bound {interval[1]:.2f})"


def summary_table(summary: dict) -> str:
    head = ("name", "n", "useful", "not_useful", "shown", "held", "unused_shown [95% Wilson]", "sens [95%]", "spec [95%]", "verdict", "all_PR_est", "gate_errors")
    lines = [head]
    for name, run in [*summary["runs"].items(), *summary["baselines"].items()]:
        lines.append((name, fmt(run["n"]), fmt(run["useful"]), fmt(run["not_useful"]), fmt(run["shown"]), fmt(run["held"]), fmt_ci(run["unused_among_shown"], run.get("unused_among_shown_ci")),
                      fmt_ci(run["sensitivity"], run.get("sensitivity_ci")), fmt_ci(run["specificity"], run.get("specificity_ci")), verdict_text(run), fmt(run["estimate"]["value"]),
                      fmt(run.get("gate_errors"))))
    widths = [max(len(str(line[index])) for line in lines) for index in range(len(head))]
    text = "\n".join("  ".join(str(cell).ljust(widths[index]) for index, cell in enumerate(line)) for line in lines) + "\n"
    text += "labels: " + json.dumps(summary["labels"], sort_keys=True) + f"; duplicates left out of the rows: {summary['duplicates']}\n"
    rates = {cell: summary["estimate_inputs"][cell] for cell in CELLS}
    text += "estimate pass rates: " + "; ".join(f"{cell} {fmt(item['pass_rate'])} by {item['pass_rate_basis']} (plain {fmt(item['pass_rate_plain'])}, {item['unanswered_checks']} checks unanswered)"
                                               for cell, item in rates.items()) + "\n"
    text += "kept by head verdict: " + json.dumps(summary["kept_by_head_verdict"], sort_keys=True) + "\n"
    for name, run in summary["runs"].items():
        complete = run["head_complete"]
        shown_all = complete["baselines"]["show_all"]["unused_among_shown"]
        text += f"{name}, rows whose head verdict is complete (exploratory; the verdict above governs): n={complete['n']} useful={complete['useful']} not_useful={complete['not_useful']} " \
                f"unused_shown={fmt(complete['unused_among_shown'])} sens={fmt(complete['sensitivity'])} spec={fmt(complete['specificity'])}; show_all unused={fmt(shown_all)}, " \
                f"hide_all sens={fmt(complete['baselines']['hide_all']['sensitivity'])} spec={fmt(complete['baselines']['hide_all']['specificity'])}\n"
        if summary["accepted_unparsed"].get(name):
            text += f"{name}: scored with an unparsed model reply, accepted by hand: {', '.join(summary['accepted_unparsed'][name])}\n"
    if summary.get("accepted_unparsed_not_used"):
        text += f"--accept-unparsed ids that matched no unparsed row: {', '.join(summary['accepted_unparsed_not_used'])}\n"
    for cell in CELLS:
        if summary["estimate_inputs"][cell]["frame_weight_without_fetched_rows"]:
            text += f"estimate cell {cell}: the frame has its stratum, but no pull request of this cell was fetched, so it adds nothing to the estimate\n"
    return text


# ----- command line -----

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    item = sub.add_parser("collect", help="search closed C pull requests that mention a bounds defect, and make the frame (Windows, gh)")
    item.add_argument("--since", required=True)
    item.add_argument("--until", required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--exclude-corpus", type=Path, default=DEFAULT_CORPUS)
    item.add_argument("--exclude-manifest", type=Path, default=DEFAULT_MANIFEST)
    item.add_argument("--exclude-repo", action="append", default=[])
    item = sub.add_parser("sample", help="walk each stratum in a seeded order, checking pull requests until the quota passes (Windows, gh)")
    item.add_argument("--frame", type=Path, required=True)
    item.add_argument("--seed", required=True)
    item.add_argument("--merged", type=int, required=True)
    item.add_argument("--unmerged", type=int, required=True)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("threads", help="write each unmerged pull request's thread for the labeller (Windows, gh)")
    item.add_argument("--sample", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("fetch", help="fetch each labelled pull request at its base and head (WSL, network, runs no project code)")
    item.add_argument("--sample", type=Path, required=True)
    item.add_argument("--labels", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item = sub.add_parser("rebuild", help="scan each fetched pair in the sandbox (WSL)")
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--dawnr", type=Path, required=True, help="the t/ folder whose taste_fresh.py runs inside the sandbox")
    item.add_argument("--jobs", type=int, default=3)
    item.add_argument("--only", default=None)
    item = sub.add_parser("scan-pair", help="inside the sandbox: scan one side of a pair, or both sides in one process")
    item.add_argument("--side", choices=("base", "head", "both"), default="both")
    item.add_argument("--meta", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("table", help="one row for each pair the rebuild kept")
    item.add_argument("--sample", type=Path, required=True)
    item.add_argument("--labels", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item = sub.add_parser("triage-all", help="run one filter's triage on each row, in the sandbox (WSL)")
    item.add_argument("--rows", type=Path, required=True)
    item.add_argument("--dawnr", type=Path, required=True, help="the t/ folder of the filter being measured")
    item.add_argument("--name", required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--domains", type=Path, default=None)
    item.add_argument("--head", default=None, help="the filter's git head, when git cannot read it from here")
    item.add_argument("--seconds", type=int, default=None, help="the sandbox's time limit for each row (default: the sandbox's own, 1800)")
    mode = item.add_mutually_exclusive_group(required=True)
    mode.add_argument("--no-model", action="store_true")
    mode.add_argument("--model", action="store_true")
    item.add_argument("--student-port", type=int, default=None)
    item.add_argument("--student-name", default=None)
    item.add_argument("--record", type=Path, default=None)
    item.add_argument("--corpus", type=Path, default=None)
    item = sub.add_parser("score", help="score each run against the labels, with the baselines and the all-pull-request estimate")
    item.add_argument("--rows", type=Path, required=True)
    item.add_argument("--run", action="append", required=True, metavar="NAME=DIR")
    item.add_argument("--checked", type=Path, required=True)
    item.add_argument("--frame", type=Path, required=True)
    item.add_argument("--labels", type=Path, required=True)
    item.add_argument("--work", type=Path, required=True)
    item.add_argument("--out", type=Path, required=True)
    item.add_argument("--accept-unparsed", action="append", default=[], metavar="ID[,ID...]",
                      help="rows the model answered, not in JSON, that were read by hand in the record: they score as triage decided them, and are listed")
    return parser


def main(argv=None, runner=run_command, sleep=time.sleep) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    def say(data) -> None:
        sys.stdout.write(json.dumps(data, sort_keys=True) + "\n")

    try:
        if args.command == "collect":
            say(collect(args.since, args.until, args.out, exclude_corpus=args.exclude_corpus, exclude_manifest=args.exclude_manifest, exclude_repos=args.exclude_repo, runner=runner, sleep=sleep))
        elif args.command == "sample":
            say(sample(args.frame, args.seed, {"merged": args.merged, "unmerged": args.unmerged}, args.out, runner=runner, sleep=sleep))
        elif args.command == "threads":
            say(threads(args.sample, args.out, runner=runner, sleep=sleep))
        elif args.command == "fetch":
            say(run_fetch(args.sample, args.labels, args.work, runner))
        elif args.command == "rebuild":
            say(run_rebuild(args.work, args.dawnr, args.jobs, args.only, runner))
        elif args.command == "scan-pair" and args.side != "both":
            try:
                result = side_result(Path(args.meta).parent / args.side, read_json(args.meta), args.side)
            except Exception as error:      # noqa: BLE001  a crash of the scan is that side's outcome
                result = {"side": args.side, "status": "dropped", "reason": "scan_pair_error", "detail": first_line(f"{type(error).__name__}: {error}")}
            write_json(args.out, result)
            say({"side": args.side, "status": result["status"], "reason": result["reason"]})
        elif args.command == "scan-pair":
            try:
                result = scan_pair(args.meta, args.out)
            except Exception as error:      # noqa: BLE001  a crash of the scan is that pair's outcome; a partial result (the base row) is kept inside it
                kept = read_json(args.out) if Path(args.out).is_file() else {}
                write_json(args.out, {**kept, "status": "dropped", "reason": "scan_pair_error", "detail": first_line(f"{type(error).__name__}: {error}")})
                return 0
            say({"status": result["status"], "reason": result["reason"]})
        elif args.command == "table":
            say(table(args.sample, args.labels, args.work, args.out))
        elif args.command == "triage-all":
            model = None
            if args.model:
                if not (args.student_port and args.student_name and args.record and args.corpus):
                    parser.error("--model needs --student-port, --student-name, --record and --corpus")
                model = {"port": args.student_port, "name": args.student_name, "record": args.record, "corpus": args.corpus}
            say(triage_all(args.rows, args.dawnr, args.name, args.out, domains=args.domains, model=model, seconds=args.seconds, head=args.head, runner=runner))
        elif args.command == "score":
            runs = {}
            for text in args.run:
                name, _, directory = text.partition("=")
                if not name or not directory:
                    parser.error(f"--run takes NAME=DIR, not {text!r}")
                runs[name] = Path(directory)
            accept = [part for text in args.accept_unparsed for part in text.split(",")]
            summary = score(args.rows, runs, args.checked, args.frame, args.labels, args.work, accept)
            write_json(args.out, summary)
            sys.stdout.write(summary_table(summary))
            sys.stdout.write("drops: " + json.dumps(summary["drops"], sort_keys=True) + "\n")
    except ScoreRefused as error:
        print("score refused: these rows cannot be scored; fix or rerun them and score again", file=sys.stderr)
        for run, pr_id, why in error.problems:
            print(f"  {run}\t{pr_id}\t{why}", file=sys.stderr)
        return 1
    except (FreshError, OSError, LookupError, ValueError, subprocess.SubprocessError) as error:
        print(f"taste_fresh: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
