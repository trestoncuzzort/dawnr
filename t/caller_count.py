#!/usr/bin/env python3
"""Who calls a function, and what each caller passes.

A function's callers show what its users believe about it: a caller that checks a length before the call and one that does not are
two beliefs about the same input. Engler et al. 2001, "Bugs as Deviant Behavior", reads such beliefs off the code and takes the majority
as the rule (https://web.stanford.edu/~engler/deviant-sosp-01.pdf). This module finds the call sites, sorts what each passes, and keeps as a
belief only what every caller holds. The sites that break a belief most callers hold are the ones to look at, as in Kremenek and Engler 2003,
"Z-Ranking" (https://web.stanford.edu/~engler/z-ranking.pdf).

A file with a hit is expanded by the preprocessor, so that a macro that calls the function is a call, and a line is mapped back to the
file through the line markers of `gcc -E` (https://gcc.gnu.org/onlinedocs/cpp/Preprocessor-Output.html). A file that does not preprocess,
for instance because a generated header is missing, is read as plain text with its comments removed, and its sites say so.
"""
from __future__ import annotations

from bisect import bisect_right
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_scaffold as scaffold
import domain_file

# The words that name a type, and so are not the name of a parameter.
NOT_A_NAME = scaffold.BUILTIN_WORDS | {"void", "struct", "union", "enum", "const", "volatile", "restrict"}


def parameter_slots(parameters: str) -> list[str | None]:
    """One entry per declared parameter: its name, or None for `void`, `...` and a parameter that names only a type."""
    slots = []
    for part in scaffold.split_top(scaffold.clean_head(parameters), ","):
        part = scaffold.QUALIFIERS.sub(" ", part).strip()
        name = scaffold.declared_name(part) if part and part != "..." else None
        words = scaffold.IDENTIFIER.findall(part)
        # `size_t` alone is a type, `struct s *` is a type, and `unsigned long` ends in a keyword. The name is the last word
        # that spells it: in `struct foo *foo` the first `foo` is the tag.
        if name is None or name in NOT_A_NAME or len(words) < 2:
            slots.append(None)
            continue
        before = len(words) - 1 - words[::-1].index(name) - 1
        slots.append(None if words[before] in {"struct", "union", "enum"} else name)
    return slots


def parameter_names(parameters: str) -> list[str]:
    """The declared names, in order. `void`, `...` and a parameter that names only a type give none."""
    return [name for name in parameter_slots(parameters) if name]


def blank(text: str) -> tuple[str, str]:
    """The text with comments blanked, and the same with the inside of strings and characters blanked as well.

    Both keep the length of the text and its line ends, so a position in one is the position in the other. A literal ends at a line
    end that is not escaped, so that a stray quote in a preprocessor line does not swallow the file."""
    plain, masked, index = list(text), list(text), 0
    while index < len(text):
        two = text[index:index + 2]
        if two in ("//", "/*"):
            close = text.find("\n" if two == "//" else "*/", index + 2)
            end = len(text) if close < 0 else (close if two == "//" else close + 2)
            for place in range(index, end):
                if text[place] != "\n":
                    plain[place] = masked[place] = " "
            index = end
        elif text[index] in "\"'":
            quote, place = text[index], index + 1
            while place < len(text) and text[place] != quote and text[place] != "\n":
                if text[place] == "\\" and place + 1 < len(text) and text[place + 1] != "\n":
                    masked[place] = " "
                    place += 1
                masked[place] = " "
                place += 1
            index = place + 1
        else:
            index += 1
    return "".join(plain), "".join(masked)


def main_file_lines(expanded: str) -> tuple[list[str], list[int]]:
    """The lines of the file itself in the preprocessor's output, with the line each had in the file.

    Marker lines and preprocessor lines are dropped. What a header put in is left out: its functions are not the file's, and the first
    marker names the file."""
    main, current, number, lines, numbers = None, None, 0, [], []
    for line in expanded.splitlines():
        marker = scaffold.MARKER.match(line)
        if marker:
            current, number = marker.group(2), int(marker.group(1))
            main = current if main is None else main
            continue
        if current == main and not line.startswith("#"):
            lines.append(line)
            numbers.append(number)
        number += 1
    return lines, numbers


def closing_parenthesis(masked: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(masked)):
        depth += {"(": 1, ")": -1}.get(masked[index], 0)
        if depth == 0:
            return index
    return -1


def split_arguments(plain: str, masked: str) -> list[str]:
    """Split on the commas outside brackets, using the masked text to find them so that a comma in a string is not one."""
    if not masked.strip():
        return []
    parts, start = [], 0
    for part in scaffold.split_top(masked, ","):
        parts.append(plain[start:start + len(part)].strip())
        start += len(part) + 1
    return parts


