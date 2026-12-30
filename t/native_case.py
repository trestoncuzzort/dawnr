#!/usr/bin/env python3
"""Native CBMC gate over a pinned function described by a case directory.

    python3 t/native_case.py CASE_DIR --variant original --cbmc /path/to/cbmc --out /tmp/run
    python3 t/native_case.py CASE_DIR --suite --cbmc /path/to/cbmc --out /tmp/suite
    python3 t/native_case.py CASE_DIR --find-bounds --cbmc /path/to/cbmc --out /tmp/bounds

This generalizes the wrap_bin pilot in native_check.py without changing its gate: the
same inventory, assumption-coverage and checking stages decide the verdict. A case
names full source files by SHA-256, the line ranges extracted from them unchanged, a
prelude, the nondeterministic inputs and a harness body. The adapter adds a machine
assertion and an end marker, so a harness that cannot run to its end is not complete.
A counterexample is replayed by compiling the same unit natively under sanitizers.

An input is a scalar, or an `array` or a `string` of a bounded length. An array or a string
is a heap object of exactly the drawn size, built from one scalar draw per element, so
that a read past its end leaves the object, under the model and under AddressSanitizer.

Sources: CBMC tutorial and modeling-assumptions manual (diffblue.github.io/cbmc);
arXiv:2302.02384; a task as a program plus a specification under a stated ILP32 or
LP64 architecture follows sv-comp.sosy-lab.org/2025/rules.php. Pinned files and an
expected verdict per control are local precedent: native_check.py. The syntax and the
counting rule of --unwindset: diffblue.github.io/cbmc/cprover-manual/md_cbmc-unwinding.html.
__asan_default_options: github.com/google/sanitizers/wiki/AddressSanitizerFlags.

A case may also name `linked` project files: other translation units of the same project, each the closure of a callee the target
reaches. They are pinned by hash like the sources, preprocessed by the same GCC in the same confined job, held to the rules of the
extracted text, and never read by CBMC or the compiler in any other form: CBMC gets the checker output after unit.i in every stage,
and the replay and the sampler are linked with the native output. A function still without a body natively gets a stub that stops
the program, found from the linker's own "undefined reference" lines. CBMC "takes the names of .c files as command line arguments
... and merges the function definitions from the various .c files, just like a linker" (doc/cprover-manual/cbmc-tutorial.md at tag
cbmc-6.11.0); the "no body" result for a callee none of them defines is the one native_check.body_missing already reads. The GNU ld
manual says a symbol defined more than once is a fatal error unless --allow-multiple-definition is given
(sourceware.org/binutils/docs/ld/Options.html); the wording parsed here, "undefined reference to `name'", is what ld 2.42 printed.
Every confined job runs with LC_ALL=C, so no translation hides it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import mmap
import os
from pathlib import Path
import re
import secrets
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_check as native
from native_cbmc_identifiers import IDENTIFIERS as CBMC_IDENTIFIERS
import native_run

FORMAT = "dawnr-native-case-v1"
VARIANTS = ("original", "fixed", "vacuous")
MACHINES = {"ILP32": ("--32", "sizeof(int) == 4 && sizeof(long) == 4 && sizeof(void *) == 4"),
            "LP64": ("--64", "sizeof(int) == 4 && sizeof(long) == 8 && sizeof(void *) == 8")}
POINTER_BITS = {"ILP32": 32, "LP64": 64}
# Defined conversions are not undefined behavior, so --conversion-check is opt-in here.
CHECKS = [flag for flag in native.CHECKS if flag != "--conversion-check"]
OPTIONAL_CHECKS = ("--conversion-check", "--pointer-overflow-check", "--float-overflow-check", "--nan-check",
                   "--float-div-by-zero-check", "--enum-range-check", "--unsigned-overflow-check",
                   "--malloc-may-fail", "--malloc-fail-null", "--memory-leak-check", "--pointer-primitive-check", "--memory-cleanup-check")
KINDS = ("function", "macro", "declaration")
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_ ]*\Z")
LOOP = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(\.[0-9]+)?\Z")
END = "    __CPROVER_assume(1 == 1);\n"
MAX_ELEMENTS = 256
DEFAULT_MEMORY_MB = 4096
MAX_ATTEMPTS = 200
# CBMC ends these executions with no property: src/ansi-c/library/stdlib.c, pthread_lib.c and threads.c hold
# __CPROVER_assume(0), and goto-conversion/builtin_functions.cpp ignores __builtin_unreachable. Each is made a
# failing property here, so that a function that stops on some input cannot read as proved on it.
# ExitThread is Windows only and is left out.
STOP_FUNCTIONS = {"abort": "void", "exit": "int status", "_Exit": "int status", "_exit": "int status", "quick_exit": "int status",
                  "pthread_exit": "void *value", "thrd_exit": "int status"}
STOP_BUILTINS = ("__builtin_unreachable", "__builtin_trap", "__builtin_abort")
STOPS = (*STOP_FUNCTIONS, *STOP_BUILTINS)
STOP_FILE = "stops.c"
# A project file a case links, written beside unit.c; the name cannot meet any other file of a run.
LINKED_FILE = re.compile(r"linked_[0-9]+\.c\Z")
# A stub of a function with no body ends the native program with this exit code, after the line `native: no body: NAME`.
NO_BODY_EXIT = 87
NO_BODY_FILE = "nobody.c"
NO_BODY_LINE = "native: no body: "  # printed after the run's marker, so that the code under check cannot say it
UNDEFINED_REFERENCE = re.compile(r"undefined reference to [`'\u2018]([^`'\u2019]+)['\u2019]|undefined symbol: (?:\S+: )?([\w.$@]+)")
# The two solvers in the pinned release build. CBMC answers any other name with a message and uses its default,
# so a name is checked here. CaDiCaL: github.com/arminbiere/cadical; MiniSat is CBMC's default.
SOLVERS = ("minisat2", "cadical")
DEFAULT_SOLVER = "minisat2"


# Tested C library models a case can link: see native_models/ and t/PREDICT-2026-11-05-native-models.md.
MODELS = ("string", "stdlib", "ctype", "ctype_strict")
MODELS_DIRECTORY = Path(__file__).resolve().parent / "native_models"


def link_models(case: dict, out: Path) -> tuple[list[str], dict]:
    """Copy the models a case asks for beside the unit, and return their file names and identities."""
    names, identities = [], {}
    for name in case.get("models", []):
        data = (MODELS_DIRECTORY / f"{name}.c").read_bytes()
        target = f"model_{name}.c"
        (out / target).write_bytes(data)
        names.append(target)
        identities[name] = native.digest(data)
    return names, identities


def check_linked(case: dict, root: Path) -> None:
    """The `linked` field: files of other translation units of the project, each pinned by its hash like a source. The optional
    `prelude_end` is the last line of a file's trusted part, its includes and types; the rest is judged as extracted text is."""
    if "linked" not in case:
        return
    linked = case["linked"]
    if (not isinstance(linked, list) or any(not isinstance(entry, dict) or set(entry) - {"prelude_end"} != {"file", "sha256", "path"}
                                            or not LINKED_FILE.match(str(entry["file"])) or not isinstance(entry["sha256"], str) or not isinstance(entry["path"], str)
                                            or type(entry.get("prelude_end", 0)) is not int or entry.get("prelude_end", 0) < 0 for entry in linked)
            or len({entry["file"] for entry in linked}) != len(linked)):
        raise ValueError("linked is a list of file, sha256, path and optionally prelude_end, each file named linked_N.c beside case.json, once")
    for entry in linked:
        if native.digest((root / entry["file"]).read_bytes()) != entry["sha256"]:
            raise ValueError(f"source mismatch: {entry['file']} is not the pinned file")


def link_project(parts: dict, out: Path) -> tuple[list[str], list[dict]]:
    """Write the project files a case links beside the unit: the pinned text, the checker output CBMC reads and the native output
    the replay and the sampler are linked with, all from the job that preprocessed the unit.
    Returns the checker outputs' names, which come after unit.i on every command line, and the identities for the receipt."""
    names, identities = [], []
    for entry in parts.get("linked", []):
        stem = entry["file"][:-len(".c")]
        for name, text in ((entry["file"], entry["source"]), (f"{stem}.i", entry["checker"]), (f"{stem}.native.i", entry["native"])):
            (out / name).write_bytes(text.encode())
        names.append(f"{stem}.i")
        identities.append({key: entry[key] for key in ("file", "sha256", "path")})
    return names, identities


def undefined_references(stderr: str) -> list[str]:
    """The names a link reports as undefined, from the linker's own lines, once each. GNU ld words each as
    "undefined reference to `name'"; run the link with LC_ALL=C so that a translation does not hide them. lld and mold word it
    "undefined symbol: name" (mold puts the object file before the name)."""
    return sorted({first or second for first, second in UNDEFINED_REFERENCE.findall(stderr)})


def split_undefined(names: list[str], text: str) -> tuple[list[str], list[str]]:
    """The undefined names that are functions, and those that are data. The linker does not say which, so the program's own
    text does: a function is a name the text declares as one, `int name(int);`, and calls. A name declared `extern int name;` or
    through a pointer, `(*name)`, is data, a function pointer through a typedef included. A name that nothing declares as a function
    is left as data: a stub is code, and one where the program reads a value would be wrong, where a link that fails is not."""
    functions, data = [], []
    for name in names:
        escaped = re.escape(name)
        pointer = re.search(rf"\(\s*\*+\s*(?:(?:const|volatile)\s+)*{escaped}\b", text)
        variable = re.search(rf"\bextern\b[^;{{}}()]*?[\s*]{escaped}\s*(?:\[[^\]]*\]\s*)*[;,=]", text)
        called = re.search(rf"(?<![\w.>]){escaped}\s*\(", text)
        prototype = re.search(rf"(?m)^[ \t]*(?!return\b|else\b|case\b|goto\b|sizeof\b)(?:extern\s+|static\s+)?[A-Za-z_][\w\s*]*?\b{escaped}\s*\([^;{{}}]*\)[^;{{}}]*;", text)
        (functions if called and prototype and not pointer and not variable else data).append(name)
    return functions, data


def nobody_unit(names: list[str]) -> str:
    """One more translation unit: a stub for each function that no file of the project is given. A path that reaches a stub
    calls `dawnr_no_body`, which the replay or the sampler defines, and which does not return."""
    text = "/* Written by native_case.py: these functions have no body here, and a path that reaches one stops. */\n"
    text += "extern void dawnr_no_body(const char *name) __attribute__((noreturn));\n"
    return text + "".join(f'void {name}() {{ dawnr_no_body("{name}"); }}\n' for name in names)


NO_BODY_HOOK = '''void dawnr_no_body(const char *name) {
    dprintf(1, "\\n%s native: no body: %s\\n", dawnr_mark, name);
    exit(EXIT_CODE);
}
'''.replace("EXIT_CODE", str(NO_BODY_EXIT))


def compile_native(parts: dict, compiler: str, flags: list[str], program: str, out: Path, timeout: float) -> tuple[dict, list[str], dict]:
    """Compile `program`.i in a confined job and link it with the case's linked files; returns the build, the flags it ran with
    and what else to report.

    A case with no `linked` field runs the one command it always ran. A case with one links the native output of its files, and when
    that link fails on undefined references to functions, the link is made again with a stub for each: the program then runs every
    path that does not reach one. An undefined data symbol is not stubbed, since its type and value are unknown, so a link
    that needs one fails as it would have. A name that is no plain identifier, or is reserved for the compiler and the gate, gets no stub."""
    if "linked" not in parts:
        arguments = [*flags, f"{program}.i", "-o", program]
        return native_run.tool([compiler, *arguments], out, timeout, output_names=(program,)), arguments, {}
    names = [name[:-len(".i")] + ".native.i" for name in link_project(parts, out)[0]]
    arguments = [*flags, f"{program}.i", *names, "-o", program]
    build = native_run.tool([compiler, *arguments], out, timeout, output_names=(program,))
    if build["state"] != "finished" or build["exit"] == 0:
        return build, arguments, {}
    text = parts["prelude"] + parts["definitions"] + "".join(entry["source"] for entry in parts["linked"])
    functions, data = split_undefined(undefined_references(build["stderr"]), text)
    data += [name for name in functions if not NAME.match(name) or name.startswith(("__", "dawnr_"))]
    if data:
        return build, arguments, {"undefined_data": data}
    if not functions:
        return build, arguments, {}
    stubs = nobody_unit(functions)
    (out / NO_BODY_FILE).write_text(stubs)
    again = [*flags, f"{program}.i", *names, NO_BODY_FILE, "-o", program]
    second = native_run.tool([compiler, *again], out, timeout, output_names=(program,))
    return second, again, {"stubbed": functions, "stubs_sha256": native.digest(stubs), "first_link": native.process_record(build, arguments)}


def stops_unit(allowed: list[str], unit: str) -> tuple[str, list[str]]:
    """The second file of the inventory and checking stages, and the defines that reach the builtins.

    Each stop fails its property and then ends the execution, so nothing after it gives a false alarm. The
    checked unit is not touched and keeps its hash. A stop the unit defines itself is left out: a weak
    definition is no help, since CBMC given two source files keeps the weak one (goto-cc does not). A static one is the unit's
    alone, so it leaves the stop in place for the case's other files (C11 6.2.2 paragraph 3)."""
    text = "/* Written by native_case.py: an execution that stops here must not read as proved. */\n"
    words = [word for line in source_lines(unit) if not LINE_MARKER.fullmatch(line) and not line.startswith("#")
             for _, word in lexemes(line)]
    defined = defined_functions(words, external=True)
    for name, parameters in STOP_FUNCTIONS.items():
        if name not in allowed and name not in defined:
            text += f'void {name}({parameters})\n{{\n    __CPROVER_assert(0, "native.stop.{name}");\n    __CPROVER_assume(0);\n}}\n'
    for name in STOP_BUILTINS:
        if name not in allowed:
            text += f'void dawnr_stop{name}(void)\n{{\n    __CPROVER_assert(0, "native.stop.{name}");\n    __CPROVER_assume(0);\n}}\n'
    return text, []


def own_properties(results: list[dict]) -> list[dict]:
    """The results that belong to the checked unit: what a published count of properties counts."""
    return [row for row in results if row.get("sourceLocation", {}).get("file") != STOP_FILE]


RAW_PREFIXES = ("u8R", "uR", "UR", "LR", "R")
RAW_OPENING = re.compile(r'"[^ ()\\\t\v\f\r\n]{0,16}\(')


def raw_string_opens(text: str, index: int) -> bool:
    """Whether the quote at `index` opens a raw string literal.
    It does when an encoding prefix and R (R, u8R, uR, UR or LR) stand as a token of their own right before it, and a
    delimiter of up to 16 characters and a parenthesis follow (C++ [lex.string]; in C, a GCC extension). An ordinary
    string ending in R, the string "R" and a name ending in R before a string do not."""
    for prefix in RAW_PREFIXES:
        start = index - len(prefix)
        if text.startswith(prefix, start) and start >= 0 and not (start > 0 and (text[start - 1].isalnum() or text[start - 1] in "_$")):
            return RAW_OPENING.match(text, index) is not None
    return False


def code(text: str, strict: bool = True, refuse_raw: bool = False):
    """Yield (index, character) for each character outside comments and literals.
    Strict, an unterminated comment or literal raises ValueError. Not strict, an unterminated comment ends the text
    and a literal ends at its line end, as a literal cannot run over one. With refuse_raw, a raw string literal raises
    ValueError, since this scan cannot say where one ends."""
    index = 0
    while index < len(text):
        two = text[index:index + 2]
        if two == "//":
            index = text.find("\n", index)
            index = len(text) if index < 0 else index
        elif two == "/*":
            close = text.find("*/", index + 2)
            if close < 0:
                if strict:
                    raise ValueError("unterminated comment in extracted lines")
                close = len(text) - 2
            index = close + 2
        elif text[index] in "\"'":
            if refuse_raw and text[index] == '"' and raw_string_opens(text, index):
                raise ValueError("raw string literal")
            quote, index = text[index], index + 1
            while index < len(text) and text[index] != quote and (strict or text[index] != "\n"):
                index += 2 if text[index] == "\\" else 1
            if index >= len(text) and strict:
                raise ValueError("unterminated literal in extracted lines")
            index += 1
        else:
            yield index, text[index]
            index += 1


