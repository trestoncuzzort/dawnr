"""t/rust_syntax.py: the grammar of a plain Rust file, as data.

    python3 t/rust_syntax.py --build          build the helper (needs cargo; fetches the crates the lock file pins)
    python3 t/rust_syntax.py FILE.rs          print the file's tree
    python3 t/rust_syntax.py --record         write NAME.json beside every NAME.rs in t/rust_syntax_cases/

The helper is a small Rust program (t/rust_syntax_helper/) on the `syn` parser. It reads the text of one file and
prints its syntax tree as JSON, the way the `syn-serde` crate writes it. It only parses: nothing in the file is
compiled, expanded or run, so it runs outside the sandbox that compiled Rust needs (t/rust_sandbox.py). Its crates
are fetched when it is built and pinned by the committed Cargo.lock.

One thing is changed in the tree. A use of a standard macro named in OPENED, written with its bare name, is an
ordinary call to the reserved path `__dawnr_macro::NAME` with the macro's arguments as expressions, so a reader of
the tree sees inside it (`opened` reads such a call). Every other macro stays a macro node with raw tokens, which a
reader can only refuse. A file that uses the reserved name itself is not parsed.

A negative number is a minus and a number everywhere in the tree. Where the grammar takes a literal and no expression
(a pattern, a bound of a range pattern, a generic argument: "LiteralPattern -> -? LiteralExpression",
https://doc.rust-lang.org/reference/patterns.html), `syn` keeps the minus inside the literal and `syn-serde` 0.3.2
stops on it. The helper writes the unary minus there, and for a pattern that is one such number, where no expression
can stand, the reserved pattern `__dawnr_macro::negative(1)` (`negative` reads it).

A file is not parsed when it has one of three forms `syn-serde` 0.3.2 has no node for: a C string (`c"..."`), `&raw
const` or `&raw mut`, and a `use<...>` bound.

What a tree does NOT tell: the helper does not resolve names. `vec!` is taken to be the standard one, so a reader
must refuse a file that defines its own (see t/lift_rust.py), and a path such as `min` is only a spelling.

The trees recorded in t/rust_syntax_cases/ let the rules that read them be tested on a machine with no helper.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRATE = HERE / "rust_syntax_helper"
CASES = HERE / "rust_syntax_cases"
NAME = "dawnr-rust-syntax"
BUILD = "cargo build --release --locked"
FORMAT = 2
MARK = "__dawnr_macro"
MAX_BYTES = 1 << 20
# The calls the helper writes for a standard macro: vec![a, b] is vec_list, vec![x; n] is vec_repeat, and each of
# the others carries the macro's own name and its arguments in order.
OPENED = ("vec_list", "vec_repeat", "assert", "assert_eq", "assert_ne", "debug_assert", "debug_assert_eq",
          "debug_assert_ne", "panic", "unreachable", "unimplemented", "todo")
# The macro names a file must not define itself, or the helper's reading of them would be another macro's.
MACROS = ("vec",) + OPENED[2:]

_LINE = re.compile(r"parse error at line (\d+): (.*)", re.S)


class Unavailable(RuntimeError):
    """There is no helper to run here, or the one found is not this version's."""


class NotParsed(Exception):
    """The file has no tree. `kind` says why: "syntax" (it is not Rust that parses; `line` is where), "reserved" (it
    uses the reserved name), "size", "depth" (nested too deeply to read), or "helper" (the helper stopped)."""

    def __init__(self, message: str, line: int | None = None, kind: str = "syntax"):
        super().__init__(message)
        self.line, self.kind = line, kind


def helper() -> Path | None:
    """The helper to run: the one T_RUST_SYNTAX names, else the one built in the crate's folder, else on the PATH."""
    named = os.environ.get("T_RUST_SYNTAX")
    if named:
        return Path(named) if Path(named).is_file() else None
    exe = NAME + (".exe" if os.name == "nt" else "")
    built = CRATE / "target" / "release" / exe
    if built.is_file():
        return built
    found = shutil.which(NAME)
    return Path(found) if found else None


def available() -> bool:
    return helper() is not None


def why_unavailable() -> str:
    return (f"the grammar helper is not built: run `python3 t/rust_syntax.py --build`, which runs `{BUILD}` in "
            f"t/{CRATE.name}/ (it needs cargo and fetches the crates Cargo.lock pins), or set T_RUST_SYNTAX to a "
            f"built {NAME}")


