#!/usr/bin/env python3
"""The domain gate: what a project's domain file and its callers support, put in front of a scan candidate and checked again.

A scan candidate comes with a case folder that the engine checks with every input free. A maintainer would only act on the findings that
survive what the project says about its own inputs, so this puts those facts at the top of a copy of the case's harness as
`__CPROVER_assume(...)` lines, runs the engine's gate on the copy and its `vacuous` control, and has the sampler take a second look.

    held_by_domain    complete under the assumptions, and the control that contradicts them says vacuous
    survives          a counterexample remains, or the sampler finds a sanitizer report in a draw that meets the assumptions
    vacuous_domain    the assumptions rule out every input: a domain file error
    unknown_at_bound  incomplete, a timeout, or arrays the assumptions need are longer than a redraft may go: never held
    no_assumption     nothing applies
    gate_error        a line the gate refuses, or a case or tool that did not run

Prior art: Chong et al. 2020, "Code-level model checking in the software development workflow", states every precondition of a function as an
assumption of its harness (https://angelhof.github.io/files/papers/model-checking-2020-icse-seip.pdf). Le et al. 2022, "Finding real bugs in
big programs with incorrectness logic", reports only what a real caller could reach (https://people.mpi-sws.org/~dreyer/papers/finding-real-bugs/paper.pdf).
INVENTED: the five outcomes, the refusal of lines that are not one plain condition, and reading a needed array length off the assumptions.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path
import re
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_sample as sampler
import domain_file

# A redraft never goes past this many elements.
MAX_REDRAFT = 64
# The sampler is a second look, so a narrow assumption that leaves it few draws is reported and not held against the case.
FEW_DRAWS = 100
COMPARISONS = ("==", "!=", "<", "<=", ">", ">=")
SIMPLE_ESCAPES = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, "'": 39, '"': 34, "?": 63}
DEFAULT_INPUT_DOMAIN = "every value of the declared inputs that satisfies the harness assumptions"
CAST = re.compile(r"\(\s*[A-Za-z_][\w\s]*\*+\s*(?:const\s*)?\)\s*")
LITERAL = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')
ASSIGNMENT = re.compile(r"(?<![=!<>])=(?!=)|<<=|>>=")
NUMBER = r"(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*"


def harness_arguments(harness: str, function: str) -> list[str]:
    """The arguments of the last call to `function` in a harness, as written; none when there is no call or its parentheses do not close."""
    try:
        plain = cases.skeleton(harness)
    except ValueError:
        return []
    found = list(re.finditer(r"(?<![\w.$])(?<!->)" + re.escape(function) + r"\s*\(", plain))
    if not found:
        return []
    start, depth, begin, arguments = found[-1].end(), 1, found[-1].end(), []
    for index in range(start, len(plain)):
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(plain[index], 0)
        if depth == 0:
            arguments.append(harness[begin:index].strip())
            return [] if arguments == [""] else arguments
        if depth == 1 and plain[index] == ",":
            arguments.append(harness[begin:index].strip())
            begin = index + 1
    return []


def text_of(literal: str) -> str | None:
    """The characters of a string literal's text, or None when one is not a plain character of 1 to 127 (a NUL, an escape this does not read)."""
    out, index = [], 0
    while index < len(literal):
        char = literal[index]
        if char == "\\":
            code = SIMPLE_ESCAPES.get(literal[index + 1:index + 2])
            if code is None:
                return None
            out.append(chr(code))
            index += 2
        else:
            out.append(char)
            index += 1
    return "".join(out) if all(0 < ord(char) < 128 for char in out) else None


def string_input(argument: str, inputs: list[dict]) -> dict | None:
    """The string input an argument is, once casts to a pointer type and parentheses around it are taken off."""
    text = argument.strip()
    while True:
        cast = CAST.match(text)
        if cast:
            text = text[cast.end():].strip()
        elif text.startswith("(") and text.endswith(")") and re.fullmatch(r"\(\s*[A-Za-z_]\w*\s*\)", text):
            text = text[1:-1].strip()
        else:
            break
    return next((item for item in inputs if item["name"] == text and "string" in item), None)


