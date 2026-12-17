#!/usr/bin/env python3
"""Named rules that decide show or hold for a finding. R8 decides every finding no other rule decided, so the rules decide every row.

R1, R4 and R5 come from the pull request record: a maintainer closed, fixed or declined a report for that reason. R2 comes from a paper
and R6 from a project's own comment in its source. R3 rests on the scan's own marking of a draft as a guess, and R7 on the engine's
vacuity control (NATIVE-CASES.md); neither has a reply or a paper behind it. A rule decides, and later steps do not overrule it, except
that the taste check may hold a row R4 showed (t/triage.py). When rules disagree, R7 decides first (a domain file error is shown), then the holds that
rest on stated facts (R1 and R6), then R4 (shown), then R3 (held); R8 holds what none of them decided. The decision names the rule that decided and lists every
other rule that fired in `also`, then R2 when it fired.

    decide({"gate", "count", "doubt", "senders", "intended", "inputs", "domain"}) -> {"decision", "rule", "reason", "sources", "also"}

R4 also fires when the gate outcome is `survives` and a trusted sender's `real` assumption was in force: the domain file says what that
sender really sends, and the failure is still there within those values, so a real caller passes the failing input (Pulse-X's manifest case).

R5 never decides on its own. It is the reason R1 gives when a held assumption is a trusted sender's `real` expression, so the row is held
because the value is outside what real senders send (https://github.com/PX4/PX4-Autopilot/pull/29134).

R2 is a note and never decides. Some call sites guard the input and others do not: that is deviance, and it does not show that anything
real sends the failing value. It is listed in `also`, and R8's reason names the deviant sites so a person can see who to ask.

R8 holds a finding as latent. A dawnr finding fails for inputs dawnr chose itself, so it depends on the calling context unless something
real supplies the failing input, and in dawnr that something is a sender the domain file names (R4). Pulse-X reports a bug only when it
does not depend on the calling context: p. 7 defines a latent error as a bug that occurs only when the inputs satisfy certain conditions,
and p. 3 says its policy is to report only bugs that are manifest.

Prior art: Engler et al. 2001, "Bugs as Deviant Behavior" (https://web.stanford.edu/~engler/deviant-sosp-01.pdf), for R2.
Le et al. 2022, Pulse-X, OOPSLA (https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf), for R8.
INVENTED: the order of precedence between the rules, and R3 firing only when the gate found nothing at all to support the failing input
and the callers were read (a failed caller count leaves the row to the later steps).
INVENTED: R8's reason text, and R2 becoming a note. Searched the Pulse-X paper: its manifest criterion says a bug that depends on the
calling context is not reported, so deviance alone does not show that a real input reaches the function. The paper has no domain file or
sender, so naming a domain file sender as the thing that supplies the input is this filter's own mapping.
INVENTED: the order R7, R1, R6, R4, R3, and the sentence " Rule R4 would have shown it: " that a held row carries when R4 also fired, with R4's sources
after the rule's own (so the report keeps the fact that a real sender was named). Searched the Pulse-X paper: a bug that depends on the calling context is latent, so when the check is
complete under the callers' beliefs or the documented preconditions (R1) the failing value does not come through the callers, even if a real
sender sends the input further up, and a behaviour the project lists as intended (R6) is held whoever sends the input. R4 beats R3 because R3's
own reason says no domain fact supports the failing input, which is false when R4 fires. The paper gives no order between rules.
INVENTED: R4's second case, and the three clauses of R8's reason. Searched the same paper: a bug that a real caller passes the failing input to
is manifest, and a trusted sender's `real` values are this filter's stand-in for what a real caller passes. Which clause R8 uses is read from
whether a domain file was given and whether it names at least one sender for the row, none of them real (trusted, `internal` or `tests`).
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
PULSE_X = "https://discovery.ucl.ac.uk/id/eprint/10146384/1/3527325.pdf"

RULES = [
    {"id": "R1", "sentence": "Held: the domain file and the callers state assumptions that rule out the failing input, and the check under them is complete.",
     "sources": [SUBSURFACE]},
    {"id": "R2", "sentence": "Noted, never deciding: some call sites guard the input and others do not. It is listed in also, and R8's reason names the deviant sites.",
     "sources": [ENGLER]},
    {"id": "R3", "sentence": "Held: the scan marked its own draft as a guess, and no caller or domain fact supports the failing input.",
     "sources": ["t/native_scaffold.py"]},
    {"id": "R4", "sentence": ("Shown: a person, a config file, a device file or an untrusted program or network sends the input, so any value is real; "
                              "or the values the domain file says a trusted sender really sends still reach the failure."),
     "sources": [PX4_REAL, LIBCOAP]},
    {"id": "R5", "sentence": "Held: a trusted program sends the input and the failing value is outside what that program records sending.",
     "sources": [PX4_PEER]},
    {"id": "R6", "sentence": "Held: the domain file lists the behaviour as intended.",
     "sources": [JSON_C]},
    {"id": "R7", "sentence": "Shown as a domain file error: the assumptions rule out every input, so the file or the callers' reading is wrong.",
     "sources": ["t/NATIVE-CASES.md"]},
    {"id": "R8", "sentence": "Held as latent: the finding fails only for some values of its inputs, and no sender in the domain file sends them.",
     "sources": [PULSE_X]},
]
BY_ID = {rule["id"]: rule for rule in RULES}
# The order the deciding rules are checked, and the order `also` is listed in. R7 first; then the holds that rest on stated facts (R1, R6),
# which keep a finding held even when a real sender sends the input further up; then R4; then R3, which R4 must beat because R3's reason says
# no domain fact supports the failing input. R2 is a note and is listed last.
ORDER = ("R7", "R1", "R6", "R4", "R3")
NOTES = ("R2",)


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
    """Two cases. A sender that can send any value is named, so a failing value is a real one. Or the gate found the failure still there under
    a trusted sender's stated `real` values, so what the domain file says that sender really sends still reaches it (Pulse-X: manifest)."""
    found = [one for one in row.get("senders") or [] if _real_sender(one)]
    gate = row.get("gate") or {}
    real = [one for one in gate.get("assumptions") or [] if one.get("kind") == "real"] if gate.get("outcome") == "survives" else []
    if not found and not real:
        return None
    reasons, cited = [], []
    if found:
        named = "; ".join(f"{one['entry']}({one['input']}) is sent by a {one['sender']}"
                          + ("" if one["sender"] in domain_file.REAL_SENDERS else ", not trusted") + f" (source: {one['source']})" for one in found)
        reasons.append("A sender can send any value, so a failing value is a real one: " + named + ".")
    if real:
        reasons.append("The values the domain file says the sender really sends, for the inputs it names, still reach the failure: " + _lines(real) + ".")
        cited.append(PULSE_X)
    # the first case rests on the pull request replies; the second alone rests on Pulse-X only
    return (" ".join(reasons), [], cited) if found else (" ".join(reasons), [], cited, [PULSE_X])


