"""Unit tests for scripts/collect_builtin_tool_requirements.py (standard library unittest).

Run from the repo root:  python -m unittest scripts/test_collect_builtin_tool_requirements.py
"""

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import collect_builtin_tool_requirements as collector


class CollectorTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.tools_dir = Path(temporary.name) / "tools"
        self.tools_dir.mkdir()
        self.output_file = Path(temporary.name) / "builtin_tools.in"

    def declare(self, tool: str, text: str | None) -> None:
        tool_dir = self.tools_dir / tool
        tool_dir.mkdir()
        if text is not None:
            (tool_dir / "requirements.txt").write_text(text, encoding="utf-8")

    def run_main(self, *argv: str) -> tuple[int, str]:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
            code = collector.main(
                list(argv), tools_dir=self.tools_dir, output_file=self.output_file
            )
        return code, errors.getvalue()

    def pins(self) -> list[str]:
        return [
            line
            for line in self.output_file.read_text(encoding="utf-8").splitlines()
            if line and not line.startswith("#")
        ]


class CollectTest(CollectorTestCase):
    def test_merges_the_tools_declarations_sorted_and_once_per_package(self):
        self.declare("b_tool", "sqlparse==0.6.0\nhttpx==0.28.1\n")
        self.declare("a_tool", "httpx==0.28.1\n# a comment\n\npsycopg[binary]==3.3.4  # inline\n")

        self.assertEqual(self.run_main(), (0, ""))
        self.assertEqual(
            self.pins(), ["httpx==0.28.1", "psycopg[binary]==3.3.4", "sqlparse==0.6.0"]
        )
        self.assertTrue(self.output_file.read_text(encoding="utf-8").startswith(collector.HEADER))

    def test_spellings_of_one_package_count_as_the_same_package(self):
        self.declare("a_tool", "PySocks==1.7.1\n")
        self.declare("b_tool", "pysocks==1.7.1\n")
        self.declare("c_tool", "Charset_Normalizer==3.5.3\n")
        self.declare("d_tool", "charset-normalizer==3.5.3\n")

        self.assertEqual(self.run_main(), (0, ""))
        self.assertEqual(self.pins(), ["charset-normalizer==3.5.3", "pysocks==1.7.1"])

    def test_skips_folders_upload_tools_does_not_load_and_tools_without_a_declaration(self):
        self.declare("broken_tool_not_work", "singlestoredb==1.0.0\n")
        self.declare("stdlib_only_tool", None)
        self.declare("a_tool", "httpx==0.28.1\n")

        self.assertEqual(self.run_main(), (0, ""))
        self.assertEqual(self.pins(), ["httpx==0.28.1"])

    def test_refuses_a_package_two_tools_pin_differently(self):
        self.declare("a_tool", "httpx==0.28.1\n")
        self.declare("b_tool", "httpx==0.27.0\n")

        code, errors = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("httpx==0.28.1 by a_tool and as httpx==0.27.0 by b_tool", errors)
        self.assertFalse(self.output_file.exists())

    def test_refuses_a_package_two_tools_declare_with_different_extras(self):
        self.declare("a_tool", "psycopg[binary]==3.3.4\n")
        self.declare("b_tool", "psycopg==3.3.4\n")

        code, errors = self.run_main()

        self.assertEqual(code, 1)
        self.assertIn("psycopg[binary]==3.3.4 by a_tool and as psycopg==3.3.4 by b_tool", errors)

    def test_refuses_anything_but_an_exact_pin_and_names_the_line(self):
        for line in ("openai>=1.0.0", "openai", "-r other.txt", "git+https://example.test/x.git"):
            with self.subTest(line=line):
                pins, errors = collector.parse_declaration("a_tool", f"httpx==0.28.1\n{line}\n")

                self.assertEqual([pin.requirement for pin in pins], ["httpx==0.28.1"])
                self.assertEqual(len(errors), 1)
                self.assertIn("a_tool/requirements.txt:2", errors[0])


class CheckTest(CollectorTestCase):
    def test_passes_when_the_input_file_matches_the_declarations(self):
        self.declare("a_tool", "httpx==0.28.1\n")
        self.run_main()

        self.assertEqual(self.run_main("--check"), (0, ""))

    def test_fails_without_writing_when_a_declaration_changed(self):
        self.declare("a_tool", "httpx==0.28.1\n")
        self.run_main()
        (self.tools_dir / "a_tool" / "requirements.txt").write_text(
            "httpx==0.27.0\n", encoding="utf-8"
        )

        code, errors = self.run_main("--check")

        self.assertEqual(code, 1)
        self.assertIn("make uv-lock-system-venvs", errors)
        self.assertEqual(self.pins(), ["httpx==0.28.1"])

    def test_fails_when_the_input_file_is_missing(self):
        self.declare("a_tool", "httpx==0.28.1\n")

        self.assertEqual(self.run_main("--check")[0], 1)

    def test_rejects_an_unknown_argument(self):
        self.assertEqual(self.run_main("--write")[0], 2)


if __name__ == "__main__":
    unittest.main()
