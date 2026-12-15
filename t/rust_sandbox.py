"""Compile a person's Rust file with t/rust_harness.py's caller, and run it, both inside bubblewrap.

    with rust_sandbox.Build(source, rust_read.read_function(source)) as b, b.session() as s:
        s.call([12, 18])        # -> "6" | CallError | CallTimeout

Two sandboxes, each bwrap (github.com/containers/bubblewrap) with every namespace new (so no network), an
empty environment, an empty /tmp and /home, and /usr, /lib, /lib64, /bin and /etc/alternatives read-only:

- Compiling: the toolchain's own folder read-only (it lives under the home folder, which is otherwise empty
  inside), the job folder read-only at /job and the build folder writable at /build. rustc runs under prlimit(1)
  with COMPILE_MEMORY_MB of address space, files up to 1 GiB, no core file, and is stopped after COMPILE_SECONDS.
- Running: the build folder read-only at /build, no toolchain, and nothing that takes a file but the empty /tmp,
  /home and /dev/shm, each of a fixed size. The program runs under prlimit with memory_mb of address space, files
  up to 1 MiB and no core file, and it starts no process and no thread: its filter refuses the calls that make
  one, and RLIMIT_NPROC 0 stands beside that (below).

Three things hold in both. Each was added after a program was seen to do the opposite inside the sandbox as it
stood before (Linux 7.0, bubblewrap 0.9.0, 2026-12-14; t/test_rust_sandbox.py keeps the three looks as tests):

- The root folder is read-only once everything is mounted on it (--remount-ro /, the last mount option). It is
  itself kept in memory and bwrap gives it no size, so the sizes of /tmp, /home and /dev/shm did not keep 64 files
  of 1 MiB from being written beside them.
- No user namespace can be made inside (--unshare-user --disable-userns: bubblewrap 0.8.0 and newer, and never a
  setuid bwrap). A program that makes one holds every capability within it
  (man7.org/linux/man-pages/man7/user_namespaces.7.html), and with them reaches kernel code that a program
  without capabilities does not.
- A seccomp filter (--seccomp; docs.kernel.org/userspace-api/seccomp_filter.html) answers socket(2), connect(2)
  and io_uring_setup(2) with EPERM, kills a call made through another processor's table, and refuses the x32
  table. The network namespace is empty, but a netlink, unix or vsock socket could still be opened in it, and
  so could an io_uring.

One more thing holds for the program alone, added the same way after a look on a second machine, where the tests
run as root (Linux 6.18 under WSL 2, bubblewrap 0.9.0, 2026-12-14; a test keeps the look):

- The program's filter also answers clone(2), fork(2), vfork(2) and clone3(2) with EPERM. RLIMIT_NPROC 0 was all
  that stood between the program and a new process or thread, and the kernel does not apply that limit to a
  process run with real user ID 0, or one that holds CAP_SYS_ADMIN or CAP_SYS_RESOURCE
  (man7.org/linux/man-pages/man2/getrlimit.2.html). Run as root, as in most containers, a function started both.
  The limit is kept: for any other user both now refuse. The compiler's filter is without the four calls, since
  rustc starts threads and runs the C linker.

The two options and the filter's three calls are those of the bubblewrap plan in the Beneficial AI Foundation's
formal-verification-skills (github.com/Beneficial-AI-Foundation/formal-verification-skills,
scripts/fvs-probe-linux.mjs), written here from bubblewrap's and the kernel's own pages.

The flags make an overflow a panic (-C overflow-checks=on) and a panic an unwinding one, which the caller turns
into "no answer" (doc.rust-lang.org/rustc/codegen-options/index.html). Lints are capped at allow, so a lint that
rustc denies by default (an overflow it can see at compile time, say) does not refuse the file; the overflow is
a panic when the function runs.

The Rust Playground (github.com/rust-lang/rust-playground, compiler/base/orchestrator/src/coordinator.rs) runs
both steps in one Docker container per request, with --net none, --cap-drop=ALL, 512 MB of memory (640 MB with
swap) and at most 512 processes. This sandbox differs: its filter refuses three calls, and for the program the
calls that make a process or a thread, where Docker's default profile refuses many more
(docs.docker.com/engine/security/seccomp), and it lets the terminal's ioctl calls through (bubblewrap's README:
without a filter for them, --new-session is what keeps a process from pushing keystrokes into the terminal, and
it is used); it limits address space rather than resident memory; the compiler alone may start processes (rustc
runs the C linker); and the program may start none, not even a thread.

120 seconds and 4096 MB for the compiler are this module's own numbers, not measured ones."""
from __future__ import annotations