def _sites(row: dict) -> list[str]:
    sites = []
    for name, info in ((row.get("count") or {}).get("parameters") or {}).items():
        sites += [f"{name} at {site}" for site in info.get("deviant") or []]
    return sites


def _r2(row: dict):
    sites = _sites(row)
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
    # A count that failed read no caller, so "no caller supports the input" would be false: the row is left to R8.
    if (row.get("count") or {}).get("error"):
        return None
    return f"The scan marked its own draft as a guess ({doubt!r}) and no caller or domain fact supports the failing input.", [], []


def _r6(row: dict):
    found = row.get("intended")
    if not found:
        return None
    return f"The project lists this behaviour as intended: {found['what']} (source: {found['source']}).", [found["source"]], []


def _r8_clause(row: dict) -> str:
    """What the reason says about senders. A row with no `domain` key is read as having a domain file."""
    if not row.get("domain", True):
        return "there is no domain file to say who sends them"
    senders = row.get("senders") or []
    if senders and not any(_real_sender(one) for one in senders):
        return ("the domain file names only senders that are not real for them (trusted, internal or tests), "
                "and does not show that they send a failing value")
    return "no sender in the domain file sends them"


def _r8(row: dict, noted: bool) -> dict:
    """R8 holds what no rule in ORDER decided. `noted` is whether R2 fired: its sites go into the reason and its source into the sources."""
    inputs = ", ".join(sorted(row.get("inputs") or [])) or "its inputs"
    body = (f"Held as latent: it fails only for some values of {inputs}, and {_r8_clause(row)}, so it depends on what its "
            "callers pass (Le et al. 2022 report a bug only when it does not depend on the calling context). "
            f"To see it, name who sends {inputs} in the domain file.")
    outcome = (row.get("gate") or {}).get("outcome")
    if outcome in ("gate_error", "unknown_at_bound"):
        if row.get("domain", True):
            body += f" The check under the domain file did not finish ({outcome}), so its assumptions were not tested on this finding."
        else:
            body += f" The check did not finish ({outcome}), so the callers' beliefs were not tested on this finding."
    sources = list(BY_ID["R8"]["sources"])
    if noted:
        body += " These call sites do not guard the input, so check who sends their values: " + ", ".join(_sites(row)) + "."
        sources += [source for source in BY_ID["R2"]["sources"] if source not in sources]
    return {"decision": DECISIONS["R8"], "rule": "R8", "reason": body + " Rule from: " + ", ".join(sources) + ".", "sources": sources,
            "also": ["R2"] if noted else []}


