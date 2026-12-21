#!/usr/bin/env python3
"""The pull requests one account opened, as finding cards with labels, and no bodies, comments, quotes or names in the public file.

    fetch(login, cache) -> Path               gh api graphql --paginate, raw pages to cache/prs.json (private: bodies and comments)
    build(raw, manual, login, recorder, decode, public_out, private_out) -> counts by label
    export_training(corpus, marks, out) -> number of chat rows

A pull request opened in a private repository, in the account's own repository or in a repository of an owner on the leave-out list is
dropped. The leave-out list is leave-out.json in the cache folder, {"owners": [...], "why": "..."}: it is kept with the private record
so that no name on it enters the repository, and a cache with no such file leaves nothing out. The label is about the finding, not
the pull request: merged, landed as a commit or fixed another way is useful; closed with a stated reason is not useful; closed in a
sweep with no comment is weak not useful; closed by the account is excluded; open (or closed with no recorded reason) is none.
The sets of keys and the sweeps are in taste/labels.json, with neutral reason tags only.

The card is written by a model from the title and the FIRST version of the text only (the earliest userContentEdit), so a later
edit, a comment or the close cannot leak the outcome into the card (Kang et al. 2022, arXiv:2202.05982, on later text leaking labels).
A public row holds the card, the label, a reason tag and the link. The text the model read goes to the private file.

The raw pages hold bodies and comments: the caller passes a cache folder outside the repository.

Sources: https://docs.github.com/en/graphql/reference/objects#usercontentedit, https://docs.github.com/en/graphql/reference/objects#pullrequest
INVENTED: searched t/ for a GitHub pull request reader (gh, graphql): none. The query and the label order are ported from the
owner's private pull request scripts.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import taste_cards as cards
import taste_record as record

FORMAT = "dawnr-taste-corpus/1"
LABELS_FILE = Path(__file__).resolve().parent / "taste" / "labels.json"
CORPUS_FILE = Path(__file__).resolve().parent / "taste" / "corpus.jsonl"
LABELS = ("useful", "not_useful", "weak_not_useful", "excluded", "none")

QUERY = """query($endCursor: String) {
  viewer {
    pullRequests(first: 25, after: $endCursor, orderBy: {field: CREATED_AT, direction: DESC}) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title url state createdAt closedAt mergedAt additions deletions changedFiles
        body
        userContentEdits(first: 100) { nodes { editedAt diff } }
        repository { nameWithOwner isPrivate isFork owner { login } }
        timelineItems(itemTypes: [CLOSED_EVENT], last: 1) { nodes { ... on ClosedEvent { actor { login } closer { __typename ... on Commit { oid } } } } }
        comments(last: 8) { nodes { author { login } body createdAt } }
        reviews(last: 6) { nodes { author { login } state body } }
      }
    }
  }
}
"""

# a line with any of these is dropped before a model reads it and before the text is kept
PRIVATE_WORDS = ("claude", "anthropic", "copilot", "chatgpt", "generated with", "dawnr")
EMAIL = re.compile(r"[\w.+%-]+@[\w-]+(?:\.[\w-]+)+")
MENTION = re.compile(r"@[\w][\w-]*")
SUPERSEDES = re.compile(r"\bsupersedes\s+#(\d+)", re.IGNORECASE)
PRIVATE_LINE = re.compile("|".join([r"signed-off-by:", EMAIL.pattern] + [re.escape(w) for w in PRIVATE_WORDS]), re.IGNORECASE)
SCRUB = re.compile("|".join([EMAIL.pattern, MENTION.pattern, r"signed-off-by:?"] + [re.escape(w) for w in PRIVATE_WORDS]), re.IGNORECASE)


# reading the record

def fetch_command() -> list[str]:
    return ["gh", "api", "graphql", "--paginate", "-f", "query=" + QUERY]


def whoami_command() -> list[str]:
    return ["gh", "api", "user", "--jq", ".login"]


def fetch(login: str, cache: Path) -> Path:
    """The query reads the signed-in account (viewer): refuse when that is not `login`."""
    who = subprocess.run(whoami_command(), capture_output=True, check=False)
    if who.returncode != 0:
        raise SystemExit(f"fetch: gh could not name the signed-in account: {who.stderr.decode('utf-8', 'replace').strip()}")
    signed_in = who.stdout.decode("utf-8", "replace").strip()
    if signed_in.lower() != login.lower():
        raise SystemExit(f"fetch: gh is signed in as {signed_in}, not {login}")
    done = subprocess.run(fetch_command(), capture_output=True, check=False)
    if done.returncode != 0:
        raise SystemExit(f"fetch: gh failed: {done.stderr.decode('utf-8', 'replace').strip()}")
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    path = cache / "prs.json"
    path.write_bytes(done.stdout)
    return path


def load_pages(path: Path) -> list[dict]:
    """`gh api graphql --paginate` writes one JSON document per page, one after another."""
    text = Path(path).read_text(encoding="utf-8")
    decoder, index, seen, out = json.JSONDecoder(), 0, set(), []
    while True:
        while index < len(text) and text[index].isspace():
            index += 1
        if index >= len(text):
            break
        page, index = decoder.raw_decode(text, index)
        for node in (((page.get("data") or {}).get("viewer") or {}).get("pullRequests") or {}).get("nodes") or []:
            if node["url"] not in seen:
                seen.add(node["url"])
                out.append(node)
    return out


def first_body(pr: dict) -> str:
    """The text as first written: the earliest edit's diff. With no edits the body is the first text."""
    edits = [e for e in ((pr.get("userContentEdits") or {}).get("nodes") or []) if e and e.get("editedAt")]
    if not edits:
        return pr.get("body") or ""
    return min(edits, key=lambda e: e["editedAt"]).get("diff") or ""      # never the current body: it may hold later text


