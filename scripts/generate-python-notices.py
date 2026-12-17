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

Every LGPL or MPL package gets a Source line: the sdist of that exact release
from the PyPI JSON API or, for a wheel-only release, the code repository its
metadata names at the tag of that release ("<version>" or "v<version>").
Generation stops when neither exists, so it needs network access; --check
does not.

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
lockfile hashes and does not catch it. On Windows, use WSL or a Linux
container against a separate copy of the repository: this script syncs every
src/*/.venv and would replace the Windows venvs of the working tree.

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
import tempfile
import tomllib
import urllib.error
import urllib.request
from collections import defaultdict
from collections.abc import Iterator
from http import HTTPStatus
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
NOTICES_FILE = REPO_ROOT / "THIRD-PARTY-NOTICES.md"
NOTICES_SKELETON_FILE = SCRIPTS_DIR / "notices-skeleton.md"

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
    {"source", "code", "repository", "sourcecode"}
)

PYPI_RELEASE_URL = "https://pypi.org/pypi/{name}/{version}/json"
LOOKUP_TIMEOUT_SECONDS = 30


class SourceLinkError(Exception):
    """Raised when an LGPL or MPL package has no source location the notices can link."""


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


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    log("$ " + " ".join(str(c) for c in cmd))
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        check=check,
        capture_output=True,
        text=True,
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
        if len(sections) == 1:
            joined = sections[0][1]
        else:
            joined = "\n\n".join(
                f"── {license_path} ──\n\n{text}" for license_path, text in sections
            )
        texts[distribution_key(metadata)] = joined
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
            "license_text_missing": license_raw == "UNKNOWN",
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


def pypi_sdist_url(name: str, version: str) -> str | None:
    """Return the URL of the sdist PyPI publishes for this exact release, or None for a wheel-only release.

    Raises:
        SourceLinkError: PyPI could not be reached, or has no such release.
    """
    release_url = PYPI_RELEASE_URL.format(name=name, version=version)
    try:
        with urllib.request.urlopen(release_url, timeout=LOOKUP_TIMEOUT_SECONDS) as response:
            release = json.load(response)
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise SourceLinkError(f"{name}@{version}: PyPI lookup {release_url} failed: {exc}") from exc
    return next(
        (file["url"] for file in release.get("urls", []) if file.get("packagetype") == "sdist"),
        None,
    )


def url_resolves(url: str) -> bool:
    """Return whether a HEAD request to the URL succeeds; False when the URL is a 404.

    Raises:
        SourceLinkError: The host could not be reached, or answered with any
            HTTP error status other than 404.
    """
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=LOOKUP_TIMEOUT_SECONDS):
            return True
    except urllib.error.HTTPError as exc:
        if exc.code == HTTPStatus.NOT_FOUND:
            return False
        raise SourceLinkError(f"lookup {url} failed: {exc}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SourceLinkError(f"lookup {url} failed: {exc}") from exc


def repository_release_url(repository: str, version: str) -> str | None:
    """Return the repository's tree at the tag of this release, or None when no tag matches.

    Projects tag releases either as the bare version or with a "v" prefix; the
    first one that resolves wins.
    """
    repository = repository.rstrip("/").removesuffix(".git")
    for tag in (version, f"v{version}"):
        candidate = f"{repository}/tree/{tag}"
        if url_resolves(candidate):
            return candidate
    return None


def source_url(name: str, version: str, project_urls: list[tuple[str, str]]) -> str | None:
    """Return where the source code of this exact release is published.

    The sdist on PyPI comes first. A wheel-only release falls back to the code
    repository its METADATA names, at the tag of that release. None when there
    is neither.
    """
    sdist = pypi_sdist_url(name, version)
    if sdist:
        return sdist
    for label, url in project_urls:
        if re.sub(r"[^a-z0-9]", "", label.lower()) in SOURCE_PROJECT_URL_LABELS:
            try:
                release_url = repository_release_url(url, version)
            except SourceLinkError as exc:
                raise SourceLinkError(f"{name}@{version}: {exc}") from exc
            if release_url:
                return release_url
    return None


def attach_source_links(packages: dict[tuple[str, str], dict]) -> None:
    """Set "source" on every LGPL or MPL package.

    Raises:
        SourceLinkError: A package has no source location, naming every such package.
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


def derive_copyright(pkg: dict) -> str:
    text = pkg.get("license_text", "")
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.lower().startswith("copyright"):
            return stripped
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
        "Every LGPL or MPL package names where its source code is published."
    )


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
        "Per-package license texts. When the upstream package ships a LICENSE / NOTICE file, "
        "its verbatim text is included below; otherwise the SPDX identifier above is the binding "
        "record."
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
        notice_text = pkg.get("notice_text", "")
        license_text_missing = pkg.get("license_text_missing", False)
        notice_text_missing = pkg.get("notice_text_missing", False)
        if not license_text and not notice_text:
            if license_text_missing:
                lines.append("> No LICENSE file shipped by upstream wheel.")
            else:
                lines.append("> :warning: License text not found — verify manually")
            if notice_text_missing:
                lines.append("> No NOTICE file shipped by upstream.")
            lines.append("")
            continue
        if license_text:
            safe = license_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            lines.append("<details><summary>License text</summary>")
            lines.append("")
            lines.append("<pre>")
            lines.append(safe)
            lines.append("</pre>")
            lines.append("")
            lines.append("</details>")
            lines.append("")
        elif license_text_missing:
            lines.append("> No LICENSE file shipped by upstream wheel.")
            lines.append("")
        if notice_text:
            safe = notice_text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            lines.append("<details><summary>NOTICE</summary>")
            lines.append("")
            lines.append("<pre>")
            lines.append(safe)
            lines.append("</pre>")
            lines.append("")
            lines.append("</details>")
            lines.append("")
        elif notice_text_missing:
            lines.append("> No NOTICE file shipped by upstream.")
            lines.append("")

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


def check() -> int:
    """CI guard: compare the lock hashes stamped in the backend header with
    the current uv.lock and requirements lockfiles. Needs no venvs and no network."""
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
    if stamped == actual:
        log(f"backend notices in sync: {actual}")
        return 0
    log(
        "THIRD-PARTY-NOTICES.md backend region is stale.\n\n"
        f"  header records  {stamped}\n"
        f"  lockfiles       {actual}\n\n"
        "Regenerate and commit the result:\n\n"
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
    except SourceLinkError as exc:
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
