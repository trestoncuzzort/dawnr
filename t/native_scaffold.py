#!/usr/bin/env python3
"""Draft a native case from a C function's signature, or scan every function in a file.

    python3 t/native_scaffold.py SOURCE.c --function NAME --out CASE_DIR -I include/
    python3 t/native_scaffold.py SOURCE.c --scan --out NEW_DIR -I include/ --cbmc CBMC

The file is preprocessed, with project headers expanded and system headers kept as includes, so the case holds all it needs but the C library's own. A draft
checks safety only, since it knows nothing of what the function is for, and it knows nothing of what callers promise: **a candidate from a scan is not a bug until someone has read it.**
Measured in t/PREDICT-2026-11-05-native-scaffold.md.

Prior art: goto-harness in CBMC builds a harness from a signature, without a native replay. arXiv:2312.17677 accepts a drafted harness once it compiles
natively and reaches its end. github.com/janislley/LSVerifier verifies per function with a line parser, read and not lifted.
The sampler runs a second draft of each function with strings and arrays of up to --sample-length (native_sample.py has the reasons and the sources); the gate keeps the short one.
INVENTED: the mapping from a parameter to an input, the length and pointer-pair heuristics, the doubt on a candidate, and the list of system functions.

With --project-root DIR, a function the target calls that its file declares and does not define is looked for in the project's other
.c files, and the body found is linked as a unit of its own (t/native_case.py, `linked`). CBMC merges the definitions of several .c files
as a linker does (doc/cprover-manual/cbmc-tutorial.md at tag cbmc-6.11.0), and a symbol defined twice is a fatal link error in GNU ld
(sourceware.org/binutils/docs/ld/Options.html), which is how a file that clashes with the unit is found and left out.
INVENTED: the text search that finds a definition before a file is preprocessed, the ranking of two files that define one name, the
depth of 2 and the limit of 6 files, and telling a function from a data symbol by how the program's text uses its name.
Objects. A parameter that is a struct, a union or a pointer to one is built in the harness from inputs of plain scalar types, so that the gate and the
sampler stay as they were: the object is zeroed and each member assigned from fresh inputs.
Sources: the aws-c-common proof harness for `aws_hash_table_put` (verification/cbmc/proofs/aws_hash_table_put/aws_hash_table_put_harness.c at c196c71),
which builds a struct that holds pointers by a helper bounded by a size, makes its callbacks stand-ins and calls the function, and goto-harness in CBMC
(doc/cprover-manual/goto-harness.md), whose `--max-nondet-tree-depth` and `--min-null-tree-depth` bound a tree of pointers: here a struct pointer inside the
object is one more object, and one inside that is NULL. C11 6.7.2.1 paragraph 13 (anonymous members belong to the containing struct), 6.7.9 paragraph 21 (a
member not initialized is zero) and 7.22.3.2 (calloc gives all bits zero) are at port70.net/~nsz/c/c11/n1570.html. INVENTED: the draw budget, the
pairing of a pointer member with a length member before it or after it, the one-element slot for a pointer to a pointer, reading what a `void *` is from the
function body, and the heap object for a pointer parameter (the aws harness has a stack struct; here `free(p)` must be a call that can succeed).
At most 256 input values: 96 left the benchmark at 65.5% drafted, and an input nothing reads costs the solver nothing. A pointer parameter's object is on the heap,
since `free(p)` on a stack object failed the gate every time.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_case as cases
import native_check as native
import native_sample as sampler

CHAR_TYPES = {"char", "signed char", "unsigned char"}
BUILTIN_WORDS = {"char", "short", "int", "long", "signed", "unsigned", "float", "double", "_Bool", "__int128"}
QUALIFIERS = re.compile(r"\b(?:const|volatile|restrict|__restrict|__restrict__|__const|register|__extension__|_Nonnull|_Nullable)\b")
ATTRIBUTE = re.compile(r"\b(?:__attribute__|__asm__|__asm|__declspec)\s*\(")
OLD_STYLE = re.compile(r"[^=;{}()]*?\b([A-Za-z_]\w*)\s*\(\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*\)\s*(?=[A-Za-z_])")
INNER_NAME = re.compile(r"\(\s*\**\s*([A-Za-z_]\w*)\s*[()]")
LEADING_COMMENTS = re.compile(r"/\*.*?\*/|//[^\n]*", re.S)
LENGTH_NAME = re.compile(r"(?:^|_)(?:len|length|size|sz|n|nbytes|bytes|count|cnt|num|cap|capacity|max|limit|bufsize|buflen)(?:$|_)|(?:len|size|count)$", re.I)
# The rest of a length's name once the name of its pointer is taken off: `dst_size` is the size of `dst`, and `buflen` the length of `buf`.
OWNED_LENGTH = re.compile(r"_?(?:len|length|size|sz|n|nbytes|bytes|count|cnt|cap|capacity|max|limit)", re.I)
# The rest of a pointer's name once the name of the pointer before it is taken off: `se` ends `s`, and `buf_end` ends `buf`.
OWNED_END = re.compile(r"_?(?:e|end|endp|lim|limit|stop)", re.I)
END_NAMES = {"end", "endp", "end_ptr", "endptr", "eob", "pe", "limit", "lim", "stop"}
LARGEST_DECLARED_ARRAY = 1024
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# A scan runs each draft natively on arbitrary values, and a function that reaches these is not something to run that way: `kill(-1, 9)`, `close(1)` and `remove("a")` are all arbitrary values.
# The scan skips operating-system calls when drafting. Replay and sampling confine each executable.
SYSTEM_FUNCTIONS = {"system", "popen", "fork", "vfork", "clone", "daemon", "execl", "execlp", "execle", "execv", "execvp", "execve", "execvpe", "posix_spawn", "posix_spawnp", "kill", "killpg", "raise", "tgkill",
                    "open", "openat", "creat", "fopen", "freopen", "tmpfile", "mkstemp", "unlink", "unlinkat", "remove", "rename", "renameat", "rmdir", "mkdir", "mkdirat", "chmod", "fchmod", "chown", "fchown", "lchown",
                    "truncate", "ftruncate", "link", "linkat", "symlink", "symlinkat", "mknod", "mkfifo", "chdir", "fchdir", "chroot", "mount", "umount",
                    "socket", "socketpair", "connect", "bind", "listen", "accept", "accept4", "send", "sendto", "sendmsg", "recv", "recvfrom", "recvmsg", "shutdown", "setsockopt", "getaddrinfo", "gethostbyname",
                    "read", "write", "pread", "pwrite", "readv", "writev", "close", "dup", "dup2", "dup3", "pipe", "pipe2", "ioctl", "fcntl", "poll", "ppoll", "select", "pselect", "epoll_wait", "epoll_create", "epoll_ctl",
                    "sleep", "usleep", "nanosleep", "pause", "alarm", "setitimer", "setuid", "setgid", "seteuid", "setegid", "setsid", "setpgid", "setrlimit", "prctl", "ptrace", "syscall", "reboot",
                    "mmap", "munmap", "mprotect", "dlopen", "dlsym", "signal", "sigaction", "pthread_create", "thrd_create"}
SYSTEM_CALL = re.compile(r"(?<![\w.>])(" + "|".join(sorted(SYSTEM_FUNCTIONS)) + r")\s*\(")
# What each model defines, so that one is only linked when the code calls it and the file does not define it.
MODEL_FUNCTIONS = {"string": {"strnlen", "strspn", "strcspn", "strpbrk", "strstr", "memchr", "memrchr", "strchrnul", "strsep", "strtok_r", "strtok", "strndup"},
                   "stdlib": {"strtol", "strtoul", "strtoll", "strtoull", "atoi", "atol", "atoll"},
                   "ctype": {"__ctype_b_loc", "__ctype_tolower_loc", "__ctype_toupper_loc"}}


def split_items(text: str) -> list[str]:
    """Top-level items: a declaration ends at its semicolon, and a function definition at its closing brace."""
    items, start, index, braces, parens, first_brace = [], 0, 0, 0, 0, -1
    while index < len(text):
        char, two = text[index], text[index:index + 2]
        if two == "//":
            newline = text.find("\n", index)
            index = len(text) if newline < 0 else newline
            continue
        if two == "/*":
            close = text.find("*/", index + 2)
            index = len(text) if close < 0 else close + 2
            continue
        if char in "\"'":
            quote, index = char, index + 1
            while index < len(text) and text[index] != quote:
                index += 2 if text[index] == "\\" else 1
            index += 1
            continue
        if char == "#" and braces == 0 and parens == 0 and not text[start:index].strip():
            newline = text.find("\n", index)
            newline = len(text) if newline < 0 else newline
            items.append(text[index:newline])
            index = start = newline + 1
            continue
        if char == "(":
            parens += 1
        elif char == ")":
            parens -= 1
        elif char == "{":
            if braces == 0 and parens == 0 and first_brace < 0:
                first_brace = index
            braces += 1
        elif char == "}":
            braces -= 1
            if braces == 0 and parens == 0 and first_brace >= 0 and is_function_head(text[start:first_brace]):
                items.append(text[start:index + 1].strip())
                start, first_brace = index + 1, -1
            elif braces == 0 and parens == 0 and first_brace >= 0 and not clean_head(LEADING_COMMENTS.sub("", text[start:first_brace])):
                # A body with no head of its own belongs to an old-style definition, `int f(a, b) int a; int b; {`, whose
                # parameter declarations ended the item before it. Left open, it took in every function after it.
                begin = next((at for at in range(len(items) - 1, -1, -1) if old_style(items[at])), len(items))
                if all(item.endswith(";") for item in items[begin:]):
                    items[begin:] = ["\n".join([*items[begin:], text[start:index + 1].strip()])]
                else:
                    items.append(text[start:index + 1].strip())
                start, first_brace = index + 1, -1
        elif char == ";" and braces == 0 and parens == 0:
            items.append(text[start:index + 1].strip())
            start, first_brace = index + 1, -1
        index += 1
    return [item for item in items if item]


def clean_head(head: str) -> str:
    """The text without attributes, asm labels and declspecs, each taken out through its own closing parenthesis:
    `__attribute__((aligned(8)))` holds parentheses of its own, and a match up to the first `))` left a `)` behind."""
    while start := ATTRIBUTE.search(head):
        depth, index = 0, start.end() - 1
        while index < len(head):
            if head[index] in "\"'":
                quote, index = head[index], index + 1
                while index < len(head) and head[index] != quote:
                    index += 2 if head[index] == "\\" else 1
            else:
                depth += {"(": 1, ")": -1}.get(head[index], 0)
                if depth == 0:
                    break
            index += 1
        head = head[:start.start()] + " " + head[index + 1:]
    return head.strip()


def old_style(item: str) -> re.Match | None:
    """The start of an old-style definition (C17 6.9.1): a name, the parameters' names alone, then their declarations.
    Group 1 is the function's name and group 2 the parameters'."""
    return OLD_STYLE.match(clean_head(item))


def definition_name(item: str) -> str | None:
    """The function an item defines, whether or not a draft can read its shape, or None for an item that defines none.
    A shape with no name to be found is called by its first words, so that a scan can refuse it and not lose it."""
    brace = item.find("{")
    if brace < 0 or not item.endswith("}"):
        return None
    old = old_style(item[:brace])
    if old:
        return old.group(1)
    if not is_function_head(item[:brace]):
        return None
    parts, head = function_parts(item), " ".join(clean_head(item[:brace]).split())
    inner = INNER_NAME.search(head)                             # `int (*pick(void))(int)` and `int (f)(int a)`
    return parts[1] if parts else inner.group(1) if inner else head[:80]


def is_function_head(head: str) -> bool:
    cleaned = clean_head(head)
    if not cleaned.endswith(")") or cleaned.startswith("typedef"):
        return False
    depth = 0
    for char in cleaned:
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "=" and depth == 0:
            return False
    return True


def split_top(text: str, separator: str = ",") -> list[str]:
    parts, depth, current = [], 0, ""
    for char in text:
        depth += {"(": 1, "[": 1, "{": 1, ")": -1, "]": -1, "}": -1}.get(char, 0)
        if char == separator and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += char
    parts.append(current)
    return parts


def function_parts(item: str) -> tuple[str, str, str, str] | None:
    """(return type, name, parameters, body) of a function definition, or None for a shape not understood."""
    brace = item.find("{")
    head = clean_head(item[:brace])
    if brace < 0 or not head.endswith(")"):
        return None
    depth, position = 0, len(head) - 1
    while position >= 0:
        depth += {")": 1, "(": -1}.get(head[position], 0)
        if depth == 0:
            break
        position -= 1
    before = head[:position].rstrip()
    match = re.search(r"([A-Za-z_][A-Za-z0-9_]*)$", before)
    if position < 0 or not match:
        return None
    return before[:match.start()].strip(), match.group(1), head[position + 1:-1].strip(), item[brace:]


class Types:
    """Which names are scalars, as far as the file's typedefs say."""

    def __init__(self, items: list[str], body_items: list[str] | None = None):
        """`items` give the scalar typedefs, and `body_items` the struct and union bodies a draft may build an object from: the file's own
        items, so that a type only a system header defines (`FILE`, `struct tm`) has none, and is not built as if its members were known."""
        self.typedefs: dict[str, str] = {}
        self.tag_bodies: dict[tuple[str, str], tuple[str, str | None, str]] = {}
        self.typedef_bodies: dict[str, tuple[str, str | None, str]] = {}
        self.pointers: dict[str, tuple[str, int]] = {}      # `typedef struct S *SP;`: SP is `struct S` and one star
        self.constants: dict[str, int] = {}                 # the enumerators whose values a constant expression gives
        for item in items:
            if not item.startswith(("typedef", "__extension__ typedef")):
                continue
            head = LITERAL.sub('""', clean_head(item.rstrip(";")).replace("__extension__", " "))
            body = type_body(head)
            if body and body[0] in ("struct", "union"):
                # A body holds pointers and arrays of its own, and they are not the typedef's: only what follows the closing brace declares.
                parts = [(declared_name(part), part) for part in split_top(head[body[3] + 1:])]
                plain = next((name for name, part in parts if name and not any(char in part for char in "*[(")), None)
                for name, part in parts:
                    if name:
                        pointer = any(char in part for char in "*[(")
                        self.typedefs[name] = "<pointer or array>" if pointer else f"{body[0]} {body[1]}" if body[1] else f"{body[0]} <{name}>"
                        if pointer and not any(char in part for char in "[(") and (body[1] or plain):
                            self.pointers[name] = (f"{body[0]} {body[1]}" if body[1] else plain, part.count("*"))
                continue
            if "(" in clean_head(item).split("{")[0].replace("__attribute__", ""):
                continue
            text = clean_head(item.rstrip(";")).replace("__extension__", " ").replace("typedef", " ", 1)
            text = QUALIFIERS.sub(" ", text)
            text = re.sub(r"\s+", " ", text).strip()
            if "*" in text or "[" in text:
                match = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[.*\])?$", text)
                if match:
                    self.typedefs[match.group(1)] = "<pointer or array>"
                    stem = text[:match.start()]
                    if "[" not in text and "," not in stem and stem.count("*"):
                        self.pointers[match.group(1)] = (" ".join(stem.replace("*", " ").split()), stem.count("*"))
                continue
            match = re.search(r"([A-Za-z_][A-Za-z0-9_]*)$", text)
            if match:
                self.typedefs[match.group(1)] = text[:match.start()].strip()
        for item in items if body_items is None else body_items:
            self.index_bodies(item)
        for item in items:
            if "enum" in item:
                self.index_constants(item)

    def state(self) -> dict:
        """What the types hold, as JSON can carry it into and out of the confined job."""
        return {"typedefs": self.typedefs, "tag_bodies": [[*key, *value] for key, value in self.tag_bodies.items()],
                "typedef_bodies": self.typedef_bodies, "pointers": self.pointers, "constants": self.constants}

    @classmethod
    def restored(cls, state: dict) -> Types:
        types = cls([])
        types.typedefs, types.constants = state["typedefs"], state["constants"]
        types.tag_bodies = {(kind, tag): tuple(value) for kind, tag, *value in state["tag_bodies"]}
        types.typedef_bodies = {name: tuple(value) for name, value in state["typedef_bodies"].items()}
        types.pointers = {name: tuple(value) for name, value in state["pointers"].items()}
        return types

    def index_constants(self, item: str) -> None:
        """The value of each enumerator the item defines, in order: a name with no `=` is one more than the one before."""
        for match in ENUM_BODY.finditer(item):
            previous: int | None = -1
            for part in split_top(brace_body(item, match.end() - 1) or "", ","):
                name, _, expression = part.strip().partition("=")
                name = name.strip()
                if not IDENTIFIER.fullmatch(name):
                    continue
                value = evaluate(expression, self.constants) if expression.strip() else None if previous is None else previous + 1
                previous = value
                if value is not None:
                    self.constants[name] = value

    def expand(self, base: str, stars: int) -> tuple[str, int]:
        """A pointer typedef written out: `SP p` with `typedef struct S *SP;` is `struct S *p`."""
        for _ in range(8):
            if base not in self.pointers:
                break
            base, extra = self.pointers[base]
            stars += extra
        return base, stars

    def index_bodies(self, item: str) -> None:
        """Every struct and union this item defines with a body, by tag at any depth, and by typedef name."""
        plain = clean_head(item)
        if plain.endswith("}") and is_function_head(plain[:plain.find("{")]):
            return                                    # a type defined inside a function is that function's own
        for match in TAG_BODY.finditer(plain):
            body = brace_body(plain, match.end() - 1)
            if body is not None:
                self.tag_bodies.setdefault((match.group(1), match.group(2)), (match.group(1), match.group(2), body))
        if plain.startswith(("typedef", "__extension__ typedef")):
            head = LITERAL.sub('""', plain.rstrip(";").replace("__extension__", " "))
            body = type_body(head)
            if body and body[0] in ("struct", "union"):
                for part in split_top(head[body[3] + 1:]):
                    name = declared_name(part)
                    if name and not any(char in part for char in "*[("):
                        self.typedef_bodies.setdefault(name, (body[0], body[1], head[body[2] + 1:body[3]]))

    def find_aggregate(self, base: str) -> tuple[str, str | None, str] | None:
        """(struct or union, its tag, the text between its braces) for a type name, a tag or an inline body, else None."""
        text = re.sub(r"\s+", " ", QUALIFIERS.sub(" ", base)).strip()
        for _ in range(32):
            if "{" in text:
                body = type_body(text)
                return (body[0], body[1], text[body[2] + 1:body[3]]) if body and body[0] in ("struct", "union") else None
            if text in self.typedef_bodies:
                return self.typedef_bodies[text]
            tagged = re.fullmatch(r"(struct|union) ([A-Za-z_]\w*)", text)
            if tagged:
                return self.tag_bodies.get((tagged.group(1), tagged.group(2)))
            if text not in self.typedefs:
                return None
            text = self.typedefs[text]
        return None

    def resolve(self, name: str) -> str:
        seen = set()
        while name in self.typedefs and name not in seen:
            seen.add(name)
            name = self.typedefs[name]
        return name

    def kind(self, base: str) -> str:
        """`char`, `bool`, `scalar`, `void`, or `aggregate` for anything a draft cannot fill in."""
        resolved = re.sub(r"\s+", " ", self.resolve(re.sub(r"\s+", " ", base).strip())).strip()
        words = set(resolved.split())
        if resolved == "void":
            return "void"
        if resolved in CHAR_TYPES:
            return "char"
        if resolved == "_Bool":
            return "bool"
        if words and words <= BUILTIN_WORDS:
            return "scalar"
        if resolved.startswith("enum"):
            return "scalar"
        return "aggregate"


