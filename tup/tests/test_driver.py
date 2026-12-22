"""Driver evidence regressions carried over from the standalone tup repository.

These are the 2026-10-10 controls of commits 5936dc6 and 130a3ce, rewritten for
this tree's driver contract (driver.sh + buildlib/driver-state.sh, a snapshot
ledger, TUP_BUILD_INPUTS and TUP_PROFILE). Where the standalone driver retried
a failed page, this one refuses (test_failed_page_is_receipted_and_never_retried
asserts that design). test_driver_state.py holds the wider protocol suite; the
cases here are the original defect statements, so each stays a named test.

Run: python3 -m unittest discover -s tests -p 'test_driver.py' -v
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


TUP = Path(__file__).resolve().parents[1]
BASH = os.environ.get("TUP_TEST_BASH") or shutil.which("bash")


@unittest.skipUnless(BASH and os.name != "nt", "Linux Bash with GNU sync required; Windows runs use test_driver_state.py")
class DriverEvidenceTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="tup-driver-evidence-")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.lfs = self.root / "lfs"
        self.sources = self.lfs / "sources"
        self.log = self.sources / "log"
        self.log.mkdir(parents=True)
        self.chapter = self.root / "book" / "ch05"
        self.chapter.mkdir(parents=True)
        self.overrides = self.root / "overrides"
        self.overrides.mkdir()
        self.program = self.root / "program"
        self.program.mkdir()
        shutil.copyfile(TUP / "driver.sh", self.program / "driver.sh")
        shutil.copytree(TUP / "buildlib", self.program / "buildlib")
        self.inputs = self.root / "BUILD-INPUTS.json"
        self.inputs.write_text('{"schema":"tup.native.inputs.v1","fixture":true}\n')
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.env = {**os.environ, "LFS": str(self.lfs), "TUP_ARCH": "x86_64",
                    "TUP_PROFILE": "fixture", "TUP_BUILD_INPUTS": str(self.inputs),
                    "TUP_OVERRIDES": str(self.overrides)}
        self.page = self.chapter / "01-probe.sh"
        self.page.write_text('# TUP_ACTION_PAGE\nprintf "ran\\n" >> "$LFS/ran"\n')
        (self.chapter / "ORDER").write_text(self.page.name + "\n")

    def run_driver(self, env=None):
        return subprocess.run(
            ["bash", str(self.program / "driver.sh"), str(self.chapter)],
            env={**self.env, **(env or {})}, text=True, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, timeout=60)

    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("=== ch05 complete", result.stdout)

    def ran(self):
        marker = self.lfs / "ran"
        return marker.read_text().splitlines() if marker.exists() else []

    def rows(self):
        return [json.loads(line) for line in (self.log / "receipts.jsonl").read_text().splitlines()]

    def shim(self, name, body):
        path = self.bin / name
        path.write_text("#!/bin/bash\n" + body)
        path.chmod(0o755)

    def test_success_has_receipt_and_resumes_without_rerunning(self):
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stdout)
        receipt = self.rows()[0]
        self.assertEqual(receipt["exit"], 0)
        self.assertEqual(receipt["script_sha256"], hashlib.sha256(self.page.read_bytes()).hexdigest())
        self.assertIsNone(receipt["package"])          # an action page has no package: null, not the word "null"
        self.assertEqual((self.log / "driver.state").read_text(), "ch05/01-probe.sh\n")
        self.assertEqual(self.run_driver().returncode, 0)
        self.assertEqual(self.ran(), ["ran"])
        self.assertEqual(len(self.rows()), 1)

    def test_final_order_record_without_newline_runs(self):
        (self.chapter / "ORDER").write_text(self.page.name)
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.ran(), ["ran"], result.stdout)
        self.assertEqual(self.rows()[0]["exit"], 0)
        self.assertEqual((self.log / "driver.state").read_text(), "ch05/01-probe.sh\n")

    def test_backslash_in_an_input_path_does_not_change_receipted_digests(self):
        # GNU sha256sum prefixes the digest with a backslash when the FILE NAME
        # holds one; the driver hashes through stdin so the receipt never does.
        # The override directory name carries the backslash; its page body runs
        # in place of the book page, so its path is what gets hashed and named.
        directory = self.root / "over\\rides"
        directory.mkdir()
        self.env["TUP_OVERRIDES"] = str(directory)
        body = directory / "probe.sh"
        body.write_text('# TUP_ACTION_PAGE\nprintf "override\\n" >> "$LFS/ran"\n')
        body.chmod(0o755)
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.ran(), ["override"])
        receipt = self.rows()[0]
        self.assertIn("over\\rides", receipt["override"])
        self.assertEqual(receipt["script_sha256"], hashlib.sha256(body.read_bytes()).hexdigest())
        log = (self.log / "ch05-01-probe.log").read_bytes()
        self.assertEqual(receipt["log_sha256"], hashlib.sha256(log).hexdigest())
        for key in ("script_sha256", "log_sha256", "book_sha256", "input_sha256", "context_sha256"):
            self.assertRegex(receipt[key], r"^[0-9a-f]{64}$", key)

    def test_backslash_in_the_chapter_name_is_refused_before_anything_runs(self):
        renamed = self.chapter.parent / "ch\\05"
        self.chapter.rename(renamed)
        self.chapter = renamed
        result = self.run_driver()
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.ran(), [])

    def test_malformed_hash_output_stops_before_page_execution(self):
        for body in ('printf "not-a-digest  file\\n"\n', 'printf "\\\\%064d  file\\n" 0\n', "exit 0\n"):
            with self.subTest(body=body):
                self.shim("sha256sum", body)
                self.assert_refused(self.run_driver({"PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}"}))
                self.assertEqual(self.ran(), [])
                self.assertFalse((self.log / "driver.state").exists() and
                                 (self.log / "driver.state").read_text())

    def test_receipt_destination_that_cannot_be_written_never_completes_a_page(self):
        (self.log / "receipts.jsonl").mkdir()
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), [])
        self.assertFalse((self.log / "driver.state").exists() and
                         (self.log / "driver.state").read_text())

    def test_state_destination_replaced_during_the_page_does_not_complete_chapter(self):
        self.page.write_text(self.page.read_text() +
                             'rm -f "$LFS/sources/log/driver.state"\n'
                             'mkdir "$LFS/sources/log/driver.state"\n')
        self.assert_refused(self.run_driver())
        # The page's receipt names what happened; the retry is refused.
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), ["ran"])

    def test_invalid_state_is_refused_before_running(self):
        (self.log / "driver.state").mkdir()
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), [])

    def test_unreadable_or_unlistable_log_directory_is_refused(self):
        shutil.rmtree(self.log)
        self.log.write_text("not a directory")
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), [])

    def test_failed_page_is_receipted_and_never_retried(self):
        # Design difference kept from this tree: the standalone driver retried a
        # failed page; this one refuses, because a failed page may already have
        # modified the target (see driver.sh header and test_driver_state.py).
        self.page.write_text(self.page.read_text() + "exit 7\n")
        self.assert_refused(self.run_driver())
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), ["ran"])
        rows = self.rows()
        self.assertEqual([row["exit"] for row in rows], [7])
        self.assertEqual((self.log / "driver.state").read_text(), "")

    def test_page_stdin_does_not_consume_order(self):
        self.page.write_text(self.page.read_text() + "cat >/dev/null\n")
        second = self.chapter / "02-probe.sh"
        second.write_text(self.page.read_text())
        (self.chapter / "ORDER").write_text(self.page.name + "\n" + second.name + "\n")
        result = self.run_driver()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(self.ran(), ["ran", "ran"])

    def test_test_policy_receipt_failure_stops_page(self):
        self.page.write_text('# TUP_ACTION_PAGE\n'
                             'rm -f -- "$RECEIPTS"\nmkdir -- "$RECEIPTS"\n'
                             'tup_receipt_skip_tests "$TUP_PAGE_ID"\n'
                             'printf "masked\\n" >> "$LFS/ran"\n')
        self.assert_refused(self.run_driver())
        self.assertEqual(self.ran(), [])


if __name__ == "__main__":
    unittest.main()
