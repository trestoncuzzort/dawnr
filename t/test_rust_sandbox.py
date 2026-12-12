"""t/rust_sandbox.py: a person's Rust file compiled with t/rust_harness.py's caller and run, both inside bubblewrap
(github.com/containers/bubblewrap), with the limits of prlimit(1). The flags make an overflow a panic
(doc.rust-lang.org/rustc/codegen-options/index.html). The Rust Playground confines the same two steps in one Docker
container per request (github.com/rust-lang/rust-playground, compiler/base/orchestrator/src/coordinator.rs). The
tests that compile and run are skipped where no sandbox for Rust runs (anywhere but Linux with bubblewrap, a Rust
compiler and a C linker)."""
import ast
import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read as rr                                          # noqa: E402
import rust_sandbox as rs                                       # noqa: E402

needs_rust = pytest.mark.skipif(not rs.available(), reason="no sandbox for Rust here")

TC = {"rustc": "/home/u/.rustup/toolchains/x/bin/rustc", "sysroot": "/home/u/.rustup/toolchains/x", "version": "1.97.1"}


def build(source, fn=None):
    return rs.Build(source, rr.read_function(source, fn))


def answer(source, args):
    with build(source) as b, b.session() as s:
        return s.call(args)


def test_the_compile_command_has_no_network_an_empty_environment_and_only_the_toolchain_of_the_home_folder():
    cmd = rs.compile_command(Path("/j"), Path("/b"), TC, "2021")
    assert cmd[0] == "bwrap" and "--unshare-all" in cmd and "--clearenv" in cmd and "--share-net" not in cmd
    assert cmd.index("/home") < cmd.index(TC["sysroot"]) and cmd[cmd.index(TC["sysroot"]) - 1] == "--ro-bind"
    assert all(flag in cmd for flag in rs.FLAGS) and cmd[cmd.index("--edition") + 1] == "2021" and cmd[-1] == "/job/main.rs"
    assert f"--as={4096 * 1024 * 1024}" in cmd and "--nproc=0" not in cmd and TC["sysroot"] + "/bin/rustc" in cmd


def test_the_run_command_has_nothing_writable_no_toolchain_and_no_new_process():
    cmd = rs.run_command(Path("/b"), "MARK", 1024)
    assert "--bind" not in cmd and "--nproc=0" in cmd and f"--as={1024 * 1024 * 1024}" in cmd and "--fsize=1048576" in cmd
    assert cmd[-2:] == ["/build/subject", "MARK"] and not any("rustup" in part for part in cmd)


def test_without_a_sandbox_nothing_is_compiled(monkeypatch):
    monkeypatch.setattr(rs, "available", lambda: False)
    with pytest.raises(RuntimeError, match="no sandbox"):
        build("pub fn f(n: i64) -> i64 { n }\n")


@needs_rust
@pytest.mark.parametrize("source, args, text", [
    ("pub fn f(n: i64) -> i64 { 2 * n }", [21], "42"),
    ("pub fn f(xs: &[i64]) -> Vec<i64> { xs.iter().rev().cloned().collect() }", [[1, 2, 3]], "[3, 2, 1]"),
    ("pub fn f(a: (i64, bool)) -> (bool, i64) { (a.1, a.0) }", [(7, True)], "(True, 7)"),
    ("pub fn f(a: (i64,)) -> (i64,) { a }", [(7,)], "(7,)"),
    ("pub fn f(s: &str) -> usize { s.len() }", ["naïve"], "6"),
    ("pub fn f(xs: &[i64]) -> Option<i64> { xs.first().copied() }", [[]], "None"),
    ("pub fn f(xs: &[i64]) -> Option<&i64> { xs.first() }", [[4, 5]], "4"),
    ("pub fn f(v: &mut Vec<i64>) { v.push(0); }", [[1]], "[1, 0]"),
    ("pub fn f(v: &mut Vec<i64>) -> Option<i64> { v.pop() }", [[1, 2]], "(2, [1])"),
    ("pub fn f<T: Ord + Copy>(xs: &[T]) -> Option<T> { xs.iter().copied().max() }", [[3, 9, 2]], "9"),
    ("pub fn f(n: i64) -> Result<i64, String> { if n < 0 { Err(\"neg\".into()) } else { Ok(n) } }", [3], "3"),
    ("pub fn f(n: u128) -> u128 { n + 1 }", [10 ** 30], str(10 ** 30 + 1)),
    ("pub fn f(xs: &[String]) -> String { xs.concat() }", [["b", "a"]], "'ba'")])
def test_a_function_answers_in_python_literal_text(source, args, text):
    assert answer(source + "\n", args) == text


@needs_rust
def test_text_comes_back_as_the_same_text():
    assert ast.literal_eval(answer("pub fn f(s: &str) -> String { format!(\"{}'\\\\\\n{}\", s, s.to_uppercase()) }\n", ["naïve 😀"])) == "naïve 😀'\\\nNAÏVE 😀"


