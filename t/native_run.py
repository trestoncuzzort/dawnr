"""Run each native tool or executable in a fresh, resource-limited grader job."""
from __future__ import annotations

from functools import lru_cache
import hashlib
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
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import py_sandbox

MEMORY = 512 << 20
DISK = 64 << 20
TASKS = 16
OUTPUT = 1 << 20
DIAGNOSTIC = 48 << 20
RESULT = 8 << 20
METADATA = 1 << 16
FILESYSTEM_INODES = 16384
_cpu_lock = threading.Lock()
_cpu_turn = 0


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


def tasks_exhausted(group: Path) -> bool:
    """Whether the payload reached its delegated cgroup task ceiling."""
    try:
        events = dict(line.split() for line in (group / "pids.events").read_text().splitlines())
        return int(events.get("max", "0")) > 0
    except (OSError, ValueError):
        return False


def next_cpu() -> int:
    """Give each new job one eligible CPU and rotate concurrent work across the set."""
    global _cpu_turn
    eligible = sorted(os.sched_getaffinity(0))
    if not eligible:
        raise ValueError("native jobs have no eligible CPU")
    with _cpu_lock:
        selected = eligible[_cpu_turn % len(eligible)]
        _cpu_turn += 1
    return selected


def file_size_exhausted(work: Path, inputs: dict[str, str], maximum: int) -> bool:
    """Treat a writable regular file at the hard file-size ceiling as exhaustion."""
    staged = {(work / name).resolve() for name in inputs}
    try:
        return any(path.is_file() and not path.is_symlink() and path.resolve() not in staged and path.stat().st_size >= maximum
                   for path in work.rglob("*"))
    except OSError:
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
        # GCC reads a file's time for __TIMESTAMP__, and to tell whether #pragma once has seen it under another name.
        os.utime(destination, ns=(info.st_atime_ns, info.st_mtime_ns))


def bounded_copy(source: Path, destination: Path, maximum: int, reached_is_exhausted: bool = False) -> bool:
    """Copy at most `maximum` bytes and report an overflow or a conservatively exhausted exact cap."""
    fd = os.open(source, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"unsupported job file: {source.name}")
        with destination.open("xb") as target:
            remaining = maximum
            while remaining:
                block = stream.read(min(1 << 20, remaining))
                if not block:
                    break
                target.write(block)
                remaining -= len(block)
        return info.st_size > maximum or (reached_is_exhausted and info.st_size == maximum)


def file_digest(path: Path) -> str:
    """Hash an executable inside the job without holding it in memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def read_bounded(path: Path, maximum: int, label: str) -> bytes:
    """Read a fixed-format job result only when its size fits its declared host cap."""
    if path.stat().st_size > maximum:
        raise ValueError(f"native {label} exceeds its host read cap")
    with path.open("rb") as stream:
        return stream.read(maximum + 1)


def cpu_usage(group: Path) -> int:
    values = dict(line.split() for line in (group / "cpu.stat").read_text().splitlines())
    return int(values["usage_usec"])


def compiler_options(machine: str, target: str) -> list[str]:
    """GCC ABI options for the case model and the compiler's actual target."""
    target = target.lower()
    if target.startswith(("x86_64", "i386", "i486", "i586", "i686")):
        return ["-m32" if machine == "ILP32" else "-m64"]
    if target.startswith("aarch64"):
        return ["-mabi=ilp32" if machine == "ILP32" else "-mabi=lp64"]
    if machine == "LP64" and "64" in target:
        return []
    raise ValueError(f"compiler target {target or 'unknown'} does not support the {machine} case model")


