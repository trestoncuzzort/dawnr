"""Start a prover on Windows so that it and everything it starts can be ended together.

Windows has no process groups or sessions. A job object takes their place: a process that belongs to one passes it
on to every child, and a job made to kill on close ends them all when its last handle closes
(learn.microsoft.com/en-us/windows/win32/procthread/job-objects). That handle is ours alone, so the provers also go
when this program dies.
"""
from __future__ import annotations

import subprocess

_CREATE_SUSPENDED = 0x4
_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMITS = 9        # JobObjectExtendedLimitInformation


def start(cmd, **popen):
    """`(process, end)`: the process started, and a function that ends it and all it started.

    The process is created suspended and runs only once it is in its job, so no child can be started outside it.
    Without a job, `end` falls back on `taskkill`, which finds children only while their parent is alive.
    """
    import ctypes
    from ctypes import wintypes

    class Limits(ctypes.Structure):         # JOBOBJECT_EXTENDED_LIMIT_INFORMATION, its first member spread out
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", wintypes.DWORD),
                    ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

    k32 = ctypes.WinDLL("kernel32")
    k32.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    k32.SetInformationJobObject.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    k32.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    resume = ctypes.WinDLL("ntdll").NtResumeProcess     # Popen closes the thread handle ResumeThread would need
    resume.argtypes = (wintypes.HANDLE,)

    jobs = []
    job = k32.CreateJobObjectW(None, None)
    if job:
        limits = Limits(flags=_KILL_ON_JOB_CLOSE)
        if k32.SetInformationJobObject(job, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)):
            jobs.append(job)
        else:
            k32.CloseHandle(job)

    def close_job():
        if jobs:
            k32.CloseHandle(jobs.pop())

    process = None
    try:
        process = subprocess.Popen(cmd, creationflags=popen.pop("creationflags", 0) | _CREATE_SUSPENDED, **popen)
        joined = bool(jobs) and bool(k32.AssignProcessToJobObject(jobs[0], int(process._handle)))
        status = resume(int(process._handle))
        if status:
            raise OSError(f"could not start {cmd[0]}: NtResumeProcess returned {status & 0xffffffff:#x}")
    except BaseException:
        close_job()
        if process is not None:
            process.kill()
        raise
    if joined:
        return process, close_job
    close_job()
    return process, lambda: _taskkill(process)


def _taskkill(process: subprocess.Popen) -> None:
    """End `process` and its children. One that has exited is left alone: its pid no longer names a tree."""
    if process.poll() is not None:
        return
    try:
        subprocess.run(["taskkill", "/pid", str(process.pid), "/t", "/f"], capture_output=True, timeout=10,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        pass