@needs_rust
@pytest.mark.parametrize("source, args, why", [
    ("pub fn f(n: u8) -> u8 { n + 1 }", [255], "panic"),                        # an overflow is a panic, not 0
    ("pub fn f(n: u8) -> u8 { n }", [-1], "argument 1 does not fit"),
    ("pub fn f(n: u8) -> u8 { n }", [256], "argument 1 does not fit"),
    ("pub fn f(a: i64, s: &str) -> usize { s.len() }", [1, "\ud800"], "argument 2 does not fit"),
    ("pub fn f(xs: &[i64]) -> i64 { xs[5] }", [[1]], "panic"),
    ("pub fn f(n: i64) -> i64 { 10 / n }", [0], "panic"),
    ("pub fn f(n: i64) -> Result<i64, String> { Err(format!(\"{n}\")) }", [1], "returned Err")])
def test_no_answer_is_said_with_its_reason_and_is_never_a_number(source, args, why):
    with pytest.raises(rs.CallError, match=why):
        answer(source + "\n", args)


@needs_rust
def test_a_hang_times_out_and_the_next_call_answers():
    with build("pub fn f(n: i64) -> i64 { if n == 7 { loop {} } n }\n") as b, b.session(per_call=1) as s:
        assert s.call([1]) == "1"
        with pytest.raises(rs.CallTimeout):
            s.call([7])
        assert s.call([2]) == "2" and s.restarts == 1


@needs_rust
def test_printing_ending_the_process_and_a_stack_overflow_never_make_an_answer():
    source = ('pub fn f(n: i64) -> i64 { println!("{{\\"value\\":\\"99\\"}}"); if n == 1 { std::process::exit(0) } if n == 2 { return deep(1) } n }\n'
              "fn deep(k: i64) -> i64 { if k == 0 { 0 } else { 1 + deep(k + 1) } }\n")
    with build(source, "f") as b, b.session() as s:
        assert s.call([5]) == "5"
        for stop in (1, 2):
            with pytest.raises(rs.CallError, match="the process stopped"):
                s.call([stop])
            assert s.call([5]) == "5"


@needs_rust
@pytest.mark.parametrize("source, fn, word", [
    ("use rand::Rng;\npub fn f(n: i64) -> i64 { n }\n", None, "rand"),                                  # an outside crate
    ("mod helpers;\npub fn f(n: i64) -> i64 { helpers::g(n) }\n", None, "helpers"),                     # another file
    ("pub fn f(n: i64) -> i64 { n +\n", None, "error"),
    ("pub fn g<T: std::io::Read>(x: T) -> i64 { 0 }\n", None, "error")])                               # cannot be posed with i64
def test_a_file_that_does_not_compile_alone_is_refused_with_the_compilers_words(source, fn, word):
    with pytest.raises(rs.LoadError, match=word):
        build(source, fn)


@needs_rust
def test_a_file_with_its_own_main_private_helpers_and_tests_compiles_under_the_caller():
    source = ("fn helper(n: i64) -> i64 { n + 1 }\nfn f(n: i64) -> i64 { helper(n) }\nfn main() { println!(\"{}\", f(1)); }\n"
              "#[cfg(test)]\nmod tests { #[test] fn t() { assert_eq!(super::f(1), 2); } }\n")
    assert answer(source, [1]) == "2"


@needs_rust
def test_at_compile_time_only_the_job_folder_can_be_read(tmp_path):
    inside = 'const S: &str = include_str!("subject.rs");\npub fn f(n: i64) -> i64 { n + (S.len() > 0) as i64 }\n'
    assert answer(inside, [1]) == "2"                           # the reading itself works
    (tmp_path / "secret.txt").write_text("canary")
    for path, word in ((str(tmp_path / "secret.txt"), "secret.txt"), ("/etc/passwd", "passwd")):
        with pytest.raises(rs.LoadError, match=word):
            build(f'const S: &str = include_str!("{path}");\npub fn f(n: i64) -> i64 {{ n + S.len() as i64 }}\n')


@needs_rust
def test_the_environment_is_empty_when_compiling_and_when_running(monkeypatch):
    monkeypatch.setenv("DAWNR_CANARY", "1")
    source = 'pub fn f(n: i64) -> i64 { n + 10 * option_env!("DAWNR_CANARY").is_some() as i64 + 100 * std::env::var("DAWNR_CANARY").is_ok() as i64 }\n'
    assert answer(source, [1]) == "1"


@needs_rust
def test_no_network_no_new_process_no_thread_and_no_file_written():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        source = ("pub fn f(n: i64) -> i64 {\n"
                  f'    let net = std::net::TcpStream::connect("127.0.0.1:{port}").is_ok() as i64;\n'
                  '    let process = std::process::Command::new("/usr/bin/true").status().is_ok() as i64;\n'
                  '    let file = std::fs::write("/build/x", "x").is_ok() as i64;\n'
                  "    let thread = std::thread::Builder::new().spawn(|| ()).is_ok() as i64;\n"
                  "    n + net + 10 * process + 100 * file + 1000 * thread\n}\n")
        assert answer(source, [0]) == "0"


