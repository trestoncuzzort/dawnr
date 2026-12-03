"""Run each native tool or executable in a fresh, resource-limited grader job."""
from __future__ import annotations

from functools import lru_cache
import json
import math
import os
from pathlib import Path
import shutil
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import py_sandbox

MEMORY = 512 << 20
DISK = 64 << 20
TASKS = 16
OUTPUT = 1 << 20


def capped_group(group: Path, memory: int, tasks: int = TASKS) -> bool:
    """Read the kernel settings on the fresh service, including its swap ceiling."""
    try:
        return all(int((group / name).read_text()) <= limit for name, limit in
                   (("memory.max", memory), ("memory.swap.max", 0), ("pids.max", tasks)))
    except (OSError, ValueError):
        return False


def oom_killed(group: Path) -> bool:
    """Whether the fresh service cgroup's memory ceiling invoked the OOM killer."""
    try:
        events = dict(line.split() for line in (group / "memory.events").read_text().splitlines())
        return int(events.get("oom_kill", "0")) > 0 or int(events.get("oom_group_kill", "0")) > 0
    except (OSError, ValueError):
        return False


def regular_copy(source: Path, destination: Path, maximum: int) -> None:
    """Transfer one regular file without following the final component or opening a device."""
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size > maximum:
            raise ValueError(f"unsupported job file: {source.name}")
        with destination.open("xb") as target:
            shutil.copyfileobj(stream, target)


def worker(stage: Path) -> None:
    import resource
    spec = json.loads((stage / "job.json").read_text())
    volume = stage / "volume"
    group = Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split("::", 1)[1].lstrip("/")
    fs = os.statvfs(volume)
    if (not capped_group(group, spec["memory"], TASKS + 8) or len(os.sched_getaffinity(0)) != 1
            or not os.path.ismount(volume) or fs.f_frsize * fs.f_blocks > spec["disk"]):
        raise ValueError("kernel job ceilings unavailable")
    work = volume / "tmp"
    work.mkdir()
    for name, src in spec["inputs"].items():
        target = work / name
        target.parent.mkdir(parents=True, exist_ok=True)
        regular_copy(Path(src), target, spec["disk"])
    for name, src in spec["support"].items():
        regular_copy(Path(src), volume / name, spec["disk"])
    program = spec["program"]
    if not spec["system"]:
        regular_copy(Path(program), volume / "program", spec["disk"])
        (volume / "program").chmod(0o500)
        program = "program"
    # The service owns its delegated subtree. Supervisors have a separate allowance so
    # a program and its threads get the same task ceiling on each backend.
    control, payload = group / "supervisor", group / "payload"
    control.mkdir()
    (control / "cgroup.procs").write_text(str(os.getpid()))
    (group / "cgroup.subtree_control").write_text("+pids")
    payload.mkdir()
    (payload / "pids.max").write_text(str(TASKS))
    if (payload / "pids.max").read_text().strip() != str(TASKS):
        raise ValueError("native task ceiling unavailable")
    regular_copy(Path(__file__).with_name("native_payload.py"), volume / "native_payload.py", DISK)
    target = program if Path(program).is_absolute() else "@job/" + program
    arguments = ("-I", "-S", "@job/native_payload.py", target, *spec["args"])
    command = py_sandbox._command(volume, "/usr/bin/python3", arguments, native_job=True)
    limit = min(spec["disk"], OUTPUT) if spec["binary"] else spec["disk"]
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (spec["seconds"], spec["seconds"]))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "TMPDIR": "/tmp", "LC_ALL": "C", "SOURCE_DATE_EPOCH": "0",
           "PYTHONDONTWRITEBYTECODE": "1"}
    # stdout and stderr occupy the same bounded mount as all other writable files.
    with (volume / "stdout").open("wb") as out, (volume / "stderr").open("wb") as err:
        import fcntl
        with (work / ".native-start").open("xb+") as latch, subprocess.Popen(
                command, stdin=subprocess.PIPE, stdout=out, stderr=err, env=env) as proc:
            while proc.poll() is None:
                # F_GETLK reports the lock owner in the supervisor's PID namespace.
                query = struct.pack("hhqqi", fcntl.F_WRLCK, os.SEEK_SET, 0, 0, 0)
                kind, _, _, _, owner = struct.unpack("hhqqi", fcntl.fcntl(latch, fcntl.F_GETLK, query))
                if kind != fcntl.F_UNLCK:
                    (payload / "cgroup.procs").write_text(str(owner))
                    proc.stdin.write(b"1")
                    proc.stdin.close()
                    break
                time.sleep(0.005)
            status = proc.wait()
            if oom_killed(group):
                (stage / "memory-exhausted").write_text("1")
            (payload / "cgroup.kill").write_text("1")
    for stream in ("stdout", "stderr"):
        regular_copy(volume / stream, stage / stream, spec["disk"])
    for name in spec["outputs"]:
        if (work / name).exists():
            regular_copy(work / name, stage / ("out-" + name), spec["disk"])
    (stage / "exit").write_text(str(status))