def render(constraint: dict, argument: str, inputs: list[dict]) -> str | None:
    """One caller constraint as a C condition over the harness's argument at that position, or None when it cannot be written as one."""
    op, value = constraint.get("op"), constraint.get("value")
    argument = argument.strip()
    if not argument:
        return None
    if op in COMPARISONS and isinstance(value, int) and not isinstance(value, bool):
        return f"({argument}) {op} {value}"
    if op == "string" and isinstance(value, str):
        item = string_input(argument, inputs)
        text = text_of(value)
        if item is None or text is None or not item["string"].get("min", 0) <= len(text) <= item["string"]["max"]:
            return None
        name = item["name"]
        return "(" + " && ".join([f"{name}_len == {len(text)}", *(f"{name}[{index}] == {ord(char)}" for index, char in enumerate(text))]) + ")"
    if op == "real" and isinstance(value, str) and constraint.get("parameter"):
        name = re.escape(constraint["parameter"])
        return re.sub(r"(?<![\w.$])(?<!->)" + name + r"(?![\w$])", lambda _: f"({argument})", value)
    return None


def senders_block(senders: list[dict]) -> bool:
    """Whether any sender of an input sends every value that is real: a person, a config file, a device file, or a peer that is not trusted."""
    return any(row["sender"] in domain_file.REAL_SENDERS or (row["sender"] in ("program", "network") and not row["trusted"]) for row in senders)


def real_expressions(name: str, info: dict, function: str, argument: str, inputs: list[dict], domain: dict) -> tuple[list[str], list[str]] | None:
    """The `real` expressions of a parameter and where each comes from: a trusted sender of the function itself, and, when every call site passes
    the caller's own parameter straight on and that caller has a trusted sender with a `real`, that one level up. None when one cannot be written."""
    expressions, sources = [], []
    for row in domain_file.senders_for(domain, function, name):
        if row.get("trusted") and row.get("real") and row["sender"] not in domain_file.REAL_SENDERS:
            expressions.append(render({"op": "real", "value": row["real"], "parameter": name}, argument, inputs))
            sources.append(row["source"])
    sites = info.get("sites", [])
    if sites and all(site["kind"] == "passthrough" and (site.get("constraint") or {}).get("op") == "real" for site in sites):
        for site in sites:
            held = site["constraint"]
            expressions.append(render(held, argument, inputs))
            entry = next((row for row in info.get("senders", []) if row["entry"] == site["caller"] and row["input"] == held.get("parameter")), None)
            sources.append(f"{site['file']}:{site['line']}" + (f" ({entry['source']})" if entry else ""))
    if not expressions or None in expressions:
        return None
    return list(dict.fromkeys(expressions)), list(dict.fromkeys(sources))


def assumptions_for(case: dict, function: str, count: dict, domain: dict) -> list[dict]:
    """The lines to assume for a candidate: [{"line", "source", "kind": "domain" | "real" | "callers", "parameter"}], each over the harness's names.

    The domain's own `assume` lines are kept always. For each parameter, a trusted sender's `real` expression, or the callers' belief as one OR
    line, is added unless a sender of the parameter sends every real value (a person, a config file, a device file, an untrusted program or network)."""
    found = [{"line": row["line"], "source": row["source"], "kind": "domain", "parameter": None} for row in domain_file.assume_for(domain, function)]
    arguments = harness_arguments(case["harness"], function)
    for name, info in count.get("parameters", {}).items():
        if info["position"] >= len(arguments):
            continue
        argument = arguments[info["position"]]
        own = domain_file.senders_for(domain, function, name)
        if senders_block([*own, *(row for row in info.get("senders", []) if row not in own)]):
            continue
        real = real_expressions(name, info, function, argument, case["inputs"], domain)
        if real:
            expressions, sources = real
            line = expressions[0] if len(expressions) == 1 else " || ".join(f"({each})" for each in expressions)
            found.append({"line": line, "source": "; ".join(sources), "kind": "real", "parameter": name})
        if info.get("belief"):
            lines = [render(item, argument, case["inputs"]) for item in info["belief"]]
            if None not in lines:
                sites = list(dict.fromkeys(f"{site['file']}:{site['line']}" for site in info["sites"]))
                found.append({"line": " || ".join(lines), "source": ", ".join(sites), "kind": "callers", "parameter": name})
    return found