def is_end_of(first: str, second: str) -> bool:
    """Whether a pointer's name says it ends the pointer before it."""
    return second.lower() in END_NAMES or (second.lower().startswith(first.lower()) and OWNED_END.fullmatch(second[len(first):]) is not None)


def is_length_of(pointer: str, length: str) -> bool:
    return length.lower().startswith(pointer.lower()) and OWNED_LENGTH.fullmatch(length[len(pointer):]) is not None


def plan_lengths(parsed: list[dict], ends: dict[str, str], types: Types, named_only: bool = False) -> dict[str, str]:
    """Which pointer each length belongs to.

    A pointer takes a length from the next integer parameter that reads like one, past any other scalar, and pointers side by side can share it: `memcpy(dst, src, n)`.
    Two exceptions, from reading what the first scan got wrong: a length named after one pointer is that pointer's alone, as in `lv_strlcpy(dst, src, dst_size)`, and beside a
    writable pointer a `const char *` is a string, as in `uv_wtf8_to_utf16(source, target, target_len)`."""
    sized_by: dict[str, str] = {}
    pairs = set(ends) | set(ends.values())
    for index, item in enumerate(parsed):
        if item["stars"] != 1 or item["name"] in pairs or item["declared"] is not None or item["kind"] in ("aggregate", "function"):
            continue
        passed_a_scalar = False
        for later in parsed[index + 1:]:
            if later["stars"] == 0 and later["kind"] == "scalar" and (LENGTH_NAME.search(later["name"]) or (not named_only and types.resolve(later["base"]) in ("long unsigned int", "unsigned long"))):
                sized_by[item["name"]] = later["name"]
                break
            if later["stars"] > 0 and passed_a_scalar:
                break
            passed_a_scalar = passed_a_scalar or later["stars"] == 0
    by_name = {item["name"]: item for item in parsed}
    for length in set(sized_by.values()):
        sharing = [pointer for pointer, used in sized_by.items() if used == length]
        owner = next((pointer for pointer in sharing if is_length_of(pointer, length)), None)
        for pointer in sharing:
            item = by_name[pointer]
            if owner is not None and pointer != owner:
                del sized_by[pointer]
            elif owner is None and item["kind"] == "char" and item["pointee_const"] and any(not by_name[other]["pointee_const"] for other in sharing):
                del sized_by[pointer]
    return sized_by


def plan_inputs(parameters: str, types: Types, max_length: int, body: str = "") -> dict:
    """What `plan_parameters` returns, or the reason an object of an aggregate parameter cannot be built."""
    try:
        return plan_parameters(parameters, types, max_length, body)
    except Unreadable as error:
        return {"refused": str(error)}


