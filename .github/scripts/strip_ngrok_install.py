#!/usr/bin/env python3
"""Remove the ngrok install from a webhook Dockerfile before the image is built.

Run by .github/workflows/build-and-push.yml on the Dockerfile of the ref being built.
A release tag cut while the webhook service still opened ngrok tunnels installs the
ngrok agent in its Dockerfile. EpicStaff may not distribute that agent, and a tag is a
fixed snapshot, so the rebuild of such a release removes the install here instead.

Removed: every RUN or ARG instruction that names ngrok, with the comment lines directly
above it. Then every remaining instruction is checked; a comment may still name ngrok,
because a comment is not part of the image. Exit code 1 means an instruction still
names ngrok and the image must not be built.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# Not after a letter or a digit: pyngrok, the Python library, is not the agent, and an
# instruction that installs it must stay.
NGROK = re.compile(r"(?<![a-z0-9])ngrok", re.IGNORECASE)
REMOVABLE_INSTRUCTIONS = frozenset({"RUN", "ARG"})


def _is_comment(line: str) -> bool:
    return line.strip().startswith("#")


def _names_ngrok(line: str) -> bool:
    """A comment never counts: it is not part of the image."""
    return not _is_comment(line) and bool(NGROK.search(line))


def strip_ngrok_install(text: str) -> tuple[str, int]:
    """Return the Dockerfile text without its ngrok install, and how many instructions went."""
    lines = text.splitlines()
    kept: list[str] = []
    comments_above: list[str] = []
    removed = 0
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if _is_comment(line):
            comments_above.append(line)
            continue
        if not line.strip():
            kept.extend(comments_above)
            comments_above = []
            kept.append(line)
            continue
        instruction = [line]
        continues = line.rstrip().endswith("\\")
        while continues and index < len(lines):
            following = lines[index]
            index += 1
            instruction.append(following)
            # A comment or an empty line inside a continued instruction does not end it.
            if following.strip() and not _is_comment(following):
                continues = following.rstrip().endswith("\\")
        keyword = line.split(None, 1)[0].upper()
        if keyword in REMOVABLE_INSTRUCTIONS and any(map(_names_ngrok, instruction)):
            removed += 1
            comments_above = []
            continue
        kept.extend(comments_above)
        comments_above = []
        kept.extend(instruction)
    kept.extend(comments_above)
    if not removed:
        return text, 0
    stripped = "\n".join(kept)
    return (stripped + "\n" if text.endswith("\n") else stripped), removed


def instructions_naming_ngrok(text: str) -> list[str]:
    """Lines outside comments that still name ngrok."""
    return [line.strip() for line in text.splitlines() if _names_ngrok(line)]


def main(arguments: list[str]) -> int:
    if len(arguments) != 1:
        print("usage: strip_ngrok_install.py <Dockerfile>", file=sys.stderr)
        return 2
    path = Path(arguments[0])
    stripped, removed = strip_ngrok_install(path.read_text(encoding="utf-8"))
    remaining = instructions_naming_ngrok(stripped)
    if remaining:
        print(f"::error::{path} still names ngrok outside comments:", file=sys.stderr)
        for line in remaining:
            print(f"  {line}", file=sys.stderr)
        return 1
    if removed:
        path.write_text(stripped, encoding="utf-8", newline="\n")
        print(f"Removed {removed} ngrok instruction(s) from {path}.")
    else:
        print(f"{path} has no ngrok install.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