def resolve_program(program: str, binary: bool = False) -> str | None:
    """Resolve installed system tools as the sandbox PATH does, then explicit staged tools."""
    path = Path(program)
    if binary and path.is_file():
        return str(path.resolve())
    if path.name == program:
        system = Path("/usr/bin") / program
        if system.is_file() and os.access(system, os.X_OK):
            return str(system.resolve())
    found = shutil.which(program)
    return str(Path(found).resolve()) if found else None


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
    read_only = spec.get("read_only", {})
    for name, source in read_only.items():
        target = work / name
        if py_sandbox.backend() == "landlock":
            target.symlink_to(source, target_is_directory=True)
        else:
            target.mkdir()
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
    executed = Path(program) if Path(program).is_absolute() else volume / program
    (stage / "tool.json").write_text(json.dumps({"binary_sha256": file_digest(executed), "name": spec["program_name"]}))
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
    command = py_sandbox._command(volume, "/usr/bin/python3", arguments, native_job=True, read_only=read_only)
    limit = spec["file_size"]
    resource.setrlimit(resource.RLIMIT_FSIZE, (limit, limit))
    resource.setrlimit(resource.RLIMIT_CPU, (spec["cpu_seconds"], spec["cpu_seconds"]))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    env = {"PATH": "/usr/bin:/bin", "HOME": "/tmp", "TMPDIR": "/tmp", "LC_ALL": "C", "SOURCE_DATE_EPOCH": "0",
           "PYTHONDONTWRITEBYTECODE": "1"}
    # stdout and stderr occupy the same bounded mount as all other writable files.
    cpu_before = cpu_usage(group)
    payload_start = time.monotonic()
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
            resources = {"peak_service_cgroup_memory_bytes": int((group / "memory.peak").read_text()),
                         "service_cgroup_cpu_seconds": round((cpu_usage(group) - cpu_before) / 1_000_000, 6),
                         "payload_wall_seconds": round(time.monotonic() - payload_start, 6)}
            (stage / "resources.json").write_text(json.dumps(resources))
            if oom_killed(group):
                (stage / "memory-exhausted").write_text("1")
            if tasks_exhausted(payload):
                (stage / "tasks-exhausted").write_text("1")
            current_fs = os.statvfs(volume)
            if current_fs.f_bavail == 0 or current_fs.f_favail == 0:
                (stage / "filesystem-exhausted").write_text("1")
            if file_size_exhausted(work, spec["inputs"], limit):
                (stage / "file-size-exhausted").write_text("1")
            if status in (-signal.SIGXCPU, -signal.SIGKILL, 128 + signal.SIGXCPU, 128 + signal.SIGKILL) and not oom_killed(group):
                (stage / "cpu-exhausted").write_text("1")
            (payload / "cgroup.kill").write_text("1")
    exhausted = []
    for stream in ("stdout", "stderr"):
        if bounded_copy(volume / stream, stage / stream, spec["diagnostic"], reached_is_exhausted=True):
            exhausted.append(stream)
    if exhausted:
        (stage / "diagnostic-exhausted.json").write_text(json.dumps(exhausted))
    artifact_exhausted = []
    for name, maximum in spec["outputs"].items():
        if (work / name).exists():
            target = stage / ("out-" + name)
            if bounded_copy(work / name, target, maximum):
                target.unlink()
                artifact_exhausted.append(name)
    if artifact_exhausted:
        (stage / "artifact-exhausted.json").write_text(json.dumps(artifact_exhausted))
    (stage / "exit").write_text(str(status))


def failed(reason: str) -> dict:
    return {"state": "sandbox_error", "exit": None, "stdout": "", "stderr": reason, "seconds": 0.0}


def process_record(run: dict, arguments: list[str]) -> dict:
    """Receipt fields for the exact native job that ran, without retaining its diagnostics."""
    record = {key: run.get(key) for key in ("state", "exit", "seconds")}
    record["arguments"] = list(arguments)
    for key in ("resources", "tool", "limits", "output_exhausted", "artifact_exhausted", "limit_exhausted"):
        if run.get(key) is not None:
            record[key] = run[key]
    return record


def session_environment() -> dict[str, str]:
    """The environment systemd-run needs to reach this user's service manager. A process started by a service, such as
    a CI agent, has no XDG_RUNTIME_DIR even where the manager runs; its directory exists only while it does."""
    runtime = f"/run/user/{os.getuid()}"
    found = {} if "XDG_RUNTIME_DIR" in os.environ or not os.path.isdir(runtime) else {"XDG_RUNTIME_DIR": runtime}
    return {**os.environ, **found}


