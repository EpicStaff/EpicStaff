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
import tarfile
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
import zipfile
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
    """A wheel as pip-licenses reports it; `license_text=None` is a wheel that ships no licence file."""

    def __init__(
        self,
        name,
        version,
        license="MIT",
        license_text="MIT License text",
        project_urls=(),
        notice_text=None,
        home_page=None,
        author="Upstream Author",
    ):
        self.name = name
        self.version = version
        self.license = license
        self.license_text = license_text
        self.project_urls = list(project_urls)
        self.notice_text = notice_text
        self.home_page = home_page or f"https://example.org/{name}"
        self.author = author

    def pip_licenses_row(self) -> dict:
        return {
            "Name": self.name,
            "Version": self.version,
            "License": self.license,
            "LicenseText": self.license_text or "UNKNOWN",
            "NoticeText": self.notice_text or "UNKNOWN",
            "Author": self.author,
            "URL": self.home_page,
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
        # `git ls-remote --tags --refs <url>` answers with these tags.
        self.tags: dict[str, list[str]] = {}
        self.git_calls: list[list[str]] = []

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
        elif cmd[:1] == ["git"]:
            self.git_calls.append(cmd)
            if cmd[1:4] == ["ls-remote", "--tags", "--refs"]:
                stdout = "".join(
                    f"{'0' * 40}\trefs/tags/{tag}\n" for tag in self.tags.get(cmd[-1], [])
                )
                return subprocess.CompletedProcess(cmd, 0, stdout, "")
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
    """Answers https://pypi.org/pypi/<name>/<version>/json, any URL in `files`
    with its bytes (an sdist archive, a raw repository file), and any other URL
    in `existing_urls` (a code repository's tree at a tag) with an empty body.
    Every release has an sdist unless its name is in `wheel_only`; its declared
    size is taken from `sdist_sizes`. A URL in `failures` raises its exception;
    every other URL is a 404. Every URL asked for is kept in `requested`."""

    def __init__(
        self,
        wheel_only: set[str] = frozenset(),
        existing_urls: set[str] = frozenset(),
        failures: dict[str, Exception] | None = None,
        files: dict[str, bytes] | None = None,
        sdist_sizes: dict[str, int] | None = None,
    ):
        self.wheel_only = {normalized(name) for name in wheel_only}
        self.existing_urls = set(existing_urls)
        self.failures = dict(failures or {})
        self.files = dict(files or {})
        self.sdist_sizes = {normalized(name): size for name, size in (sdist_sizes or {}).items()}
        self.requested: list[str] = []

    def __call__(self, request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        self.requested.append(url)
        if url in self.failures:
            raise self.failures[url]
        if url in self.files:
            return io.BytesIO(self.files[url])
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
            sdist = {"packagetype": "sdist", "url": sdist_url(name, version)}
            if name in self.sdist_sizes:
                sdist["size"] = self.sdist_sizes[name]
            urls.append(sdist)
        return io.BytesIO(
            json.dumps({"info": {"name": name, "version": version}, "urls": urls}).encode()
        )


def refuse_network(request, *args, **kwargs):
    raise AssertionError(f"unexpected network access: {getattr(request, 'full_url', request)}")


def refuse_subprocess(cmd, *args, **kwargs):
    raise AssertionError(f"unexpected subprocess: {cmd}")


def tar_gz(files: dict[str, str]) -> bytes:
    """An sdist-style .tar.gz holding `files` (archive path -> text)."""
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for path, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(path)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def zip_archive(files: dict[str, str]) -> bytes:
    """An sdist-style .zip holding `files` (archive path -> text)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)
    return buffer.getvalue()


def raw_url(owner: str, repository: str, tag: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{owner}/{repository}/{tag}/{path}"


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
        """Run --check with every network and subprocess call refused."""
        with contextlib.redirect_stderr(io.StringIO()), contextlib.ExitStack() as stack:
            for patcher in self.network_patches(refuse_network):
                stack.enter_context(patcher)
            stack.enter_context(
                mock.patch.object(generate_python_notices, "run", refuse_subprocess)
            )
            stack.enter_context(mock.patch.object(subprocess, "run", refuse_subprocess))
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

    @staticmethod
    def file_section(block: str, summary: str) -> tuple[str, str] | None:
        """(text, what follows it up to the next file) of a block's `summary` file; None when absent."""
        match = re.search(
            rf"<details><summary>{re.escape(summary)}</summary>\n\n<pre>\n(.*?)\n</pre>\n\n"
            r"</details>\n(.*?)(?=<details>|\Z)",
            block,
            re.DOTALL,
        )
        return (match.group(1), match.group(2)) if match else None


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


DATA_FILES_HEADING = "## Model and data files in the Docker images\n"


def data_file_entry(document: str, name: str) -> str:
    """The one `### ...` data file entry whose heading contains `name`, up to the next heading."""
    entries = re.findall(
        rf"^### [^\n]*{re.escape(name)}[^\n]*\n(.*?)(?=^#{{2,3}} |^<!-- |\Z)",
        document,
        re.MULTILINE | re.DOTALL,
    )
    assert len(entries) == 1, f"expected one data file entry for {name}, found {len(entries)}"
    return entries[0]


def data_file_field(entry: str, label: str) -> str:
    match = re.search(rf"(?m)^- \*\*{re.escape(label)}:\*\* (.+)$", entry)
    assert match, f"the data file entry has no {label} line"
    return match.group(1)


def dockerfile_text(relative: str) -> str:
    return (REAL_REPO_ROOT / relative).read_text(encoding="utf-8")


def dockerfile_arg(dockerfile: str, name: str) -> str:
    match = re.search(rf"(?m)^ARG {name}=(\w+)$", dockerfile)
    assert match, f"no `ARG {name}=` with a value; update this test and the notices"
    return match.group(1)


# The encoding tiktoken picks for each model name a Dockerfile passes to encoding_for_model.
TIKTOKEN_MODEL_ENCODINGS = {"gpt-4o": "o200k_base"}


def tiktoken_encodings(dockerfile: str) -> set[str]:
    """The encodings the image's build downloads into its tiktoken cache."""
    models = re.findall(r"tiktoken\.encoding_for_model\('([^']+)'\)", dockerfile)
    encodings = re.findall(r"tiktoken\.get_encoding\('([^']+)'\)", dockerfile)
    return {*encodings, *(TIKTOKEN_MODEL_ENCODINGS[model] for model in models)}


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

    def test_data_file_entries_match_what_the_dockerfiles_download(self):
        document = (REAL_REPO_ROOT / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        worker = dockerfile_text("src/sandbox_new/Dockerfile.worker")
        knowledge = dockerfile_text("src/knowledge_new/Dockerfile")
        realtime = dockerfile_text("src/realtime/Dockerfile.realtime")
        whisper_revision = dockerfile_arg(worker, "WHISPER_MODEL_REVISION")
        nltk_commit = dockerfile_arg(knowledge, "NLTK_DATA_COMMIT")
        nltk_sha256 = dockerfile_arg(knowledge, "NLTK_STOPWORDS_SHA256")

        for name, revision, pins in [
            ("Whisper", whisper_revision, [whisper_revision]),
            ("NLTK stop words", nltk_commit, [nltk_commit, nltk_sha256]),
        ]:
            with self.subTest(data_file=name):
                entry = data_file_entry(document, name)
                self.assertEqual(re.findall(r"`(\w+)`", data_file_field(entry, "Pinned to")), pins)
                self.assertIn(f"/{revision}", data_file_field(entry, "Source"))

        fetched = {
            (encoding, image)
            for image, dockerfile in [("knowledge_new", knowledge), ("realtime", realtime)]
            for encoding in tiktoken_encodings(dockerfile)
        }
        listed = {
            (encoding, image)
            for encoding in re.findall(r"(?m)^### tiktoken encoding (\w+)$", document)
            for image in re.findall(
                r"`(\w+)`", data_file_field(data_file_entry(document, encoding), "Docker images")
            )
        }
        self.assertEqual(listed, fetched)


class DataFilesTest(GeneratorHarness):
    """The model and data files our images download are noticed next to the packages."""

    def setUp(self):
        self.build_repo(
            [FakePackage("requests", "2.32.3")], services={"svc_alpha": [("requests", "2.32.3")]}
        )

    def test_regenerating_keeps_one_entry_per_data_file_with_its_licence(self):
        self.generate_ok()
        self.generate_ok()

        document = self.notices.read_text(encoding="utf-8")
        whisper = data_file_entry(document, "Whisper")
        for licence_phrase in [
            "Copyright (c) 2023 SYSTRAN",
            "Permission is hereby granted, free of charge, to any person obtaining a copy",
            "TERMS AND CONDITIONS FOR USE, REPRODUCTION, AND DISTRIBUTION",
            "END OF TERMS AND CONDITIONS",
        ]:
            with self.subTest(licence_phrase=licence_phrase):
                self.assertIn(licence_phrase, whisper)
        for name in ["o200k_base", "cl100k_base", "NLTK stop words"]:
            with self.subTest(data_file=name):
                self.assertIn(
                    "no clear licence", data_file_field(data_file_entry(document, name), "License")
                )

    def test_check_fails_when_the_data_files_section_is_edited_or_removed(self):
        self.generate_ok()
        self.assertEqual(self.check(), 0)
        generated = self.notices.read_text(encoding="utf-8")
        before, section = generated.split(DATA_FILES_HEADING)
        end_marker = "<!-- END GENERATED: backend -->"
        tail = section[section.index(end_marker) :]

        for change, document in [
            ("removed", before + tail),
            ("pin edited", re.sub(r"(?m)^(- \*\*Pinned to:\*\*) .+$", r"\1 nothing", generated)),
            (
                "entry of a file no longer listed",
                generated.replace(end_marker, f"\n### Dropped file\n\n{end_marker}"),
            ),
        ]:
            with self.subTest(change=change):
                self.assertNotEqual(document, generated)
                self.notices.write_text(document, encoding="utf-8")
                self.assertEqual(self.check(), 1)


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


class UpstreamLicenseTextTest(GeneratorHarness):
    """A wheel that ships no licence text gets it from its sdist or, else, its GitHub
    repository at the release tag; generation stops when neither has one."""

    def build_single(self, package: FakePackage, pypi: FakePyPI) -> None:
        self.build_repo(
            [package], services={"svc_alpha": [(package.name, package.version)]}, pypi=pypi
        )

    def license_section(self, region: str, name: str, version: str) -> tuple[str, str]:
        section = self.file_section(self.block(region, name, version), "License text")
        self.assertIsNotNone(section, f"{name}@{version} has no licence text")
        return section

    def assert_generation_stops(self, package_reference: str) -> None:
        status, report = self.generate()
        self.assertEqual(status, 1, report)
        self.assertIn(package_reference, report)
        self.assertEqual(self.notices.read_text(encoding="utf-8"), NOTICES_TEMPLATE)

    def test_licence_text_comes_from_the_project_directory_of_the_sdist(self):
        sdist_files = {
            "ctranslate2-4.9.1/PKG-INFO": "Metadata-Version: 2.1\n",
            "ctranslate2-4.9.1/LICENSE": "MIT License\n\nCopyright (c) 2019 OpenNMT\n",
            "ctranslate2-4.9.1/third_party/ruy/LICENSE": "Vendored ruy licence\n",
        }
        for archive_kind, archive in [("tar.gz", tar_gz), ("zip", zip_archive)]:
            with self.subTest(archive=archive_kind):
                url = sdist_url("ctranslate2", "4.9.1")
                self.build_single(
                    FakePackage("ctranslate2", "4.9.1", license_text=None),
                    FakePyPI(files={url: archive(sdist_files)}),
                )

                text, origin = self.license_section(self.generate_ok(), "ctranslate2", "4.9.1")

                self.assertEqual(text, "MIT License\n\nCopyright (c) 2019 OpenNMT")
                self.assertIn(url, origin)

    def test_licence_text_comes_from_the_repository_tag_when_the_sdist_has_none(self):
        repository = "https://github.com/OpenNMT/CTranslate2"
        sdist_without_licence = tar_gz(
            {
                "ctranslate2-4.9.1/pyproject.toml": "[project]\n",
                "ctranslate2-4.9.1/third_party/ruy/LICENSE": "Vendored ruy licence\n",
            }
        )
        cases = [
            # (case, release files on PyPI besides the wheel)
            ("wheel-only release", None),
            ("sdist licence only in a vendored directory", sdist_without_licence),
        ]
        for case, sdist in cases:
            with self.subTest(case=case):
                self.build_single(
                    FakePackage(
                        "ctranslate2",
                        "4.9.1",
                        license_text=None,
                        project_urls=[("Source", repository)],
                    ),
                    FakePyPI(
                        wheel_only=set() if sdist else {"ctranslate2"},
                        existing_urls={f"{repository}/tree/v4.9.1"},
                        files={
                            **({sdist_url("ctranslate2", "4.9.1"): sdist} if sdist else {}),
                            raw_url("OpenNMT", "CTranslate2", "v4.9.1", "LICENSE"): (
                                b"MIT License\n\nCopyright (c) 2019 OpenNMT (repository)\n"
                            ),
                        },
                    ),
                )

                text, origin = self.license_section(self.generate_ok(), "ctranslate2", "4.9.1")

                self.assertEqual(text, "MIT License\n\nCopyright (c) 2019 OpenNMT (repository)")
                self.assertIn(repository, origin)
                self.assertIn("v4.9.1", origin)

    def test_repository_subdirectory_named_by_the_project_url_is_read_before_the_root(self):
        self.build_single(
            FakePackage(
                "langchain-community",
                "0.4.2",
                license_text=None,
                project_urls=[
                    (
                        "Source Code",
                        "https://github.com/langchain-ai/langchain-community/tree/main/libs/community",
                    )
                ],
            ),
            FakePyPI(
                wheel_only={"langchain-community"},
                existing_urls={"https://github.com/langchain-ai/langchain-community/tree/v0.4.2"},
                files={
                    raw_url(
                        "langchain-ai", "langchain-community", "v0.4.2", "libs/community/LICENSE"
                    ): b"Community package licence\n",
                    raw_url(
                        "langchain-ai", "langchain-community", "v0.4.2", "LICENSE"
                    ): b"Repository root licence\n",
                },
            ),
        )

        text, _ = self.license_section(self.generate_ok(), "langchain-community", "0.4.2")

        self.assertEqual(text, "Community package licence")

    def test_licence_text_found_nowhere_stops_generation_naming_the_package(self):
        repository = "https://github.com/OpenNMT/CTranslate2"
        self.build_repo(
            [
                FakePackage("requests", "2.32.3"),
                FakePackage(
                    "ctranslate2",
                    "4.9.1",
                    license_text=None,
                    project_urls=[("Source", repository)],
                ),
            ],
            services={"svc_alpha": [("requests", "2.32.3"), ("ctranslate2", "4.9.1")]},
            pypi=FakePyPI(
                existing_urls={repository, f"{repository}/tree/v4.9.1"},
                files={
                    sdist_url("ctranslate2", "4.9.1"): tar_gz(
                        {"ctranslate2-4.9.1/README.md": "no licence here\n"}
                    )
                },
            ),
        )

        self.assert_generation_stops("ctranslate2@4.9.1")

    def test_oversized_sdist_is_not_used_and_the_repository_supplies_the_text(self):
        repository = "https://github.com/acme/bigpkg"
        url = sdist_url("bigpkg", "2.0.0")
        archive = tar_gz({"bigpkg-2.0.0/LICENSE": "Licence inside the oversized sdist\n"})
        cases = [
            # (case, sdist size PyPI declares, patched MAX_SDIST_BYTES)
            ("declared size over the cap", generate_python_notices.MAX_SDIST_BYTES + 1, None),
            ("stream passes the cap", None, len(archive) - 1),
        ]
        for case, declared_size, cap in cases:
            with self.subTest(case=case):
                pypi = FakePyPI(
                    existing_urls={f"{repository}/tree/2.0.0"},
                    files={
                        url: archive,
                        raw_url("acme", "bigpkg", "2.0.0", "LICENSE"): b"Repository licence\n",
                    },
                    sdist_sizes={"bigpkg": declared_size} if declared_size else {},
                )
                self.build_single(
                    FakePackage(
                        "bigpkg", "2.0.0", license_text=None, project_urls=[("Source", repository)]
                    ),
                    pypi,
                )
                if cap is not None:
                    patcher = mock.patch.object(generate_python_notices, "MAX_SDIST_BYTES", cap)
                    patcher.start()
                    self.addCleanup(patcher.stop)

                text, _ = self.license_section(self.generate_ok(), "bigpkg", "2.0.0")

                self.assertEqual(text, "Repository licence")
                if declared_size:
                    self.assertNotIn(url, pypi.requested)

    def test_repository_file_over_the_size_cap_is_not_taken_as_a_licence(self):
        oversized = b"x" * 200
        self.build_single(
            FakePackage(
                "rawpkg",
                "1.0.0",
                license_text=None,
                project_urls=[("Source", "https://github.com/acme/rawpkg")],
            ),
            FakePyPI(
                wheel_only={"rawpkg"},
                existing_urls={"https://github.com/acme/rawpkg/tree/1.0.0"},
                files={
                    raw_url("acme", "rawpkg", "1.0.0", "LICENSE"): oversized,
                    raw_url("acme", "rawpkg", "1.0.0", "LICENSE.txt"): b"Small licence\n",
                },
            ),
        )
        patcher = mock.patch.object(generate_python_notices, "MAX_LICENSE_FILE_BYTES", 100)
        patcher.start()
        self.addCleanup(patcher.stop)

        text, _ = self.license_section(self.generate_ok(), "rawpkg", "1.0.0")

        self.assertEqual(text, "Small licence")

    def test_wheel_texts_are_kept_and_nothing_is_fetched_for_them(self):
        packages = [
            FakePackage("requests", "2.32.3", license_text="Wheel MIT text"),
            FakePackage(
                "boto3",
                "1.44.6",
                license="Apache-2.0",
                license_text="Wheel Apache text",
                notice_text="Wheel NOTICE text",
            ),
        ]
        self.build_repo(packages, services={"svc_alpha": [(p.name, p.version) for p in packages]})

        region = self.generate_ok()

        self.assertEqual(self.pypi.requested, [])
        self.assertEqual(self.license_section(region, "requests", "2.32.3")[0], "Wheel MIT text")
        boto3 = self.block(region, "boto3", "1.44.6")
        self.assertEqual(self.file_section(boto3, "License text")[0], "Wheel Apache text")
        self.assertEqual(self.file_section(boto3, "NOTICE")[0], "Wheel NOTICE text")

    def test_apache_notice_missing_from_the_wheel_is_taken_upstream_best_effort(self):
        url = sdist_url("grpcio", "1.83.1")
        cases = [
            (
                "sdist ships a NOTICE",
                {"grpcio-1.83.1/NOTICE.txt": "Copyright 2015 gRPC authors.\n"},
            ),
            ("NOTICE nowhere", {}),
        ]
        for case, notice_files in cases:
            with self.subTest(case=case):
                self.build_single(
                    FakePackage(
                        "grpcio", "1.83.1", license="Apache-2.0", license_text="Wheel Apache text"
                    ),
                    FakePyPI(
                        files={
                            url: tar_gz(
                                {
                                    "grpcio-1.83.1/setup.py": "",
                                    "grpcio-1.83.1/LICENSE": "Sdist licence must not replace the wheel's\n",
                                    **notice_files,
                                }
                            )
                        }
                    ),
                )

                block = self.block(self.generate_ok(), "grpcio", "1.83.1")

                self.assertEqual(self.file_section(block, "License text")[0], "Wheel Apache text")
                notice = self.file_section(block, "NOTICE")
                if notice_files:
                    self.assertEqual(notice[0], "Copyright 2015 gRPC authors.")
                    self.assertIn(url, notice[1])
                else:
                    self.assertIsNone(notice)

    def test_of_several_licence_files_those_naming_the_declared_licence_are_kept(self):
        cases = [
            # (declared licence, licence texts expected in the entry)
            ("MIT", ["MIT text"]),
            ("Apache-2.0 OR MIT", ["Apache text", "MIT text"]),
        ]
        for declared, expected in cases:
            with self.subTest(declared=declared):
                url = sdist_url("dualpkg", "1.0.0")
                self.build_single(
                    FakePackage("dualpkg", "1.0.0", license=declared, license_text=None),
                    FakePyPI(
                        files={
                            url: tar_gz(
                                {
                                    "dualpkg-1.0.0/pyproject.toml": "",
                                    "dualpkg-1.0.0/LICENSE-APACHE": "Apache text\n",
                                    "dualpkg-1.0.0/LICENSE-MIT": "MIT text\n",
                                }
                            )
                        }
                    ),
                )

                text, _ = self.license_section(self.generate_ok(), "dualpkg", "1.0.0")

                for licence in ["Apache text", "MIT text"]:
                    if licence in expected:
                        self.assertIn(licence, text)
                    else:
                        self.assertNotIn(licence, text)

    def test_repository_named_only_by_homepage_or_github_label_supplies_the_text(self):
        repository = "https://github.com/Delgan/loguru"
        cases = [
            ("Homepage Project-URL", {"project_urls": [("Homepage", repository)]}),
            ("GitHub Project-URL", {"project_urls": [("GitHub", repository)]}),
            ("Home-page field", {"home_page": repository}),
        ]
        for case, metadata in cases:
            with self.subTest(case=case):
                self.build_single(
                    FakePackage("loguru", "0.7.3", license_text=None, **metadata),
                    FakePyPI(
                        wheel_only={"loguru"},
                        existing_urls={f"{repository}/tree/0.7.3"},
                        files={raw_url("Delgan", "loguru", "0.7.3", "LICENSE"): b"Loguru MIT\n"},
                    ),
                )

                text, origin = self.license_section(self.generate_ok(), "loguru", "0.7.3")

                self.assertEqual(text, "Loguru MIT")
                self.assertIn(repository, origin)

    def test_monorepo_release_tag_is_found_in_the_tag_list(self):
        cases = [
            # (name, version, tags git lists, tag whose files are read)
            ("magika", "0.6.3", ["python-v0.6.3", "js-v0.6.2"], "python-v0.6.3"),
            (
                "langchain-text-splitters",
                "1.1.2",
                ["langchain-text-splitters==1.1.2", "langchain-core==1.1.2"],
                "langchain-text-splitters==1.1.2",
            ),
            (
                "langchain-text-splitters",
                "1.1.2",
                ["langchain-text-splitters==1.1.2"],
                "langchain-text-splitters==1.1.2",
            ),
            ("langchain-community", "0.4.2", ["libs/community/v0.4.2"], "libs/community/v0.4.2"),
            ("toolkit", "1.2.3", ["v1.2.3"], "v1.2.3"),
            ("toolkit", "1.2.3", ["1.2.3"], "1.2.3"),
            ("toolkit", "1.2.3", ["release/1.2.3"], "release/1.2.3"),
        ]
        for name, version, tags, expected_tag in cases:
            with self.subTest(package=name, tags=tags):
                repository = f"https://github.com/acme/{name}"
                self.build_single(
                    FakePackage(
                        name, version, license_text=None, project_urls=[("Source", repository)]
                    ),
                    FakePyPI(
                        wheel_only={name},
                        existing_urls={repository},
                        files={
                            raw_url(
                                "acme", name, urllib.parse.quote(expected_tag, safe=""), "LICENSE"
                            ): f"{name} licence\n".encode()
                        },
                    ),
                )
                self.toolchain.tags[repository] = tags

                text, origin = self.license_section(self.generate_ok(), name, version)

                self.assertEqual(text, f"{name} licence")
                self.assertIn(expected_tag, origin)

    def test_ambiguous_monorepo_tags_match_nothing_and_generation_stops(self):
        repository = "https://github.com/acme/toolkit"
        self.build_single(
            FakePackage(
                "toolkit", "1.0.0", license_text=None, project_urls=[("Source", repository)]
            ),
            FakePyPI(
                wheel_only={"toolkit"},
                existing_urls={repository},
                files={
                    raw_url("acme", "toolkit", tag, "LICENSE"): b"some licence\n"
                    for tag in ("alpha-v1.0.0", "beta-v1.0.0")
                },
            ),
        )
        self.toolchain.tags[repository] = ["alpha-v1.0.0", "beta-v1.0.0"]

        self.assert_generation_stops("toolkit@1.0.0")

    def test_lone_release_tag_of_a_monorepo_sibling_matches_nothing_and_generation_stops(self):
        # The only tag of that version belongs to another package of the same
        # repository, so its licence file is not this package's.
        cases = [
            # (name, version, the one tag git lists)
            ("magika", "0.6.3", "js-v0.6.3"),
            ("langchain-community", "0.4.2", "libs/core/v0.4.2"),
            ("langchain-text-splitters", "1.1.2", "langchain-core==1.1.2"),
            ("toolkit", "1.2.3", "foo/v1.2.3"),
        ]
        for name, version, tag in cases:
            with self.subTest(package=name, tag=tag):
                repository = f"https://github.com/acme/{name}"
                self.build_single(
                    FakePackage(
                        name, version, license_text=None, project_urls=[("Source", repository)]
                    ),
                    FakePyPI(
                        wheel_only={name},
                        existing_urls={repository},
                        files={
                            raw_url(
                                "acme", name, urllib.parse.quote(tag, safe=""), "LICENSE"
                            ): b"sibling licence\n"
                        },
                    ),
                )
                self.toolchain.tags[repository] = [tag]

                self.assert_generation_stops(f"{name}@{version}")

    def test_git_is_never_asked_for_a_missing_repository_or_a_non_https_url(self):
        cases = [
            (
                "GitHub repository that does not exist",
                FakePackage(
                    "ghost",
                    "1.0.0",
                    license_text=None,
                    project_urls=[("Source", "https://github.com/acme/ghost")],
                ),
                set(),
            ),
            (
                "plain-http code repository of an LGPL package",
                FakePackage(
                    "lgpl-http",
                    "1.0.0",
                    license="LGPL-3.0-only",
                    project_urls=[("Code", "http://git.example.org/acme/lgpl-http")],
                ),
                {"http://git.example.org/acme/lgpl-http"},
            ),
        ]
        for case, package, existing_urls in cases:
            with self.subTest(case=case):
                self.build_single(
                    package, FakePyPI(wheel_only={package.name}, existing_urls=existing_urls)
                )

                self.assert_generation_stops(f"{package.name}@1.0.0")
                self.assertEqual(self.toolchain.git_calls, [])

    def test_upstream_error_other_than_404_stops_generation_naming_the_package(self):
        repository = "https://github.com/OpenNMT/CTranslate2"
        sdist = sdist_url("ctranslate2", "4.9.1")
        raw_license = raw_url("OpenNMT", "CTranslate2", "v4.9.1", "LICENSE")
        cases = [
            (
                "sdist download 503",
                sdist,
                urllib.error.HTTPError(sdist, 503, "Unavailable", {}, None),
            ),
            (
                "raw file unreachable",
                raw_license,
                urllib.error.URLError("Name or service not known"),
            ),
        ]
        for case, failing_url, error in cases:
            with self.subTest(case=case):
                self.build_single(
                    FakePackage(
                        "ctranslate2",
                        "4.9.1",
                        license_text=None,
                        project_urls=[("Source", repository)],
                    ),
                    FakePyPI(
                        existing_urls={f"{repository}/tree/v4.9.1"},
                        # Were the error taken for "absent", these would let generation pass.
                        files={
                            raw_license: b"MIT License\n",
                            raw_url("OpenNMT", "CTranslate2", "v4.9.1", "LICENSE.txt"): (
                                b"MIT License\n"
                            ),
                        },
                        failures={failing_url: error},
                    ),
                )

                self.assert_generation_stops("ctranslate2@4.9.1")


APACHE_LICENSE_EXCERPT = """\
                                 Apache License
                           Version 2.0, January 2004

   2. Grant of Copyright License. Subject to the terms and conditions of
      this License, each Contributor hereby grants to You a perpetual,

   APPENDIX: How to apply the Apache License to your work.

      boilerplate notice, with the fields enclosed by brackets "[]"
      replaced with your own identifying information. (Don't include
      the brackets!)  The text should be enclosed in the appropriate
      comment syntax for the file format. We also recommend that a
      file or class name and description of purpose be included on the
      same "printed page" as the copyright notice for easier
      identification within third-party archives.

   Copyright [yyyy] [name of copyright owner]
"""


class CopyrightColumnTest(GeneratorHarness):
    """The package index's Copyright column names the holder: the licence text's own
    copyright statement, else one built from the package author, else nothing."""

    def test_copyright_column_shows_the_holder_and_never_licence_prose_or_a_template(self):
        cases = [
            # (package, licence text, author, expected Copyright cell)
            (
                "apache-full-text",
                APACHE_LICENSE_EXCERPT,
                "Upstream Author",
                "Copyright (c) Upstream Author",
            ),
            (
                "holder-line",
                "MIT License\n\nCopyright (c) 2020 Foo Ltd\n\nPermission is hereby granted",
                "Upstream Author",
                "Copyright (c) 2020 Foo Ltd",
            ),
            ("holder-name", "Copyright Google LLC\n", "Upstream Author", "Copyright Google LLC"),
            (
                "holder-line-spaced",
                "MIT License\n\nCopyright (c)    2018-     SYSTRAN.\n",
                "Upstream Author",
                "Copyright (c) 2018- SYSTRAN.",
            ),
            (
                "angle-template",
                "MIT License\n\nCopyright (c) <year> <copyright holders>\n",
                "Upstream Author",
                "Copyright (c) Upstream Author",
            ),
            (
                "here-template",
                "Copyright CURRENT_YEAR_HERE YOUR_NAME_HERE\n",
                "Upstream Author",
                "Copyright (c) Upstream Author",
            ),
            (
                "bundled-colon",
                (
                    "Apache License\n\nThis product bundles code:\n"
                    "Copyright: 2004-2025 The Apache Software Foundation.\n"
                ),
                "Upstream Author",
                "Copyright (c) Upstream Author",
            ),
            (
                "bundled-lowercase",
                (
                    "Apache License\n\nThird-party code:\n"
                    "copyright (c) Google inc and (c) others, licensed under the\n"
                ),
                "Upstream Author",
                "Copyright (c) Upstream Author",
            ),
            ("no-holder", "MIT License\n\nPermission is hereby granted\n", "", ""),
        ]
        self.build_repo(
            [
                FakePackage(name, "1.0.0", license_text=text, author=author)
                for name, text, author, _ in cases
            ],
            services={"svc_alpha": [(name, "1.0.0") for name, *_ in cases]},
        )

        region = self.generate_ok()

        for name, _, _, expected in cases:
            with self.subTest(package=name):
                row = re.search(
                    rf"(?m)^\| `{re.escape(name)}` \| 1\.0\.0 \| MIT \| (.*) \|$", region
                )
                self.assertIsNotNone(row, f"no index row for {name}")
                self.assertEqual(row.group(1).strip(), expected)


if __name__ == "__main__":
    unittest.main()