def one_byte_types(types: scaffold.Types) -> list[str]:
    """Type names that are one byte: the character types, and each typedef that ends in one."""
    return sorted(scaffold.CHAR_TYPES | {name for name in types.typedefs if types.resolve(name) in scaffold.CHAR_TYPES})


def read_file(path: Path, includes: list[str], defines: list[str], compiler: str, machine: str) -> tuple[str, list[int], bool, str | None]:
    """(text, original line of each text line, whether the preprocessor read it, what the types come from)."""
    raw = path.read_text(encoding="utf-8", errors="replace")
    try:
        expanded = scaffold.expand(path, includes, defines, compiler, machine)
    except (OSError, subprocess.SubprocessError, ValueError):
        return raw, list(range(1, raw.count("\n") + 2)), False, None
    lines, numbers = main_file_lines(expanded)
    return "\n".join(lines) + "\n", numbers, True, expanded


def function_spans(plain: str, unit: dict) -> list[tuple[int, int, int, tuple[str, str, str, str]]]:
    """The functions a file defines: where the item starts, where its body opens, where it ends, and its parts."""
    spans, cursor = [], 0
    for item in unit["items"]:
        start = plain.find(item, cursor)
        cursor = start + len(item) if start >= 0 else cursor
        brace = item.find("{")
        if start < 0 or not item.endswith("}") or brace < 0 or not scaffold.is_function_head(item[:brace]):
            continue
        parts = scaffold.function_parts(item)
        if parts:
            spans.append((start, start + brace, start + len(item), parts))
    return spans


def sites_in(path: Path, project: Path, function: str, includes: list[str], defines: list[str], compiler: str, machine: str,
             uses: list[str] | None = None) -> list[dict]:
    text, numbers, expanded, types_from = read_file(path, includes, defines, compiler, machine)
    plain, masked = blank(text)
    unit = scaffold.analyse(plain, types_from)
    # The functions the file defines, each with where its body opens and ends.
    spans = [span[1:] for span in function_spans(plain, unit)]
    starts = [span[0] for span in spans]
    line_starts = [0] + [match.end() for match in re.finditer("\n", plain)]
    if uses is not None:
        # The name where it is not a call, a declaration or a definition (each of those is followed by an opening parenthesis), and not a
        # member of a struct: an initializer, an assignment, an argument, a return, `&f`. Calls through such a value are never seen.
        for match in re.finditer(r"\b" + re.escape(function) + r"\b", masked):
            if re.match(r"\s*\(", masked[match.end():]) or re.search(r"(?:\.|->)\s*$", masked[:match.start()]):
                continue
            line_index = bisect_right(line_starts, match.start()) - 1
            uses.append(f"{path.relative_to(project).as_posix()}:{numbers[line_index] if line_index < len(numbers) else line_index + 1}")
    found = []
    for match in re.finditer(r"\b" + re.escape(function) + r"\s*\(", masked):
        place = bisect_right(starts, match.start()) - 1
        # A call is inside a body: the definition's own name and a declaration come before one.
        if place < 0 or match.start() >= spans[place][1] or re.search(r"(?:\.|->)\s*$", masked[:match.start()]):
            continue
        opening = match.end() - 1
        closing = closing_parenthesis(masked, opening)
        arguments = None if closing < 0 else split_arguments(plain[opening + 1:closing], masked[opening + 1:closing])
        line_index = bisect_right(line_starts, match.start()) - 1
        _, _, parts = spans[place]
        found.append({"file": path.relative_to(project).as_posix(), "line": numbers[line_index] if line_index < len(numbers) else line_index + 1,
                      "caller": parts[1], "caller_parameters": parameter_names(parts[2]), "arguments": arguments, "body": parts[3],
                      "offset": match.start() - spans[place][0], "expanded": expanded, "byte_types": one_byte_types(unit["types"])})
    return found


def call_sites(project: Path, function: str, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64",
               uses: list[str] | None = None) -> list[dict]:
    """Every call of `function` in the `.c` files under the project, outside `.git`, in file and line order.

    Each site has the file (posix, relative to the project), the line in that file, the calling function with its parameter names and
    body, the argument texts (None when the closing parenthesis is missing), where the call starts in that body, whether the file was
    preprocessed, and the type names that are one byte in that file.

    When `uses` is a list, the places where the function's name stands as a value (not a call, not a declaration, not a definition, not a
    member) are appended to it as `file:line`, read from the same text the call sites are read from. A function used as a value can be
    called through that value, and those calls are not sites."""
    project = Path(project)
    call = re.compile(r"\b" + re.escape(function) + (r"\b" if uses is not None else r"\s*\("))
    found = []
    for path in sorted(project.rglob("*.c")):
        if ".git" in path.relative_to(project).parts or not path.is_file():
            continue
        if call.search(path.read_text(encoding="utf-8", errors="replace")):
            found += sites_in(path, project, function, includes, defines, compiler, machine, uses)
    return found


