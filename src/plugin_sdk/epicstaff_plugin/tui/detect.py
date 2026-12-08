"""What the terminal UI finds in a plugin folder by itself, so it asks only for the rest.

- the built single-page app for `--spa-dir`: `spa/dist`, the folder the sample's build writes;
- whether `pack` downloads the backend's wheels: a backend that does not ship `backend/wheels/`;
- the SDK wheel for `--local-wheel`, when `backend/requirements.lock` does not pin
  `epicstaff-plugin` yet: the newest `epicstaff_plugin-*.whl` in a `dist/` folder of the plugin,
  of the folder holding it, or of the current folder;
- a name for the package that is free, beside the plugin folder (never inside it, where the next
  `pack` would read it).

Nothing here changes a file.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import Version

from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.requirements_lock import SDK_DISTRIBUTION, parse_requirements_lock

MANIFEST = "manifest.json"
SPA_BUILD = Path("spa") / "dist"
SPA_ENTRY = "index.html"
BACKEND_LOCK = Path("backend") / "requirements.lock"
BACKEND_WHEELS = Path("backend") / "wheels"
WHEEL_FOLDER = "dist"
PACKAGE_SUFFIX = ".esplugin"


@dataclass(frozen=True)
class PluginFolder:
    """A plugin source folder and what its manifest says."""

    path: Path
    plugin_id: str
    version: str
    has_spa: bool
    has_backend: bool


def plugin_folder(path: Path) -> PluginFolder | None:
    """The plugin source at `path`; None when it holds no readable manifest."""
    try:
        manifest = json.loads((path / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(manifest, dict):
        return None
    plugin_id, version = manifest.get("id"), manifest.get("version")
    if not isinstance(plugin_id, str) or not isinstance(version, str):
        return None
    return PluginFolder(
        path=path.resolve(),
        plugin_id=plugin_id,
        version=version,
        has_spa=manifest.get("spa") is not None,
        has_backend=manifest.get("backend") is not None,
    )


def spa_build(folder: PluginFolder) -> Path | None:
    """The built app to pack with the plugin: `spa/dist` when it holds `index.html`."""
    if not folder.has_spa:
        return None
    build = folder.path / SPA_BUILD
    return build if (build / SPA_ENTRY).is_file() else None


def downloads_wheels(folder: PluginFolder) -> bool:
    """Whether `pack` downloads the backend's wheels: a backend without `backend/wheels/`."""
    return folder.has_backend and not (folder.path / BACKEND_WHEELS).is_dir()


def needs_sdk_wheel(folder: PluginFolder) -> bool:
    """Whether the package needs the SDK wheel added: a backend whose lock does not pin it."""
    if not folder.has_backend:
        return False
    try:
        lock = parse_requirements_lock((folder.path / BACKEND_LOCK).read_bytes())
    except (OSError, PackageProblemsError):
        # `validate` reports a missing or broken lock; the wheel is offered either way.
        return True
    return not lock.pins(SDK_DISTRIBUTION)


def sdk_wheel(folder: PluginFolder, current: Path) -> Path | None:
    """The newest SDK wheel in `dist/` of the plugin, its parent or `current`; None if none."""
    found: list[tuple[Version, Path]] = []
    for directory in dict.fromkeys(
        (folder.path / WHEEL_FOLDER, folder.path.parent / WHEEL_FOLDER, current / WHEEL_FOLDER)
    ):
        for wheel in sorted(directory.glob("*.whl")) if directory.is_dir() else ():
            version = _sdk_version(wheel)
            if version is not None:
                found.append((version, wheel.resolve()))
    return max(found)[1] if found else None


def package_path(folder: PluginFolder) -> Path:
    """`<id>-<version>.esplugin` beside the plugin folder, numbered when that name is taken:
    `pack` never replaces a file."""
    stem = f"{folder.plugin_id}-{folder.version}"
    candidate = folder.path.parent / f"{stem}{PACKAGE_SUFFIX}"
    number = 2
    while candidate.exists():
        candidate = folder.path.parent / f"{stem}-{number}{PACKAGE_SUFFIX}"
        number += 1
    return candidate


def detected_values(folder: PluginFolder, current: Path) -> dict[str, Any]:
    """What the publish flow starts from for `folder`, by the names its steps read."""
    wheel = sdk_wheel(folder, current) if needs_sdk_wheel(folder) else None
    return {
        "folder": str(folder.path),
        "plugin": folder.plugin_id,
        "has_spa": folder.has_spa,
        # keygen makes no folder: the prefix is in the home folder, outside any source.
        "key_prefix": str(Path.home() / f"{folder.plugin_id}-signing"),
        "spa_dir": _text(spa_build(folder)),
        "download_wheels": downloads_wheels(folder),
        "local_wheel": _text(wheel),
        "needs_local_wheel": needs_sdk_wheel(folder),
        "package": str(package_path(folder)),
    }


def _sdk_version(wheel: Path) -> Version | None:
    try:
        name, version, _build, _tags = parse_wheel_filename(wheel.name)
    except InvalidWheelFilename:
        return None
    return version if name == SDK_DISTRIBUTION else None


def _text(path: Path | None) -> str | None:
    return str(path) if path is not None else None