def splice(case: dict, assumptions: list[dict]) -> dict:
    """A copy of the case with each assumption at the top of the harness, the count raised, and what was assumed and why in `input_domain`."""
    spliced = copy.deepcopy(case)
    spliced["harness"] = "".join(f"    __CPROVER_assume({item['line']});\n" for item in assumptions) + case["harness"]
    spliced["assumptions"] = case["assumptions"] + len(assumptions)
    spliced["input_domain"] = case.get("input_domain", DEFAULT_INPUT_DOMAIN) + "".join(f"; assumed: {item['line']} ({item['source']})" for item in assumptions)
    return spliced


def number(text: str) -> int:
    return int(text.rstrip("uUlL"), 16 if text[:2] in ("0x", "0X") else 10)


def needed_lengths(assumptions: list[dict], inputs: list[dict]) -> dict[str, int]:
    """For each array or string input, the length its assumptions need it to be able to reach: `n_len == 9` and `n_len >= 9` need 9, `n_len > 9` needs 10,
    and `name[9]` needs 10. A bound from above (`<=`, `<`) needs nothing."""
    needs: dict[str, int] = {}
    for item in inputs:
        if cases.shape_of(item) is None:
            continue
        name = re.escape(item["name"])
        length = r"\(*\s*(?:\(\s*[A-Za-z_][\w\s]*\)\s*)*(?<![\w.])" + name + r"_len\b"
        for each in assumptions:
            line = each["line"]
            wanted = [(found.group(1), found.group(2)) for found in re.finditer(length + r"\s*\)*\s*(==|>=|>)\s*" + NUMBER, line)]
            wanted += [({"==": "==", "<=": ">=", "<": ">"}[found.group(2)], found.group(1)) for found in re.finditer(NUMBER + r"\s*(==|<=|<)\s*" + length, line)]
            wanted += [(">=", str(int(index) + 1)) for index in re.findall(r"(?<![\w.])" + name + r"\s*\[\s*(\d+)\s*\]", line)]
            for op, digits in wanted:
                needs[item["name"]] = max(needs.get(item["name"], 0), number(digits) + (op == ">"))
    return needs


def required_length(assumptions: list[dict], inputs: list[dict]) -> int:
    """The longest array the assumptions need, 0 when they need none."""
    return max(needed_lengths(assumptions, inputs).values(), default=0)


def refusal(line) -> str | None:
    """Why a line may not go inside `__CPROVER_assume(...)`, or None. It must be one plain condition: a comment would swallow the closing
    parenthesis, and an assignment or an increment would change an input instead of narrowing it, so a held case could be a false one."""
    if not isinstance(line, str) or not line.strip():
        return "it is empty"
    if "\n" in line or "\r" in line:
        return "it holds a newline"
    masked = LITERAL.sub('""', line)
    if "//" in masked or "/*" in masked:
        return "it holds a comment"
    if ASSIGNMENT.search(masked):
        return "it holds an assignment"
    if "++" in masked or "--" in masked:
        return "it holds an increment or a decrement"
    for bad in (";", "{", "}", "#", "__CPROVER"):
        if bad in masked:
            return f"it holds {bad!r}"
    depth = 0
    for char in masked:
        depth += (char == "(") - (char == ")")
        if depth < 0:
            break
    return None if depth == 0 else "its parentheses do not balance"


def listed(assumptions: list[dict]) -> str:
    return "; ".join(f"{item['line']} ({item['source']})" for item in assumptions)


def accepted_draws(drawn: dict, count: int) -> int:
    """The draws the sampler did not reject. A run that ended on a sanitizer report holds no counts: the draw it died on passed the assumptions,
    which are the first lines of the harness, so that is one."""
    if "rejected" in drawn:
        return max(0, drawn.get("draws", count) - drawn["rejected"])
    return 1 if drawn.get("status") == "sanitizer_report" else 0


