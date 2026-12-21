#!/usr/bin/env python3
"""Build the release bundle: everything a release needs to run without a clone of the source.

The archive `epicstaff-<tag>.tar.gz` mirrors the repository layout under `epicstaff-<tag>/`, so
`scripts/envtool.py` and the compose file run from it unchanged. It holds the given (stripped,
digest-pinned) compose file, every file that compose file bind-mounts, the files envtool needs,
INSTALL.md with the guides next to it, and `images.txt`, every image the compose file pulls (for
copying them to a registry of the operator's own). Only git-tracked files are packed, so nothing
local (certificates, a generated `.env`) can leak into a release.

Usage: build_release_bundle.py <repo_root> <compose_file> <tag> <output_dir>
"""

from __future__ import annotations

import io
import posixpath
import re
import subprocess
import sys
import tarfile
from pathlib import Path, PurePosixPath

from ruamel.yaml import YAML

ENVTOOL_KIT = (
    "scripts/envtool.py",
    "src/env.yaml",
    "src/.env.example",
    "src/shared/__init__.py",
    "src/shared/humanize.py",
    "src/shared/envtools.py",
)
INSTALL_DOC = ".github/release-bundle/INSTALL.md"
# Every tracked file here ships at the top of the bundle: INSTALL.md and the guides it links to.
BUNDLE_DOCS_DIRECTORY = ".github/release-bundle"
IMAGE_LIST = "images.txt"
# The target of a Markdown link to a file: not a URL, not an anchor on the same page.
RELATIVE_LINK_RE = re.compile(r"\]\((?![a-z][a-z0-9+.-]*:|#)([^)\s#]+)(?:#[^)\s]*)?\)")
# The variables every image of the compose file starts with, so an operator can pull each one
# from a registry of their own (INSTALL-NO-INTERNET.md); src/env.yaml holds their defaults.
IMAGE_REGISTRY_VARIABLES = ("IMAGE_REGISTRY", "THIRD_PARTY_IMAGE_REGISTRY")
# Compose resolves bind sources against the compose file's directory, which is src/ in the repo.
COMPOSE_DIRECTORY = "src"


class BundleError(Exception):
    pass


def bind_source(volume) -> str | None:
    """The host path of a bind mount, or None for a named volume or any other volume type."""
    if isinstance(volume, str):
        source = volume.split(":", 1)[0]
        return source if source.startswith((".", "/", "~", "$")) else None
    if isinstance(volume, dict) and volume.get("type") == "bind":
        return str(volume.get("source", ""))
    return None


def collect_bind_sources(compose: dict) -> list[str]:
    """Every bind-mount source of every service, relative to the compose file's directory."""
    sources = set()
    for service_name, service in (compose.get("services") or {}).items():
        for volume in (service or {}).get("volumes") or []:
            source = bind_source(volume)
            if source is None:
                continue
            if "$" in source:
                raise BundleError(
                    f"{service_name}: bind source {source!r} uses a variable; the bundle cannot ship it"
                )
            if source.startswith(("/", "~")):
                raise BundleError(
                    f"{service_name}: bind source {source!r} is a host path outside the repository; the bundle cannot ship it"
                )
            parts = []
            for part in PurePosixPath(source).parts:
                if part == "..":
                    if not parts:
                        raise BundleError(
                            f"{service_name}: bind source {source!r} is outside {COMPOSE_DIRECTORY}/"
                        )
                    parts.pop()
                elif part != ".":
                    parts.append(part)
            if not parts:
                raise BundleError(
                    f"{service_name}: bind source {source!r} is the compose directory itself"
                )
            sources.add("/".join(parts))
    return sorted(sources)


def with_release_tag(path: str, tag: str) -> str:
    """The image path with the release tag in front of its digest when it is pinned by digest
    alone (the EpicStaff images), so a copy in an operator's registry can be tagged."""
    name, separator, digest = path.partition("@")
    if not separator or ":" in name.rpartition("/")[2]:
        return path
    return f"{name}:{tag}@{digest}"


