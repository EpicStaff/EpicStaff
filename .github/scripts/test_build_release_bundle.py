#!/usr/bin/env python3
"""Standalone tests for build_release_bundle.py.

No pytest dependency — run directly (needs ruamel.yaml, and PyYAML for the envtool test):
    python .github/scripts/test_build_release_bundle.py
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIRECTORY = Path(__file__).resolve().parent
REPOSITORY_ROOT = SCRIPT_DIRECTORY.parents[1]
sys.path.insert(0, str(SCRIPT_DIRECTORY))

from build_release_bundle import (
    ENVTOOL_KIT,
    INSTALL_DOC,
    BundleError,
    build_bundle,
    collect_bind_sources,
)


def compose_with_volumes(*volumes) -> dict:
    return {"services": {"service": {"volumes": list(volumes)}}}


class CollectBindSourcesTest(unittest.TestCase):
    def test_short_syntax_bind_is_collected(self):
        compose = compose_with_volumes("./redis.conf:/usr/local/etc/redis/redis.conf:ro")
        self.assertEqual(collect_bind_sources(compose), ["redis.conf"])

    def test_named_volumes_are_ignored(self):
        compose = compose_with_volumes(
            "media_data:/media", {"type": "volume", "source": "data", "target": "/data"}
        )
        self.assertEqual(collect_bind_sources(compose), [])

    def test_long_syntax_bind_is_collected(self):
        compose = compose_with_volumes(
            {
                "type": "bind",
                "source": "./nginx/docker-entrypoint.d/16-check-ssl-mode.envsh",
                "target": "/x",
            }
        )
        self.assertEqual(
            collect_bind_sources(compose), ["nginx/docker-entrypoint.d/16-check-ssl-mode.envsh"]
        )

    def test_directory_source_keeps_no_trailing_slash(self):
        compose = compose_with_volumes("./nginx/templates/:/etc/nginx/templates:ro")
        self.assertEqual(collect_bind_sources(compose), ["nginx/templates"])

    def test_every_service_counts(self):
        compose = {
            "services": {
                "redis": {"volumes": ["./redis.conf:/r"]},
                "plugins_db": {"profiles": ["plugins"], "volumes": ["./plugins_db/init:/i:ro"]},
            }
        }
        self.assertEqual(collect_bind_sources(compose), ["plugins_db/init", "redis.conf"])

    def test_duplicates_are_collapsed(self):
        compose = compose_with_volumes("./redis.conf:/a", "./redis.conf:/b")
        self.assertEqual(collect_bind_sources(compose), ["redis.conf"])

    def test_absolute_source_fails(self):
        with self.assertRaises(BundleError):
            collect_bind_sources(compose_with_volumes("/etc/hosts:/etc/hosts:ro"))

    def test_absolute_long_syntax_source_fails(self):
        with self.assertRaises(BundleError):
            collect_bind_sources(
                compose_with_volumes({"type": "bind", "source": "/srv/x", "target": "/x"})
            )

    def test_home_relative_source_fails(self):
        with self.assertRaises(BundleError):
            collect_bind_sources(compose_with_volumes("~/certs:/certs"))

    def test_interpolated_source_fails(self):
        with self.assertRaises(BundleError):
            collect_bind_sources(compose_with_volumes("./${CERTS_DIRECTORY}:/certs"))

    def test_source_outside_compose_directory_fails(self):
        with self.assertRaises(BundleError):
            collect_bind_sources(compose_with_volumes("../frontend/dist:/dist"))


def run_git(repository: Path, *arguments: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=test", "-c", "user.email=test@example.com", *arguments],
        cwd=repository,
        check=True,
        capture_output=True,
    )


COMPOSE_TEXT = """\
services:
  redis:
    volumes:
      - ./redis.conf:/usr/local/etc/redis/redis.conf:ro
  nginx:
    volumes:
      - type: bind
        source: ./nginx
        target: /etc/nginx/extra
