"""t/rust_sandbox.py: a person's Rust file compiled with t/rust_harness.py's caller and run, both inside bubblewrap
(github.com/containers/bubblewrap), with the limits of prlimit(1). The flags make an overflow a panic
(doc.rust-lang.org/rustc/codegen-options/index.html). The Rust Playground confines the same two steps in one Docker
container per request (github.com/rust-lang/rust-playground, compiler/base/orchestrator/src/coordinator.rs). The
tests that compile and run are skipped where no sandbox for Rust runs (anywhere but Linux with bubblewrap, a Rust
compiler and a C linker)."""
import ast
import os
import re
import socket
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import rust_read as rr                                          # noqa: E402
import rust_sandbox as rs                                       # noqa: E402

needs_rust = pytest.mark.skipif(not rs.available(), reason="no sandbox for Rust here")

TC = {"rustc": "/home/u/.rustup/toolchains/x/bin/rustc", "sysroot": "/home/u/.rustup/toolchains/x", "version": "1.97.1"}
FD = 9                                                          # the commands only name the filter's descriptor
ALLOW, EPERM, KILL = 0x7FFF0000, 0x00050001, 0x80000000         # SECCOMP_RET_ALLOW, _ERRNO | EPERM, _KILL_PROCESS (linux/seccomp.h)
X86_64, AARCH64 = 0xC000003E, 0xC00000B7                        # AUDIT_ARCH_X86_64, AUDIT_ARCH_AARCH64 (linux/audit.h)


def build(source, fn=None):
    return rs.Build(source, rr.read_function(source, fn))


def answer(source, args, fn=None):
    with build(source, fn) as b, b.session() as s:
        return s.call(args)


def test_the_compile_command_has_no_network_an_empty_environment_and_only_the_toolchain_of_the_home_folder():
    cmd = rs.compile_command(Path("/j"), Path("/b"), TC, "2021", FD)
    assert cmd[0] == "bwrap" and "--unshare-all" in cmd and "--clearenv" in cmd and "--share-net" not in cmd
    assert cmd.index("/home") < cmd.index(TC["sysroot"]) and cmd[cmd.index(TC["sysroot"]) - 1] == "--ro-bind"
    assert all(flag in cmd for flag in rs.FLAGS) and cmd[cmd.index("--edition") + 1] == "2021" and cmd[-1] == "/job/main.rs"
    assert f"--as={4096 * 1024 * 1024}" in cmd and "--nproc=0" not in cmd and TC["sysroot"] + "/bin/rustc" in cmd


def test_the_run_command_has_nothing_writable_no_toolchain_and_no_new_process():
    cmd = rs.run_command(Path("/b"), "MARK", 1024, FD)
    assert "--bind" not in cmd and "--nproc=0" in cmd and f"--as={1024 * 1024 * 1024}" in cmd and "--fsize=1048576" in cmd
    assert cmd[-2:] == ["/build/subject", "MARK"] and not any("rustup" in part for part in cmd)


def test_both_commands_allow_no_user_namespace_inside_load_the_filter_and_seal_the_root_folder_last():
    for cmd in (rs.compile_command(Path("/j"), Path("/b"), TC, "2021", FD), rs.run_command(Path("/b"), "MARK", 1024, FD)):
        options = cmd[:cmd.index(rs.PRLIMIT)]
        assert "--unshare-user" in options and "--disable-userns" in options
        assert options[options.index("--seccomp") + 1] == str(FD)
        # the root folder is made read-only once every folder is mounted on it: a later mount would need a new folder
        # there, so nothing follows but the folder to start in, which is already made
        seal = next(i for i in range(len(options) - 1) if options[i:i + 2] == ["--remount-ro", "/"])
        assert options[seal + 2:] in (["--chdir", "/build"], ["--chdir", "/tmp"])


def verdict(program, arch, number):
    """What the kernel answers one call with: the filter run by hand over struct seccomp_data, which holds the call's
    number at byte 0 and the processor's table at byte 4 (docs.kernel.org/userspace-api/seccomp_filter.html)."""
    steps = [struct.unpack("=HBBI", program[i:i + 8]) for i in range(0, len(program), 8)]
    at, held = 0, 0
    while True:
        code, yes, no, k = steps[at]
        if code == 0x20:                                        # load the 32-bit word at byte k
            held, at = {0: number, 4: arch}[k], at + 1
        elif code == 0x15:                                      # jump if equal to k
            at += 1 + (yes if held == k else no)
        elif code == 0x35:                                      # jump if k or more
            at += 1 + (yes if held >= k else no)
        else:
            assert code == 0x06                                 # answer k
            return k