def plan_parameters(parameters: str, types: Types, max_length: int, body: str) -> dict:
    """The inputs, the call's arguments and any guess made, or the reason a draft cannot be made.

    `body` is the function's own text. It tells what a `void *` parameter is when the function turns it into a struct pointer."""
    parts = [part.strip() for part in split_top(parameters)]
    if parts in ([""], ["void"]):
        return {"inputs": [{"name": "dawnr_unused", "type": "int"}], "arguments": [], "guesses": [], "assumptions": [], "unused": ["dawnr_unused"], "setup": "", "built": []}
    parsed = []
    for position, raw in enumerate(parts):
        text = re.sub(r"\s+", " ", QUALIFIERS.sub(" ", clean_head(raw))).strip()
        if text == "...":
            return {"refused": "takes variable arguments"}
        if "(" in text:
            return {"refused": "takes a function pointer"}
        array = re.search(r"\[([^\]]*)\]$", text)
        declared = int(array.group(1)) if array and array.group(1).strip().isdigit() and int(array.group(1)) > 0 else None
        if array:
            text = text[:array.start()].strip() + " *"
        stars = text.count("*")
        words = text.replace("*", " ").split()
        known = words[-1] in BUILTIN_WORDS or words[-1] in types.typedefs or len(words) == 1
        name = f"arg{position}" if known and (len(words) == 1 or words[-1] in BUILTIN_WORDS) else words[-1]
        base = " ".join(words if name.startswith("arg") and name not in words else words[:-1])
        if not base:
            return {"refused": f"could not read the parameter {raw!r}"}
        pointee_const = bool({"const", "__const"} & set(re.findall(r"\w+", raw.split("*")[0])))
        base, stars = types.expand(base, stars)
        parsed.append({"name": name, "base": base, "stars": stars, "kind": types.kind(base), "declared": declared, "pointee_const": pointee_const})
    ends = {second["name"]: first["name"] for first, second in zip(parsed, parsed[1:])
            if first["stars"] == second["stars"] == 1 and first["base"] == second["base"] and first["kind"] in ("char", "scalar", "void") and first["declared"] is None
            and second["declared"] is None and is_end_of(first["name"], second["name"])}
    # `a, ae, aee` would read as two pairs that share a pointer, and a pointer cannot be both an end and a start.
    ends = {second: first for second, first in ends.items() if first not in ends}
    sized_by = plan_lengths(parsed, ends, types)
    inputs, arguments, guesses, assumptions, taken = [], [], [], [], set()
    unsized_strings, single_elements, built = [], [], []
    builder = Builder(types, max_length, inputs, guesses, assumptions,
                      {used for item in parsed for used in (item["name"], f"{item['name']}_len", *(f"{item['name']}_e{index}" for index in range(max(max_length, item["declared"] or 0))))})
    first_for_length: dict[str, str] = {}
    lengths_used = set(sized_by.values())
    starts = {first: second for second, first in ends.items()}
    for item in parsed:
        name, base, kind, stars = item["name"], item["base"], item["kind"], item["stars"]
        builder.owner = name
        if stars > 2 or (stars == 2 and kind in ("void", "bool")):
            return {"refused": f"takes a pointer to a pointer ({name})"}
        if stars == 2:
            aggregate = types.find_aggregate(base) if kind == "aggregate" else None
            if kind == "aggregate" and aggregate is None:
                return {"refused": f"takes a pointer to a pointer to an aggregate with no definition in the file ({name}: {base})"}
            slot = builder.variable(f"dawnr_{name}_slot")
            if aggregate:
                variable = builder.variable(f"dawnr_{name}")
                builder.object(variable, base, aggregate, name, 0)
                builder.emit(f"{base} *{slot} = {variable};")
            elif kind == "char":
                builder.emit(f"{base} *{slot} = ({base} *){builder.add(name, base, ('string', {'max': max_length}), own=True)};")
            else:
                builder.emit(f"{base} *{slot} = ({base} *){builder.add(name, base, ('array', {'min': 1, 'max': 1}), own=True)};")
            arguments.append(("raw", f"(void *)&{slot}", base))
            guesses.append(f"{name} points to one pointer")
            built.append(name)
        elif stars == 1:
            if kind == "aggregate":
                aggregate = types.find_aggregate(base)
                if aggregate is None:
                    return {"refused": f"takes a pointer to an aggregate with no definition in the file ({name}: {base})"}
                variable = builder.variable(f"dawnr_{name}")
                builder.object(variable, base, aggregate, name, 0)
                arguments.append(("raw", variable, base))
                guesses.append(f"{name} points to one object")
                built.append(name)
                continue
            if kind == "bool":
                return {"refused": f"takes a pointer to a bool ({name})"}
            element = "unsigned char" if kind == "void" else base
            if name in ends:
                arguments.append(("end", ends[name], base))
            elif name in starts:
                inputs.append({"name": name, "type": element, "array": {"max": max_length}})
                arguments.append(("cast", name, base))
                guesses.append(f"{starts[name]} is the end of {name}")
            elif item["declared"] is not None:
                if item["declared"] > LARGEST_DECLARED_ARRAY:
                    return {"refused": f"declares an array of {item['declared']} elements ({name})"}
                inputs.append({"name": name, "type": element, "array": {"min": item["declared"], "max": item["declared"]}})
                arguments.append(("cast", name, base))
                guesses.append(f"{name} has the {item['declared']} elements it declares")
            elif name in sized_by:
                inputs.append({"name": name, "type": element, "array": {"max": max_length}})
                arguments.append(("cast", name, base))
                length = sized_by[name]
                if length in first_for_length:
                    assumptions.append(f"    __CPROVER_assume({name}_len == {first_for_length[length]}_len);\n")
                    guesses.append(f"{name} and {first_for_length[length]} have the same length, {length}")
                else:
                    first_for_length[length] = name
                    guesses.append(f"{length} is the length of {name}")
            elif kind == "void":
                target = converted_type(body, name, types)
                if target is None:
                    return {"refused": f"takes a void pointer with no length ({name})"}
                variable = builder.variable(f"dawnr_{name}")
                builder.object(variable, target, types.find_aggregate(target), name, 0)
                arguments.append(("raw", variable, base))
                guesses.append(f"{name} is a {target}: the body converts it")
                built.append(name)
            elif kind == "char":
                inputs.append({"name": name, "type": element, "string": {"max": max_length}})
                arguments.append(("cast", name, base))
                guesses.append(f"{name} is a string")
                if not item["pointee_const"]:
                    unsized_strings.append(name)
            else:
                inputs.append({"name": name, "type": element, "array": {"min": 1, "max": 1}})
                arguments.append(("cast", name, base))
                guesses.append(f"{name} points to one element")
                single_elements.append(name)
        elif kind == "aggregate":
            aggregate = types.find_aggregate(base)
            if aggregate is None:
                return {"refused": f"takes an aggregate by value with no definition in the file ({name}: {base})"}
            variable = builder.variable(f"dawnr_{name}")
            builder.object(variable, base, aggregate, name, 0, heap=False)
            arguments.append(("raw", variable, base))
            built.append(name)
        elif kind == "void":
            return {"refused": f"could not read the parameter {name}"}
        elif name in lengths_used:
            owner = next(pointer for pointer, length in sized_by.items() if length == name and first_for_length.get(length, pointer) == pointer)
            arguments.append(("length", owner, base))
        elif kind == "bool":
            inputs.append({"name": name, "type": "unsigned char"})
            arguments.append(("bool", name, base))
        else:
            inputs.append({"name": name, "type": base})
            arguments.append(("plain", name, base))
        taken.add(name)
    if built and sum(draws_of(item) for item in inputs) > MAX_DRAWS:
        return {"refused": f"needs more than {MAX_DRAWS} input values ({', '.join(built)})"}
    rendered = []
    for form, name, base in arguments:
        if not cases.TYPE.match(base):
            return {"refused": f"a type that has no plain name ({name})"}
        rendered.append({"plain": name, "bool": f"({name} != 0)", "cast": f"({base} *){name}", "length": f"({base}){name}_len", "end": f"({base} *)({name} + {name}_len)", "raw": name}[form])
    return {"inputs": inputs or [{"name": "dawnr_unused", "type": "int"}], "arguments": rendered, "guesses": guesses, "assumptions": assumptions,
            "unused": [] if inputs else ["dawnr_unused"], "unsized_strings": unsized_strings, "single_elements": single_elements, "setup": "".join(builder.setup), "built": built}


def type_body(head: str) -> tuple[str, str | None, int, int] | None:
    """(enum, struct or union; its tag; where its body opens; where it closes) when a declaration defines a type with
    a body, else None.

    The body opens at the first brace outside parentheses, before any `=`: a brace after the `=` is an initializer's."""
    depth = 0
    for index, char in enumerate(head):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "=" or (char == "{" and depth == 0):
            break
    else:
        return None
    match = re.search(r"\b(enum|struct|union)\b(?:\s+([A-Za-z_][A-Za-z0-9_]*))?\s*$", head[:index])
    if char != "{" or not match:
        return None
    braces = 0
    for close in range(index, len(head)):
        braces += {"{": 1, "}": -1}.get(head[close], 0)
        if braces == 0:
            return match.group(1), match.group(2), index, close
    return None


def declared_name(declarator: str) -> str | None:
    """The identifier a declarator declares, with any specifiers before it.

    The forms handled are `x`, `*const x`, `x[4]`, `(*x[2])(int)` and `x = 1`. In `( declarator )` the name is inside
    the parentheses after its pointers (C11 6.7.6, port70.net/~nsz/c/c11/n1570.html)."""
    left = split_top(declarator, "=")[0]
    # The parentheses of typeof, sizeof and alignment belong to an operand, not to a declarator:
    # `__typeof__(*p) x` declares x.
    while operand := re.search(r"\b(?:__typeof__|__typeof|typeof|sizeof|_Alignof|_Alignas|__alignof__|alignof)\s*\(", left):
        depth, end = 0, operand.end() - 1
        for end in range(operand.end() - 1, len(left)):
            depth += {"(": 1, ")": -1}.get(left[end], 0)
            if depth == 0:
                break
        left = left[:operand.start()] + " " + left[end + 1:]
    inner = re.search(r"\(\s*(?:\*\s*(?:(?:const|volatile|restrict|__restrict)\b\s*)*)+([A-Za-z_][A-Za-z0-9_]*)", left)
    if inner:
        return inner.group(1)
    match = re.search(r"([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\]\s*)*$", left.strip())
    return match.group(1) if match else None


ENUM_BODY = re.compile(r"\benum\b\s*(?:[A-Za-z_][A-Za-z0-9_]*\s*)?\{")
TAG_BODY = re.compile(r"\b(struct|union)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\{")
TAG_USE = re.compile(r"\b(?:enum|struct|union)\s+([A-Za-z_][A-Za-z0-9_]*)")
HELD_TAG = re.compile(r"\b(?:enum|struct|union)\s+([A-Za-z_][A-Za-z0-9_]*)\b(?!\s*\*)")
LITERAL = re.compile(r"\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'")


def brace_body(text: str, opening: int) -> str | None:
    """The text between the brace at `opening` and the one that closes it."""
    depth = 0
    for close in range(opening, len(text)):
        depth += {"{": 1, "}": -1}.get(text[close], 0)
        if depth == 0:
            return text[opening + 1:close]
    return None


class Unreadable(ValueError):
    """A type a draft cannot build an object of, with the reason a scan lists it under."""


MAX_DRAWS = 256                     # every draw is a solver variable and a command-line word of the replay; see the module docstring
SMALL_ARRAY = 64
INTEGER = re.compile(r"\s*(?:(0[xX][0-9a-fA-F]+|[0-9]+)[uUlL]*)")
NAME_TOKEN = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)")
OPERATOR = re.compile(r"\s*(<<|>>|[-+*/%()&|^~])")
NOT_CONST = re.compile(r"\b(?:volatile|restrict|__restrict|__restrict__|register|__extension__|_Nonnull|_Nullable|_Atomic)\b")
ALIGNMENT = re.compile(r"_Alignas\s*\([^()]*\)")


def evaluate(text: str, names: dict[str, int] | None = None) -> int | None:
    """The value of a constant expression of integers and enumerators, `2 + 3`, `1 << 4` or `LAST + 1`, or None for anything else: another
    name, a call, `sizeof`. Operators and their order are C11 6.5 (port70.net/~nsz/c/c11/n1570.html); division truncates toward zero."""
    position = 0
    names = names or {}

    def peek() -> str | None:
        found = OPERATOR.match(text, position)
        return found.group(1) if found else None

    def take(operator: str) -> bool:
        nonlocal position
        found = OPERATOR.match(text, position)
        if found and found.group(1) == operator:
            position = found.end()
            return True
        return False

    def primary() -> int:
        nonlocal position
        if take("("):
            value = binary(0)
            if not take(")"):
                raise ValueError
            return value
        if take("-"):
            return -primary()
        if take("+"):
            return primary()
        if take("~"):
            return ~primary()
        found = INTEGER.match(text, position)
        if found:
            position = found.end()
            return int(found.group(1), 0 if found.group(1)[:2].lower() == "0x" else 10)
        word = NAME_TOKEN.match(text, position)
        if not word or word.group(1) not in names:
            raise ValueError
        position = word.end()
        return names[word.group(1)]

    levels = [("|",), ("^",), ("&",), ("<<", ">>"), ("+", "-"), ("*", "/", "%")]
    combine = {"|": lambda left, right: left | right, "^": lambda left, right: left ^ right, "&": lambda left, right: left & right,
               "<<": lambda left, right: left << right, ">>": lambda left, right: left >> right, "+": lambda left, right: left + right,
               "-": lambda left, right: left - right, "*": lambda left, right: left * right}

    def divide(left: int, right: int, op: str) -> int:
        quotient = abs(left) // abs(right) * (1 if (left < 0) == (right < 0) else -1)
        return quotient if op == "/" else left - right * quotient

    def binary(level: int) -> int:
        if level == len(levels):
            return primary()
        value = binary(level + 1)
        while (op := peek()) in levels[level]:
            take(op)
            other = binary(level + 1)
            if (op in ("/", "%") and other == 0) or (op in ("<<", ">>") and not 0 <= other < 64):
                raise ValueError
            value = divide(value, other, op) if op in ("/", "%") else combine[op](value, other)
        return value

    try:
        value = binary(0)
    except ValueError:
        return None
    return value if text[position:].strip() == "" and text.strip() and abs(value) < 1 << 62 else None


def array_size(text: str, names: dict[str, int] | None = None) -> int | None:
    """The size a constant expression gives an array, when it is a whole number a draft can build."""
    value = evaluate(text, names)
    return value if value is not None and 0 <= value < 1 << 31 else None


def unwrap_atomic(text: str) -> str:
    """`_Atomic(T) x` is `T x` for a draft: the specifier with parentheses holds the type, and `_Atomic` alone is a qualifier."""
    while found := re.search(r"\b_Atomic\s*\(", text):
        inner = parenthesised(text, found.end() - 1)
        if inner is None:
            break
        text = text[:found.start()] + " " + inner[0] + " " + text[inner[1] + 1:]
    return text


def parenthesised(text: str, opening: int) -> tuple[str, int] | None:
    """The text inside the parenthesis at `opening`, and where its closing one is."""
    depth = 0
    for close in range(opening, len(text)):
        depth += {"(": 1, ")": -1}.get(text[close], 0)
        if depth == 0:
            return text[opening + 1:close], close
    return None


