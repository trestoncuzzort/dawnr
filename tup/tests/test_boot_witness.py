"""boot_witness.sh and release.sh act only on an answer they received (review of 2026-12-16, F3 and F4).

The witness stops the build VM before it boots the disk. It asks the VM first whether a build is running, and a VM
that did not answer was treated as idle and stopped. Both scripts ask `fuser` who holds the disk, and a machine
without `fuser` read as "nobody". "Base access decisions on permission rather than exclusion" (Saltzer and Schroeder,
"The Protection of Information in Computer Systems", 1975): only the answer IDLE permits the stop.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LINUX = sys.platform.startswith("linux")


@unittest.skipUnless(LINUX, "the harness builds a PATH of Linux tools")
class BootWitnessTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # every tool of the machine but the two under test, so that "not installed" can be staged
        for folder in ("/usr/bin", "/bin"):
            for tool in Path(folder).iterdir():
                if tool.name not in ("fuser", "limactl") and not os.path.lexists(self.bin / tool.name):
                    (self.bin / tool.name).symlink_to(tool)
        self.script = self.root / "repo"
        self.script.mkdir()
        (self.script / "receipts").mkdir()
        for name in ("boot_witness.sh", "boot_verdict.sh", "release.sh"):
            shutil.copyfile(ROOT / name, self.script / name)
        self.disk = self.root / "disk.raw"
        self.disk.write_bytes(bytes(4096))
        self.tool("qemu-system-x86_64", '#!/bin/bash\n[ "${1:-}" = --version ] && { echo "QEMU fake"; exit 0; }\n'
                  'touch "$TEST_ROOT/qemu-started"\nexit 0\n')
        self.tool("qemu-img", "#!/bin/bash\ntouch \"$TEST_ROOT/converted\"\nexit 1\n")

    def tool(self, name, text):
        path = self.bin / name
        path.unlink(missing_ok=True)
        path.write_text(text)
        path.chmod(0o755)

    def limactl(self, answer):
        self.tool("limactl", '#!/bin/bash\necho "$1" >> "$TEST_ROOT/limactl.log"\ncase "$1" in\n'
                  'list) [ -e "$TEST_ROOT/stopped" ] && echo "lfs-host Stopped" || echo "lfs-host Running";;\n'
                  f'shell) {answer};;\nstop) touch "$TEST_ROOT/stopped";;\nesac\n')

    def run_script(self, name, *args, **extra):
        env = {**os.environ, "PATH": str(self.bin), "TUP_ARCH": "x86_64", "TUP_DISK": str(self.disk),
               "TMPDIR": str(self.root), "TEST_ROOT": str(self.root), "TUP_SETTLE_SECS": "0", **extra}
        return subprocess.run(["bash", str(self.script / name), *args], env=env, text=True, timeout=60,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

    def stopped(self):
        return (self.root / "stopped").exists()

    def test_a_vm_that_does_not_answer_is_not_stopped(self):
        self.tool("fuser", "#!/bin/bash\nexit 1\n")
        for name, answer in (("shell fails", "exit 1"), ("empty answer", "exit 0"), ("other text", "echo hello"),
                             ("busy", "echo BUSY")):
            with self.subTest(case=name):
                self.limactl(answer)
                (self.root / "stopped").unlink(missing_ok=True)
                result = self.run_script("boot_witness.sh")
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("REFUSING", result.stdout)
                self.assertFalse(self.stopped(), result.stdout)

    def test_an_idle_vm_is_stopped(self):
        self.tool("fuser", "#!/bin/bash\nexit 1\n")
        self.limactl("echo IDLE")
        self.run_script("boot_witness.sh")
        self.assertTrue(self.stopped())

    def test_force_still_stops_a_vm_that_does_not_answer(self):
        self.tool("fuser", "#!/bin/bash\nexit 1\n")
        self.limactl("exit 1")
        self.run_script("boot_witness.sh", TUP_FORCE_STOP="1")
        self.assertTrue(self.stopped())

    def test_a_missing_fuser_is_not_a_free_disk(self):
        for name, args in (("boot_witness.sh", ()), ("release.sh", (str(self.root / "dist"),))):
            with self.subTest(script=name):
                result = self.run_script(name, *args)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("fuser", result.stdout)
                self.assertFalse((self.root / "qemu-started").exists(), result.stdout)
                self.assertFalse((self.root / "converted").exists(), result.stdout)


if __name__ == "__main__":
    unittest.main()