def failed(reason: str) -> dict:
    return {"state": "sandbox_error", "exit": None, "stdout": "", "stderr": reason, "seconds": 0.0}


def job(program: str, args: list[str], timeout: float, *, inputs=None, outputs=None, support=None,
        memory: int = MEMORY, disk: int = DISK, binary: bool = False) -> dict:
    """Stage only declared inputs, and publish only regular files requested by the caller."""
    start = time.monotonic()
    inputs, outputs, support = inputs or {}, outputs or {}, support or {}
    if not math.isfinite(timeout) or timeout <= 0:
        return failed("native jobs require a finite positive timeout")
    executable = str(Path(program).resolve()) if binary and Path(program).is_file() else shutil.which(program)
    if executable is None:
        return failed(f"native tool unavailable: {program}")
    try:
        if any(Path(n).is_absolute() or ".." in Path(n).parts or not n for n in inputs):
            raise ValueError("invalid job input path")
        if any(not n or n != Path(n).name for n in (*outputs, *support)):
            raise ValueError("invalid job artifact path")
        with tempfile.TemporaryDirectory(prefix="native-job-") as directory:
            stage = Path(directory).resolve()
            volume = stage / "volume"
            volume.mkdir()
            (stage / "job.json").write_text(json.dumps({
                "program": str(Path(executable).resolve()), "args": args, "memory": memory, "disk": disk,
                "seconds": math.ceil(timeout), "system": not binary and Path(executable).resolve().parent == Path("/usr/bin"),
                "inputs": {n: str(Path(v).absolute()) for n, v in inputs.items()},
                "support": {n: str(v) for n, v in support.items()}, "outputs": list(outputs), "binary": binary}))
            properties = [f"MemoryMax={memory}", "MemorySwapMax=0", f"TasksMax={TASKS + 8}", "Delegate=pids",
                          f"CPUAffinity={min(os.sched_getaffinity(0))}", "SystemCallFilter=~sched_setaffinity",
                          f"RuntimeMaxSec={timeout}s", "KillMode=control-group", "KillSignal=SIGKILL",
                          f"TemporaryFileSystem={volume}:size={disk},nr_inodes=16384,mode=0700"]
            command = ["systemd-run", "--user", "--pipe", "--wait", "--quiet", "--collect",
                       "--setenv=T_SANDBOX=" + py_sandbox.backend()]
            for value in properties:
                command += ["-p", value]
            result = subprocess.run([*command, "--", sys.executable, "-I", str(Path(__file__).resolve()), str(stage)],
                                    stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout + 10)
            if not (stage / "exit").is_file():
                detail = result.stderr.decode(errors="replace")[-700:]
                record = failed(detail or "the native job could not finish within its ceilings")
                record["memory_exhausted"] = (stage / "memory-exhausted").is_file()
                elapsed = time.monotonic() - start
                if elapsed >= timeout:
                    record["state"] = "timeout"
                elif record["memory_exhausted"] or result.returncode in (-signal.SIGKILL, 128 + signal.SIGKILL):
                    record["state"] = "resource_limit"
                return record
            status = int((stage / "exit").read_text())
            record = {k: (stage / k).read_text(errors="replace") for k in ("stdout", "stderr")}
            memory_exhausted = (stage / "memory-exhausted").is_file()
            state = "sandbox_error" if status and record["stderr"].startswith(("bwrap:", "landlock_exec:")) else "finished"
            if status in (-signal.SIGXFSZ, -signal.SIGKILL, 128 + signal.SIGXFSZ, 128 + signal.SIGKILL):
                state = "resource_limit"
            for name, target in outputs.items():
                generated = stage / ("out-" + name)
                if generated.is_file():
                    if generated.stat().st_dev == target.parent.stat().st_dev:
                        os.replace(generated, target)
                    else:
                        shutil.copyfile(generated, target)
            return dict(record, state=state, exit=status, memory_exhausted=memory_exhausted,
                        seconds=round(time.monotonic() - start, 4))
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as error:
        return failed(str(error))