def balance(text: str) -> tuple[int, int, list[int]]:
    """Final brace depth, its minimum, and where it returned to zero, outside comments and literals."""
    depth = low = 0
    closed = []
    for index, char in code(text):
        depth += {"{": 1, "}": -1}.get(char, 0)
        low = min(low, depth)
        if char == "}" and depth == 0:
            closed.append(index)
    return depth, low, closed


def outer_semicolons(text: str) -> list[int]:
    """Where a semicolon stands outside every brace, comment and literal: where a declaration can end."""
    depth, found = 0, []
    for index, char in code(text):
        depth += {"{": 1, "}": -1}.get(char, 0)
        if char == ";" and depth == 0:
            found.append(index)
    return found


CONDITIONALS = ("if", "ifdef", "ifndef", "elif", "elifdef", "elifndef", "else", "endif")


def skeleton(text: str) -> str:
    """The text with each comment and literal replaced by spaces, newlines kept."""
    kept = {index for index, _ in code(text)}
    return "".join(char if index in kept or char == "\n" else " " for index, char in enumerate(text))


def directives(plain: str) -> list[tuple[int, int, str]]:
    """Each preprocessor directive of a skeleton as (start, end, name), a backslash at a line end continuing it."""
    found, offset, lines, current = [], 0, plain.split("\n"), None
    for line in lines:
        if current is None and line.lstrip().startswith("#"):
            current = [offset, re.match(r"\s*#\s*(\w*)", line).group(1)]
        if current is not None and not line.rstrip().endswith("\\"):
            found.append((current[0], offset + len(line), current[1]))
            current = None
        offset += len(line) + 1
    return found


def blanked(text: str) -> str:
    """The skeleton with each preprocessor directive replaced by spaces."""
    plain = skeleton(text)
    for start, end, _ in directives(plain):
        plain = plain[:start] + "".join(" " if char != "\n" else char for char in plain[start:end]) + plain[end:]
    return plain


def check_directives(name: str, kind: str, text: str) -> None:
    """A function or declaration range holds that one item and nothing a preprocessor directive could add to the unit.
    A directive is the item's own text only inside braces, at a brace depth above zero, wherever that body stands in the
    range, so each alternative body of a conditional function counts on its own. A directive at depth zero (before a
    declarator, between a declarator and its body, between bodies, or outside the braces of a declaration) must be a
    conditional one, and the conditional directives of the range pair up, so the range cannot open or close one it does
    not hold. A bare `#` is not part of the item either."""
    plain, open_ifs, else_seen = skeleton(text), 0, []
    found, blank = directives(plain), blanked(text)
    depth, at = 0, 0
    for start, end, word in found:
        depth = max(0, depth + blank.count("{", at, start) - blank.count("}", at, start))
        at = start
        outside = depth == 0
        if outside and word not in CONDITIONALS:
            raise ValueError(f"{name}: a preprocessor directive outside the {'function' if kind == 'function' else 'declaration'}'s braces is not part of it")
        if word in ("if", "ifdef", "ifndef"):
            open_ifs += 1
            else_seen.append(False)
        elif word in ("elif", "elifdef", "elifndef", "else", "endif"):
            if not open_ifs or (word == "else" and else_seen[-1]) or (word in ("elif", "elifdef", "elifndef") and else_seen[-1]):
                raise ValueError(f"{name}: conditional directives do not pair up in the extracted lines")
            if word == "endif":
                open_ifs -= 1
                else_seen.pop()
            elif word == "else":
                else_seen[-1] = True
    if open_ifs:
        raise ValueError(f"{name}: conditional directives do not pair up in the extracted lines")


def one_declarator(name: str, text: str) -> bool:
    """Whether what stands before the first brace of a function's text is one declarator and nothing else.
    No semicolon may stand before the function's name. A semicolon after the parameter list is allowed only where it
    ends a declaration of one of the parameters that an old-style (K&R) identifier list names. So `int counter;`
    before the function, a prototype of it, and a semicolon after `(void)` or after a prototype-style list are refused.
    C11 6.9.1 Function definitions, paragraphs 6 and 7 (N1570): an identifier list is followed by a declaration list,
    each declaration of which declares only identifiers from the list."""
    plain = blanked(text)
    prefix = plain[:plain.find("{")]
    if ";" not in prefix:
        return True
    named = re.search(rf"(?<![\w$]){re.escape(name)}\s*\(", prefix)
    if named is None or ";" in prefix[:named.start()]:
        return False
    depth, close = 1, named.end()
    while close < len(prefix) and depth:
        depth += {"(": 1, ")": -1}.get(prefix[close], 0)
        close += 1
    parameters, rest = prefix[named.end():close - 1], prefix[close:]
    if depth or not re.fullmatch(r"\s*[A-Za-z_]\w*(\s*,\s*[A-Za-z_]\w*)*\s*", parameters) or re.fullmatch(r"\s*void\s*", parameters):
        return False
    identifiers = set(re.findall(r"[A-Za-z_$][\w$]*", parameters))
    *declarations, last = rest.split(";")
    return bool(declarations) and not last.strip() and all(set(re.findall(r"[A-Za-z_$][\w$]*", each)) & identifiers for each in declarations)


def extract(source: str, entry: dict) -> str:
    """Return lines line..end_line unchanged, refusing a range that is not one whole item."""
    if set(entry) - {"name", "kind", "line", "end_line", "starts_with"} or not NAME.match(str(entry.get("name", ""))):
        raise ValueError("definition needs name, line, end_line and optionally kind and starts_with")
    kind, first, last = entry.get("kind", "function"), entry.get("line"), entry.get("end_line")
    lines = source.split("\n")
    if kind not in KINDS or not all(isinstance(value, int) for value in (first, last)) or not 1 <= first <= last <= len(lines):
        raise ValueError(f"unsupported kind or line range for {entry['name']}")
    chosen = lines[first - 1:last]
    text = "\n".join(chosen) + "\n"
    # A raw string literal needs its own parse. Only R, u8R, uR, UR or LR as a token of its own, right before a quote
    # that is followed by a delimiter and a parenthesis, opens one; R" also ends the ordinary strings "R" and "ERROR".
    raw = False
    try:
        for _ in code(text, strict=False, refuse_raw=True):
            pass
    except ValueError:
        raw = True
    if "\r" in text or raw:
        raise ValueError(f"{entry['name']}: carriage returns and raw string literals are not supported")
    if not chosen[0].startswith(entry.get("starts_with", "")) or entry["name"] not in text:
        raise ValueError(f"{entry['name']}: extracted lines do not start as declared or do not name it")
    if kind == "macro":
        if not chosen[0].lstrip().startswith("#") or any(not line.endswith("\\") for line in chosen[:-1]) or chosen[-1].endswith("\\"):
            raise ValueError(f"{entry['name']}: not exactly one preprocessor definition")
        return text
    if kind in ("function", "declaration"):
        check_directives(entry["name"], kind, text)
    depth, low, closed = balance(text)
    # Conditional compilation can hold unmatched braces in its branches; the line range then stands alone.
    conditional = any(re.match(r"\s*#\s*(if|ifdef|ifndef|elif|else)\b", line) for line in chosen)
    if not conditional and (depth != 0 or low < 0):
        raise ValueError(f"{entry['name']}: braces do not balance over the extracted lines")
    tail = text.rstrip()
    if kind == "function" and (not tail.endswith("}") or (not conditional and closed != [len(tail) - 1]) or not one_declarator(entry["name"], text)):
        raise ValueError(f"{entry['name']}: not exactly one function definition")
    # A declaration ends at the one semicolon outside its braces. `static const struct { ... } table[] = { ... };`
    # closes a brace twice and is one; `int a = 1;\nint b = 2;` and a range that runs on through a function are not.
    if kind == "declaration" and (not tail.endswith(";") or (not conditional and outer_semicolons(tail) != [len(tail) - 1])):
        raise ValueError(f"{entry['name']}: not exactly one declaration")
    return text


def shape_of(item: dict) -> dict | None:
    return item.get("array", item.get("string"))


def scalars(case: dict) -> list[dict]:
    """Every input as the scalars actually drawn: an array or string is a length and one draw per element."""
    drawn = []
    for item in case["inputs"]:
        shape = shape_of(item)
        if shape is None:
            drawn.append({"name": item["name"], "type": item["type"]})
        else:
            drawn.append({"name": item["name"] + "_len", "type": "unsigned int"})
            drawn += [{"name": f"{item['name']}_e{index}", "type": item["type"]} for index in range(shape["max"])]
    return drawn


def setup(case: dict) -> tuple[str, int]:
    """The heap objects of the array and string inputs, and how many assumptions that adds."""
    text, count = "", 0
    for item in case["inputs"]:
        shape = shape_of(item)
        if shape is None:
            continue
        name, kind, low, high = item["name"], item["type"], shape.get("min", 0), shape["max"]
        bound = f"{name}_len <= {high}" if low == 0 else f"{name}_len >= {low} && {name}_len <= {high}"
        text += f"    __CPROVER_assume({bound});\n"
        count += 1
        terminated = "string" in item
        if terminated and high:
            # strlen(s) == s_len: a string with a NUL inside it is the same as a shorter string.
            clauses = " && ".join(f"({name}_len <= {index} || {name}_e{index} != 0)" for index in range(high))
            text += f"    __CPROVER_assume({clauses});\n"
            count += 1
        size = f"({name}_len + 1)" if terminated else f"{name}_len"
        text += f"    {kind} *{name} = ({kind} *)dawnr_allocate({size} * sizeof({kind}));\n    __CPROVER_assume({name} != 0);\n"
        count += 1
        for index in range(high):
            guard = "" if index < low else f"if ({name}_len > {index}) "
            text += f"    {guard}{name}[{index}] = {name}_e{index};\n"
        if terminated:
            text += f"    {name}[{name}_len] = 0;\n"
    return text, count


def check_input(item: dict) -> None:
    shapes = {"array", "string"} & set(item)
    if (set(item) - {"name", "type", "array", "string"} or not {"name", "type"} <= set(item) or len(shapes) > 1
            or not NAME.match(str(item["name"])) or not TYPE.match(str(item["type"]))):
        raise ValueError("inputs need distinct names and plain scalar type names, and at most one of array and string")
    for key in shapes:
        shape = item[key]
        low, high = shape.get("min", 0) if isinstance(shape, dict) else None, shape.get("max") if isinstance(shape, dict) else None
        if (not isinstance(shape, dict) or set(shape) - {"min", "max"} or not all(isinstance(value, int) and not isinstance(value, bool) for value in (low, high))
                or not 0 <= low <= high <= MAX_ELEMENTS):
            raise ValueError(f"{item['name']}: {key} needs max, and optionally min, with 0 <= min <= max <= {MAX_ELEMENTS}")


def assigned_to(name: str, harness: str) -> bool:
    """A witness is read from the value an input was drawn with, so the harness may not change it.
    A member of the same name is another object: `object.size = 1` does not assign to an input `size`."""
    plain = rf"(?<![\w.])(?<!->){re.escape(name)}"
    return bool(re.search(rf"{plain}\s*(?:[-+*/%&|^]|<<|>>)?=(?!=)|(?:\+\+|--)\s*{plain}\b|{plain}\s*(?:\+\+|--)", harness))


def load(root: Path) -> dict:
    case = json.loads((root / "case.json").read_text(encoding="utf-8"))
    required = {"format", "id", "repository", "path", "machine", "sources", "inputs", "harness", "assertions", "assumptions", "loops"}
    optional = {"prelude", "unwind", "unwindset", "under_unwind", "checks", "input_domain", "limitations", "allowed_stops", "models", "object_bits", "linked"}
    if not isinstance(case, dict) or case.get("format") != FORMAT or not required <= set(case) or set(case) - required - optional:
        raise ValueError(f"case.json is not a complete {FORMAT} description")
    if case["machine"] not in MACHINES or not set(case.get("checks", [])) <= set(OPTIONAL_CHECKS):
        raise ValueError("unsupported machine model or check option")
    if not case["inputs"]:
        raise ValueError("inputs need distinct names and plain scalar type names")
    for item in case["inputs"]:
        check_input(item)
    names = [item["name"] for item in scalars(case)] + [item["name"] for item in case["inputs"] if shape_of(item) is not None]
    if len(set(names)) != len(names):
        raise ValueError("inputs need distinct names and plain scalar type names")
    if "original" not in case["sources"] or set(case["sources"]) - {"original", "fixed"}:
        raise ValueError("sources must hold original and optionally fixed")
    counts = [case["assumptions"], case["loops"], case.get("unwind", 4), case.get("under_unwind", 1)]
    if any(not isinstance(value, int) or value < 0 for value in counts) or "native.machine" in case["assertions"]:
        raise ValueError("assumptions, loops and unwind bounds are non-negative integers; native.machine is reserved")
    if not isinstance(case.get("allowed_stops", []), list) or not set(case.get("allowed_stops", [])) <= set(STOPS):
        raise ValueError(f"allowed_stops may name only: {', '.join(STOPS)}")
    models = case.get("models", [])
    if not isinstance(models, list) or not set(models) <= set(MODELS) or len(set(models)) != len(models) or {"ctype", "ctype_strict"} <= set(models):
        raise ValueError(f"models may name each of {', '.join(MODELS)} once, and only one of ctype and ctype_strict")
    check_linked(case, root)
    bounds = case.get("unwindset", {})
    if not isinstance(bounds, dict) or any(not LOOP.match(str(key)) or not isinstance(value, int) or value < 1 for key, value in bounds.items()):
        raise ValueError("unwindset maps a loop such as f.0, or a recursive function f, to a positive bound")
    # CBMC 6.11.0 refuses 0 and the pointer width: "object-bits must be positive and less than the pointer width (32)".
    # A string, true or 3.7 would reach it as something else, so only an integer is taken.
    bits = case.get("object_bits", 8)
    if not isinstance(bits, int) or isinstance(bits, bool) or not 1 <= bits < POINTER_BITS[case["machine"]]:
        raise ValueError(f"object_bits is an integer from 1 to {POINTER_BITS[case['machine']] - 1} on {case['machine']}: "
                         "the bits of a pointer CBMC gives to the object, 8 when unset")
    if len(re.findall(r"__CPROVER_assume\s*\(", case["harness"])) != case["assumptions"]:
        raise ValueError("the declared assumption count does not match the harness")
    for name in names:
        if assigned_to(name, case["harness"]):
            raise ValueError(f"the harness assigns to input {name}")
    return case


def definitions(case: dict, label: str, root: Path, staged: bool = False) -> tuple[list[str], dict]:
    entry = case["sources"][label]
    if set(entry) - {"file", "sha256", "revision", "note", "definitions"} or not {"file", "sha256", "revision", "definitions"} <= set(entry):
        raise ValueError(f"source {label} needs file, sha256, revision and definitions")
    if Path(entry["file"]).name != entry["file"]:
        raise ValueError("source files live beside case.json")
    data = (root / ("source" if staged else entry["file"])).read_bytes()
    if native.digest(data) != entry["sha256"]:
        raise ValueError(f"source mismatch: {entry['file']} is not the pinned file")
    texts = [extract(data.decode(), item) for item in entry["definitions"]]
    if not texts:
        raise ValueError("no definitions to check")
    listed = [{"name": item["name"], "kind": item.get("kind", "function"), "lines": [item["line"], item["end_line"]],
               "sha256": native.digest(text)} for item, text in zip(entry["definitions"], texts)]
    return texts, {"repository": case["repository"], "path": case["path"], "revision": entry["revision"], "sha256": entry["sha256"],
                   "note": entry.get("note", ""), "definitions": listed,
                   "transformations": ["extract the listed line ranges unchanged", "omit the rest of the file",
                                       "preprocess the extracted definitions with ordinary GCC", "prepend the case prelude", "parse as C"]}