import contextlib
import json
import os
import platform
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import time
import uuid
from pathlib import Path

import check_scratch
import py_sandbox
import rust_harness

RUSTC_PINNED = "1.97.1"
COMPILE_SECONDS, COMPILE_MEMORY_MB = 120, 4096
FLAGS = ["-C", "opt-level=0", "-C", "overflow-checks=on", "-C", "debug-assertions=on", "-C", "panic=unwind",
         "--cap-lints", "allow"]
PRLIMIT = "/usr/bin/prlimit"
REPLY_LIMIT = 8 << 20
SCRATCH_MB, COMPILE_TMP_MB = 16, 1024                          # each folder kept in memory; the compiler's /tmp
_SYSTEM = ("/usr", "/lib", "/lib64", "/bin", "/etc/alternatives")
_SEAL = ["--remount-ro", "/"]                                  # after the last mount: a later one needs a new folder on /
ARCH = {"x86_64": 0xC000003E, "aarch64": 0xC00000B7}           # AUDIT_ARCH_X86_64, AUDIT_ARCH_AARCH64 (linux/audit.h)
# the calls the filter refuses, by number (the kernel's arch/x86/entry/syscalls/syscall_64.tbl and
# include/uapi/asm-generic/unistd.h)
REFUSED = {"x86_64": {"socket": 41, "connect": 42, "io_uring_setup": 425},
           "aarch64": {"socket": 198, "connect": 203, "io_uring_setup": 425}}
# the calls that make a process or a thread, which the program's filter refuses as well (the same two tables; the
# generic one has no fork and no vfork)
MAKERS = {"x86_64": {"clone": 56, "fork": 57, "vfork": 58, "clone3": 435},
          "aarch64": {"clone": 220, "clone3": 435}}
_ALLOW, _EPERM, _KILL = 0x7FFF0000, 0x00050001, 0x80000000     # SECCOMP_RET_ALLOW, _ERRNO | EPERM, _KILL_PROCESS (linux/seccomp.h)
_FOUND: dict = {}
_GONE, _LONG, _BAD = object(), object(), object()


class CallTimeout(Exception):
    """No reply within the time for one call; the process was killed."""


class CallError(Exception):
    """No answer; str() says why: "panic", "returned Err", "argument N does not fit", "the process stopped"."""


class LoadError(Exception):
    """The file did not compile with the caller; str() is the compiler's first error line."""