def job(program: str, args: list[str], timeout: float, *, inputs=None, outputs=None, support=None,
        memory: int = MEMORY, disk: int = DISK, binary: bool = False, diagnostic_limit: int = DIAGNOSTIC,
        output_limits=None, read_only=None, cpu_seconds: int | None = None) -> dict:
    """Stage declared files, mount declared source roots read-only, and publish requested regular files."""
    start = time.monotonic()
    inputs, outputs, support, read_only = inputs or {}, outputs or {}, support or {}, read_only or {}
    if not math.isfinite(timeout) or timeout <= 0:
        return failed("native jobs require a finite positive timeout")
    executable = resolve_program(program, binary)
    if executable is None:
        return failed(f"native tool unavailable: {program}")
    try:
        if any(Path(n).is_absolute() or ".." in Path(n).parts or not n for n in inputs):
            raise ValueError("invalid job input path")
        if any(Path(name).name != name or not Path(path).resolve(strict=True).is_dir()
               for name, path in read_only.items()):
            raise ValueError("invalid read-only job root")
        if any(not n or n != Path(n).name for n in (*outputs, *support)):
            raise ValueError("invalid job artifact path")
        if not isinstance(diagnostic_limit, int) or not 0 < diagnostic_limit <= disk:
            raise ValueError("invalid diagnostic cap")
        cpu_seconds = math.ceil(timeout) if cpu_seconds is None else cpu_seconds
        if not isinstance(cpu_seconds, int) or cpu_seconds <= 0:
            raise ValueError("invalid CPU time cap")
        output_limits = output_limits or {}
        if set(output_limits) - set(outputs) or any(not isinstance(value, int) or not 0 < value <= disk for value in output_limits.values()):
            raise ValueError("invalid job artifact cap")
        limits = {name: output_limits.get(name, disk) for name in outputs}
        file_size = min(disk, diagnostic_limit) if binary else disk
        declared_limits = {"diagnostic_bytes_per_stream": diagnostic_limit, "artifact_bytes": limits,
                           "writable_filesystem_bytes": disk, "writable_filesystem_inodes": FILESYSTEM_INODES,
                           "memory_bytes": memory, "tasks": TASKS, "file_size_bytes": file_size,
                           "cpu_seconds": cpu_seconds, "wall_seconds": timeout}
        with tempfile.TemporaryDirectory(prefix="native-job-") as directory:
            stage = Path(directory).resolve()
            volume = stage / "volume"
            volume.mkdir()
            (stage / "job.json").write_text(json.dumps({
                "program": str(Path(executable).resolve()), "args": args, "memory": memory, "disk": disk,
                "program_name": Path(executable).name,
                "seconds": math.ceil(timeout), "system": not binary and Path(executable).resolve().parent == Path("/usr/bin"),
                "inputs": {n: str(Path(v).absolute()) for n, v in inputs.items()},
                "read_only": {n: str(Path(v).resolve()) for n, v in read_only.items()},
                "support": {n: str(v) for n, v in support.items()}, "outputs": limits,
                "diagnostic": diagnostic_limit, "binary": binary, "file_size": file_size,
                "cpu_seconds": cpu_seconds}))
            properties = [f"MemoryMax={memory}", "MemorySwapMax=0", f"TasksMax={TASKS + 8}", "Delegate=pids",
                          f"CPUAffinity={next_cpu()}", "SystemCallFilter=~sched_setaffinity",
                          f"RuntimeMaxSec={timeout}s", "KillMode=control-group", "KillSignal=SIGKILL",
                          f"TemporaryFileSystem={volume}:size={disk},nr_inodes={FILESYSTEM_INODES},mode=0700"]
            command = ["systemd-run", "--user", "--pipe", "--wait", "--quiet", "--collect",
                       "--setenv=T_SANDBOX=" + py_sandbox.backend()]
            for value in properties:
                command += ["-p", value]
            with (stage / "service.stdout").open("wb") as service_out, (stage / "service.stderr").open("wb") as service_err:
                result = subprocess.run([*command, "--", sys.executable, "-I", str(Path(__file__).resolve()), str(stage)],
                                        stdin=subprocess.DEVNULL, stdout=service_out, stderr=service_err, timeout=timeout + 10,
                                        env=session_environment())
            if not (stage / "exit").is_file():
                service_error = stage / "service.stderr"
                if service_error.stat().st_size > OUTPUT:
                    record = failed("native service diagnostics exceed their host read cap")
                    record["state"] = "output_limit"
                    record["output_exhausted"] = "service.stderr"
                    record["limit_exhausted"] = "service.stderr"
                else:
                    detail = read_bounded(service_error, OUTPUT, "service diagnostics").decode(errors="replace")[-700:]
                    record = failed(detail or f"the native job service ended with status {result.returncode} and no message")
                record["memory_exhausted"] = (stage / "memory-exhausted").is_file()
                elapsed = time.monotonic() - start
                if elapsed >= timeout:
                    record["state"] = "timeout"
                    record["limit_exhausted"] = "wall_time"
                elif record["memory_exhausted"] or result.returncode in (-signal.SIGKILL, 128 + signal.SIGKILL):
                    record["state"] = "resource_limit"
                    record["limit_exhausted"] = "memory" if record["memory_exhausted"] else "cpu_time"
                record["limits"] = declared_limits
                return record
            status = int(read_bounded(stage / "exit", 64, "exit status"))
            record = {k: read_bounded(stage / k, diagnostic_limit, k).decode(errors="replace") for k in ("stdout", "stderr")}
            memory_exhausted = (stage / "memory-exhausted").is_file()
            resources = json.loads(read_bounded(stage / "resources.json", METADATA, "resource record"))
            tool = json.loads(read_bounded(stage / "tool.json", METADATA, "tool identity"))
            state = "sandbox_error" if status and record["stderr"].startswith(("bwrap:", "landlock_exec:")) else "finished"
            if status in (-signal.SIGXFSZ, -signal.SIGKILL, 128 + signal.SIGXFSZ, 128 + signal.SIGKILL):
                state = "resource_limit"
            diagnostics = (json.loads(read_bounded(stage / "diagnostic-exhausted.json", METADATA, "diagnostic marker"))
                           if (stage / "diagnostic-exhausted.json").is_file() else [])
            artifacts = (json.loads(read_bounded(stage / "artifact-exhausted.json", METADATA, "artifact marker"))
                         if (stage / "artifact-exhausted.json").is_file() else [])
            exhausted_limit = None
            if diagnostics:
                state = "output_limit"
                exhausted_limit = diagnostics[0]
            elif artifacts:
                state = "artifact_limit"
                exhausted_limit = "artifact:" + artifacts[0]
            elif (stage / "filesystem-exhausted").is_file():
                state, exhausted_limit = "resource_limit", "writable_filesystem"
            elif (stage / "file-size-exhausted").is_file():
                state, exhausted_limit = "resource_limit", "file_size"
            elif (stage / "tasks-exhausted").is_file():
                state, exhausted_limit = "resource_limit", "tasks"
            elif memory_exhausted:
                state, exhausted_limit = "resource_limit", "memory"
            elif (stage / "cpu-exhausted").is_file():
                state, exhausted_limit = "resource_limit", "cpu_time"
            elif status in (-signal.SIGXFSZ, 128 + signal.SIGXFSZ):
                state, exhausted_limit = "resource_limit", "file_size"
            elif status in (-signal.SIGKILL, 128 + signal.SIGKILL):
                state, exhausted_limit = "resource_limit", "cpu_time"
            for name, target in outputs.items():
                generated = stage / ("out-" + name)
                if generated.is_file():
                    if generated.stat().st_dev == target.parent.stat().st_dev:
                        os.replace(generated, target)
                    else:
                        shutil.copyfile(generated, target)
            return dict(record, state=state, exit=status, memory_exhausted=memory_exhausted, resources=resources,
                        tool=tool, **({"output_exhausted": diagnostics[0]} if diagnostics else {}),
                        **({"artifact_exhausted": artifacts[0]} if artifacts else {}),
                        **({"limit_exhausted": exhausted_limit} if exhausted_limit else {}),
                        limits=declared_limits,
                        seconds=round(time.monotonic() - start, 4))
    except subprocess.TimeoutExpired:
        record = failed("the native job exceeded its host wall-time guard")
        record.update(state="timeout", limit_exhausted="wall_time")
        if "declared_limits" in locals():
            record["limits"] = declared_limits
        return record
    except (OSError, ValueError, RuntimeError) as error:
        return failed(str(error))


