#!/usr/bin/env python3
"""
Generates the `backend` region of THIRD-PARTY-NOTICES.md.

Scope: production Python dependencies of every backend microservice under
src/. For each service that has a pyproject.toml the script reconciles its
.venv via `uv sync --frozen --no-install-project --all-groups --no-group
<group>` for every dev/test group (regenerating the lock with `uv lock` first
if none is found), installs pip-licenses into that venv, scrapes license
metadata and license texts, then removes pip-licenses.

The excluded groups are computed per service, not hardcoded: the script reads
each service's own `[dependency-groups]` table and excludes only dev/test
TOOLING groups (dev, test, tests, lint, typing, docs). Non-dev PRODUCTION
groups — e.g. crew's `dotdict` or the `transitive-pins` group most services
declare — are deliberately INCLUDED, because the corresponding Dockerfiles
install them too (`uv sync --frozen --no-install-project --all-groups`
there, not a plain `uv sync`, which only installs main + the "dev" group).
Excluding them previously caused real shipped dependencies to be missing from
the notices.

The sandbox manager image also ships wheelhouses downloaded from hash-pinned
requirements lockfiles (REQUIREMENTS_LOCKS). Each one is installed into a
throwaway venv in a temporary directory and scanned the same way. Packages
present in several services or lockfiles are deduplicated by name + version.

The model and data files that our Dockerfiles download are not packages, so no
scan finds them: DATA_FILES lists them by hand, and data-file-licenses/ holds
their licence texts.

Every LGPL or MPL package gets a Source line: the sdist of that exact release
from the PyPI JSON API or, for a wheel-only release, the code repository its
metadata names at the tag of that release ("<version>", "v<version>", or a
single tag ending in the version such as "<name>==<version>").
Generation stops when neither exists.

Every package carries its licence text. When the wheel ships none, the text
comes from the sdist of that exact release (read from the archive, never
extracted or executed) or else from the GitHub repository at the tag of that
release; the entry names where it came from, and generation stops when neither
has one. Apache-2.0 packages whose wheel ships no NOTICE get it the same way,
best effort. Generation therefore needs network access; --check does not.

The generated Markdown is spliced directly into THIRD-PARTY-NOTICES.md between
the `<!-- BEGIN GENERATED: backend -->` / `<!-- END GENERATED: backend -->`
markers. The frontend half of that file is owned by
frontend/scripts/generate-third-party-notices.mjs, which splices its own
`frontend` region the same way — the two never touch each other's region.
Idempotent — re-running overwrites the backend region in place.

Usage (from repository root):
    python scripts/generate-python-notices.py
    python scripts/generate-python-notices.py --check   # CI: fail if stale

Run it on Linux, the platform CI and the shipped images use. The scan reads
what is installed in each venv, so a Windows run drops Linux-only packages,
adds Windows-only ones and can miss licence texts; --check compares only the
lockfile hashes and the data files section, so it does not catch it. On
Windows, use WSL or a Linux container against a separate copy of the
repository: this script syncs every src/*/.venv and would replace the Windows
venvs of the working tree.

Requires: Python 3.12+ with uv installed (`uv` must be on PATH).
Only stdlib is imported by this script itself.
"""

from __future__ import annotations

import contextlib
import datetime
import email.message
import email.parser
import hashlib
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
import tomllib
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from collections import defaultdict
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path
from typing import NamedTuple

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
NOTICES_FILE = REPO_ROOT / "THIRD-PARTY-NOTICES.md"
NOTICES_SKELETON_FILE = SCRIPTS_DIR / "notices-skeleton.md"
DATA_FILE_LICENSES_DIR = SCRIPTS_DIR / "data-file-licenses"

BACKEND_BEGIN_MARKER = "<!-- BEGIN GENERATED: backend -->"
BACKEND_END_MARKER = "<!-- END GENERATED: backend -->"


