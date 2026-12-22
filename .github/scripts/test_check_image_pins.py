#!/usr/bin/env python3
"""Tests for check_image_pins.py: each rule in its docstring passes good input and catches bad input.

No pytest dependency, run directly:
    python3 .github/scripts/test_check_image_pins.py
"""

import contextlib
import io
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent))

import check_image_pins as check

DIGEST = "sha256:" + "0123456789abcdef" * 4
PINNED = f"python:3.12-slim@{DIGEST}"
UNPINNED = "python:3.12-slim"

COMPOSE = "src/docker-compose.yaml"
WORKFLOW = ".github/workflows/ci.yml"

VIOLATION_LINE_RE = re.compile(r"^  (\S+):(\d+): ", re.MULTILINE)


def dockerfile(*lines: str) -> list[str]:
    """Violations reported for a Dockerfile with these lines."""
    return check.check_dockerfile("src/app/Dockerfile", list(lines))


def yaml(*lines: str, path: str = COMPOSE) -> list[str]:
    """Violations reported for a YAML file at `path` with these lines."""
    return check.check_yaml(path, list(lines))


def lines_reported(violations: list[str], path: str) -> list[int]:
    """The 1-based line numbers the violations point at, read from their `path:line:` prefix."""
    numbers = []
    for violation in violations:
        prefix = f"{path}:"
        if not violation.startswith(prefix):
            raise AssertionError(f"violation does not start with {prefix!r}: {violation!r}")
        numbers.append(int(violation[len(prefix) :].split(":", 1)[0]))
    return numbers


class ReferencePinningTest(unittest.TestCase):
    def assert_fails(self, reference: str):
        self.assertEqual(lines_reported(yaml(f"    image: {reference}"), COMPOSE), [1])

    def test_a_reference_without_a_digest_fails(self):
        for reference in [UNPINNED, "python", "registry.example.com/team/app:1.2.3"]:
            with self.subTest(reference=reference):
                self.assert_fails(reference)

    def test_a_digest_that_is_not_64_lowercase_hex_characters_fails(self):
        for digest in [
            "sha256:" + "0123456789ABCDEF" * 4,
            "sha256:" + "a" * 63,
            "sha256:" + "a" * 65,
            "sha256:" + "g" * 64,
            "sha512:" + "a" * 64,
            "a" * 64,
        ]:
            with self.subTest(digest=digest):
                self.assert_fails(f"python:3.12@{digest}")

    def test_a_digest_without_a_tag_fails(self):
        for reference in [
            f"python@{DIGEST}",
            f"registry.example.com/team/app@{DIGEST}",
            # The colon is the registry port, not a tag.
            f"registry:5000/app@{DIGEST}",
        ]:
            with self.subTest(reference=reference):
                self.assert_fails(reference)

    def test_an_invalid_tag_fails(self):
        for tag in ["-slim", ".3", "3.12!", "a" * 129]:
            with self.subTest(tag=tag):
                self.assert_fails(f"python:{tag}@{DIGEST}")

    def test_the_latest_tag_fails_even_with_a_digest(self):
        self.assert_fails(f"python:latest@{DIGEST}")

    def test_a_tag_with_a_digest_passes(self):
        for reference in [
            PINNED,
            f"redis:7@{DIGEST}",
            f"registry.example.com/team/app:1.2.3@{DIGEST}",
            f"registry:5000/app:v1_2@{DIGEST}",
            f"localhost:5000/team/app:{'a' * 128}@{DIGEST}",
        ]:
            with self.subTest(reference=reference):
                self.assertEqual(yaml(f"    image: {reference}"), [])


