"""spec_experiment.find_block: which part of a reply is the t program."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import spec_experiment as se                                    # noqa: E402

PROGRAM = "t 0\ntask inc(x: int) returns (r: int)\n  ensures r == x + 1\n{\n  r := x + 1;\n}\n"


class FindBlock(unittest.TestCase):
    def test_a_block_in_another_language_first_is_passed_over(self):
        # the Python block's closing fence was read as an opening one, so the "program" was the prose after it
        reply = f"```python\ndef inc(x):\n    return x + 1\n```\nThe same in t:\n```t\n{PROGRAM}```"
        self.assertEqual(se.find_block(reply), PROGRAM)

    def test_two_other_blocks_then_an_untagged_program(self):
        reply = f"```python\nprint(1)\n```\n\n```dafny\nmethod M() {{}}\n```\n\n```\n{PROGRAM}```"
        self.assertEqual(se.find_block(reply), PROGRAM)

    def test_a_reply_with_no_other_language_block_reads_as_it_always_did(self):
        for opening in ("```t\n", "```text\n", "```\n", "```t  \n", "```t\n\n", "Answer: ```t\n"):
            with self.subTest(opening=opening):
                self.assertEqual(se.find_block(f"Here it is.\n{opening}{PROGRAM}```\nDone."), PROGRAM)
        self.assertEqual(se.find_block(f"```t\n  {PROGRAM}```"), "  " + PROGRAM)      # indentation is the program's
        # a fence mentioned in the prose is not a block, and a t block inside another block is still the program
        self.assertEqual(se.find_block(f"Put it in a ```t fence like this:\n```t\n{PROGRAM}```"), PROGRAM)
        self.assertEqual(se.find_block(f"```markdown\n```t\n{PROGRAM}```\n```"), PROGRAM)

    def test_without_a_t_block_the_bare_header_is_still_found(self):
        self.assertEqual(se.find_block(f"```python\nprint(1)\n```\n{PROGRAM}"), PROGRAM)
        self.assertEqual(se.find_block(f"Some words.\n{PROGRAM}"), PROGRAM)
        self.assertIsNone(se.find_block("```python\nprint(1)\n```\nNothing in t."))
        self.assertIsNone(se.find_block("no program here"))


if __name__ == "__main__":
    unittest.main()