def read_members(body: str, types: Types, notes: list[str], where: str) -> list[dict]:
    """The members of a struct or union body, in order. An anonymous struct or union member is flattened into its parent (C11 6.7.2.1
    paragraph 13), and a union's first member alone is kept; each such choice goes to `notes`. A member is a dict of
    name, base, stars, dims (None for an array with no size), bits, function, const and pointee_const."""
    members = []
    for declaration in split_top(body, ";"):
        text = " ".join(ALIGNMENT.sub(" ", NOT_CONST.sub(" ", unwrap_atomic(clean_head(declaration))).replace("__const", "const")).split())
        if not text or text.startswith("_Static_assert"):
            continue
        if re.search(r"\b(?:__typeof__|__typeof|typeof)\b", text):
            raise Unreadable(f"a member of {where} is declared with typeof ({text[:40]})")
        shape = LITERAL.sub('""', text)
        inline = type_body(shape)
        if inline:
            kind, tag, opening, closing = inline
            rest = text[closing + 1:]
            if kind == "enum":
                spec, spec_const = (f"enum {tag}" if tag else "int"), False
            else:
                spec, spec_const = " ".join(re.sub(r"\bconst\b", " ", text[:closing + 1]).split()), bool(re.search(r"\bconst\b", text[:opening]))
            if not rest.strip():
                if kind != "enum" and not tag:
                    inner = read_members(text[opening + 1:closing], types, notes, where)
                    if kind == "union" and inner:
                        notes.append(f"{where} holds an anonymous union: only its first member, {inner[0]['name']}, is filled")
                        inner = inner[:1]
                    members.extend(inner)
                continue
            declarators = rest
        else:
            first = split_top(text, ",")[0].strip()
            found = re.match(r"([A-Za-z_]\w*(?:\s+[A-Za-z_]\w*)*)\s*([*(\[:]|$)", first)
            if not found:
                raise Unreadable(f"a member of {where} cannot be read ({text[:40]})")
            words = [word for word in found.group(1).split() if word != "const"]
            spec_const = "const" in found.group(1).split()
            if found.group(2) in ("*", "("):
                spec_words, cut = words, found.end(1)
            elif words and words[0] in ("struct", "union", "enum") and len(words) == 2 and found.group(2) == "":
                continue                                           # `struct S;` declares a tag and no member
            elif found.group(2) == ":" and (len(words) < 2 or words[-1] in BUILTIN_WORDS):
                continue                                           # an unnamed bit-field is padding
            elif len(words) < 2:
                raise Unreadable(f"a member of {where} cannot be read ({text[:40]})")
            else:
                spec_words, cut = words[:-1], first.rfind(words[-1], 0, found.end(1))
            spec, declarators = " ".join(spec_words), text[cut:]
        for part in split_top(declarators, ","):
            declarator = part.strip()
            const_declarator = bool(re.search(r"\bconst\b", declarator))
            left, colon, _ = re.sub(r"\bconst\b", " ", declarator).partition(":")
            left = re.sub(r"\(\s*([A-Za-z_]\w*)\s*\)(?=\s*(?:\[|$))", r"\1", left)       # `bitstr_t (minute)[8]` names minute
            name = declared_name(left)
            if not name:
                if colon:
                    continue
                raise Unreadable(f"a member of {where} cannot be read ({text[:40]})")
            dims = []
            for size in re.findall(r"\[([^\]]*)\]", left):
                value = array_size(size, types.constants) if size.strip() else None
                if size.strip() and value is None:
                    raise Unreadable(f"an array size that is not an integer ({where}.{name}[{size.strip()[:20]}])")
                dims.append(value or None)
            function = "(" in re.sub(r"\[[^\]]*\]", "", left)               # the parentheses of a size are not a function's
            stars = left.count("*") if not function else 0
            const, pointee_const = const_declarator or (spec_const and stars == 0), spec_const and stars > 0
            base, stars = types.expand(spec, stars)
            members.append({"name": name, "base": base, "stars": stars, "dims": dims, "bits": bool(colon), "function": function,
                            "const": const, "pointee_const": pointee_const})
    return members


def member_lengths(members: list[dict], types: Types) -> dict[str, str]:
    """Which pointer member each length member belongs to: the rule that pairs a parameter with its length, where the length may also come
    before the pointer, `size_t len; char *buf;`, and only a name that reads as a length counts."""
    parsed = [{"name": member["name"], "base": member["base"], "pointee_const": member["pointee_const"], "declared": None,
               "stars": 1 if member["function"] else 0 if member["dims"] else member["stars"],
               "kind": "function" if member["function"] else "array" if member["dims"] else types.kind(member["base"])} for member in members]
    sized_by = plan_lengths(parsed, {}, types, named_only=True)
    for index, item in enumerate(parsed):
        if item["stars"] != 1 or item["kind"] not in ("char", "scalar", "void") or item["name"] in sized_by:
            continue
        used = set(sized_by.values())
        earlier = [other for other in parsed[:index] if other["stars"] == 0 and other["kind"] == "scalar" and LENGTH_NAME.search(other["name"]) and other["name"] not in used]
        own = next((other for other in parsed if other["stars"] == 0 and other["kind"] == "scalar" and other["name"] not in used and is_length_of(item["name"], other["name"])), None)
        if own is None and earlier and earlier[-1] is parsed[index - 1]:
            own = earlier[-1]
        if own is not None:
            sized_by[item["name"]] = own["name"]
    return sized_by


def draws_of(item: dict) -> int:
    shape = item.get("array", item.get("string"))
    return 1 if shape is None else 1 + shape["max"]


class Builder:
    """Harness text that builds the objects an aggregate parameter stands for, from inputs of plain scalar types.

    `inputs`, `guesses` and `assumptions` are the plan's own lists, so what is built here lands among the parameters' in order. Every
    object is zeroed (`T x = {0};`) and then each member is assigned from an input that is never itself assigned to, as `native_case.load` asks."""

    def __init__(self, types: Types, max_length: int, inputs: list[dict], guesses: list[str], assumptions: list[str], taken: set[str]):
        self.types, self.max_length, self.inputs, self.guesses, self.assumptions = types, max_length, inputs, guesses, assumptions
        self.taken, self.variables, self.setup, self.owner, self.heap_used = set(taken), set(), [], "", False

    def emit(self, line: str) -> None:
        """One line of the harness, which is trusted: a type goes into it by its name, and a body of the file under check never does."""
        if "{" in line.replace("= {0};", "", 1):
            raise Unreadable(f"a type that has no plain name ({self.owner})")
        self.setup.append(f"    {line}\n")

    def variable(self, wanted: str) -> str:
        name = wanted
        while name in self.variables:
            name += "_"
        self.variables.add(name)
        return name

    def add(self, wanted: str, kind: str, shape: tuple[str, dict] | None = None, own: bool = False) -> str:
        """A new input, named for what it fills, and clear of every name an input has or derives (`x_len`, `x_e0`).
        A parameter's own input (`own`) keeps the parameter's name, which the plan has already set aside for it."""
        def names(name: str) -> list[str]:
            return [name] if shape is None else [name, f"{name}_len", *(f"{name}_e{index}" for index in range(shape[1]["max"]))]
        name = wanted
        while not own and any(derived in self.taken for derived in names(name)):
            name += "_"
        self.taken.update(names(name))
        self.inputs.append({"name": name, "type": kind, **({shape[0]: shape[1]} if shape else {})})
        if sum(draws_of(item) for item in self.inputs) > MAX_DRAWS:
            raise Unreadable(f"needs more than {MAX_DRAWS} input values ({self.owner})")
        return name

    @staticmethod
    def assign(target: str, value: str, member: dict) -> str:
        """A const member is set through a cast, since the object has to be filled after it is declared."""
        if member["const"]:
            return f"*({member['base']} {'*' * (member['stars'] + 1)})&{target} = {value};"
        return f"{target} = {value};"

    def object(self, variable: str, base: str, aggregate: tuple[str, str | None, str], path: str, depth: int, heap: bool = True) -> None:
        """Declare an object, zeroed, and fill it. A pointer parameter's object is on the heap: `free(p)` is then a call on an object that can be
        freed, where a stack object failed it every time, and a read past the object's end is a heap overrun to the sanitizer."""
        if heap:
            if not self.heap_used:
                self.heap_used = True
                self.emit("void *calloc(__SIZE_TYPE__, __SIZE_TYPE__);")
            self.emit(f"{base} *{variable} = calloc(1, sizeof *{variable});")
            self.emit(f"__CPROVER_assume({variable} != 0);")
        else:
            self.emit(f"{base} {variable} = {{0}};")
        self.fill(f"{variable}->" if heap else f"{variable}.", aggregate, path, depth)

    def fill(self, prefix: str, aggregate: tuple[str, str | None, str], path: str, depth: int) -> None:
        kind, _, inner = aggregate
        members = read_members(inner, self.types, self.guesses, path)
        if kind == "union" and members:
            self.guesses.append(f"{path} is a union: only its first member, {members[0]['name']}, is filled")
            members = members[:1]
        sized = member_lengths(members, self.types)
        owners: dict[str, dict] = {}
        for member in members:
            if member["name"] in sized:
                owners.setdefault(sized[member["name"]], member)
        state = {"sized": sized, "owners": owners, "inputs": {}, "first": {}}
        for member in members:
            self.member(prefix, member, path, depth, state)

    def sized_input(self, pointer: dict, path: str, state: dict) -> str:
        """The array input a pointer member points to, made when first asked for: the length member may come before the pointer."""
        key = pointer["name"]
        if key not in state["inputs"]:
            element = "unsigned char" if self.types.kind(pointer["base"]) == "void" else pointer["base"]
            name = self.add(f"{path}_{key}".replace(".", "_"), element, ("array", {"max": self.max_length}))
            length, first = state["sized"][key], state["first"].get(state["sized"][key])
            if first:
                self.assumptions.append(f"    __CPROVER_assume({name}_len == {first[0]}_len);\n")
                self.guesses.append(f"{path}.{key} and {path}.{first[1]} have the same length, {path}.{length}")
            else:
                state["first"][length] = (name, key)
                self.guesses.append(f"{path}.{length} is the length of {path}.{key}")
            state["inputs"][key] = name
        return state["inputs"][key]

    def member(self, prefix: str, member: dict, path: str, depth: int, state: dict) -> None:
        name, base, stars = member["name"], member["base"], member["stars"]
        where, target = f"{path}.{name}", f"{prefix}{name}"
        stem = where.replace(".", "_")
        kind = self.types.kind(base)
        if member["function"]:
            self.guesses.append(f"{where} is NULL")
        elif member["bits"]:
            if member["const"]:
                self.guesses.append(f"{where} is left zero")
            else:
                self.emit(f"{target} = {self.add(stem, 'unsigned int')};")
        elif member["dims"]:
            self.array(target, member, where, stem, kind)
        elif stars == 0:
            self.value(target, member, where, stem, kind, path, depth, state)
        elif stars == 1:
            self.pointer(target, member, where, stem, kind, path, depth, state)
        else:
            self.guesses.append(f"{where} is NULL")

    def value(self, target: str, member: dict, where: str, stem: str, kind: str, path: str, depth: int, state: dict) -> None:
        base = member["base"]
        owner = state["owners"].get(member["name"])
        if owner is not None and kind == "scalar":
            self.emit(self.assign(target, f"({base}){self.sized_input(owner, path, state)}_len", member))
        elif kind in ("scalar", "char"):
            self.emit(self.assign(target, self.add(stem, base), member))
        elif kind == "bool":
            self.emit(self.assign(target, f"({self.add(stem, 'unsigned char')} != 0)", member))
        elif kind == "aggregate" and (aggregate := self.types.find_aggregate(base)):
            self.fill(target + ".", aggregate, where, depth)
        else:
            self.guesses.append(f"{where} is left zero")

    def pointer(self, target: str, member: dict, where: str, stem: str, kind: str, path: str, depth: int, state: dict) -> None:
        base, key = member["base"], member["name"]
        if kind in ("char", "scalar", "void") and key in state["sized"]:
            self.emit(self.assign(target, f"({base} *){self.sized_input(member, path, state)}", member))
        elif kind == "char":
            self.emit(self.assign(target, f"({base} *){self.add(stem, base, ('string', {'max': self.max_length}))}", member))
            self.guesses.append(f"{where} is a string")
        elif kind == "scalar":
            self.emit(self.assign(target, f"({base} *){self.add(stem, base, ('array', {'min': 1, 'max': 1}))}", member))
            self.guesses.append(f"{where} points to one element")
        elif kind == "aggregate" and depth == 0 and "{" not in base and (aggregate := self.types.find_aggregate(base)):
            variable = self.variable("dawnr_" + stem)
            self.object(variable, base, aggregate, where, depth + 1)
            self.emit(self.assign(target, variable, member))
        else:
            self.guesses.append(f"{where} is NULL")

    def array(self, target: str, member: dict, where: str, stem: str, kind: str) -> None:
        base, dims = member["base"], member["dims"]
        if len(dims) != 1 or member["stars"] or kind not in ("char", "scalar"):
            self.guesses.append(f"{where} is left zero")
        elif not dims[0]:
            self.guesses.append(f"{where} is an array with no size: left empty")
        elif kind == "char":
            count = min(dims[0] - 1, self.max_length)
            if count > 0:
                name = self.add(stem, base, ("string", {"max": count}))
                for index in range(count):
                    self.emit(f"if ({name}_len > {index}) " + self.assign(f"{target}[{index}]", f"{name}_e{index}", member))
                self.guesses.append(f"{where} is a string of at most {count} characters")
        elif dims[0] <= SMALL_ARRAY:
            name = self.add(stem, base, ("array", {"min": dims[0], "max": dims[0]}))
            for index in range(dims[0]):
                self.emit(self.assign(f"{target}[{index}]", f"{name}_e{index}", member))
        else:
            self.guesses.append(f"{where} has {dims[0]} elements, more than {SMALL_ARRAY}: left zero")


CONVERSION = r"\(\s*(?:const\s+)?((?:struct|union)\s+\w+|\w+)\s*\*\s*\)\s*\(?\s*{name}\b"
DECLARATION = r"(?<![\w])(?:const\s+)?((?:struct|union)\s+\w+|\w+)\s*\*\s*\w+\s*=\s*{name}\b"


