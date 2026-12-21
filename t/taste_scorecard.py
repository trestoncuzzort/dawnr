#!/usr/bin/env python3
"""The scorecard: how many of the findings a person is shown went unused, and what holding findings back costs.

    score(rows) -> dict            per split and set, and for the pooled test set
    model_default(rows) -> str     "off" or "on": whether `dawnr triage` runs the model step by default

A row is {"id", "set": "pr" | "scan" | "fixture", "split": "train" | "test", "label", "decision", "decided_by": "rule" | "model" | "none"}.

- Shown means the decision is show or unknown. An unknown row is shown to the person, so it counts as shown.
- Unused means the label is not_useful. weak_not_useful (closed in a sweep with no comment) is counted in its own fields, `weak_shown` and
  `weak_held`, and never as unused: nobody said the finding was wrong. A weak row is still a finding that was shown or held, so it is in
  the denominators. A row with any other label is ignored.
- `unused_among_shown` is the share of shown findings that went unused: the "effective false positives" of Sadowski et al. 2018, "Lessons
  from Building Static Analysis Tools at Google" (https://6826.csail.mit.edu/2020/papers/google-analysis-cacm.pdf), where a finding that
  is shown and not acted on is a false positive whatever the tool believed.
- `useful_held` is the useful findings that were held, out of all useful findings.
- `show_all_unused_share` is the same share when nothing is held. `rules_only_unused_share` holds only what a rule decided and treats every
  other row as shown, which is the run with no model.
- The pooled test set is the rows with split `test` and set `pr` or `scan`. The fixtures are a control (each one backs a merged fix, so a
  hold on one is a real bug hidden) and are reported under their own set, never pooled.
- `model_default` looks only at rows the model held in the test split: "off" when it held more useful findings than not-useful ones.

Every share is {"count", "of", "share"}, with `share` null when `of` is 0.

INVENTED: the layout of the result, and the weak rows being in the denominators. The measures are the design's (dawnr 5.9); the
split by date follows Pendlebury et al. 2019, "TESSERACT: Eliminating Experimental Bias in Malware Classification across Space and Time"
(arXiv:1807.07838, https://arxiv.org/abs/1807.07838), which reports a classifier on data from after its training data and not from a random split.
"""
from __future__ import annotations

SETS = ("pr", "scan", "fixture")
SPLITS = ("train", "test")
POOLED = ("pr", "scan")
DECISIONS = ("show", "hold", "unknown")
DECIDERS = ("rule", "model", "none")
LABELS = ("useful", "not_useful", "weak_not_useful")
KEYS = ("id", "set", "split", "label", "decision", "decided_by")


def share(count: int, of: int) -> dict:
    return {"count": count, "of": of, "share": count / of if of else None}


def _check(rows: list[dict]) -> None:
    """Refuse a row the scorecard cannot read, naming it: a wrong word would otherwise be counted as something."""
    for row in rows:
        missing = [key for key in KEYS if key not in row]
        if missing:
            raise ValueError(f"row {row.get('id')!r} is missing {', '.join(missing)}")
        for key, allowed in (("set", SETS), ("split", SPLITS), ("decision", DECISIONS), ("decided_by", DECIDERS)):
            if row[key] not in allowed:
                raise ValueError(f"row {row['id']!r} has {key} {row[key]!r}; the {key} is one of {', '.join(allowed)}")


def tally(rows: list[dict]) -> dict:
    """The counts of one group of rows. Rows with a label other than useful, not_useful or weak_not_useful are not counted."""
    counted = [row for row in rows if row["label"] in LABELS]
    shown = [row for row in counted if row["decision"] != "hold"]
    held = [row for row in counted if row["decision"] == "hold"]
    useful = [row for row in counted if row["label"] == "useful"]
    unused = [row for row in counted if row["label"] == "not_useful"]
    # with no model every row a rule did not hold is shown, whatever the model decided
    by_rules = [row for row in counted if not (row["decision"] == "hold" and row["decided_by"] == "rule")]
    return {
        "rows": len(counted),
        "useful": len(useful),
        "not_useful": len(unused),
        "weak_not_useful": sum(1 for row in counted if row["label"] == "weak_not_useful"),
        "shown": len(shown),
        "held": len(held),
        "unknown": sum(1 for row in counted if row["decision"] == "unknown"),
        "unused_among_shown": share(sum(1 for row in shown if row["label"] == "not_useful"), len(shown)),
        "useful_held": share(sum(1 for row in held if row["label"] == "useful"), len(useful)),
        "weak_shown": sum(1 for row in shown if row["label"] == "weak_not_useful"),
        "weak_held": sum(1 for row in held if row["label"] == "weak_not_useful"),
        "show_all_unused_share": share(len(unused), len(counted)),
        "rules_only_unused_share": share(sum(1 for row in by_rules if row["label"] == "not_useful"), len(by_rules)),
    }


def score(rows: list[dict]) -> dict:
    """The tally for each split and set, and for the pooled test set (pull request cards and scan rows from the test split)."""
    rows = list(rows)
    _check(rows)
    return {
        "splits": {split: {name: tally([row for row in rows if row["split"] == split and row["set"] == name]) for name in SETS} for split in SPLITS},
        "pooled_test": tally([row for row in rows if row["split"] == "test" and row["set"] in POOLED]),
    }


def model_default(rows: list[dict]) -> str:
    """"off" when the model held more useful findings than not-useful ones in the test split, else "on"."""
    rows = list(rows)
    _check(rows)
    held = [row for row in rows if row["decided_by"] == "model" and row["split"] == "test" and row["decision"] == "hold"]
    useful = sum(1 for row in held if row["label"] == "useful")
    not_useful = sum(1 for row in held if row["label"] == "not_useful")
    return "off" if useful > not_useful else "on"