"""


class BuildBundleTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_directory.cleanup)
        base = Path(self.temporary_directory.name)
        self.repository = base / "repository"
        self.output = base / "output"
        self.output.mkdir()
        self.repository.mkdir()
        files = {path: f"content of {path}\n" for path in ENVTOOL_KIT}
        files[INSTALL_DOC] = "# Install\n"
        files["src/redis.conf"] = "maxmemory 1gb\n"
        files["src/nginx/entry.envsh"] = "echo entry\n"
        files["src/docker-compose.yaml"] = COMPOSE_TEXT
        for relative_path, text in files.items():
            path = self.repository / relative_path
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        (self.repository / "src/nginx/entry.envsh").chmod(0o755)
        run_git(self.repository, "init", "-q")
        run_git(self.repository, "add", ".")
        run_git(self.repository, "commit", "-q", "-m", "fixture")
        self.compose_file = self.repository / "src/docker-compose.yaml"

    def build(self, compose_file: Path | None = None) -> tarfile.TarFile:
        archive_path = build_bundle(
            self.repository, compose_file or self.compose_file, "v9.9.9", self.output
        )
        self.assertEqual(archive_path, self.output / "epicstaff-v9.9.9.tar.gz")
        return self.enterContext(tarfile.open(archive_path, "r:gz"))

    def test_archive_contains_kit_install_doc_and_mounts(self):
        names = set(self.build().getnames())
        expected = {
            "epicstaff-v9.9.9/INSTALL.md",
            "epicstaff-v9.9.9/src/docker-compose.yaml",
            "epicstaff-v9.9.9/src/redis.conf",
            "epicstaff-v9.9.9/src/nginx/entry.envsh",
        } | {f"epicstaff-v9.9.9/{path}" for path in ENVTOOL_KIT}
        self.assertLessEqual(expected, names)

    def test_install_doc_is_not_shipped_under_its_repository_path(self):
        self.assertNotIn(f"epicstaff-v9.9.9/{INSTALL_DOC}", self.build().getnames())

    def test_executable_bit_is_kept(self):
        member = self.build().getmember("epicstaff-v9.9.9/src/nginx/entry.envsh")
        self.assertTrue(member.mode & 0o111)

    def test_members_are_owned_by_root_with_normalized_modes(self):
        (self.repository / "src/redis.conf").chmod(0o664)
        members = {member.name: member for member in self.build().getmembers()}
        for member in members.values():
            self.assertEqual(
                (member.uid, member.gid, member.uname, member.gname), (0, 0, "root", "root")
            )
        self.assertEqual(members["epicstaff-v9.9.9/src/redis.conf"].mode, 0o644)
        self.assertEqual(members["epicstaff-v9.9.9/src/nginx/entry.envsh"].mode, 0o755)

    def test_untracked_file_in_mounted_directory_is_excluded(self):
        (self.repository / "src/nginx/secret.key").write_text("private\n", encoding="utf-8")
        self.assertNotIn("epicstaff-v9.9.9/src/nginx/secret.key", self.build().getnames())

    def test_untracked_mount_source_fails(self):
        self.compose_file.write_text(
            COMPOSE_TEXT + "  extra:\n    volumes:\n      - ./missing.conf:/m\n"
        )
        with self.assertRaises(BundleError) as caught:
            self.build()
        self.assertIn("missing.conf", str(caught.exception))

    def test_given_compose_file_is_packed(self):
        outside = Path(self.temporary_directory.name) / "pinned-compose.yaml"
        outside.write_text(COMPOSE_TEXT + "# pinned\n", encoding="utf-8")
        member = self.build(outside).extractfile("epicstaff-v9.9.9/src/docker-compose.yaml")
        self.assertEqual(member.read(), outside.read_bytes())

    def test_image_list_names_each_image_once_with_its_registry_variable_and_services(self):
        compose_text = (
            COMPOSE_TEXT
            + f"""\
  django_app:
    image: ${{IMAGE_REGISTRY:?}}/django_app@sha256:{"a" * 64}
  django_jobs:
    image: ${{IMAGE_REGISTRY:?}}/django_app@sha256:{"a" * 64}
  cache:
    image: ${{THIRD_PARTY_IMAGE_REGISTRY:?}}/library/redis:8.10.3@sha256:{"b" * 64}
