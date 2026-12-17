#!/usr/bin/env python3
"""Named rules that decide show or hold for a finding before any model is asked.

R1, R4 and R5 come from the pull request record: a maintainer closed, fixed or declined a report for that reason. R2 comes from a paper
and R6 from a project's own comment in its source. R3 rests on the scan's own marking of a draft as a guess, and R7 on the engine's
vacuity control (NATIVE-CASES.md); neither has a reply or a paper behind it. A rule decides, and later steps do not overrule it. When rules disagree, show wins, so a real bug is never hidden quietly: R7 first, then R4 and R2 (show), then
R1, R3 and R6 (hold). The decision names the rule that decided and lists every other rule that fired in `also`.

    decide({"gate", "count", "doubt", "senders", "intended"}) -> {"decision", "rule", "reason", "sources", "also"} | None

R5 never decides on its own. It is the reason R1 gives when a held assumption is a trusted sender's `real` expression, so the row is held
because the value is outside what real senders send (https://github.com/PX4/PX4-Autopilot/pull/29134). A row no rule fires on gives None
and goes on to the model checklist.

Prior art: Engler et al. 2001, "Bugs as Deviant Behavior" (https://web.stanford.edu/~engler/deviant-sosp-01.pdf), for R2.
INVENTED: the order of precedence between the rules, and R3 firing only when the gate found nothing at all to support the failing input
and the callers were read (a failed caller count leaves the row to the later steps).
"""
from __future__ import annotations

from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import domain_file

SUBSURFACE = "https://github.com/subsurface/subsurface/pull/5209"
ENGLER = "https://web.stanford.edu/~engler/deviant-sosp-01.pdf"
PX4_REAL = "https://github.com/PX4/PX4-Autopilot/pull/29121"
LIBCOAP = "https://github.com/obgm/libcoap/pull/2230"
PX4_PEER = "https://github.com/PX4/PX4-Autopilot/pull/29134"
JSON_C = "https://github.com/json-c/json-c/blob/master/linkhash.c"

RULES = [
    {"id": "R1", "sentence": "Held: the domain file and the callers state assumptions that rule out the failing input, and the check under them is complete.",
     "sources": [SUBSURFACE]},
    {"id": "R2", "sentence": "Shown: some call sites guard the input and others do not, and the sites that do not are the deviants.",
     "sources": [ENGLER]},
    {"id": "R3", "sentence": "Held: the scan marked its own draft as a guess, and no caller or domain fact supports the failing input.",
     "sources": ["t/native_scaffold.py"]},
    {"id": "R4", "sentence": "Shown: a person, a config file, a device file or an untrusted program or network sends the input, so any value is real.",
     "sources": [PX4_REAL, LIBCOAP]},
    {"id": "R5", "sentence": "Held: a trusted program sends the input and the failing value is outside what that program records sending.",
     "sources": [PX4_PEER]},
    {"id": "R6", "sentence": "Held: the domain file lists the behaviour as intended.",
     "sources": [JSON_C]},
    {"id": "R7", "sentence": "Shown as a domain file error: the assumptions rule out every input, so the file or the callers' reading is wrong.",
     "sources": ["t/NATIVE-CASES.md"]},
]
BY_ID = {rule["id"]: rule for rule in RULES}
# Show wins: this is the order the rules are checked, and the order `also` is listed in.
ORDER = ("R7", "R4", "R2", "R1", "R3", "R6")


def _lines(assumptions: list[dict]) -> str:
    return "; ".join(f"{one['line']} (source: {one['source']})" for one in assumptions)


def _r7(row: dict):
    gate = row.get("gate") or {}
    if gate.get("outcome") != "vacuous_domain":
        return None
    stated = gate.get("assumptions") or []
    body = "The assumptions rule out every input, so there is an error in the domain file or in how the callers were read"
    return body + (": " + _lines(stated) if stated else "") + ".", [], []


def _real_sender(one: dict) -> bool:
    if one.get("sender") in domain_file.REAL_SENDERS:
        return True
    return one.get("sender") in ("network", "program") and not one.get("trusted")


def _r4(row: dict):
    found = [one for one in row.get("senders") or [] if _real_sender(one)]
    if not found:
        return None
    named = "; ".join(f"{one['entry']}({one['input']}) is sent by a {one['sender']}"
                      + ("" if one["sender"] in domain_file.REAL_SENDERS else ", not trusted") + f" (source: {one['source']})" for one in found)
    return "A sender can send any value, so a failing value is a real one: " + named + ".", [], []


def _r2(row: dict):
    sites = []
    for name, info in ((row.get("count") or {}).get("parameters") or {}).items():
        sites += [f"{name} at {site}" for site in info.get("deviant") or []]
    if not sites:
        return None
    return "Other call sites guard this input and these do not: " + ", ".join(sites) + ".", [], []


def _r1(row: dict):
    gate = row.get("gate") or {}
    if gate.get("outcome") != "held_by_domain":
        return None
    stated = gate.get("assumptions") or []
    sources = [one["source"] for one in stated]
    if any(one.get("kind") == "real" for one in stated):
        body = ("R5 peer-out-of-range: the failing value is outside what the program that sends this input is recorded as sending, "
                "so the check under these assumptions is complete and finds nothing: " + _lines(stated) + ".")
        return body, sources, BY_ID["R5"]["sources"]
    return "The check is complete under assumptions the project and its callers state, and nothing fails: " + _lines(stated) + ".", sources, []


def _r3(row: dict):
    doubt = row.get("doubt")
    if not doubt or (row.get("gate") or {}).get("outcome") != "no_assumption":
        return None
    # A count that failed read no caller, so "no caller supports the input" would be false: the row is left to the later steps.
    if (row.get("count") or {}).get("error"):
        return None
    return f"The scan marked its own draft as a guess ({doubt!r}) and no caller or domain fact supports the failing input.", [], []


def _r6(row: dict):
    found = row.get("intended")
    if not found:
        return None
    return f"The project lists this behaviour as intended: {found['what']} (source: {found['source']}).", [found["source"]], []


CHECKS = {"R7": _r7, "R4": _r4, "R2": _r2, "R1": _r1, "R3": _r3, "R6": _r6}
DECISIONS = {"R7": "show", "R4": "show", "R2": "show", "R1": "hold", "R3": "hold", "R6": "hold"}


def decide(row: dict) -> dict | None:
    """The first rule that fires decides; every other rule that fired is in `also`. None when no rule fires."""
    fired = {}
    for rule in ORDER:
        found = CHECKS[rule](row)
        if found is not None:
            fired[rule] = found
    if not fired:
        return None
    rule = next(iter(fired))
    body, extra, cited = fired[rule]
    sources = list(BY_ID[rule]["sources"])
    for source in extra + cited:
        if source not in sources:
            sources.append(source)
    rule_from = list(BY_ID[rule]["sources"]) + [source for source in cited if source not in BY_ID[rule]["sources"]]
    return {"decision": DECISIONS[rule], "rule": rule, "reason": body + " Rule from: " + ", ".join(rule_from) + ".",
            "sources": sources, "also": [other for other in fired if other != rule]}