def parse(source: str, timeout: float = 20.0) -> dict:
    """The helper's tree for a file's text. Line ends are read as rustc reads them (CRLF as LF)."""
    try:
        data = source.replace("\r\n", "\n").encode("utf-8")
    except UnicodeEncodeError as e:
        raise NotParsed(f"the text is not Unicode: {e.reason}") from None
    if len(data) > MAX_BYTES:
        raise NotParsed(f"the file is larger than {MAX_BYTES} bytes", kind="size")
    exe = helper()
    if exe is None:
        raise Unavailable(why_unavailable())
    try:
        done = subprocess.run([str(exe)], input=data, capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise NotParsed(f"the grammar helper took longer than {timeout:g} s", kind="helper") from None
    except OSError as e:
        raise Unavailable(f"the grammar helper at {exe} did not start: {e}") from None
    said = done.stderr.decode("utf-8", "replace").strip()
    if done.returncode == 3:
        m = _LINE.match(said)
        raise NotParsed(m.group(2) if m else said, line=int(m.group(1)) if m else None)
    if done.returncode == 4:
        raise NotParsed(f"the file uses the reserved name {MARK}", kind="reserved")
    if done.returncode != 0:
        raise NotParsed(f"the grammar helper stopped (exit {done.returncode})", kind="helper")
    try:
        tree = json.loads(done.stdout)
    except RecursionError:
        raise NotParsed("the file is nested too deeply to read", kind="depth") from None
    except ValueError:
        raise NotParsed("the grammar helper wrote no tree", kind="helper") from None
    if not isinstance(tree, dict) or tree.get("format") != FORMAT:
        raise Unavailable(f"the grammar helper at {exe} writes another format than {FORMAT}: build it again "
                          f"(`python3 t/rust_syntax.py --build`)")
    return tree


def recorded(case: str) -> dict:
    """The tree recorded for t/rust_syntax_cases/CASE.rs."""
    return json.loads((CASES / f"{case}.json").read_text(encoding="utf-8"))


def function(tree: dict, name: str) -> dict:
    """The one function of that name at the top of the file. KeyError when there is none, ValueError when the name
    is written twice."""
    found = [item["fn"] for item in tree["file"].get("items", [])
             if isinstance(item.get("fn"), dict) and item["fn"].get("ident") == name]
    if not found:
        raise KeyError(name)
    if len(found) > 1:
        raise ValueError(f"{len(found)} functions are named {name}")
    return found[0]


def opened(expr: dict) -> tuple[str, list] | None:
    """(NAME, arguments) when the expression is a standard macro the helper opened, else None."""
    call = expr.get("call") if isinstance(expr, dict) else None
    if not isinstance(call, dict):
        return None
    path = call.get("func", {}).get("path") if isinstance(call.get("func"), dict) else None
    if not isinstance(path, dict):
        return None
    names = [s.get("ident") for s in path.get("segments", [])]
    if len(names) == 2 and names[0] == MARK and names[1] in OPENED:
        return names[1], list(call.get("args", []))
    return None


def negative(pat: dict) -> dict | None:
    """The number after the minus, as {"int": TEXT} or {"float": TEXT}, when the pattern is a negative number, else
    None."""
    body = pat.get("tuple_struct") if isinstance(pat, dict) else None
    path = body.get("path") if isinstance(body, dict) else None
    if not isinstance(path, dict) or [s.get("ident") for s in path.get("segments", [])] != [MARK, "negative"]:
        return None
    return body["elems"][0]["lit"]


def record(folder: Path = CASES) -> list[str]:
    """Write NAME.json beside every NAME.rs of the folder: one line, keys in order. The names written."""
    names = []
    for path in sorted(Path(folder).glob("*.rs")):
        tree = parse(path.read_text(encoding="utf-8"))
        text = json.dumps(tree, sort_keys=True, ensure_ascii=True, separators=(",", ":")) + "\n"
        path.with_suffix(".json").write_text(text, encoding="utf-8", newline="\n")
        names.append(path.stem)
    return names


def build() -> int:
    if shutil.which("cargo") is None:
        print("no cargo on this machine: the helper cannot be built here", file=sys.stderr)
        return 1
    return subprocess.run(BUILD.split(), cwd=CRATE).returncode


def main(argv: list[str]) -> int:
    if argv == ["--build"]:
        return build()
    if argv == ["--record"]:
        print("recorded: " + ", ".join(record()))
        return 0
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    try:
        tree = parse(Path(argv[0]).read_text(encoding="utf-8", errors="replace"))
    except NotParsed as e:
        where = f" at line {e.line}" if e.line else ""
        print(f"not parsed{where}: {e}", file=sys.stderr)
        return 3
    except Unavailable as e:
        print(str(e), file=sys.stderr)
        return 1
    print(json.dumps(tree, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
