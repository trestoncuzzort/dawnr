"""A person's Rust function as the subject the checks behind dawnr verify hold a t program against.

    with RustSubject(rust_read.read_function(source)) as subject:
        verify_py.verify(entry, function, student, subject=subject)

The function is compiled once with the caller of t/rust_harness.py and run in the sandbox (t/rust_sandbox.py), one
input at a time; its answer comes back as Python literal text and is read as that Python value
(typed_values.decode). Where the function gives no answer (a panic, an overflow, an `Err`, an argument its parameter
type cannot hold, the time limit) the input is not compared: the specification check reads it as an input the
function refuses, and the comparison sets it aside and counts it (verify_probes._compare_subject).

The examples include one text that is not ASCII, TEXT, wherever they come from (drawn from the function, the
person's own, the file's tests), because Rust's `len` counts bytes and t's counts characters: a function that
measures text shows which one it means on an example the model sees and every program must pass.

The comparison also asks for what is written in the file: its integers (`seeds`, rust_read.integer_seeds) and, for a
function that takes a text, its characters and texts (`texts`, rust_read.text_seeds), which t/text_seeds.py sets into
inputs. Without them a branch taken on a written character is compared on no input."""
from __future__ import annotations

import ast

import rust_read
import rust_sandbox
import spec_check
import to_python
import typed_values
import verify_probes

TEXT = "naïve"


def _texted(value):
    """The value with every text in it, at any depth, made TEXT."""
    if isinstance(value, str):
        return TEXT
    if isinstance(value, (list, tuple)):
        return type(value)(_texted(v) for v in value)
    return value


def _not_ascii(value) -> bool:
    """Whether a text in the value, at any depth, holds a character outside ASCII."""
    if isinstance(value, str):
        return not value.isascii()
    return isinstance(value, (list, tuple)) and any(_not_ascii(v) for v in value)


def _takes_text(function: dict) -> bool:
    return any("str" in kind for kind in function["kinds"])


def _listed(value):
    """Every tuple inside a value made a list, as JSON carries a Python function's answer on the Python route."""
    if isinstance(value, (list, tuple)):
        return [_listed(v) for v in value]
    return value


def _example(line: str, fn: str):
    """(arguments, expected value) of an `assert fn(ARGS) == VALUE` line with plain values, or None."""
    try:
        node = ast.parse(line.strip()).body[0]
    except (SyntaxError, IndexError, ValueError):
        return None
    test = getattr(node, "test", None)
    if not (isinstance(node, ast.Assert) and isinstance(test, ast.Compare) and len(test.ops) == 1
            and isinstance(test.ops[0], ast.Eq) and isinstance(test.left, ast.Call)
            and isinstance(test.left.func, ast.Name) and test.left.func.id == fn and not test.left.keywords):
        return None
    try:
        return [ast.literal_eval(a) for a in test.left.args], ast.literal_eval(test.comparators[0])
    except (ValueError, SyntaxError, TypeError, RecursionError):
        return None


class RustSubject:
    """One Rust function, compiled once, for the checks (the `subject` of t/verify_py.py and t/verify_probes.py)."""
    language, fence = "Rust", "rust"
    LoadError = rust_sandbox.LoadError
    NoAnswer = (rust_sandbox.CallError, rust_sandbox.CallTimeout)

    def __init__(self, function: dict, edition: str = "2021", per_call: int = 3):
        self.function, self.per_call = function, per_call
        self.adapters = list(function["rust"]["adapters"])
        self._build = rust_sandbox.Build(function["code"], function, edition)
        self.rustc = self._build.version
        self._calls = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def answer(self, args: list) -> object:
        """The function's answer as a Python value; raises one of NoAnswer where it gives none."""
        if self._calls is None:
            self._calls = self._build.session(self.per_call)
        value = typed_values.decode(self._calls.call(list(args)))
        if value is typed_values.NO_VALUE:
            raise rust_sandbox.CallError("an answer with no value")
        return value

    def more_inputs(self, function: dict, inputs: list[tuple]) -> list[tuple]:
        """The drawn inputs with one more, third, when a parameter holds text at any depth: the first input that holds
        a text, with TEXT in place of every text in it."""
        if not _takes_text(function):
            return list(inputs)
        for x in inputs:
            extra = tuple(_texted(v) for v in x)
            if extra != tuple(x):
                return [*inputs[:2], extra, *[y for y in inputs[2:] if y != extra]]
        return list(inputs)

    def more_examples(self, function: dict, tests: list[str]) -> list[str]:
        """The examples, with one more taken from the function when a parameter holds text and no example's arguments
        hold a text outside ASCII: the first example that holds a text, with TEXT in place of every text in it, and the
        function's answer there. Unchanged when the function gives no answer there."""
        fn = function["fn"]
        read = [r for r in (_example(t, fn) for t in tests) if r is not None]
        if not _takes_text(function) or any(_not_ascii(args) for args, _ in read):
            return list(tests)
        for args, _ in read:
            extra = [_texted(a) for a in args]
            if extra == args:
                continue
            try:
                value = self.answer(extra)
            except self.NoAnswer:
                return list(tests)
            return [*tests, f"assert {fn}({', '.join(repr(a) for a in extra)}) == {value!r}"]
        return list(tests)

    def run_examples(self, asserts: list[str]) -> dict:
        """py_sandbox.run_tests's shape for `assert f(ARGS) == VALUE` lines; a line of another form, or no answer,
        is "error"."""
        verdicts = []
        for line in asserts:
            read = _example(line, self.function["fn"])
            if read is None:
                verdicts.append("error")
                continue
            args, expected = read
            try:
                got = self.answer(args)
            except self.NoAnswer:
                verdicts.append("error")
                continue
            verdicts.append("pass" if to_python._t_same(got, expected) else "fail")
        return {"status": "ran", "verdicts": verdicts, "all_pass": bool(verdicts) and all(v == "pass" for v in verdicts)}

    def session(self, entry: dict) -> tuple:
        """(a session to close, the oracle spec_check calls): the answer as a value, a list for every tuple when the
        entry was not typed, typed_values.NO_VALUE for an answer with no value, spec_check.Timeout for the time limit;
        any other no-answer is raised as it is, which the check reads as an input the function refuses."""
        calls = self._build.session(self.per_call)
        typed = typed_values.entry_is_typed(entry)

        def oracle(*args):
            try:
                text = calls.call(list(args))
            except rust_sandbox.CallTimeout:
                raise spec_check.Timeout() from None
            value = typed_values.decode(text)
            if value is typed_values.NO_VALUE or typed:
                return value
            return _listed(value)
        return calls, oracle

    def run_rows(self, rows: list[dict]) -> list[str]:
        """Per row of the comparison: "pass" when the function answers the row's answer, "fail" when it answers
        another, "none" when it gives no answer."""
        verdicts = []
        for row in rows:
            try:
                got = self.answer(verify_probes.unpack(row["args"]))
            except self.NoAnswer:
                verdicts.append("none")
                continue
            verdicts.append("pass" if to_python._t_same(got, verify_probes.unpack(row["answer"])) else "fail")
        return verdicts

    def seeds(self, src: str, fn: str) -> tuple:
        return rust_read.integer_seeds(src, fn)

    def texts(self, src: str, fn: str) -> tuple:
        return rust_read.text_seeds(src, fn)

    def close(self) -> None:
        if self._calls is not None:
            self._calls.close()
            self._calls = None
        self._build.close()