def _ask(cmd: list[str]) -> str | None:
    """What a trusted program prints on no input, or None. It runs in the root folder: rustup's rustc follows a
    rust-toolchain.toml found by walking up from the folder it runs in, and that file's `path` can name any folder
    as the toolchain (rustup's user guide, "Overrides"), so the caller's folder must not choose what runs here."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=60, stdin=subprocess.DEVNULL,
                           cwd="/")
    except (OSError, subprocess.TimeoutExpired):
        return None
    return p.stdout.strip() if p.returncode == 0 else None


def toolchain() -> dict | None:
    """{"rustc", "sysroot", "version"} of the compiler used: T_RUSTC if set; else rustup's RUSTC_PINNED; else the
    rustc on the PATH. "rustc" is always SYSROOT/bin/rustc, the real binary: a rustup stand-in cannot run in an
    empty environment."""
    key = os.environ.get("T_RUSTC", "")
    if key in _FOUND:
        return _FOUND[key]
    rustc = key or None
    if rustc is None and shutil.which("rustup"):
        rustc = _ask(["rustup", "which", "--toolchain", RUSTC_PINNED, "rustc"])
    rustc = rustc or shutil.which("rustc")
    found = None
    sysroot = _ask([rustc, "--print", "sysroot"]) if rustc else None
    if sysroot:
        real = str(Path(sysroot) / "bin" / "rustc")
        version = re.match(r"rustc (\S+)", _ask([real, "--version"]) or "")
        if version:
            found = {"rustc": real, "sysroot": sysroot, "version": version.group(1)}
    _FOUND[key] = found
    return found


def _missing() -> str | None:
    if not sys.platform.startswith("linux"):
        return "Rust files are compiled and run only on Linux with bubblewrap for now"
    if py_sandbox.backend() != "bwrap":
        return "the Rust sandbox needs bubblewrap, and this machine is set to Landlock"
    if not py_sandbox.available():
        return py_sandbox.why_unavailable()
    if toolchain() is None:
        return "no Rust compiler was found (install rustup, or set T_RUSTC)"
    if shutil.which("cc", path="/usr/bin:/bin") is None:           # the compiler's PATH inside the sandbox
        return "no C linker (`cc`) was found (Debian/Ubuntu: sudo apt install build-essential)"
    if not Path(PRLIMIT).exists():
        return "`prlimit` (util-linux) was not found"
    if seccomp_filter() is None:
        return f"the Rust sandbox has no list of system-call numbers for this processor ({platform.machine()})"
    return _starts()


def _starts() -> str | None:
    """None when bubblewrap starts with every option this sandbox adds to py_sandbox's (the sizes of the folders kept in
    memory, the read-only /dev and root folder, no user namespace inside, the filter) and prlimit runs inside it;
    otherwise what stopped it. An older bubblewrap without --size or --disable-userns would otherwise fail each
    compile, and that would read as the person's file not compiling."""
    try:
        with _filter_fd() as fd:
            p = subprocess.run(_base(fd) + _SEAL + ["--chdir", "/", PRLIMIT, "--core=0", "--", "true"],
                               stdin=subprocess.DEVNULL, capture_output=True, timeout=30, pass_fds=(fd,))
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"bubblewrap did not start with the Rust sandbox's options ({error})"
    if p.returncode == 0:
        return None
    said = next((line.strip() for line in p.stderr.decode("utf-8", "replace").splitlines() if line.strip()),
                f"exit {p.returncode}")
    if "--disable-userns" in said:
        said += " (bubblewrap 0.8.0 or newer is needed, and not a setuid one)"
    return f"bubblewrap did not start with the Rust sandbox's options: {said}"


def available() -> bool:
    return _missing() is None


def why_unavailable() -> str:
    return _missing() or ""


def seccomp_filter(machine: str | None = None, run: bool = False) -> bytes | None:
    """The filter a sandbox loads (bwrap --seccomp): classic BPF over struct seccomp_data, whose first word is the
    call's number and whose second names the processor's table (docs.kernel.org/userspace-api/seccomp_filter.html).
    A call made through another processor's table kills the process, since its numbers mean other calls there. The
    x32 table, whose numbers carry bit 30, and the calls of REFUSED get EPERM. With `run`, the filter of the program:
    the calls of MAKERS get EPERM too, so it starts no process and no thread whoever runs it. Every other call goes
    through. None for a processor whose numbers are not listed here."""
    machine = machine or platform.machine()
    if machine not in ARCH:
        return None

    def step(code: int, yes: int, no: int, k: int) -> bytes:   # struct sock_filter (linux/filter.h)
        return struct.pack("=HBBI", code, yes, no, k)

    load, equal, at_least, answer = 0x20, 0x15, 0x35, 0x06     # BPF_LD|W|ABS, BPF_JMP|JEQ|K, BPF_JMP|JGE|K, BPF_RET|K
    out = [step(load, 0, 0, 4), step(equal, 1, 0, ARCH[machine]), step(answer, 0, 0, _KILL), step(load, 0, 0, 0)]
    if machine == "x86_64":
        out += [step(at_least, 0, 1, 0x40000000), step(answer, 0, 0, _EPERM)]
    for number in [*REFUSED[machine].values(), *(MAKERS[machine].values() if run else ())]:
        out += [step(equal, 0, 1, number), step(answer, 0, 0, _EPERM)]
    return b"".join(out + [step(answer, 0, 0, _ALLOW)])


@contextlib.contextmanager
def _filter_fd(run: bool = False):
    """A descriptor bwrap reads the filter from (the program's with `run`): a pipe that already holds all of it, new
    for each sandbox started, since a descriptor read to its end has nothing for a second reader. The filter is 168
    bytes at most (21 steps of 8) and a pipe holds 65,536 (pipe(7)), so the write never waits. The caller hands the
    descriptor on with pass_fds."""
    reader, writer = os.pipe()
    try:
        try:
            os.write(writer, seccomp_filter(run=run))
        finally:
            os.close(writer)
        yield reader
    finally:
        os.close(reader)


