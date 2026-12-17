"""Controls for the pull request corpus: pages read, rows kept or dropped, labels in order, first text only, nothing private in a public row."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import taste_corpus as corpus
import taste_record as record

LABELS = Path(__file__).resolve().parent / "taste" / "labels.json"
ME = "someone"
GOOD = '{"where": "parse() in a.c", "input": "len = 0", "sender": "network", "wrong": "reads past the end"}'


def pr(number, repo="acme/widget", state="CLOSED", created="2026-11-02T10:00:00Z", closed="2026-11-20T09:00:00Z", closer="maintainer",
       body="Fixes a bug.", title="Fix overflow", private=False, owner=None, edits=None, comments=None):
    return {
        "number": number, "title": title, "url": f"https://github.com/{repo}/pull/{number}", "state": state,
        "createdAt": created, "closedAt": None if state == "OPEN" else closed,
        "mergedAt": closed if state == "MERGED" else None,
        "additions": 1, "deletions": 1, "changedFiles": 1, "body": body,
        "repository": {"nameWithOwner": f"{repo}", "isPrivate": private, "isFork": False, "owner": {"login": owner or repo.split("/")[0]}},
        "userContentEdits": {"nodes": edits or []},
        "timelineItems": {"nodes": [] if closer is None else [{"actor": {"login": closer}, "closer": None}]},
        "comments": {"nodes": comments or []}, "reviews": {"nodes": []},
    }


def page(nodes, more=False):
    return json.dumps({"data": {"viewer": {"pullRequests": {"pageInfo": {"hasNextPage": more, "endCursor": "c"}, "nodes": nodes}}}})


def write_pages(tmp_path, *pages):
    path = tmp_path / "prs.json"
    path.write_text("".join(pages), encoding="utf-8")
    return path


@pytest.fixture
def manual():
    return json.loads(LABELS.read_text(encoding="utf-8"))


def scripted(calls):
    def decode(conversations, temperature, salt, _first, max_new):
        calls.append(conversations[0])
        return [(GOOD, True, 0)]
    return decode


# pages and bodies

def test_labels_file_has_the_pinned_sets(manual):
    assert set(manual) == {"landed", "fixed_otherwise", "not_useful", "sweeps"}
    assert len(manual["landed"]["prs"]) == 6 and len(manual["fixed_otherwise"]) == 5 and len(manual["not_useful"]) == 4
    assert manual["sweeps"][0]["repository_prefix"] == "PX4/"


def test_load_pages_joins_concatenated_pages_and_drops_repeats(tmp_path):
    a, b, c = pr(1), pr(2), pr(3)
    path = write_pages(tmp_path, page([a, b], more=True), "\n", page([b, c]))
    assert [p["number"] for p in corpus.load_pages(path)] == [1, 2, 3]


def test_load_pages_empty_file_is_no_pull_requests(tmp_path):
    assert corpus.load_pages(write_pages(tmp_path)) == []


def test_first_body_takes_earliest_edit_over_later_one():
    edits = [{"editedAt": "2026-11-09T00:00:00Z", "diff": "LATER"}, {"editedAt": "2026-11-02T10:00:00Z", "diff": "FIRST"},
             {"editedAt": "2026-11-05T00:00:00Z", "diff": "MIDDLE"}]
    assert corpus.first_body(pr(1, body="CURRENT", edits=edits)) == "FIRST"


def test_first_body_without_edits_is_the_body():
    assert corpus.first_body(pr(1, body="CURRENT")) == "CURRENT"
    assert corpus.first_body({**pr(1, body="CURRENT"), "userContentEdits": None}) == "CURRENT"
    assert corpus.first_body(pr(1, body=None)) == ""


def test_first_body_with_edits_never_falls_back_to_the_current_body():
    assert corpus.first_body(pr(1, body="CURRENT", edits=[{"editedAt": "2026-11-02T10:00:00Z", "diff": None}])) == ""


def test_strip_private_removes_only_the_named_lines():
    text = "\n".join([
        "Plain line one.", "Signed-off-by: A Person <a.person@example.org>", "write to someone@example.org please",
        "Made with Claude Code", "an ANTHROPIC note", "reviewed by Copilot", "ask ChatGPT", "Generated With a tool", "found by dawnr",
        "Plain line two, with @ alone and #12.",
    ])
    assert corpus.strip_private(text) == "Plain line one.\nPlain line two, with @ alone and #12."


def test_strip_private_handles_crlf_and_empty():
    assert corpus.strip_private("a\r\nclaude\r\nb") == "a\nb"
    assert corpus.strip_private("") == ""


def test_twin_of_reads_supersedes_in_the_same_repository():
    assert corpus.twin_of(pr(2, repo="PX4/PX4-Autopilot", body="Supersedes #29113\n\nmore")) == "pr:PX4/PX4-Autopilot#29113"
    assert corpus.twin_of(pr(2, body="This supersedes #7.")) == "pr:acme/widget#7"
    assert corpus.twin_of(pr(2, body="Nothing here")) is None


def test_twin_of_reads_the_first_text_not_a_later_edit():
    edits = [{"editedAt": "2026-11-02T10:00:00Z", "diff": "first text"}]
    assert corpus.twin_of(pr(2, body="Supersedes #9", edits=edits)) is None


# labels, in the order label.py checked them

def test_merged_is_useful(manual):
    assert corpus.label(pr(1, state="MERGED"), manual, ME) == ("useful", "merged")


def test_landed_key_is_useful_with_the_landed_basis(manual):
    assert corpus.label(pr(23600, repo="curl/curl"), manual, ME) == ("useful", "landed as a commit by a maintainer")


def test_fixed_otherwise_key_gives_its_basis(manual):
    assert corpus.label(pr(4864, repo="meta/zstd"), manual, ME) == ("useful", "fixed by a later pull request")


def test_not_useful_key_gives_its_tag(manual):
    assert corpus.label(pr(29134, repo="PX4/PX4-Autopilot"), manual, ME) == ("not_useful", "input no real sender emits")


def test_not_useful_key_wins_over_open(manual):
    assert corpus.label(pr(29661, repo="PX4/PX4-Autopilot", state="OPEN"), manual, ME) == ("not_useful", "misconfiguration, not a defect")


def test_merged_wins_over_not_useful_key(manual):
    assert corpus.label(pr(29134, repo="PX4/PX4-Autopilot", state="MERGED"), manual, ME) == ("useful", "merged")


def test_open_is_none(manual):
    assert corpus.label(pr(5, state="OPEN"), manual, ME) == ("none", "open")


def test_closed_by_the_account_is_excluded(manual):
    assert corpus.label(pr(5, closer=ME), manual, ME) == ("excluded", "closed by the account (fork deleted, withdrawn, or refiled)")


def test_sweep_by_someone_else_is_weak(manual):
    row = pr(40, repo="PX4/PX4-Autopilot", closed="2026-10-13T08:00:00Z")
    assert corpus.label(row, manual, ME) == ("weak_not_useful", "closed in a sweep with no comment")
    row = pr(41, repo="PX4/PX4-Autopilot", closed="2026-10-14T23:59:00Z")
    assert corpus.label(row, manual, ME)[0] == "weak_not_useful"


def test_sweep_needs_the_prefix_the_day_and_someone_else(manual):
    assert corpus.label(pr(40, repo="other/px4", closed="2026-10-13T08:00:00Z"), manual, ME)[0] == "none"
    assert corpus.label(pr(40, repo="PX4/PX4-Autopilot", closed="2026-10-15T08:00:00Z"), manual, ME)[0] == "none"
    assert corpus.label(pr(40, repo="PX4/PX4-Autopilot", closed="2026-10-13T08:00:00Z", closer=ME), manual, ME)[0] == "excluded"


def test_unknown_closer_is_excluded(manual):
    assert corpus.label(pr(5, closer=None), manual, ME) == ("excluded", "closer unknown")


def test_closed_by_someone_else_with_no_key_is_none(manual):
    assert corpus.label(pr(5), manual, ME) == ("none", "closed by someone else with no recorded reason")


# public rows

def test_public_row_shape_and_no_private_key():
    card = {"where": "w", "input": "i", "sender": "network", "wrong": "x"}
    row = corpus.public_row(pr(7, repo="PX4/PX4-Autopilot", state="MERGED", body="BODY", comments=[{"author": {"login": "m"}, "body": "COMMENT"}]),
                            "useful", "merged", card, "model-1", "pr:PX4/PX4-Autopilot#3")
    assert row == {"format": "dawnr-taste-corpus/1", "id": "pr:PX4/PX4-Autopilot#7", "url": "https://github.com/PX4/PX4-Autopilot/pull/7",
                   "project": "PX4/PX4-Autopilot", "created": "2026-11-02", "closed": "2026-11-20", "label": "useful", "basis": "merged",
                   "twin_of": "pr:PX4/PX4-Autopilot#3", "card": {"title": "Fix overflow", **card}, "card_model": "model-1"}
    assert not {"body", "comments", "reviews", "text"} & set(row)
    assert "BODY" not in json.dumps(row) and "COMMENT" not in json.dumps(row)


def test_public_row_open_has_no_closed_date():
    card = {"where": "w", "input": "i", "sender": "unknown", "wrong": "x"}
    assert corpus.public_row(pr(7, state="OPEN"), "none", "open", card, "m", None)["closed"] is None


def test_public_row_scrubs_mentions_emails_and_words_from_card_and_title():
    card = {"where": "ask @maintainer in a.c", "input": "mail me@example.org", "sender": "network", "wrong": "Claude says so"}
    row = corpus.public_row(pr(7, title="Fix dawnr finding for @someone"), "none", "open", card, "m", None)
    text = json.dumps({k: v for k, v in row.items() if k != "format"}).lower()     # the format name itself says dawnr
    assert "@" not in text
    for word in ("claude", "anthropic", "copilot", "chatgpt", "generated with", "dawnr", "signed-off-by"):
        assert word not in text


# build

def build_inputs(tmp_path):
    keep = pr(1, state="MERGED", body="Fix.\nSigned-off-by: N <n@example.org>\nthanks Claude\nthe real text",
              comments=[{"author": {"login": "maintainer"}, "body": "COMMENTMARK nice"}])
    other = pr(2, repo="PX4/PX4-Autopilot", closed="2026-10-13T08:00:00Z", body="Supersedes #1\nbody two")
    openpr = pr(3, state="OPEN", body="open body")
    secret = pr(4, repo="acme/hidden", private=True, body="PRIVATEMARK")
    mine = pr(5, repo=f"{ME}/own", owner=ME, body="OWNMARK")
    raw = write_pages(tmp_path, page([keep, other], more=True), page([openpr, secret, mine, keep]))
    return raw


def run_build(tmp_path, calls=None):
    calls = [] if calls is None else calls
    raw = build_inputs(tmp_path)
    pub, priv = tmp_path / "out" / "corpus.jsonl", tmp_path / "priv" / "bodies.jsonl"
    rec = record.Recorder(tmp_path / "calls.jsonl", "model-1")
    counts = corpus.build(raw, LABELS, ME, rec, scripted(calls), pub, priv)
    return counts, pub, priv, calls


def test_build_counts_and_drops_private_and_own(tmp_path):
    counts, pub, priv, _ = run_build(tmp_path)
    assert counts == {"useful": 1, "weak_not_useful": 1, "none": 1}
    rows = [json.loads(line) for line in pub.read_text(encoding="utf-8").splitlines()]
    assert sorted(r["id"] for r in rows) == ["pr:PX4/PX4-Autopilot#2", "pr:acme/widget#1", "pr:acme/widget#3"]
    assert all(r["format"] == "dawnr-taste-corpus/1" and r["card_model"] == "model-1" for r in rows)
    by_id = {r["id"]: r for r in rows}
    assert by_id["pr:PX4/PX4-Autopilot#2"]["twin_of"] == "pr:PX4/PX4-Autopilot#1"
    assert by_id["pr:acme/widget#1"]["card"] == {"title": "Fix overflow", "where": "parse() in a.c", "input": "len = 0", "sender": "network",
                                                  "wrong": "reads past the end"}


def test_build_public_file_holds_no_body_comment_email_or_name(tmp_path):
    _, pub, priv, calls = run_build(tmp_path)
    text = pub.read_text(encoding="utf-8")
    for needle in ("COMMENTMARK", "PRIVATEMARK", "OWNMARK", "the real text", "open body", "@", "maintainer", "Signed-off-by"):
        assert needle not in text
    # the model saw the first text with the private lines gone, and no comment
    seen = " ".join(m["content"] for call in calls for m in call)
    assert "the real text" in seen and "Signed-off-by" not in seen and "n@example.org" not in seen and "COMMENTMARK" not in seen
    assert "Claude" not in seen


def test_build_private_rows_hold_id_and_stripped_text_only(tmp_path):
    _, _, priv, _ = run_build(tmp_path)
    rows = {json.loads(line)["id"]: json.loads(line) for line in priv.read_text(encoding="utf-8").splitlines()}
    assert set(rows) == {"pr:PX4/PX4-Autopilot#2", "pr:acme/widget#1", "pr:acme/widget#3"}
    assert rows["pr:acme/widget#1"] == {"id": "pr:acme/widget#1", "text": "Fix.\nthe real text"}


def build_with_cache(tmp_path, leave_out=None):
    kept = pr(1, state="MERGED", body="kept body")
    left = pr(2, repo="Someone-Private/toy", body="LEFTMARK")
    raw = write_pages(tmp_path, page([kept, left]))
    if leave_out is not None:
        (tmp_path / "leave-out.json").write_text(json.dumps(leave_out), encoding="utf-8")
    pub, priv = tmp_path / "out" / "corpus.jsonl", tmp_path / "priv" / "bodies.jsonl"
    counts = corpus.build(raw, LABELS, ME, record.Recorder(tmp_path / "calls.jsonl", "model-1"), scripted([]), pub, priv)
    return counts, pub, priv


def test_a_repository_whose_owner_is_in_the_cache_leave_out_file_reaches_neither_file(tmp_path):
    counts, pub, priv = build_with_cache(tmp_path, {"owners": ["someone-private"], "why": "a private person's own projects"})
    assert counts == {"useful": 1}
    for path in (pub, priv):
        text = path.read_text(encoding="utf-8")
        assert "Someone-Private" not in text and "LEFTMARK" not in text and "acme/widget" in text


def test_with_no_leave_out_file_in_the_cache_nothing_is_left_out(tmp_path):
    counts, pub, _ = build_with_cache(tmp_path)
    assert counts == {"useful": 1, "none": 1}
    assert "Someone-Private/toy" in pub.read_text(encoding="utf-8")


def test_the_labels_file_names_no_owner_to_leave_out():
    assert "leave" not in LABELS.read_text(encoding="utf-8").lower()


def test_build_again_asks_no_model(tmp_path):
    _, pub, _, calls = run_build(tmp_path)
    first = pub.read_text(encoding="utf-8")
    again = []
    raw = tmp_path / "prs.json"
    rec = record.Recorder(tmp_path / "calls.jsonl", "model-1", replay=True)
    corpus.build(raw, LABELS, ME, rec, scripted(again), pub, tmp_path / "priv" / "bodies.jsonl")
    assert again == [] and pub.read_text(encoding="utf-8") == first


# fetch command line

def test_query_is_the_old_query_plus_the_three_additions():
    assert "$endCursor" in corpus.QUERY and "isPrivate" in corpus.QUERY
    assert "owner { login }" in corpus.QUERY
    assert "userContentEdits(first: 100) { nodes { editedAt diff } }" in corpus.QUERY
    assert "comments(last: 8)" in corpus.QUERY


def test_fetch_command_pages_the_query():
    command = corpus.fetch_command()
    assert command[:4] == ["gh", "api", "graphql", "--paginate"]
    assert "query=" + corpus.QUERY in command


# export for training

def test_export_training_rows_from_corpus_and_marks(tmp_path):
    card = {"title": "T", "where": "w", "input": "i", "sender": "network", "wrong": "x"}
    rows = [{"id": f"pr:a/b#{n}", "project": "a/b", "label": label, "basis": basis, "card": card}
            for n, label, basis in ((1, "useful", "merged"), (2, "not_useful", "speculative"), (3, "weak_not_useful", "sweep"),
                                    (4, "excluded", "x"), (5, "none", "open"))]
    path = tmp_path / "corpus.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    marks = tmp_path / "marks.jsonl"
    marks.write_text(
        json.dumps({"format": "dawnr-taste-mark/1", "id": "f1", "value": "useful", "why": "", "at": "t"}) + "\n\n"
        + json.dumps({"format": "dawnr-taste-mark/1", "id": "f2", "value": "not-useful", "why": "no sender", "at": "t"}) + "\n", encoding="utf-8")
    out = tmp_path / "train" / "chat.jsonl"
    assert corpus.export_training(path, marks, out) == 4
    got = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert len(got) == 4 and all(set(g) == {"messages"} and [m["role"] for m in g["messages"]] == ["system", "user", "assistant"] for g in got)
    system = "You judge whether a finding from a code checker is worth a maintainer's time. Answer with one JSON object."
    assert all(g["messages"][0]["content"] == system for g in got)
    assert json.loads(got[0]["messages"][2]["content"]) == {"decision": "show", "basis": "merged"}
    assert json.loads(got[1]["messages"][2]["content"]) == {"decision": "hold", "basis": "speculative"}
    user = got[0]["messages"][1]["content"]
    assert user.splitlines()[0].endswith("a/b") and "T" in user.splitlines()[1]
    for name in ("where", "input", "sender", "wrong"):
        assert any(line.startswith(name) and card[name] in line for line in user.splitlines())
    assert got[2]["messages"][1]["content"] == "Finding f1"
    assert json.loads(got[2]["messages"][2]["content"]) == {"decision": "show", "basis": ""}
    assert got[3]["messages"][1]["content"] == "Finding f2: no sender"
    assert json.loads(got[3]["messages"][2]["content"]) == {"decision": "hold", "basis": "no sender"}


def test_export_training_missing_marks_is_zero_rows(tmp_path):
    path = tmp_path / "corpus.jsonl"
    path.write_text("", encoding="utf-8")
    assert corpus.export_training(path, tmp_path / "none.jsonl", tmp_path / "o.jsonl") == 0
    assert (tmp_path / "o.jsonl").read_text(encoding="utf-8") == ""


def test_export_training_refuses_an_unknown_mark_value(tmp_path):
    path = tmp_path / "corpus.jsonl"
    path.write_text("", encoding="utf-8")
    marks = tmp_path / "m.jsonl"
    marks.write_text(json.dumps({"id": "f", "value": "maybe", "why": ""}) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="maybe"):
        corpus.export_training(path, marks, tmp_path / "o.jsonl")


# command line

def test_main_requires_login(tmp_path, capsys):
    with pytest.raises(SystemExit):
        corpus.main(["build", "--cache", str(tmp_path)])
    with pytest.raises(SystemExit):
        corpus.main(["fetch", "--cache", str(tmp_path)])
    assert "--login" in capsys.readouterr().err
