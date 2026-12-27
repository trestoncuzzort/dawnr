#!/usr/bin/env python3
"""t/verify_rs.py -- test a Rust function against a t program proved against its specification.

    python3 t/verify_rs.py --student HOST:PORT --file F.rs [--fn NAME] [--test "assert_eq!(f(1), 2);" ...]
        [--edition 2021] [--whole 5] [--specs 3] [--answers 3] [--ask-again 0] [--save-t OUT.t] [--save-python OUT.py]

`dawnr verify F.rs` is this. It is t/verify_py.py with the person's Rust function standing where their Python
stands: the function is the oracle for what it does, as in VERT (Yang et al., arXiv:2404.18852), which checks a
model-written Rust translation against an oracle program by property-based testing.

What a shown result means. The t program is proved by the provers, and wherever the Rust function gave an answer
on the inputs compared, it gave the same answer the t program gives. Where it gave no answer (a panic, an overflow,
an error result, a value its parameter type cannot hold, the time limit), the input was set aside and counted; when
too few inputs are left, nothing is shown. An overflow is a panic, never a wrapped number: the file is compiled
as a debug build, with overflow checks and debug assertions on (t/rust_sandbox.py), so code under
`cfg(debug_assertions)` is the code compared, and the output says so.

What is read (t/rust_read.py): one free function with plain parameters of integer types, bool, String and &str,
Vec and slices of them, and tuples; a generic parameter is posed with `i64`; an `Option` is read as its value or
None; a `Result` as its `Ok` value, an `Err` being no answer; a changed `&mut` argument is part of the answer. The
file must compile on its own, with the standard library only.

The examples, when none is given with --test, are the direct assertions in the file's own #[test] functions that
hold when the file runs alone (at least two), else taken from the function on small inputs. A --test line may be
Rust (`assert_eq!(f(1), 2);`, `assert!(f(1));`) with plain values, or the Python form verify_py reads.

Where t/lift_rust.py can read the function, its body is read from the Rust by rule and tried under each specification
the function supports before the model is asked for a body (t/reader_body.py); it goes through the same checks. This
needs Dafny and the grammar helper (t/rust_syntax.py); without them, or for a function it cannot read, the route is
the same as before and the result's "reader" says why.

With --ask-again N, a function for which nothing was shown gets one more step: each reply the parser or the
well-formed check refused is handed back to the model with what was said of it, at most N times, and its correction
goes through every check a first reply goes through (t/ask_again.py; `verify` in t/verify_py.py). It is off unless
asked for."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import python_beside                                            # noqa: E402
import reader_body                                              # noqa: E402
import rust_read                                                # noqa: E402
import rust_sandbox                                             # noqa: E402
import rust_subject                                             # noqa: E402
import verify_py                                                # noqa: E402

EDITIONS = ("2015", "2018", "2021", "2024")


def given(tests: list[str], fn: str) -> list[str]:
    """The --test lines as the gate reads them: a Rust assertion through rust_read.as_assert, any other line as it is.
    Refused when a Rust assertion is not a direct one with plain values."""
    out = []
    for line in tests:
        line = line.strip()
        if line.startswith(("assert_eq!", "assert!")):
            read = rust_read.as_assert(line, fn)
            if read is None:
                raise verify_py.Refused(f"the example `{line}` is not read: write it as `assert {fn}(...) == ...` "
                                        f"or as `assert_eq!({fn}(...), value)` with plain values")
            line = read
        out.append(line)
    return out


def _subject(function: dict, edition: str) -> rust_subject.RustSubject:
    """The function compiled alone in the sandbox, or SystemExit with what stopped it."""
    try:
        return rust_subject.RustSubject(function, edition)
    except RuntimeError:
        raise SystemExit(f"verify: your Rust only compiles and runs in a sandbox here, and {rust_sandbox.why_unavailable()}")
    except rust_sandbox.LoadError as error:
        generics = function["rust"]["generics"]
        if generics:
            posed = " and ".join(f"`{g}`" for g in generics)
            raise SystemExit(f"verify: the file does not compile, alone or with `i64` for {posed}: {error}")
        raise SystemExit(f"verify: the file does not compile alone: {error}")


def _examples(a, source: str, function: dict, subject) -> tuple[list[str], list[str], int]:
    """(the examples, the file's own assertions used, how many of the file's direct assertions did not hold)."""
    if a.test:
        return given(a.test, function["fn"]), [], 0
    found = rust_read.file_examples(source, function["fn"])
    verdicts = subject.run_examples(found)["verdicts"] if found else []
    held = [line for line, verdict in zip(found, verdicts) if verdict == "pass"]
    if len(held) >= 2:
        return held, held, len(found) - len(held)
    return [], [], 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--student", required=True, help="host:port of the server holding the model")
    ap.add_argument("--student-name", default="student")
    ap.add_argument("--file", type=Path, required=True, help="a Rust file with the function")
    ap.add_argument("--fn", help="the function's name, when the file has more than one")
    ap.add_argument("--test", action="append", default=[],
                    help="your own example: `assert_eq!(f(arguments), value);`, `assert!(f(arguments));` "
                         "or `assert f(arguments) == value`; repeat")
    ap.add_argument("--edition", choices=EDITIONS, default="2021", help="the Rust edition the file is written in")
    ap.add_argument("--whole", type=int, default=5, help="whole answers asked for first (0: write the specification first)")
    ap.add_argument("--specs", type=int, default=3, help="specifications asked for")
    ap.add_argument("--answers", type=int, default=3, help="bodies asked for a specification")
    ap.add_argument("--ask-again", type=verify_py.times, default=0, metavar="N",
                    help="when nothing is shown: hand each reply the parser or the well-formed check refused back to "
                         "the model with what was said of it, at most N times (0: never)")
    ap.add_argument("--jobs", type=int, default=2, help="provers at once")
    ap.add_argument("--reference", action="store_true",
                    help="the writer has never seen t: put the language's reference before each question")
    ap.add_argument("--max-new", type=int, default=1024, help="tokens an answer may take")
    ap.add_argument("--save-t", type=Path, metavar="FILE", help="write the proved t program here")
    ap.add_argument("--save-python", type=Path, metavar="FILE", help="write the tested Python translation of the proved t program here")
    ap.add_argument("--certificate", type=Path, metavar="FILE", help="not built for a Rust file yet")
    ap.add_argument("--json", type=Path)
    a = ap.parse_args(argv)
    if a.certificate:
        print("verify: a certificate for a Rust file is not built yet; nothing was written", file=sys.stderr)
        return 2
    try:
        source = a.file.read_text(encoding="utf-8-sig")         # rustc takes the mark some editors put first off too
    except OSError as error:
        raise SystemExit(f"verify: cannot read {a.file}: {error.strerror}")
    except UnicodeDecodeError:
        raise SystemExit(f"verify: {a.file} is not UTF-8 text")
    try:
        function = rust_read.read_function(source, a.fn)
    except rust_read.Refused as refused:
        raise SystemExit(f"verify: {refused}")
    with _subject(function, a.edition) as subject:
        try:
            tests, from_file, unused = _examples(a, source, function, subject)
            entry, drawn = verify_py.entry_for(function, tests, subject=subject)
        except verify_py.Refused as refused:
            raise SystemExit(f"verify: {refused}")
        student = python_beside.api_decode("openai", [a.student], a.student_name)
        r = verify_py.verify(entry, function, python_beside.referenced(student) if a.reference else student, a.specs,
                             a.answers, max_new=a.max_new, jobs=a.jobs, whole=a.whole, subject=subject, again=a.ask_again,
                             reader=lambda: reader_body.read(source, function["fn"]))
    r["rustc"] = subject.rustc
    if from_file:
        print("\n".join(["No example was given, so these were taken from the file's own tests:"]
                        + ["  " + line for line in from_file]))
        if unused:
            print(f"{unused} assertion(s) in the file's tests did not hold when the file was run alone and were not used.")
        print()
    added = [] if drawn else [line for line in entry["rec"]["test_list"] if line not in [t.strip() for t in tests]]
    if added:
        print("\n".join(["One more example was taken from your function, on text that is not plain ASCII:"]
                        + ["  " + line for line in added]) + "\n")
    print(verify_py.render(r, drawn))
    print(f"\nCompiled alone with rustc {subject.rustc} as a debug build: overflow checks and debug assertions on.")
    if a.json:
        a.json.write_text(json.dumps(r, indent=1, default=str) + "\n", encoding="utf-8")
    shown = r["shown"] or {}
    if a.save_t and shown:
        a.save_t.write_text(shown["program"].rstrip() + "\n", encoding="utf-8")
        print(f"\nt program written to {a.save_t}")
    if a.save_python:
        python = (shown.get("python") or {}).get("source")
        if python:
            a.save_python.write_text(python if python.endswith("\n") else python + "\n", encoding="utf-8")
            print(f"\nTested Python translation of the proved t program written to {a.save_python}")
        else:
            print(f"\nNothing written to {a.save_python}: no tested Python translation is available.", file=sys.stderr)
    return 0 if r["shown"] else 1


if __name__ == "__main__":                                      # pragma: no cover
    raise SystemExit(main())