# What a call passes. A constant, a string, the size of a local byte array and a bound the caller checks first are beliefs about the input;
# a value another function computed, a parameter passed on, and anything else are not.

# The order beliefs are listed in, and the order a site's bounds are preferred in when it has several.
LISTED = ("==", "!=", "<", "<=", ">", ">=", "string")
PREFERRED = ("==", "<=", "<", ">=", ">", "!=")
NEGATED = {"==": "!=", "!=": "==", "<": ">=", "<=": ">", ">": "<=", ">=": "<"}
MIRRORED = {"==": "==", "!=": "!=", "<": ">", "<=": ">=", ">": "<", ">=": "<="}
COMPARISON = re.compile(r"(.+?)\s*(==|!=|<=|>=|<|>)\s*(.+)", re.S)
STRING = re.compile(r'"(?:[^"\\]|\\.)*"')
CHARACTER = re.compile(r"'(\\x[0-9a-fA-F]+|\\[0-7]{1,3}|\\.|[^\\'])'")
NUMBER = re.compile(r"([+-]?)\s*(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*")
SIZEOF = re.compile(r"sizeof(?:\s*\(\s*([A-Za-z_]\w*)\s*\)|\s+([A-Za-z_]\w*))")
NAME = re.compile(r"[A-Za-z_]\w*")
SIMPLE_ESCAPES = {"n": 10, "t": 9, "r": 13, "a": 7, "b": 8, "f": 12, "v": 11, "\\": 92, "'": 39, '"': 34, "?": 63}
# A statement that leaves the code after it unreached.
EXIT = re.compile(r"(?:return|goto|break|continue)\b|(?:abort|exit|_exit)\s*\(")
# What may stand before an `if` that starts a statement: nothing, or labels (`case 1:`, `default:`, `out:`).
LABELS_ONLY = re.compile(r"\s*(?:(?:case\b[^:;]*|default|[A-Za-z_]\w*)\s*:\s*)*")
LIMITS = "C only; calls through function pointers and macros the preprocessor did not expand are not seen; it counts, it does not prove"


def constraint(op: str, value: int | str, parameter: str = "") -> dict:
    return {"op": op, "value": value, "parameter": parameter}


def outcome(kind: str, held: dict | None, detail: str) -> dict:
    return {"kind": kind, "constraint": held, "detail": detail}


def unwrap(text: str) -> str:
    """The text without the parentheses that wrap all of it."""
    text = text.strip()
    while text.startswith("(") and closing_parenthesis(text, 0) == len(text) - 1:
        text = text[1:-1].strip()
    return text


def strip_casts(text: str) -> str:
    """The text without a leading cast to a type: `(const unsigned char *)"ab"` is the string, `(m) + 1` is not a cast."""
    text = unwrap(text)
    while text.startswith("("):
        close = closing_parenthesis(text, 0)
        inside, rest = text[1:close].strip(), text[close + 1:].strip()
        words = NAME.findall(inside)
        is_type = bool(words) and re.fullmatch(r"[A-Za-z_][\w\s*]*", inside) and ("*" in inside or all(word in NOT_A_NAME for word in words) or words[-1].endswith("_t"))
        if close < 0 or not rest or not is_type:
            break
        text = unwrap(rest)
    return text


def character(text: str) -> int | None:
    match = CHARACTER.fullmatch(text)
    if not match:
        return None
    body = match.group(1)
    if body[0] != "\\":
        return ord(body)
    if body[1] == "x":
        return int(body[2:], 16)
    if body[1] in "01234567":
        return int(body[1:], 8)
    return SIMPLE_ESCAPES.get(body[1])


def integer(text: str) -> int | None:
    """The value of an integer or character literal in C spelling, or None for anything else."""
    text = strip_casts(text)
    value = character(text)
    if value is not None:
        return value
    match = NUMBER.fullmatch(text)
    if not match:
        return None
    digits = match.group(2)
    if re.fullmatch(r"0[0-7]+", digits):
        number = int(digits, 8)
    elif re.fullmatch(r"0[0-9]+", digits):
        return None
    else:
        number = int(digits.rstrip("uUlL"), 0)
    return -number if match.group(1) == "-" else number