def converted_type(body: str, name: str, types: Types) -> str | None:
    """The struct or union a function body turns a `void *` parameter into: `(struct X *)p`, `struct X *v = p;` or `X *v = p;`."""
    for pattern in (CONVERSION, DECLARATION):
        for found in re.finditer(pattern.replace("{name}", re.escape(name)), body):
            base = " ".join(found.group(1).split())
            if types.find_aggregate(base):
                return base
    return None


def analyse(text: str, types_from: str | None = None) -> dict:
    """The items of a translation unit, and the functions, globals and types it defines.

    A declaration that initializes something is a global, known by every ordinary name it declares: each declarator,
    and the enumerators of an enum it defines. A struct, union or enum tag it defines is known by the tag (C11 6.2.3:
    tags are their own name space). A draft keeps such a global when its function reaches one of those names, and
    follows what its initializer names. Any other type is kept in every draft."""
    items = split_items(text)
    types = Types(split_items(types_from), items) if types_from is not None else Types(items)
    functions, globals_, tags, typedefs, constants, others = {}, {}, {}, {}, {}, []
    for index, item in enumerate(items):
        if item.startswith("#"):
            others.append(index)
            continue
        defined = definition_name(item)
        if defined:
            functions[defined] = index
            continue
        head = clean_head(item.rstrip(";"))
        # Literals emptied, so that a comma, brace or = inside one is not read as the declaration's.
        shape = LITERAL.sub('""', head)
        body = type_body(shape)
        # `enum { A = 1, B };` holds an = and initializes nothing: only what follows the body declares objects.
        declarators = shape[body[3] + 1:] if body else shape
        if head.startswith(("typedef", "__extension__ typedef")):
            # Kept in every draft, and also known by its name, so that a draft follows the tag it names, as in
            # `typedef struct S T;`.
            for name in filter(None, (declared_name(part) for part in split_top(declarators))):
                typedefs[name] = index
        if not head.startswith(("typedef", "extern", "__extension__ typedef")) and "=" in declarators:
            names = [declared_name(part) for part in split_top(declarators)]
            if body and body[0] == "enum":
                enumerators = (re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)", part) for part in split_top(shape[body[2] + 1:body[3]]))
                found = [match.group(1) for match in enumerators if match]
                constants.update(dict.fromkeys(found, index))
                names += found
            if body and body[1]:
                tags[body[1]] = index
            for name in filter(None, names):
                globals_[name] = index
            if any(names):
                continue
        if body:
            others.append(index)
            continue
        tentative = re.fullmatch(r"(?:static\s+)?[A-Za-z_][\w\s\*]*?\b([A-Za-z_][A-Za-z0-9_]*)\s*(?:\[[^\]]*\]\s*)*", head)
        if tentative and not head.startswith(("typedef", "extern", "struct", "union", "enum")) and "(" not in head:
            globals_[tentative.group(1)] = index
            continue
        others.append(index)
    # What an item kept in every draft cannot do without, from those globals: an enumerator it names, `int a[N];`, and
    # a type it holds by value, `struct box { struct S inner; };`. A pointer, `struct S *p`, needs no definition.
    required = set()
    for index in others:
        required |= {constants[word] for word in IDENTIFIER.findall(items[index]) if word in constants}
        if type_body(LITERAL.sub('""', clean_head(items[index].rstrip(";")))):
            required |= {tags[tag] for tag in HELD_TAG.findall(items[index]) if tag in tags}
    return {"items": items, "functions": functions, "globals": globals_, "tags": tags, "typedefs": typedefs, "required": sorted(required),
            "others": others, "types": types}


def closure(unit: dict, target: str | list[str]) -> set[int]:
    """The items the target reaches: functions, globals and typedefs by name, and tags after enum, struct or union,
    through what those use in turn. It starts from the target (or each of several) and from what the items kept in every draft require."""
    items, reached = unit["items"], set()
    queue = [*(unit["functions"][name] for name in ([target] if isinstance(target, str) else target)), *unit.get("required", [])]
    named, tags = {**unit["functions"], **unit["globals"], **unit.get("typedefs", {})}, unit.get("tags", {})
    while queue:
        index = queue.pop()
        if index in reached:
            continue
        reached.add(index)
        for word in set(IDENTIFIER.findall(items[index])):
            if word in named and named[word] not in reached:
                queue.append(named[word])
        for tag in set(TAG_USE.findall(items[index])):
            if tag in tags and tags[tag] not in reached:
                queue.append(tags[tag])
    return reached


# A callee defined in another file of the project: where to look, how deep, and what is left out and why.
MAX_LINKED = 6
LINK_DEPTH = 2
LOOKED_AT = 8
LEFT_OUT_DIRECTORIES = {"test", "tests", "testing", "example", "examples", "doc", "docs", "contrib", "fuzz", "fuzzers", "bench", "benchmark", "benchmarks", "build", "bld", "cmake", "node_modules"}
NOT_A_NAME = BUILTIN_WORDS | {"void", "struct", "union", "enum", "typeof", "__typeof__", "sizeof", "_Alignas", "_Alignof", "__attribute__", "_Static_assert", "static_assert", "_Noreturn", "__extension__"}
PROTOTYPE = re.compile(r"[^=;{}()]*?\b([A-Za-z_]\w*)\s*\(")
ALL_MODEL_FUNCTIONS = set().union(*MODEL_FUNCTIONS.values())
MULTIPLE_DEFINITION = re.compile(r"multiple definition of [`'\u2018]([^`'\u2019]+)['\u2019]")
STATIC = re.compile(r"\bstatic\b")


def prototypes(unit: dict) -> set[str]:
    """The functions a unit declares and does not define, by their declarations: `int f(int);` and not `int (*f)(int);`."""
    if "prototypes" not in unit:
        found = set()
        for index in unit["others"]:
            item = unit["items"][index]
            head = clean_head(item.rstrip(";"))
            if item.startswith("#") or not item.endswith(";") or head.startswith("typedef") or "(" not in head:
                continue
            match = PROTOTYPE.match(head)
            if match and match.group(1) not in NOT_A_NAME and not (head.startswith("(") or re.match(r"[^()]*\(\s*\*", head)):
                found.add(match.group(1))
        unit["prototypes"] = sorted(found - set(unit["functions"]))   # a list, as the unit goes to the confined job as JSON
    return set(unit["prototypes"])


def reached_words(unit: dict, reached: set[int]) -> set[str]:
    return set(IDENTIFIER.findall(" ".join(unit["items"][index] for index in reached)))


def callees(unit: dict, reached: set[int]) -> set[str]:
    """What the items reach that the unit declares and does not define, and no tested model stands in for."""
    return (reached_words(unit, reached) & prototypes(unit)) - ALL_MODEL_FUNCTIONS


def file_text(unit: dict, names: set[str]) -> tuple[str, int, set[int]]:
    """The text of a file's own closure of some of its functions, and how many of its lines are the trusted part: the includes, types and
    declarations a draft's prelude holds too. The functions and the objects they use come after it, and the gate judges them as the text under
    check. System headers are includes, as everywhere in a case."""
    reached = closure(unit, sorted(names))
    kept = sorted({*unit["others"], *reached})
    judged = {*unit["functions"].values(), *unit["globals"].values()} - set(unit.get("required", []))
    head = "".join(unit["items"][index] + "\n" for index in kept if index not in judged)
    return head + "".join(unit["items"][index] + "\n" for index in kept if index in judged), head.count("\n"), reached


def defined_in(unit: dict, reached: set[int]) -> set[str]:
    return {name for name, index in unit["functions"].items() if index in reached}


class Project:
    """The .c files of a project, searched for the body of a function that another file declares.

    A text search for something that looks like the definition comes first, and only a hit is preprocessed with the same -I and -D
    (`load_unit`), once per file. A file that does not preprocess is skipped, as is a `static` function, which no other file can call."""

    def __init__(self, root: Path, source: Path, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", timeout: float = 120):
        self.root, self.source = Path(root).resolve(), Path(source).resolve()
        self.includes, self.defines, self.compiler, self.machine, self.timeout = includes, defines, compiler, machine, timeout
        self._texts: dict[Path, str] | None = None
        self._units: dict[Path, dict | None] = {}
        self._found: dict[str, tuple[Path, dict] | None] = {}
        self.linked: dict[tuple[str, bool], dict] = {}   # what link_callees found for a function, which the long twin of its draft shares
        self._options: list[str] | None = None
        self.also: dict[str, list[str]] = {}   # the other files that define a name the project gave a body from one file

    def options(self) -> list[str]:
        """The compiler's options for the machine of the case, as the gate's own compile has them."""
        if self._options is None:
            with tempfile.TemporaryDirectory(prefix="dawnr-target-") as scratch:
                target = native.compiler_identity(self.compiler, Path(scratch), self.timeout).get("target", "")
            self._options = cases.native_run.compiler_options(self.machine, target)
        return self._options

    def texts(self) -> dict[Path, str]:
        if self._texts is None:
            self._texts = {}
            for directory, names, files in os.walk(self.root):
                names[:] = sorted(name for name in names if not name.startswith(".") and name.lower() not in LEFT_OUT_DIRECTORIES)
                for file in sorted(files):
                    path = Path(directory) / file
                    if file.endswith(".c") and path.is_file() and path.resolve() != self.source and path.resolve().is_relative_to(self.root):
                        self._texts[path] = path.read_text(encoding="utf-8", errors="replace")
        return self._texts

    def candidates(self, name: str) -> list[Path]:
        """The files whose text holds a definition of the name, the nearest to the source file first."""
        looks_like = re.compile(rf"(?m)^[ \t]*(?:[A-Za-z_][\w \t*]*[ \t*])?{re.escape(name)}[ \t]*\([^;{{}}]*\{{")
        near = lambda path: len(os.path.commonpath([self.source.parent, path.resolve().parent]).split(os.sep))
        found = [path for path, text in self.texts().items() if name in text and looks_like.search(text)]
        return sorted(found, key=lambda path: (-near(path), len(path.relative_to(self.root).parts), str(path)))

    def unit(self, path: Path) -> dict | None:
        if path not in self._units:
            try:
                self._units[path] = load_unit(path, self.includes, self.defines, self.compiler, self.machine, self.timeout)
            except (ValueError, OSError, subprocess.SubprocessError):
                self._units[path] = None
        return self._units[path]

    def definition(self, name: str) -> tuple[Path, dict] | None:
        """The file that defines the function, and its preprocessed unit."""
        if name not in self._found:
            self._found[name] = None
            for path in self.candidates(name)[:LOOKED_AT]:
                unit = self.unit(path)
                if unit and name in unit["own"] and name in unit["functions"]:
                    item = unit["items"][unit["functions"][name]]
                    if not STATIC.search(clean_head(item[:item.find("{")])) and name != "main":
                        if self._found[name] is None:
                            self._found[name] = (path, unit)
                        else:
                            self.also.setdefault(name, []).append(self.relative(path))
        return self._found[name]

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()


def compile_trial(project: Project, text: str, name: str, directory: Path) -> dict:
    """Whether the compiler takes a text, in a confined job. `name` is the file's, `.c` or, for the gate's preprocessed output, `.i`."""
    (directory / name).write_text(text)
    target = Path(name).stem + ".o"
    done = cases.native_run.tool([project.compiler, *project.options(), "-std=gnu11", "-w", "-c", name, "-o", target], directory, project.timeout, output_names=(target,))
    return {"ok": done["state"] == "finished" and done["exit"] == 0,
            "error": (next((line for line in done["stderr"].splitlines() if "error" in line), done["stderr"].strip()[:200]) or done["state"])[:300]}


def link_trial(project: Project, objects: list[str], directory: Path) -> dict:
    """What the linker says of the objects, in a confined job. The program it writes is not taken out of the job, and never runs."""
    done = cases.native_run.tool([project.compiler, *project.options(), *objects, "-o", "trial"], directory, project.timeout)
    if done["state"] != "finished":
        raise ValueError(f"the trial link did not finish: {done['state']}")
    return {"undefined": cases.undefined_references(done["stderr"]), "multiple": sorted(set(MULTIPLE_DEFINITION.findall(done["stderr"])))}


def judged_file(project: Project, text: str, prelude_end: int, relative: str) -> dict:
    """The file as the gate will give it to the compiler, or the gate's own reason to refuse its text."""
    entry = {"file": "linked_0.c", "sha256": native.digest(text), "path": relative, "prelude_end": prelude_end}
    try:
        return cases.native_run.adapter("linked", {"entry": entry, "text": text, "machine": project.machine}, {}, project.timeout)
    except ValueError as error:
        return {"refused": str(error)[:300]}


def link_callees(unit: dict, target: str, project: Project, allow_system: bool = False) -> dict:
    """The other files of the project that give the target's callees a body, by name, with each file left out and why.

    Level by level to a depth of LINK_DEPTH, a callee the files so far leave without a body is looked for in the project, up to
    MAX_LINKED files. Each file is then judged by the gate's rules and compiled and linked beside the unit in confined jobs, in the order
    found; nothing is run. One the gate refuses, that does not compile, that defines a name another file defines, that needs a data
    symbol nothing defines (a stub would be code where the program reads a value), or that reaches the operating system is left out, and the row says so. What no file defines stays undefined."""
    prelude, definition, reached = case_text(unit, target)
    main_defined = defined_in(unit, reached) | {target}
    wanted: dict[Path, set[str]] = {}
    units: dict[Path, dict] = {}
    resolved: dict[str, Path] = {}
    pending = sorted(callees(unit, reached) - main_defined)
    for _ in range(LINK_DEPTH):
        for name in pending:
            found = project.definition(name)
            if found is None or name in resolved or (found[0] not in wanted and len(wanted) >= MAX_LINKED):
                continue
            wanted.setdefault(found[0], set()).add(name)
            units[found[0]] = found[1]
            resolved[name] = found[0]
        pending = sorted({name for path in wanted for name in callees(units[path], file_text(units[path], wanted[path])[2])} - main_defined - set(resolved))
    if not wanted:   # nothing to look up: no trial compile
        return {"files": [], "dropped": [], "undefined": sorted(callees(unit, reached) - main_defined), "ambiguous": {}}
    texts = {path: file_text(units[path], wanted[path]) for path in wanted}
    accepted: list[Path] = []
    dropped: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="dawnr-link-") as scratch:
        directory = Path(scratch)
        main_text = prelude + definition + ("" if "main" in main_defined else "\nint main(void)\n{\n\treturn 0;\n}\n")
        base = compile_trial(project, main_text, "unit.c", directory)
        if not base["ok"]:
            dropped = [{"path": project.relative(path), "why": "the unit itself does not compile natively: " + base["error"]} for path in wanted]
            wanted = {}
        objects, known, text_so_far = ["unit.o"], link_trial(project, ["unit.o"], directory) if wanted else {}, main_text
        for number, path in enumerate(wanted):
            text, prelude_end, reached_there = texts[path]
            relative, there = project.relative(path), units[path]
            system = sorted(set(SYSTEM_CALL.findall(" ".join(there["items"][index] for index in reached_there))) - main_defined - defined_in(there, reached_there))
            if system and not allow_system:
                dropped.append({"path": relative, "why": f"reaches the operating system ({', '.join(system[:4])})"})
                continue
            judged = judged_file(project, text, prelude_end, relative)
            if "refused" in judged:
                dropped.append({"path": relative, "why": "the gate refuses its text: " + judged["refused"]})
                continue
            built = compile_trial(project, judged["native"], f"linked{number}.i", directory)
            if not built["ok"]:
                dropped.append({"path": relative, "why": "does not compile natively: " + built["error"]})
                continue
            tried = link_trial(project, [*objects, f"linked{number}.o"], directory)
            if tried["multiple"]:
                dropped.append({"path": relative, "why": "multiple definition of " + ", ".join(tried["multiple"][:4]) + ", which the unit or a file linked before it defines too"})
                continue
            new = [name for name in tried["undefined"] if name not in known["undefined"]]
            data = cases.split_undefined(new, text_so_far + text)[1]
            if data:
                dropped.append({"path": relative, "why": "needs the data symbol " + ", ".join(data[:4]) + ", which no file linked with it defines, and a stub cannot stand for data"})
                continue
            accepted.append(path)
            objects.append(f"linked{number}.o")
            known, text_so_far = tried, text_so_far + text
    defined = set(main_defined)
    for path in accepted:
        defined |= defined_in(units[path], texts[path][2])
    left = set(callees(unit, reached))
    for path in accepted:
        left |= callees(units[path], texts[path][2])
    return {"files": [{"path": project.relative(path), "text": texts[path][0], "prelude_end": texts[path][1], "functions": sorted(wanted[path]),
                       "words": sorted(reached_words(units[path], texts[path][2])), "defined": sorted(defined_in(units[path], texts[path][2]))} for path in accepted],
            "dropped": dropped, "undefined": sorted(left - defined),
            # A name two files define (a Windows and a POSIX variant) was given the body of the nearest; the real build may use the other.
            "ambiguous": {name: project.also[name] for name in sorted(resolved) if name in project.also and resolved[name] in accepted}}


