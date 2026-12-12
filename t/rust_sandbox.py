"""Compile a person's Rust file with t/rust_harness.py's caller, and run it, both inside bubblewrap.

    with rust_sandbox.Build(source, rust_read.read_function(source)) as b, b.session() as s:
        s.call([12, 18])        # -> "6" | CallError | CallTimeout

Two sandboxes, each bwrap (github.com/containers/bubblewrap) with every namespace new (so no network), an
empty environment, an empty /tmp and /home, and /usr, /lib, /lib64, /bin and /etc/alternatives read-only:

- Compiling: the toolchain's own folder read-only (it lives under the home folder, which is otherwise empty
  inside), the job folder read-only at /job and the build folder writable at /build. rustc runs under prlimit(1)
  with COMPILE_MEMORY_MB of address space, files up to 1 GiB, no core file, and is stopped after COMPILE_SECONDS.
- Running: the build folder read-only at /build, nothing writable but the empty /tmp, and no toolchain. The
  program runs under prlimit with memory_mb of address space, no new process or thread (RLIMIT_NPROC 0), files
  up to 1 MiB and no core file.

The flags make an overflow a panic (-C overflow-checks=on) and a panic an unwinding one, which the caller turns
into "no answer" (doc.rust-lang.org/rustc/codegen-options/index.html). Lints are capped at allow, so a lint that
rustc denies by default (an overflow it can see at compile time, say) does not refuse the file; the overflow is
a panic when the function runs.

The Rust Playground (github.com/rust-lang/rust-playground, compiler/base/orchestrator/src/coordinator.rs) runs
both steps in one Docker container per request, with --net none, --cap-drop=ALL, 512 MB of memory (640 MB with
swap) and at most 512 processes. This sandbox differs: it has no seccomp filter (bubblewrap's README: without
one, --new-session is what keeps a process from pushing keystrokes into the terminal, and it is used); it limits
address space rather than resident memory; the compiler alone may start processes (rustc runs the C linker);
and the program may start none, not even a thread.

120 seconds and 4096 MB for the compiler are this module's own numbers, not measured ones."""
from __future__ import annotations

import json
import os
import re
import select
import shutil
import signal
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
    return _starts()


def _starts() -> str | None:
    """None when bubblewrap starts with every option this sandbox adds to py_sandbox's (the sizes of the folders kept in
    memory, the read-only /dev) and prlimit runs inside it; otherwise what stopped it. An older bubblewrap without
    --size would otherwise fail each compile, and that would read as the person's file not compiling."""
    try:
        p = subprocess.run(_base() + ["--chdir", "/", PRLIMIT, "--core=0", "--", "true"], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as error:
        return f"bubblewrap did not start with the Rust sandbox's options ({error})"
    if p.returncode == 0:
        return None
    said = next((line.strip() for line in p.stderr.decode("utf-8", "replace").splitlines() if line.strip()),
                f"exit {p.returncode}")
    return f"bubblewrap did not start with the Rust sandbox's options: {said}"


def available() -> bool:
    return _missing() is None


def why_unavailable() -> str:
    return _missing() or ""


def _base(tmp_mb: int = SCRATCH_MB) -> list[str]:
    """bwrap's common part. The folders kept in memory each get a size (bwrap --size): the file size limit holds per
    file, so without one many small files could fill the machine's memory before the time limit. /dev is made
    read-only once its /dev/shm is mounted; device nodes such as /dev/null still take writes."""
    small, tmp = str(SCRATCH_MB << 20), str(tmp_mb << 20)
    cmd = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
           "--proc", "/proc", "--dev", "/dev", "--size", small, "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
           "--size", tmp, "--tmpfs", "/tmp", "--size", small, "--tmpfs", "/home"]
    for d in _SYSTEM:
        if Path(d).exists():
            cmd += ["--ro-bind", d, d]
    return cmd


def compile_command(job: Path, build: Path, tc: dict, edition: str) -> list[str]:
    sysroot = tc["sysroot"]
    return _base(COMPILE_TMP_MB) + [
        "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "TMPDIR", "/tmp",
        "--ro-bind", sysroot, sysroot, "--ro-bind", str(job), "/job", "--bind", str(build), "/build", "--chdir", "/build",
        PRLIMIT, f"--as={COMPILE_MEMORY_MB << 20}", "--fsize=1073741824", "--core=0", "--",
        sysroot + "/bin/rustc", "--edition", edition, *FLAGS, "-o", "/build/subject", "/job/main.rs"]


def run_command(build: Path, marker: str, memory_mb: int) -> list[str]:
    return _base() + [
        "--ro-bind", str(build), "/build", "--chdir", "/tmp",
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
        with open(out, "wb") as f:                                  # to a file: no pipe for the compiler to fill
            p = subprocess.Popen(compile_command(self._job, self._build, tc, edition), stdin=subprocess.DEVNULL,
                                 stdout=f, stderr=f, start_new_session=True)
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
        self._p = subprocess.Popen(run_command(self._b._build, self._marker, self.memory_mb), stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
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