def tracked_files(*pathspecs: str) -> list[str]:
    """Return the repository-relative paths git tracks for these pathspecs.

    Asking git rather than globbing the filesystem keeps an untracked local file
    out of the notices; CI's checkout never has one, so a glob made local output
    disagree with --check.
    """
    return subprocess.run(
        ["git", "ls-files", "--", *pathspecs],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()


# Every backend service whose pyproject.toml is tracked, so a new or renamed
# service is never silently skipped.
SERVICES = sorted(
    Path(pyproject).parent.as_posix() for pyproject in tracked_files(":(glob)src/*/pyproject.toml")
)

# Hash-pinned requirements lockfiles whose wheels ship in the sandbox manager
# image: src/sandbox_new/Dockerfile.manager downloads every pin of these into its
# predefined and system-venv wheelhouses. A new lockfile in that directory is
# picked up without editing this list.
REQUIREMENTS_LOCKS = sorted(
    tracked_files(
        ":(glob)src/sandbox_new/system-venv-requirements/*.txt",
        "src/sandbox_new/predefined-requirements.txt",
    )
)

BOOTSTRAP_PACKAGES = {
    "pip",
    "pip-licenses",
    "prettytable",
    "wcwidth",
    "setuptools",
    "wheel",
    "piplicenses",
}

# Local path dependencies (uv.lock `source = { directory = ... }`) that are our
# own code, not third-party packages: "dotdict" (src/shared/dotdict).
FIRST_PARTY_NAMES: frozenset[str] = frozenset({"dotdict"})
FIRST_PARTY_AUTHOR_DOMAINS: tuple[str, ...] = ("hys-enterprise.com",)

# Dependency-group names treated as dev/test TOOLING and excluded via
# `uv sync --no-group`. Anything else a service declares (dotdict,
# transitive-pins, ...) is a production group and stays installed, matching
# what that service's Dockerfile actually ships.
DEV_GROUP_NAMES: frozenset[str] = frozenset({"dev", "test", "tests", "lint", "typing", "docs"})

# C6 — SPDX overrides for packages whose PyPI metadata declares the wrong license,
# or only a vague classifier ("BSD License") that scripts/check-licenses.mjs cannot
# evaluate. Each entry confirmed by reading the actual shipped LICENSE body text from
# the wheel. Keyed by normalized name, or "name@version" when only that version's
# metadata is wrong.
SPDX_OVERRIDES: dict[str, str] = {
    "pywin32": "LGPL-2.1",  # metadata says PSF; wheel ships GNU LGPL v2.1 text
    "chroma-hnswlib": "Apache-2.0",  # metadata UNKNOWN; wheel ships Apache-2.0 text
    "embedchain": "Apache-2.0",  # metadata Other/Proprietary; wheel ships Apache-2.0 text
    # Metadata "BSD License" / "BSD"; wheel ships 3-clause text (no-endorsement clause).
    "asgiref": "BSD-3-Clause",
    "authlib": "BSD-3-Clause",
    "blis": "BSD-3-Clause",
    "channels": "BSD-3-Clause",
    "channels-redis": "BSD-3-Clause",
    "colorama": "BSD-3-Clause",
    "django-filter": "BSD-3-Clause",
    "django-redis": "BSD-3-Clause",
    "django-storages": "BSD-3-Clause",
    "events": "BSD-3-Clause",
    "fastuuid": "BSD-3-Clause",
    "httpx": "BSD-3-Clause",
    "isodate": "BSD-3-Clause",
    "jinja2": "BSD-3-Clause",
    "joserfc": "BSD-3-Clause",
    "jsonpatch": "BSD-3-Clause",
    "jsonpointer": "BSD-3-Clause",
    "mpmath": "BSD-3-Clause",
    "pandas": "BSD-3-Clause",  # bundled third-party code under LICENSES/ is MIT/Apache/public domain
    "pyperclip": "BSD-3-Clause",
    "pysocks": "BSD-3-Clause",  # metadata "BSD"
    "sqlparse": "BSD-3-Clause",
    "sympy": "BSD-3-Clause",
    "websockets": "BSD-3-Clause",  # 13.x says "BSD License"; 16.x already declares BSD-3-Clause
    # Metadata "BSD License"; wheel ships 2-clause text.
    "nest-asyncio2": "BSD-2-Clause",
    "pyasn1-modules": "BSD-2-Clause",
    "pycryptodome": "BSD-2-Clause",  # the rest of its code is public domain (no conditions)
    "scrapfly-sdk": "BSD-2-Clause",  # metadata "BSD"
    # Several classifiers; the shipped text says which combination applies.
    "packaging": "Apache-2.0 OR BSD-2-Clause",  # "either of the licenses in LICENSE.APACHE or LICENSE.BSD"
    "python-dateutil": "Apache-2.0 AND BSD-3-Clause",  # older code BSD-3, newer contributions Apache-2.0
    # Metadata "GNU Library or Lesser General Public License (LGPL)"; wheel ships LGPL v3 "or (at your
    # option) any later version". Its OpenSSL linking exception only adds permissions and has no SPDX
    # id, and the Zlib terms it offers for psycopg/adapter* and microprotocol* are an alternative.
    "psycopg2-binary": "LGPL-3.0-or-later",
    "pebble": "LGPL-3.0-only",  # metadata "GNU Library or Lesser General Public License (LGPL)"; wheel ships LGPL v3
    # Metadata "BSD-3-Clause, Apache-2.0, dependency licenses". Its own code is either licence;
    # the bundled PDFium binary is BSD-3-Clause AND Apache-2.0 plus the libraries whose texts the
    # wheel ships under dist-info/licenses/BUILD_LICENSES: abseil (Apache-2.0), llvm-libc
    # (Apache-2.0 WITH LLVM-exception), fast_float/lcms/simdutf (MIT), libopenjpeg (BSD-2-Clause),
    # zlib, libpng, libtiff, FreeType (FTL), libjpeg-turbo (IJG AND BSD-3-Clause AND Zlib), ICU
    # (Unicode-3.0) and AGG 2.3 (a notice-only permissive licence with no SPDX id).
    "pypdfium2": (
        "(Apache-2.0 OR BSD-3-Clause) AND BSD-3-Clause AND Apache-2.0 AND MIT AND BSD-2-Clause"
        " AND Zlib AND libpng-2.0 AND libtiff AND FTL AND IJG AND Unicode-3.0"
    ),
    # Metadata "BSD License"; numpy 2.x already declares a full SPDX expression, so only this version.
    "numpy@1.26.4": "BSD-3-Clause",
}

# Licences that oblige us to tell the recipient where the source code is.
# Matches SPDX ids ("LGPL-3.0-only", "MPL-2.0 AND MIT"), the short forms some
# packages declare with the version glued on ("LGPLv3", "MPL2"), and the
# free-text names ("Mozilla Public License 2.0 (MPL 2.0)", the old "GNU Library
# General Public License"). No word boundary after the name, so the glued
# version does not stop the match.
WEAK_COPYLEFT_PATTERN = re.compile(
    r"\b(LGPL|MPL)|Lesser General Public|Library General Public|Mozilla Public", re.IGNORECASE
)

# Project-URL labels that name a code repository, compared after PEP 753
# normalisation (lowercase, punctuation and whitespace removed).
SOURCE_PROJECT_URL_LABELS: frozenset[str] = frozenset(
    {"source", "code", "repository", "sourcecode", "github"}
)

# Labels of a project's homepage; read for the licence text only when it is a GitHub repository.
HOMEPAGE_PROJECT_URL_LABELS: frozenset[str] = frozenset({"homepage", "home"})

PYPI_RELEASE_URL = "https://pypi.org/pypi/{name}/{version}/json"
# A GitHub repository URL, and the directory a /tree/<ref>/<path> URL points
# at ("https://github.com/langchain-ai/langchain-community/tree/main/libs/community").
GITHUB_REPOSITORY_PATTERN = re.compile(
    r"^https?://(?:www\.)?github\.com/(?P<owner>[^/#?]+)/(?P<repository>[^/#?]+)"
    r"(?:/tree/[^/#?]+/(?P<subdirectory>[^#?]*))?"
)
GITHUB_RAW_FILE_URL = "https://raw.githubusercontent.com/{owner}/{repository}/{tag}/{path}"
LOOKUP_TIMEOUT_SECONDS = 30
# An sdist is downloaded whole to read its licence files; larger ones are skipped
# in favour of the code repository. The biggest one the notices need today is
# about 32 MiB (langchain-community).
MAX_SDIST_BYTES = 64 * 1024 * 1024
# Larger "licence" files are not licence texts; they are skipped.
MAX_LICENSE_FILE_BYTES = 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 64 * 1024


class DataFileLicenseText(NamedTuple):
    """A licence text kept in DATA_FILE_LICENSES_DIR, because the data file's source ships none."""

    title: str
    file_name: str
    origin: str


class DataFile(NamedTuple):
    """A third-party model or data file a Dockerfile downloads into one of our images."""

    name: str
    source: str
    pins: tuple[str, ...]
    images: tuple[str, ...]
    license: str
    license_texts: tuple[DataFileLicenseText, ...] = ()


# No package metadata names these files, so they are listed by hand. When a Dockerfile
# starts to download another file, or changes a pinned revision or sha256, change this list.
DATA_FILES: tuple[DataFile, ...] = (
    DataFile(
        name="Whisper speech recognition model (faster-whisper-small)",
        source="https://huggingface.co/Systran/faster-whisper-small/tree/536b0662742c02347bc0e980a01041f333bce120",
        pins=("revision `536b0662742c02347bc0e980a01041f333bce120`",),
        images=("sandbox_worker",),
        license=(
            "MIT, as the model card states. The model is a conversion of "
            "[openai/whisper-small](https://huggingface.co/openai/whisper-small), whose model card "
            "states Apache-2.0"
        ),
        license_texts=(
            DataFileLicenseText(
                title="MIT license text",
                file_name="faster-whisper-MIT.txt",
                origin=(
                    "the LICENSE file of https://github.com/SYSTRAN/faster-whisper, the project that "
                    "publishes the model; the model repository ships no licence file"
                ),
            ),
            DataFileLicenseText(
                title="Apache-2.0 license text",
                file_name="Apache-2.0.txt",
                origin=(
                    "https://www.apache.org/licenses/LICENSE-2.0.txt; the openai/whisper-small "
                    "repository ships no licence file"
                ),
            ),
        ),
    ),
    # tiktoken checks each download against the sha256 its own source code pins
    # (tiktoken_ext/openai_public.py), so a tiktoken upgrade can change these.
    DataFile(
        name="tiktoken encoding o200k_base",
        source="https://openaipublic.blob.core.windows.net/encodings/o200k_base.tiktoken",
        pins=("sha256 `446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d`",),
        images=("knowledge_new", "realtime"),
        license="The source states no clear licence for this file",
    ),
    DataFile(
        name="tiktoken encoding cl100k_base",
        source="https://openaipublic.blob.core.windows.net/encodings/cl100k_base.tiktoken",
        pins=("sha256 `223921b76ee99bde995b7ff738513eef100fb51d18c93597a113bcffe865b2a7`",),
        images=("knowledge_new",),
        license="The source states no clear licence for this file",
    ),
    DataFile(
        name="NLTK stop words corpus",
        source="https://raw.githubusercontent.com/nltk/nltk_data/98e14261eaec2244af1db4ec5b282112444495aa/packages/corpora/stopwords.zip",
        pins=(
            "revision `98e14261eaec2244af1db4ec5b282112444495aa`",
            "sha256 `48c0e52d8b52546e827f53761fb30300c0ab94f70660d28bd65ba0a86270946b`",
        ),
        images=("knowledge_new",),
        license=(
            "The source states no clear licence for this file: nltk_data lists it under "
            '"Unclarified, Unknown, Ambiguous, or Citation-Only" in '
            "[DATASET-LICENSES.md](https://github.com/nltk/nltk_data/blob/98e14261eaec2244af1db4ec5b282112444495aa/DATASET-LICENSES.md)"
        ),
    ),
)


DATA_FILES_HEADING = "## Model and data files in the Docker images"


class UpstreamFileKind(NamedTuple):
    """A kind of file the notices reproduce: how to spot it in an sdist and what to ask a repository for."""

    label: str
    sdist_file_pattern: re.Pattern[str]
    repository_file_names: tuple[str, ...]


LICENSE_FILES = UpstreamFileKind(
    label="Licence text",
    sdist_file_pattern=re.compile(r"^(LICEN[CS]E|COPYING)([-._].*)?$", re.IGNORECASE),
    # A repository cannot be listed over raw.githubusercontent.com, so the
    # common spellings of the same names are asked for one by one.
    repository_file_names=(
        "LICENSE",
        "LICENSE.txt",
        "LICENSE.md",
        "LICENSE.rst",
        "LICENCE",
        "LICENCE.txt",
        "LICENCE.md",
        "LICENSE-MIT",
        "LICENSE-APACHE",
        "LICENSE.MIT",
        "LICENSE.APACHE",
        "COPYING",
        "COPYING.txt",
    ),
)
NOTICE_FILES = UpstreamFileKind(
    label="NOTICE",
    sdist_file_pattern=re.compile(r"^NOTICE([-._].*)?$", re.IGNORECASE),
    repository_file_names=("NOTICE", "NOTICE.txt", "NOTICE.md"),
)


class UpstreamText(NamedTuple):
    """File text found upstream and a sentence fragment naming where it came from."""

    text: str
    origin: str


class UpstreamLookupError(Exception):
    """Raised when PyPI or a code repository cannot be reached, or answers with an error other than 404."""


class SourceLinkError(Exception):
    """Raised when an LGPL or MPL package has no source location the notices can link."""


class LicenseTextError(Exception):
    """Raised when packages ship no licence text and neither their sdist nor their repository has one."""


def log(msg: str) -> None:
    print(f"[python-notices] {msg}", file=sys.stderr)


def get_git_sha() -> str:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(REPO_ROOT),
            check=True,
            capture_output=True,
            text=True,
        )
        return proc.stdout.strip()
    except subprocess.CalledProcessError:
        return "UNKNOWN"