# lookups, not an order: ORDER says which rule is checked first
CHECKS = {"R7": _r7, "R1": _r1, "R6": _r6, "R4": _r4, "R3": _r3, "R2": _r2}
DECISIONS = {"R7": "show", "R1": "hold", "R6": "hold", "R4": "show", "R3": "hold", "R8": "hold"}


def _sources_of(rule: str, found: tuple) -> tuple[list[str], list[str]]:
    """(sources, the sources `Rule from` names) of a rule that fired. The base is the rule's own list, or the one its check gave for the case it fired on."""
    _, extra, cited, *own = found
    base = own[0] if own else BY_ID[rule]["sources"]      # a rule that fired on one of its cases may rest on that case's sources alone
    sources = list(base)
    for source in extra + cited:
        if source not in sources:
            sources.append(source)
    return sources, list(base) + [source for source in cited if source not in base]


def decide(row: dict) -> dict:
    """The first rule in ORDER that fires decides; every other rule that fired is in `also`, then R2 when it fired. When a hold decides and
    R4 also fired, the reason says R4 would have shown it and R4's sources follow the rule's own. When none in ORDER fired, R8 holds the row
    as latent."""
    fired = {}
    for rule in ORDER:
        found = CHECKS[rule](row)
        if found is not None:
            fired[rule] = found
    noted = [rule for rule in NOTES if CHECKS[rule](row) is not None]
    if not fired:
        return _r8(row, "R2" in noted)
    rule = next(iter(fired))
    sources, rule_from = _sources_of(rule, fired[rule])
    body = fired[rule][0]
    if DECISIONS[rule] == "hold" and "R4" in fired:
        # a held row says that a real sender was named, so a person can overrule it
        body += " Rule R4 would have shown it: " + fired["R4"][0]
        sources += [source for source in _sources_of("R4", fired["R4"])[0] if source not in sources]
    return {"decision": DECISIONS[rule], "rule": rule, "reason": body + " Rule from: " + ", ".join(rule_from) + ".",
            "sources": sources, "also": [other for other in fired if other != rule] + noted}