def string_value(text: str) -> str | None:
    """The contents of a string literal, or of several written one after another."""
    pieces = STRING.findall(text)
    if not pieces or STRING.sub("", text).strip():
        return None
    return "".join(piece[1:-1] for piece in pieces)


def split_logical(text: str, operator: str) -> list[str]:
    """Split on a `&&` or `||` outside brackets."""
    parts, depth, start, index = [], 0, 0, 0
    while index < len(text):
        depth += {"(": 1, "[": 1, ")": -1, "]": -1}.get(text[index], 0)
        if depth == 0 and text.startswith(operator, index):
            parts.append(text[start:index])
            index += len(operator)
            start = index
        else:
            index += 1
    return parts + [text[start:]]


def comparison(text: str, variable: str) -> tuple[str, int] | None:
    """What a test says about the variable when it is true: `m > 0` is (">", 0), `0 < m` too, `m` is ("!=", 0), `!m` is ("==", 0)."""
    text = unwrap(text)
    if text == variable:
        return "!=", 0
    if re.fullmatch(r"!\s*" + re.escape(variable), text):
        return "==", 0
    match = COMPARISON.fullmatch(text)
    if not match:
        return None
    left, op, right = (group.strip() for group in match.groups())
    if left == variable and (value := integer(right)) is not None:
        return op, value
    if right == variable and (value := integer(left)) is not None:
        return MIRRORED[op], value
    return None


def true_bounds(condition: str, variable: str) -> list[tuple[str, int]]:
    """What holds of the variable inside a block that a condition guards: each `&&` part counts, a condition with a top `||` says nothing."""
    if len(split_logical(condition, "||")) > 1:
        return []
    return [found for part in split_logical(condition, "&&") if (found := comparison(part, variable))]


def exit_bounds(condition: str, variable: str) -> list[tuple[str, int]]:
    """What holds of the variable after `if (condition) <exit>`: the condition was false, so each `||` part was."""
    found = []
    for part in split_logical(condition, "||"):
        if len(split_logical(part, "&&")) == 1 and (said := comparison(part, variable)):
            found.append((NEGATED[said[0]], said[1]))
    return found


def statement_start(masked: str, position: int) -> int:
    """Where the statement that holds `position` begins: after the last `;`, `{` or `}` outside parentheses, so that `for (;;)` stays whole."""
    depth = 0
    for index in range(position - 1, -1, -1):
        char = masked[index]
        if char == ")":
            depth += 1
        elif char == "(":
            depth -= 1
        elif depth <= 0 and char in ";{}":
            return index + 1
    return 0


def open_braces(masked: str) -> list[int]:
    stack = []
    for index, char in enumerate(masked):
        if char == "{":
            stack.append(index)
        elif char == "}" and stack:
            stack.pop()
    return stack


def matching_brace(masked: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(masked)):
        depth += {"{": 1, "}": -1}.get(masked[index], 0)
        if depth == 0:
            return index
    return -1


def head_condition(plain: str, masked: str) -> tuple[str, str] | None:
    """(condition, what follows it) when the text is the head of an `if`, `while` or `for`, else None."""
    lead = len(masked) - len(masked.lstrip())
    masked = masked.strip()
    plain = plain[lead:lead + len(masked)]
    match = re.match(r"(?:else\s+)?(if|while|for)\s*\(", masked)
    if not match:
        return None
    opening = match.end() - 1
    closing = closing_parenthesis(masked, opening)
    if closing < 0:
        return None
    inner, rest = plain[opening + 1:closing], masked[closing + 1:]
    if match.group(1) == "for":
        parts = scaffold.split_top(masked[opening + 1:closing], ";")
        if len(parts) != 3:
            return None
        before = len(parts[0]) + 1
        inner = inner[before:before + len(parts[1])]
    return inner, rest


def assignments(masked: str, variable: str) -> list[re.Match]:
    """Every place the variable may change: an assignment, an increment, or its address taken."""
    name = re.escape(variable)
    pattern = (rf"\b{name}\s*(?P<op>[-+*/%&|^]|<<|>>)?=(?!=)|\b{name}\s*(?:\+\+|--)|(?:\+\+|--)\s*{name}\b|(?<![\w)\]&])&\s*{name}\b")
    return list(re.finditer(pattern, masked))


def is_plain_assignment(found: re.Match) -> bool:
    return found.group(0).endswith("=") and found.groupdict().get("op") is None


def call_offset(site: dict, plain: str, masked: str) -> int:
    """Where the call starts in the site's body. A site made by `call_sites` says so; for another, the first place its arguments stand."""
    if isinstance(site.get("offset"), int):
        return site["offset"]
    arguments = site["arguments"] or []
    found = re.search(r"\(\s*" + r"\s*,\s*".join(re.escape(argument) for argument in arguments) + r"\s*\)", plain)
    if not found:
        return len(plain)
    name = re.search(r"[A-Za-z_]\w*\s*$", plain[:found.start()])
    return name.start() if name else found.start()