def draft(unit: dict, target: str, root: Path, source_name: str, machine: str = "LP64", max_length: int = 4, unwind: int = 6,
          repository: str = "unknown", revision: str = "unpinned", allow_system: bool = False, project: Project | None = None) -> dict:
    """Write a case directory for one function, or return why not. The source of the case is the preprocessed text.

    With a project, a callee that the file declares and does not define is looked for in the project's other files, and the bodies
    found are written beside the case as `linked_N.c`: the case then has a `linked` field, empty when nothing was found."""
    request = {"unit": {**unit, "types": unit["types"].state(), "own": sorted(unit.get("own", []))},
               "target": target, "source_name": source_name, "machine": machine, "max_length": max_length,
               "unwind": unwind, "repository": repository, "revision": revision, "allow_system": allow_system}
    found = project.linked.get((target, allow_system)) if project is not None else None
    result = cases.native_run.adapter("draft", {**request, "linking": found}, {})
    if project is not None and found is None and "refused" not in result:
        # Only a function that can be drafted is worth the search, and the long twin of a draft links the same files.
        found = project.linked[target, allow_system] = link_callees(unit, target, project, allow_system)
        result = cases.native_run.adapter("draft", {**request, "linking": found}, {})
    if unit.get("jobs"):
        result["jobs"] = unit["jobs"]
    if "case" in result:
        root.mkdir(parents=True, exist_ok=False)
        for name, text in result.pop("files").items():
            (root / name).write_bytes(text.encode())
        result["case"] = str(root)
    return result


def case_text(unit: dict, target: str) -> tuple[str, str, set[int]]:
    """The prelude and the definition a draft of the function holds, and the items it reaches."""
    items, reached = unit["items"], closure(unit, target)
    others = sorted({*unit["others"], *reached} - {unit["functions"][target]})
    return "\n".join(items[index] for index in others) + "\n", items[unit["functions"][target]] + "\n", reached


def draft_staged(unit, target, root, source_name, machine, max_length, unwind, repository, revision, allow_system, linking=None):
    """The draft itself, inside the confined job. `linking` is what link_callees found, or None without a project."""
    items, types = unit["items"], unit["types"]
    parts = function_parts(items[unit["functions"][target]])
    if parts is None:
        return {"function": target, "refused": "the definition's shape was not understood"}
    plan = plan_inputs(parts[2], types, max_length, parts[3])
    if "refused" in plan:
        return {"function": target, "refused": plan["refused"]}
    if any(not cases.TYPE.match(item["type"]) for item in plan["inputs"]):
        return {"function": target, "refused": "a parameter's type is not a plain name"}
    prelude, definition, reached = case_text(unit, target)
    words = set(IDENTIFIER.findall(" ".join(items[index] for index in reached)))
    defined = set(unit["functions"])
    system = sorted(set(SYSTEM_CALL.findall(" ".join(items[index] for index in reached))) - defined)
    if system and not allow_system:
        return {"function": target, "refused": f"reaches the operating system ({', '.join(system[:4])})"}
    source = prelude + definition
    for file in linking["files"] if linking else []:
        words |= set(file["words"])
        defined |= set(file["defined"])
    models = [name for name, names in MODEL_FUNCTIONS.items() if names & words and not names & defined]
    returns_void = types.kind(re.sub(r"\b(?:static|inline|__inline|__inline__|extern|_Noreturn)\b", " ", parts[0])) == "void" and "*" not in parts[0]
    call = f"{target}({', '.join(plan['arguments'])});\n"
    harness = "".join(plan["assumptions"]) + plan["setup"] + "".join(f"    (void){name};\n" for name in plan["unused"]) + "    " + ("" if returns_void else "(void)") + call + '    __CPROVER_assert(1 == 1, "scaffold.ran");\n'
    root.mkdir(parents=True, exist_ok=False)
    (root / "original.c").write_bytes(source.encode())
    linked = []
    for number, file in enumerate(linking["files"] if linking else []):
        (root / f"linked_{number}.c").write_bytes(file["text"].encode())
        linked.append({"file": f"linked_{number}.c", "sha256": native.digest(file["text"]), "path": file["path"], "prelude_end": file["prelude_end"]})
    first = prelude.count("\n") + 1
    last = first + definition.count("\n") - 1
    entry = {"file": "original.c", "sha256": native.digest(source), "revision": revision, "definitions": [{"name": target, "line": first, "end_line": last}]}
    case = {"format": cases.FORMAT, "id": f"scaffold-{target}", "repository": repository, "path": source_name, "machine": machine, "sources": {"original": entry},
            "prelude": prelude, "inputs": plan["inputs"], "harness": harness, "assertions": ["scaffold.ran"], "assumptions": len(re.findall(r"__CPROVER_assume\s*\(", harness)), "loops": 0, "unwind": unwind,
            "input_domain": f"drafted from the signature: {'; '.join(plan['guesses']) or 'scalars only'}; arrays and strings of at most {max_length} elements",
            "limitations": "a draft from a signature: safety properties only, no caller contract, and every guess above may be wrong", **({"models": models} if models else {}),
            **({"linked": linked} if linking is not None else {})}
    (root / "case.json").write_text(json.dumps(case, indent=1) + "\n", encoding="utf-8")
    result = {"function": target, "case": str(root), "guesses": plan["guesses"], "models": models, "unsized_strings": plan.get("unsized_strings", []), "single_elements": plan.get("single_elements", []), "built": plan["built"]}
    if linking is not None:
        result.update(linked=[{"path": file["path"], "functions": file["functions"]} for file in linking["files"]], link_dropped=linking["dropped"], undefined=linking["undefined"], link_ambiguous=linking["ambiguous"])
    return result


# Macros that change what a system header declares, so they have to stay before the headers it includes. Everything else is already expanded.
FEATURE_MACROS = {"_GNU_SOURCE", "_DEFAULT_SOURCE", "_BSD_SOURCE", "_SVID_SOURCE", "_POSIX_C_SOURCE", "_POSIX_SOURCE", "_XOPEN_SOURCE", "_XOPEN_SOURCE_EXTENDED",
                  "_ISOC99_SOURCE", "_ISOC11_SOURCE", "_LARGEFILE64_SOURCE", "_FILE_OFFSET_BITS", "__STDC_WANT_LIB_EXT2__"}
MARKER = re.compile(r'^# (\d+) "([^"]*)"((?: \d+)*)\s*$')


def search_directories(compiler: str, machine: str, timeout: float) -> list[str]:
    """Where the compiler looks for <...> headers, longest first, so that a path can be written back as an include."""
    target = subprocess.run([compiler, "-dumpmachine"], capture_output=True, text=True, timeout=timeout, errors="replace")
    if target.returncode != 0:
        raise ValueError(f"the compiler target query failed: {target.stderr[:800]}")
    options = cases.native_run.compiler_options(machine, target.stdout.strip())
    done = subprocess.run([compiler, "-E", "-v", "-x", "c", *options, "-"], input="", capture_output=True, text=True, timeout=timeout, errors="replace")
    listed = re.search(r"#include <\.\.\.> search starts here:\n(.*?)End of search list", done.stderr, re.S)
    return sorted((line.strip() for line in listed.group(1).splitlines()) if listed else [], key=len, reverse=True)


def strip_system_headers(text: str, directories: list[str]) -> str:
    """Project headers stay expanded. A system header goes back to being an include, so that the text can be compiled beside the real ones.

    Uses the line markers of `gcc -E`: flag 1 enters a file, 2 returns from one and 3 marks a system header
    (gcc.gnu.org/onlinedocs/cpp/Preprocessor-Output.html)."""
    out, depth, current, seen = [], 0, "", set()
    for line in text.splitlines():
        marker = MARKER.match(line)
        if marker:
            name, flags = marker.group(2), marker.group(3).split()
            if "1" in flags:
                if depth:
                    depth += 1
                elif "3" in flags:
                    depth = 1
                    relative = next((name[len(directory) + 1:] for directory in directories if name.startswith(directory + "/")), None)
                    include = f"#include <{relative}>" if relative else f'#include "{name}"'
                    if include not in seen:
                        seen.add(include)
                        out.append(include)
            elif "2" in flags and depth:
                depth -= 1
            current = name
            continue
        if depth or current == "<built-in>":
            continue
        if line.startswith(("#define", "#undef")):
            word = line.split()[1].split("(")[0] if len(line.split()) > 1 else ""
            if word in FEATURE_MACROS:
                out.append(line)
            continue
        out.append(line)
    return "\n".join(out) + "\n"


INCLUDED = re.compile(r'^#(?:include|include_next|import) (?:"([^"]*)"|<([^>]*)>)')