def test_the_filter_refuses_a_socket_and_io_uring_and_lets_every_other_call_through():
    # socket, connect, io_uring_setup; then read, write, socketpair, execve, openat and the numbers beside the refused
    for machine, arch, refused, allowed in (
            ("x86_64", X86_64, (41, 42, 425), (0, 1, 53, 59, 257, 40, 43, 424, 426, 0x3FFFFFFF)),
            ("aarch64", AARCH64, (198, 203, 425), (63, 64, 199, 221, 56, 197, 202, 204, 424, 426))):
        program = rs.seccomp_filter(machine)
        assert len(program) % 8 == 0 and len(program) <= 104
        assert [verdict(program, arch, number) for number in refused] == [EPERM] * 3
        assert [verdict(program, arch, number) for number in allowed] == [ALLOW] * 10
    assert len(rs.seccomp_filter("x86_64")) == 104                           # the longer of the two
    assert verdict(rs.seccomp_filter("x86_64"), X86_64, 0x40000000) == EPERM         # the x32 table's first number
    assert verdict(rs.seccomp_filter("x86_64"), AARCH64, 0) == KILL          # a call made through another processor's table
    assert verdict(rs.seccomp_filter("aarch64"), X86_64, 63) == KILL
    assert verdict(rs.seccomp_filter("x86_64"), X86_64, 0x40000000 | 41) == EPERM    # socket through the x32 table


def test_the_programs_filter_also_refuses_the_calls_that_make_a_process_or_a_thread():
    # clone, fork, vfork, clone3 (the generic table has no fork or vfork); then execve, exit, wait4 and the numbers
    # beside the refused, which go through
    for machine, arch, makers, allowed in (
            ("x86_64", X86_64, (56, 57, 58, 435), (59, 60, 61, 55, 434, 436)),
            ("aarch64", AARCH64, (220, 435), (221, 93, 260, 219, 434, 436))):
        assert tuple(rs.MAKERS[machine].values()) == makers
        program = rs.seccomp_filter(machine, run=True)
        assert len(program) % 8 == 0 and len(program) <= 168
        assert [verdict(program, arch, number) for number in makers] == [EPERM] * len(makers)
        assert [verdict(program, arch, number) for number in allowed] == [ALLOW] * 6
        assert [verdict(program, arch, number) for number in rs.REFUSED[machine].values()] == [EPERM] * 3
        # the compiler's filter lets them through: rustc starts threads and runs the C linker
        assert [verdict(rs.seccomp_filter(machine), arch, number) for number in makers] == [ALLOW] * len(makers)
    assert len(rs.seccomp_filter("x86_64", run=True)) == 168                 # the longer of the two: 21 steps of 8
    assert set(rs.MAKERS["x86_64"]) == {"clone", "fork", "vfork", "clone3"} and set(rs.MAKERS["aarch64"]) == {"clone", "clone3"}
    assert verdict(rs.seccomp_filter("x86_64", run=True), X86_64, 0x40000000 | 56) == EPERM     # clone through the x32 table
    assert verdict(rs.seccomp_filter("aarch64", run=True), X86_64, 220) == KILL
    assert rs.seccomp_filter("riscv64", run=True) is None


HEADERS = {"x86_64": ("/usr/include/x86_64-linux-gnu/asm/unistd_64.h", "/usr/include/asm/unistd_64.h"),
           "aarch64": ("/usr/include/asm-generic/unistd.h",)}


@pytest.mark.skipif(not any(Path(h).exists() for hs in HEADERS.values() for h in hs), reason="no kernel headers here")
def test_the_calls_that_make_a_process_or_a_thread_have_the_numbers_of_the_kernel_headers():
    for machine, headers in HEADERS.items():
        for header in filter(os.path.exists, headers):
            numbers = dict(re.findall(r"^#define __NR_(\w+) (\d+)$", Path(header).read_text(encoding="utf-8"), re.M))
            assert rs.MAKERS[machine] == {name: int(numbers[name]) for name in rs.MAKERS[machine]}


@pytest.mark.skipif(rs.seccomp_filter() is None, reason="no filter for this processor")
def test_the_descriptor_holds_the_compilers_filter_or_the_programs():
    for run in (False, True):
        with rs._filter_fd(run) as fd:
            assert os.read(fd, 4096) == rs.seccomp_filter(run=run)


def test_a_processor_whose_calls_are_not_listed_gets_no_filter():
    assert rs.seccomp_filter("riscv64") is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="t/landlock_exec.py loads only on Linux")
def test_the_refused_calls_have_the_numbers_the_landlock_launcher_read_from_the_kernel_headers():
    import landlock_exec
    for machine, calls in rs.REFUSED.items():
        assert rs.ARCH[machine] == landlock_exec.ARCH[machine]
        assert calls == {name: landlock_exec.NR[machine][name] for name in calls}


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
@pytest.mark.parametrize("source, args, shown", [
    ("fn helper(x: i64) -> i64 { x + 1 }\npub fn f(x: i64) -> i64 { crate::helper(x) }\n", [1], "2"),
    ("pub mod inner { pub fn g(x: i64) -> i64 { crate::top(x) } }\nfn top(x: i64) -> i64 { x * 2 }\nuse crate::inner::g;\npub fn f(x: i64) -> i64 { g(x) }\n", [4], "8"),
    ("macro_rules! twice { ($e:expr) => { $crate::helper($e) * 2 } }\nfn helper(x: i64) -> i64 { x }\npub fn f(x: i64) -> i64 { twice!(x) }\n", [4], "8"),
    ("#[macro_export]\nmacro_rules! one { () => { 1 } }\npub fn f(x: i64) -> i64 { x + crate::one!() }\n", [4], "5"),
    ("pub fn f(s: &'static str) -> usize { s.len() }\n", ["abc"], "3"),
    ("pub fn f(v: &'static [i64]) -> i64 { v[0] }\n", [[7, 8]], "7"),
    ("pub fn f(v: &'static Vec<i64>) -> i64 { v[1] }\n", [[7, 8]], "8")])