def _base(filter_fd: int, tmp_mb: int = SCRATCH_MB) -> list[str]:
    """bwrap's common part. The folders kept in memory each get a size (bwrap --size): the file size limit holds per
    file, so without one many small files could fill the machine's memory before the time limit. /dev is made
    read-only once its /dev/shm is mounted; device nodes such as /dev/null still take writes. The root folder is
    made read-only by the caller, with _SEAL after its own mounts. No user namespace can be made inside, and the
    filter is read from filter_fd."""
    small, tmp = str(SCRATCH_MB << 20), str(tmp_mb << 20)
    cmd = ["bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session",
           "--clearenv", "--seccomp", str(filter_fd),
           "--proc", "/proc", "--dev", "/dev", "--size", small, "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
           "--size", tmp, "--tmpfs", "/tmp", "--size", small, "--tmpfs", "/home"]
    for d in _SYSTEM:
        if Path(d).exists():
            cmd += ["--ro-bind", d, d]
    return cmd


def compile_command(job: Path, build: Path, tc: dict, edition: str, filter_fd: int) -> list[str]:
    sysroot = tc["sysroot"]
    return _base(filter_fd, COMPILE_TMP_MB) + [
        "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "TMPDIR", "/tmp",
        "--ro-bind", sysroot, sysroot, "--ro-bind", str(job), "/job", "--bind", str(build), "/build", *_SEAL,
        "--chdir", "/build",
        PRLIMIT, f"--as={COMPILE_MEMORY_MB << 20}", "--fsize=1073741824", "--core=0", "--",
        sysroot + "/bin/rustc", "--edition", edition, *FLAGS, "-o", "/build/subject", "/job/main.rs"]


def run_command(build: Path, marker: str, memory_mb: int, filter_fd: int) -> list[str]:
    return _base(filter_fd) + [
        "--ro-bind", str(build), "/build", *_SEAL, "--chdir", "/tmp",
        PRLIMIT, f"--as={memory_mb << 20}", "--nproc=0", "--fsize=1048576", "--core=0", "--",
        "/build/subject", marker]


def _kill_group(p: subprocess.Popen) -> None:
    """Kill the process group a sandbox was started in. bwrap's --die-with-parent takes the rest of the sandbox."""
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass
    try:
        p.wait(timeout=5)
    except subprocess.TimeoutExpired:
        pass


def _first_error(path: Path) -> str | None:
    """The compiler's first `error` line; without one, the first line that is not part of a warning (what bwrap,
    prlimit or the linker said when they stopped the compile), so the reason is never hidden; else None."""
    with open(path, "rb") as f:
        lines = f.read(1 << 20).decode("utf-8", "replace").splitlines()
    return (next((line for line in lines if line.startswith("error")), None)
            or next((line for line in lines if line.strip() and not line[0].isspace() and not line.startswith("warning")), None))


class Build:
    """One function compiled once, in a folder of its own that goes when the build is closed."""

    def __init__(self, source: str, function: dict, edition: str = "2021"):
        if not available():
            raise RuntimeError(f"no sandbox for Rust here: {why_unavailable()}")
        tc = toolchain()
        self.version, self.function, self._sessions = tc["version"], function, []
        self._tmp = check_scratch.TemporaryDirectory(prefix="rust-sandbox-")
        try:
            root = Path(self._tmp.name)
            self._job, self._build = root / "job", root / "build"
            self._job.mkdir()
            self._build.mkdir()
            (self._job / "main.rs").write_text(rust_harness.main_rs(), encoding="utf-8")
            (self._job / "subject.rs").write_text(rust_harness.subject_rs(source, function), encoding="utf-8")
            self._compile(root / "compiler.txt", tc, edition)
        except BaseException:
            self._tmp.cleanup()
            raise

    def _compile(self, out: Path, tc: dict, edition: str) -> None:
        seconds = COMPILE_SECONDS
        with open(out, "wb") as f, _filter_fd() as fd:              # to a file: no pipe for the compiler to fill
            p = subprocess.Popen(compile_command(self._job, self._build, tc, edition, fd), stdin=subprocess.DEVNULL,
                                 stdout=f, stderr=f, start_new_session=True, pass_fds=(fd,))
            try:
                code = p.wait(timeout=seconds)
            except subprocess.TimeoutExpired:
                _kill_group(p)
                raise LoadError(f"the compiler did not finish in {seconds} seconds") from None
        if code != 0 or not (self._build / "subject").is_file():
            raise LoadError(_first_error(out) or f"the compiler stopped without an error line (exit {code})")

    def session(self, per_call: int = 3, memory_mb: int = 1024) -> "Session":
        s = Session(self, per_call, memory_mb)
        self._sessions.append(s)
        return s

    def close(self) -> None:
        for s in self._sessions:
            s.close()
        self._tmp.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