def local_compiler_identity(compiler: str, root: Path, timeout: float = 30) -> dict:
    """Identity of the compiler resolved inside the adapter job that runs it."""
    executable = shutil.which(compiler)
    if executable is None:
        raise ValueError(f"native compiler {compiler} unavailable")
    identity = {"name": Path(compiler).name, "binary_sha256": native.digest(Path(executable).read_bytes())}
    for flag, key in (("--version", "version"), ("-dumpmachine", "target")):
        result = subprocess.run([executable, flag], cwd=root, capture_output=True, text=True, timeout=timeout)
        if result.returncode:
            raise ValueError(f"compiler {key} query failed")
        identity[key] = result.stdout.strip()
    return identity


LINE_MARKER = re.compile(r'^#\s+(\d+)\s+"((?:[^"\\]|\\.)*)"((?:\s+\d+)*)\s*$')
DIRECTIVE_RECORD = re.compile(r"^\s*(?:#|%:)\s*([A-Za-z_][A-Za-z0-9_]*)\b")
NUMERIC_RECORD = re.compile(r"^\s*(?:#|%:)\s*\d")
# GCC joins a line to the next over any of these after the backslash (`is_nvspace` in its libcpp/lex.cc).
ESCAPED_NEWLINE = re.compile(r"\\[ \t\f\v\0]*\r?\n")
# A raw string with any other delimiter is an error to GCC, in skipped text too.
RAW_STRING = re.compile(r'(?<![\w$])(?:u8|[uUL])?R"[^ ()\\\t\v\f\n]{0,16}\(')
TRIGRAPH = re.compile(r"\?\?([=/'()!<>-])")
TRIGRAPHS = dict(zip("=/'()!<>-", "#\\^[]|{}~"))
PRAGMA_OPERATOR = re.compile(r'_Pragma\s*\(\s*(?:u8|[uUL])?"((?:[^"\\]|\\.)*)"\s*\)')
ALLOWED_CANDIDATE_DIRECTIVES = {
    "if", "ifdef", "ifndef", "elif", "elifdef", "elifndef", "else", "endif", "define", "undef",
}
PCH_IDENTIFIER = re.compile(rb"(?<![A-Za-z0-9_$])[A-Za-z_$][A-Za-z0-9_$]*(?![A-Za-z0-9_$])")
PCH_LIMIT = 64 * 1024 * 1024
FIXED_BUILTINS = ["-Wno-builtin-macro-redefined", '-D__TIMESTAMP__="Thu Jan  1 00:00:00 1970"',
                  '-D__DATE__="Jan  1 1970"', '-D__TIME__="00:00:00"', '-D__FILE__="<candidate>"',
                  '-D__BASE_FILE__="<candidate>"', '-D__FILE_NAME__="<candidate>"',
                  '-D__VERSION__="dawnr-fixed-gnu11"']


def dependency_paths(text: str, root: Path) -> list[str]:
    """Resolve GCC's make dependency rule without interpreting any C directive."""
    rule = text.replace("\\\n", " ")
    if ":" not in rule:
        raise ValueError("preprocessor dependency output has no target")
    words = re.findall(r"(?:\\.|[^\s])+", rule.split(":", 1)[1])
    paths = []
    for word in words:
        name = re.sub(r"\\([ #:\\])", r"\1", word)
        path = Path(name)
        resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
        if not resolved.is_file() or not (resolved.is_relative_to(root.resolve()) or resolved.is_relative_to(Path("/usr"))
                                              or resolved.is_relative_to(Path("/lib")) or resolved.is_relative_to(Path("/bin"))):
            raise ValueError(f"preprocessor dependency is outside the permitted roots: {name}")
        paths.append(name)
    return paths


def marker_name(marker: re.Match) -> str:
    """Decode the file name in a GCC linemarker."""
    return bytes(marker.group(2), "utf-8").decode("unicode_escape")


def validate_preprocessor_output(output: str, dependencies: list[str], root: Path) -> None:
    """Refuse preprocessing controls using GCC's linemarkers, dependencies and retained pragmas."""
    allowed = set()
    for name in dependencies:
        path = Path(name)
        allowed.add((root / path).resolve() if not path.is_absolute() else path.resolve())
    candidate = (root / "candidate.c").resolve()
    harness = (root / "harness.h").resolve()
    current = None
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            name = marker_name(marker)
            if name not in ("<built-in>", "<command-line>"):
                path = Path(name)
                resolved = (root / path).resolve() if not path.is_absolute() else path.resolve()
                if resolved not in allowed:
                    raise ValueError(f"line directives are unsupported: GCC names a file it did not read: {name}")
                current = resolved
            else:
                current = None
            continue
        if current in (candidate, harness) and re.match(r"^#pragma(?:\s|$)", line):
            origin = "candidate" if current == candidate else "harness"
            raise ValueError(f"{origin} preprocessing control is unsupported: pragma")


def source_lines(text: str) -> list[str]:
    """Lines split on newline alone, the way GCC counts them, so a form feed or other character stays inside its line."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return lines


def audit_candidate_directives(flags: list[str], root: Path, env: dict[str, str], text: str, trusted: bool = False) -> None:
    """Ask GCC to retain candidate directives, then enforce the allowed complement and the line record GCC keeps.

    In this mode GCC keeps backslash-newlines as written and does not join them, so the audit copy joins them
    first. A directive split across lines then reads as one record, as it does in the real compile. GCC also acts
    on a directive only when `#` is in the first column, so every line of the copy is indented: each directive the
    candidate wrote comes back as text to be judged, and the only markers left are the ones GCC adds for long gaps.
    The copy is named from the candidate's SHA-256 and ends with an identifier the candidate cannot contain. A
    marker that names another file, moves the count backward, or leaves the identifier off its line is refused.
    GCC leaves the lines of a raw string apart, so a joined copy would end one elsewhere: a text with both is refused.
    GNU C11 reads no trigraph, and a text that has one is held to the rule in the reading that does as well.
    The `trusted` part of a linked file may also include headers and use the pragmas a declaration needs.
    """
    replaced = TRIGRAPH.sub(lambda match: TRIGRAPHS[match.group(1)], text)
    if replaced != text:
        audit_candidate_directives(flags, root, env, replaced, trusted)
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    audited = f"audit-{digest[:24]}.c"
    joined, splices = ESCAPED_NEWLINE.subn("", text.removeprefix("\ufeff"))
    if splices and RAW_STRING.search(joined):
        raise ValueError("candidate preprocessing control is unsupported: raw string in a text with joined lines")
    identifier, salt = f"DAWNR_AUDIT_END_{digest[:24]}", 0
    while identifier in joined:
        salt += 1
        identifier = f"DAWNR_AUDIT_END_{digest[:24]}_{salt}"
    body = joined if not joined or joined.endswith("\n") else joined + "\n"
    (root / audited).write_text("".join(f" {line}\n" for line in [*source_lines(body), identifier]), encoding="utf-8")
    try:
        audit = subprocess.run([*flags, "-E", "-fpreprocessed", "-dI", audited], cwd=root, env=env,
                               capture_output=True, encoding="utf-8", errors="surrogateescape", timeout=30)
    except subprocess.TimeoutExpired as error:
        raise ValueError("candidate preprocessing control audit timed out") from error
    if audit.returncode:
        named = re.search(r"(?:directive\s+|error:\s*)#([A-Za-z_][A-Za-z0-9_]*)", audit.stderr)
        name = named.group(1) if named else "unknown"
        raise ValueError(f"candidate preprocessing control is unsupported: {name}: {audit.stderr[:600]}")
    expected = len(source_lines(body)) + 1
    next_line, found = 1, False
    for line in source_lines(audit.stdout):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            if marker_name(marker) != audited or int(marker.group(1)) < next_line:
                raise ValueError("candidate preprocessing control is unsupported: line")
            next_line = int(marker.group(1))
            continue
        directive = DIRECTIVE_RECORD.match(line)
        if trusted and directive and (directive.group(1) == "include" or LINKED_PRAGMA.match(line)):
            next_line += 1
            continue
        if directive and directive.group(1) not in ALLOWED_CANDIDATE_DIRECTIVES:
            name = " ".join(re.sub(r"^\s*(?:#|%:)", "", line).split())[:80] if directive.group(1) == "pragma" else directive.group(1)
            raise ValueError(f"candidate preprocessing control is unsupported: {name}")
        if NUMERIC_RECORD.match(line):
            raise ValueError("candidate preprocessing control is unsupported: line")
        if line.strip() == identifier:
            if next_line != expected:
                raise ValueError("candidate preprocessing control is unsupported: line")
            found = True
        next_line += 1
    if not found:
        raise ValueError("candidate preprocessing control is unsupported: line")


def refuse_pragma_operators(flags: list[str], root: Path, env: dict[str, str], before: str, trusted: bool = False) -> None:
    """Refuse every pragma the candidate has GCC run through `_Pragma`, whether or not GCC writes a line for it.

    GCC runs `once`, `push_macro`, `GCC system_header` and others itself and leaves no record of them in any mode. `_Pragma`
    is a built-in macro, though, and here it is defined as itself. A macro is not expanded inside its own expansion (C11
    6.10.3.4), so each operator the real run would execute stays in the output as text, at the place where it would have
    run, after every macro, paste and conditional. `#ifdef`, `#` and `##` see the same word as in the real run. Up to the
    first operator the two runs are the same, so nothing one does can hide it, and any is refused.
    `before` is the unit up to the candidate. For a linked file the definition stands before its `trusted` part, which may
    use the pragmas a declaration needs and no other.
    """
    keep, trusted_include = "#define _Pragma _Pragma\n", '#include "prelude.h"\n'
    (root / "pragma-kept.c").write_text(before + (keep + trusted_include if trusted else trusted_include + keep) + '#include "candidate.c"\n')
    try:
        kept = subprocess.run([*flags, "-E", "pragma-kept.c"], cwd=root, env=env, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as error:
        raise ValueError("candidate pragma audit timed out") from error
    for file in ("prelude.h", "candidate.c") if trusted else ("candidate.c",):
        text = attributed_text(kept.stdout, file)
        if file == "prelude.h":
            text = PRAGMA_OPERATOR.sub(lambda match: "" if LINKED_PRAGMA.match(f"#pragma {destringized(match.group(1))}") else match.group(), text)
        # the bare word, inside quotes too: a quote GCC left open on one line may close on another in its output
        if "_Pragma" in text:
            named = PRAGMA_OPERATOR.match(text, text.index("_Pragma"))
            name = " ".join(destringized(named.group(1)).split())[:80] if named else "that _Pragma names"
            raise ValueError(f"candidate preprocessing control is unsupported: pragma {name}")
    if kept.returncode:
        raise ValueError(f"candidate preprocessing failed: {kept.stderr[:800]}")


def destringized(operand: str) -> str:
    """The pragma a `_Pragma` operand spells (C11 6.10.9)."""
    return re.sub(r'\\(["\\])', r"\1", operand)


def attributed_text(output: str, file: str) -> str:
    """The lines GCC attributes to `file`, by its line markers, and nothing when it never entered the file."""
    current, body = False, []
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            current = Path(marker_name(marker)).name == file
        elif current:
            body.append(line)
    return "\n".join(body)


def gcc_poisoned_identifiers(source: Path, tag: str, flags: list[str], root: Path, env: dict[str, str]) -> set[str]:
    """Ask GCC which identifiers a header poisoned, using a PCH to enumerate its own state.

    A PCH holds megabytes and the job's folder is small, so each one is removed as soon as its names are read, and the probe after it."""
    state = root / f"{tag}-state.h"
    state.write_text("\n")
    pch = Path(str(state) + ".gch")
    built = subprocess.run([*flags, "-imacros", source.name, "-x", "c-header", state.name, "-o", pch.name], cwd=root, env=env,
                           capture_output=True, text=True, timeout=30)
    if built.returncode:
        origin = "candidate preprocessing control is unsupported: pragma" if "candidate" in tag else f"{tag} pragma policy failed"
        raise ValueError(f"{origin}: {built.stderr[:600]}")
    if pch.stat().st_size > PCH_LIMIT:
        raise ValueError(f"{tag} pragma policy artifact exceeded {PCH_LIMIT} bytes")
    with pch.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
        names = {match.group().decode("ascii") for match in PCH_IDENTIFIER.finditer(data)}
    pch.unlink()
    normal_pch = root / f"{tag}-normal.gch"
    normal = subprocess.run([*flags, "-x", "c-header", source.name, "-o", normal_pch.name], cwd=root, env=env,
                            capture_output=True, text=True, timeout=30)
    if normal.returncode == 0:
        if normal_pch.stat().st_size > PCH_LIMIT:
            raise ValueError(f"{tag} pragma policy artifact exceeded {PCH_LIMIT} bytes")
        with normal_pch.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as data:
            names.update(match.group().decode("ascii") for match in PCH_IDENTIFIER.finditer(data))
        normal_pch.unlink()
    probe = root / f"{tag}-poison-probe.c"
    probe.write_text("".join(f"#if defined({name})\n#endif\n" for name in sorted(names)))
    loading = ["-include", source.name] if normal.returncode == 0 else ["-imacros", source.name]
    checked = subprocess.run([*flags, *loading, "-fsyntax-only", probe.name], cwd=root, env=env,
                             capture_output=True, text=True, timeout=30)
    probe.unlink()
    return set(re.findall(r'attempt to use poisoned [‘\'"]([^’\'"]+)', checked.stderr))


def candidate_tokens(output: str) -> str:
    """Preprocessed bytes GCC attributes to candidate.c, using only its line markers."""
    found = current = False
    body = []
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            current = Path(marker_name(marker)).name == "candidate.c"
            if current:
                found = True
            continue
        if current:
            body.append(line)
    if not found:
        raise ValueError("preprocessor output has no attributed candidate region")
    return "\n".join(body) + "\n"


def candidate_effect(output: str) -> str:
    """Preprocessed bytes after GCC first enters candidate.c, excluding attribution markers."""
    found = False
    body = []
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            if Path(marker_name(marker)).name == "candidate.c":
                found = True
            continue
        if found:
            body.append(line)
    if not found:
        raise ValueError("preprocessor output has no attributed candidate region")
    return "\n".join(body) + "\n"


# The candidate is untrusted. CBMC reads it and GCC runs it, so it may use only what was shown to mean the same to both
# and may not reach names the gate relies on. Everything below reads GCC's preprocessed tokens, never raw text.
LEXEME = re.compile(r"""(?P<space>\s+)
    |(?P<literal>(?:u8|[uUL])?(?:"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'))
    |(?P<number>\.?[0-9](?:[eEpP][+-]|[A-Za-z0-9_.])*)
    |(?P<name>(?:[^\W\d]|\$|\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8})(?:\w|\$|\\u[0-9a-fA-F]{4}|\\U[0-9a-fA-F]{8})*)
    |(?P<punct>%:%:|<<=|>>=|\.\.\.|->|\+\+|--|<<|>>|<=|>=|==|!=|&&|\|\||\*=|/=|%=|\+=|-=|&=|\^=|\|=|\#\#|<:|:>|<%|%>|%:
        |[\[\](){}.&*+\-~!/%<>^|?:;=,#])
    |(?P<other>.)""", re.VERBOSE)
