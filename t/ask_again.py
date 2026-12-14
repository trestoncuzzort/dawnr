#!/usr/bin/env python3
"""t/ask_again.py -- a reply the parser or the well-formed check refused, handed back to the model that wrote it.

`dawnr verify` asks a model for `t` tasks and drops every reply its parser refuses. This module writes the second
question for such a reply: the first question, the model's own reply, and what was said of it. t/verify_py.py asks
it (`verify(..., again=N)`, `--ask-again N`), only after both of its routes have shown nothing.

What the model is told is what two checks say that read the text and run nothing: the parser (t/surface.py) and the
well-formed check (t/fuzz_lower.py `check_wf`), and for a body written for a given specification, that the
specification was changed (t/spec_given.py). It is never told an example it fails, an answer of the person's
function, or what a prover said, so the loop that mends the text does not see what decides whether a program is
shown. That is the rule of the translate stage in Microsoft's neuro-formal-verification (arXiv:2608.21516;
github.com/microsoft/neuro-formal-verification nfv/agent/translate.py, read at commit a71c2774: "this stage never
sees a verification result. The only feedback the model gets is the type checker"). The cut on the text handed back
(CUT) is that stage's too, and so is a fixed bound on how often it asks (3 there; here the caller's N).

The words are the checks' own: the parser's message, its place and the line it is about; the rules the task breaks.
No hint is written for a kind of mistake. A hint would be tuned on the functions the measured runs count.

Handing a failed attempt back with the checker's message is SAFE's repair step (arXiv:2410.15756), which
t/proof_repair.py does for a proof Dafny refuses; the closing words of the question are the ones used there
(t/dafny_feedback.py ASK_AGAIN)."""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import dafny_feedback                                           # noqa: E402
import fuzz_lower                                               # noqa: E402
import spec_experiment as se                                    # noqa: E402
import spec_given                                               # noqa: E402
import surface                                                  # noqa: E402

STAGES = ("parse", "well formed")       # of verify_py.STAGES: a reply refused at one of these is asked about again
CUT = 4000                              # characters handed back at most (nfv/agent/translate.py cuts its diagnostics there)
LINES = dafny_feedback.MAX_LINES        # rules of the well-formed check handed back at most
ASK = dafny_feedback.ASK_AGAIN
PARSE = "The parser refused the t task in your reply, so nothing in it was checked:\n\n"
KEPT = "The t task in your reply does not keep the specification it was given, so nothing in it was run:\n\n"
FORM = "The t task in your reply parses, but it breaks a rule of the language, so nothing in it was run:\n\n"


def _place(error: Exception, block: str) -> str:
    """The parser's message with its line and column, and under it the line of the task with a mark at the column."""
    message = getattr(error, "message", None) or str(error)
    production = getattr(error, "production", None)
    said = message + (f" [{production}]" if production else "")
    line, col = getattr(error, "line", None), getattr(error, "col", None)
    if line is None:
        return said
    said = f"line {line}" + (f", column {col}" if col is not None else "") + ": " + said
    rows = block.split("\n")
    if 1 <= line <= len(rows):
        row = rows[line - 1].rstrip("\r")
        said += "\n    " + row
        if col is not None and 1 <= col <= len(row) + 1:                # a tab before the column stays a tab under it
            said += "\n    " + "".join("\t" if ch == "\t" else " " for ch in row[:col - 1]) + "^"
    return said


def complaint(reply: str | None, spec: dict | None = None) -> str | None:
    """What the parser or the well-formed check says of the task in `reply`, as words for the model that wrote it.
    None when the reply holds no task, or when neither refuses it: there is then nothing these two can say.

    `spec` is the specification a body was written for; a task that changed it is told that first. The order is
    the gates' own (t/proof_repair.py `cheap`, t/spec_first.py `accept`): parse, the given specification, the rules."""
    block = se.find_block(reply or "")
    if block is None:
        return None
    try:
        task = surface.parse(block)
    except Exception as error:                                  # noqa: BLE001 -- the parser's message is what is handed back
        return (PARSE + _place(error, block))[:CUT]
    if spec is not None:
        changed = spec_given.kept(spec, task)
        if changed is not None:
            return (KEPT + "- " + changed)[:CUT]
    try:
        broken = fuzz_lower.check_wf(task)
        if broken and task.get("t") == 0 and not fuzz_lower.check_wf(dict(task, t=1)):
            broken = []                                         # the format line the gates derive, not a broken rule
    except Exception as error:                                  # noqa: BLE001
        broken = [f"{type(error).__name__}: {error}"]
    if not broken:
        return None
    return (FORM + "\n".join("- " + rule.split(" [SPEC:")[0] for rule in broken[:LINES]))[:CUT]


def question(conversation: list[dict], reply: str, said: str) -> list[dict]:
    """The conversation so far, the model's own reply as it gave it, and what was said of it."""
    return conversation + [{"role": "assistant", "content": reply}, {"role": "user", "content": said + ASK}]


def same(new: str, old: str) -> bool:
    """Whether a reply holds the task of the reply before it again, whatever is written around the task."""
    return (se.find_block(new) or new).strip() == (se.find_block(old) or old).strip()


def times(k: int) -> str:
    """How a candidate that came from asking again is named beside its source: `answer 3, asked again`."""
    return "asked again" if k == 1 else f"asked again {k} times"