class Session:
    """One running process of a build, called many times. A call that overruns or ends the process kills it;
    the next call starts a fresh one."""

    def __init__(self, build: Build, per_call: int = 3, memory_mb: int = 1024):
        self._b, self.per_call, self.memory_mb = build, per_call, memory_mb
        self._p, self._buf, self._marker, self.restarts = None, b"", "", 0
        self._start()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def _start(self) -> None:
        self._marker = "@@rust_sandbox " + uuid.uuid4().hex + "@@ "     # new for every process
        self._buf = b""
        with _filter_fd(run=True) as fd:
            self._p = subprocess.Popen(run_command(self._b._build, self._marker, self.memory_mb, fd),
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       start_new_session=True, pass_fds=(fd,))
        try:
            first = self._read(self.per_call + 5)
        except BaseException:
            self._kill()                                            # cut short: its ready line must not be taken for a reply
            raise
        if not isinstance(first, dict) or not first.get("ready"):
            self._kill()
            raise LoadError("the compiled program did not start in the sandbox")

    def _kill(self) -> None:
        if self._p is not None:
            _kill_group(self._p)
            for f in (self._p.stdin, self._p.stdout):
                try:
                    f.close()
                except OSError:
                    pass
            self._p = None

    def _read(self, seconds: float):
        """The next protocol line as a dict; None when the time is up; _GONE when the process ended; _LONG for a
        line past REPLY_LIMIT; _BAD for a line with the marker that is not a JSON object (the function can print one:
        the marker is the program's first argument). Lines without the marker are what the function printed, and are
        skipped."""
        end, fd = time.monotonic() + seconds, self._p.stdout.fileno()
        while True:
            while b"\n" in self._buf:
                line, self._buf = self._buf.split(b"\n", 1)
                text = line.decode("utf-8", "replace")
                if text.startswith(self._marker):
                    try:
                        reply = json.loads(text[len(self._marker):])
                    except (ValueError, RecursionError):
                        return _BAD
                    return reply if isinstance(reply, dict) else _BAD
            if len(self._buf) > REPLY_LIMIT:
                return _LONG
            left = end - time.monotonic()
            if left <= 0:
                return None
            ready, _, _ = select.select([fd], [], [], left)
            if not ready:
                return None
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                return _GONE
            self._buf += chunk

    def call(self, args: list) -> str:
        """The function's answer as Python literal text."""
        if self._p is None or self._p.poll() is not None:
            self.restarts += 1
            self._kill()
            self._start()
        try:
            line = rust_harness.arguments(args, self._b.function)
        except rust_harness.Unfit:
            raise CallError("argument does not fit") from None
        try:
            self._p.stdin.write((line + "\n").encode("utf-8"))
            self._p.stdin.flush()
            reply = self._read(self.per_call)
        except OSError:
            self._kill()
            raise CallError("the process stopped") from None
        except BaseException:
            # Cut short by the caller (spec_check calls an oracle under its own deadline): the process may still
            # answer this input, and that answer must never be read as the next one's.
            self._kill()
            raise
        if reply is None:
            self._kill()                                            # it may still be running; never reuse it
            raise CallTimeout()
        if reply is _GONE:
            self._kill()
            raise CallError("the process stopped")
        if reply is _LONG:
            self._kill()
            raise CallError("a reply longer than 8 MiB")
        if reply is not _BAD and isinstance(reply.get("value"), str):
            return reply["value"]
        if reply is not _BAD and isinstance(reply.get("none"), str):
            raise CallError(reply["none"])
        # Not a reply the caller wrote: the real one may still be on its way, and must never be read as the next
        # input's answer.
        self._kill()
        raise CallError("a reply that cannot be read")

    def close(self) -> None:
        self._kill()