class VariableReferenceTest(unittest.TestCase):
    PATH = "src/app/Dockerfile"
    SHAPES = [
        f"$REGISTRY/{PINNED}",
        "docker.io/$ORG/" + PINNED,
        f"python$SUFFIX:3.12-slim@{DIGEST}",
    ]

    def test_a_variable_fails_in_every_checked_position(self):
        for reference in self.SHAPES:
            with self.subTest(reference=reference):
                lines = [
                    f"FROM {PINNED} AS base",
                    f"FROM {reference}",
                    f"COPY --from={reference} /a /a",
                    f"RUN --mount=type=bind,from={reference},target=/a true",
                ]
                self.assertEqual(lines_reported(dockerfile(*lines), self.PATH), [2, 3, 4])
                self.assertEqual(lines_reported(yaml(f"    image: {reference}"), COMPOSE), [1])

    def test_a_first_party_image_is_skipped(self):
        for value in [
            "ghcr.io/epicstaff/django:${IMAGE_TAG:?}",
            "ghcr.io/epicstaff/frontend:latest",
            "ghcr.io/epicstaff/crew",
        ]:
            with self.subTest(value=value):
                self.assertEqual(yaml(f"    image: {value}"), [])
                self.assertEqual(dockerfile(f"FROM {value}"), [])

    def test_a_look_alike_of_the_first_party_prefix_is_checked(self):
        for value in [
            "ghcr.io/epicstaff-evil/django:${IMAGE_TAG:?}",
            "ghcr.io/epicstaffx/django:1.0",
            "ghcr.io/other/epicstaff/django:1.0",
            "evil.example.com/ghcr.io/epicstaff/django:1.0",
            "${IMAGE_REGISTRY}/django:1.0",
            "${IMAGE_REGISTRY:-ghcr.io/epicstaff}/django:1.0",
            "${OTHER_REGISTRY:?}/django:1.0",
        ]:
            with self.subTest(value=value):
                self.assertEqual(lines_reported(yaml(f"    image: {value}"), COMPOSE), [1])

    def test_a_locally_built_or_registry_variable_image_passes_only_as_a_yaml_image_value(self):
        for image in [
            "es-plugins-lab-helper:${ES_PLUGINS_LAB_RUN:?}",
            "${EGRESS_LAB_NAME:?}-tools:local",
            # A first-party image under the registry variable src/docker-compose.yaml uses.
            "${IMAGE_REGISTRY:?}/django_app:${IMAGE_TAG:?}",
        ]:
            with self.subTest(image=image):
                self.assertEqual(yaml(f"    image: {image}"), [])
                self.assertEqual(lines_reported(dockerfile(f"FROM {image}"), self.PATH), [1])
                for line in [f"    container: {image}", f"      - uses: docker://{image}"]:
                    with self.subTest(line=line):
                        self.assertEqual(lines_reported(yaml(line, path=WORKFLOW), WORKFLOW), [1])

    def test_a_locally_built_image_is_matched_exactly_as_written(self):
        violations = yaml("    image: es-plugins-lab-helper:${SOME_OTHER_RUN:?}")
        self.assertEqual(lines_reported(violations, COMPOSE), [1])

    def test_an_image_under_the_third_party_registry_variable_must_still_be_pinned(self):
        prefix = "${THIRD_PARTY_IMAGE_REGISTRY:?}/"
        self.assertEqual(yaml(f"    image: {prefix}library/redis:8.10.3@{DIGEST}"), [])
        for value in [
            "library/redis:8.10.3",
            f"library/redis:latest@{DIGEST}",
            f"library/redis@{DIGEST}",
            f"library/redis:${{REDIS_TAG}}@{DIGEST}",
        ]:
            with self.subTest(value=value):
                violations = yaml(f"    image: {prefix}{value}")
                self.assertEqual(lines_reported(violations, COMPOSE), [1])


