"""What the terminal UI finds in a plugin folder by itself, so it asks only for the rest.

- the built single-page app for `--spa-dir`: the folder the person chose for this plugin folder
  (remembered), else `spa/dist`, the folder the sample's build writes;
- the app's `package-lock.json` for `--spa-lock`: the one chosen (remembered), else where `pack`
  looks by itself (`spa/package-lock.json`, then beside the built app);
- whether `pack` downloads the backend's wheels: a backend that does not ship `backend/wheels/`;
- the SDK wheel for `--local-wheel`, when `backend/requirements.lock` does not pin
  `epicstaff-plugin` yet: the one chosen (remembered), else the newest `epicstaff_plugin-*.whl`
  in a `dist/` folder of the plugin, of the folder holding it, or of the current folder;
- a name for the package that is free, beside the plugin folder (never inside it, where the next
  `pack` would read it).

Nothing here changes a file.
"""

import json
from dataclasses import dataclass
from pathlib import Path

from packaging.utils import InvalidWheelFilename, parse_wheel_filename
from packaging.version import Version

from epicstaff_plugin.problems import PackageProblemsError
from epicstaff_plugin.requirements_lock import SDK_DISTRIBUTION, parse_requirements_lock

MANIFEST = "manifest.json"
SPA_BUILD = Path("spa") / "dist"
SPA_ENTRY = "index.html"
SPA_LOCK = "package-lock.json"
LOCK_SEARCH_LEVELS = 4
"""How many folders above the built app a lock is looked for, to suggest one."""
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


@dataclass(frozen=True)
class InUse:
    """A path a command is given, and whether the person chose it (remembered) or it was
    found."""

    path: Path
    remembered: bool

    @property
    def origin(self) -> str:
        return "remembered" if self.remembered else "found"


def _expanded(path: str) -> Path:
    return Path(path.strip()).expanduser()


def app_problem(path: str) -> str | None:
    """Why `path` is not a built app, or None when it is: a folder holding `index.html`."""
    folder = _expanded(path)
    if not folder.is_dir():
        return f"{folder} is not a folder"
    if not (folder / SPA_ENTRY).is_file():
        return f"{folder} holds no {SPA_ENTRY}: choose the folder the app's build writes"
    return None


def lock_problem(path: str) -> str | None:
    """Why `path` is not an app's lock, or None when it is: a `package-lock.json` file."""
    file = _expanded(path)
    if file.name != SPA_LOCK:
        return f"{file.name} is not a {SPA_LOCK}"
    if not file.is_file():
        return f"{file} is not a file"
    return None


def wheel_problem(path: str) -> str | None:
    """Why `path` is not an SDK wheel, or None when it is: an `epicstaff_plugin-*.whl`."""
    file = _expanded(path)
    if not file.is_file():
        return f"{file} is not a file"
    if _sdk_version(file) is None:
        return f"{file.name} is not an {SDK_DISTRIBUTION.replace('-', '_')} wheel"
    return None


def app_in_use(folder: PluginFolder, remembered: str | None) -> InUse | None:
    """The built app to pack: the one chosen when it still is one, else `spa/dist`."""
    if not folder.has_spa:
        return None
    if remembered and app_problem(remembered) is None:
        return InUse(_expanded(remembered), True)
    build = spa_build(folder)
    return InUse(build, False) if build is not None else None


def lock_in_use(folder: PluginFolder, app: Path | None, remembered: str | None) -> InUse | None:
    """The app's lock: the one chosen when it still is one, else the first that `pack` finds
    by itself (`spa/package-lock.json`, then beside the built app)."""
    if not folder.has_spa:
        return None
    if remembered and lock_problem(remembered) is None:
        return InUse(_expanded(remembered), True)
    candidates = [folder.path / "spa" / SPA_LOCK]
    if app is not None:
        candidates.append(app.parent / SPA_LOCK)
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink():
            return InUse(candidate, False)
    return None


def lock_near(app: Path) -> Path | None:
    """A lock to suggest for an app built outside the plugin folder: the nearest
    `package-lock.json` above it (`frontend/` for `frontend/dist/<name>/browser`)."""
    for parent in list(app.parents)[:LOCK_SEARCH_LEVELS]:
        if (parent / SPA_LOCK).is_file():
            return parent / SPA_LOCK
    return None


def wheel_in_use(folder: PluginFolder, current: Path, remembered: str | None) -> InUse | None:
    """The SDK wheel to add, when the backend needs it: the one chosen when it still is one,
    else the newest found in a `dist/` folder."""
    if not needs_sdk_wheel(folder):
        return None
    if remembered and wheel_problem(remembered) is None:
        return InUse(_expanded(remembered), True)
    wheel = sdk_wheel(folder, current)
    return InUse(wheel, False) if wheel is not None else None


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


def _sdk_version(wheel: Path) -> Version | None:
    try:
        name, version, _build, _tags = parse_wheel_filename(wheel.name)
    except InvalidWheelFilename:
        return None
    return version if name == SDK_DISTRIBUTION else None