def enclosing_bounds(plain: str, masked: str, offset: int, variable: str) -> list[tuple[str, int, int]]:
    """(op, value, where) for each `if`, `while` or `for` condition around the call that bounds the variable, which nothing changed since."""
    heads = []
    for brace in open_braces(masked[:offset]):
        start = statement_start(masked, brace)
        got = head_condition(plain[start:brace], masked[start:brace])
        if got and not got[1].strip():
            heads.append((got[0], brace + 1))
    start = statement_start(masked, offset)
    got = head_condition(plain[start:offset], masked[start:offset])
    if got:
        heads.append((got[0], offset))
    return [(op, value, where) for condition, where in heads
            if not assignments(masked[where:offset], variable) and not loop_changes(masked, offset, variable, where)
            for op, value in true_bounds(condition, variable)]


def exit_guards(plain: str, masked: str, offset: int) -> list[tuple[str, int]]:
    """(condition, where it ends) for each `if (condition) <exit>` before the call that every path to the call has passed."""
    found, at_call = [], open_braces(masked[:offset])
    for match in re.finditer(r"\bif\s*\(", masked[:offset]):
        if not LABELS_ONLY.fullmatch(masked[statement_start(masked, match.start()):match.start()]):
            continue
        opening = match.end() - 1
        closing = closing_parenthesis(masked, opening)
        if closing < 0:
            continue
        first = closing + 1 + len(masked[closing + 1:]) - len(masked[closing + 1:].lstrip())
        if first >= offset:
            continue
        if masked[first] == "{":
            end = matching_brace(masked, first)
            if end < 0:
                continue
            inner = masked[first + 1:end].rstrip()
            # Only a block whose last statement leaves counts; the statement is read back from the final `;`.
            last = inner[statement_start(inner, len(inner) - 1):] if inner.endswith(";") else ""
            leaves, end = bool(EXIT.match(last.strip())), end + 1
        else:
            semicolon = masked.find(";", first)
            end = semicolon + 1
            leaves = semicolon >= 0 and bool(EXIT.match(masked[first:semicolon].strip()))
        if not leaves or end > offset or re.match(r"\s*else\b", masked[end:]):
            continue
        here = open_braces(masked[:match.start()])
        if at_call[:len(here)] == here:
            found.append((plain[opening + 1:closing], end))
    return found


def statement_end(masked: str, start: int) -> int:
    """Where the statement that starts at `start` ends: a block, an `if` with its `else`, a loop with its body, or text up to its `;`."""
    start += len(masked[start:]) - len(masked[start:].lstrip())
    rest = masked[start:]
    if rest.startswith("{"):
        close = matching_brace(masked, start)
        return len(masked) if close < 0 else close + 1
    head = re.match(r"(?:(if|while|for|switch)\s*\(|(do)\b)", rest)
    if head and head.group(1):
        close = closing_parenthesis(masked, start + head.end() - 1)
        if close < 0:
            return len(masked)
        end = statement_end(masked, close + 1)
        other = re.compile(r"\s*else\b").match(masked, end) if head.group(1) == "if" else None
        return statement_end(masked, other.end()) if other else end
    if head:
        end = statement_end(masked, start + head.end())
        tail = re.compile(r"\s*while\s*\(").match(masked, end)
        close = closing_parenthesis(masked, tail.end() - 1) if tail else -1
        return end if close < 0 else (masked.find(";", close) + 1 or len(masked))
    depth = 0
    for index in range(start, len(masked)):
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(masked[index], 0)
        if depth < 0:
            return index
        if depth == 0 and masked[index] == ";":
            return index + 1
    return len(masked)


def loops_around(masked: str, offset: int) -> list[tuple[int, list[tuple[int, int]]]]:
    """(where the loop starts, the stretches of text that run again with each turn) for every `while`, `for` and `do` loop that holds the
    call, whatever stands before its head and with or without braces. The stretches are the body, a `while` or `for` condition, a `for`
    step and a `do` condition; the part of a `for` that runs once is left out."""
    loops, tails = [], set()
    for found in re.finditer(r"\bdo\b", masked):
        end = statement_end(masked, found.end())
        tail = re.compile(r"\s*while\s*\(").match(masked, end)
        close = closing_parenthesis(masked, tail.end() - 1) if tail else -1
        if close >= 0:
            tails.add(masked.index("while", end))
            loops.append((found.start(), masked.find(";", close) + 1 or len(masked), [(found.end(), close)]))
    for found in re.finditer(r"\b(while|for)\s*\(", masked):
        close = closing_parenthesis(masked, found.end() - 1)
        if found.start() in tails or close < 0:
            continue
        stretches = [(close + 1, statement_end(masked, close + 1))]
        if found.group(1) == "while":
            stretches.append((found.end(), close))
        else:
            parts = scaffold.split_top(masked[found.end():close], ";")
            if len(parts) == 3:
                stretches.append((found.end() + len(parts[0]) + 1, close))
        loops.append((found.start(), stretches[0][1], stretches))
    return [(start, stretches) for start, end, stretches in loops if start <= offset < end]