def file_hash(path: Path) -> str:
    if not path.exists():
        return "no-lock"
    return hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def lock_hash(svc_dir: Path) -> str:
    return file_hash(svc_dir / "uv.lock")


def load_pyproject(svc_dir: Path) -> dict:
    """Parse a service's pyproject.toml. Returns {} if missing/unreadable."""
    pyproject = svc_dir / "pyproject.toml"
    if not pyproject.exists():
        return {}
    with pyproject.open("rb") as f:
        return tomllib.load(f)


def dependency_group_names(svc_dir: Path) -> set[str]:
    """Names of the `[dependency-groups]` table declared by this service's
    pyproject.toml, e.g. {"dev", "transitive-pins"} for knowledge_new,
    {"dev", "dotdict", "transitive-pins"} for crew."""
    data = load_pyproject(svc_dir)
    groups = data.get("dependency-groups", {})
    return set(groups.keys())


def dev_group_names(svc_dir: Path) -> list[str]:
    """Groups to pass to `uv sync --no-group` for this service: only the
    dev/test tooling groups it declares (see DEV_GROUP_NAMES).
    Production-only groups (dotdict, transitive-pins, ...) are
    intentionally kept installed — they ship in the service's Docker image
    and must be captured in the notices."""
    declared = dependency_group_names(svc_dir)
    excluded = {g for g in declared if g.lower() in DEV_GROUP_NAMES}
    return sorted(excluded)


def project_name(svc_dir: Path) -> str | None:
    """The service's own root/self package name, e.g. "webhook",
    "epicstaff-graph" for crew, "realtime", "knowledge", "auditor". Used to
    exclude a service's own first-party package from the notices even if it
    ended up installed in the venv (stale venv predating
    `--no-install-project`, or a developer running a plain `uv sync
    --all-groups`).

    Read from PEP 621 `[project].name` — the only place these projects
    declare their name."""
    data = load_pyproject(svc_dir)
    name = data.get("project", {}).get("name")
    return normalize_name(name) if name else None


def uv_sync_cmd(svc_dir: Path) -> list[str]:
    """Build the `uv sync --frozen --no-install-project --all-groups
    [--no-group ...]` command for this service.

    `--all-groups` matches what the service's own Dockerfile installs (main +
    every dependency group) — a plain `uv sync` would install main + the
    "dev" group only. `--no-group` then strips back out just the dev/test
    tooling groups this service declares, so production-only groups
    (dotdict, transitive-pins, ...) install the same way the Dockerfile
    installs them."""
    cmd = ["uv", "sync", "--frozen", "--no-install-project", "--all-groups"]
    for group in dev_group_names(svc_dir):
        cmd += ["--no-group", group]
    return cmd


def run(
    cmd: list[str],
    cwd: Path | None = None,
    check: bool = True,
    env: dict[str, str] | None = None,
) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        check=check,
        capture_output=True,
        text=True,
        env=env,
    )


def venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def bootstrap_venv(svc_dir: Path) -> Path | None:
    """Ensure the venv has exactly the production dependency groups
    installed (main + any non-dev/test groups such as dotdict,
    transitive-pins) and no project/self package.
    Returns the venv directory Path on success, None on failure.

    Strategy:
    1. Sync with `uv sync --frozen --no-install-project --all-groups
       --no-group <dev/test groups>`. This always runs, even if a .venv
       already exists — a stale venv (created before this fix, or with the
       wrong group scope) must reconcile to the correct scope rather than
       being reused as-is. `--no-install-project` never installs the
       service's own package, so there is no after-the-fact uninstall step
       to run.
    2. If no lock is found, regenerate one with `uv lock` and retry once.
    3. The venv always lands at the deterministic `.venv` under the service
       directory — that is where `uv sync` puts it, so there is nothing to
       query for.
    """
    pyproject = svc_dir / "pyproject.toml"
    if not pyproject.exists():
        log(f"  skip {svc_dir.name}: no pyproject.toml")
        return None

    venv_dir = svc_dir / ".venv"
    already_has_venv = venv_dir.exists() and venv_python(venv_dir).exists()
    excluded = dev_group_names(svc_dir)
    excluded_desc = ",".join(excluded) if excluded else "(none)"
    if already_has_venv:
        log(f"  {svc_dir.name}: .venv exists — reconciling (--no-group {excluded_desc})")
    else:
        log(f"  {svc_dir.name}: no .venv — bootstrapping (--no-group {excluded_desc})")

    try:
        run(uv_sync_cmd(svc_dir), cwd=svc_dir)
        log(f"  {svc_dir.name}: uv sync done")
    except subprocess.CalledProcessError as exc:
        stderr = exc.stderr.strip()
        if "lock" not in stderr.lower():
            log(f"  {svc_dir.name}: uv sync failed: {stderr[:400]}")
            return None
        log(f"  {svc_dir.name}: no usable lock — running uv lock")
        try:
            run(["uv", "lock"], cwd=svc_dir)
        except subprocess.CalledProcessError as lock_exc:
            log(f"  {svc_dir.name}: uv lock failed: {lock_exc.stderr.strip()[:400]}")
            return None
        try:
            run(uv_sync_cmd(svc_dir), cwd=svc_dir)
            log(f"  {svc_dir.name}: uv sync done")
        except subprocess.CalledProcessError as retry_exc:
            log(f"  {svc_dir.name}: uv sync failed after relock: {retry_exc.stderr.strip()[:400]}")
            return None

    if not venv_dir.exists() or not venv_python(venv_dir).exists():
        log(f"  {svc_dir.name}: could not locate venv after sync")
        return None

    log(f"  {svc_dir.name}: venv at {venv_dir}")
    return venv_dir


def run_pip_licenses(py: Path) -> list[dict]:
    proc = run(
        [
            str(py),
            "-m",
            "piplicenses",
            "--format=json",
            "--with-license-file",
            "--with-notice-file",
            "--no-license-path",
            # Required for the FIRST_PARTY_AUTHOR_DOMAINS check below: without
            # --with-authors, pip-licenses' JSON rows never include an
            # "Author" key at all (it's not a default column), so
            # entry.get("Author") was always empty and that check never
            # fired for ANY package.
            "--with-authors",
        ],
        check=True,
    )
    return json.loads(proc.stdout)


def normalize_name(name: str) -> str:
    return name.strip().lower().replace("_", "-")


def installed_distributions(venv_dir: Path) -> Iterator[tuple[Path, email.message.Message]]:
    """Yield the dist-info directory and parsed METADATA headers of every distribution in the venv."""
    site_packages_dirs = [
        *venv_dir.glob("lib/python*/site-packages"),
        venv_dir / "Lib" / "site-packages",
    ]
    for site_packages in site_packages_dirs:
        for metadata_path in sorted(site_packages.glob("*.dist-info/METADATA")):
            metadata = email.parser.Parser().parsestr(
                metadata_path.read_text(encoding="utf-8", errors="backslashreplace"),
                headersonly=True,
            )
            yield metadata_path.parent, metadata


def distribution_key(metadata: email.message.Message) -> tuple[str, str]:
    return normalize_name(metadata["Name"] or ""), metadata["Version"] or ""