def strip_private(text: str) -> str:
    return "\n".join(line for line in re.split(r"\r?\n", text) if not PRIVATE_LINE.search(line))


def twin_of(pr: dict) -> str | None:
    found = SUPERSEDES.search(first_body(pr))
    return f"pr:{pr['repository']['nameWithOwner']}#{found.group(1)}" if found else None


def key_of(pr: dict) -> str:
    return f"{pr['repository']['nameWithOwner']}#{pr['number']}"


def label(pr: dict, manual: dict, login: str) -> tuple[str, str]:
    """(label, basis), checked in this order: merged or landed, fixed another way, a stated reason, open, closed by the account,
    a sweep, closer unknown, anything else."""
    key = key_of(pr)
    nodes = (pr.get("timelineItems") or {}).get("nodes") or []
    closer = ((nodes[-1] or {}).get("actor") or {}).get("login") if nodes else None
    if pr["state"] == "MERGED":
        return "useful", "merged"
    if key in manual["landed"]["prs"]:
        return "useful", manual["landed"]["basis"]
    if key in manual["fixed_otherwise"]:
        return "useful", manual["fixed_otherwise"][key]
    if key in manual["not_useful"]:
        return "not_useful", manual["not_useful"][key]
    if pr["state"] == "OPEN":
        return "none", "open"
    if closer is not None and closer.lower() == login.lower():
        return "excluded", "closed by the account (fork deleted, withdrawn, or refiled)"
    day = (pr.get("closedAt") or "")[:10]
    for sweep in manual["sweeps"]:
        if key.startswith(sweep["repository_prefix"]) and day in sweep["closed_on"] and closer is not None:
            return "weak_not_useful", sweep["basis"]
    if closer is None:
        return "excluded", "closer unknown"
    return "none", "closed by someone else with no recorded reason"


# rows

def scrub(text: str) -> str:
    """Nothing that names a person or a tool in a public field: addresses, mentions and the words stripped from the text."""
    return re.sub(r"[ \t]{2,}", " ", SCRUB.sub("", text)).strip()


def public_row(pr: dict, label: str, basis: str, card: dict, model: str, twin: str | None) -> dict:
    closed = (pr.get("closedAt") or "")[:10] or None
    return {
        "format": FORMAT, "id": "pr:" + key_of(pr), "url": pr["url"], "project": pr["repository"]["nameWithOwner"],
        "created": pr["createdAt"][:10], "closed": closed, "label": label, "basis": basis, "twin_of": twin,
        "card": {"title": scrub(pr["title"]), **{name: scrub(str(card[name])) or "unknown" for name in cards.FIELDS}},
        "card_model": model,
    }


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def leave_out_owners(path: Path) -> list[str]:
    """The owners whose repositories stay out of the public file, from the leave-out file kept beside the raw pages; none when there is no file."""
    path = Path(path)
    if not path.is_file():
        return []
    return [owner for owner in json.loads(path.read_text(encoding="utf-8-sig")).get("owners") or [] if isinstance(owner, str)]