def loop_changes(masked: str, offset: int, variable: str, after: int = -1) -> list[int]:
    """Where the variable may change in the loops that hold the call and start at or after `after`: a change anywhere in such a loop
    reaches the call on the next turn."""
    return [start + change.start() for loop, stretches in loops_around(masked, offset) if loop >= after
            for start, end in stretches for change in assignments(masked[start:end], variable)]


def label_between(masked: str, start: int, end: int) -> bool:
    """Whether control can enter the text from outside it: a `case`, a `default` or a `name:` label that is not inside a `switch` the text
    itself opens (a `switch` is entered at its top, after the guard)."""
    region = masked[start:end]
    labels = [start + found.start() for found in re.finditer(r"\bcase\b|\bdefault\s*:", region)]
    labels += [start + found.start("label") for found in re.finditer(r"(?:^|[;{}])\s*(?P<label>[A-Za-z_]\w*)\s*:(?!:)", region)]
    for label in labels:
        inside = [brace for brace in open_braces(masked[start:label]) if brace >= 0]
        if inside and re.search(r"\bswitch\s*\([^{};]*\)\s*$", masked[:start + inside[-1]]):
            continue
        return True
    return False


def bounded_by(plain: str, masked: str, offset: int, variable: str) -> tuple[str, int, str] | None:
    """The bound on the variable the caller establishes before the call, as (op, value, where it comes from), or None."""
    found = []
    for condition, end in exit_guards(plain, masked, offset):
        if not assignments(masked[end:offset], variable) and not loop_changes(masked, offset, variable, end) and not label_between(masked, end, offset):
            found += [(op, value, end, "an early exit") for op, value in exit_bounds(condition, variable)]
    found += [(op, value, where, "an enclosing condition") for op, value, where in enclosing_bounds(plain, masked, offset, variable)]
    if not found:
        return None
    # An exact value first, then an upper bound, then a lower one, then a difference; of equals, the one nearest the call.
    op, value, _, source = min(found, key=lambda item: (PREFERRED.index(item[0]), -item[2]))
    return op, value, source


def computed_by(masked: str, offset: int, variable: str) -> str | None:
    """The function the variable was last set from, when its last change before the call is `variable = name(...);`."""
    changes = assignments(masked[:offset], variable)
    if not changes or not is_plain_assignment(changes[-1]):
        return None
    if any(place != changes[-1].start() for place in loop_changes(masked, offset, variable)):
        return None
    after = changes[-1].end()
    match = re.compile(r"\s*([A-Za-z_]\w*)\s*\(").match(masked, after)
    if not match or match.group(1) == "sizeof":
        return None
    closing = closing_parenthesis(masked, match.end() - 1)
    return match.group(1) if closing >= 0 and masked[closing + 1:].lstrip().startswith(";") else None


def array_length(plain: str, byte_types: list[str], name: str) -> int | None:
    """The length of a local array of one-byte elements that the body declares with a literal length."""
    if not byte_types:
        return None
    types = "|".join(r"\s+".join(map(re.escape, kind.split())) for kind in sorted(byte_types, key=len, reverse=True))
    found = re.search(rf"\b(?:{types})\s+{re.escape(name)}\s*\[\s*([^\]]+?)\s*\](?!\s*\[)", plain)
    return integer(found.group(1)) if found else None