def declared_license_texts(venv_dir: Path) -> dict[tuple[str, str], str]:
    """Read every `License-File:` a package's METADATA declares, keyed by (normalized_name, version).

    pip-licenses only matches LICENSE*/COPYING* basenames and stops at the first match, so it
    misses e.g. the FreeType and libjpeg texts pypdfium2 ships and all but one of numpy's files.
    NOTICE files are left out: they still reach the NOTICE section through pip-licenses.
    """
    texts: dict[tuple[str, str], str] = {}
    for dist_info, metadata in installed_distributions(venv_dir):
        dist_info_root = dist_info.resolve()
        sections = []
        complete = True
        for license_path in metadata.get_all("License-File") or []:
            # Case-sensitive on purpose: mirrors pip-licenses' own "NOTICE.*" match.
            if Path(license_path).name.startswith("NOTICE"):
                continue
            # PEP 639 puts declared files under licenses/; older wheels put them at the root.
            candidates = [dist_info / "licenses" / license_path, dist_info / license_path]
            # Metadata is untrusted: never read outside the dist-info (../ or absolute paths).
            found = next(
                (
                    candidate
                    for candidate in candidates
                    if candidate.resolve().is_relative_to(dist_info_root) and candidate.is_file()
                ),
                None,
            )
            if found is None:
                log(f"  {dist_info.name}: declared License-File {license_path} not readable")
                complete = False
                break
            text = found.read_text(encoding="utf-8", errors="backslashreplace").strip()
            sections.append((license_path, text))
        # Partial set: keep pip-licenses' text rather than risk dropping the file it found.
        if not complete or not sections:
            continue
        texts[distribution_key(metadata)] = join_file_texts(sections)
    return texts


def declared_project_urls(venv_dir: Path) -> dict[tuple[str, str], list[tuple[str, str]]]:
    """Read every `Project-URL: <label>, <url>` header, keyed by (normalized_name, version)."""
    project_urls: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for _dist_info, metadata in installed_distributions(venv_dir):
        pairs = []
        for header in metadata.get_all("Project-URL") or []:
            label, separator, url = header.partition(",")
            if separator and url.strip():
                pairs.append((label.strip(), url.strip()))
        project_urls[distribution_key(metadata)] = pairs
    return project_urls


def scan_venv(venv_dir: Path, label: str) -> list[dict] | None:
    """Install pip-licenses into the venv, scan it, uninstall pip-licenses.

    Returns raw pip-licenses JSON entries, each with its METADATA Project-URLs
    under "ProjectURLs" and, where the METADATA declares licence files, their
    full text under "LicenseText". Empty for a venv with no third-party
    packages; None when the venv could not be scanned.
    """
    py = venv_python(venv_dir)

    log(f"  installing pip-licenses into the {label} venv")
    try:
        # `uv pip install --python`, not `python -m pip install`: uv-managed
        # venvs are not seeded with pip by default, so the target venv's own
        # pip module may not exist at all.
        # Pinned so a new release cannot change the scan's JSON shape:
        # pip-licenses 6 turned "Author" from a string into a list.
        run(["uv", "pip", "install", "--python", str(py), "pip-licenses==5.5.5"], check=True)
    except subprocess.CalledProcessError as exc:
        log(f"  pip-licenses install failed for {label}: {exc.stderr.strip()[:300]}")
        return None

    try:
        entries = run_pip_licenses(py)
        log(f"  {label}: found {len(entries)} packages")
        declared_texts = declared_license_texts(venv_dir)
        project_urls = declared_project_urls(venv_dir)
        for entry in entries:
            key = (normalize_name(entry.get("Name") or ""), entry.get("Version") or "")
            declared_text = declared_texts.get(key)
            if declared_text:
                entry["LicenseText"] = declared_text
            entry["ProjectURLs"] = project_urls.get(key, [])
        return entries
    except subprocess.CalledProcessError as exc:
        log(f"  pip-licenses failed for {label}: {exc.stderr.strip()[:300]}")
        return None
    finally:
        # Best-effort cleanup: it must never mask the scan's own result or error.
        with contextlib.suppress(Exception):
            run(
                [
                    "uv",
                    "pip",
                    "uninstall",
                    "--python",
                    str(py),
                    "pip-licenses",
                    "prettytable",
                    "wcwidth",
                ],
                check=False,
            )


def scan_service_venv(svc_dir: Path) -> list[dict] | None:
    """Sync the service's .venv to its production groups and scan it.

    Returns None when the service could not be synced or scanned.
    """
    venv_dir = bootstrap_venv(svc_dir)
    if venv_dir is None:
        return None
    return scan_venv(venv_dir, f"{svc_dir.name}/.venv")


def scan_requirements_lock(lock_rel: str) -> list[dict] | None:
    """Install a hash-pinned requirements lockfile into a throwaway venv and scan it.

    The install mirrors the image build: wheels only, no dependency resolution,
    hashes required. uv evaluates each pin's environment markers for this Linux
    interpreter, so pins for other platforms (win32, emscripten) drop out just as
    they do in the image. The venv lives in a temporary directory outside the
    repository and is removed afterwards.

    Returns None when the lockfile could not be installed or scanned.
    """
    lock_path = REPO_ROOT / lock_rel
    with tempfile.TemporaryDirectory(prefix="python-notices-") as temporary_directory:
        venv_dir = Path(temporary_directory) / "venv"
        try:
            run(["uv", "venv", "--no-config", "--python", "3.12", str(venv_dir)])
            run(
                [
                    "uv",
                    "pip",
                    "install",
                    "--no-config",
                    "--no-deps",
                    "--require-hashes",
                    "--only-binary",
                    ":all:",
                    "--python",
                    str(venv_python(venv_dir)),
                    "-r",
                    str(lock_path),
                ]
            )
        except subprocess.CalledProcessError as exc:
            log(f"  {lock_rel}: install failed: {exc.stderr.strip()[:400]}")
            return None
        return scan_venv(venv_dir, lock_rel)


def is_internal_placeholder_package(version: str, entry: dict) -> bool:
    """Secondary safety net for a first-party root/path package that isn't
    caught by name (FIRST_PARTY_NAMES / a service's own project_name) or
    by author domain — e.g. a future service added without updating those
    lists. Deliberately narrow: internal scaffold packages are version
    0.1.0 (the default for a freshly scaffolded project) AND ship no SPDX
    license AND no license text. A real PyPI package matching all three simultaneously
    would be extremely unusual for something actually used in production."""
    if version != "0.1.0":
        return False
    spdx = (entry.get("License") or "UNKNOWN").strip() or "UNKNOWN"
    license_text = (entry.get("LicenseText") or "UNKNOWN").strip() or "UNKNOWN"
    return spdx.upper() == "UNKNOWN" and license_text.upper() == "UNKNOWN"


def add_entries(
    packages: dict[tuple[str, str], dict],
    entries: list[dict],
    first_party_root_names: set[str],
) -> None:
    """Normalise raw pip-licenses entries into `packages`, keyed by (normalized_name, version).

    Drops bootstrap tooling and first-party packages; the first source to report
    a name + version wins, so a package shared by several venvs is listed once.
    """
    for entry in entries:
        name = entry.get("Name") or ""
        version = entry.get("Version") or ""
        if not name or normalize_name(name) in BOOTSTRAP_PACKAGES:
            continue
        if normalize_name(name) in FIRST_PARTY_NAMES:
            log(f"  skipping first-party package: {name}")
            continue
        if normalize_name(name) in first_party_root_names:
            log(f"  skipping first-party package (service root package): {name}")
            continue
        author_raw = (entry.get("Author") or "").strip().lower()
        if any(domain in author_raw for domain in FIRST_PARTY_AUTHOR_DOMAINS):
            log(f"  skipping first-party package (author domain): {name}")
            continue
        if is_internal_placeholder_package(version, entry):
            log(
                f"  skipping first-party package (unversioned internal, no license): {name}@{version}"
            )
            continue
        key = (normalize_name(name), version)
        if key in packages:
            continue
        license_raw = (entry.get("LicenseText") or "").strip()
        notice_raw = (entry.get("NoticeText") or "").strip()
        spdx_raw = (entry.get("License") or "UNKNOWN").strip() or "UNKNOWN"
        spdx = spdx_raw.splitlines()[0].strip() if "\n" in spdx_raw else spdx_raw
        if len(spdx) > 120:
            spdx = spdx[:117] + "..."
        # C6 — apply known SPDX overrides
        spdx = SPDX_OVERRIDES.get(
            f"{normalize_name(name)}@{version}", SPDX_OVERRIDES.get(normalize_name(name), spdx)
        )
        packages[key] = {
            "name": name,
            "version": version,
            "license": spdx,
            "license_text": "" if license_raw == "UNKNOWN" else license_raw,
            "notice_text": "" if notice_raw == "UNKNOWN" else notice_raw,
            "notice_text_missing": notice_raw == "UNKNOWN",
            "author": (entry.get("Author") or "").strip(),
            "url": (entry.get("URL") or "").strip(),
            "project_urls": entry.get("ProjectURLs") or [],
        }