def build(raw: Path, manual: Path, login: str, recorder: record.Recorder, decode, public_out: Path, private_out: Path) -> dict:
    manual_sets = json.loads(Path(manual).read_text(encoding="utf-8"))
    public, private, counts = [], [], {}
    skipped = {login.lower(), *(owner.lower() for owner in leave_out_owners(Path(raw).parent / "leave-out.json"))}
    for pr in load_pages(raw):
        repo = pr["repository"]
        if repo["isPrivate"] or (repo.get("owner") or {}).get("login", "").lower() in skipped:
            continue
        name, basis = label(pr, manual_sets, login)
        text = strip_private(first_body(pr))
        card = cards.write_card(pr["title"], text, recorder, decode)
        public.append(public_row(pr, name, basis, card, recorder.model, twin_of(pr)))
        private.append({"id": "pr:" + key_of(pr), "text": text})
        counts[name] = counts.get(name, 0) + 1
    order = sorted(range(len(public)), key=lambda i: (public[i]["created"], public[i]["id"]))
    write_jsonl(public_out, [public[i] for i in order])
    write_jsonl(private_out, [private[i] for i in order])
    return counts


# training rows

JUDGE = "You judge whether a finding from a code checker is worth a maintainer's time. Answer with one JSON object."


def chat(user: str, decision: str, basis: str) -> dict:
    return {"messages": [{"role": "system", "content": JUDGE}, {"role": "user", "content": user},
                         {"role": "assistant", "content": json.dumps({"decision": decision, "basis": basis})}]}


def export_training(corpus: Path, marks: Path, out: Path) -> int:
    rows = []
    for line in Path(corpus).read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        if row["label"] not in ("useful", "not_useful"):
            continue
        card = row["card"]
        user = "\n".join([f"Project: {row['project']}", f"Title: {card['title']}"] + [f"{name}: {card[name]}" for name in cards.FIELDS])
        rows.append(chat(user, "show" if row["label"] == "useful" else "hold", row["basis"]))
    if Path(marks).exists():
        for number, line in enumerate(Path(marks).read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            mark = json.loads(line)
            decision = {"useful": "show", "not-useful": "hold"}.get(mark["value"])
            if decision is None:
                raise ValueError(f"{marks} line {number}: mark value {mark['value']!r} is neither useful nor not-useful")
            why = mark.get("why") or ""
            rows.append(chat("Finding " + mark["id"] + (": " + why if why else ""), decision, why))
    write_jsonl(out, rows)
    return len(rows)


# command line

def refuse_decode(*_args, **_kwargs):
    raise LookupError("replay: no model is called")


def run_build(a) -> dict:
    recorder = record.Recorder(a.calls or Path(a.cache) / "calls.jsonl", a.model, replay=a.replay)
    if a.replay:
        decode = refuse_decode
    else:
        import python_beside
        decode = python_beside.api_decode(a.api, [a.host], a.model)
    counts = build(Path(a.cache) / "prs.json", a.manual, a.login, recorder, decode, a.public_out, a.private_out or Path(a.cache) / "bodies.jsonl")
    print(json.dumps(counts, sort_keys=True))
    return counts


def main(argv=None) -> int:
    top = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = top.add_subparsers(dest="command", required=True)

    def account(p):
        p.add_argument("--login", required=True, help="the account whose pull requests these are")
        p.add_argument("--cache", type=Path, required=True, help="private folder outside the repository: prs.json, bodies.jsonl, calls.jsonl, and leave-out.json (owners to leave out) if any")

    def building(p):
        account(p)
        p.add_argument("--manual", type=Path, default=LABELS_FILE)
        p.add_argument("--public-out", type=Path, default=CORPUS_FILE)
        p.add_argument("--private-out", type=Path, help="default: bodies.jsonl in the cache")
        p.add_argument("--calls", type=Path, help="recorded model calls, default: calls.jsonl in the cache")
        p.add_argument("--model", required=True, help="model name, kept on every card")
        p.add_argument("--host", help="host:port or base URL of the model server")
        p.add_argument("--api", default="openai", choices=("openai", "ollama"))
        p.add_argument("--replay", action="store_true", help="answer from recorded calls only; no model is called")

    account(sub.add_parser("fetch", help="read every pull request of the account with gh"))
    building(sub.add_parser("build", help="label the cached pull requests and write the public and private files"))
    building(sub.add_parser("refresh", help="fetch again, then build: labels follow pull requests that closed or merged"))
    train = sub.add_parser("export-training", help="chat rows from the corpus and the marks")
    train.add_argument("--corpus", type=Path, default=CORPUS_FILE)
    train.add_argument("--marks", type=Path, required=True)
    train.add_argument("--out", type=Path, required=True)
    a = top.parse_args(argv)

    if a.command == "export-training":
        print(export_training(a.corpus, a.marks, a.out), "rows")
        return 0
    if a.command in ("build", "refresh") and not a.replay and not a.host:
        top.error("--host is required unless --replay")
    if a.command in ("fetch", "refresh"):
        print(fetch(a.login, a.cache))
    if a.command in ("build", "refresh"):
        run_build(a)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
