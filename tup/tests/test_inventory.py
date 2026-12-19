"""An inventory line holds the file's own digest and whole path, and a layer's diff reads the whole path back
(review of 2026-12-16, F5 and F6).

`read -r` without IFS= strips the spaces around a path, `sha256sum NAME` puts a backslash before the digest of a name
that holds one, and the layer builders keyed a line on its last word. A built tup holds paths with spaces
(receipts/INVENTORY-*.txt), so two of them could share a key. Names are bytes other than "/" and NUL (POSIX.1-2017
base definitions, "Filename"), and `read` splits on IFS.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LINUX = sys.platform.startswith("linux")


@unittest.skipUnless(LINUX, "names with trailing spaces, backslashes and newlines need a Linux filesystem")
class InventoryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.prog = self.base / "prog"
        self.prog.mkdir()
        shutil.copyfile(ROOT / "inventory.sh", self.prog / "inventory.sh")
        self.tree = self.base / "root"
        self.tree.mkdir()

    def inventory(self):
        result = subprocess.run(["bash", str(self.prog / "inventory.sh"), str(self.tree)], text=True, timeout=60,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode, 0, result.stdout)
        newest = sorted((self.prog / "receipts").glob("INVENTORY-*.txt"))[-1]
        text = newest.read_text()
        newest.unlink()
        return text

    def write(self, name, text):
        path = self.tree / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return hashlib.sha256(text.encode()).hexdigest()

    def test_every_name_keeps_its_digest_and_its_path(self):
        names = ["normal", " leading", "trailing ", "a\\b", "two words"]
        digests = {name: self.write(name, name) for name in names}
        text = self.inventory()
        lines = [line for line in text.splitlines() if not line.startswith("#")]
        self.assertEqual(len(lines), len(names), text)
        for name, digest in digests.items():
            with self.subTest(name=name):
                self.assertTrue(any(line.startswith(digest + " ") and line.endswith(f" /{name}") for line in lines),
                                text)
        self.assertNotIn("UNREADABLE", text)

    def test_a_newline_in_a_name_stays_on_one_line(self):
        digest = self.write("a\nb", "x")
        lines = [line for line in self.inventory().splitlines() if not line.startswith("#")]
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(lines[0].startswith(digest + " ") and lines[0].endswith(" /a\\nb"), lines)

    def test_a_layer_diff_names_whole_paths(self):
        self.write("doc/Example One/README", "a")
        self.write("doc/Example Two/README", "b")
        self.write("doc/gone file", "c")
        (self.tree / "link one").symlink_to("/usr/bin/bash")
        before = self.base / "before.txt"
        before.write_text(self.inventory())
        self.write("doc/Example Two/README", "changed")
        self.write("doc/Example Three/README", "b")
        (self.tree / "doc/gone file").unlink()
        (self.tree / "link one").unlink()
        (self.tree / "link one").symlink_to("/usr/bin/dash")
        after = self.base / "after.txt"
        after.write_text(self.inventory())
        result = subprocess.run(
            ["bash", "-c", '. "$1"; tup_inventory_diff "$2" "$3"; echo "counts $n_added $n_removed $n_modified"',
             "-", str(ROOT / "layers" / "inventory_diff.sh"), str(before), str(after)],
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "LC_ALL": "C.UTF-8"})
        self.assertEqual(result.stdout.splitlines(), [
            "# files added:    1", "# files removed:  1", "# files MODIFIED: 2", "#",
            "## added", "/doc/Example Three/README",
            "## removed", "/doc/gone file",
            "## modified", "/doc/Example Two/README", "/link one",
            "counts 1 1 2"])

    def test_every_layer_builder_uses_the_shared_diff(self):
        for build in sorted((ROOT / "layers").glob("*/build.sh")):
            with self.subTest(layer=build.parent.name):
                text = build.read_text()
                self.assertIn('. "$HERE/../inventory_diff.sh"', text)
                self.assertIn('tup_inventory_diff "$BEFORE" "$AFTER"', text)
                self.assertNotIn("print $NF", text)


if __name__ == "__main__":
    unittest.main()