def image_list(compose: dict, tag: str) -> str:
    """One line per image: its registry variable, its path under that registry (see
    with_release_tag) and the services that run it, comma-separated.

    Raises BundleError for an image without a registry variable in front: an operator could not
    pull it from a registry of their own. Digests are not checked here: pin_image_digests.py
    pins the EpicStaff images and check_image_pins.py the others.
    """
    services_by_image: dict[tuple[str, str], list[str]] = {}
    for service_name, service in sorted((compose.get("services") or {}).items()):
        image = (service or {}).get("image")
        if image is None:
            continue
        for variable in IMAGE_REGISTRY_VARIABLES:
            prefix = f"${{{variable}:?}}/"
            if isinstance(image, str) and image.startswith(prefix):
                path = image.removeprefix(prefix)
                break
        else:
            expected = " or ".join(f"${{{variable}:?}}/" for variable in IMAGE_REGISTRY_VARIABLES)
            raise BundleError(
                f"{service_name}: image {image!r} does not start with {expected}, so it cannot be"
                " pulled from an operator's own registry"
            )
        services_by_image.setdefault((variable, with_release_tag(path, tag)), []).append(
            service_name
        )
    return "".join(
        f"{variable} {path} {','.join(services)}\n"
        for (variable, path), services in sorted(services_by_image.items())
    )


def check_bundle_doc_links(repo_root: Path, bundle_docs: list[str]) -> None:
    """Raise BundleError when a shipped guide links to a file the bundle does not ship.

    The guides ship only when git-tracked, so a guide that was never added would otherwise leave
    a dead link in INSTALL.md and no error anywhere.
    """
    shipped = {PurePosixPath(path) for path in bundle_docs}
    for path in bundle_docs:
        if not path.endswith(".md"):
            continue
        text = (repo_root / path).read_text(encoding="utf-8")
        for target in RELATIVE_LINK_RE.findall(text):
            linked = PurePosixPath(posixpath.normpath(f"{PurePosixPath(path).parent}/{target}"))
            if linked not in shipped:
                raise BundleError(
                    f"{path} links to {target}, which is not a git-tracked file in"
                    f" {BUNDLE_DOCS_DIRECTORY}/ and would be missing from the bundle"
                )


def normalize_member(member: tarfile.TarInfo) -> tarfile.TarInfo:
    """Root ownership and fixed modes: a root `tar -x` keeps archive owners, so the CI runner's
    uid must not end up owning the files nginx and postgres run as root."""
    member.uid = member.gid = 0
    member.uname = member.gname = "root"
    member.mode = 0o755 if member.mode & 0o100 else 0o644
    return member


def tracked_files(repo_root: Path, path: str) -> list[str]:
    output = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-z", "--", path],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return [name for name in output.split("\0") if name]


def build_bundle(repo_root: Path, compose_file: Path, tag: str, output_dir: Path) -> Path:
    if not tag or "/" in tag or "\\" in tag or tag in (".", ".."):
        raise BundleError(f"invalid tag {tag!r}")
    compose = YAML(typ="safe").load(compose_file.read_text(encoding="utf-8"))
    images = image_list(compose, tag).encode("utf-8")

    repository_paths = list(ENVTOOL_KIT)
    for source in collect_bind_sources(compose):
        files = tracked_files(repo_root, f"{COMPOSE_DIRECTORY}/{source}")
        if not files:
            raise BundleError(
                f"{COMPOSE_DIRECTORY}/{source} is bind-mounted but has no git-tracked file"
            )
        repository_paths.extend(files)
    for path in (*ENVTOOL_KIT, INSTALL_DOC):
        if not tracked_files(repo_root, path):
            raise BundleError(f"{path} is not git-tracked")

    bundle_docs = tracked_files(repo_root, BUNDLE_DOCS_DIRECTORY)
    check_bundle_doc_links(repo_root, bundle_docs)

    top = f"epicstaff-{tag}"
    compose_path = f"{COMPOSE_DIRECTORY}/docker-compose.yaml"
    archive_path = output_dir / f"{top}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as archive:
        for path in bundle_docs:
            name = PurePosixPath(path).relative_to(BUNDLE_DOCS_DIRECTORY)
            archive.add(repo_root / path, arcname=f"{top}/{name}", filter=normalize_member)
        image_list_member = normalize_member(tarfile.TarInfo(f"{top}/{IMAGE_LIST}"))
        image_list_member.size = len(images)
        image_list_member.mtime = int(compose_file.stat().st_mtime)
        archive.addfile(image_list_member, io.BytesIO(images))
        archive.add(compose_file, arcname=f"{top}/{compose_path}", filter=normalize_member)
        for path in sorted(set(repository_paths) - {compose_path}):
            archive.add(
                repo_root / path, arcname=f"{top}/{path}", recursive=False, filter=normalize_member
            )
    return archive_path


def main() -> int:
    if len(sys.argv) != 5:
        print(
            "usage: build_release_bundle.py <repo_root> <compose_file> <tag> <output_dir>",
            file=sys.stderr,
        )
        return 2
    repo_root, compose_file, tag, output_dir = sys.argv[1:]
    try:
        archive_path = build_bundle(Path(repo_root), Path(compose_file), tag, Path(output_dir))
    except BundleError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print(f"wrote {archive_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