def make_dependencies(text: str, cwd: Path) -> list[Path]:
    """Paths from GCC's make rule, with continuations and make escaping resolved."""
    rule = text.replace("\\\n", " ")
    if ":" not in rule:
        raise ValueError("the preprocessor dependency output has no target")
    found = []
    for word in re.findall(r"(?:\\.|[^\s])+", rule.split(":", 1)[1]):
        name = re.sub(r"\\([ #:\\])", r"\1", word)
        path = Path(name)
        found.append((path if path.is_absolute() else cwd / path).resolve())
    return found


def refuse_another_text(tree: str, staged: str) -> None:
    """The verdict is about the staged text, so it has to be the tree's, to the character.

    Both jobs run GCC with the same options, spellings and clock, and a staged copy keeps its file's time, so nothing
    differs by design. A header that is only asked about with `__has_include` is one that is not staged."""
    if tree == staged:
        return
    name, number = "the unit", 0
    ours, theirs = tree.split("\n"), staged.split("\n")
    for index, line in enumerate(ours):
        if index >= len(theirs) or theirs[index] != line:
            break
        marker = re.match(r'^# (\d+) "((?:[^"\\]|\\.)*)"', line)
        name, number = (marker.group(2), int(marker.group(1))) if marker else (name, number + 1)
    else:
        index, line = len(ours), ""
    other = theirs[index] if index < len(theirs) else ""
    raise ValueError(f"the staged text is not the tree's, from {name} line {number}: the tree gives {line[:120]!r}, the staged files {other[:120]!r}; "
                     "a header that is only asked about with __has_include, for one, is not staged")


def expand_staged(source: Path, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", timeout: float = 120,
                  tree: str | None = None) -> tuple[str, list[str]]:
    target = subprocess.run([compiler, "-dumpmachine"], capture_output=True, text=True, timeout=timeout, errors="replace")
    if target.returncode != 0:
        raise ValueError(f"the compiler target query failed: {target.stderr[:800]}")
    dependency = Path("dependencies.d")
    flags = ["-E", "-dD", "-dI", "-std=gnu11", *cases.native_run.compiler_options(machine, target.stdout.strip()),
             "-MD", "-MF", str(dependency), "-MT", "unit.o",
             *[f"-I{path}" for path in includes], *[f"-D{item}" for item in defines], str(source)]
    done = subprocess.run([compiler, *flags], capture_output=True, text=True, timeout=timeout, errors="replace")
    if done.returncode != 0:
        raise ValueError(f"the preprocessor failed: {done.stderr[:800]}")
    dependencies = []
    for path in make_dependencies(dependency.read_text(), Path.cwd()):
        dependencies.append(path.relative_to(Path.cwd()).as_posix() if path.is_relative_to(Path.cwd()) else path.as_posix())
    if tree is not None:
        refuse_another_text(tree, done.stdout)
    return "\n".join(line for line in done.stdout.split("\n") if not INCLUDED.match(line)), dependencies


ENTERED = re.compile(r'^# \d+ "((?:[^"\\]|\\.)*)" ([12])\b')


def unfollowed_link(root: Path, relative: Path, roots: list[Path]) -> str | None:
    """Why the job cannot follow a link on this path below a staged root to the file the tree names, or None.

    Walks as the kernel does. A root is mounted twice in the job, under /tmp and at its own path, so a relative link
    has to stay below its root and an absolute one has to pass through real directories to a file in a root."""
    here, mounted, link, hops = root, True, None, 0
    pending = list(reversed(relative.parts))
    while pending:
        part = pending.pop()
        if part == "..":
            here = here.parent
            if mounted and not here.is_relative_to(root):
                return link and f"staged link {link} resolves outside the staged roots: it leaves its own by a relative path"
            continue
        here = here / part
        if here.is_symlink():
            if not mounted and not any(here.is_relative_to(allowed) for allowed in roots):
                return f"staged link {link} resolves outside the staged roots"
            link = link or here.relative_to(root)
            hops += 1
            if hops > 40:
                return f"staged link {link} is unavailable: too many levels of links"
            target = Path(os.readlink(here))
            pending.extend(reversed(target.parts[1:] if target.is_absolute() else target.parts))
            here, mounted = (Path("/"), False) if target.is_absolute() else (here.parent, mounted)
        elif not here.exists():
            return link and f"staged link {link} is unavailable: its target does not exist"
    if link and not any(here.is_relative_to(allowed) for allowed in roots):
        return f"staged link {link} resolves outside the staged roots"
    return None


def refuse_unfollowed_links(expanded: str, mounts: dict[str, Path], staged_source: str, staged_includes: list[str], roots: list[Path]) -> None:
    """Refuse a unit with an include that could land on a link the job cannot follow: GCC goes on to the next directory
    when a header is missing, so the unit would quietly get another file of that name.

    `gcc -E -dI` prints every include directive it reaches, with a computed name spelled out, also when it then fails.
    Each is looked up beside the file that has it, when quoted, and in every -I directory, even past the one GCC stopped at.
    The file is the one last entered and not yet left (flags 1 and 2): `#line` changes the name in a marker, not where GCC looks."""
    files, seen = [Path("/tmp") / staged_source], set()
    for line in expanded.splitlines():
        marker, directive = ENTERED.match(line), INCLUDED.match(line)
        if marker and marker.group(2) == "1":
            files.append(Path("/tmp") / re.sub(r"\\(.)", r"\1", marker.group(1)))
        elif marker and len(files) > 1:
            files.pop()
        if not directive:
            continue
        quoted, angled = directive.groups()
        folders = [Path("/tmp") / path for path in staged_includes] + ([files[-1].parent] if quoted is not None else [])
        seen.update((folder, quoted if quoted is not None else angled) for folder in folders)
    for folder, name in sorted(seen):
        for mount, root in mounts.items():
            if folder.is_relative_to(Path("/tmp") / mount) and not Path(name).is_absolute():
                reason = unfollowed_link(root, folder.relative_to(Path("/tmp") / mount) / name, roots)
                if reason:
                    raise ValueError(f"{reason} (looked up for #include of {name}); put a copy of the file in its place")


def discover_project(source: Path, includes: list[str], defines: list[str], compiler: str, machine: str,
                     timeout: float) -> tuple[dict[str, Path], list[str], dict, str, list[str], str]:
    """Ask GCC which headers it reads, validate them, and stage only those regular inputs."""
    executable = cases.native_run.resolve_program(compiler)
    if executable is None or Path(executable).resolve().parent != Path("/usr/bin"):
        raise ValueError("drafting requires the sandbox system compiler")
    identity = cases.native_run.job(executable, ["-dumpmachine"], min(timeout, 30))
    if identity["state"] != "finished" or identity["exit"] != 0:
        raise ValueError("the compiler target query failed inside the native job")
    options = cases.native_run.compiler_options(machine, identity["stdout"].strip())
    include_roots = list(map(Path, includes))
    roots = [source.parent, *include_roots]
    try:
        resolved_roots = [root.resolve(strict=True) for root in roots]
    except OSError as error:
        raise ValueError(f"a staged project root is unavailable: {error}") from error
    if any(not root.is_dir() for root in resolved_roots):
        raise ValueError("every staged project root must be a directory")
    try:
        resolved_source = source.resolve(strict=True)
    except OSError as error:
        raise ValueError(f"the source {source.name} is unavailable: {error}") from error
    if not any(resolved_source.is_relative_to(root) for root in resolved_roots):
        raise ValueError(f"staged link {source.name} resolves outside the staged roots")
    containing = [root for root in resolved_roots[1:] if resolved_source.is_relative_to(root)]
    project_root = min(containing, key=lambda path: len(path.parts)) if containing else resolved_roots[0]
    mounts = {"project": project_root}
    staged_includes = []
    for index, root in enumerate(resolved_roots[1:], 1):
        if root.is_relative_to(project_root):
            staged = Path("project") / root.relative_to(project_root)
        else:
            name = f"include-{index}"
            mounts[name] = root
            staged = Path(name)
        staged_includes.append(staged.as_posix())
    staged_source = (Path("project") / resolved_source.relative_to(project_root)).as_posix()
    args = ["-E", "-dD", "-dI", "-MD", "-MF", "unit.d", "-MT", "unit.o", "-std=gnu11", *options,
            *[f"-I{path}" for path in staged_includes],   # spelled as in the staged job, for __FILE__
            *[f"-D{item}" for item in defines], staged_source]
    with tempfile.TemporaryDirectory(prefix="native-discovery-") as directory:
        rule = Path(directory) / "unit.d"
        discovery = cases.native_run.job(executable, args, timeout, read_only=mounts, outputs={"unit.d": rule},
                                         output_limits={"unit.d": cases.native_run.RESULT})
        dependency_rule = rule.read_text() if rule.is_file() else ""
    refuse_unfollowed_links(discovery["stdout"], mounts, staged_source, staged_includes, resolved_roots)
    if discovery["state"] != "finished" or discovery["exit"] != 0:
        raise ValueError(f"the preprocessor failed: {discovery['stderr'][:800] or discovery['state']}")
    dependencies = make_dependencies(dependency_rule, Path("/tmp"))
    inputs = {}
    expected = []
    for dependency in dependencies:
        selected = next(((name, root) for name, root in mounts.items()
                         if dependency.is_relative_to(Path("/tmp") / name)), None)
        if selected is None:
            if dependency.is_relative_to(Path("/usr")) or dependency.is_relative_to(Path("/lib")) or dependency.is_relative_to(Path("/bin")):
                continue
            raise ValueError(f"preprocessor dependency is outside the permitted roots: {dependency}")
        name, root = selected
        relative = dependency.relative_to(Path("/tmp") / name)
        spelling = root / relative
        try:
            resolved = spelling.resolve(strict=True)
        except OSError as error:
            raise ValueError(f"preprocessor dependency is unavailable: {spelling}") from error
        if not resolved.is_file():
            raise ValueError(f"preprocessor dependency is not a regular file: {spelling}")
        if not any(resolved.is_relative_to(root) for root in resolved_roots):
            raise ValueError(f"preprocessor dependency resolves outside the staged roots: {spelling}")
        logical = name + "/" + relative.as_posix()
        inputs[logical] = resolved
        expected.append(logical)
    records = {"discover_target": cases.native_run.process_record(identity, ["-dumpmachine"]),
               "discover": cases.native_run.process_record(discovery, args)}
    return inputs, sorted(set(expected)), records, staged_source, staged_includes, discovery["stdout"]


def scaffold_job(action: str, source: Path, includes: list[str], defines: list[str], compiler: str, machine: str, timeout: float):
    """Stage the chosen source and exactly the regular headers GCC reports as dependencies."""
    if Path(compiler).name != compiler and not str(Path(compiler).resolve()).startswith("/usr/bin/"):
        raise ValueError("drafting requires an installed system compiler")
    reason = cases.native_run.unavailable(compiler, machine)
    if reason:
        raise ValueError(reason)
    inputs, expected, discovery, staged_source, staged_includes, tree = discover_project(source, includes, defines, compiler, machine, timeout)
    request = {"source": staged_source, "includes": staged_includes, "defines": defines,
               "compiler": Path(compiler).name, "machine": machine, "timeout": timeout,
               "expected_project_dependencies": expected, "tree": "tree.i"}
    with tempfile.TemporaryDirectory(prefix="native-tree-") as directory:
        (Path(directory) / "tree.i").write_text(tree, encoding="utf-8", newline="")
        value, preprocessing = cases.native_run.adapter(action, request, {**inputs, "tree.i": Path(directory) / "tree.i"},
                                                        timeout, machine, return_record=True)
    if isinstance(value, dict):
        value.setdefault("jobs", {}).update(**discovery, preprocess=preprocessing)
    return value