"""
        )
        compose_file = Path(self.temporary_directory.name) / "pinned-compose.yaml"
        compose_file.write_text(compose_text, encoding="utf-8")

        image_list = self.build(compose_file).extractfile("epicstaff-v9.9.9/images.txt").read()

        self.assertEqual(
            image_list.decode("utf-8"),
            f"IMAGE_REGISTRY django_app:v9.9.9@sha256:{'a' * 64} django_app,django_jobs\n"
            f"THIRD_PARTY_IMAGE_REGISTRY library/redis:8.10.3@sha256:{'b' * 64} cache\n",
        )

    def test_an_image_without_a_registry_variable_fails(self):
        for image in [
            f"ghcr.io/epicstaff/django_app@sha256:{'a' * 64}",
            f"redis:8.10.3@sha256:{'b' * 64}",
            f"${{IMAGE_REGISTRY:-ghcr.io/epicstaff}}/django_app@sha256:{'a' * 64}",
        ]:
            with self.subTest(image=image):
                self.compose_file.write_text(
                    COMPOSE_TEXT + f"  django_app:\n    image: {image}\n", encoding="utf-8"
                )
                with self.assertRaises(BundleError) as caught:
                    self.build()
                self.assertIn("django_app", str(caught.exception))

    def test_every_tracked_guide_next_to_install_doc_ships_at_the_top(self):
        guides = self.repository / ".github/release-bundle"
        (guides / "INSTALL-NO-INTERNET.md").write_text("# No internet\n", encoding="utf-8")
        run_git(self.repository, "add", ".")
        run_git(self.repository, "commit", "-q", "-m", "guide")
        (guides / "DRAFT.md").write_text("# Untracked\n", encoding="utf-8")

        names = set(self.build().getnames())

        self.assertIn("epicstaff-v9.9.9/INSTALL-NO-INTERNET.md", names)
        self.assertNotIn("epicstaff-v9.9.9/DRAFT.md", names)

    def test_tag_with_path_separator_fails(self):
        with self.assertRaises(BundleError):
            build_bundle(self.repository, self.compose_file, "v1/../x", self.output)

    def test_empty_tag_fails(self):
        with self.assertRaises(BundleError):
            build_bundle(self.repository, self.compose_file, "", self.output)


class RealRepositoryTest(unittest.TestCase):
    """Run against this checkout, so a new bind mount without its file fails the PR, not the release."""

    def test_every_mount_in_the_real_compose_file_is_tracked(self):
        from ruamel.yaml import YAML

        compose = YAML(typ="safe").load(
            (REPOSITORY_ROOT / "src/docker-compose.yaml").read_text(encoding="utf-8")
        )
        for source in collect_bind_sources(compose):
            tracked = subprocess.run(
                ["git", "ls-files", "--", f"src/{source}"],
                cwd=REPOSITORY_ROOT,
                check=True,
                capture_output=True,
                text=True,
            ).stdout
            self.assertTrue(tracked.strip(), f"src/{source} is mounted but not tracked")

    def test_envtool_runs_from_the_bundle(self):
        with tempfile.TemporaryDirectory() as temporary:
            temporary_path = Path(temporary)
            archive_path = build_bundle(
                REPOSITORY_ROOT, REPOSITORY_ROOT / "src/docker-compose.yaml", "test", temporary_path
            )
            with tarfile.open(archive_path, "r:gz") as archive:
                archive.extractall(temporary_path, filter="data")
            bundle = temporary_path / "epicstaff-test"
            result = subprocess.run(
                [sys.executable, "scripts/envtool.py", "--dev"],
                cwd=bundle,
                capture_output=True,
                text=True,
                check=False,
                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((bundle / "src/.env").is_file())


REGISTRY_VARIABLE_IMAGE_RE = re.compile(
    r"^\$\{(?:IMAGE_REGISTRY|THIRD_PARTY_IMAGE_REGISTRY):\?\}/[^$\s]+@sha256:[0-9a-f]{64}$"
)
FIRST_PARTY_PREFIX_IN_SOURCE = "${IMAGE_REGISTRY:?}/"


class ReleasePipelineTest(unittest.TestCase):
    """The real compose file through the release steps (strip build blocks, pin digests, build the
    bundle), as publish_release.yml runs them: the bundle an operator gets pulls every image from
    a registry variable they can point at their own registry, and every image stays digest-pinned."""

    @classmethod
    def setUpClass(cls):
        from ruamel.yaml import YAML

        cls.temporary_directory = tempfile.TemporaryDirectory()
        base = Path(cls.temporary_directory.name)
        source_compose = REPOSITORY_ROOT / "src/docker-compose.yaml"
        source = YAML(typ="safe").load(source_compose.read_text(encoding="utf-8"))
        # The digest map the build-and-push workflow produces: one entry per first-party image.
        digest_map = {}
        for service in source["services"].values():
            image = (service or {}).get("image", "")
            if image.startswith(FIRST_PARTY_PREFIX_IN_SOURCE):
                name = re.split(r"[:@]", image.removeprefix(FIRST_PARTY_PREFIX_IN_SOURCE))[0]
                digest_map[name] = "sha256:" + "e" * 64
        (base / "digest-map.json").write_text(json.dumps(digest_map), encoding="utf-8")
        release_compose = base / "docker-compose.yaml"
        for step in (
            ["strip_build_blocks.py", str(source_compose), str(release_compose)],
            [
                "pin_image_digests.py",
                str(base / "digest-map.json"),
                str(release_compose),
                str(release_compose),
            ],
        ):
            subprocess.run(
                [sys.executable, str(SCRIPT_DIRECTORY / step[0]), *step[1:]],
                check=True,
                capture_output=True,
            )
        output = base / "output"
        output.mkdir()
        archive_path = build_bundle(REPOSITORY_ROOT, release_compose, "v9.9.9", output)
        with tarfile.open(archive_path, "r:gz") as archive:
            archive.extractall(output, filter="data")
        cls.bundle = output / "epicstaff-v9.9.9"
        cls.compose = YAML(typ="safe").load(
            (cls.bundle / "src/docker-compose.yaml").read_text(encoding="utf-8")
        )

    @classmethod
    def tearDownClass(cls):
        cls.temporary_directory.cleanup()

    def test_every_bundle_image_is_under_a_registry_variable_and_pinned_by_digest(self):
        images = {
            name: service["image"]
            for name, service in self.compose["services"].items()
            if "image" in (service or {})
        }
        self.assertTrue(images)
        for name, image in images.items():
            with self.subTest(service=name):
                self.assertRegex(image, REGISTRY_VARIABLE_IMAGE_RE)

    @unittest.skipUnless(shutil.which("docker"), "needs the docker CLI with the compose plugin")
    def test_compose_pulls_from_the_registries_the_variables_name(self):
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith("COMPOSE_")
            and key not in ("IMAGE_REGISTRY", "THIRD_PARTY_IMAGE_REGISTRY", "IMAGE_TAG")
        }
        environment["PYTHONDONTWRITEBYTECODE"] = "1"
        subprocess.run(
            [sys.executable, "scripts/envtool.py", "--dev"],
            cwd=self.bundle,
            check=True,
            capture_output=True,
            env=environment,
        )

        def resolved_images(**overrides: str) -> list[str]:
            result = subprocess.run(
                [
                    "docker",
                    "compose",
                    "--project-name",
                    "release-bundle-test",
                    "--profile",
                    "*",
                    "config",
                    "--images",
                ],
                cwd=self.bundle / "src",
                capture_output=True,
                text=True,
                check=False,
                env={**environment, **overrides},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return sorted(result.stdout.split())

        defaults = resolved_images()
        first_party = re.compile(r"^ghcr\.io/epicstaff/[a-z0-9_-]+@sha256:[0-9a-f]{64}$")
        third_party = re.compile(r"^docker\.io/[a-z0-9_/-]+:[\w.-]+@sha256:[0-9a-f]{64}$")
        self.assertTrue(any(first_party.match(image) for image in defaults), defaults)
        self.assertTrue(any(third_party.match(image) for image in defaults), defaults)
        for image in defaults:
            with self.subTest(image=image):
                self.assertTrue(first_party.match(image) or third_party.match(image), image)

        own_registry = resolved_images(
            IMAGE_REGISTRY="registry.internal:5000/epicstaff",
            THIRD_PARTY_IMAGE_REGISTRY="registry.internal:5000/dockerhub",
        )
        self.assertEqual(
            own_registry,
            sorted(
                image.replace("ghcr.io/epicstaff/", "registry.internal:5000/epicstaff/", 1).replace(
                    "docker.io/", "registry.internal:5000/dockerhub/", 1
                )
                for image in defaults
            ),
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
