#!/usr/bin/env python3
"""Minimal standalone tests for pin_image_digests.py.

No pytest dependency — run directly:
    python .github/scripts/test_pin_image_digests.py

The release pins each EpicStaff image (`${IMAGE_REGISTRY:?}/<service>:${IMAGE_TAG...}`) to its
digest and keeps the registry variable, so an operator can still pull it from a registry of their
own. A required-variable guard on the tag (`${IMAGE_TAG:?...}`) must be fully replaced, with no
leftover `${IMAGE_TAG` fragment.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ruamel.yaml import YAML

SCRIPT = Path(__file__).parent / "pin_image_digests.py"


def run_pin_script(digest_map: dict[str, str], compose_yaml: str) -> tuple[int, str, dict]:
    """Runs pin_image_digests.py against a temp compose file and returns
    (exit_code, stderr, parsed_output_yaml)."""
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        digest_map_path = tmp_path / "digest-map.json"
        src_path = tmp_path / "src-compose.yaml"
        dst_path = tmp_path / "dst-compose.yaml"

        digest_map_path.write_text(json.dumps(digest_map), encoding="utf-8")
        src_path.write_text(compose_yaml, encoding="utf-8")

        result = subprocess.run(
            [sys.executable, str(SCRIPT), str(digest_map_path), str(src_path), str(dst_path)],
            capture_output=True,
            text=True,
            check=False,
        )

        parsed: dict = {}
        if dst_path.exists() and dst_path.stat().st_size > 0:
            yaml = YAML()
            with open(dst_path, encoding="utf-8") as f:
                parsed = yaml.load(f) or {}

        return result.returncode, result.stderr, parsed


class PinImageDigestsTests(unittest.TestCase):
    def test_first_party_image_is_pinned_and_keeps_the_registry_variable(self) -> None:
        for tag in [
            "${IMAGE_TAG:?}",
            "${IMAGE_TAG:?IMAGE_TAG is required — set it to a pinned release tag, e.g. IMAGE_TAG=v1.1.2.}",
            "${IMAGE_TAG:-latest}",
        ]:
            with self.subTest(tag=tag):
                compose_yaml = f"""\
services:
  webhook:
    image: ${{IMAGE_REGISTRY:?}}/webhook:{tag}
"""
                exit_code, stderr, parsed = run_pin_script(
                    {"webhook": "sha256:" + "a" * 64}, compose_yaml
                )

                self.assertEqual(exit_code, 0, msg=stderr)
                self.assertEqual(
                    parsed["services"]["webhook"]["image"],
                    f"${{IMAGE_REGISTRY:?}}/webhook@sha256:{'a' * 64}",
                )

    def test_missing_digest_map_entry_fails_loudly(self) -> None:
        """If a service can't be pinned (no digest-map.json entry) and its
        image still contains ${IMAGE_TAG, the script must fail rather than
        silently ship an unpinned/broken reference."""
        compose_yaml = """\
services:
  webhook:
    image: ${IMAGE_REGISTRY:?}/webhook:${IMAGE_TAG:?}
"""
        exit_code, stderr, _parsed = run_pin_script({}, compose_yaml)

        self.assertNotEqual(exit_code, 0)
        self.assertIn("webhook", stderr)

    def test_a_literal_registry_is_not_pinned_and_fails(self) -> None:
        """A first-party image written with a literal registry instead of ${IMAGE_REGISTRY:?}
        must not ship: an operator could not point it at a registry of their own."""
        compose_yaml = """\
services:
  webhook:
    image: ghcr.io/epicstaff/webhook:${IMAGE_TAG:?}
"""
        exit_code, stderr, _parsed = run_pin_script({"webhook": "sha256:" + "a" * 64}, compose_yaml)

        self.assertNotEqual(exit_code, 0)
        self.assertIn("webhook", stderr)

    def test_third_party_image_left_untouched(self) -> None:
        image = "${THIRD_PARTY_IMAGE_REGISTRY:?}/library/redis:8.10.3@sha256:" + "c" * 64
        compose_yaml = f"""\
services:
  redis:
    image: {image}
"""
        exit_code, stderr, parsed = run_pin_script({"redis": "sha256:" + "d" * 64}, compose_yaml)

        self.assertEqual(exit_code, 0, msg=stderr)
        self.assertEqual(parsed["services"]["redis"]["image"], image)


if __name__ == "__main__":
    unittest.main()