def test_a_file_that_names_its_own_crate_or_a_static_reference_is_called(source, args, shown):
    assert answer(source, args, "f") == shown


@needs_rust
def test_a_function_named_with_a_raw_identifier_is_called():
    assert answer("pub fn r#type(x: i64) -> i64 { x + 1 }\n", [1]) == "2"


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
def test_the_filter_alone_keeps_the_program_from_a_new_process_and_a_thread(monkeypatch):
    # the limit on their number (RLIMIT_NPROC) is not applied to a process run as root (getrlimit(2)), where a
    # function was seen to start both; with the limit taken away here, any user's program stands as root's does
    real = rs.run_command
    monkeypatch.setattr(rs, "run_command", lambda *a: [part for part in real(*a) if part != "--nproc=0"])
    source = ("pub fn f(n: i64) -> i64 {\n"
              '    let process = std::process::Command::new("/usr/bin/true").status().is_ok() as i64;\n'
              "    let thread = std::thread::Builder::new().spawn(|| ()).is_ok() as i64;\n"
              "    n + process + 10 * thread\n}\n")
    with build(source, "f") as b, b.session() as s:
        assert "--nproc=0" not in rs.run_command(Path("/b"), "MARK", 1024, FD)
        assert s.call([0]) == "0" and s.call([5]) == "5"        # neither started, and the program goes on answering


@needs_rust
def test_no_socket_of_any_family_no_io_uring_and_no_user_namespace_of_its_own():
    # the network namespace is empty, but a socket, io_uring and a user namespace of the program's own each still reach
    # kernel code from inside it: the filter refuses the first two, bwrap --disable-userns the third
    source = ("pub fn f(n: i64) -> i64 {\n"
              '    extern "C" {\n        fn unshare(flags: i32) -> i32;\n        fn syscall(number: i64, ...) -> i64;\n    }\n'
              '    let udp = std::net::UdpSocket::bind("127.0.0.1:0").is_ok() as i64;\n'
              "    let unix = std::os::unix::net::UnixDatagram::unbound().is_ok() as i64;\n"
              "    let mut params = [0u8; 120];\n"
              "    let ring = (unsafe { syscall(425, 1u32, params.as_mut_ptr()) } >= 0) as i64;\n"
              "    let namespace = (unsafe { unshare(0x1000_0000) } == 0) as i64;\n"
              "    n + udp + 10 * unix + 100 * ring + 1000 * namespace\n}\n")
    with build(source, "f") as b, b.session() as s:
        assert s.call([0]) == "0"


@needs_rust
def test_a_processor_whose_calls_are_not_listed_has_no_sandbox(monkeypatch):
    monkeypatch.setattr(rs.platform, "machine", lambda: "riscv64")
    assert not rs.available() and "riscv64" in rs.why_unavailable()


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
    # /dev itself is read-only, so 64 files of 1 MiB there make the call fail. The root folder lives in memory too and
    # bwrap gives it no size: it is read-only, and with it /etc, a folder made on it.
    for folder in ("/tmp", "/home", "/dev/shm", "/dev", "/", "/etc"):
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
    # py_sandbox's probe does not use the sizes of the folders kept in memory, the read-only /dev, the filter or
    # --disable-userns; this one does
    real = rs._base
    monkeypatch.setattr(rs, "_base", lambda fd, tmp_mb=rs.SCRATCH_MB: real(fd, tmp_mb) + ["--no-such-option"])
    assert not rs.available() and "--no-such-option" in rs.why_unavailable()
    assert "0.8.0" not in rs.why_unavailable()                  # the word about the version is for --disable-userns alone


@pytest.mark.skipif(rs.seccomp_filter() is None, reason="no filter for this processor")
def test_a_bubblewrap_too_old_to_forbid_user_namespaces_is_told_which_version_is_needed(monkeypatch):
    # no machine here carries a bubblewrap older than 0.8.0, so its words are stood in for
    class Stopped:
        returncode, stderr = 1, b"bwrap: Unknown option --disable-userns\n"
    monkeypatch.setattr(rs.subprocess, "run", lambda *a, **k: Stopped())
    said = rs._starts()
    assert "bwrap: Unknown option --disable-userns" in said and "0.8.0 or newer" in said


@needs_rust
def test_a_file_saved_with_a_byte_order_mark_compiles_and_answers():
    assert answer("\ufeff/// Twice the number.\npub fn double(n: i64) -> i64 {\n    2 * n\n}\n", [3]) == "6"