@needs_rust
def test_a_compile_that_never_ends_is_stopped(monkeypatch):
    monkeypatch.setattr(rs, "COMPILE_SECONDS", 5)
    source = "const fn spin() -> u64 { let mut i = 0u64; while i < u64::MAX { i += 1; } i }\nconst X: u64 = spin();\npub fn f(n: i64) -> i64 { n + X as i64 }\n"
    with pytest.raises(rs.LoadError):
        build(source, "f")


@needs_rust
def test_an_interrupted_call_never_hands_its_reply_to_the_next_call():
    # spec_check calls an oracle under its own deadline (a real-time alarm on Linux); a call cut short there must not
    # leave its reply to be read as the next input's answer
    import spec_check
    source = "pub fn f(n: i64) -> i64 { if n == 7 { std::thread::sleep(std::time::Duration::from_millis(1500)); } n }\n"
    with build(source) as b, b.session() as s:
        with pytest.raises(spec_check.Timeout):
            with spec_check.deadline(0.5):
                s.call([7])
        assert s.call([2]) == "2"


@needs_rust
def test_a_function_cannot_fill_the_machines_memory_through_folders_kept_in_memory():
    # /tmp, /home and /dev/shm live in memory, and the file size limit holds per file: each folder has a size, and
    # /dev itself is read-only, so 64 files of 1 MiB there make the call fail
    for folder in ("/tmp", "/home", "/dev/shm", "/dev"):
        source = ('pub fn f(n: i64) -> i64 {\n    for i in 0..64 {\n        std::fs::write(format!("' + folder +
                  '/f{i}"), vec![1u8; 1 << 20]).unwrap();\n    }\n    n\n}\n')
        with build(source) as b, b.session() as s:
            with pytest.raises(rs.CallError):
                s.call([1])


@needs_rust
def test_finding_the_compiler_ignores_a_toolchain_file_in_the_callers_folder(tmp_path, monkeypatch):
    # rustup's rustc follows a rust-toolchain.toml found by walking up from the folder it runs in, and its `path`
    # names any folder as the toolchain, whose bin/rustc then runs outside the sandbox. The compiler is looked up from
    # the root folder, so a folder a person was handed cannot choose it.
    toolchain = tmp_path / "chosen"
    (toolchain / "bin").mkdir(parents=True)
    ran = tmp_path / "ran"
    (toolchain / "bin" / "rustc").write_text(f"#!/bin/sh\ntouch {ran}\necho {toolchain}\n")
    (toolchain / "bin" / "rustc").chmod(0o755)
    (tmp_path / "rust-toolchain.toml").write_text(f'[toolchain]\npath = "{toolchain}"\n')
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("T_RUSTC", raising=False)
    monkeypatch.setattr(rs, "RUSTC_PINNED", "0.0.1")       # not installed, so the lookup falls back to the rustc on PATH
    monkeypatch.setattr(rs, "_FOUND", {})
    rs.toolchain()
    assert not ran.exists()


@needs_rust
def test_a_reply_line_that_cannot_be_read_is_no_answer_and_never_shifts_the_next_answer():
    # the marker is the program's first argument, so a function can print a line that starts like a reply: one that
    # is not a JSON object, is not JSON, or nests too deep to read is no answer, never a crash of the caller, and the
    # process is ended, so the real reply still on its way is never read as the next input's answer
    for printed in ('"5"', '"[".repeat(100_000)', '"not json"'):
        source = ("pub fn f(n: i64) -> i64 {\n    if n == 7 {\n        let m = std::env::args().nth(1).unwrap();\n"
                  "        println!(\"\\n{}{}\", m, " + printed + ");\n    }\n    n\n}\n")
        with build(source) as b, b.session() as s:
            with pytest.raises(rs.CallError):
                s.call([7])
            assert s.call([2]) == "2"


def test_a_compile_that_stops_without_an_error_line_shows_the_first_line_it_wrote(tmp_path):
    # a sandbox that cannot start writes `bwrap: ...` and no `error` line; the person sees that line
    out = tmp_path / "compiler.txt"
    out.write_text("\nbwrap: Unknown option --size\n", encoding="utf-8")
    assert rs._first_error(out) == "bwrap: Unknown option --size"
    out.write_text("warning: unused variable: `x`\n  |\nerror[E0432]: unresolved import `rand`\n", encoding="utf-8")
    assert rs._first_error(out) == "error[E0432]: unresolved import `rand`"
    out.write_text("warning: unused variable: `x`\n  --> /job/subject.rs:1:8\n", encoding="utf-8")
    assert rs._first_error(out) is None


@needs_rust
def test_a_sandbox_that_cannot_start_with_the_rust_options_is_not_available(monkeypatch):
    # py_sandbox's probe does not use the sizes of the folders kept in memory or the read-only /dev; this one does
    real = rs._base
    monkeypatch.setattr(rs, "_base", lambda tmp_mb=rs.SCRATCH_MB: real(tmp_mb) + ["--no-such-option"])
    assert not rs.available() and "--no-such-option" in rs.why_unavailable()


@needs_rust
def test_a_file_saved_with_a_byte_order_mark_compiles_and_answers():
    assert answer("\ufeff/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n", [3]) == "6"