DIGRAPHS = {"<:": "[", ":>": "]", "<%": "{", "%>": "}", "%:": "#", "%:%:": "##"}
C_KEYWORDS = frozenset("""auto break case char const continue default do double else enum extern float for goto if inline int
    long register restrict return short signed sizeof static struct switch typedef union unsigned void volatile while
    _Alignas _Alignof _Atomic _Bool _Static_assert _Thread_local""".split())
GNU_KEYWORDS = frozenset("""typeof __typeof __typeof__ __alignof __alignof__ __inline __inline__ __const __const__ __signed
    __signed__ __volatile __volatile__ __restrict __restrict__ __func__ __FUNCTION__ __PRETTY_FUNCTION__""".split())
# Keywords refused even where a trusted header spells them.
REFUSED_KEYWORDS = frozenset("""asm _Complex _Generic _Imaginary _Noreturn __auto_type __bf16 __complex __complex__ __float128
    __float80 __fp16 __ibm128 __imag __imag__ __int128 __label__ __real __real__ __thread __seg_fs __seg_gs
    __transaction_atomic __transaction_relaxed __transaction_cancel""".split())
EXTENDED_TYPE = re.compile(r"_(?:Float|Decimal)[0-9]+x?|_(?:Accum|Fract|Sat)")
BUILTINS = frozenset(["__builtin_" + name for name in """popcount popcountl popcountll clz clzl clzll ctz ctzl ctzll ffs ffsl ffsll
    bswap16 bswap32 bswap64 expect offsetof va_list va_start va_arg va_end va_copy isnan isinf isinf_sign isnormal signbit
    signbitf signbitl fpclassify huge_val huge_valf inff nanf fabs fabsf unreachable trap abort""".split()])
ATTRIBUTES = frozenset("""unused maybe_unused noinline always_inline fallthrough cold hot warn_unused_result nodiscard
    deprecated format""".split())
WRAPPER_PREFIXES = ("dawnr_", "__asan_", "__ubsan_", "__lsan_", "__tsan_", "__msan_", "__sanitizer_")
# Functions the replay and sampler wrappers call, which a candidate may therefore not define.
WRAPPER_CALLS = ("dprintf", "strtoul", "strtoull", "memcpy", "atexit", "malloc")
TYPE_OPERATORS = ("sizeof", "typeof", "__typeof", "__typeof__", "_Alignof", "__alignof", "__alignof__")
INTEGER = re.compile(r"(?:0[xX][0-9a-fA-F]+|0[0-7]*|[1-9][0-9]*)(?:[uU](?:l|L|ll|LL)?|(?:l|L|ll|LL)[uU]?)?")
FLOATING = re.compile(r"(?:(?:[0-9]+\.[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[0-9]+[eE][+-]?[0-9]+"
                      r"|0[xX](?:[0-9a-fA-F]+\.?[0-9a-fA-F]*|\.[0-9a-fA-F]+)[pP][+-]?[0-9]+)[fFlL]?")


def lexemes(line: str) -> list[tuple[str, str]]:
    """(kind, spelling) of one preprocessed line, digraphs written as the punctuators they stand for."""
    found = []
    for match in LEXEME.finditer(line):
        kind = match.lastgroup
        if kind != "space":
            text = match.group()
            found.append((kind, DIGRAPHS.get(text, text) if kind == "punct" else text))
    return found


def marked_lexemes(output: str, wanted) -> list[tuple[str, str, bool]]:
    """(kind, spelling, from a system header) of the lines whose line marker names a wanted file. GCC flags the
    tokens a system header's macro wrote with 3, and the tokens the file itself wrote without it."""
    found, current, system = [], False, False
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            current, system = wanted(Path(marker_name(marker)).name), "3" in marker.group(3).split()
        elif current:
            found += [(kind, text, system) for kind, text in lexemes(line)]
    return found


def group_end(words: list[str], start: int) -> int:
    """The index after the bracket group opening at `start`."""
    depth = 0
    for index in range(start, len(words)):
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(words[index], 0)
        if depth == 0:
            return index + 1
    raise ValueError("candidate's brackets do not balance")


def declarator_name(head: list[str]) -> str | None:
    """The function a file-scope header ending in its parameter list names."""
    words = head + ["", "", ""]
    for index, word in enumerate(head):
        after = words[index + 1]
        if (word[:1].isalpha() or word[:1] == "_") and word not in C_KEYWORDS | GNU_KEYWORDS and after in ("(", ")"):
            # In `T (*f(int))(int)` and `T (f)(int)` the first word is the return type, not the name.
            if after == "(" and (words[index + 2] in ("*", "(") or words[index + 3:index + 5] == [")", "("]):
                continue
            return word
    return None


def defined_functions(words: list[str], external: bool = False) -> set[str]:
    """Names of the functions defined at file scope in a token stream, or only of those that are not static. `static` inside a
    parameter's brackets says how long the array is and nothing of the function."""
    plain, index = [], 0
    while index < len(words):
        word = words[index]
        if word in ("__attribute__", "__attribute", "__asm__", "__asm", "asm", "__typeof__", "__typeof", "typeof",
                    "_Atomic", "_Alignas") and words[index + 1:index + 2] == ["("]:
            index = group_end(words, index + 1)
        elif word == "[" and words[index + 1:index + 2] == ["["]:
            index = group_end(words, index)
        else:
            if word != "__extension__":
                plain.append(word)
            index += 1
    def named(head: list[str]) -> str | None:
        level, static = 0, False
        for word in head:
            level += {"(": 1, "[": 1, ")": -1, "]": -1}.get(word, 0)
            static = static or (level == 0 and word == "static")
        return None if external and static else declarator_name(head)

    found, head, depth, index = set(), [], 0, 0
    while index < len(plain):
        word = plain[index]
        header = depth == 0 and head[-1:] == [")"] and "=" not in head
        if depth == 0 and word == "{":
            index = group_end(plain, index)
            if header:
                found.add(named(head))
                head = []
            else:
                head.append("{}")
            continue
        depth += {"(": 1, ")": -1}.get(word, 0)
        if header and (word[:1].isalpha() or word[:1] == "_"):
            found.add(named(head))  # an old-style definition: parameter declarations follow the list
        head = [] if depth == 0 and word == ";" else head + [word]
        index += 1
    return found - {None}


def check_literal(text: str) -> None:
    """ISO C escapes only. A u, U or u8 literal has another type in CBMC, and L is taken for plain ASCII only."""
    prefix, body = re.match(r"(u8|[uUL]?)(.*)", text, re.S).groups()
    if prefix not in ("", "L"):
        raise ValueError(f"candidate uses a {prefix} literal, which CBMC types differently from GCC")
    escapes = re.findall(r"\\(.)", body)
    if any(escape not in "'\"?\\abfnrtvxuU01234567" for escape in escapes):
        raise ValueError(f"candidate uses an escape that is not ISO C: {text[:40]}")
    if prefix and (not body.isascii() or any(escape in "xuU01234567" for escape in escapes)):
        raise ValueError(f"candidate uses a wide literal that is not plain ASCII: {text[:40]}")


def check_attributes(group: list[str], scoped: bool, allowed: frozenset = ATTRIBUTES) -> None:
    """Each attribute of `((a, b(x)))`, or of `[[a, gnu::b]]`, is one that changes nothing a run does."""
    words, index = group[2:-2], 0
    while index < len(words):
        if words[index] == ",":
            index += 1
            continue
        if scoped and words[index + 1:index + 3] == [":", ":"]:
            index += 3
        name = words[index].strip("_")
        if name not in allowed:
            raise ValueError(f"candidate uses an attribute that is not allowed: {name}")
        index += 1
        if words[index:index + 1] == ["("]:
            index = group_end(words, index)


def check_candidate_tokens(tokens: list[tuple[str, str, bool]], trusted: set[str], names: set[str] | None) -> None:
    """Refuse every token of the candidate that is not on the allowed list. `trusted` holds the identifiers of the
    prelude's own preprocessed text, and `names` the items of the case, when the candidate came from a case."""
    words = [text for _, text, _ in tokens]
    listed = names or set()
    stops = {f"dawnr_stop{name}" for name in STOP_BUILTINS}
    braces, index = [], 0
    while index < len(tokens):
        kind, word, system = tokens[index]
        if kind == "other" or word in ("#", "##"):
            raise ValueError(f"candidate uses a character that is not C: {word}")
        if kind == "literal":
            check_literal(word)
        elif kind == "number":
            if not (INTEGER.fullmatch(word) or FLOATING.fullmatch(word)):
                raise ValueError(f"candidate uses a number form that is not allowed: {word}")
            if re.fullmatch(r"[1-9][0-9]*[lL]*", word) and int(word.rstrip("lL")) > 2 ** 63 - 1:
                raise ValueError(f"candidate uses a number too large for long long: {word}")
        elif kind == "name":
            if word.strip("_") == "asm":
                raise ValueError("candidate uses assembler")
            if not word.isascii() or "\\" in word:
                raise ValueError(f"candidate uses an identifier that is not ASCII: {word}")
            if word in ("__attribute__", "__attribute") and words[index + 1:index + 3] == ["(", "("]:
                end = group_end(words, index + 1)
                check_attributes(words[index + 1:end], scoped=False)
                index = end
                continue
            if word == "__extension__":
                # Before a statement expression it only silences GCC, and `refuse_extensions` blanks it before GCC is asked.
                if not system and words[index + 1:index + 3] != ["(", "{"]:
                    raise ValueError("candidate uses __extension__")
            elif word in REFUSED_KEYWORDS or EXTENDED_TYPE.fullmatch(word):
                raise ValueError(f"candidate uses a keyword that is not allowed: {word}")
            elif word.startswith("__CPROVER"):
                pass  # only a trusted macro can put one here: GCC has poisoned every name the candidate writes
            elif word.startswith(WRAPPER_PREFIXES) and word not in stops:
                raise ValueError(f"candidate uses a name of the gate's own: {word}")
            elif word == "main" and word not in listed:
                raise ValueError("candidate uses a name of the gate's own: main")
            elif word.startswith(("__builtin_", "__sync_", "__atomic_")):
                if word not in BUILTINS:
                    raise ValueError(f"candidate uses a builtin that is not allowed: {word}")
            elif re.match(r"__|_[A-Z]", word) and word not in C_KEYWORDS | GNU_KEYWORDS | trusted | set(STOP_FUNCTIONS):
                raise ValueError(f"candidate uses a reserved identifier the prelude does not declare: {word}")
            if word in TYPE_OPERATORS and not system:
                operand = index + 1
                while words[operand:operand + 1] and words[operand] in ("-", "+", "*", "&", "!", "~", "sizeof"):
                    operand += 1
                inner = words[operand:group_end(words, operand)] if words[operand:operand + 1] == ["("] else []
                # Both tools give `c ? 1 : 0` the type int; other arms may need a promotion CBMC does not make.
                plain = inner.count("?") == 1 and inner[-5:-4] == ["?"] and INTEGER.fullmatch(inner[-4]) and INTEGER.fullmatch(inner[-2])
                if "?" in inner and not plain:
                    raise ValueError("candidate takes the type of a conditional expression, which CBMC does not promote")
        elif word == "[" and words[index + 1:index + 2] == ["["]:
            end = group_end(words, index)
            check_attributes(words[index:end], scoped=True)
            index = end
            continue
        elif word == "{":
            head = words[max(0, index - 3):index]
            braces.append(bool({"struct", "union"} & set(head[-2:])))
        elif word == "}":
            if not braces:
                raise ValueError("candidate's braces do not balance")
            braces.pop()
        elif word == ":" and braces and braces[-1] and "?" not in words[index - 4:index]:
            width = words[index + 1] if index + 1 < len(words) else ""
            if not INTEGER.fullmatch(width) or int(width.rstrip("uUlL"), 0 if width[:2].lower() == "0x" else 10) > 32:
                raise ValueError("candidate uses a bit-field wider than 32 or not written as a number")
        index += 1
    if braces or (words and words[-1] not in (";", "}")):
        raise ValueError("candidate does not end at the end of a declaration, so the harness would continue it")
    defined = defined_functions(words)
    for name in sorted(defined & {*STOP_FUNCTIONS, *WRAPPER_CALLS}):
        raise ValueError(f"candidate defines a name the gate relies on: {name}")
    if names is not None:
        for name in sorted(defined - names - stops):
            raise ValueError(f"candidate defines a function that is not one of the case's items: {name}")


ASSERT_HEAD = re.compile(r"__extension__\s*\(\s*\{\s*if\s*\(")
ASSERT_ELSE = re.compile(r"\s*;\s*else\s*__assert_fail\s*\(")
ASSERT_TAIL = re.compile(r"\s*;\s*\}\s*\)")


def closing(text: str, start: int) -> int:
    """The index after the parenthesis that closes the one at `start`, or -1."""
    depth = 0
    for match in LEXEME.finditer(text, start):
        depth += {"(": 1, ")": -1}.get(match.group(), 0)
        if depth == 0:
            return match.end()
    return -1


def portable_asserts(text: str) -> str:
    """glibc's GNU C expansion of assert, `__extension__ ({ if (e) ; else __assert_fail (...); })`, written as the
    conditional glibc uses for other compilers. A drafted case holds the expansion itself, with no marker to show that
    a system header wrote it. The condition and the arguments are kept whole, so they are judged like any other text."""
    out, position = [], 0
    for head in ASSERT_HEAD.finditer(text):
        condition = closing(text, head.end() - 1) if head.start() >= position else -1
        call = ASSERT_ELSE.match(text, condition) if condition > 0 else None
        arguments = closing(text, call.end() - 1) if call else -1
        tail = ASSERT_TAIL.match(text, arguments) if arguments > 0 else None
        if tail:
            said = re.sub(r"__extension__\s+__PRETTY_FUNCTION__", "__func__", text[call.end():arguments - 1])
            out.append(f"{text[position:head.start()]}(({text[head.end():condition - 1]}) ? (void) 0 : __assert_fail ({said}))")
            position = tail.end()
    return "".join(out) + text[position:]


def judged_text(output: str) -> str:
    """The unit as the candidate rules read it: every run of candidate lines with its expanded asserts made portable."""
    lines, run, current = [], [], False
    for line in [*source_lines(output), '# 1 "end"']:
        marker = LINE_MARKER.fullmatch(line)
        if marker and run:
            lines += portable_asserts("\n".join(run)).split("\n")
            run = []
        (run if current and not marker else lines).append(line)
        if marker:
            current = Path(marker_name(marker)).name == "candidate.c"
    return "".join(f"{line}\n" for line in lines[:-1])


