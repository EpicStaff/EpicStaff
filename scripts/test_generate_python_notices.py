"""Unit tests for scripts/generate-python-notices.py (standard library unittest only).

Run from the repo root:  python -m unittest scripts/test_generate_python_notices.py
"""

import contextlib
import importlib.util
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

SCRIPT_PATH = Path(__file__).resolve().parent / "generate-python-notices.py"
REAL_REPO_ROOT = SCRIPT_PATH.parent.parent
spec = importlib.util.spec_from_file_location("generate_python_notices", SCRIPT_PATH)
generate_python_notices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(generate_python_notices)


def write_dist_info(site_packages: Path, metadata: str, files: dict[str, str]) -> None:
    dist_info = site_packages / "Fake_Pkg-1.2.3.dist-info"
    for relative_path, text in files.items():
        (dist_info / relative_path).parent.mkdir(parents=True, exist_ok=True)
        (dist_info / relative_path).write_text(text, encoding="utf-8")
    (dist_info / "METADATA").write_text(metadata, encoding="utf-8")


class DeclaredLicenseTextsTest(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.venv_dir = Path(temporary_directory.name)
        self.site_packages = self.venv_dir / "lib" / "python3.12" / "site-packages"

    def test_reads_every_declared_file_in_metadata_order_without_notice(self):
        write_dist_info(
            self.site_packages,
            "Metadata-Version: 2.4\n"
            "Name: Fake_Pkg\n"
            "Version: 1.2.3\n"
            "License-File: LICENSES/Apache-2.0.txt\n"
            "License-File: BUILD_LICENSES/freetype.txt\n"
            "License-File: BUILD_LICENSES/libjpeg_turbo.ijg\n"
            "License-File: NOTICE\n"
            "\n",
            {
                "licenses/LICENSES/Apache-2.0.txt": "Apache text\n",
                "licenses/BUILD_LICENSES/freetype.txt": "The FreeType Project LICENSE\n",
                "licenses/BUILD_LICENSES/libjpeg_turbo.ijg": "Independent JPEG Group\n",
                "licenses/NOTICE": "Notice text\n",
            },
        )

        texts = generate_python_notices.declared_license_texts(self.venv_dir)

        self.assertEqual(
            texts,
            {
                ("fake-pkg", "1.2.3"): (
                    "── LICENSES/Apache-2.0.txt ──\n\nApache text\n\n"
                    "── BUILD_LICENSES/freetype.txt ──\n\nThe FreeType Project LICENSE\n\n"
                    "── BUILD_LICENSES/libjpeg_turbo.ijg ──\n\nIndependent JPEG Group"
                )
            },
        )

    def test_single_declared_file_at_dist_info_root_is_returned_without_header(self):
        write_dist_info(
            self.site_packages,
            "Metadata-Version: 2.1\nName: fake-pkg\nVersion: 1.2.3\nLicense-File: COPYING\n\n",
            {"COPYING": "Copying text\n"},
        )

        texts = generate_python_notices.declared_license_texts(self.venv_dir)

        self.assertEqual(texts, {("fake-pkg", "1.2.3"): "Copying text"})

    def test_package_with_only_notice_or_no_declared_files_is_absent(self):
        write_dist_info(
            self.site_packages,
            "Metadata-Version: 2.4\nName: fake-pkg\nVersion: 1.2.3\nLicense-File: NOTICE.txt\n\n",
            {"licenses/NOTICE.txt": "Notice text\n"},
        )

        self.assertEqual(generate_python_notices.declared_license_texts(self.venv_dir), {})

    def test_lowercase_notice_is_kept_because_pip_licenses_only_matches_uppercase(self):
        write_dist_info(
            self.site_packages,
            "Metadata-Version: 2.4\nName: fake-pkg\nVersion: 1.2.3\nLicense-File: notice.txt\n\n",
            {"licenses/notice.txt": "Lowercase notice\n"},
        )

        texts = generate_python_notices.declared_license_texts(self.venv_dir)

        self.assertEqual(texts, {("fake-pkg", "1.2.3"): "Lowercase notice"})

    def test_package_with_unreadable_declared_file_falls_back_to_pip_licenses(self):
        outside = self.venv_dir / "secret.txt"
        outside.write_text("must never be published\n", encoding="utf-8")
        for declared in ["BUILD_LICENSES/missing.txt", "../../../../../secret.txt", str(outside)]:
            with self.subTest(declared=declared):
                write_dist_info(
                    self.site_packages,
                    "Metadata-Version: 2.4\nName: fake-pkg\nVersion: 1.2.3\n"
                    f"License-File: LICENSE\nLicense-File: {declared}\n\n",
                    {"licenses/LICENSE": "License text\n"},
                )

                self.assertEqual(generate_python_notices.declared_license_texts(self.venv_dir), {})


# ---------------------------------------------------------------------------
# End-to-end harness: the generator runs for real over a temporary repository;
# only the external tools (uv, pip-licenses, both reached through `run`) and the
# PyPI JSON API are faked.
# ---------------------------------------------------------------------------

NOTICES_TEMPLATE = (
    "# Third-Party Notices\n\n"
    "<!-- BEGIN GENERATED: backend -->\n"
    "<!-- END GENERATED: backend -->\n\n"
    "hand-written tail\n"
)

SYSTEM_VENV_DIR = "src/sandbox_new/system-venv-requirements"


def normalized(name: str) -> str:
    return name.strip().lower().replace("_", "-")


def requirements_lock_text(pins: list[tuple[str, str]]) -> str:
    """A `uv pip compile --generate-hashes` style lockfile."""
    lines = [
        "# This file was autogenerated by uv via the following command:",
        "#    make uv-lock-system-venvs",
    ]
    for name, version in pins:
        lines.append(f"{name}=={version} \\")
        lines.append(f"    --hash=sha256:{'0' * 64}")
        lines.append("    # via some-tool")
    return "\n".join(lines) + "\n"


class FakePackage:
    def __init__(
        self, name, version, license="MIT", license_text="MIT License text", project_urls=()
    ):
        self.name = name
        self.version = version
        self.license = license
        self.license_text = license_text
        self.project_urls = list(project_urls)

    def pip_licenses_row(self) -> dict:
        return {
            "Name": self.name,
            "Version": self.version,
            "License": self.license,
            "LicenseText": self.license_text or "UNKNOWN",
            "NoticeText": "UNKNOWN",
            "Author": "Upstream Author",
            "URL": f"https://example.org/{self.name}",
        }


class FakeToolchain:
    """Stands in for `uv` and `pip-licenses`: `uv venv` / `uv sync` create a venv,
    `uv pip install -r <lock>` installs the lock's pins (with dist-info METADATA),
    `python -m piplicenses` reports what is installed in that venv."""

    def __init__(
        self, catalogue: list[FakePackage], service_pins: dict[str, list[tuple[str, str]]]
    ):
        self.catalogue = {
            (normalized(package.name), package.version): package for package in catalogue
        }
        self.service_pins = service_pins
        self.installed: dict[str, list[FakePackage]] = {}
        self.failing_lock_names: set[str] = set()

    def __call__(self, cmd, cwd=None, check=True, **kwargs):
        cmd = [str(part) for part in cmd]
        if cmd[:2] == ["uv", "venv"]:
            self.make_venv(Path(cmd[-1]))
        elif cmd[:2] == ["uv", "sync"]:
            venv_dir = Path(cwd) / ".venv"
            self.make_venv(venv_dir)
            for pin in self.service_pins.get(Path(cwd).name, []):
                self.install(venv_dir, pin)
        elif cmd[:3] == ["uv", "pip", "install"] and self.option(cmd, "-r", "--requirement"):
            lock_path = Path(self.option(cmd, "-r", "--requirement"))
            if not lock_path.is_absolute() and cwd:
                lock_path = Path(cwd) / lock_path
            if lock_path.name in self.failing_lock_names:
                error = subprocess.CalledProcessError(1, cmd, "", "error: no matching distribution")
                if check:
                    raise error
                return subprocess.CompletedProcess(cmd, 1, "", error.stderr)
            venv_dir = self.venv_of(self.option(cmd, "--python", "-p"))
            for line in lock_path.read_text(encoding="utf-8").splitlines():
                match = re.match(r"^([A-Za-z0-9_.-]+)==([^\s;\\]+)", line)
                if match:
                    self.install(venv_dir, (match.group(1), match.group(2)))
        elif "piplicenses" in cmd:
            venv_dir = Path(cmd[0]).parent.parent
            rows = [
                package.pip_licenses_row() for package in self.installed.get(self.key(venv_dir), [])
            ]
            return subprocess.CompletedProcess(cmd, 0, json.dumps(rows), "")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    @staticmethod
    def option(cmd: list[str], *flags: str) -> str | None:
        for index, part in enumerate(cmd):
            if part in flags and index + 1 < len(cmd):
                return cmd[index + 1]
            for flag in flags:
                if flag.startswith("--") and part.startswith(flag + "="):
                    return part.split("=", 1)[1]
        return None

    @staticmethod
    def key(venv_dir: Path) -> str:
        return str(venv_dir.resolve())

    def venv_of(self, python: str | None) -> Path:
        assert python, "the lockfile install must target a venv with --python"
        path = Path(python)
        return path if path.is_dir() else path.parent.parent

    def make_venv(self, venv_dir: Path) -> None:
        for python in (venv_dir / "bin" / "python", venv_dir / "Scripts" / "python.exe"):
            python.parent.mkdir(parents=True, exist_ok=True)
            python.touch()
        (venv_dir / "lib" / "python3.12" / "site-packages").mkdir(parents=True, exist_ok=True)
        self.installed.setdefault(self.key(venv_dir), [])

    def install(self, venv_dir: Path, pin: tuple[str, str]) -> None:
        package = self.catalogue[(normalized(pin[0]), pin[1])]
        self.installed.setdefault(self.key(venv_dir), []).append(package)
        dist_info = (
            venv_dir
            / "lib"
            / "python3.12"
            / "site-packages"
            / f"{package.name.replace('-', '_')}-{package.version}.dist-info"
        )
        dist_info.mkdir(parents=True, exist_ok=True)
        metadata = f"Metadata-Version: 2.1\nName: {package.name}\nVersion: {package.version}\n"
        for label, url in package.project_urls:
            metadata += f"Project-URL: {label}, {url}\n"
        (dist_info / "METADATA").write_text(metadata + "\n", encoding="utf-8")


def sdist_url(name: str, version: str) -> str:
    return (
        f"https://files.pythonhosted.org/packages/source/{name[0]}/{name}/{name}-{version}.tar.gz"
    )


class FakePyPI:
    """Answers https://pypi.org/pypi/<name>/<version>/json, and any other URL in
    `existing_urls` (a code repository's tree at a tag). Every release has an
    sdist unless its name is in `wheel_only`; a URL in `failures` raises its
    exception; every other URL is a 404."""

    def __init__(
        self,
        wheel_only: set[str] = frozenset(),
        existing_urls: set[str] = frozenset(),
        failures: dict[str, Exception] | None = None,
    ):
        self.wheel_only = {normalized(name) for name in wheel_only}
        self.existing_urls = set(existing_urls)
        self.failures = dict(failures or {})

    def __call__(self, request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        if url in self.failures:
            raise self.failures[url]
        if url in self.existing_urls:
            return io.BytesIO(b"")
        match = re.match(r"^https://pypi\.org/pypi/([^/]+)/([^/]+)/json$", url)
        if not match:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        name, version = normalized(match.group(1)), match.group(2)
        urls = [
            {
                "packagetype": "bdist_wheel",
                "url": f"https://files.pythonhosted.org/{name}-{version}-py3-none-any.whl",
            }
        ]
        if name not in self.wheel_only:
            urls.append({"packagetype": "sdist", "url": sdist_url(name, version)})
        return io.BytesIO(
            json.dumps({"info": {"name": name, "version": version}, "urls": urls}).encode()
        )


def refuse_network(request, *args, **kwargs):
    raise AssertionError(f"unexpected network access: {getattr(request, 'full_url', request)}")


class GeneratorHarness(unittest.TestCase):
    """Builds a temporary repository with one service per `services` entry and one
    requirements lockfile per `locks` entry, then runs the generator against it."""

    def build_repo(
        self,
        catalogue: list[FakePackage],
        services: dict[str, list[tuple[str, str]]] | None = None,
        locks: dict[str, list[tuple[str, str]]] | None = None,
        pypi: FakePyPI | None = None,
    ) -> None:
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.repo = Path(temporary_directory.name)
        services = services or {}
        locks = locks or {}

        for service in services:
            service_dir = self.repo / "src" / service
            service_dir.mkdir(parents=True)
            (service_dir / "pyproject.toml").write_text(
                f'[project]\nname = "{service}"\nversion = "1.0.0"\n', encoding="utf-8"
            )
            (service_dir / "uv.lock").write_text(f"# lock of {service}\n", encoding="utf-8")
        lock_paths = []
        for lock_relative, pins in locks.items():
            lock_path = self.repo / lock_relative
            lock_path.parent.mkdir(parents=True, exist_ok=True)
            lock_path.write_text(requirements_lock_text(pins), encoding="utf-8")
            lock_paths.append(lock_relative)

        self.notices = self.repo / "THIRD-PARTY-NOTICES.md"
        self.notices.write_text(NOTICES_TEMPLATE, encoding="utf-8")
        self.toolchain = FakeToolchain(catalogue, services)

        module = generate_python_notices
        patches = [
            mock.patch.object(module, "REPO_ROOT", self.repo),
            mock.patch.object(module, "NOTICES_FILE", self.notices),
            mock.patch.object(
                module, "NOTICES_SKELETON_FILE", self.repo / "scripts" / "notices-skeleton.md"
            ),
            mock.patch.object(module, "SERVICES", sorted(f"src/{service}" for service in services)),
            mock.patch.object(module, "REQUIREMENTS_LOCKS", sorted(lock_paths)),
            mock.patch.object(module, "run", self.toolchain),
        ]
        self.pypi = pypi or FakePyPI()
        patches += self.network_patches(self.pypi)
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def network_patches(fake) -> list:
        return [mock.patch.object(urllib.request, "urlopen", fake)]

    def generate(self) -> tuple[object, str]:
        """Run the generator's CLI; returns (exit status, everything it reported)."""
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            mock.patch.object(sys, "argv", ["generate-python-notices.py"]),
        ):
            try:
                status = generate_python_notices.main()
            except SystemExit as exit_error:
                status = exit_error.code
        return status, stderr.getvalue()

    def generate_ok(self) -> str:
        status, report = self.generate()
        self.assertEqual(status, 0, report)
        document = self.notices.read_text(encoding="utf-8")
        return document.split("<!-- BEGIN GENERATED: backend -->")[1].split(
            "<!-- END GENERATED: backend -->"
        )[0]

    def check(self) -> int:
        with contextlib.redirect_stderr(io.StringIO()), contextlib.ExitStack() as stack:
            for patcher in self.network_patches(refuse_network):
                stack.enter_context(patcher)
            return generate_python_notices.check()

    @staticmethod
    def block(region: str, name: str, version: str) -> str:
        """The `#### name@version` notice block, up to the next heading."""
        match = re.search(
            rf"^#### {re.escape(name)}@{re.escape(version)}\n(.*?)(?=^#{{2,4}} |\Z)",
            region,
            re.MULTILINE | re.DOTALL,
        )
        assert match, f"no notice block for {name}@{version}"
        return match.group(1)


class RequirementsLockfilesTest(GeneratorHarness):
    """The sandbox's system-venv lockfiles ship in its image, so their packages are noticed."""

    def test_package_pinned_only_in_a_requirements_lockfile_is_listed(self):
        self.build_repo(
            [
                FakePackage(
                    "av", "18.1.1", license="BSD-3-Clause", license_text="Copyright (c) PyAV"
                )
            ],
            locks={f"{SYSTEM_VENV_DIR}/audio_transcription.txt": [("av", "18.1.1")]},
        )

        region = self.generate_ok()

        self.assertIn("#### av@18.1.1\n", region)
        self.assertRegex(
            region, r"(?m)^\| `av` \| 18\.1\.1 \| BSD-3-Clause \| Copyright \(c\) PyAV \|$"
        )
        self.assertIn("Copyright (c) PyAV", self.block(region, "av", "18.1.1"))

    def test_every_pin_of_every_lockfile_is_listed_once_alongside_service_packages(self):
        self.build_repo(
            [
                FakePackage("requests", "2.32.3"),
                FakePackage("faster-whisper", "1.2.1"),
                FakePackage("ctranslate2", "4.6.0"),
                FakePackage("pydub", "0.25.1"),
                FakePackage("psycopg2-binary", "2.9.10", license="LGPL with exceptions"),
                FakePackage("boto3", "1.44.6", license="Apache-2.0"),
            ],
            services={"svc_alpha": [("requests", "2.32.3"), ("boto3", "1.44.6")]},
            locks={
                f"{SYSTEM_VENV_DIR}/audio_transcription.txt": [
                    ("faster-whisper", "1.2.1"),
                    ("ctranslate2", "4.6.0"),
                    ("requests", "2.32.3"),
                ],
                f"{SYSTEM_VENV_DIR}/builtin_tools.txt": [
                    ("pydub", "0.25.1"),
                    ("psycopg2-binary", "2.9.10"),
                ],
                "src/sandbox_new/predefined-requirements.txt": [("boto3", "1.44.6")],
            },
        )

        region = self.generate_ok()

        for name, version in [
            ("requests", "2.32.3"),
            ("faster-whisper", "1.2.1"),
            ("ctranslate2", "4.6.0"),
            ("pydub", "0.25.1"),
            ("psycopg2-binary", "2.9.10"),
            ("boto3", "1.44.6"),
        ]:
            with self.subTest(package=name):
                self.assertEqual(region.count(f"#### {name}@{version}\n"), 1)
                self.assertEqual(
                    len(
                        re.findall(
                            rf"(?m)^\| `{re.escape(name)}` \| {re.escape(version)} \|", region
                        )
                    ),
                    1,
                )

    def test_lockfile_that_cannot_be_installed_fails_the_run_without_writing(self):
        self.build_repo(
            [FakePackage("requests", "2.32.3"), FakePackage("av", "18.1.1")],
            services={"svc_alpha": [("requests", "2.32.3")]},
            locks={f"{SYSTEM_VENV_DIR}/audio_transcription.txt": [("av", "18.1.1")]},
        )
        self.toolchain.failing_lock_names.add("audio_transcription.txt")

        status, report = self.generate()

        self.assertNotEqual(status, 0, report)
        self.assertIn("audio_transcription.txt", report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)

    def test_check_goes_stale_when_a_requirements_lockfile_changes(self):
        lock = f"{SYSTEM_VENV_DIR}/file_extractor.txt"
        self.build_repo(
            [
                FakePackage("requests", "2.32.3"),
                FakePackage("trafilatura", "2.0.0"),
                FakePackage("trafilatura", "2.1.0"),
            ],
            services={"svc_alpha": [("requests", "2.32.3")]},
            locks={lock: [("trafilatura", "2.0.0")]},
        )
        self.generate_ok()
        self.assertEqual(self.check(), 0)

        (self.repo / lock).write_text(
            requirements_lock_text([("trafilatura", "2.1.0")]), encoding="utf-8"
        )

        self.assertEqual(self.check(), 1)


def tracked_files(*pathspecs: str) -> list[str]:
    return subprocess.run(
        ["git", "ls-files", "--", *pathspecs],
        cwd=REAL_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()


class RealRepositoryCoverageTest(unittest.TestCase):
    """Guards against drift between the generator, the CI trigger and the real tree."""

    def setUp(self):
        self.requirements_locks = tracked_files(
            f":(glob){SYSTEM_VENV_DIR}/*.txt", "src/sandbox_new/predefined-requirements.txt"
        )
        self.assertTrue(self.requirements_locks, "no requirements lockfiles found in the checkout")

    def test_generator_scans_every_tracked_requirements_lockfile(self):
        scanned = [Path(lock).as_posix() for lock in generate_python_notices.REQUIREMENTS_LOCKS]

        self.assertEqual(sorted(scanned), sorted(self.requirements_locks))

    def test_ci_notices_trigger_matches_every_lockfile_the_generator_reads(self):
        workflow = (REAL_REPO_ROOT / ".github" / "workflows" / "pr.yml").read_text(encoding="utf-8")
        match = re.search(r"^\s*filter be_deps '([^']+)'", workflow, re.MULTILINE)
        self.assertIsNotNone(match, "pr.yml has no be_deps filter")
        be_deps = re.compile(match.group(1))
        scanned = [Path(lock).as_posix() for lock in generate_python_notices.REQUIREMENTS_LOCKS]

        for path in sorted(
            {*self.requirements_locks, *scanned, *tracked_files(":(glob)src/*/uv.lock")}
        ):
            with self.subTest(path=path):
                self.assertRegex(path, be_deps)


class FirstPartyAndVendoredTest(GeneratorHarness):
    """graphrag is a PyPI dependency now, not a vendored fork."""

    def test_graphrag_from_pypi_is_listed_with_its_text_and_dotdict_stays_out(self):
        self.build_repo(
            [
                FakePackage(
                    "graphrag",
                    "3.1.1",
                    license="MIT",
                    license_text="MIT License\n\nCopyright (c) Microsoft Corporation.",
                ),
                FakePackage("dotdict", "1.0.0", license="MIT"),
            ],
            services={"svc_alpha": [("graphrag", "3.1.1"), ("dotdict", "1.0.0")]},
        )

        region = self.generate_ok()

        self.assertIn(
            "Copyright (c) Microsoft Corporation.", self.block(region, "graphrag", "3.1.1")
        )
        self.assertRegex(region, r"(?m)^\| `graphrag` \| 3\.1\.1 \| MIT \|")
        self.assertNotIn("dotdict", region)
        self.assertNotIn("vendored fork", region)
        self.assertNotIn("Vendored Libraries", region)

    def test_generated_intro_names_the_scanned_services_and_no_missing_directory(self):
        self.build_repo(
            [FakePackage("requests", "2.32.3"), FakePackage("av", "18.1.1")],
            services={"svc_alpha": [("requests", "2.32.3")]},
            locks={f"{SYSTEM_VENV_DIR}/audio_transcription.txt": [("av", "18.1.1")]},
        )

        region = self.generate_ok()

        intro = region.split("## Backend (Python)")[1].split("### Python license summary")[0]
        self.assertIn("src/svc_alpha", intro)
        for directory in sorted(set(re.findall(r"src/([A-Za-z0-9_]+)", intro))):
            with self.subTest(directory=directory):
                self.assertTrue(
                    (self.repo / "src" / directory).is_dir(), f"intro names missing src/{directory}"
                )


class PublishedNoticesTextTest(unittest.TestCase):
    """The hand-written text of the skeleton and of the published notices file."""

    def test_links_resolve_and_named_service_directories_exist(self):
        for relative in ["scripts/notices-skeleton.md", "THIRD-PARTY-NOTICES.md"]:
            text = (REAL_REPO_ROOT / relative).read_text(encoding="utf-8")
            with self.subTest(file=relative):
                self.assertTrue("](./LICENSE.md)" in text, f"{relative} does not link ./LICENSE.md")
                for target in re.findall(r"\]\(\./([^)#]+)\)", text):
                    self.assertTrue(
                        (REAL_REPO_ROOT / target).exists(), f"{relative} links missing ./{target}"
                    )
                self.assertNotRegex(text, r"src/knowledge[/`]")


class SourceLinkTest(GeneratorHarness):
    """Every LGPL / MPL package names where its source code is published."""

    def build_wheel_only_psycopg(
        self, code_url: str, existing_urls: set[str], failures: dict[str, Exception] | None = None
    ) -> None:
        self.build_repo(
            [
                FakePackage(
                    "psycopg-binary",
                    "3.3.4",
                    license="LGPL-3.0-only",
                    license_text="GNU LESSER GENERAL PUBLIC LICENSE Version 3",
                    project_urls=[("Homepage", "https://psycopg.org/"), ("Code", code_url)],
                )
            ],
            services={"svc_alpha": [("psycopg-binary", "3.3.4")]},
            pypi=FakePyPI(
                wheel_only={"psycopg-binary"}, existing_urls=existing_urls, failures=failures
            ),
        )

    def test_wheel_only_release_links_the_tag_of_that_version_in_its_code_repository(self):
        cases = [
            # (Code Project-URL, tree URLs that exist, expected Source link)
            (
                "https://github.com/psycopg/psycopg",
                {"https://github.com/psycopg/psycopg/tree/3.3.4"},
                "https://github.com/psycopg/psycopg/tree/3.3.4",
            ),
            (
                "https://github.com/psycopg/psycopg",
                {"https://github.com/psycopg/psycopg/tree/v3.3.4"},
                "https://github.com/psycopg/psycopg/tree/v3.3.4",
            ),
            (
                "https://github.com/psycopg/psycopg/",
                {"https://github.com/psycopg/psycopg/tree/3.3.4"},
                "https://github.com/psycopg/psycopg/tree/3.3.4",
            ),
            (
                "https://github.com/psycopg/psycopg.git",
                {"https://github.com/psycopg/psycopg/tree/3.3.4"},
                "https://github.com/psycopg/psycopg/tree/3.3.4",
            ),
        ]
        for code_url, existing_urls, expected in cases:
            with self.subTest(code_url=code_url, existing_urls=existing_urls):
                self.build_wheel_only_psycopg(code_url, existing_urls)

                region = self.generate_ok()

                self.assertIn(
                    f"- **Source:** {expected}\n", self.block(region, "psycopg-binary", "3.3.4")
                )

    def test_wheel_only_release_whose_version_has_no_tag_stops_generation(self):
        self.build_wheel_only_psycopg(
            "https://github.com/psycopg/psycopg",
            {"https://github.com/psycopg/psycopg", "https://github.com/psycopg/psycopg/tree/3.3.3"},
        )

        status, report = self.generate()

        self.assertNotEqual(status, 0, report)
        self.assertIn("psycopg-binary", report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)

    def test_tag_lookup_server_error_stops_generation_instead_of_trying_the_next_tag(self):
        # A 5xx/429/403 says nothing about whether the tag exists; only a 404 does.
        failing_url = "https://github.com/psycopg/psycopg/tree/3.3.4"
        self.build_wheel_only_psycopg(
            "https://github.com/psycopg/psycopg",
            {"https://github.com/psycopg/psycopg/tree/v3.3.4"},
            failures={
                failing_url: urllib.error.HTTPError(
                    failing_url, 500, "Internal Server Error", {}, None
                )
            },
        )

        status, report = self.generate()

        self.assertEqual(status, 1, report)
        self.assertIn("psycopg-binary@3.3.4:", report)
        self.assertIn(failing_url, report)
        self.assertIn("500", report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)

    def test_unreachable_code_repository_stops_generation_naming_the_package(self):
        failing_url = "https://github.com/psycopg/psycopg/tree/3.3.4"
        self.build_wheel_only_psycopg(
            "https://github.com/psycopg/psycopg",
            {"https://github.com/psycopg/psycopg/tree/v3.3.4"},
            failures={failing_url: urllib.error.URLError("Name or service not known")},
        )

        status, report = self.generate()

        self.assertEqual(status, 1, report)
        self.assertIn("psycopg-binary@3.3.4:", report)
        self.assertIn(failing_url, report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)

    def test_every_weak_copyleft_block_links_the_sdist_and_permissive_blocks_do_not(self):
        weak_copyleft = {
            "lgpl-pkg": "LGPL-3.0-only",
            "mpl-and-mit-pkg": "MPL-2.0 AND MIT",
            "mpl-classifier-pkg": "Mozilla Public License 2.0 (MPL 2.0)",
            "lgpl-classifier-pkg": "GNU Lesser General Public License v3",
            "lgpl-suffixed-pkg": "LGPLv3",
            "mpl-suffixed-pkg": "MPL2",
            "lgpl-library-pkg": "GNU Library General Public License v2",
        }
        permissive = {"mit-pkg": "MIT", "apache-pkg": "Apache-2.0"}
        packages = {**weak_copyleft, **permissive}
        self.build_repo(
            [FakePackage(name, "1.0.0", license=license) for name, license in packages.items()],
            services={"svc_alpha": [(name, "1.0.0") for name in packages]},
        )

        region = self.generate_ok()

        for name in weak_copyleft:
            with self.subTest(package=name):
                self.assertIn(
                    f"- **Source:** {sdist_url(name, '1.0.0')}\n", self.block(region, name, "1.0.0")
                )
        for name in permissive:
            with self.subTest(package=name):
                self.assertNotIn("**Source:**", self.block(region, name, "1.0.0"))

    def test_weak_copyleft_package_without_any_source_location_stops_generation(self):
        self.build_repo(
            [
                FakePackage("requests", "2.32.3"),
                FakePackage(
                    "orphan-lgpl",
                    "0.9.0",
                    license="LGPL-2.1-or-later",
                    project_urls=[
                        ("Homepage", "https://orphan.example.org/"),
                        ("Documentation", "https://docs.example.org/"),
                    ],
                ),
            ],
            services={"svc_alpha": [("requests", "2.32.3"), ("orphan-lgpl", "0.9.0")]},
            pypi=FakePyPI(wheel_only={"orphan-lgpl"}),
        )

        status, report = self.generate()

        self.assertNotEqual(status, 0, report)
        self.assertIn("orphan-lgpl", report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)


if __name__ == "__main__":
    unittest.main()