class DockerfileTest(unittest.TestCase):
    PATH = "src/app/Dockerfile"

    def reported(self, *lines: str) -> list[int]:
        return lines_reported(dockerfile(*lines), self.PATH)

    def test_scratch_passes(self):
        self.assertEqual(self.reported("FROM scratch", "FROM scratch AS empty"), [])

    def test_an_unpinned_from_fails(self):
        self.assertEqual(self.reported(f"FROM {PINNED}", f"FROM {UNPINNED} AS runtime"), [2])

    def test_an_earlier_stage_by_name_passes(self):
        lines = [
            f"FROM {PINNED} AS build",
            "FROM build AS test",
            "COPY --from=build /app /app",
            "RUN --mount=type=bind,from=build,source=/app,target=/app true",
        ]
        self.assertEqual(self.reported(*lines), [])

    def test_an_earlier_stage_by_index_passes(self):
        lines = [
            f"FROM {PINNED}",
            f"FROM {PINNED}",
            f"FROM {PINNED}",
            "COPY --from=0 /app /app",
            "COPY --from=1 /a /a",
            "RUN --mount=type=bind,from=0,target=/a true",
        ]
        self.assertEqual(self.reported(*lines), [])

    def test_a_stage_index_not_yet_defined_is_checked_as_an_image(self):
        self.assertEqual(self.reported(f"FROM {PINNED}", "COPY --from=1 /app /app"), [2])

    def test_a_from_instruction_or_a_non_ascii_digit_is_not_a_stage_index(self):
        self.assertEqual(self.reported(f"FROM {PINNED}", "FROM 0"), [2])
        stages = [f"FROM {PINNED}"] * 3
        for line in [
            "COPY --from=\u00b2 /a /a",
            "RUN --mount=type=bind,from=\u00b9,target=/a true",
            "COPY --from=\u0660 /a /a",
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(*stages, line), [4])

    def test_a_stage_name_used_before_it_is_defined_is_checked_as_an_image(self):
        lines = [
            "FROM build",
            f"FROM {PINNED} AS first",
            "COPY --from=later /app /app",
            f"FROM {PINNED} AS later",
            f"FROM {PINNED} AS build",
        ]
        self.assertEqual(self.reported(*lines), [1, 3])

    def test_the_image_after_a_platform_flag_is_checked(self):
        self.assertEqual(self.reported(f"FROM --platform=$BUILDPLATFORM {PINNED} AS build"), [])
        self.assertEqual(self.reported(f"FROM --platform=linux/amd64 {UNPINNED}"), [1])

    def test_an_image_in_copy_from_is_checked(self):
        self.assertEqual(self.reported(f"COPY --from={UNPINNED} /a /a"), [1])
        self.assertEqual(self.reported(f"COPY --chown=1000:1000 --from={UNPINNED} /a /a"), [1])
        self.assertEqual(self.reported(f"COPY --from={PINNED} /a /a"), [])

    def test_an_image_in_a_run_mount_from_is_checked(self):
        for mount in [
            f"--mount=type=bind,from={UNPINNED},source=/a,target=/a",
            f"--mount=from={UNPINNED},type=bind,target=/a",
            f"--mount=type=cache,target=/root/.cache --mount=type=bind,from={UNPINNED},target=/a",
        ]:
            with self.subTest(mount=mount):
                self.assertEqual(self.reported(f"RUN {mount} true"), [1])
        self.assertEqual(self.reported(f"RUN --mount=type=bind,from={PINNED},target=/a true"), [])
        self.assertEqual(self.reported("RUN --mount=type=cache,target=/root/.cache true"), [])

    def test_the_syntax_directive_is_checked(self):
        unpinned, pinned = "docker/dockerfile:1", f"docker/dockerfile:1.7@{DIGEST}"
        for directives, expected in [
            ([f"# syntax={unpinned}"], [1]),
            ([f"#syntax = {unpinned}"], [1]),
            ([f"# syntax={pinned}"], []),
            # Docker drops a `#!` first line, so the directive below it is still read.
            (["#!/usr/bin/env docker", f"# syntax={unpinned}"], [2]),
            (["#!/usr/bin/env docker", f"# syntax={pinned}"], []),
            # The `//` form, also below other `//` lines.
            ([f"// syntax={unpinned}"], [1]),
            (["// a comment", f"// syntax={unpinned}"], [2]),
            ([f"// syntax={pinned}"], []),
            (["// just a comment"], []),
        ]:
            with self.subTest(directives=directives):
                self.assertEqual(self.reported(*directives, f"FROM {PINNED}"), expected)

    def test_a_syntax_line_below_the_first_other_line_is_a_comment(self):
        for first_line in [f"FROM {PINNED}", "", "# a comment"]:
            with self.subTest(first_line=first_line):
                lines = [first_line, "# syntax=docker/dockerfile:1", f"FROM {PINNED}"]
                self.assertEqual(self.reported(*lines), [])

    def test_the_syntax_directive_after_a_check_directive_is_checked(self):
        lines = ["# check=skip=all", "# syntax=docker/dockerfile:1", f"FROM {PINNED}"]
        self.assertEqual(self.reported(*lines), [2])

    def test_an_unknown_directive_does_not_end_the_directives(self):
        lines = ["# futuredirective=x", "# syntax=docker/dockerfile:1", f"FROM {PINNED}"]
        self.assertEqual(self.reported(*lines), [2])

    def test_an_escape_directive_file_is_reported_on_line_one_and_not_scanned(self):
        body = [f"FROM {UNPINNED}", f"COPY --from={UNPINNED} /a /a"]
        for directives, expected in [
            (["# escape=`"], [1]),
            (["# check=skip=all", "# escape=`"], [1]),
            # The syntax directive is still checked: BuildKit pulls it before reading the body.
            (["# escape=`", "# syntax=docker/dockerfile:1"], [1, 2]),
        ]:
            with self.subTest(directives=directives):
                self.assertEqual(self.reported(*directives, *body), expected)

    def test_a_continuation_skips_comment_and_blank_lines(self):
        self.assertEqual(self.reported("FROM \\", "# a comment", "", f"  {UNPINNED}"), [1])
        self.assertEqual(self.reported("FROM \\", "# a comment", "", f"  {PINNED}"), [])
        self.assertEqual(self.reported("FROM \\", f"  {PINNED}"), [])

    def test_a_from_this_script_cannot_read_is_reported(self):
        for line in [
            # --platform with a space: the value reads as the image, the image as a stray word.
            f"FROM --platform linux/amd64 {PINNED}",
            "FROM",
            f"FROM {PINNED} {PINNED}",
            f"FROM {PINNED} extra",
            f'FROM "{PINNED}',
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(line), [1])

    def test_a_from_this_script_cannot_read_still_counts_as_a_stage(self):
        lines = [
            f"FROM {PINNED}",
            f"FROM {PINNED} {PINNED}",
            "COPY --from=1 /a /a",
            "COPY --from=2 /a /a",
        ]
        self.assertEqual(self.reported(*lines), [2, 4])

    def test_a_tab_separates_from_words(self):
        self.assertEqual(self.reported(f"FROM\t{PINNED} AS b"), [])

    def test_a_copy_from_without_a_value_is_reported(self):
        for line in ["COPY --from= /a /a", "COPY --from /a /a"]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(line), [1])

    def test_an_image_in_add_from_is_checked(self):
        self.assertEqual(self.reported(f"ADD --from={UNPINNED} /a /a"), [1])

    def test_a_mount_flag_without_equals_is_reported_before_the_command(self):
        self.assertEqual(self.reported(f"RUN --mount type=bind,from={PINNED} true"), [1])
        # After the command it is the command's argument, not BuildKit's flag.
        self.assertEqual(self.reported("RUN echo --mount x"), [])

    def test_a_flag_with_a_quote_backslash_or_non_ascii_character_is_reported_even_when_pinned(
        self,
    ):
        # BuildKit unquotes a flag and reads it byte by byte, so each of these may name the
        # pinned image or another one; every image here is pinned, so only that can fail it.
        for line in [
            f"COPY --fr\\om={PINNED} /a /a",
            f'COPY --"from"={PINNED} /a /a',
            f"ADD --'from'={PINNED} /a /a",
            f"COPY --exclude=x\u0105--from={PINNED} /a /a",
            f"FROM --plat\\form=linux/amd64 {PINNED}",
            f'RUN --"mount"=type=bind,from={PINNED},target=/a true',
            f"RUN --mo\\unt=type=bind,from={PINNED},target=/a true",
            f"RUN --mount=type=bind,fr\\om={PINNED},target=/a true",
            f"RUN --mount=type=bind,\\from={PINNED},target=/a true",
            f'RUN --mount=type=bind,"from={PINNED}",target=/a true',
            f'RUN --mount="type=bind,from={PINNED},target=/a" true',
            f"RUN --mount='type=bind,from={PINNED},target=/a' true",
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(line), [1])

    def test_plain_flags_and_quotes_in_the_command_after_them_pass(self):
        self.assertEqual(self.reported(f"FROM --platform=linux/amd64 {PINNED}"), [])
        self.assertEqual(self.reported(f"FROM {PINNED}", "COPY --from=0 --chown=1:1 /a /a"), [])
        command = 'echo "quoted \\"text\\" \u00e9"'
        line = f"RUN --mount=type=bind,from={PINNED},target=/a {command}"
        self.assertEqual(self.reported(line), [])

    def test_a_line_with_an_invisible_character_or_non_ascii_whitespace_is_reported(self):
        # Invisible characters, and whitespace Python splits on but Docker does not.
        for character in [
            "\x00",
            "\x0c",
            "\x1f",
            "\x7f",
            "\x85",
            "\xa0",
            "\u1680",
            "\u2003",
            "\u2028",
            "\u202f",
            "\u3000",
        ]:
            for line in [f"RUN echo a{character}b", f"# a{character}comment"]:
                with self.subTest(line=line):
                    self.assertEqual(self.reported(f"FROM {PINNED}", line, "RUN true"), [2])

    def test_non_ascii_whitespace_cannot_end_the_flags_before_an_unpinned_mount(self):
        # Python splits on the em space, so the flag scan stops at `x` and the quoted mount
        # field is never read; BuildKit reads one flag on through it and mounts the image.
        line = (
            "RUN --mount=type=cache,target=/c\u2003x "
            f'--mount=type=bind,from=builder,"from={UNPINNED}",target=/m true'
        )
        self.assertEqual(self.reported(f"FROM {PINNED} AS builder", line), [2])

    def test_a_heredoc_name_with_a_backslash_is_reported(self):
        # Docker ends the heredoc at the raw `EOF\` line and reads the next line as an
        # instruction; joined to `EOF\` as a continuation, it would never be checked.
        body_and_unpinned_copy = ["body", "EOF\\", f"COPY --from={UNPINNED} / /"]
        for lines in [
            ["RUN <<'EOF\\' cat", *body_and_unpinned_copy],
            ['RUN <<"EOF\\\\" cat', "body", "EOF\\", f"FROM {UNPINNED}"],
            ["COPY <<'EOF\\' /dest", *body_and_unpinned_copy],
            ["ONBUILD RUN <<'EOF\\' cat", *body_and_unpinned_copy],
        ]:
            with self.subTest(lines=lines):
                self.assertIn(2, self.reported(f"FROM {PINNED}", *lines))

    def test_a_plain_heredoc_passes(self):
        lines = [f"FROM {PINNED}", "RUN <<EOF", "echo hi", "EOF", f"FROM {PINNED}"]
        self.assertEqual(self.reported(*lines), [])

    def test_a_mount_from_field_is_read_in_any_case(self):
        for mount in [
            f"--mount=type=bind,FROM={UNPINNED}",
            f"--mount=type=bind,From={UNPINNED},target=/a",
        ]:
            with self.subTest(mount=mount):
                self.assertEqual(self.reported(f"RUN {mount} true"), [1])

    def test_a_mount_from_without_a_value_is_reported(self):
        self.assertEqual(self.reported("RUN --mount=type=bind,from=,target=/a true"), [1])

    def test_onbuild_instructions_are_checked_against_the_stages_so_far(self):
        lines = [
            f"FROM {PINNED} AS build",
            "ONBUILD COPY --from=build /a /a",
            f"ONBUILD COPY --from={UNPINNED} /a /a",
        ]
        self.assertEqual(self.reported(*lines), [3])
        self.assertEqual(
            self.reported(f"ONBUILD RUN --mount=type=bind,from={PINNED},target=/a true"), []
        )

    def test_commented_lines_are_ignored(self):
        lines = [
            f"FROM {PINNED}",
            f"# FROM {UNPINNED}",
            f"  # COPY --from={UNPINNED} /a /a",
            f"#RUN --mount=type=bind,from={UNPINNED},target=/a true",
        ]
        self.assertEqual(self.reported(*lines), [])

    def test_instructions_and_stage_names_are_case_insensitive(self):
        self.assertEqual(self.reported(f"from {UNPINNED}"), [1])
        self.assertEqual(self.reported(f"copy --from={UNPINNED} /a /a"), [1])
        self.assertEqual(
            self.reported(f"run --mount=type=bind,from={UNPINNED},target=/a true"), [1]
        )
        lines = [
            f"from {PINNED} As Builder",
            "FROM builder",
            "COPY --from=BUILDER /a /a",
        ]
        self.assertEqual(self.reported(*lines), [])