def expand(source: Path, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", timeout: float = 120) -> str:
    return scaffold_job("expand", source, includes, defines, compiler, machine, timeout)


def preprocess(source: Path, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", timeout: float = 120) -> str:
    return scaffold_job("preprocess", source, includes, defines, compiler, machine, timeout)


def own_functions(expanded: str) -> set[str]:
    """The functions the file itself defines, by the line markers: inline functions from headers are not the file's to answer for. The first marker names the file."""
    main, current, lines = None, None, []
    for line in expanded.splitlines():
        marker = MARKER.match(line)
        if marker:
            current = marker.group(2)
            main = current if main is None else main
        elif current == main and not line.startswith("#"):
            lines.append(line)
    return set(filter(None, map(definition_name, split_items("\n".join(lines) + "\n"))))


def load_unit(source: Path, includes: list[str], defines: list[str], compiler: str = "gcc", machine: str = "LP64", timeout: float = 120) -> dict:
    """The items come from the text with system headers as includes, and the types from the whole expansion: size_t is declared in a system header."""
    unit = scaffold_job("analyse", source, includes, defines, compiler, machine, timeout)
    unit.update(types=Types.restored(unit["types"]), own=set(unit["own"]))
    return unit


ABORT_REPORT = "AddressSanitizer: ABRT"


def sampler_failed(row: dict) -> bool:
    """A sanitizer report from the sampler, other than the abort of the project's own assert."""
    sample = row.get("sample", {})
    return sample.get("status") == "sanitizer_report" and ABORT_REPORT not in (sample.get("report") or "")


def doubt(row: dict, witnesses: list[dict]) -> str | None:
    """Why a failure may only reflect the draft: a size it guessed at, or state it did not set up. The row stays a candidate, and the reader knows what to look at first."""
    failures = [{"report": witness["detail"].get("sanitizer") or "", "memory": witness["status"] == "memory_error", "access": witness["detail"].get("access")}
                for witness in witnesses if witness["status"] in ("memory_error", "undefined_behavior")]
    sample = row.get("sample", {})
    if sampler_failed(row):
        report = sample.get("report") or ""
        failures.append({"report": report, "memory": "AddressSanitizer" in report, "access": sample.get("access")})
    if row.get("link_ambiguous"):
        return "a body linked from one file, though " + "; ".join(f"{name} is also defined in {', '.join(files)}" for name, files in row["link_ambiguous"].items()) + ": the real build may use another"
    if sampler_failed(row) and not witnesses and sample.get("reset_bytes") == 0:
        return "the sampler could not write the program's state back between draws, so the failure may rest on state an earlier draw left"
    # A draft allocates every pointer it passes, so a null comes from somewhere it did not reach, or from a member of an object it built
    # and was told to leave NULL.
    if any("null pointer" in failure["report"] or "address 0x000000000000" in failure["report"] for failure in failures):
        if row.get("built"):
            return f"a null pointer from state it did not set up, or from a member of {', '.join(row['built'])} the draft left NULL"
        return "a null pointer the draft did not pass, so from state it did not set up"
    failures = [failure for failure in failures if failure["memory"]]
    if not failures:
        return None
    # A member of an object the draft built is covered by the rule about that object below.
    members = tuple(name + "_" for name in row.get("built") or [])
    empty = sorted(name for name, value in (row.get("witness") or {}).items() if isinstance(value, dict) and value.get("length") == 0 and not name.startswith(members))
    if empty:
        return f"a guess that let {', '.join(empty)} be empty: the draft passed no element"
    if row.get("single_elements"):
        return f"a guess that {', '.join(row['single_elements'])} points to one element"
    if row.get("unsized_strings") and any(item["access"] == "WRITE" for item in failures):
        return f"a write past {', '.join(row['unsized_strings'])}, a buffer it is given no size for"
    if row.get("built"):
        return f"a guess about what {', '.join(row['built'])} holds"
    return None


# The verdict of a row whose receipt says `complete` and whose unit fails natively.
DISAGREEMENT = "disagreement"


def sample_view(result: dict) -> dict:
    """What a row keeps of a run of the sampler."""
    kept = {key: result.get(key) for key in ("status", "reached_the_end", "rejected", "report", "access", "first_inputs", "reset_bytes", "memory_stop")}
    return {**kept, **{key: result[key] for key in ("failed_properties", "no_body_draws", "no_body", "stubbed", "undefined_data", "reason") if result.get(key) is not None}}


def scan_one(entry: dict, args) -> dict:
    """The gate and the sampler on one draft. A candidate needs a witness confirmed natively, or a sanitizer report from the sampler."""
    root = Path(entry["case"])
    row = {key: value for key, value in entry.items() if key != "sample_case"}
    checked = root.parent / (root.name + "-gate")
    try:
        receipt = cases.check(root, "original", checked, args.cbmc, None, args.timeout, args.compiler, args.memory_limit_mb, args.solver)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return {**row, "verdict": "input_error", "reason": str(error)[:300], "candidate": False}
    witnesses = receipt.get("native_replay", {}).get("witnesses", [])
    failing = [item.get("description", item["property"])[:110] for item in receipt.get("properties", []) if item["status"] == "FAILURE"]
    row.update(verdict=receipt["verdict"], reason=receipt["reason"][:200], failing=failing[:6], witness_statuses=sorted({witness["status"] for witness in witnesses}))
    row["sanitizer"] = next((witness["detail"]["sanitizer"][:170] for witness in witnesses if witness["detail"].get("sanitizer")), None)
    row["witness"] = next((witness.get("arrays") or {key: value["hex"] for key, value in witness["inputs"].items()} for witness in witnesses if witness["status"] in ("memory_error", "undefined_behavior")), None)
    row["stops"] = sorted(text for text in failing if text.startswith("native.stop."))
    # What the native side could not run, so that a row that stays `incomplete` says where: stubs are not findings.
    row.update({key: value for key, value in receipt.get("native_replay", {}).items() if key in ("stubbed", "undefined_data")})
    against = None
    if args.sample:
        # The gate checks the short draft, which is all it can afford; the sampler runs the long twin of the same function, when there is one.
        # The twin is a case of its own, prepared by the same confined job: only the short draft can reuse the bytes the gate froze.
        long_root = Path(entry["sample_case"]) if entry.get("sample_case") else root
        try:
            result = sampler.sample(long_root, "original", long_root.parent / (long_root.name + "-sample"), args.sample, compiler=args.compiler, timeout=args.timeout,
                                    checked=checked if long_root == root else None)
            if result.get("candidate_sha256") != receipt["scope"]["candidate_sha256"]:
                result = {"status": "sampler_error", "reason": "the long draft holds another text of the function than the gate checked"}
        except (OSError, ValueError, KeyError, TypeError) as error:
            result = {"status": "sampler_error", "reason": str(error)[:300]}   # of this one function: the others keep their rows
        row["sample"] = sample_view(result)
        if receipt["verdict"] == "complete":
            against = sampler.against_complete(result)
            if against and long_root != root and result.get("unit_sha256") != receipt["scope"].get("unit_sha256"):
                # The long draft is another unit, with inputs the receipt says nothing of. Only the unit that was checked can contradict it.
                try:
                    short = sampler.sample(root, "original", root.parent / (root.name + "-sample"), args.sample, compiler=args.compiler, timeout=args.timeout, checked=checked)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    short = {"status": "sampler_error", "reason": str(error)[:300]}
                row["sample_short"] = sample_view(short)
                against = sampler.against_complete(short)
    native_failure = bool({"memory_error", "undefined_behavior"} & set(row["witness_statuses"]))
    row["candidate"] = native_failure or sampler_failed(row)
    row["doubt"] = doubt(row, witnesses) if row["candidate"] else None
    if row["verdict"] == "counterexample" and not witnesses and not row["candidate"]:
        compiled = receipt.get("native_replay", {}).get("compile", {}).get("exit") == 0
        row["not_replayed"] = ("the failing trace has no input the native replay can carry, such as one wider than 64 bits" if compiled else
                               "the native replay did not compile or link")
    if against:
        # Both results stay in the row, and neither is its verdict.
        row.update(verdict=DISAGREEMENT, checker_verdict=receipt["verdict"], checker_reason=row["reason"], reason=against[:300])
    # The project's own assert fired: more likely the contract than a defect, so it is counted and not listed.
    row["project_assert"] = "stopped_early" in row["witness_statuses"] or ABORT_REPORT in (row.get("sample", {}).get("report") or "")
    return row


def long_twin(unit: dict, name: str, root: Path, source_name: str, length: int, args, project=None) -> dict:
    """The same function drafted again with strings and arrays of up to `length`, for the sampler: the model checker cannot afford that length, and the real code can.
    A twin the draft refuses leaves the sampler on the short draft, and says so."""
    try:
        twin = draft(unit, name, root, source_name, args.machine, length, args.unwind, args.repository, args.revision, project=project)
    except (ValueError, KeyError, IndexError, StopIteration) as error:
        twin = {"refused": f"{type(error).__name__}: {error}"}
    if "refused" in twin:
        return {"sample_twin_refused": str(twin["refused"])[:200]}
    return {"sample_case": twin["case"], "sample_length": length}


def project_of(source: Path, args) -> Project | None:
    """The project to look in for a callee's body, when --project-root is given."""
    root = getattr(args, "project_root", None)
    return Project(root, source, args.include, args.define, args.compiler, args.machine) if root else None


def scan(source: Path, args) -> dict:
    unit = load_unit(source, args.include, args.define, args.compiler, args.machine)
    args.out.mkdir(parents=True, exist_ok=False)
    targets = [name for name in unit["functions"] if name in unit["own"]]
    drafted, refused = [], []
    project = project_of(source, args)
    for name in targets:
        try:
            result = draft(unit, name, args.out / name, source.name, args.machine, args.max_length, args.unwind, args.repository, args.revision, project=project)
        except (ValueError, KeyError, IndexError, StopIteration, subprocess.SubprocessError, OSError) as error:
            result = {"function": name, "refused": f"could not draft: {type(error).__name__}: {error}"[:200]}
        if "refused" not in result:
            result.update(gate_length=args.max_length, sample_length=args.max_length)
            wanted = min(getattr(args, "sample_length", 0), cases.MAX_ELEMENTS)   # a caller from before this option samples the short draft
            if args.sample and wanted > args.max_length:
                result.update(long_twin(unit, name, args.out / f"{name}-long", source.name, wanted, args, project))
        (refused if "refused" in result else drafted).append(result)
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        rows = list(pool.map(lambda entry: scan_one(entry, args), drafted))
    verdicts: dict[str, int] = {}
    for row in rows:
        verdicts[row["verdict"]] = verdicts.get(row["verdict"], 0) + 1
    report = {"format": "dawnr-native-scan", "source": str(source.name), "repository": args.repository, "revision": args.revision, "functions": len(targets), "drafted": len(rows),
              "refused": refused, "verdicts": verdicts, "candidates": [row for row in rows if row["candidate"]], "project_asserts": [row["function"] for row in rows if row.get("project_assert")], "rows": rows,
              # failures nothing confirmed and nothing ruled out: not candidates, and not to be lost either
              "not_replayed": [row["function"] for row in rows if row.get("not_replayed")],
              "disagreements": [row["function"] for row in rows if row["verdict"] == DISAGREEMENT],
              "reminder": "a candidate is not a bug until someone has read it"}
    (args.out / "scan.json").write_text(json.dumps(report, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("source", type=Path, help="a C file")
    parser.add_argument("--function", help="draft a case for this function")
    parser.add_argument("--scan", action="store_true", help="draft and check every function the file defines")
    parser.add_argument("--out", type=Path, required=True, help="new directory; existing directories are refused")
    parser.add_argument("-I", dest="include", action="append", default=[], help="an include directory")
    parser.add_argument("-D", dest="define", action="append", default=[], help="a macro definition")
    parser.add_argument("--machine", choices=sorted(cases.MACHINES), default="LP64")
    parser.add_argument("--max-length", type=int, default=4, help="longest array or string drawn")
    parser.add_argument("--unwind", type=int, default=6)
    parser.add_argument("--repository", default="unknown")
    parser.add_argument("--revision", default="unpinned")
    parser.add_argument("--cbmc", default="cbmc")
    parser.add_argument("--compiler", default="gcc")
    parser.add_argument("--solver", choices=cases.SOLVERS, default="cadical")
    parser.add_argument("--timeout", type=float, default=60, help="seconds for each stage of each function")
    parser.add_argument("--memory-limit-mb", type=int, default=2048)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--sample", type=int, default=20000, help="native draws for each function; 0 for none")
    parser.add_argument("--sample-length", type=int, default=200, help="longest array or string the native draws use, from a second draft of each function (at most %d); 0 samples the draft the model checker sees" % cases.MAX_ELEMENTS)
    parser.add_argument("--project-root", type=Path, help="the project's directory: a function the target calls that its file does not define is looked for in the other .c files here, and its body linked")
    parser.add_argument("--allow-system", action="store_true", help="draft a function that calls the operating system; --scan runs it natively on arbitrary values, so this is refused there")
    args = parser.parse_args(argv)
    if args.allow_system and args.scan:
        parser.error("--allow-system is for drafting one case to read, not for --scan, which runs what it drafts")
    if not 0 <= args.sample_length <= cases.MAX_ELEMENTS:
        parser.error(f"--sample-length is from 0 to {cases.MAX_ELEMENTS}, the longest input a case can hold")
    if bool(args.function) == args.scan:
        parser.error("give exactly one of --function and --scan")
    if args.project_root is not None and not args.project_root.is_dir():
        parser.error("--project-root is not a directory")
    try:
        if args.function:
            unit = load_unit(args.source, args.include, args.define, args.compiler, args.machine)
            if args.function not in unit["functions"]:
                print(json.dumps({"refused": f"{args.function} is not defined in this file"}))
                return 2
            result = draft(unit, args.function, args.out, args.source.name, args.machine, args.max_length, args.unwind, args.repository, args.revision, args.allow_system,
                           project_of(args.source, args))
            print(json.dumps(result))
            return 0 if "refused" not in result else 1
        report = scan(args.source, args)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(json.dumps({"verdict": "input_error", "reason": str(error)[:800]}))
        return 2
    print(json.dumps({key: report[key] for key in ("source", "functions", "drafted", "verdicts")} | {"refused": len(report["refused"]), "candidates": [row["function"] for row in report["candidates"]]}
                     | {key: report[key] for key in ("not_replayed", "disagreements") if report[key]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
