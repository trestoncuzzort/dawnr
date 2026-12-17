#!/usr/bin/env python3
"""Who calls a function, and what each caller passes.

A function's callers show what its users believe about it: a caller that checks a length before the call and one that does not are
two beliefs about the same input. Engler et al. 2001, "Bugs as Deviant Behavior", reads such beliefs off the code and takes the majority
as the rule (https://web.stanford.edu/~engler/deviant-sosp-01.pdf). This module finds the call sites; what they believe is read elsewhere.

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

# The words that name a type, and so are not the name of a parameter.
NOT_A_NAME = scaffold.BUILTIN_WORDS | {"void", "struct", "union", "enum", "const", "volatile", "restrict"}


def parameter_names(parameters: str) -> list[str]:
    """The declared names, in order. `void`, `...` and a parameter that names only a type give none."""
    names = []
    for part in scaffold.split_top(scaffold.clean_head(parameters), ","):
        part = scaffold.QUALIFIERS.sub(" ", part).strip()
        name = scaffold.declared_name(part) if part and part != "..." else None
        words = scaffold.IDENTIFIER.findall(part)
        # `size_t` alone is a type, `struct s *` is a type, and `unsigned long` ends in a keyword. The name is the last word
        # that spells it: in `struct foo *foo` the first `foo` is the tag.
        if name is None or name in NOT_A_NAME or len(words) < 2:
            continue
        before = len(words) - 1 - words[::-1].index(name) - 1
        if words[before] in {"struct", "union", "enum"}:
            continue
        names.append(name)
    return names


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


def sites_in(path: Path, project: Path, function: str, includes: list[str], defines: list[str], compiler: str, machine: str) -> list[dict]:
    text, numbers, expanded, types_from = read_file(path, includes, defines, compiler, machine)
    plain, masked = blank(text)
    unit = scaffold.analyse(plain, types_from)
    # The functions the file defines, each with where its body opens and ends.
    spans, cursor = [], 0
    for item in unit["items"]:
        start = plain.find(item, cursor)
        cursor = start + len(item) if start >= 0 else cursor
        brace = item.find("{")
        if start < 0 or not item.endswith("}") or brace < 0 or not scaffold.is_function_head(item[:brace]):
            continue
        parts = scaffold.function_parts(item)
        if parts:
            spans.append((start + brace, start + len(item), parts))
    starts = [span[0] for span in spans]
    line_starts = [0] + [match.end() for match in re.finditer("\n", plain)]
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
                      "expanded": expanded, "byte_types": one_byte_types(unit["types"])})
    return found


def call_sites(project: Path, function: str, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64") -> list[dict]:
    """Every call of `function` in the `.c` files under the project, outside `.git`, in file and line order.

    Each site has the file (posix, relative to the project), the line in that file, the calling function with its parameter names and
    body, the argument texts (None when the closing parenthesis is missing), whether the file was preprocessed, and the type names that
    are one byte in that file."""
    project = Path(project)
    call = re.compile(r"\b" + re.escape(function) + r"\s*\(")
    found = []
    for path in sorted(project.rglob("*.c")):
        if ".git" in path.relative_to(project).parts or not path.is_file():
            continue
        if call.search(path.read_text(encoding="utf-8", errors="replace")):
            found += sites_in(path, project, function, includes, defines, compiler, machine)
    return found