def judge(report: dict, case_dir: Path, assumptions: list[dict], out: Path, options: dict, sample_count: int, redraft, check, sample) -> None:
    """Fill `report` in. Raises ValueError, OSError, KeyError or TypeError for what the gate cannot run."""
    for item in assumptions:
        reason = refusal(item["line"])
        if reason:
            raise ValueError(f"the line {item['line']!r} is refused: {reason}")
    case, source = cases.load(case_dir), case_dir
    out.mkdir(parents=True, exist_ok=True)
    needs = needed_lengths(assumptions, case["inputs"])
    short = {name: need for name, need in needs.items() if need > cases.shape_of(next(item for item in case["inputs"] if item["name"] == name))["max"]}
    if short:
        need = max(short.values())
        if need > MAX_REDRAFT:
            report.update(outcome="unknown_at_bound", note=f"the assumptions need arrays of {need} elements, and a redraft never goes past {MAX_REDRAFT}")
            return
        if redraft is None:
            report.update(outcome="unknown_at_bound", note=f"the assumptions need arrays of {need} elements, the draft drew fewer, and there is no way to draft again")
            return
        source = Path(redraft(need, max(case.get("unwind", 4), need + 2), out / "redraft"))
        case = cases.load(source)
        if any(need > cases.shape_of(item)["max"] for item in case["inputs"] if item["name"] in short):
            report.update(outcome="unknown_at_bound", note=f"the case drafted again at {need} elements still draws shorter arrays than the assumptions need")
            return
    working = out / "case"
    shutil.copytree(source, working)
    (working / "case.json").write_text(json.dumps(splice(case, assumptions), indent=1) + "\n", encoding="utf-8")
    report["case"] = str(working)
    cases.load(working)
    original = check(working, "original", out / "original", **options)
    report["receipt"] = {"verdict": original["verdict"], "reason": original["reason"]}
    verdict = original["verdict"]
    if verdict == "counterexample":
        report.update(outcome="survives", note="a counterexample remains under the assumptions: " + original["reason"])
    elif verdict == "vacuous":
        report.update(outcome="vacuous_domain", note="the assumptions rule out every input, so the domain file or the callers' reading is wrong: " + listed(assumptions))
    elif verdict in ("incomplete", "timeout", "out_of_memory"):
        report.update(outcome="unknown_at_bound", note=f"the engine's verdict under the assumptions is {verdict}: {original['reason']}")
    elif verdict != "complete":
        report.update(outcome="gate_error", note=f"the engine gave the verdict {verdict}: {original['reason']}")
    else:
        control = check(working, "vacuous", out / "vacuous", **options)
        report["vacuous_control"] = control["verdict"]
        if control["verdict"] != "vacuous":
            report.update(outcome="unknown_at_bound", note=f"complete under the assumptions, but the control that contradicts them said {control['verdict']}, not vacuous")
            return
        drawn = sample(working, "original", out / "sample", count=sample_count, compiler=options["compiler"], timeout=options["timeout"])
        accepted = accepted_draws(drawn, sample_count)
        report["sample"] = {"status": drawn.get("status"), "accepted": accepted, "report": drawn.get("report")}
        if drawn.get("status") in ("sanitizer_report", "failed_assertions") and accepted >= 1:
            report.update(outcome="survives", note=f"CBMC and the sampler disagree: CBMC said complete under the assumptions, and the sampler found {drawn['status']} "
                          f"in a draw that meets them ({drawn.get('report') or drawn.get('failed_properties')})")
            return
        note = "held under: " + listed(assumptions)
        if accepted < FEW_DRAWS:
            note += f"; too few draws: the sampler kept {accepted} of {sample_count}"
        report.update(outcome="held_by_domain", note=note)


def gate(case_dir: Path, function: str, assumptions: list[dict], out: Path, *, cbmc: str = "cbmc", timeout: float = 60.0, compiler: str = "gcc",
         memory_limit_mb: int = 2048, solver: str = "cadical", sample_count: int = 20000, redraft=None, check=cases.check, sample=sampler.sample) -> dict:
    """Check a candidate again under assumptions, on a copy of its case folder: {"outcome", "assumptions", "case", "receipt", "vacuous_control", "sample", "note"}.

    `case` is the folder that was checked, the copy under `out`; with no assumption, or a refused line, nothing is copied and it is the scan's own.
    `redraft(length, unwind, root) -> Path` drafts the case again with arrays of that length, when the assumptions need longer ones than the draft drew."""
    case_dir, out = Path(case_dir), Path(out)
    report = {"outcome": "no_assumption", "assumptions": assumptions, "case": str(case_dir), "receipt": None, "vacuous_control": None, "sample": None,
              "note": "nothing applies to this candidate"}
    if not assumptions:
        return report
    options = {"cbmc": cbmc, "unwind": None, "timeout": timeout, "compiler": compiler, "memory_limit_mb": memory_limit_mb, "solver": solver}
    try:
        judge(report, case_dir, assumptions, out, options, sample_count, redraft, check, sample)
    except (OSError, ValueError, KeyError, TypeError) as error:
        report.update(outcome="gate_error", note=str(error))
    return report
