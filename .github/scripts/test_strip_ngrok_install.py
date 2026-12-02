#!/usr/bin/env python3
"""Tests for strip_ngrok_install.py.

Run from the repository root:
    python3 .github/scripts/test_strip_ngrok_install.py
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import strip_ngrok_install as strip

DOCKERFILES_DIRECTORY = Path(__file__).resolve().parent / "testdata" / "webhook_dockerfiles"

# The webhook Dockerfile of every release that installs ngrok is one of these five files.
# For each: the 1-based lines of the ngrok install (the instructions and the comment block
# directly above them), which is everything the script may remove, and how many
# instructions those lines hold.
NGROK_INSTALL = {
    "v1.0.7.Dockerfile": (range(17, 25), 1),
    "v1.1.2.Dockerfile": (range(17, 25), 1),
    "v1.3.2.Dockerfile": (range(45, 53), 1),
    "v1.5.2.Dockerfile": (range(46, 83), 2),
    "v1.6.1.Dockerfile": (range(51, 88), 2),
}


def read(name: str) -> str:
    # newline="": the text must reach the script with the line ends it has on disk.
    with open(DOCKERFILES_DIRECTORY / name, encoding="utf-8", newline="") as dockerfile:
        return dockerfile.read()


def without_lines(text: str, removed_lines: range) -> str:
    kept = [
        line
        for number, line in enumerate(text.splitlines(), start=1)
        if number not in removed_lines
    ]
    return "\n".join(kept) + ("\n" if text.endswith("\n") else "")


class ReleasedDockerfileTests(unittest.TestCase):
    def test_every_released_dockerfile_variant_is_covered(self):
        on_disk = sorted(path.name for path in DOCKERFILES_DIRECTORY.glob("*.Dockerfile"))
        self.assertEqual(on_disk, sorted(NGROK_INSTALL))

    def test_only_the_ngrok_install_is_removed(self):
        for name, (install_lines, instruction_count) in NGROK_INSTALL.items():
            with self.subTest(dockerfile=name):
                original = read(name)
                stripped, removed = strip.strip_ngrok_install(original)
                self.assertEqual(removed, instruction_count)
                self.assertEqual(stripped, without_lines(original, install_lines))

    def test_no_instruction_names_ngrok_after_the_strip(self):
        for name in NGROK_INSTALL:
            with self.subTest(dockerfile=name):
                stripped, _ = strip.strip_ngrok_install(read(name))
                self.assertEqual(strip.instructions_naming_ngrok(stripped), [])


class StripRulesTests(unittest.TestCase):
    def test_a_dockerfile_without_ngrok_is_not_changed(self):
        text = 'FROM python:3.12-slim\n# keep me\nRUN pip install uv\n\nCMD ["python", "run.py"]\n'
        self.assertEqual(strip.strip_ngrok_install(text), (text, 0))

    def test_a_comment_block_separated_by_an_empty_line_is_kept(self):
        text = "FROM python:3.12-slim\n# about the image\n\n# about ngrok\nRUN apt-get install -y ngrok\n"
        self.assertEqual(
            strip.strip_ngrok_install(text), ("FROM python:3.12-slim\n# about the image\n\n", 1)
        )

    def test_an_instruction_that_installs_the_python_library_is_kept(self):
        text = "FROM python:3.12-slim\nRUN pip install pyngrok==7.4.1\n"
        self.assertEqual(strip.strip_ngrok_install(text), (text, 0))
        self.assertEqual(strip.instructions_naming_ngrok(text), [])

    def test_a_comment_inside_an_instruction_does_not_remove_it(self):
        text = "FROM python:3.12-slim\nRUN uv sync && \\\n    # ngrok is not installed here\n    rm -rf /tmp/uv_cache\n"
        self.assertEqual(strip.strip_ngrok_install(text), (text, 0))

    def test_a_comment_inside_an_instruction_does_not_end_it(self):
        text = "FROM python:3.12-slim\nRUN apt-get update && \\\n    # add the agent\n    apt-get install -y ngrok\nCMD run\n"
        self.assertEqual(strip.strip_ngrok_install(text), ("FROM python:3.12-slim\nCMD run\n", 1))

    def test_an_ngrok_instruction_the_script_cannot_remove_is_reported(self):
        text = "FROM python:3.12-slim\nCOPY ./ngrok /usr/local/bin/ngrok\n"
        stripped, removed = strip.strip_ngrok_install(text)
        self.assertEqual(removed, 0)
        self.assertEqual(
            strip.instructions_naming_ngrok(stripped), ["COPY ./ngrok /usr/local/bin/ngrok"]
        )


class MainTests(unittest.TestCase):
    def run_main(self, text: str) -> tuple[int, str]:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Dockerfile"
            with open(path, "w", encoding="utf-8", newline="") as dockerfile:
                dockerfile.write(text)
            exit_code = strip.main([str(path)])
            with open(path, encoding="utf-8", newline="") as dockerfile:
                return exit_code, dockerfile.read()

    def test_main_rewrites_the_file_without_the_install(self):
        # v1.1.2 has no line end after its last line, and must not gain one.
        original = read("v1.1.2.Dockerfile")
        self.assertFalse(original.endswith("\n"))
        exit_code, written = self.run_main(original)
        self.assertEqual(exit_code, 0)
        self.assertEqual(written, without_lines(original, NGROK_INSTALL["v1.1.2.Dockerfile"][0]))

    def test_main_leaves_a_dockerfile_without_ngrok_as_it_is(self):
        text = "FROM python:3.12-slim\nRUN pip install uv\n"
        self.assertEqual(self.run_main(text), (0, text))

    def test_main_fails_and_changes_nothing_when_an_instruction_still_names_ngrok(self):
        text = "FROM python:3.12-slim\nCOPY ./ngrok /usr/local/bin/ngrok\n"
        self.assertEqual(self.run_main(text), (1, text))


if __name__ == "__main__":
    unittest.main()