def tool(argv: list[str], cwd: Path, timeout: float, memory_limit_mb: int | None = None, *, output_names=(),
         diagnostic_limit: int = DIAGNOSTIC, output_limits=None) -> dict:
    """Take the named input artifacts into the tool job and return its declared outputs."""
    inputs = {name: cwd / name for name in argv[1:] if name == Path(name).name and (cwd / name).is_file()}
    memory = memory_limit_mb << 20 if memory_limit_mb else MEMORY
    return job(argv[0], argv[1:], timeout, inputs=inputs, outputs={n: cwd / n for n in output_names},
               memory=memory, disk=max(DISK, memory) if memory_limit_mb else DISK,
               diagnostic_limit=diagnostic_limit, output_limits=output_limits)


def adapter(action: str, request: dict, inputs: dict, timeout: float = 60, machine: str = "LP64",
            return_record: bool = False):
    """Run the trusted C adapter with private inputs and one structured result."""
    # Adapter jobs preprocess or analyse text. Public checker, sample and replay entry points
    # perform the exact case-ABI build-and-run readiness check before they call an adapter.
    reason = unavailable(machine="LP64")
    if reason:
        raise ValueError(reason)
    with tempfile.TemporaryDirectory(prefix="native-adapter-") as directory:
        root = Path(directory)
        (root / "request").write_text(json.dumps(request))
        modules = ("native_case", "native_cbmc_identifiers", "native_check", "native_run", "py_sandbox",
                   "check_scratch", "native_sample", "native_scaffold", "native_adapter")
        support = {m + ".py": Path(__file__).with_name(m + ".py") for m in modules}
        result = job("/usr/bin/python3", ["-I", "@job/native_adapter.py", action], timeout,
                     inputs={**inputs, "request.json": root / "request"}, support=support,
                     outputs={"answer.json": root / "answer"}, output_limits={"answer.json": RESULT})
        if result["state"] != "finished" or result["exit"] != 0:
            raise ValueError(result["stderr"].strip() or result["state"])
        answer = json.loads(read_bounded(root / "answer", RESULT, "adapter result"))
        if "error" in answer:
            raise ValueError(answer["error"])
        value = answer["value"]
        return (value, process_record(result, [action])) if return_record else value


