"""Execute a compiled case in the Python grader's sandbox with a kernel-enforced resource budget."""
from __future__ import annotations

import math
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_scratch
import py_sandbox

MEMORY = 512 << 20
TASKS = 16
OUTPUT = 1 << 20
READY = "native sandbox limits applied\n"


def capped_group() -> bool:
    """Check the effective cgroup v2 ceilings, including ceilings inherited from a parent."""
    root = Path("/sys/fs/cgroup")
    try:
        group = next(line[3:] for line in Path("/proc/self/cgroup").read_text().splitlines() if line.startswith("0::"))
        here = (root / group.lstrip("/")).resolve()
        limits = {"memory.max": MEMORY, "pids.max": TASKS}
        while here.is_relative_to(root) and limits:
            for name, maximum in list(limits.items()):
                path = here / name
                if path.exists():
                    value = path.read_text().strip()
                    if value.isdecimal() and int(value) <= maximum:
                        del limits[name]
            here = here.parent
        return not limits
    except (OSError, StopIteration, ValueError):
        return False


def enter(seconds: int, command: list[str]) -> None:
    """Verify the cgroup and install hard limits that the sandbox and executable inherit."""
    import resource
    if not capped_group():
        raise ValueError("the kernel did not apply the native memory and process ceilings")
    for limit, value in ((resource.RLIMIT_CPU, seconds), (resource.RLIMIT_FSIZE, OUTPUT), (resource.RLIMIT_CORE, 0)):
        _, hard = resource.getrlimit(limit)
        ceiling = value if hard == resource.RLIM_INFINITY else min(value, hard)
        resource.setrlimit(limit, (ceiling, ceiling))
    sys.stderr.write(READY)
    sys.stderr.flush()
    os.execvpe(command[0], command, {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "TMPDIR": "/tmp", "LC_ALL": "C"})


def run(binary: Path, arguments: list[str], timeout: float) -> dict:
    start = time.monotonic()
    record = {"state": "sandbox_error", "exit": None, "stdout": "", "stderr": "", "seconds": 0.0}
    try:
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("native execution needs a finite positive timeout")
        if sys.platform != "linux":
            raise ValueError("native execution requires Linux memory and process ceilings")
        if not py_sandbox.available():
            raise ValueError(py_sandbox.why_unavailable())
        with check_scratch.TemporaryDirectory(prefix="native-run-") as directory:
            job = Path(directory).resolve()
            executable = job / "program"
            shutil.copyfile(binary, executable)
            executable.chmod(0o500)
            sandbox = py_sandbox._command(job, executable.name, tuple(arguments))
            command = [sys.executable, "-I", str(Path(__file__).resolve()), str(math.ceil(timeout)), *sandbox]
            if not capped_group():
                command = ["systemd-run", "--user", "--scope", "--quiet", "-p", f"MemoryMax={MEMORY}",
                           "-p", "MemorySwapMax=0", "-p", f"TasksMax={TASKS}", "--", *command]
            stdout, stderr = job / "stdout", job / "stderr"
            with stdout.open("wb") as out, stderr.open("wb") as err:
                process = subprocess.Popen(command, cwd=job, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
                try:
                    process.wait(timeout=timeout)
                    record["state"] = "finished"
                except subprocess.TimeoutExpired:
                    record["state"] = "timeout"
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.wait()
            record.update(exit=process.returncode, stdout=py_sandbox._tail(stdout, OUTPUT), stderr=py_sandbox._tail(stderr, OUTPUT))
            if record["stderr"].startswith(READY):
                record["stderr"] = record["stderr"][len(READY):]
                if record["stderr"].startswith(("bwrap:", "landlock_exec:")) and process.returncode:
                    record["state"] = "sandbox_error"
            elif record["state"] == "finished":
                record["state"] = "sandbox_error"
            signals = (signal.SIGKILL, signal.SIGXCPU, signal.SIGXFSZ)
            if record["state"] == "finished" and (any(process.returncode in (-sig, 128 + sig) for sig in signals)
                                                  or max(stdout.stat().st_size, stderr.stat().st_size) >= OUTPUT):
                record["state"] = "resource_limit"
    except (OSError, RuntimeError, ValueError) as error:
        record.update(state="sandbox_error", stderr=str(error))
    record["seconds"] = round(time.monotonic() - start, 4)
    return record


if __name__ == "__main__":
    try:
        enter(int(sys.argv[1]), sys.argv[2:])
    except (OSError, ValueError) as error:
        sys.exit(str(error))