def collect_packages() -> tuple[dict[tuple[str, str], dict], list[str]]:
    """Scan every service venv and requirements lockfile with pip-licenses.

    Returns a deduplicated dict keyed by (normalized_name, version), plus the
    services and lockfiles that could not be scanned.
    """
    packages: dict[tuple[str, str], dict] = {}
    skipped: list[str] = []

    # Each service's own project name (e.g. "webhook", "epicstaff-graph" for
    # crew, "realtime") — read dynamically from each pyproject.toml rather
    # than hardcoded, so it stays correct if a service's project name ever
    # changes.
    first_party_root_names = {
        root_name
        for svc_rel in SERVICES
        if (root_name := project_name(REPO_ROOT / svc_rel)) is not None
    }

    for svc_rel in SERVICES:
        log(f"scanning {svc_rel}")
        entries = scan_service_venv(REPO_ROOT / svc_rel)
        if entries is None:
            skipped.append(svc_rel)
            continue
        add_entries(packages, entries, first_party_root_names)

    for lock in REQUIREMENTS_LOCKS:
        lock_rel = Path(lock).as_posix()
        log(f"scanning {lock_rel}")
        entries = scan_requirements_lock(lock_rel)
        if entries is None:
            skipped.append(lock_rel)
            continue
        add_entries(packages, entries, first_party_root_names)

    return packages, skipped


def is_weak_copyleft(license_expression: str) -> bool:
    return bool(WEAK_COPYLEFT_PATTERN.search(license_expression))


def pypi_sdist(name: str, version: str) -> dict | None:
    """Return PyPI's file record ("url", "size", ...) of the sdist of this exact release, or None for a wheel-only release.

    Raises:
        UpstreamLookupError: PyPI could not be reached, or has no such release.
    """
    release_url = PYPI_RELEASE_URL.format(name=name, version=version)
    try:
        with urllib.request.urlopen(release_url, timeout=LOOKUP_TIMEOUT_SECONDS) as response:
            release = json.load(response)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise UpstreamLookupError(f"PyPI lookup {release_url} failed: {exc}") from exc
    return next(
        (file for file in release.get("urls", []) if file.get("packagetype") == "sdist"),
        None,
    )