class YamlTest(unittest.TestCase):
    def reported(self, *lines: str, path: str = COMPOSE) -> list[int]:
        return lines_reported(yaml(*lines, path=path), path)

    def test_an_image_in_mapping_and_list_form_is_checked(self):
        lines = [
            "services:",
            "  web:",
            f"    image: {UNPINNED}",
            f"    image: {PINNED}",
            "steps:",
            f"  - image: {UNPINNED}",
            f"  - image: {PINNED}",
        ]
        self.assertEqual(self.reported(*lines), [3, 6])

    def test_quotes_comments_and_anchors_are_stripped_from_the_value(self):
        for value in [
            f'"{PINNED}"',
            f"'{PINNED}'",
            f"{PINNED} # the 3.12 slim image",
            f'"{PINNED}"  # quoted, then a comment',
            f'&base "{PINNED}"',
            "&app ghcr.io/epicstaff/django:${IMAGE_TAG:?}",
        ]:
            with self.subTest(value=value):
                self.assertEqual(self.reported(f"    image: {value}"), [])

    def test_a_quoted_unpinned_image_fails(self):
        self.assertEqual(self.reported(f'    image: "{UNPINNED}"'), [1])
        self.assertEqual(self.reported(f"    image: &base {UNPINNED}  # base"), [1])

    def test_commented_lines_are_ignored(self):
        lines = [
            f"#    image: {UNPINNED}",
            f"    # image: {UNPINNED}",
            f"  # - uses: docker://{UNPINNED}",
            f"  # container: {UNPINNED}",
        ]
        self.assertEqual(self.reported(*lines, path=WORKFLOW), [])

    def test_a_container_scalar_is_checked_only_in_a_workflow(self):
        line = f"    container: {UNPINNED}"
        self.assertEqual(self.reported(line, path=WORKFLOW), [1])
        self.assertEqual(self.reported(line, path=".github/workflows/release.yaml"), [1])
        self.assertEqual(self.reported(line, path=COMPOSE), [])
        self.assertEqual(self.reported(f"    container: {PINNED}", path=WORKFLOW), [])

    def test_a_container_mapping_is_checked_through_its_image(self):
        lines = [
            "jobs:",
            "  test:",
            "    container:",
            f"      image: {UNPINNED}",
            "      options: --cpus 1",
        ]
        self.assertEqual(self.reported(*lines, path=WORKFLOW), [4])

    def test_service_images_in_a_workflow_are_checked(self):
        lines = [
            "    services:",
            "      redis:",
            "        image: redis:7",
            "        ports: ['6379:6379']",
        ]
        self.assertEqual(self.reported(*lines, path=WORKFLOW), [3])

    def test_a_docker_action_is_checked(self):
        self.assertEqual(self.reported(f"      - uses: docker://{UNPINNED}", path=WORKFLOW), [1])
        self.assertEqual(self.reported(f"        uses: 'docker://{UNPINNED}'", path=WORKFLOW), [1])
        self.assertEqual(self.reported(f"      - uses: docker://{PINNED}", path=WORKFLOW), [])

    def test_a_repository_action_is_not_checked(self):
        lines = [
            "      - uses: actions/checkout@11d5960a326750d5838078e36cf38b85af677262 # v4.4.0",
            "        uses: owner/repo/path@v1",
        ]
        self.assertEqual(self.reported(*lines, path=WORKFLOW), [])

    def test_a_quoted_or_spaced_image_key_is_checked(self):
        for line in [f"image : {UNPINNED}", f'"image": {UNPINNED}', f"'image': {UNPINNED}"]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(line), [1])

    def test_every_document_of_a_multi_document_file_is_checked(self):
        self.assertEqual(self.reported("---", f"image: {UNPINNED}"), [2])

    def test_an_image_value_not_on_the_key_line_is_reported(self):
        # Every value here is pinned, so only the shape can fail the line.
        cases = [
            ["image:", f"  {PINNED}"],
            ["image: |", f"  {PINNED}"],
            ["image: >-", f"  {PINNED}"],
            ["image: *base"],
            [f"image: !!str {PINNED}"],
            [f'image: "{PINNED}', '  continued"'],
            ["image: &a", f"  {PINNED}"],
        ]
        for lines in cases:
            with self.subTest(lines=lines):
                self.assertEqual(self.reported(*lines), [1])

    def test_an_image_value_with_trailing_junk_is_reported(self):
        self.assertEqual(self.reported(f"image: {PINNED} }}"), [1])

    def test_a_docker_scheme_on_an_image_value_is_stripped(self):
        self.assertEqual(self.reported(f"image: docker://{PINNED}"), [])

    def test_a_flow_style_image_key_is_reported_even_when_pinned(self):
        for lines, path in [
            ([f"container: {{ image: {PINNED} }}"], WORKFLOW),
            ([f"- {{ image: {PINNED} }}"], COMPOSE),
            ([f"services: {{ redis: {{ image: {PINNED} }} }}"], COMPOSE),
            ([f"- {{ uses: docker://{PINNED} }}"], WORKFLOW),
        ]:
            with self.subTest(lines=lines):
                self.assertEqual(self.reported(*lines, path=path), [1])

    def test_a_flow_style_mapping_without_a_checked_key_passes(self):
        for line in [
            "- { uses: actions/x@11d5960a326750d5838078e36cf38b85af677262 }",
            "x: { a: ${VAR:-b} }",
            "if: ${{ contains(x, '{') }}",
        ]:
            with self.subTest(line=line):
                self.assertEqual(self.reported(line, path=WORKFLOW), [])

    def test_a_workflow_container_must_be_a_scalar_on_its_line_or_a_nested_mapping(self):
        self.assertEqual(self.reported("container:", f"  {PINNED}", path=WORKFLOW), [1])
        self.assertEqual(self.reported("container: ${{ matrix.image }}", path=WORKFLOW), [1])
        self.assertEqual(self.reported("container:", path=WORKFLOW), [1])
        self.assertEqual(self.reported("container:", f"  image: {PINNED}", path=WORKFLOW), [])
        # Not indented under container:, so it is a sibling key and container has no value.
        self.assertEqual(self.reported("container:", f"image: {PINNED}", path=WORKFLOW), [1])

    def test_a_container_key_outside_a_workflow_is_not_checked(self):
        self.assertEqual(self.reported("container:", f"  {PINNED}", path=COMPOSE), [])