def classify(site: dict, position: int) -> dict:
    """What one call passes at one argument position: {"kind", "constraint", "detail"}.

    The kinds are `constant`, `string`, `sizeof` (a constraint only for a local byte array of known length), `from_call` (a value a named
    function computed), `bounded` (the variable passed is checked against a literal before the call), `passthrough` (the caller's own
    parameter), `other` and `unreadable`. A constraint is {"op", "value", "parameter"}; `parameter` is the caller's variable it is about."""
    arguments = site.get("arguments")
    if arguments is None or position >= len(arguments):
        return outcome("unreadable", None, "the arguments of this call could not be read")
    argument = arguments[position].strip()
    plain, masked = blank(site["body"])
    literal = strip_casts(argument)
    text = string_value(literal)
    if text is not None:
        return outcome("string", constraint("string", text), f"the string {literal}")
    number = integer(literal)
    if number is not None:
        return outcome("constant", constraint("==", number), f"the constant {number}")
    size = SIZEOF.fullmatch(literal)
    if size:
        name = size.group(1) or size.group(2)
        length = array_length(plain, site["byte_types"], name)
        if length is None:
            return outcome("sizeof", None, f"the size of {name}, not a known length")
        return outcome("sizeof", constraint("==", length), f"the size of {name}, a byte array of {length}")
    if NAME.fullmatch(argument):
        offset = call_offset(site, plain, masked)
        bound = bounded_by(plain, masked, offset, argument)
        if bound:
            return outcome("bounded", constraint(bound[0], bound[1], argument), f"{argument} {bound[0]} {bound[1]} from {bound[2]} before the call")
        source = computed_by(masked, offset, argument)
        if source:
            return outcome("from_call", constraint("from_call", source, argument), f"{argument} was computed by {source}")
        if argument in site["caller_parameters"]:
            if assignments(masked[:offset], argument) or loop_changes(masked, offset, argument):
                return outcome("other", None, f"parameter {argument} of {site['caller']}, changed before the call")
            return outcome("passthrough", None, f"parameter {argument} of {site['caller']}")
    return outcome("other", None, f"the expression {argument}")


def deviants(classified: list[dict]) -> list[str]:
    """The sites that pass something readable with no constraint, when at least two other sites have one (a size another function computed
    counts as one): Engler's deviant behaviour."""
    held = [row for row in classified if row["constraint"]]
    if len(held) < 2:
        return []
    return [f"{row['file']}:{row['line']}" for row in classified if row["kind"] in ("passthrough", "other") and row["constraint"] is None]


def believe(classified: list[dict], public: bool = False, taken: list[str] | None = None) -> dict:
    """What every caller holds: {"belief", "deviant", "note"}.

    `classified` is one record per call site: `classify`'s answer with the site's `file`, `line` and `caller`. A belief is the sorted,
    distinct constraints of the sites, and it forms only when there is at least one site, every site has a constraint, none of them is a
    size another function computed or a trusted sender's `real` value, and the function is not public (callers outside the project
    exist, so the callers seen here prove nothing) and its name is not used as a value (`taken` lists `file:line` of each use: calls through
    it are not seen, so the callers seen here prove nothing either). Each caller satisfies at least one of the constraints."""
    total, deviant = len(classified), deviants(classified)
    if taken:
        return {"belief": None, "deviant": deviant, "note": address_taken(taken)}
    if not total:
        return {"belief": None, "deviant": [], "note": "no call sites found"}
    if public:
        return {"belief": None, "deviant": deviant, "note": "the function is public, so callers outside the project exist and these callers are not enough to assume anything"}
    computed = [row["constraint"]["value"] for row in classified if row["constraint"] and row["constraint"]["op"] == "from_call"]
    real = [row for row in classified if row["constraint"] and row["constraint"]["op"] == "real"]
    missing = [row for row in classified if row["constraint"] is None]
    if computed:
        note = f"sized by {', '.join(sorted(set(computed)))} at {len(computed)} of {total} call sites, not assumed"
    elif real:
        note = f"{len(real)} of {total} call sites pass what a trusted sender sends, which the domain file states; nothing is assumed from the callers"
    elif missing:
        note = f"{len(missing)} of {total} call sites pass something with no known bound, so nothing is assumed"
    else:
        distinct = {(row["constraint"]["op"], row["constraint"]["value"]): dict(row["constraint"]) for row in classified}
        belief = [distinct[key] for key in sorted(distinct, key=lambda key: (LISTED.index(key[0]), isinstance(key[1], str), key[1]))]
        return {"belief": belief, "deviant": deviant, "note": f"all {total} call sites pass a value the belief covers"}
    return {"belief": None, "deviant": deviant, "note": note}


def address_taken(places: list[str]) -> str:
    shown = ", ".join(places[:3]) + (f" and {len(places) - 3} more" if len(places) > 3 else "")
    return f"the function's address is taken at {shown}, so calls through it are not seen and nothing is assumed from the callers"