@lru_cache(maxsize=32)
def _probe(compiler: str, backend: str, path: str, machine: str = "LP64", target: str = "") -> str:
    with tempfile.TemporaryDirectory(prefix="native-probe-") as directory:
        root = Path(directory)
        src = root / "probe.c"
        src.write_text("int __lsan_is_turned_off(void) { return 1; }\nint main(void) { return 0; }\n")
        if not target:
            identity = job(compiler, ["-dumpmachine"], 15)
            if identity["state"] != "finished" or identity["exit"] != 0:
                return ("native sandbox unavailable: compiler target query failed: "
                        + (identity["stderr"].strip()[-300:] or identity["state"]))
            target = identity["stdout"].strip()
        try:
            options = compiler_options(machine, target)
        except ValueError as error:
            return str(error)
        result = job(compiler, [*options, "-E", "probe.c", "-o", "probe.i"], 15,
                     inputs={"probe.c": src}, outputs={"probe.i": root / "probe.i"})
        if result["state"] != "finished" or result["exit"] != 0:
            return "native sandbox unavailable: " + (result["stderr"].strip() or result["state"])
        result = job(compiler, [*options, "-fsanitize=address,undefined", "probe.c", "-o", "probe"], 15,
                     inputs={"probe.c": src}, outputs={"probe": root / "probe"})
        if result["exit"] == 0 and (root / "probe").exists():
            (root / "probe").chmod(0o500)
            result = job(str(root / "probe"), [], 15, binary=True)
        if result["state"] != "finished" or result["exit"] != 0:
            return "native sandbox unavailable: " + (result["stderr"].strip() or result["state"])
        return ""


def unavailable(compiler: str = "gcc", machine: str = "LP64") -> str:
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
        return _probe(compiler, py_sandbox.backend(), os.environ.get("PATH", ""), machine)
    except (OSError, RuntimeError, ValueError) as error:
        return str(error)


def run(binary: Path, arguments: list[str], timeout: float, machine: str = "LP64", compiler: str = "gcc") -> dict:
    reason = unavailable(compiler, machine)
    if reason:
        return failed(reason)
    return job(str(binary), arguments, timeout, binary=True)


if __name__ == "__main__":
    worker(Path(sys.argv[1]))