def tool(argv: list[str], cwd: Path, timeout: float, memory_limit_mb: int | None = None, *, output_names=()) -> dict:
    """Take the named input artifacts into the tool job and return its declared outputs."""
    inputs = {name: cwd / name for name in argv[1:] if name == Path(name).name and (cwd / name).is_file()}
    memory = memory_limit_mb << 20 if memory_limit_mb else MEMORY
    return job(argv[0], argv[1:], timeout, inputs=inputs, outputs={n: cwd / n for n in output_names},
               memory=memory, disk=max(DISK, memory) if memory_limit_mb else DISK)


def adapter(action: str, request: dict, inputs: dict, timeout: float = 60) -> dict:
    """Run the trusted C adapter with private inputs and one structured result."""
    reason = unavailable()
    if reason:
        raise ValueError(reason)
    with tempfile.TemporaryDirectory(prefix="native-adapter-") as directory:
        root = Path(directory)
        (root / "request").write_text(json.dumps(request))
        modules = ("native_case", "native_check", "native_run", "py_sandbox", "check_scratch", "native_sample",
                   "native_scaffold", "native_adapter")
        support = {m + ".py": Path(__file__).with_name(m + ".py") for m in modules}
        result = job("/usr/bin/python3", ["-I", "@job/native_adapter.py", action], timeout,
                     inputs={**inputs, "request.json": root / "request"}, support=support,
                     outputs={"answer.json": root / "answer"})
        if result["state"] != "finished" or result["exit"] != 0:
            raise ValueError(result["stderr"].strip() or result["state"])
        answer = json.loads((root / "answer").read_bytes())
        if "error" in answer:
            raise ValueError(answer["error"])
        return answer["value"]


@lru_cache(maxsize=16)
def _probe(compiler: str, backend: str, path: str) -> str:
    with tempfile.TemporaryDirectory(prefix="native-probe-") as directory:
        root = Path(directory)
        src = root / "probe.c"
        src.write_text("int __lsan_is_turned_off(void) { return 1; }\nint main(void) { return 0; }\n")
        result = job(compiler, ["-fsanitize=address,undefined", "probe.c", "-o", "probe"], 15,
                     inputs={"probe.c": src}, outputs={"probe": root / "probe"})
        if result["exit"] == 0 and (root / "probe").exists():
            (root / "probe").chmod(0o500)
            result = job(str(root / "probe"), [], 15, binary=True)
        if result["state"] != "finished" or result["exit"] != 0:
            return "native sandbox unavailable: " + (result["stderr"].strip() or result["state"])
        return ""


def unavailable(compiler: str = "gcc") -> str:
    """An empty reason means the selected compiler, backend and kernel can run a native job."""
    if sys.platform != "linux":
        return "native execution requires Linux job confinement"
    if not shutil.which(compiler):
        return f"native compiler {compiler} unavailable"
    if not shutil.which("systemd-run"):
        return "native execution requires systemd-run for job-wide kernel ceilings"
    try:
        if not py_sandbox.available():
            return py_sandbox.why_unavailable()
        return _probe(compiler, py_sandbox.backend(), os.environ.get("PATH", ""))
    except (OSError, RuntimeError, ValueError) as error:
        return str(error)


def run(binary: Path, arguments: list[str], timeout: float) -> dict:
    reason = unavailable()
    if reason:
        return failed(reason)
    return job(str(binary), arguments, timeout, binary=True)


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
