"""Controls for the nearest past findings: rare words rank first, only earlier rows, never the finding's own twin, never an excluded label."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import taste_retrieve as retrieve


def row(id, created="2026-06-01", label="useful", twin_of=None, title="", where="", input="", sender="program", wrong=""):
    return {
        "format": "dawnr-taste-corpus/1", "id": id, "url": f"https://github.com/{id[3:].replace('#', '/pull/')}", "project": "acme/widget",
        "created": created, "closed": created, "label": label, "basis": "merged", "twin_of": twin_of,
        "card": {"title": title, "where": where, "input": input, "sender": sender, "wrong": wrong}, "card_model": "m",
    }


def query(id="card:1", date="2026-12-01", **fields):
    base = {"title": "", "where": "", "input": "", "sender": "program", "wrong": ""}
    base.update(fields)
    return {"id": id, "origin": "scan", "project": "acme/widget", "date": date, **base}


def ids(rows):
    return [r["id"] for r in rows]


def test_tokens_split_identifiers():
    got = retrieve.tokens("uvWtf8ToUtf16 coap_opt_parse")
    assert "utf16" in got and "opt" in got and "parse" in got
    assert "coap_opt_parse" in got and "uvwtf8toutf16" in got
    assert all(t == t.lower() for t in got)


def test_tokens_acronym_and_empty():
    assert "http" in retrieve.tokens("HTTPServer") and "server" in retrieve.tokens("HTTPServer")
    assert retrieve.tokens("") == []
    assert retrieve.tokens("--- ;;") == []


def test_card_text_reads_both_shapes():
    r = row("pr:a/b#1", title="Fix overflow", where="parse()", input="len = 0", sender="network", wrong="reads past")
    top = query(title="Fix overflow", where="parse()", input="len = 0", sender="network", wrong="reads past")
    for part in ("Fix overflow", "parse()", "len = 0", "network", "reads past"):
        assert part in retrieve.card_text(r)
        assert part in retrieve.card_text(top)
    assert retrieve.card_text(r) == retrieve.card_text(top)


def test_rare_words_rank_first():
    rows = [
        row("pr:a/b#1", title="parse the header", wrong="reads past the end"),
        row("pr:a/b#2", title="parse the header", wrong="uvWtf8ToUtf16 surrogate pair truncated"),
        row("pr:a/b#3", title="rename a variable", wrong="style only"),
    ]
    q = query(title="parse the header", wrong="uvWtf8ToUtf16 surrogate truncated")
    assert ids(retrieve.nearest(q, rows))[0] == "pr:a/b#2"


def test_later_or_same_day_rows_never_returned():
    rows = [
        row("pr:a/b#1", created="2026-11-30", wrong="overflow"),
        row("pr:a/b#2", created="2026-12-01", wrong="overflow"),
        row("pr:a/b#3", created="2026-12-02", wrong="overflow"),
        row("pr:a/b#4", created="", wrong="overflow"),
    ]
    assert ids(retrieve.nearest(query(date="2026-12-01", wrong="overflow"), rows)) == ["pr:a/b#1"]


def test_corpus_row_as_query_uses_created_and_twin():
    rows = [
        row("pr:a/b#1", created="2026-05-01", wrong="overflow"),
        row("pr:a/b#2", created="2026-05-02", wrong="overflow", twin_of="pr:a/b#9"),
        row("pr:a/b#3", created="2026-05-03", wrong="overflow"),
    ]
    q = row("pr:a/b#5", created="2026-05-03", twin_of="pr:a/b#1", wrong="overflow")
    assert ids(retrieve.nearest(q, rows)) == ["pr:a/b#2"]


def test_own_id_twin_and_twins_of_card_never_returned():
    rows = [
        row("card:1", wrong="overflow"),
        row("pr:a/b#2", wrong="overflow"),
        row("pr:a/b#3", wrong="overflow", twin_of="card:1"),
        row("pr:a/b#4", wrong="overflow"),
    ]
    q = query(id="card:1", wrong="overflow")
    q["twin_of"] = "pr:a/b#2"
    assert ids(retrieve.nearest(q, rows)) == ["pr:a/b#4"]


def test_excluded_and_none_never_returned():
    rows = [row(f"pr:a/b#{i}", label=lab, wrong="overflow") for i, lab in
            enumerate(("excluded", "none", "useful", "not_useful", "weak_not_useful"), 1)]
    assert ids(retrieve.nearest(query(wrong="overflow"), rows)) == ["pr:a/b#3", "pr:a/b#4", "pr:a/b#5"]


def test_k_respected_and_ties_by_id():
    rows = [row(f"pr:a/b#{i}", wrong="overflow") for i in (7, 3, 10, 1, 5, 2, 9)]
    q = query(wrong="overflow")
    got = ids(retrieve.nearest(q, rows))
    assert got == sorted(got) and len(got) == 5
    assert ids(retrieve.nearest(q, rows, k=2)) == got[:2]
    assert retrieve.nearest(q, rows, k=0) == []


def test_rows_unchanged_and_unrelated_not_returned():
    rows = [row("pr:a/b#1", wrong="overflow"), row("pr:a/b#2", sender="network", wrong="completely different words")]
    got = retrieve.nearest(query(wrong="overflow"), rows)
    assert got == [rows[0]] and got[0] is rows[0]


def test_empty_corpus_and_no_date():
    assert retrieve.nearest(query(wrong="overflow"), []) == []
    q = query(wrong="overflow")
    del q["date"]
    try:
        retrieve.nearest(q, [row("pr:a/b#1", wrong="overflow")])
    except ValueError as err:
        assert "date" in str(err)
    else:
        raise AssertionError("a card with no date must be refused")


def test_dates_compare_by_day_not_by_string():
    rows = [
        row("pr:a/b#1", created="2026-12-01", wrong="overflow"),
        row("pr:a/b#2", created="2026-11-30T23:59:00Z", wrong="overflow"),
        row("pr:a/b#3", created="2026-12-01T00:00:00Z", wrong="overflow"),
    ]
    assert ids(retrieve.nearest(query(date="2026-12-01T10:00:00Z", wrong="overflow"), rows)) == ["pr:a/b#2"]
    assert ids(retrieve.nearest(query(date="2026-12-01", wrong="overflow"), rows)) == ["pr:a/b#2"]


def test_row_with_a_date_that_is_not_iso_is_never_returned():
    rows = [row("pr:a/b#1", created="12/05/2026", wrong="overflow"), row("pr:a/b#2", created="Dec 5 2026", wrong="overflow"),
            row("pr:a/b#3", created=20261205, wrong="overflow"), row("pr:a/b#4", created="2026-1-5", wrong="overflow"),
            row("pr:a/b#5", created="2026-05-01", wrong="overflow")]
    assert ids(retrieve.nearest(query(date="2026-12-01", wrong="overflow"), rows)) == ["pr:a/b#5"]


def test_card_with_a_date_that_is_not_iso_is_refused():
    for bad in ("12/05/2026", "2026-12", "yesterday", 20261201):
        q = query(wrong="overflow")
        q["date"] = bad
        try:
            retrieve.nearest(q, [row("pr:a/b#1", wrong="overflow")])
        except ValueError:
            continue
        raise AssertionError(f"a card dated {bad!r} must be refused")


def test_siblings_of_the_same_twin_group_never_returned():
    rows = [
        row("pr:a/b#1", wrong="overflow"),
        row("pr:a/b#2", wrong="overflow", twin_of="pr:a/b#1"),
        row("pr:a/b#3", wrong="overflow", twin_of="pr:a/b#1"),
        row("pr:a/b#4", wrong="overflow", twin_of="pr:a/b#9"),
        row("pr:a/b#5", wrong="overflow"),
    ]
    refiled = row("pr:a/b#2", created="2026-12-05", wrong="overflow", twin_of="pr:a/b#1")
    assert ids(retrieve.nearest(refiled, rows)) == ["pr:a/b#4", "pr:a/b#5"]
    original = row("pr:a/b#1", created="2026-12-05", wrong="overflow")
    assert ids(retrieve.nearest(original, rows)) == ["pr:a/b#4", "pr:a/b#5"]


def test_row_with_no_label_never_returned():
    unlabelled = row("pr:a/b#1", wrong="overflow")
    del unlabelled["label"]
    rows = [unlabelled, row("pr:a/b#2", wrong="overflow")]
    assert ids(retrieve.nearest(query(wrong="overflow"), rows)) == ["pr:a/b#2"]