def refuse_extensions(native_unit: str, flags: list[str], root: Path, env: dict[str, str], whole_case: bool) -> None:
    """GCC names what goes beyond ISO C11 in the candidate's lines, and sizeof of a function and variable arrays.
    The candidate's copies of `__extension__` are blanked, since they would silence it."""
    lines, current = [], False
    for line in source_lines(native_unit):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            current = Path(marker_name(marker)).name == "candidate.c"
        elif current:
            line = LEXEME.sub(lambda match: " " if match.group() == "__extension__" else match.group(), line)
        lines.append(line)
    (root / "extensions.i").write_text("".join(f"{line}\n" for line in lines))
    try:
        done = subprocess.run([*flags, "-Wpedantic", "-Wpointer-arith", "-Wvla", "-fsyntax-only", "extensions.i"], cwd=root,
                              env=env, capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired as error:
        raise ValueError("candidate extension check timed out") from error
    for message in re.findall(r"(?m)^candidate\.c:\d+:\d+: warning: (.*)$", done.stderr):
        # `[[...]]` attributes and a spare `;` change nothing; the attribute names are checked on the tokens. A statement expression has the value,
        # the order and the scope GCC gives it in CBMC too (test_native_closure.py, STATEMENT_EXPRESSIONS), and what stands in it is judged as any other text.
        if ((re.search(r"\[-W(pedantic|pointer-arith|vla)[^\]]*\]$", message) or message.startswith("ISO C"))
                and "extra ';' outside" not in message and "braced-groups within expressions" not in message and "'[[]]' attributes" not in message):
            raise ValueError(f"candidate uses a form that is not ISO C11: {message[:200]}")
    if done.returncode and whole_case:
        raise ValueError(f"GCC does not compile the unit: {done.stderr[:800]}")


def enum_types(text: str) -> list[dict]:
    """Each `enum` of a preprocessed text, in order: where it starts and ends with its attributes, its tag, its body's place if it has one, and
    whether it only declares (`enum { A };`, `enum tag;`)."""
    tokens = [(match.lastgroup, match.group(), match.start(), match.end()) for match in LEXEME.finditer(text) if match.lastgroup != "space"]
    words, found = [token[1] for token in tokens], []
    for index, (kind, word, start, _) in enumerate(tokens):
        if kind != "name" or word != "enum":
            continue
        def past_attributes(at: int) -> int:
            while words[at:at + 1] and words[at] in ("__attribute__", "__attribute"):
                at = group_end(words, at + 1)
            return at
        at, tag, body = past_attributes(index + 1), None, None
        if tokens[at][0] == "name":
            tag, at = words[at], at + 1
        if words[at:at + 1] == ["{"]:
            close = group_end(words, at)
            body, at = (tokens[at][2], tokens[close - 1][3]), past_attributes(close)
        found.append({"start": start, "end": tokens[at - 1][3], "tag": tag, "body": body, "bare": words[at:at + 1] == [";"]})
    return found


def replaced(text: str, pieces: list[tuple[int, int, str]]) -> str:
    """The text with each (start, end, new) written in, from left to right; one that lies inside another is dropped."""
    out, position = [], 0
    for start, end, new in sorted(pieces):
        if start >= position:
            out += [text[position:start], new]
            position = end
    return "".join(out) + text[position:]


def with_a_negative_constant(text: str) -> str:
    """The text with a constant of -1 before the first of each enum: GCC then makes the type signed, and every other constant keeps its value."""
    bodies = [item["body"][0] + 1 for item in enum_types(text) if item["body"]]
    return replaced(text, [(at, at, f" dawnr_signed_{number} = -1, ") for number, at in enumerate(bodies)])


def with_enums_as(text: str, types: dict[int, str]) -> str:
    """The text with an integer type for each numbered enum and for every use of its tag. A definition stays in place inside a sizeof, so that its
    constants stay in their scope."""
    enums, pieces = enum_types(text), []
    defined = [item for item in enums if item["body"]]
    tags = {defined[number]["tag"]: kind for number, kind in types.items() if defined[number]["tag"]}
    for item in enums:
        number = next((index for index, other in enumerate(defined) if other is item), None)
        kind = tags.get(item["tag"]) if number is None else types.get(number)
        if kind and not item["bare"]:
            whole = text[item["start"]:item["end"]]
            pieces.append((item["start"], item["end"], f"__typeof__((sizeof({whole}), ({kind})0))" if item["body"] else kind))
    return replaced(text, pieces)


def settled_enums(text: str, machine: str, root: Path, compiler_identity: dict, every: bool = False) -> str:
    """The checker's text, with enum types written so that CBMC reads them as GCC does, or a refusal.

    GCC makes an enum with no negative constant `unsigned int` (GCC manual, "Structures, unions, enumerations, and bit-fields implementation"), and
    in arithmetic C11 6.3.1.1 keeps it unsigned. CBMC 6.11.0 stores it so and then computes in `int` (get_c_type in src/ansi-c/c_typecast.cpp), so
    `<`, `/`, `%`, `>>`, `-` and an index can differ. GCC decides here whether that shows: it compiles the text again with a -1 in each enum, which makes the types
    signed, and when the code is the same no operation reads the sign and the text stays as it is. Otherwise, or with `every`, each enum is written as the
    unsigned type GCC says it has. That text has to be the same program for GCC, and then no sign may show any more. The signed overflow check is on, since CBMC
    has it, and only traps, since its report would hold the column numbers that an edit moves. A constant that is no `int` makes GCC choose a wider or
    unsigned type for all of them and CBMC cut it, so a unit that needs such an enum is refused."""
    enums = enum_types(text)
    if not any(item["body"] for item in enums):
        return text
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "TMP", "TMPDIR", "TEMP") if key in os.environ}
    env.update(LC_ALL="C")
    flags = ["gcc", *native_run.compiler_options(machine, compiler_identity["target"]), "-std=gnu11"]

    def gcc(source: str, *options: str) -> subprocess.CompletedProcess:
        (root / "enums.i").write_text(source)
        try:
            return subprocess.run([*flags, *options, "enums.i"], cwd=root, env=env, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired as error:
            raise ValueError("the check of the enum types timed out") from error

    def code_of(source: str, level: str = "-O0") -> str | None:
        done = gcc(source, "-w", level, "-fsanitize=signed-integer-overflow", "-fsanitize-undefined-trap-on-error", "-S", "-o", "-")
        return done.stdout if done.returncode == 0 else None

    def unsigned_type(item: dict) -> str | None:
        """The type GCC gave the enum, if it is unsigned and no wider than int: an array of -1 elements stops the compiler otherwise."""
        whole = text[item["start"]:item["end"]]
        for kind in ("unsigned int", "unsigned char", "unsigned short"):
            asked = f"__typeof__((sizeof(char[__builtin_types_compatible_p({whole}, {kind}) ? 1 : -1]), ({kind})0))"
            if gcc(replaced(text, [(item["start"], item["end"], asked)]), "-w", "-fsyntax-only").returncode == 0:
                return kind
        return None

    # Without its line markers no line is a system header's, and GCC names each constant that is no int.
    plain = "\n".join("" if line.startswith("#") else line for line in text.split("\n"))
    wide_lines = {int(line) for line in re.findall(r"(?m)^enums\.i:(\d+):\d+: warning: ISO C restricts enumerator values to range of", gcc(plain, "-Wpedantic", "-fsyntax-only").stderr)}
    if not wide_lines and all(item["bare"] for item in enums):
        return text
    original = code_of(text)
    if original is None:
        raise ValueError("GCC does not compile the checker's text, so its enum types cannot be judged")
    if wide_lines:
        line_of = lambda place: text.count("\n", 0, place) + 1
        wide = [item for item in enums if item["body"] and any(line_of(item["body"][0]) <= line <= line_of(item["body"][1]) for line in wide_lines)]
        if code_of(replaced(text, [(item["start"], item["end"], "struct dawnr_absent") for item in wide])) is None:
            raise ValueError("the unit uses an enum with a constant that is no int, which CBMC gives another type and value: " + ", ".join(item["tag"] or "no tag" for item in wide)[:200])
    if not every and original == code_of(with_a_negative_constant(text)):
        return text
    types = {number: unsigned_type(item) for number, item in enumerate(item for item in enums if item["body"])}
    settled = with_enums_as(text, {number: kind for number, kind in types.items() if kind})
    # `i == v` comes out with its operands the other way round at -O0, and the same at -O1.
    same = code_of(settled) == original or code_of(settled, "-O1") == code_of(text, "-O1")
    if not same or code_of(with_a_negative_constant(settled)) != code_of(settled):
        raise ValueError("the unit computes with an enum type whose sign CBMC and GCC were not shown to share")
    return settled


def harness_apart(output: str, apart: str) -> str:
    """The unit's output with everything from the harness on taken from the run that never read the candidate."""
    def split(text: str) -> tuple[list[str], list[str]]:
        lines = source_lines(text)
        for index, line in enumerate(lines):
            marker = LINE_MARKER.fullmatch(line)
            if marker and Path(marker_name(marker)).name == "harness.h":
                return lines[:index], lines[index:]
        raise ValueError("preprocessor output has no attributed harness region")
    harness = split(apart)[1]
    # Run apart, GCC may follow the marker that enters the harness with a blank line and a second marker back to
    # line 1. The two cancel out, and without them the joined text is what one run writes.
    if harness[1:3] == ["", '# 1 "harness.h"']:
        del harness[1:3]
    return "".join(f"{line}\n" for line in [*split(output)[0], *harness])


# What a declaration in a linked file's trusted part may carry besides: none of these names, places or runs anything.
DECLARATION_ATTRIBUTES = ATTRIBUTES | frozenset("""packed aligned may_alias transparent_union noreturn const pure nonnull nothrow leaf
    malloc alloc_size alloc_align returns_nonnull sentinel format_arg""".split())
LINKED_PRAGMA = re.compile(r"\s*(?:#|%:)\s*pragma\s+(?:pack|GCC\s+diagnostic|STDC)\b")


def check_linked_prelude(output: str) -> None:
    """The trusted part of a linked file holds its includes and types. It may not define a function, name anything of the gate's or the
    checker's, or give a symbol another name (an `asm` label, an alias, a pragma) or a time to run (a constructor)."""
    lines, whole, inside, current = [], [], False, False
    for line in source_lines(output):
        marker = LINE_MARKER.fullmatch(line)
        if marker:
            inside = Path(marker_name(marker)).name == "prelude.h"
            current = inside and "3" not in marker.group(3).split()
            continue
        if inside and not line.startswith("#"):
            whole.append(line)   # a system header's macro may write an attribute here, but nothing may define a function
        if current and line.lstrip().startswith("#"):
            if not LINKED_PRAGMA.match(line):
                raise ValueError(f"its trusted part uses a pragma that is not allowed: {line.strip()[:60]}")
        elif current:
            lines.append(line)
    words = [text for line in lines for _, text in lexemes(line)]
    for index, word in enumerate(words):
        if word.strip("_") == "asm" or word.startswith(("__CPROVER", *WRAPPER_PREFIXES)):
            raise ValueError(f"its trusted part uses a name that is not allowed: {word}")
        if word in ("__attribute__", "__attribute") and words[index + 1:index + 3] == ["(", "("]:
            check_attributes(words[index + 1:group_end(words, index + 1)], False, DECLARATION_ATTRIBUTES)
        elif word == "[" and words[index + 1:index + 2] == ["["]:
            check_attributes(words[index:group_end(words, index)], True, DECLARATION_ATTRIBUTES)
    for name in sorted(defined_functions([text for line in whole for _, text in lexemes(line)])):
        raise ValueError(f"its trusted part defines a function: {name}")


def compiled_names(text: str, stem: str, machine: str, root: Path, compiler_identity: dict) -> dict[str, set[str]]:
    """Compile preprocessed text to `stem`.o and say which names the object defines for other files and which it needs from them. The
    compiler reads every declarator, so no spelling of one hides a name. In nm's portable format a line is the name and then its type,
    and `U` is a name the object needs."""
    (root / f"{stem}.i").write_text(text)
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "TMP", "TMPDIR", "TEMP") if key in os.environ}
    env.update(LC_ALL="C")
    flags = [*native_run.compiler_options(machine, compiler_identity["target"]), "-std=gnu11", "-O0", "-w"]
    try:
        done = subprocess.run(["gcc", *flags, "-c", f"{stem}.i", "-o", f"{stem}.o"], cwd=root, env=env, capture_output=True, text=True, timeout=30)
        if done.returncode:
            raise ValueError(f"GCC does not compile it: {done.stderr[:800]}")
        listed = subprocess.run(["nm", "-P", "-g", f"{stem}.o"], cwd=root, env=env, capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ValueError(f"its names could not be read: {error}") from error
    if listed.returncode:
        raise ValueError(f"its names could not be read: {listed.stderr[:300]}")
    names = {"defined": set(), "needed": set()}
    for line in listed.stdout.splitlines():
        name, kind = line.split()[:2]
        names["needed" if kind in "Uvw" else "defined"].add(name)
    return names


def prepared_linked(entry: dict, data: bytes, machine: str, root: Path, compiler_identity: dict, stop_builtins: tuple[str, ...] = STOP_BUILTINS) -> dict:
    """One linked project file as CBMC and the compiler get it. Only GCC reads its text, once for each configuration, in the job that reads
    the unit, and what stands after its `prelude_end` lines is held to every rule of the extracted text."""
    if native.digest(data) != entry["sha256"]:
        raise ValueError(f"source mismatch: {entry['file']} is not the pinned file")
    text, end = data.decode(), entry.get("prelude_end", 0)
    lines = [line + "\n" for line in source_lines(text)]
    if end > len(lines):
        raise ValueError(f"linked file {entry['path']}: prelude_end is past its last line")
    root.mkdir(parents=True, exist_ok=True)
    try:
        result = preprocess_pair("".join(lines[end:]), "".join(lines[:end]), machine, root, "", compiler_identity, stop_builtins, allocator=False)
        for configuration in ("checker", "native"):
            check_linked_prelude(result[configuration])
        refuse_object_names(unit_words(result["native"]))
        if "harness" in defined_functions(unit_words(result["native"])):
            raise ValueError("it defines a function called harness, as the unit does")
        compiled = compiled_names(result["native"], "whole", machine, root, compiler_identity)
        for name in sorted(compiled["defined"] & {*WRAPPER_CALLS, *STOP_FUNCTIONS, "main", "harness"}):
            raise ValueError(f"it defines a name the gate relies on: {name}")
    except ValueError as error:
        raise ValueError(f"linked file {entry['path']}: {error}") from error
    return {**{key: entry[key] for key in ("file", "sha256", "path")}, "source": text, "checker": result["checker"], "native": result["native"],
            **({"unsettled": result["unsettled"]} if "unsettled" in result else {}), "dependencies": result["dependencies"], "defines": sorted(defined_functions(unit_words(result["native"]), external=True)),
            "names": {"written": defined_functions(unit_words(result["native"]), external=True), **compiled}}


def unit_words(output: str) -> list[str]:
    """The tokens of a preprocessed unit, without its line markers and pragmas."""
    return [word for line in source_lines(output) if not line.startswith("#") for _, word in lexemes(line)]


def refuse_object_names(words: list[str]) -> None:
    """In a file of its own `int dprintf;` compiles, and the replay would then call an integer. A name the wrappers call, or a stop,
    may be declared at file scope as a function only."""
    depth, initializer = 0, False
    for index, word in enumerate(words):
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(word, 0)
        if depth == 0:
            initializer = word == "=" or (initializer and word not in (",", ";"))
            if word in (*WRAPPER_CALLS, *STOP_FUNCTIONS) and not initializer and words[index + 1:index + 2] != ["("]:
                raise ValueError(f"it declares an object with a name the gate relies on: {word}")


def refuse_shared_definitions(files: list[dict]) -> None:
    """The unit and its linked files have to be one program that the linker and CBMC read alike. `written` holds the functions a file's
    text gives a body and does not make static, `defined` and `needed` what its compiled object has.

    Where the linker finds a name defined twice CBMC keeps one of the two, objects included. And an inline body that is no external
    definition (C11 6.7.4 paragraph 7) is not there for the linker, where CBMC gives it to the calls in every file."""
    owners: dict[str, str] = {}
    for file in files:
        for name in sorted(file["written"] | file["defined"]):
            if name in owners:
                raise ValueError(f"{file['path']} defines {name}, which {owners[name]} defines too")
            owners[name] = file["path"]
    for file in files:
        for name in sorted(file["written"] - file["defined"]):
            for other in files:
                if other is not file and name in other["needed"]:
                    raise ValueError(f"{other['path']} calls {name}, which {file['path']} has an inline body of and no definition for the linker")


def preprocess_pair(text: str, prelude: str, machine: str, root: Path, harness_source: str,
                    compiler_identity: dict, stop_builtins: tuple[str, ...] = STOP_BUILTINS, macros: str = "",
                    names: set[str] | None = None, allocator: bool = True) -> dict:
    """Preprocess the trusted-prelude, candidate and harness unit in both configurations. The harness is preprocessed
    in a run of its own that reads the prelude and the case's `macros` items and nothing else of the candidate.
    `allocator` is off for a linked file, since the unit already defines the checker's allocator."""
    plain = skeleton(text)
    reserved = sorted({token for token in re.findall(r"[A-Za-z_$][\w$]*", plain)
                       if token.startswith(("CPROVER", "__CPROVER"))})
    if reserved:
        raise ValueError(f"candidate uses the reserved checker namespace: {reserved[0]}")
    for name, value in (("prelude.h", prelude), ("candidate.c", text), ("harness.h", harness_source)):
        (root / name).write_text(value)
    builtin_prototypes = "".join(f"void dawnr_stop{name}(void);\n" for name in stop_builtins)
    prefix = ("void *__CPROVER_allocate(__SIZE_TYPE__, _Bool);\n"
              "void *dawnr_allocate(__SIZE_TYPE__);\n"
              "void __CPROVER_assume(_Bool);\n"
              "void __CPROVER_assert(_Bool, const char *);\n"
              + builtin_prototypes
              + ("#ifdef __CPROVER__\n"
                 "void *dawnr_allocate(__SIZE_TYPE__ size) { return __CPROVER_allocate(size, 0); }\n"
                 "#endif\n" if allocator else ""))
    unit_text = prefix + '#include "prelude.h"\n#include "candidate.c"\n#include "harness.h"\n'
    (root / "unit.c").write_text(unit_text)
    apart = root / "apart"
    apart.mkdir(exist_ok=True)
    for name, value in (("prelude.h", prelude), ("candidate.c", macros), ("harness.h", harness_source), ("unit.c", unit_text)):
        (apart / name).write_text(value)
    poison = "#pragma GCC poison " + " ".join(CBMC_IDENTIFIERS) + "\n"
    (root / "policy.c").write_text(prefix + '#include "prelude.h"\n' + poison + '#include "candidate.c"\n')
    (root / "pragma-trusted.c").write_text(prefix + '#include "prelude.h"\n')
    (root / "pragma-candidate.c").write_text(prefix + '#include "prelude.h"\n#include "candidate.c"\n')
    options = native_run.compiler_options(machine, compiler_identity["target"])
    stop_defines = [f"-D{name}()=dawnr_stop{name}()" for name in stop_builtins]
    compiler_common = ["gcc", "-std=gnu11", "-O0", *FIXED_BUILTINS, *stop_defines, *options]
    common = [*compiler_common, "-E", "-MD", "-MT", "unit.i", "-x", "c"]
    configurations = {
        "checker": ["-D__CPROVER__=1", "-U__SANITIZE_ADDRESS__", "-U__SANITIZE_THREAD__", "-U__SANITIZE_UNDEFINED__"],
        "native": ["-U__CPROVER__", "-fsanitize=address,undefined"],
    }
    result = {"dependencies": {}, "candidate_tokens": {}, "candidate_effect": {}}
    env = {key: os.environ[key] for key in ("PATH", "SystemRoot", "TMP", "TMPDIR", "TEMP") if key in os.environ}
    env.update(LC_ALL="C", SOURCE_DATE_EPOCH="0")
    audit_candidate_directives(compiler_common, root, env, text)
    if not allocator:
        audit_candidate_directives(compiler_common, root, env, prelude, trusted=True)   # nothing there may call itself another file or a system header
    for name, configuration in configurations.items():
        compiler_flags = [*compiler_common, *configuration]
        refuse_pragma_operators(compiler_flags, root, env, prefix, trusted=not allocator)
        output, deps = root / f"{name}.i", root / f"{name}.d"
        try:
            done = subprocess.run([*common, *configuration, "-MF", deps.name, "-o", output.name, "unit.c"], cwd=root,
                                  env=env, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"{name} preprocessing timed out") from error
        if done.returncode:
            raise ValueError(f"{name} preprocessing failed: {done.stderr[:800]}")
        alone = subprocess.run([*common, *configuration, "-MF", deps.name, "-o", output.name, "unit.c"], cwd=apart,
                               env=env, capture_output=True, text=True, timeout=30)
        if alone.returncode:
            raise ValueError(f"{name} harness preprocessing failed: {alone.stderr[:800]}")
        result[name] = harness_apart(output.read_text(), (apart / output.name).read_text())
        output.write_text(result[name])
        result["dependencies"][name] = dependency_paths(deps.read_text(), root)
        validate_preprocessor_output(result[name], result["dependencies"][name], root)
        result["candidate_tokens"][name] = candidate_tokens(result[name])
        result["candidate_effect"][name] = candidate_effect(result[name])
        policy_output, policy_deps = root / f"policy-{name}.i", root / f"policy-{name}.d"
        try:
            policy = subprocess.run([*common, *configuration, "-MF", policy_deps.name, "-o", policy_output.name, "policy.c"],
                                    cwd=root, env=env, capture_output=True, text=True, timeout=30)
        except subprocess.TimeoutExpired as error:
            raise ValueError(f"{name} preprocessing policy timed out") from error
        if policy.returncode:
            poisoned = re.search(r'attempt to use poisoned [‘\'"]([^’\'"]+)', policy.stderr)
            if poisoned:
                raise ValueError(f"candidate uses a reserved checker identifier: {poisoned.group(1)}")
            raise ValueError(f"{name} preprocessing policy failed: {policy.stderr[:800]}")
        policy_dependencies = dependency_paths(policy_deps.read_text(), root)
        validate_preprocessor_output(policy_output.read_text(), policy_dependencies, root)
        trusted_poison = gcc_poisoned_identifiers(root / "pragma-trusted.c", f"{name}-trusted",
                                                  compiler_flags, root, env)
        candidate_poison = gcc_poisoned_identifiers(root / "pragma-candidate.c", f"{name}-candidate",
                                                    compiler_flags, root, env)
        if candidate_poison - trusted_poison:
            raise ValueError("candidate preprocessing control is unsupported: pragma")
    if result["candidate_tokens"]["checker"] != result["candidate_tokens"]["native"]:
        raise ValueError("candidate behaves differently under checker and native preprocessing configurations")
    if result["candidate_effect"]["checker"] != result["candidate_effect"]["native"]:
        raise ValueError("candidate changes the harness differently under checker and native preprocessing configurations")
    trusted_text = subprocess.run([*compiler_common, *configurations["native"], "-E", "pragma-trusted.c"], cwd=root, env=env,
                                  capture_output=True, text=True, timeout=30).stdout
    trusted = {text for kind, text, _ in marked_lexemes(trusted_text, lambda name: name != "pragma-trusted.c") if kind == "name"}
    judged = judged_text(result["native"])
    check_candidate_tokens(marked_lexemes(judged, lambda name: name == "candidate.c"), trusted, names)
    refuse_extensions(judged, compiler_common, root, env, names is not None)
    settled = settled_enums(result["checker"], machine, root, compiler_identity)
    if settled != result["checker"]:
        result.update(checker=settled, unsettled=result["checker"], enums=True)
    return result


def frozen_definitions(text: str, prelude: str, machine: str, root: Path, harness: str,
                       compiler_identity: dict | None = None) -> tuple[str, str]:
    """Compatibility entry point that returns GCC's checker and native whole-unit outputs."""
    compiler_identity = compiler_identity or local_compiler_identity("gcc", root)
    probe = "void dawnr_probe(void) {\n" + harness + "}\n"
    result = preprocess_pair(text, prelude, machine, root, probe, compiler_identity)
    return result["checker"], result["native"]


def build_unit(case: dict, variant: str, root: Path, checked: Path | None = None) -> tuple[str, dict, dict]:
    label = "original" if variant == "original" or "fixed" not in case["sources"] else "fixed"
    name = case["sources"][label]["file"]
    if not name or Path(name).name != name or name in (".", ".."):
        raise ValueError("source files live beside case.json")
    inputs = {"case/source": root / name, "case/case.json": root / "case.json"}
    inputs.update({f"case/{entry['file']}": root / entry["file"] for entry in case.get("linked", [])})
    if checked is not None:
        inputs.update({f"checked/{key}": checked / key for key in ("receipt.json", "candidate.json")})
    value, record = native_run.adapter("prepare", {"case": case, "variant": variant, "checked": checked is not None},
                                       inputs, machine=case["machine"], return_record=True)
    value[2].setdefault("jobs", {})["prepare"] = record
    return tuple(value)


def prepared_unit(case: dict, variant: str, root: Path, checked: Path | None) -> tuple[str, dict, dict]:
    """Build the checker and native units while the pinned source and compiler share a confined job."""
    if variant not in VARIANTS:
        raise ValueError("unsupported variant")
    label = "original" if variant == "original" or "fixed" not in case["sources"] else "fixed"
    texts, source = definitions(case, label, root, staged=True)
    candidate = "".join(texts)
    prelude, inputs = case.get("prelude", ""), scalars(case)
    parameters = ", ".join(f"{item['type']} dawnr_input_{item['name']}" for item in inputs) or "void"
    drawn = "".join(f"    {item['type']} {item['name']} = dawnr_input_{item['name']};\n" for item in inputs)
    contradiction = "    __CPROVER_assume(0 != 0);\n" if variant == "vacuous" else ""
    generated, generated_assumptions = setup(case)
    preprocessor = local_compiler_identity("gcc", root)
    harness_source = (f"void harness({parameters}) {{\n"
                      + f"    __CPROVER_assert({MACHINES[case['machine']][1]}, \"native.machine\");\n"
                      + drawn + contradiction + generated + case["harness"] + END + "}\n")
    stopped = tuple(name for name in STOP_BUILTINS if name not in case.get("allowed_stops", []))
    if checked is None:
        macros = "".join(text for text, item in zip(texts, source["definitions"]) if item["kind"] == "macro")
        prepared = preprocess_pair(candidate, prelude, case["machine"], root, harness_source, preprocessor, stopped, macros,
                                   {item["name"] for item in source["definitions"]})
        if "linked" in case:
            prepared["linked"] = [prepared_linked(entry, (root / entry["file"]).read_bytes(), case["machine"], root / f"linked-{index}", preprocessor, stopped)
                                  for index, entry in enumerate(case["linked"])]
            files = [prepared, *prepared["linked"]]
            if any("unsettled" in file for file in files):
                # One program: CBMC refuses an object that is an enum in one file and an unsigned integer in another.
                for file in files:
                    file.update(checker=settled_enums(file.pop("unsettled", file["checker"]), case["machine"], root, preprocessor, every=True))
                prepared["enums"] = True
            try:
                names = compiled_names(prepared["native"], "whole", case["machine"], root, preprocessor)
            except ValueError as error:
                raise ValueError(f"the unit: {error}") from error
            refuse_shared_definitions([{"path": "the unit", "written": defined_functions(unit_words(prepared["native"]), external=True), **names},
                                       *({"path": f"linked file {entry['path']}", **entry.pop("names")} for entry in prepared["linked"])])
        if prepared.get("enums") and "--enum-range-check" in case.get("checks", []):
            raise ValueError("--enum-range-check needs the enum types that were written as unsigned integers for CBMC")
    else:
        receipt = json.loads((checked / "receipt.json").read_bytes())
        material = (checked / "candidate.json").read_bytes()
        if (receipt.get("format") != FORMAT or receipt.get("case_sha256") != native.digest((root / "case.json").read_bytes())
                or receipt["scope"]["variant"] != variant or receipt.get("candidate_file_sha256") != native.digest(material)):
            raise ValueError("the saved candidate does not match this case, variant and receipt")
        prepared = json.loads(material)
    if prepared.get("enums"):
        source["transformations"].append("write the enum types whose sign shows as the unsigned integers GCC makes them, for CBMC only")
    unit = prepared["checker"]
    parts = {"prelude": prelude, "definitions": candidate, "harness": case["harness"], "setup": generated,
             "preprocessor": preprocessor, "checker_unit": unit, "native_unit": prepared["native"],
             "candidate_tokens": prepared["candidate_tokens"], "candidate_effect": prepared["candidate_effect"],
             "dependencies": prepared["dependencies"],
             "input_parameters": parameters, "inputs": inputs,
             "stop_builtins": list(stopped), **({"linked": prepared["linked"]} if "linked" in case else {})}
    scope = {"case": case["id"], "variant": variant, "source": source, "unit_sha256": native.digest(unit),
             "checker_preprocessed_sha256": native.digest(unit),
             "native_preprocessed_sha256": native.digest(prepared["native"]),
             "candidate_sha256": native.digest(candidate), "candidate_tokens_sha256": native.digest(prepared["candidate_tokens"]["checker"]),
             "candidate_effect_sha256": native.digest(prepared["candidate_effect"]["checker"]),
             "prelude_sha256": native.digest(prelude), "harness_sha256": native.digest(case["harness"]),
             "entry": "harness", "machine_model": f"CBMC {case['machine']} little-endian; 8-bit byte",
             "inputs": case.get("input_domain", "every value of the declared inputs that satisfies the harness assumptions"),
             "allowed_stops": case.get("allowed_stops", []),
             "input_types": case["inputs"], "expected_assertions": ["native.machine", *case["assertions"]],
             "expected_loops": case["loops"], "expected_assumptions": case["assumptions"] + generated_assumptions + 1 + (variant == "vacuous"),
             "limitations": case.get("limitations", "extracted definitions and stated harness only; no callers, concurrency, hardware or timing")}
    if "linked" in case:
        scope["linked_preprocessed"] = [{"file": entry["file"], "checker_sha256": native.digest(entry["checker"]), "native_sha256": native.digest(entry["native"])}
                                        for entry in prepared["linked"]]
    if checked is not None and any(scope.get(key) != receipt["scope"].get(key) for key in ("unit_sha256", "linked_preprocessed")):
        raise ValueError("the saved candidate does not reconstruct the checked unit")
    import native_sample
    parts.update(stops=stops_unit(case.get("allowed_stops", []), unit),
                 sample=native_sample.sample_unit(case, parts), replay=replay_unit(case, parts))
    return unit, scope, parts


def witnesses(result: dict, inputs: list[dict]) -> list[dict]:
    """Distinct input bit patterns of the failing traces, as the model assigned them last."""
    found, seen = [], set()
    for prop in result.get("properties", []):
        if prop.get("status") != "FAILURE" or native.bound_property(prop) or native.body_missing(prop):
            continue
        bits = {}
        for step in prop.get("trace", []):
            value = step.get("value", {})
            if (step.get("stepType") == "assignment" and step.get("assignmentType") == "variable"
                    and step.get("sourceLocation", {}).get("function") == "harness"
                    and re.fullmatch(r"[01]{1,64}", str(value.get("binary", "")))):
                bits[step.get("lhs")] = value["binary"]
        if all(item["name"] in bits for item in inputs):
            values = {item["name"]: {"width": len(bits[item["name"]]), "hex": format(int(bits[item["name"]], 2), "x")} for item in inputs}
            key = json.dumps(values, sort_keys=True)
            if key not in seen:
                seen.add(key)
                found.append({"property": prop["property"], "inputs": values})
    return found


def array_views(case: dict, witness: dict) -> dict:
    """The array and string inputs of a witness, as a reader wants them: only the elements in range."""
    views = {}
    for item in case["inputs"]:
        if shape_of(item) is not None:
            length = int(witness["inputs"][item["name"] + "_len"]["hex"], 16)
            views[item["name"]] = {"length": length, "elements": [witness["inputs"][f"{item['name']}_e{index}"]["hex"] for index in range(min(length, shape_of(item)["max"]))]}
    return views


# ASan gives malloc(0) one readable byte, so a read from an empty input would pass natively where the model fails it. Poisoning that
# byte makes an empty input empty. In the harness's own text only: the code under check keeps the real malloc.
# github.com/google/sanitizers/wiki/AddressSanitizerManualPoisoning
NATIVE_TYPES = "typedef __typeof__(sizeof 0) dawnr_size_t;\n"
EXACT_MALLOC = '''extern void *malloc(dawnr_size_t);
extern void __asan_poison_memory_region(void const volatile *, dawnr_size_t);
void *dawnr_allocate(dawnr_size_t size) {
    void *block = (malloc)(size);
    if (block != 0 && size == 0) __asan_poison_memory_region(block, 1);
    return block;
}
'''


# The program shares stdout with the candidate. A marker chosen for each run goes on every line the wrapper prints. It
# arrives as an argument, which is then blanked so that reading the command line does not show it.
MARKER = """static char dawnr_mark[65];
static void dawnr_take_mark(char *text) { for (int i = 0; i < 64 && text[i]; ++i) { dawnr_mark[i] = text[i]; text[i] = 0; } }
"""


def new_marker() -> str:
    return secrets.token_hex(16)


def marked_lines(stdout: str, marker: str) -> list[str]:
    """What the wrapper itself printed: the text after each copy of this run's marker."""
    return re.findall(re.escape(marker) + r" ([^\n]*)\n", stdout)


def native_stop_wrappers(parts: dict) -> str:
    """Native implementations of the checker stop stand-ins used in the common preprocessed unit."""
    return "".join(f"void dawnr_stop{name}(void) {{ {name}(); }}\n" for name in parts.get("stop_builtins", []))


def replay_unit(case: dict, parts: dict) -> str:
    """Trusted replay runtime linked with the exact native preprocessor output."""
    inputs, drawn = scalars(case), ""
    for index, item in enumerate(inputs, 1):
        drawn += (f"    {item['type']} {item['name']};\n    if (!dawnr_input(argv[{index + 1}], argv[{index + 1 + len(inputs)}], "
                  f"&{item['name']}, sizeof {item['name']})) return 2;\n")
    arguments = ", ".join(item["name"] for item in inputs)
    leaks = "" if "--memory-leak-check" in case.get("checks", []) else 'const char *__asan_default_options(void) { return "detect_leaks=0"; }\n'
    return (leaks + NATIVE_TYPES + '''extern int dprintf(int, const char *, ...);
extern _Noreturn void exit(int);
extern unsigned long strtoul(const char *, char **, int);
extern unsigned long long strtoull(const char *, char **, int);
extern void *memcpy(void *, const void *, dawnr_size_t);
extern void harness(''' + parts["input_parameters"] + ''');
''' + EXACT_MALLOC + native_stop_wrappers(parts) + MARKER + '''static int dawnr_failed;
void __CPROVER_assume(_Bool condition) { if (!condition) { dprintf(1, "\\n%s native-replay: assumption rejected\\n", dawnr_mark); exit(3); } }
void __CPROVER_assert(_Bool condition, const char *name) { if (!condition) { dprintf(1, "\\n%s native-replay: assertion failed: %s\\n", dawnr_mark, name); dawnr_failed = 1; } }
''' + (NO_BODY_HOOK if "linked" in case else "") + '''static int dawnr_input(const char *width, const char *hex, void *target, dawnr_size_t size) {
    unsigned long long bits = strtoull(hex, 0, 16);
    if (strtoul(width, 0, 10) != size * 8 || size > sizeof bits) return 0;
    memcpy(target, &bits, size); /* little-endian host, as in the model */
    return 1;
}
int main(int argc, char **argv) {
    if (argc != ''' + str(2 + 2 * len(inputs)) + ''') return 2;
    dawnr_take_mark(argv[1]);
''' + drawn + '''    dprintf(1, "\\n%s native-replay: started\\n", dawnr_mark);
    harness(''' + arguments + ''');
    dprintf(1, "\\n%s native-replay: %s\\n", dawnr_mark, dawnr_failed ? "failed" : "passed");
    return dawnr_failed;
}
''')


def replay(case: dict, parts: dict, found: list[dict], out: Path, compiler: str, timeout: float) -> dict:
    unit = parts["replay"]
    (out / "replay.c").write_text(unit)
    (out / "native.i").write_text(parts["native_unit"])
    identity = native.compiler_identity(compiler, out, timeout)
    options = native_run.compiler_options(case["machine"], identity["target"])
    (out / "replay.i").write_text(parts["native_unit"] + unit)
    report = {"source_sha256": native.digest(unit), "native_preprocessed_sha256": native.digest(parts["native_unit"]),
              "compiler": identity, "witnesses": [],
              "jobs": {"prepare": parts.get("jobs", {}).get("prepare")}}
    flags = [*options, "-std=gnu11", "-O0", "-fsanitize=undefined", "-fsanitize=address", "-fno-sanitize-recover=all"]
    build, arguments, linking = compile_native(parts, compiler, flags, "replay", out, timeout)
    report.update(linking)
    for stream in ("stdout", "stderr"):
        (out / ("replay-compile." + stream)).write_text(build[stream])
    report["compile"] = native.process_record(build, arguments)
    report["jobs"]["compile"] = native.process_record(build, arguments)
    if build["state"] != "finished" or build["exit"] != 0:
        return report
    inputs = scalars(case)
    for index, witness in enumerate(found):
        marker = new_marker()
        args = [marker, *(str(witness["inputs"][item["name"]]["width"]) for item in inputs)]
        args += [witness["inputs"][item["name"]]["hex"] for item in inputs]
        run = native_run.run(out / "replay", args, timeout, machine=case["machine"], compiler=compiler)
        for stream in ("stdout", "stderr"):
            (out / (f"replay-{index}." + stream)).write_text(run[stream])
        status = "unconfirmed"
        if run["state"] != "finished":
            status = run["state"]
            failed, sanitizer = [], None
            detail = {"assertions": [], "sanitizer": None, "access": None, "reason": run["stderr"][:600] or status}
        else:
            said = marked_lines(run["stdout"], marker)
            prefix = "native-replay: assertion failed: "
            failed = [line[len(prefix):] for line in said if line.startswith(prefix)]
            sanitizer = re.search(r"(?m)^.*(runtime error: .*|ERROR: (?:AddressSanitizer|LeakSanitizer): \S+).*$", run["stderr"])
            detail = {"assertions": failed, "sanitizer": sanitizer.group(0).strip() if sanitizer else None,
                      "access": native.memory_access(run["stderr"])}
        if run["state"] != "finished":
            pass
        elif sanitizer:
            status = "undefined_behavior" if "runtime error" in sanitizer.group(1) else "memory_error"
        elif failed or "native-replay: failed" in said:
            status = "assertion_failed"
        elif "LeakSanitizer has encountered a fatal error." in run["stderr"]:
            status = "sandbox_error"
            detail["reason"] = "LeakSanitizer could not inspect the process inside the sandbox"
        elif run["exit"] == NO_BODY_EXIT and said and said[-1].startswith(NO_BODY_LINE):
            status = "no_body"  # a function no linked file defines: neither confirmed nor a finding
            detail["no_body"] = said[-1][len(NO_BODY_LINE):]
        elif "native-replay: assumption rejected" in said:
            status = "assumption_rejected"
        elif run["exit"] == 0 and said[-1:] == ["native-replay: passed"]:
            status = "not_reproduced"
        elif "native-replay: started" in said:
            status = "stopped_early"  # it ran, and ended before its last line: exit, abort, a trap
            detail["exit"] = run["exit"]
        views = array_views(case, witness)
        report["witnesses"].append({**witness, **({"arrays": views} if views else {}), "status": status, "detail": detail, "process": native.process_record(run, args)})
    return report


def tool_identity(cbmc: str, out: Path, timeout: float) -> tuple[str | None, dict, str | None, str | None]:
    """The checker's path and identity, or the verdict and reason that stop the run."""
    if native_run.resolve_program(cbmc) is None:
        return None, {}, "absent", "CBMC executable unavailable"
    tool, version = native.confined_identity(cbmc, out, timeout)
    tool["name"] = "CBMC"
    executable = cbmc
    if version["state"] != "finished":
        return executable, tool, version["state"], "tool version query did not finish"
    if version["exit"] != 0 or version["stdout"].strip() != "6.11.0 (cbmc-6.11.0)":
        return executable, tool, "unsupported", "this parser is pinned to CBMC 6.11.0"
    return executable, tool, None, None


def render_bounds(bounds: dict) -> str:
    return ",".join(f"{key}:{bounds[key]}" for key in sorted(bounds))


def model_options(case: dict, unwind: int, bounds: dict) -> list[str]:
    """The model every CBMC command of a case is built on, so that the gate's stages, its certificate, the bounds search
    and the fixture check all check the same program: entry, machine, self-loops, bounds and object bits."""
    return ["--function", "harness", MACHINES[case["machine"]][0], "--little-endian", *native.KEEP_SELF_LOOPS, "--unwind", str(unwind),
            *(["--object-bits", str(case["object_bits"])] if "object_bits" in case else []),
            *(["--unwindset", render_bounds(bounds)] if bounds else [])]


def file_digest(path: Path) -> str:
    """SHA-256 of a file that may be too large to hold in memory, such as a proof."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def check_proof(checker: str, formula: str, proof: str, cwd: Path, timeout: float, memory_limit_mb: int | None = None) -> dict:
    """Whether the proof checker accepts: its exact line and exit 0, and nothing else. On failure lrat-check prints
    `c NOT VERIFIED`, so a search for the word would accept a failure, and some of its error paths exit 0, so the
    exit status alone is not enough. A crash on a malformed proof is a refusal."""
    run = native_run.tool([checker, formula, proof], cwd, timeout, memory_limit_mb)
    accepted = run["state"] == "finished" and run["exit"] == 0 and re.search(r"(?m)^c VERIFIED$", run["stdout"]) is not None
    return {"accepted": accepted, "state": run["state"], "exit": run["exit"], "seconds": run["seconds"], "stdout": run["stdout"], "stderr": run["stderr"]}


def certify(executable: str, args: list[str], out: Path, cadical: str, checker: str, timeout: float, memory_limit_mb: int, keep_proof: bool = False) -> dict:
    """Check a `complete` verdict without trusting a SAT solver: export the formula, have a solver write an LRAT proof
    that it has no solution, and have a separate program check that proof.

    The solver answers 20 for no solution and 10 for a solution. A solution means CBMC said every property holds and
    the same formula says one does not, which is `refuted`. `verified` is the checked proof, and `no_formula` means CBMC
    decided every property itself, so no solver is involved. This does not check CBMC's translation of C to the formula,
    and it does not touch the coverage stage. Tools: github.com/arminbiere/cadical, github.com/marijnheule/drat-trim.
    """
    report = {"status": "absent", "formula": "formula.cnf", "proof": "proof.lrat"}
    if native_run.resolve_program(cadical) is None or native_run.resolve_program(checker) is None:
        return {**report, "reason": "the proof-producing solver or the proof checker is unavailable"}
    solver, proof_checker = cadical, checker
    solver_identity, version = native.confined_identity(solver, out, timeout)
    solver_identity["name"] = "CaDiCaL"
    checker_identity, _ = native.confined_identity(proof_checker, out, timeout)
    checker_identity["name"] = "lrat-check"
    checker_identity.setdefault("version", "unavailable")
    report["tools"] = {"solver": solver_identity, "checker": checker_identity}
    formula, proof = out / "formula.cnf", out / "proof.lrat"
    export_args = [*args, "--dimacs", "--outfile", formula.name]
    export = native_run.tool([executable, *export_args], out, timeout, memory_limit_mb, output_names=(formula.name,))
    report["export"] = native.process_record(export, export_args)
    if export["state"] != "finished" or export["exit"] != 0 or not formula.exists():
        return {**report, "status": export["state"] if export["state"] != "finished" else "export_failed"}
    with formula.open() as stream:
        header = next((line for line in stream if line.startswith("p cnf ")), "").split()
    report.update(formula_sha256=file_digest(formula), formula_bytes=formula.stat().st_size,
                  variables=int(header[2]) if len(header) == 4 else None, clauses=int(header[3]) if len(header) == 4 else None)
    # When CBMC's own simplification decides every property it writes `p cnf 0 0`. That formula has a solution, and it
    # means nothing: no solver was asked anything, so there is no answer to trust and no proof to check.
    if (report["variables"], report["clauses"]) == (0, 0):
        report["seconds"] = export["seconds"]
        return {**report, "status": "no_formula"}
    arguments = ["--lrat", "--no-binary", "-q", formula.name, proof.name]
    solved = native_run.tool([solver, *arguments], out, timeout, memory_limit_mb, output_names=(proof.name,))
    report["solve"] = native.process_record(solved, arguments)
    if solved["state"] != "finished":
        return {**report, "status": solved["state"]}
    if solved["exit"] == 10:
        return {**report, "status": "refuted"}
    if solved["exit"] != 20 or not proof.exists():
        return {**report, "status": "solver_failed"}
    report.update(proof_sha256=file_digest(proof), proof_bytes=proof.stat().st_size)
    result = check_proof(proof_checker, formula.name, proof.name, out, timeout, memory_limit_mb)
    report["check"] = {key: result[key] for key in ("state", "exit", "seconds")} | {"stdout_sha256": native.digest(result["stdout"])}
    report["seconds"] = round(export["seconds"] + solved["seconds"] + result["seconds"], 2)
    report["status"] = "verified" if result["accepted"] else "timeout" if result["state"] == "timeout" else "not_verified"
    # A proof can run to gigabytes. Its hash stays in the receipt, and a failure keeps the files to read.
    if report["status"] == "verified" and not keep_proof:
        formula.unlink()
        proof.unlink()
    return report


def check(root: Path, variant: str, out: Path, cbmc: str = "cbmc", unwind: int | None = None, timeout: float = 120,
          compiler: str = "gcc", memory_limit_mb: int = DEFAULT_MEMORY_MB, solver: str = DEFAULT_SOLVER,
          certify_with: tuple[str, str] | None = None, keep_proof: bool = False) -> dict:
    """One variant through the gate. With certify_with (a solver and a proof checker), `complete` also needs a checked proof."""
    case = load(root)
    # An explicit bound is a control, so it applies to every loop and the case's per-loop bounds stay out of it.
    bounds = case.get("unwindset", {}) if unwind is None else {}
    unwind = case.get("unwind", 4) if unwind is None else unwind
    if unwind < 1 or not 0 < timeout <= 3600 or memory_limit_mb < 1:
        raise ValueError("positive unwind and memory limit, and timeout <= 3600, required")
    if solver not in SOLVERS:
        raise ValueError(f"solver must be one of {', '.join(SOLVERS)}")
    reason = native_run.unavailable(compiler, case["machine"])
    if reason:
        raise ValueError(reason)
    unit, scope, parts = build_unit(case, variant, root)
    out.mkdir(parents=True, exist_ok=False)
    (out / "unit.i").write_text(unit)
    (out / "unit.c").write_text(unit)
    receipt = {"format": FORMAT, "scope": scope, "unwind": unwind, "stages": {}, "memory_limit_mb": memory_limit_mb, "solver": solver,
               "memory_limit_enforced": native.MEMORY_LIMIT_ENFORCED, **({"unwindset": bounds} if bounds else {}),
               "adapter_sha256": native.digest(Path(__file__).read_bytes()),
               "gate_sha256": native.digest(Path(native.__file__).read_bytes()),
               "case_sha256": native.digest((root / "case.json").read_bytes()),
               "preprocessor": parts["preprocessor"], "jobs": {"prepare": parts["jobs"]["prepare"]},
               "preprocessing": {"checker_sha256": scope["checker_preprocessed_sha256"],
                                  "native_sha256": scope["native_preprocessed_sha256"],
                                  "candidate_tokens_sha256": scope["candidate_tokens_sha256"],
                                  "candidate_effect_sha256": scope["candidate_effect_sha256"],
                                  "dependencies": parts["dependencies"]}}
    material = json.dumps({"checker": parts["checker_unit"], "native": parts["native_unit"],
                           "candidate_tokens": parts["candidate_tokens"], "candidate_effect": parts["candidate_effect"],
                           "dependencies": parts["dependencies"], **({"linked": parts["linked"]} if "linked" in parts else {})},
                          sort_keys=True).encode()
    (out / "candidate.json").write_bytes(material)
    receipt["candidate_file_sha256"] = native.digest(material)
    executable, tool, verdict, reason = tool_identity(cbmc, out, timeout)
    if tool:
        receipt["tool"] = tool
    if verdict is not None:
        receipt.update(verdict=verdict, reason=reason)
    else:
        checks = [*CHECKS, *case.get("checks", [])]
        stops, defines = parts["stops"]
        (out / STOP_FILE).write_text(stops)
        receipt["stops_sha256"] = native.digest(stops)
        project, project_identities = link_project(parts, out)
        if "linked" in case:
            receipt["linked"] = project_identities
        linked, identities = link_models(case, out)
        if identities:
            receipt["models"] = identities
        linked = [*project, *linked]
        model = model_options(case, unwind, bounds)
        common = [*model[:5], "--sat-solver", solver, *model[5:], "--json-ui"]
        # Coverage reads the unit without the stops: its goals have to be the harness's own and the end marker reachable.
        with_stops = ["unit.i", *linked, STOP_FILE, *defines, *common]
        configurations = {"inventory": [*with_stops, *checks, "--unwinding-assertions", "--show-properties"],
                          "coverage": ["unit.i", *linked, *common, "--cover", "assume"],
                          "checking": [*with_stops, *checks, "--unwinding-assertions", "--trace"]}
        runs = {}
        for name, args in configurations.items():
            runs[name] = native_run.tool([executable, *args], out, timeout, memory_limit_mb)
            for stream in ("stdout", "stderr"):
                (out / (name + "." + stream)).write_text(runs[name][stream])
            receipt["stages"][name] = native.process_record(runs[name], args)
            native.compact_document(runs[name], {"inventory": "properties", "coverage": "goals", "checking": "result"}[name])
        receipt.update(native.interpret(runs["inventory"], runs["coverage"], runs["checking"], scope))
        if receipt["verdict"] == "counterexample":
            receipt["native_replay"] = replay(case, parts, witnesses(receipt, scalars(case)), out, compiler, timeout)
        if certify_with and receipt["verdict"] == "complete":
            formula_args = ["unit.i", *linked, STOP_FILE, *defines, *model, *checks, "--unwinding-assertions"]
            receipt["certificate"] = certify(executable, formula_args, out, *certify_with, timeout, memory_limit_mb, keep_proof)
            if receipt["certificate"]["status"] not in ("verified", "no_formula"):
                # The checking stage's own word stays in the properties; the verdict says it could not be checked.
                receipt.update(verdict="uncertified", reason=f"the proof of the checking stage's result: {receipt['certificate']['status']}")
    (out / "receipt.json").write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    return receipt


def confirmed(receipt: dict) -> int:
    return sum(witness["status"] in ("assertion_failed", "undefined_behavior", "memory_error", "stopped_early")
               for witness in receipt.get("native_replay", {}).get("witnesses", []))


def suite(root: Path, out: Path, cbmc: str = "cbmc", timeout: float = 120, compiler: str = "gcc", memory_limit_mb: int = DEFAULT_MEMORY_MB,
          solver: str = DEFAULT_SOLVER, certify_with: tuple[str, str] | None = None) -> dict:
    """The controls every case must pass: the original fails with a replayed witness, the
    fix completes, contradictory assumptions are vacuous, and a short unwind is not complete.
    A short unwind is incomplete when some execution stays within the bound and vacuous
    when none does, because the end of the harness is then out of reach."""
    case = load(root)
    if "fixed" not in case["sources"]:
        raise ValueError("the suite needs a fixed source")
    planned = [("original", None, "counterexample"), ("fixed", None, "complete"), ("vacuous", None, "vacuous")]
    if case["loops"]:
        planned.append(("fixed", case.get("under_unwind", 1), "incomplete or vacuous"))
    out.mkdir(parents=True, exist_ok=False)
    rows = []
    for variant, unwind, expected in planned:
        receipt = check(root, variant, out / (variant if unwind is None else f"{variant}-unwind-{unwind}"), cbmc, unwind, timeout, compiler, memory_limit_mb, solver, certify_with)
        stage_resources = [stage["resources"] for stage in receipt["stages"].values() if stage.get("resources")]
        resources = {"gate_wall_seconds": round(sum(stage["seconds"] for stage in receipt["stages"].values()), 2),
                     "payload_wall_seconds": round(sum(item["payload_wall_seconds"] for item in stage_resources), 2),
                     "service_cgroup_cpu_seconds": round(sum(item["service_cgroup_cpu_seconds"] for item in stage_resources), 2),
                     "peak_service_cgroup_memory_mb": round(max((item["peak_service_cgroup_memory_bytes"] for item in stage_resources), default=0) / (1 << 20), 2)}
        row = {"variant": variant, "unwind": receipt["unwind"], "expected": expected, "verdict": receipt["verdict"],
               "reason": receipt["reason"], "unit_sha256": receipt["scope"]["unit_sha256"],
               "native_preprocessed_sha256": receipt["scope"]["native_preprocessed_sha256"],
               "properties": len(own_properties(receipt.get("properties", []))), "confirmed_witnesses": confirmed(receipt),
               "resources": resources}
        if "certificate" in receipt:
            certificate = receipt["certificate"]
            row["certificate"] = {key: certificate.get(key) for key in ("status", "formula_bytes", "proof_bytes", "variables", "clauses", "formula_sha256", "proof_sha256")}
            row["certificate"]["gate_wall_seconds"] = certificate.get("seconds")
            row["certificate"]["solve_gate_wall_seconds"] = certificate.get("solve", {}).get("seconds")
            row["certificate"]["check_gate_wall_seconds"] = certificate.get("check", {}).get("seconds")
            row["certificate"]["checking_stage_gate_wall_seconds"] = receipt["stages"].get("checking", {}).get("seconds")
        row["ok"] = row["verdict"] in expected.split(" or ") and (variant != "original" or row["confirmed_witnesses"] > 0)
        rows.append(row)
    summary = {"format": FORMAT + "-suite", "case": case["id"], "rows": rows, "ok": all(row["ok"] for row in rows),
               "memory_limit_mb": memory_limit_mb, "solver": solver,
               "resources": {"gate_wall_seconds": round(sum(row["resources"]["gate_wall_seconds"] for row in rows), 2),
                             "payload_wall_seconds": round(sum(row["resources"]["payload_wall_seconds"] for row in rows), 2),
                             "service_cgroup_cpu_seconds": round(sum(row["resources"]["service_cgroup_cpu_seconds"] for row in rows), 2),
                             "peak_service_cgroup_memory_mb": max((row["resources"]["peak_service_cgroup_memory_mb"] for row in rows), default=0)}}
    (out / "suite.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    return summary


def loop_key(prop: str) -> str:
    """The --unwindset name of an unwinding property: f.unwind.2 is f.2 and f.recursion is f."""
    return prop[:-len(".recursion")] if prop.endswith(".recursion") else prop.replace(".unwind.", ".")


def find_bounds(root: Path, out: Path, cbmc: str = "cbmc", timeout: float = 120, memory_limit_mb: int = DEFAULT_MEMORY_MB,
                ceiling: int = 64, variant: str | None = None, solver: str = DEFAULT_SOLVER) -> dict:
    """The smallest per-loop bounds under which no unwinding property fails.

    One global --unwind multiplies the model by the longest loop. This starts every loop at 2,
    raises only the loops whose own property fails, then narrows each raised bound. It never
    weakens a result: the bounds are only a proposal, and the gate still has to pass with them.

    INVENTED: the search itself. The CBMC manual, the CBMC training FAQ and the Kani notes set
    these bounds by hand. The solver runs each time from nothing, so this costs one model
    check per attempt; a found bound depends on the other loops' bounds in the same way a
    hand-chosen one does.
    """
    case = load(root)
    variant = variant or ("fixed" if "fixed" in case["sources"] else "original")
    unit, scope, parts = build_unit(case, variant, root)
    if ceiling < 2 or memory_limit_mb < 1 or not 0 < timeout <= 3600 or solver not in SOLVERS:
        raise ValueError("a ceiling of at least 2, a positive memory limit, timeout <= 3600 and a known solver are required")
    out.mkdir(parents=True, exist_ok=False)
    (out / "unit.i").write_text(unit)
    (out / "unit.c").write_text(unit)
    stops, defines = parts["stops"]
    (out / STOP_FILE).write_text(stops)
    linked = [*link_project(parts, out)[0], *link_models(case, out)[0]]
    summary = {"format": FORMAT + "-bounds", "case": case["id"], "variant": variant, "unit_sha256": scope["unit_sha256"], "ceiling": ceiling,
               "memory_limit_mb": memory_limit_mb, "solver": solver, "found": False, "attempts": []}
    executable, tool, verdict, reason = tool_identity(cbmc, out, timeout)
    if tool:
        summary["tool"] = tool
    if verdict is not None:
        summary.update(reason=f"{verdict}: {reason}")
        return summary
    model = model_options(case, 2, {})
    base = ["unit.i", *linked, STOP_FILE, *defines, *model[:5], "--sat-solver", solver, *model[5:],
            "--json-ui", "--verbosity", "8", *CHECKS, *case.get("checks", []), "--unwinding-assertions"]

    def attempt(bounds: dict) -> dict:
        args = [*base, *(["--unwindset", render_bounds(bounds)] if bounds else [])]
        run = native_run.tool([executable, *args], out, timeout, memory_limit_mb)
        record = {"unwindset": dict(bounds), "arguments": args, "state": run["state"], "exit": run["exit"], "seconds": run["seconds"]}
        summary["attempts"].append(record)
        if len(summary["attempts"]) > MAX_ATTEMPTS:
            record["stop"] = "too many attempts"
        elif native.out_of_memory(run):
            record["stop"] = "out_of_memory"
        elif run["state"] != "finished":
            record["stop"] = run["state"]
        elif run["exit"] not in (0, 10):
            record["stop"] = f"exit {run['exit']}"
        if "stop" in record:
            return record
        try:
            results = native.rows(native.document(run), "result")
        except ValueError as error:
            record["stop"] = str(error)[:300]
            return record
        sizes = re.findall(r"(\d+) variables, (\d+) clauses", run["stdout"])
        record.update(variables=max((int(pair[0]) for pair in sizes), default=None), clauses=max((int(pair[1]) for pair in sizes), default=None),
                      properties=len(results), bound_properties=sum(native.bound_property(row) for row in results),
                      short=sorted(row["property"] for row in results if native.bound_property(row) and row["status"] == "FAILURE"),
                      open=sorted(row["property"] for row in results if native.bound_property(row) and row["status"] not in ("SUCCESS", "FAILURE")),
                      missing_body=sorted(row["property"] for row in results if native.body_missing(row) and row["status"] == "FAILURE"),
                      failed=sorted(row["property"] for row in results if row["status"] == "FAILURE" and not native.bound_property(row) and not native.body_missing(row))[:20])
        return record

    bounds, too_short = {}, {}
    while True:
        record = attempt(bounds)
        if "stop" in record:
            summary.update(reason=f"stopped: {record['stop']}", unwindset=bounds)
            return summary
        if record["missing_body"]:
            summary.update(reason="a callee has no body: " + ", ".join(record["missing_body"])[:300], unwindset=bounds)
            return summary
        if not record["short"]:
            break
        for prop in record["short"]:
            key = loop_key(prop)
            current = bounds.get(key, 2)
            too_short[key] = current
            raised = current + max(1, current // 2)
            if raised > ceiling:
                summary.update(reason=f"{key} needs more than the ceiling of {ceiling}", unwindset=bounds)
                return summary
            bounds[key] = raised
    for key in sorted(bounds):
        low, high = too_short[key], bounds[key]
        while high - low > 1:
            middle = (low + high) // 2
            record = attempt({**bounds, key: middle})
            if "stop" in record:
                break
            if key in {loop_key(prop) for prop in record["short"]} or record["open"]:
                low = middle
            else:
                high = middle
        bounds[key] = high
    final = attempt(bounds)
    if "stop" in final or final.get("short") or final.get("open"):
        reason = final.get("stop") or "the narrowed bounds leave an unwinding property undecided: " + ", ".join(final.get("short", []) + final.get("open", []))[:300]
        summary.update(reason=reason, unwindset=bounds)
        return summary
    summary.update(found=True, reason="no unwinding property fails under these bounds", unwind=2, unwindset=bounds, loops=final["bound_properties"],
                   properties=final["properties"], variables=final["variables"], clauses=final["clauses"], other_failures=final["failed"])
    return summary


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("case", type=Path, help="directory holding case.json and its pinned source files")
    parser.add_argument("--variant", choices=VARIANTS, default=None)
    parser.add_argument("--suite", action="store_true", help="run every control and compare with the expected verdicts")
    parser.add_argument("--find-bounds", action="store_true", help="propose per-loop unwinding bounds for this case")
    parser.add_argument("--max-bound", type=int, default=64, help="largest bound --find-bounds will try for one loop")
    parser.add_argument("--out", type=Path, required=True, help="new artifact directory; existing directories are refused")
    parser.add_argument("--cbmc", default="cbmc")
    parser.add_argument("--compiler", default="gcc")
    parser.add_argument("--unwind", type=int)
    parser.add_argument("--timeout", type=float, default=120)
    parser.add_argument("--memory-limit-mb", type=int, default=DEFAULT_MEMORY_MB, help="address space ceiling for the model checker")
    parser.add_argument("--solver", choices=SOLVERS, default=DEFAULT_SOLVER, help="SAT solver in the pinned CBMC build")
    parser.add_argument("--cadical", help="with --lrat-check: certify a complete verdict with a checked proof (t/build_certify_tools.sh)")
    parser.add_argument("--lrat-check", dest="lrat_check", help="the proof checker for --cadical")
    parser.add_argument("--keep-proof", action="store_true", help="keep the formula and the proof of a verified certificate")
    args = parser.parse_args(argv)
    if bool(args.cadical) != bool(args.lrat_check):
        parser.error("--cadical and --lrat-check go together")
    certify_with = (args.cadical, args.lrat_check) if args.cadical else None
    try:
        if args.find_bounds:
            summary = find_bounds(args.case, args.out, args.cbmc, args.timeout, args.memory_limit_mb, args.max_bound, args.variant, args.solver)
            (args.out / "bounds.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n")
            print(json.dumps({key: value for key, value in summary.items() if key != "attempts"} | {"attempts": len(summary["attempts"])}))
            return 0 if summary["found"] else 1
        if args.suite:
            summary = suite(args.case, args.out, args.cbmc, args.timeout, args.compiler, args.memory_limit_mb, args.solver, certify_with)
            print(json.dumps(summary))
            return 0 if summary["ok"] else 1
        receipt = check(args.case, args.variant or "original", args.out, args.cbmc, args.unwind, args.timeout, args.compiler, args.memory_limit_mb, args.solver,
                        certify_with, args.keep_proof)
    except (OSError, ValueError, KeyError, TypeError) as error:
        print(json.dumps({"verdict": "input_error", "reason": str(error)}))
        return 2
    print(json.dumps({"verdict": receipt["verdict"], "reason": receipt["reason"], "unit_sha256": receipt["scope"]["unit_sha256"],
                      "confirmed_witnesses": confirmed(receipt), **({"certificate": receipt["certificate"]["status"]} if "certificate" in receipt else {})}))
    return 0 if receipt["verdict"] == "complete" else 1 if receipt["verdict"] == "counterexample" else 2


if __name__ == "__main__":
    raise SystemExit(main())