def url_resolves(url: str) -> bool:
    """Return whether a HEAD request to the URL succeeds; False when the URL is a 404.

    Raises:
        UpstreamLookupError: The host could not be reached, or answered with any
            HTTP error status other than 404.
    """
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=LOOKUP_TIMEOUT_SECONDS):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            return False
        raise UpstreamLookupError(f"lookup {url} failed: {exc}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpstreamLookupError(f"lookup {url} failed: {exc}") from exc


def download_text(url: str) -> str | None:
    """GET a licence-sized text file; None when the URL is a 404 or the file is too large to be one.

    Raises:
        UpstreamLookupError: The host could not be reached, or answered with any
            HTTP error status other than 404.
    """
    try:
        with urllib.request.urlopen(url, timeout=LOOKUP_TIMEOUT_SECONDS) as response:
            data = response.read(MAX_LICENSE_FILE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            return None
        raise UpstreamLookupError(f"download {url} failed: {exc}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpstreamLookupError(f"download {url} failed: {exc}") from exc
    if len(data) > MAX_LICENSE_FILE_BYTES:
        log(f"  {url}: larger than {MAX_LICENSE_FILE_BYTES} bytes, not a licence text")
        return None
    return decode_text(data)


def download_sdist(url: str, declared_size: int | None, destination: Path) -> bool:
    """Download an sdist to `destination`; False when it is a 404 or larger than MAX_SDIST_BYTES.

    The size PyPI declares is checked first, and the download stops once it
    passes the cap whatever the server claims.

    Raises:
        UpstreamLookupError: The host could not be reached, or answered with any
            HTTP error status other than 404.
    """
    if declared_size and declared_size > MAX_SDIST_BYTES:
        log(f"  {url}: {declared_size} bytes is over the {MAX_SDIST_BYTES}-byte sdist cap, skipped")
        return False
    written = 0
    try:
        with (
            urllib.request.urlopen(url, timeout=LOOKUP_TIMEOUT_SECONDS) as response,
            destination.open("wb") as archive,
        ):
            while chunk := response.read(DOWNLOAD_CHUNK_BYTES):
                written += len(chunk)
                if written > MAX_SDIST_BYTES:
                    log(f"  {url}: over the {MAX_SDIST_BYTES}-byte sdist cap, skipped")
                    return False
                archive.write(chunk)
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            return False
        raise UpstreamLookupError(f"download {url} failed: {exc}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise UpstreamLookupError(f"download {url} failed: {exc}") from exc
    return True


def decode_text(data: bytes) -> str:
    return data.decode("utf-8", errors="backslashreplace").replace("\r\n", "\n").strip()


def sdist_candidate_paths(
    file_sizes: dict[str, int], kinds: list[UpstreamFileKind]
) -> dict[UpstreamFileKind, list[str]]:
    """Pick the archive paths of each kind's files from an sdist's file list.

    Only files directly in the project directory (the shallowest one holding
    pyproject.toml, setup.py or PKG-INFO), the archive's top directory or the
    archive root count, in that order; the first directory with a match wins,
    so a vendored dependency's LICENSE deeper in the tree is never taken.
    """
    paths = {path.removeprefix("./"): path for path in file_sizes}
    top_directories = {relative.split("/", 1)[0] for relative in paths if "/" in relative}
    top_directory = next(iter(top_directories)) if len(top_directories) == 1 else ""
    project_files = sorted(
        (
            relative
            for relative in paths
            if relative.rsplit("/", 1)[-1] in ("pyproject.toml", "setup.py", "PKG-INFO")
        ),
        key=lambda relative: relative.count("/"),
    )
    directories = [project_files[0].rpartition("/")[0]] if project_files else []
    directories += [top_directory, ""]
    selected: dict[UpstreamFileKind, list[str]] = {}
    for kind in kinds:
        for directory in dict.fromkeys(directories):
            matches = sorted(
                original
                for relative, original in paths.items()
                if relative.rpartition("/")[0] == directory
                and kind.sdist_file_pattern.match(relative.rpartition("/")[2])
                and file_sizes[original] <= MAX_LICENSE_FILE_BYTES
            )
            if matches:
                selected[kind] = matches
                break
    return selected


def read_sdist_files(
    archive: Path, kinds: list[UpstreamFileKind]
) -> dict[UpstreamFileKind, list[tuple[str, str]]]:
    """Read each kind's files from an sdist archive (.tar.gz or .zip) as (path, text) pairs.

    Members are read in memory and never extracted, so a hostile archive
    cannot write outside the temporary directory, and nothing in it is run.
    """
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as zip_archive:
            file_sizes = {
                info.filename: info.file_size
                for info in zip_archive.infolist()
                if not info.is_dir()
            }
            selected = sdist_candidate_paths(file_sizes, kinds)
            return {
                kind: [(path, decode_text(zip_archive.read(path))) for path in paths]
                for kind, paths in selected.items()
            }
    with tarfile.open(archive, "r:*") as tar_archive:
        members = {member.name: member for member in tar_archive.getmembers() if member.isfile()}
        selected = sdist_candidate_paths(
            {name: member.size for name, member in members.items()}, kinds
        )
        texts: dict[UpstreamFileKind, list[tuple[str, str]]] = {}
        for kind, paths in selected.items():
            texts[kind] = []
            for path in paths:
                member_file = tar_archive.extractfile(members[path])
                if member_file is not None:
                    texts[kind].append((path, decode_text(member_file.read())))
        return texts


def join_file_texts(files: list[tuple[str, str]]) -> str:
    """One file's text as is; several under a `── <path> ──` header each."""
    if len(files) == 1:
        return files[0][1]
    return "\n\n".join(f"── {path} ──\n\n{text}" for path, text in files)


# Words of a licence expression that name no particular licence.
GENERIC_LICENSE_WORDS: frozenset[str] = frozenset(
    {
        "AND",
        "OR",
        "WITH",
        "ONLY",
        "LATER",
        "CLAUSE",
        "LICENSE",
        "LICENCE",
        "COPYING",
        "TXT",
        "MD",
        "RST",
    }
)


def preferred_license_files(
    files: list[tuple[str, str]], declared_license: str
) -> list[tuple[str, str]]:
    """Of several licence files, keep those whose name names the declared licence; all when none does.

    "LICENSE-APACHE" and "LICENSE-MIT" for an "MIT" package keep only the MIT
    one; "LICENSE.APACHE" and "LICENSE.BSD" for "Apache-2.0 OR BSD-2-Clause" keep both.
    """
    if len(files) <= 1:
        return files
    declared_words = set(re.findall(r"[A-Z]+", declared_license.upper())) - GENERIC_LICENSE_WORDS
    matching = [
        (path, text)
        for path, text in files
        if declared_words
        & (set(re.findall(r"[A-Z]+", path.rpartition("/")[2].upper())) - GENERIC_LICENSE_WORDS)
    ]
    return matching or files


def upstream_text(
    kind: UpstreamFileKind, files: list[tuple[str, str]], declared_license: str, origin: str
) -> UpstreamText:
    if kind is LICENSE_FILES:
        files = preferred_license_files(files, declared_license)
    return UpstreamText(text=join_file_texts(files), origin=origin)


def sdist_texts(
    package: dict, kinds: list[UpstreamFileKind]
) -> dict[UpstreamFileKind, UpstreamText]:
    """Each kind's text from the sdist PyPI publishes for this exact release; empty for a wheel-only one.

    Raises:
        UpstreamLookupError: PyPI could not be reached.
    """
    sdist = pypi_sdist(package["name"], package["version"])
    if sdist is None:
        return {}
    url = sdist["url"]
    with tempfile.TemporaryDirectory(prefix="python-notices-sdist-") as temporary_directory:
        archive = Path(temporary_directory) / "sdist"
        if not download_sdist(url, sdist.get("size"), archive):
            return {}
        try:
            files = read_sdist_files(archive, kinds)
        except (tarfile.TarError, zipfile.BadZipFile, EOFError, OSError) as exc:
            log(f"  {url}: unreadable sdist, skipped: {exc}")
            return {}
    origin = f"the {package['version']} source distribution on PyPI ({url})"
    return {
        kind: upstream_text(kind, kind_files, package["license"], origin)
        for kind, kind_files in files.items()
        if kind_files
    }


def repository_root(repository: str) -> str:
    """The repository URL without a trailing slash or ".git"; a GitHub URL also loses any /tree/<ref>/<path>."""
    match = GITHUB_REPOSITORY_PATTERN.match(repository)
    if match:
        return f"https://github.com/{match['owner']}/{match['repository'].removesuffix('.git')}"
    return repository.rstrip("/").removesuffix(".git")


def repository_tags(repository: str) -> list[str]:
    """List the repository's tags with `git ls-remote`; only https URLs are ever handed to git.

    Raises:
        UpstreamLookupError: git could not list the tags.
    """
    if not repository.startswith("https://"):
        return []
    result = run(
        ["git", "ls-remote", "--tags", "--refs", repository],
        check=False,
        # Never prompt for credentials, and refuse any transport but https.
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "https"},
    )
    if result.returncode != 0:
        raise UpstreamLookupError(
            f"git ls-remote {repository} failed: {result.stderr.strip()[:300]}"
        )
    return [
        line.split("\t", 1)[1].removeprefix("refs/tags/")
        for line in result.stdout.splitlines()
        if "\t" in line
    ]


# Tag prefixes that name no package: a lone tag "v1.2.3", "python-v1.2.3" or
# "release/1.2.3" is the release of whatever the repository ships.
GENERIC_TAG_PREFIXES = frozenset({"", "v", "python", "py", "release", "releases", "version"})


def normalized_name(text: str) -> str:
    """Lowercase the text and keep only letters and digits, so "Foo_Bar-" and "foo-bar" compare equal."""
    return re.sub(r"[^a-z0-9]", "", text.lower())


def prefix_names_package(prefix: str, name: str) -> bool:
    """Whether a tag prefix names this package rather than a monorepo sibling.

    It does when it is the package name ("langchain-text-splitters=="), or a
    directory path whose last part ends the package name ("libs/community/"
    for langchain-community).
    """
    if normalized_name(prefix) == normalized_name(name):
        return True
    directory = prefix.rstrip("/=@_-").rsplit("/", 1)
    if len(directory) < 2:
        return False
    name_words = re.split(r"[^a-z0-9]+", name.lower())
    directory_words = re.split(r"[^a-z0-9]+", directory[1].lower())
    return bool(directory[1]) and name_words[-len(directory_words) :] == directory_words


def matching_release_tag(tags: list[str], name: str, version: str) -> str | None:
    """The tag naming this release in a list of tags, or None when there is none or the choice is ambiguous.

    A tag matches when it ends in "<version>" or "v<version>" after a "/", "=",
    "@", "_" or "-" separator ("langchain-text-splitters==1.1.2",
    "python-v0.6.3", "libs/community/v0.4.2"). A single match is taken when
    its prefix is generic ("v", "python-", "release/") or names the package
    (see prefix_names_package); any other prefix ("js-v0.6.3") is a monorepo
    sibling's release. Of several matches, the one whose prefix is the package name.
    """
    pattern = re.compile(rf"^(?P<prefix>(?:.*[/=@_-])?)v?{re.escape(version)}$")
    candidates = {tag: match["prefix"] for tag in tags if (match := pattern.match(tag))}
    if len(candidates) == 1:
        tag, prefix = next(iter(candidates.items()))
        if normalized_name(prefix) in GENERIC_TAG_PREFIXES or prefix_names_package(prefix, name):
            return tag
        return None
    wanted = normalized_name(name)
    named = [tag for tag, prefix in candidates.items() if normalized_name(prefix) == wanted]
    return named[0] if len(named) == 1 else None


def repository_release_tag(repository: str, name: str, version: str) -> str | None:
    """Return the tag of this release in the repository, or None when no tag matches.

    Projects tag releases either as the bare version or with a "v" prefix; the
    first one that resolves wins. Otherwise, for a repository that exists, the
    tag list decides (see matching_release_tag): monorepos qualify their tags.

    Raises:
        UpstreamLookupError: The repository could not be reached.
    """
    for tag in (version, f"v{version}"):
        if url_resolves(f"{repository}/tree/{tag}"):
            return tag
    if not url_resolves(repository):
        return None
    return matching_release_tag(repository_tags(repository), name, version)


def repository_release_url(repository: str, name: str, version: str) -> str | None:
    """Return the repository's tree at the tag of this release, or None when no tag matches."""
    repository = repository_root(repository)
    tag = repository_release_tag(repository, name, version)
    return f"{repository}/tree/{tag}" if tag else None


def source_repository_urls(project_urls: list[tuple[str, str]]) -> list[str]:
    """The Project-URLs whose label names a code repository, in METADATA order."""
    return [
        url
        for label, url in project_urls
        if re.sub(r"[^a-z0-9]", "", label.lower()) in SOURCE_PROJECT_URL_LABELS
    ]


def github_repository_urls(package: dict) -> list[str]:
    """The GitHub URLs naming the package's code repository, one per repository.

    Source/Code/Repository Project-URLs come first, then a homepage that is a
    GitHub repository (loguru names its repository only as "Homepage").
    """
    homepages = [
        url
        for label, url in package["project_urls"]
        if re.sub(r"[^a-z0-9]", "", label.lower()) in HOMEPAGE_PROJECT_URL_LABELS
    ]
    urls_by_repository: dict[str, str] = {}
    for url in [*source_repository_urls(package["project_urls"]), *homepages, package["url"]]:
        if url and GITHUB_REPOSITORY_PATTERN.match(url):
            urls_by_repository.setdefault(repository_root(url), url)
    return list(urls_by_repository.values())


def repository_texts(
    package: dict, kinds: list[UpstreamFileKind]
) -> dict[UpstreamFileKind, UpstreamText]:
    """Each kind's text from the GitHub repository the METADATA names, at the tag of this release.

    The /tree/<ref>/<path> directory a Project-URL points at is asked first,
    then the repository root. Repositories outside GitHub are not read: there
    is no host-independent way to fetch one file at a tag.

    Raises:
        UpstreamLookupError: A repository could not be reached.
    """
    found: dict[UpstreamFileKind, UpstreamText] = {}
    for url in github_repository_urls(package):
        remaining = [kind for kind in kinds if kind not in found]
        if not remaining:
            break
        match = GITHUB_REPOSITORY_PATTERN.match(url)
        root = repository_root(url)
        tag = repository_release_tag(root, package["name"], package["version"])
        if tag is None:
            continue
        owner, repository = root.removeprefix("https://github.com/").split("/")
        subdirectory = (match["subdirectory"] or "").strip("/")
        directories = [subdirectory, ""] if subdirectory else [""]
        origin = f"{root} at tag `{tag}`"
        for kind in remaining:
            for directory in directories:
                files = []
                for file_name in kind.repository_file_names:
                    path = f"{directory}/{file_name}" if directory else file_name
                    text = download_text(
                        GITHUB_RAW_FILE_URL.format(
                            owner=owner,
                            repository=repository,
                            tag=urllib.parse.quote(tag, safe=""),
                            path=urllib.parse.quote(path),
                        )
                    )
                    if text:
                        files.append((path, text))
                if files:
                    found[kind] = upstream_text(kind, files, package["license"], origin)
                    break
    return found


def source_url(name: str, version: str, project_urls: list[tuple[str, str]]) -> str | None:
    """Return where the source code of this exact release is published.

    The sdist on PyPI comes first. A wheel-only release falls back to the code
    repository its METADATA names, at the tag of that release. None when there
    is neither.

    Raises:
        UpstreamLookupError: PyPI or a repository could not be reached, naming the package.
    """
    try:
        sdist = pypi_sdist(name, version)
        if sdist:
            return sdist["url"]
        for url in source_repository_urls(project_urls):
            release_url = repository_release_url(url, name, version)
            if release_url:
                return release_url
    except UpstreamLookupError as exc:
        raise UpstreamLookupError(f"{name}@{version}: {exc}") from exc
    return None


def attach_source_links(packages: dict[tuple[str, str], dict]) -> None:
    """Set "source" on every LGPL or MPL package.

    Raises:
        SourceLinkError: A package has no source location, naming every such package.
        UpstreamLookupError: PyPI or a repository could not be reached.
    """
    missing = []
    for package in packages.values():
        if not is_weak_copyleft(package["license"]):
            continue
        url = source_url(package["name"], package["version"], package["project_urls"])
        if url is None:
            missing.append(f"{package['name']}@{package['version']} ({package['license']})")
        else:
            package["source"] = url
    if missing:
        raise SourceLinkError(
            "no source location for "
            + ", ".join(missing)
            + ": neither an sdist on PyPI nor a Source/Code/Repository Project-URL with a tag for that version"
        )


def missing_file_kinds(package: dict) -> list[UpstreamFileKind]:
    """The files the wheel did not ship: its licence text, and the NOTICE of an Apache package."""
    kinds = []
    if not package["license_text"]:
        kinds.append(LICENSE_FILES)
    if "apache" in package["license"].lower() and not package["notice_text"]:
        kinds.append(NOTICE_FILES)
    return kinds


def upstream_texts(
    package: dict, kinds: list[UpstreamFileKind]
) -> dict[UpstreamFileKind, UpstreamText]:
    """Each kind's text from the sdist of this release, else from its code repository at the release tag.

    Raises:
        UpstreamLookupError: PyPI or a repository could not be reached, naming the package.
    """
    try:
        found = sdist_texts(package, kinds)
        remaining = [kind for kind in kinds if kind not in found]
        if remaining:
            found |= repository_texts(package, remaining)
    except UpstreamLookupError as exc:
        raise UpstreamLookupError(f"{package['name']}@{package['version']}: {exc}") from exc
    return found


def attach_upstream_texts(packages: dict[tuple[str, str], dict]) -> None:
    """Fill in the licence text, and an Apache package's NOTICE, that the wheel did not ship.

    Sets "license_text_origin" / "notice_text_origin" to where the text came
    from. A missing NOTICE is best effort; a missing licence text is not.

    Raises:
        LicenseTextError: A package has no licence text anywhere, naming every such package.
        UpstreamLookupError: PyPI or a repository could not be reached.
    """
    missing = []
    for package in packages.values():
        kinds = missing_file_kinds(package)
        if not kinds:
            continue
        log(
            f"  {package['name']}@{package['version']}: looking upstream for {', '.join(kind.label for kind in kinds)}"
        )
        found = upstream_texts(package, kinds)
        if LICENSE_FILES in found:
            package["license_text"] = found[LICENSE_FILES].text
            package["license_text_origin"] = found[LICENSE_FILES].origin
        elif LICENSE_FILES in kinds:
            missing.append(f"{package['name']}@{package['version']} ({package['license']})")
        if NOTICE_FILES in found:
            package["notice_text"] = found[NOTICE_FILES].text
            package["notice_text_origin"] = found[NOTICE_FILES].origin
    if missing:
        raise LicenseTextError(
            "no licence text for "
            + ", ".join(missing)
            + ": neither the wheel, the sdist on PyPI, nor a GitHub Source/Code/Repository"
            " Project-URL at the tag of that version ships a LICENSE, LICENCE or COPYING file"
        )


# A line that states a copyright holder: "Copyright (c) ...", "Copyright © ...",
# "Copyright 2020 ...", "Copyright Google LLC", "(c) 2020 ...", "© 2020 ...". Prose
# that merely mentions copyright ("copyright notice that is included in ...",
# "Copyright: 2004-2025 The ASF" in a bundled-code section) does not match.
COPYRIGHT_STATEMENT = re.compile(
    r"""^(?:
        (?:Copyright|COPYRIGHT)\s*(?:\([cC]\)|©)
      | (?:Copyright|COPYRIGHT)\s+(?:\d{4}|(?!(?i:notices?|owners?|holders?|and|licen[cs]es?|statements?)\b)[A-Z])
      | (?:©|\([cC]\))\s*\d{4}
    )""",
    re.VERBOSE,
)
# A licence template's unfilled holder line: "Copyright [yyyy] [name of copyright owner]",
# "Copyright (c) <year> <copyright holders>", "Copyright CURRENT_YEAR_HERE YOUR_NAME_HERE".
COPYRIGHT_PLACEHOLDER = re.compile(r"\[yyyy\]|\{yyyy\}|<year>|\[year\]|_HERE\b", re.IGNORECASE)


def derive_copyright(pkg: dict) -> str:
    """Return the first copyright statement of the licence text, else one built from the author field."""
    text = pkg.get("license_text", "")
    for line in text.splitlines():
        stripped = line.strip()
        if COPYRIGHT_STATEMENT.match(stripped) and not COPYRIGHT_PLACEHOLDER.search(stripped):
            return " ".join(stripped.split())
    author = pkg.get("author") or ""
    if author and author.lower() not in ("unknown", "none"):
        return f"Copyright (c) {author}"
    return ""


def backend_intro() -> str:
    """Describe what the backend region covers, naming the scanned services and lockfiles."""
    services = ", ".join(f"`{service}`" for service in SERVICES)
    intro = f"This section lists third-party Python packages bundled into EpicStaff backend microservices ({services})"
    if REQUIREMENTS_LOCKS:
        locks = ", ".join(f"`{Path(lock).as_posix()}`" for lock in REQUIREMENTS_LOCKS)
        intro += f", and the wheels the sandbox image ships from the lockfiles {locks}"
    return (
        intro + ". Dev / test dependencies are excluded. "
        "Packages present in several services or lockfiles are deduplicated by `name + version`. "
        "Every LGPL or MPL package names where its source code is published. "
        "A licence or NOTICE text that the wheel does not ship is taken from the release's "
        "source distribution or repository tag, and the entry says so."
    )


def file_text_block(summary: str, text: str, origin: str | None) -> list[str]:
    """A collapsed <pre> block of a file's text, followed by `origin`, where it came from, if given."""
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    lines = [
        f"<details><summary>{summary}</summary>",
        "",
        "<pre>",
        safe,
        "</pre>",
        "",
        "</details>",
        "",
    ]
    if origin:
        lines += [f"> {summary} taken from {origin}.", ""]
    return lines


def data_files_markdown() -> str:
    """Render DATA_FILES as the last section of the backend region.

    Depends on this script and DATA_FILE_LICENSES_DIR only, so --check can compare it.
    """
    lines = [
        DATA_FILES_HEADING,
        "",
        (
            "Third-party files that our Dockerfiles download into the named image. A data file inside "
            "a package, such as the tiktoken encodings that litellm ships, belongs to that package's "
            "entry."
        ),
        "",
    ]
    for data_file in DATA_FILES:
        lines += [
            f"### {data_file.name}",
            "",
            f"- **License:** {data_file.license}",
            f"- **Source:** {data_file.source}",
            f"- **Pinned to:** {', '.join(data_file.pins)}",
            f"- **Docker images:** {', '.join(f'`{image}`' for image in data_file.images)}",
            "",
        ]
        for license_text in data_file.license_texts:
            text = (DATA_FILE_LICENSES_DIR / license_text.file_name).read_text(encoding="utf-8")
            lines += file_text_block(license_text.title, text.strip("\n"), license_text.origin)
    return "\n".join(lines).rstrip() + "\n"


def build_markdown(packages: dict[tuple[str, str], dict], provenance: dict[str, str]) -> str:
    sorted_pkgs = sorted(packages.values(), key=lambda p: (p["name"].lower(), p["version"]))

    dist: dict[str, int] = defaultdict(int)
    for pkg in sorted_pkgs:
        dist[pkg["license"] or "UNKNOWN"] += 1

    lines: list[str] = []
    lines.append("<!-- AUTO-GENERATED — do not edit by hand -->")
    lines.append(f"<!-- generated: {provenance['date']} UTC -->")
    lines.append(f"<!-- commit: {provenance['sha']} -->")
    lines.append(f"<!-- lock-hashes: {provenance['lock_hashes']} -->")
    lines.append("")
    lines.append("## Backend (Python)")
    lines.append("")
    lines.append(backend_intro())
    lines.append("")

    lines.append("### Python license summary")
    lines.append("")
    lines.append("| License | Packages |")
    lines.append("|---|---|")
    for lic, cnt in sorted(dist.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {lic} | {cnt} |")
    lines.append(f"| **Total** | **{len(sorted_pkgs)}** |")
    lines.append("")

    lines.append("### Python package index")
    lines.append("")
    lines.append("| Package | Version | License | Copyright |")
    lines.append("|---|---|---|---|")
    for pkg in sorted_pkgs:
        cp = derive_copyright(pkg).replace("|", "\\|")
        lic = (pkg["license"] or "UNKNOWN").replace("|", "\\|")
        lines.append(f"| `{pkg['name']}` | {pkg['version']} | {lic} | {cp} |")
    lines.append("")

    lines.append("---")
    lines.append("<!-- LICENSE TEXTS -->")
    lines.append("")
    lines.append("### Python package notices")
    lines.append("")
    lines.append(
        "Per-package license texts, verbatim. When a wheel ships no licence file, the text "
        "comes from the source distribution of that release on PyPI or from its code repository "
        "at the tag of that release, and the entry says which. Apache-2.0 packages get their "
        "NOTICE file the same way when the wheel has none."
    )
    lines.append("")

    for pkg in sorted_pkgs:
        lines.append(f"#### {pkg['name']}@{pkg['version']}")
        lines.append("")
        lines.append(f"- **License:** {pkg['license'] or 'UNKNOWN'}")
        if pkg.get("author"):
            lines.append(f"- **Author:** {pkg['author']}")
        if pkg.get("url"):
            lines.append(f"- **URL:** {pkg['url']}")
        if pkg.get("source"):
            lines.append(f"- **Source:** {pkg['source']}")
        lines.append("")
        license_text = pkg.get("license_text", "")
        if license_text:
            lines += file_text_block("License text", license_text, pkg.get("license_text_origin"))
        notice_text = pkg.get("notice_text", "")
        if notice_text:
            lines += file_text_block("NOTICE", notice_text, pkg.get("notice_text_origin"))
        elif pkg.get("notice_text_missing", False):
            lines.append("> No NOTICE file shipped by upstream.")
            lines.append("")

    lines.append(data_files_markdown())
    return "\n".join(lines).rstrip() + "\n"


class NoticesSpliceError(Exception):
    """Raised when THIRD-PARTY-NOTICES.md (or its fallback skeleton) is
    missing, or when the backend BEGIN/END markers are missing, duplicated,
    or out of order — the file must be restored from
    scripts/notices-skeleton.md before this script can run."""


def load_notices_document() -> str:
    """Read THIRD-PARTY-NOTICES.md. Falls back to scripts/notices-skeleton.md
    if the notices file doesn't exist yet (e.g. first run in a fresh
    checkout). Raises NoticesSpliceError if neither exists."""
    if NOTICES_FILE.exists():
        return NOTICES_FILE.read_text(encoding="utf-8")
    if NOTICES_SKELETON_FILE.exists():
        log(f"{NOTICES_FILE} not found — starting from {NOTICES_SKELETON_FILE}")
        return NOTICES_SKELETON_FILE.read_text(encoding="utf-8")
    raise NoticesSpliceError(
        f"neither {NOTICES_FILE} nor {NOTICES_SKELETON_FILE} exists — "
        "cannot generate the backend notices region"
    )


def splice_backend_region(document: str, body: str) -> str:
    """Replace the region between the backend BEGIN/END markers in
    `document` with `body`, leaving every byte outside the markers
    untouched. Raises NoticesSpliceError if the markers are missing,
    duplicated, or out of order."""
    begin_count = document.count(BACKEND_BEGIN_MARKER)
    end_count = document.count(BACKEND_END_MARKER)
    if begin_count != 1 or end_count != 1:
        raise NoticesSpliceError(
            f"expected exactly one '{BACKEND_BEGIN_MARKER}' and one "
            f"'{BACKEND_END_MARKER}' marker, found {begin_count} and "
            f"{end_count} — restore both marker pairs from "
            f"{NOTICES_SKELETON_FILE}"
        )
    begin_index = document.index(BACKEND_BEGIN_MARKER)
    end_index = document.index(BACKEND_END_MARKER)
    if end_index < begin_index:
        raise NoticesSpliceError(
            f"'{BACKEND_END_MARKER}' appears before '{BACKEND_BEGIN_MARKER}' "
            f"— restore both marker pairs from {NOTICES_SKELETON_FILE}"
        )
    head = document[: begin_index + len(BACKEND_BEGIN_MARKER)]
    tail = document[end_index:]
    spliced = head + "\n" + body.strip() + "\n" + tail
    return spliced.rstrip("\n") + "\n"


def current_lock_hashes() -> str:
    """Stamp every input whose change must regenerate the notices.

    Services as `<name>:<uv.lock hash>`, requirements lockfiles as
    `<path relative to src>:<hash>`, so --check fails when either changes.
    """
    service_hashes = [f"{Path(svc).name}:{lock_hash(REPO_ROOT / svc)}" for svc in SERVICES]
    requirements_hashes = [
        f"{Path(lock).relative_to('src').as_posix()}:{file_hash(REPO_ROOT / lock)}"
        for lock in REQUIREMENTS_LOCKS
    ]
    return ", ".join(service_hashes + requirements_hashes)


def recorded_data_files_section(document: str) -> str:
    """The data files section of the notices document, "" when it has none."""
    backend_region = document.partition(BACKEND_BEGIN_MARKER)[2].partition(BACKEND_END_MARKER)[0]
    _, heading, entries = backend_region.partition(f"\n{DATA_FILES_HEADING}\n")
    return (heading + entries).strip()


def check() -> int:
    """CI guard: compare the lock hashes stamped in the backend header with the current
    uv.lock and requirements lockfiles, and the data files section with DATA_FILES.
    Needs no venvs and no network."""
    stamp = "<!-- lock-hashes: "
    document = NOTICES_FILE.read_text(encoding="utf-8")
    stamped = next(
        (
            line[len(stamp) : -len(" -->")]
            for line in document.splitlines()
            if line.startswith(stamp) and line.endswith(" -->")
        ),
        None,
    )
    actual = current_lock_hashes()
    problems = []
    if stamped != actual:
        problems.append(f"  header records  {stamped}\n  lockfiles       {actual}\n\n")
    if recorded_data_files_section(document) != data_files_markdown().strip():
        problems.append("  the model and data files section does not match DATA_FILES\n\n")
    if not problems:
        log(f"backend notices in sync: {actual}")
        return 0
    log(
        "THIRD-PARTY-NOTICES.md backend region is stale.\n\n"
        + "".join(problems)
        + "Regenerate and commit the result:\n\n"
        "  python scripts/generate-python-notices.py\n"
    )
    return 1


def main() -> int:
    if sys.argv[1:] == ["--check"]:
        return check()
    sha = get_git_sha()
    date = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    lock_hashes_str = current_lock_hashes()
    provenance = {"sha": sha, "date": date, "lock_hashes": lock_hashes_str}
    log(f"provenance: commit={sha[:12]}, date={date}")

    packages, skipped = collect_packages()
    # Every entry in SERVICES has a pyproject.toml and every REQUIREMENTS_LOCKS
    # file is tracked, so a skipped one failed to sync, install or scan: notices
    # without its packages would under-report what ships.
    if skipped:
        log(f"error: could not scan {', '.join(skipped)} -- THIRD-PARTY-NOTICES.md was not changed")
        return 1
    try:
        attach_source_links(packages)
        attach_upstream_texts(packages)
    except (SourceLinkError, LicenseTextError, UpstreamLookupError) as exc:
        log(f"error: {exc} -- THIRD-PARTY-NOTICES.md was not changed")
        return 1
    body = build_markdown(packages, provenance)

    try:
        document = load_notices_document()
        spliced = splice_backend_region(document, body)
    except NoticesSpliceError as exc:
        log(f"error: {exc}")
        return 1

    NOTICES_FILE.write_text(spliced, encoding="utf-8", newline="\n")
    log(f"discovered {len(packages)} unique backend packages")
    log(f"wrote backend region of {NOTICES_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
