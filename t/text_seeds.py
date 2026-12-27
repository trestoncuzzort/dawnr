"""Compared inputs for a text parameter, built from what is written in the person's file: its texts whole, and the
function's characters set into a text the function answers.

The comparison's ordinary inputs (interp.domain) give a text as a short sequence of small integers, which read as
control characters, and the integers mined from the source (t/python_seeds.py) go into those same draws. A function
that answers only on some characters gives no answer on nearly all of them, so a branch it takes on a character it
names is never compared: in the run kept under release/evidence/verify-rs-run-2026-12-14-qwen4-ask-again a program
that returns its text unchanged was shown as the twin of `infix_to_postfix`, every compared input being of letters and
digits. A fuzzer is given the same help as a dictionary of the tokens its target reads
(https://llvm.org/docs/LibFuzzer.html#dictionaries). Which places a character is set at, their order, LIMIT and the
bound on the inputs tried are this check's own rule."""
from collections import Counter

import python_seeds

LIMIT = 96

_PLACES = (lambda text, code: text[:1] + (code,) + text[1:],    # inside, behind the first character
           lambda text, code: (code,) + text,
           lambda text, code: text + (code,),
           lambda text, code: (code,))                          # alone: with the first example only


def inputs(names, kinds, examples, characters, texts):
    """Environments to compare on as well, the most telling first. `examples` are the environments of the examples,
    which the function answers; a text is a tuple of code points. For each parameter that takes a text: every text of
    `texts` whole, the other parameters as in an example; then every character of `characters` inside, before and
    behind that parameter's text in the example, and alone. Every character has its places in one example before the
    next example is used, and an example whose text is empty is passed over."""
    slots = [name for (name, _), kind in zip(names, kinds) if kind == "str"]
    if not slots or not examples:
        return
    answered = {name: [e for e in examples if e[name]] or examples[:1] for name in slots}
    for text in texts:
        for name in slots:
            yield {**answered[name][0], name: tuple(map(ord, text))}
    for turn in range(max(len(answered[name]) for name in slots)):
        for place in _PLACES if turn == 0 else _PLACES[:3]:
            for character in characters:
                for name in slots:
                    if turn < len(answered[name]):
                        base = answered[name][turn]
                        yield {**base, name: place(base[name], ord(character))}


def additions(src, fn, names, kinds, examples, seeds, seen, probe, limit=LIMIT):
    """(the rows to compare as well, what was done): at most `limit` rows, of at most four times as many inputs
    tried. `seeds(src, fn)` reads the characters and the texts of the file (rust_read.text_seeds); `probe(env)` gives
    (key, row) for an input the t program takes and raises for one it does not; `seen` holds the keys of the inputs
    already drawn. A function with no text parameter gets ([], {}) and its file is not read. A file that cannot be
    read adds nothing and the report says so (`mining error`); an input whose answer cannot be recorded ends the
    additions with none kept (`unrecordable`), as in python_seeds.additions."""
    if "str" not in kinds:
        return [], {}
    report = {"characters": 0, "texts": 0, "attempted": 0, "already drawn": 0, "added": 0, "skipped inputs": {}}
    try:
        characters, texts, _ = seeds(src, fn)
    except Exception as why:
        return [], {**report, "mining error": type(why).__name__}
    report.update(characters=len(characters), texts=len(texts))
    rows, seen, skipped = [], set(seen), Counter()
    for env in inputs(names, kinds, examples, characters, texts):
        if len(rows) >= limit or report["attempted"] >= 4 * limit:
            break
        report["attempted"] += 1
        try:
            key, row = probe(env)
        except python_seeds.Unrecordable as why:
            return [], {**report, "skipped inputs": dict(skipped), "unrecordable": str(why)}
        except Exception as why:
            skipped[str(why) or type(why).__name__] += 1
            continue
        if key in seen:
            report["already drawn"] += 1
            continue
        seen.add(key)
        rows.append(row)
    report.update(added=len(rows))
    report["skipped inputs"] = dict(skipped)
    return rows, report
