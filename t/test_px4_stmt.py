"""t/flight/px4_stmt.py's statement cutter, on small sources. These were the StatementCut tests of
t/test_t71_lowering.py: the engine tracks that file and dropped them with px4_stmt, which only dawnr has now."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "flight"))
import px4_stmt


class StatementCut(unittest.TestCase):
    TEXT = "a\n\tif (x) {\n\t\tf(x,\n\t\t  y);\n\t}\n\treturn;\n"

    def test_cut_to_the_closing_brace_at_the_start_indent(self):
        self.assertEqual(px4_stmt.cut(self.TEXT, "if (x)", "}"), "\tif (x) {\n\t\tf(x,\n\t\t  y);\n\t}")

    def test_cut_to_the_second_closing_brace(self):
        text = "\tint a = 1;\n\tif (a) {\n\t\ta = 2;\n\t}\n\tfor (;;) {\n\t}\n\treturn;\n"
        self.assertEqual(px4_stmt.cut(text, "int a = 1;", "}#2"), "\tint a = 1;\n\tif (a) {\n\t\ta = 2;\n\t}\n\tfor (;;) {\n\t}")

    def test_cut_one_line_and_a_missing_marker(self):
        self.assertEqual(px4_stmt.cut(self.TEXT, "return;", None), "\treturn;")
        with self.assertRaises(ValueError):
            px4_stmt.cut(self.TEXT, "absent", None)


if __name__ == "__main__":
    unittest.main()