def definitions(project: Path, function: str, includes: list[str], defines: list[str], compiler: str, machine: str) -> list[dict]:
    """Every `.c` file under the project that defines a function of this name: [{"file", "line", "static", "slots"}]."""
    found = []
    call = re.compile(r"\b" + re.escape(function) + r"\s*\(")
    for path in sorted(project.rglob("*.c")):
        if ".git" in path.relative_to(project).parts or not path.is_file() or not call.search(path.read_text(encoding="utf-8", errors="replace")):
            continue
        text, numbers, _, types_from = read_file(path, includes, defines, compiler, machine)
        plain, _ = blank(text)
        for start, brace, _, parts in function_spans(plain, scaffold.analyse(plain, types_from)):
            if parts[1] != function:
                continue
            name = re.search(r"\b" + re.escape(function) + r"\s*\(", plain[start:brace])
            index = text.count("\n", 0, start + (name.start() if name else 0))
            found.append({"file": path.relative_to(project).as_posix(), "line": numbers[index] if index < len(numbers) else index + 1,
                          "static": bool(re.search(r"\bstatic\b", parts[0])), "slots": parameter_slots(parts[2])})
            break
    return found


def seen_from(file: str, meant: dict | None, defined: list[dict]) -> bool:
    """Whether a name in `file` can be the function that was `meant`. C gives a `static` function to its own file and no other
    (C17 6.2.2), so a static one is used there only, and a file with a static one of its own uses that."""
    if meant is None or file == meant["file"]:
        return True
    return not meant["static"] and not any(one["static"] and one["file"] == file for one in defined)


def add_senders(found: list[dict], rows: list[dict]) -> None:
    """Append the rows not already there, keeping the order they were first seen in."""
    for row in rows:
        if row not in found:
            found.append(row)


def count(project: Path, function: str, *, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", domain: dict,
          source: Path | None = None) -> dict:
    """What every call of the function passes to each of its parameters, and the belief the callers share about it.

    `source` is the file whose function is meant. Two files may each have a function of the name, and the callers of one say nothing
    about the other. Without it the first definition under the project is taken, as is one when the source does not define it.

    A parameter's `senders` are the domain file's sender entries for the function itself and for each caller that passes one of its own
    parameters straight to it. A trusted sender's `real` expression replaces the constraint at a site that passes its parameter straight on."""
    project = Path(project)
    defined = definitions(project, function, includes, defines, compiler, machine)
    own = next((one for one in defined if source is not None and (project / one["file"]).resolve() == Path(source).resolve()), None)
    definition = own or next(iter(defined), None)
    taken: list[str] = []
    sites = [site for site in call_sites(project, function, includes, defines, compiler, machine, taken)
             if seen_from(site["file"], definition, defined)]
    # A use as a value stops a belief, so one is set aside only where the file has a function of the name itself.
    others = {one["file"] for one in defined if one is not definition}
    taken = [place for place in taken if place.rsplit(":", 1)[0] not in others]
    shared = [one["file"] for one in defined if not one["static"]]
    static = bool(definition and definition["static"])
    public = domain_file.is_public(function, project, domain, static)
    if definition:
        slots = definition["slots"]
    else:
        slots = [f"arg{index}" for index in range(max((len(site["arguments"] or []) for site in sites), default=0))]
    parameters = {}
    for position, name in enumerate(slots):
        if name is None:
            continue
        senders = []
        add_senders(senders, domain_file.senders_for(domain, function, name))
        records = []
        for site in sites:
            record = {"file": site["file"], "line": site["line"], "caller": site["caller"], **classify(site, position)}
            argument = site["arguments"][position].strip() if site["arguments"] and position < len(site["arguments"]) else None
            if argument in site["caller_parameters"]:
                above = domain_file.senders_for(domain, site["caller"], argument)
                add_senders(senders, above)
                real = next((row["real"] for row in above if row.get("trusted") and row.get("real") and row.get("sender") not in domain_file.REAL_SENDERS), None)
                if real and record["kind"] == "passthrough":
                    record["constraint"] = constraint("real", real, argument)
            records.append(record)
        found = believe(records, public, taken)
        if found["belief"]:
            found["belief"] = [{**item, "parameter": name} for item in found["belief"]]
        kinds = [record["kind"] for record in records]
        parameters[name] = {"position": position, "sites": records, "counts": {kind: kinds.count(kind) for kind in dict.fromkeys(kinds)},
                            "belief": found["belief"], "deviant": found["deviant"], "senders": senders,
                            "note": found["note"]}
    return {"function": function, "public": public, "static": static, "definition": f"{definition['file']}:{definition['line']}" if definition else None,
            "parameters": parameters, "limits": [LIMITS] + ([f"{function}: {address_taken(taken)}; no belief was formed"] if taken else [])
            + ([f"{function}: {len(shared)} files define a function of this name that other files can call ({', '.join(shared[:4])}); "
                "a call in another file may be of any of them"] if len(shared) > 1 and not static else [])}
