#!/usr/bin/env python3
"""The nearest past findings to one finding, from the pull request record, using only rows dated before it.

    tokens(text) -> list of lowercase words, identifiers also split at "_" and at camel case
    card_text(row) -> title plus where, input, sender and wrong, from a corpus row or a flat card
    nearest(card, corpus, k=5) -> up to k corpus rows, best first

Ranking is BM25 (k1 = 1.2, b = 0.75) over card_text. The statistics (document frequency, average length) come only from the rows
that are eligible for this card, so a row from the card's future cannot move a score (Kang et al. 2022, arXiv:2202.05982, on
leakage inflating results). A row is eligible when its `created` day is strictly before the card's day (the first ten characters,
YYYY-MM-DD; a date that does not start that way makes a row ineligible and a card refused), its label is present and not
`excluded` or `none`, and it is not in the card's twin group (the group of a row is its `twin_of`, or its id when it has none).
Terms are scored in sorted order so equal scores do not differ in the last bit between runs. A row with no score (no word in common) is not returned: it is not near. Ties are ordered by id.

The query is a Task 9 card (fields at the top level, date in `date`) or a corpus row (fields under `card`, date in `created`).

Sources: https://staff.city.ac.uk/~sbrp622/papers/foundations_bm25_review.pdf (Robertson and Zaragoza 2009, section 3.2 for the
formula; the idf here is the non-negative log(1 + (N - n + 0.5) / (n + 0.5)) form), https://arxiv.org/abs/2101.06804 (Liu et al.,
nearest examples as in-context examples).
"""
from __future__ import annotations

import math
import re
from collections import Counter

K1 = 1.2
B = 0.75
SKIPPED_LABELS = ("excluded", "none")
CARD_FIELDS = ("title", "where", "input", "sender", "wrong")

_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WORD = re.compile(r"[A-Za-z0-9_]+")
# One camel-case piece: an acronym before a capitalised word, a word with its digits, an acronym with its digits, or bare digits.
_PIECE = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+[0-9]*|[A-Z]+[0-9]*|[0-9]+")


def tokens(text: str) -> list[str]:
    """Lowercase words. A word that is an identifier also yields its parts, so `coap_opt_parse` gives itself, `coap`, `opt` and `parse`."""
    out: list[str] = []
    for word in _WORD.findall(text or ""):
        whole = word.lower().strip("_")
        if not whole:
            continue
        out.append(whole)
        parts = [p.lower() for seg in word.split("_") for p in _PIECE.findall(seg)]
        if parts != [whole]:
            out.extend(parts)
    return out


def card_text(row: dict) -> str:
    """The title and the four card fields as one string, from a corpus row (under `card`) or a flat card."""
    fields = row["card"] if isinstance(row.get("card"), dict) else row
    return "\n".join(str(fields.get(name) or "") for name in CARD_FIELDS)


def _day(value) -> str | None:
    """The YYYY-MM-DD at the start of an ISO date or datetime, or None when the value is not one."""
    if isinstance(value, str) and _DAY.match(value):
        return value[:10]
    return None


def _eligible(card: dict, corpus: list[dict], day: str) -> list[dict]:
    own = card.get("id")
    twin = card.get("twin_of")
    group = twin or own
    keep = []
    for r in corpus:
        created = _day(r.get("created"))
        if created is None or created >= day:
            continue
        if r.get("label") in (None, *SKIPPED_LABELS):
            continue
        if r.get("id") == own or (twin is not None and r.get("id") == twin):
            continue
        if own is not None and r.get("twin_of") == own:
            continue
        if group is not None and (r.get("twin_of") or r.get("id")) == group:
            continue
        keep.append(r)
    return keep


def nearest(card: dict, corpus: list[dict], k: int = 5) -> list[dict]:
    """Up to k rows of `corpus` nearest to `card`, best first, all dated before the card. Raises ValueError when the card has no date."""
    day = _day(card.get("date") or card.get("created"))
    if day is None:
        raise ValueError("the card has no date (date or created) that starts YYYY-MM-DD, so no row can be shown to be from before it")
    rows = _eligible(card, corpus, day)
    if k <= 0 or not rows:
        return []
    docs = [Counter(tokens(card_text(r))) for r in rows]
    lengths = [sum(d.values()) for d in docs]
    avg = sum(lengths) / len(lengths) or 1.0
    n = len(rows)
    freq: Counter = Counter()
    for d in docs:
        freq.update(d.keys())
    scored = []
    query = set(tokens(card_text(card)))
    for r, d, length in zip(rows, docs, lengths):
        score = 0.0
        for term in sorted(query):
            tf = d.get(term, 0)
            if not tf:
                continue
            idf = math.log(1 + (n - freq[term] + 0.5) / (freq[term] + 0.5))
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * length / avg))
        if score > 0:
            scored.append((-score, str(r.get("id")), r))
    scored.sort(key=lambda s: (s[0], s[1]))
    return [r for _, _, r in scored[:k]]