class RepositoryScanTest(unittest.TestCase):
    """Runs main() over a temporary git repository: which files are scanned, and the output."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def write(self, path: str, *lines: str, tracked: bool = True) -> None:
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        if tracked:
            subprocess.run(["git", "add", "--", path], cwd=self.root, check=True)

    def run_main(self) -> tuple[int, str]:
        output = io.StringIO()
        with mock.patch.object(check, "REPO_ROOT", self.root), contextlib.redirect_stdout(output):
            exit_code = check.main()
        return exit_code, output.getvalue()

    def reported_paths(self, output: str) -> set[str]:
        """The paths named by the `  <path>:<line>: ...` violation lines of the output."""
        return {match.group(1) for match in VIOLATION_LINE_RE.finditer(output)}

    def test_which_files_are_scanned(self):
        scanned = [
            "Dockerfile",
            "src/service/Dockerfile",
            "src/service/Dockerfile.dev",
            "src/a/b/web.Dockerfile",
            "src/a/Containerfile",
            "src/a/b/Containerfile.prod",
            "src/a/web.Containerfile",
            "src/a/dockerfile",
            "src/a/CONTAINERFILE.prod",
            "src/a/compose.yaml",
            "src/a/b/c/compose.yml",
            "src/a/compose.YML",
            # Only the top-level docs/ and libraries/ are excluded.
            "src/service/docs/Dockerfile",
            "src/libraries/Dockerfile",
            "src/mydocs/Dockerfile",
            "src/docs-site/compose.yaml",
        ]
        not_scanned = [
            "src/notes.txt",
            "src/Dockerfile-old",
            "src/a/Containerfile-old",
            "src/a/Dockerfile.dockerignore",
            "docs/Dockerfile",
            "docs/examples/compose.yaml",
            "libraries/vendor/Dockerfile",
        ]
        # Each file is unpinned both as a Dockerfile and as YAML, so a scanned one is reported
        # whichever way it is read.
        content = [f"FROM {UNPINNED}", f"image: {UNPINNED}"]
        for path in [*scanned, *not_scanned]:
            self.write(path, *content)
        for path in ["node_modules/pkg/Dockerfile", "src/untracked/compose.yaml"]:
            self.write(path, *content, tracked=False)

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1)
        self.assertEqual(self.reported_paths(output), set(scanned))

    def test_a_violation_names_the_relative_path_and_line(self):
        self.write(
            "src/service/Dockerfile",
            "# syntax=docker/dockerfile:1.7@" + DIGEST,
            "",
            f"FROM {PINNED} AS build",
            f"FROM {UNPINNED}",
        )
        self.write(".github/workflows/ci.yml", "jobs:", "  test:", f"    container: {UNPINNED}")

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1)
        violation_lines = [line.strip() for line in output.splitlines() if UNPINNED in line]
        self.assertEqual(len(violation_lines), 2)
        self.assertTrue(
            any(
                line.startswith(f".github/workflows/ci.yml:3: {UNPINNED}")
                for line in violation_lines
            ),
            violation_lines,
        )
        self.assertTrue(
            any(
                line.startswith(f"src/service/Dockerfile:4: {UNPINNED}") for line in violation_lines
            ),
            violation_lines,
        )

    def test_a_tracked_file_with_a_non_ascii_path_is_scanned(self):
        self.write("src/é/Dockerfile", f"FROM {UNPINNED}")

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1)
        self.assertEqual(self.reported_paths(output), {"src/é/Dockerfile"})

    def test_a_syntax_directive_after_a_byte_order_mark_is_checked(self):
        file = self.root / "src/service/Dockerfile"
        file.parent.mkdir(parents=True)
        file.write_text(f"\ufeff# syntax=docker/dockerfile:1\nFROM {PINNED}\n", encoding="utf-8")
        subprocess.run(["git", "add", "--", "src/service/Dockerfile"], cwd=self.root, check=True)

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1)
        self.assertIn("src/service/Dockerfile:1: docker/dockerfile:1", output)

    def write_bytes(self, path: str, content: bytes) -> None:
        """Write `content` to `path` untouched and track it."""
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content)
        subprocess.run(["git", "add", "--", path], cwd=self.root, check=True)

    def write_text(self, path: str, text: str) -> None:
        """Write `text` to `path` as UTF-8 bytes, untouched, and track it."""
        self.write_bytes(path, text.encode("utf-8"))

    # Characters str.splitlines() breaks on that Docker does not: only a line feed ends a line.
    NOT_LINE_BREAKS = ["\x0c", "\x0b", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]

    def test_only_a_line_feed_ends_a_dockerfile_line(self):
        # A backslash before the line feed joins the next line, so the unpinned FROM is a RUN
        # argument; any other character after it ends the RUN on its own line.
        self.write_text(
            "src/service/Dockerfile", f"FROM {PINNED}\nRUN echo hi \\\nFROM {UNPINNED}\n"
        )

        self.assertEqual(self.run_main(), (0, "Image pins: OK\n"))

        for separator in self.NOT_LINE_BREAKS:
            with self.subTest(separator=separator):
                self.write_text(
                    "src/service/Dockerfile",
                    f"FROM {PINNED}\nRUN echo hi \\{separator}\nFROM {UNPINNED}\n",
                )

                exit_code, output = self.run_main()

                self.assertEqual(exit_code, 1, output)
                self.assertIn(f"src/service/Dockerfile:3: {UNPINNED}", output)

    def test_a_line_python_reads_as_blank_or_comment_is_reported_on_its_line(self):
        # Python strips these characters, so the line looks blank or a comment and the RUN
        # continues into the unpinned FROM; BuildKit ends the RUN there and builds that FROM.
        for middle_line in ["\x1c", "\x1f# c"]:
            with self.subTest(middle_line=middle_line):
                self.write_text(
                    "src/service/Dockerfile",
                    f"FROM {PINNED}\nRUN echo hi \\\n{middle_line}\nFROM {UNPINNED}\n",
                )

                exit_code, output = self.run_main()

                self.assertEqual(exit_code, 1, output)
                self.assertEqual(self.reported_lines(output), [3])

    def test_an_undecodable_byte_in_a_dockerfile_is_reported_on_its_line(self):
        self.write_bytes(
            "src/service/Dockerfile", f"FROM {PINNED}\n# \xff\nRUN true\n".encode("latin-1")
        )

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1, output)
        self.assertEqual(self.reported_lines(output), [2])

    def test_non_ascii_letters_and_a_tab_indented_continuation_pass(self):
        self.write_text(
            "src/service/Dockerfile",
            f'# caf\u00e9 \u0105\nFROM {PINNED}\nRUN echo "\u00e9\u4e2d" \\\n\t&& echo done\n',
        )

        self.assertEqual(self.run_main(), (0, "Image pins: OK\n"))

    def reported_lines(self, output: str) -> list[int]:
        """The line numbers named by the `  <path>:<line>: ...` violation lines of the output."""
        return [int(match.group(2)) for match in VIOLATION_LINE_RE.finditer(output)]

    def test_a_yaml_comment_ends_at_every_yaml_line_break(self):
        # A YAML parser reads the image key after these as a key, not as part of the comment.
        for separator in ["\x85", "\u2028", "\u2029", "\r"]:
            with self.subTest(separator=separator):
                self.write_text(
                    "src/docker-compose.yaml",
                    f"services:\n  a:\n    # note{separator}    image: {UNPINNED}\n",
                )

                exit_code, output = self.run_main()

                self.assertEqual(exit_code, 1, output)
                self.assertIn(f"src/docker-compose.yaml:4: {UNPINNED}", output)

    def test_a_crlf_pair_is_one_yaml_line_break(self):
        self.write_text(
            "src/docker-compose.yaml", f"services:\r\n  a:\r\n    image: {UNPINNED}\r\n"
        )

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1, output)
        self.assertIn(f"src/docker-compose.yaml:3: {UNPINNED}", output)

    def test_crlf_line_endings_keep_line_numbers_and_continuations(self):
        self.write_text("src/service/Dockerfile", f"FROM {PINNED}\r\nFROM {UNPINNED}\r\n")

        exit_code, output = self.run_main()

        self.assertEqual(exit_code, 1)
        self.assertIn(f"src/service/Dockerfile:2: {UNPINNED}", output)

        self.write_text(
            "src/service/Dockerfile", f"FROM {PINNED}\r\nRUN echo hi \\\r\nFROM {UNPINNED}\r\n"
        )

        self.assertEqual(self.run_main(), (0, "Image pins: OK\n"))

    def test_a_clean_tree_exits_zero_with_the_ok_message(self):
        self.write("src/service/Dockerfile", f"FROM {PINNED} AS build", "FROM build")
        self.write("src/docker-compose.yaml", "services:", "  web:", f"    image: {PINNED}")

        self.assertEqual(self.run_main(), (0, "Image pins: OK\n"))


if __name__ == "__main__":
    unittest.main()
