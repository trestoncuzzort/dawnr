"""Hold the payload until the supervisor places it alone in its task cgroup."""
import fcntl
import os
import sys

with open(".native-start", "rb+") as latch:
    fcntl.lockf(latch, fcntl.LOCK_EX)
    if sys.stdin.buffer.read(1) != b"1":
        sys.exit("native task cgroup unavailable")
os.execv(sys.argv[1], sys.argv[1:])
