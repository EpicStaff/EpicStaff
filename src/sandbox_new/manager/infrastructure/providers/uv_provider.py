import asyncio
import hashlib
import html
import os
import re
import signal
import tempfile
from collections import defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager, suppress
from pathlib import Path

from loguru import logger
from packaging.utils import canonicalize_name, parse_wheel_filename

from manager.application.ports import AbstractUVProvider
from manager.application.ports.errors import (
    DependencyConflictError,
    EnvironmentBuildError,
    PackageNotFoundError,
    PackageVersionNotFoundError,
)
from manager.domain.errors import BaseError
from manager.domain.types import LibraryString
from manager.infrastructure.providers import build_isolation
from manager.infrastructure.providers.build_isolation import BuildWorkspace

__all__ = ["UVProvider"]

PIN_PATTERN = re.compile(
    r"^(?P<name>[A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==(?P<version>[^\s;]+)"
)

PACKAGE_NAME_RE = r"[A-Za-z0-9][A-Za-z0-9._-]*"
EXTRAS_RE = r"(?:\[[^\]]*\])?"
SPECIFICATION_RE = r"(?P<specification>[<>=!~]\S*)"

PARSED_COMMANDS = frozenset({("pip", "compile"), ("pip", "sync")})

# What `uv build` reports a failure through: one `error:` line naming the package,
# then a chain of `cause:` lines. Those only say that the build backend failed, so the
# line that says why is taken from the backend's own traceback, which uv passes through.
BUILD_CAUSE_PATTERN = re.compile(r"^\s*cause:\s*(?P<cause>.+)$", re.MULTILINE)
BUILD_EXCEPTION_PATTERN = re.compile(
    r"^[A-Za-z_][\w.]*(?:Error|Exception|Exit):\s.+$", re.MULTILINE
)
# A build backend is arbitrary code and writes stderr of any length; the message
# ends up on the wheel row and in every answer about it.
MAX_BUILD_FAILURE_LENGTH = 2000

RESOLUTION_FAILURE = "No solution found when resolving dependencies"

PACKAGE_NOT_FOUND_PATTERN = re.compile(
    rf"\b(?P<name>{PACKAGE_NAME_RE}) was not found in the package registry"
)
MISSING_VERSION_PATTERN = re.compile(
    rf"\bthere is no version of (?P<name>{PACKAGE_NAME_RE}){EXTRAS_RE}{SPECIFICATION_RE}"
)
UNSATISFIED_RANGE_PATTERN = re.compile(
    rf"\bis available and you require (?P<name>{PACKAGE_NAME_RE}){EXTRAS_RE}{SPECIFICATION_RE}"
)
CONFLICT_PATTERN = re.compile(rf"\b(?P<name>{PACKAGE_NAME_RE}){EXTRAS_RE}\S* depends on ")


def _read_pins(lock_file: Path) -> dict[str, str]:
    """Return the version each pin of a compiled requirements file names, keyed by
    canonical name; a file that is not there pins nothing."""
    if not lock_file.is_file():
        return {}
    pins: dict[str, str] = {}
    for line in lock_file.read_text().splitlines():
        match = PIN_PATTERN.match(line.strip())
        if match is not None:
            pins[canonicalize_name(match["name"])] = match["version"]
    return pins


def _write_wheelhouse_index(wheelhouse: Path, index_root: Path) -> None:
    """Lay the wheels of `wheelhouse` out as a PEP 503 package index under `index_root`.

    A wheel's file name is uploaded by a user and only has to parse, so it is
    percent-encoded into the link target and escaped in the link text.

    Raises:
        InvalidWheelFilename: A wheel's name does not parse. Leaving that wheel out would
            let its name be looked up in the public index instead.
    """
    links_by_project: dict[str, list[str]] = defaultdict(list)
    for wheel in sorted(wheelhouse.glob("*.whl")):
        name, *_ = parse_wheel_filename(wheel.name)
        with wheel.open("rb") as wheel_file:
            digest = hashlib.file_digest(wheel_file, "sha256").hexdigest()
        href = html.escape(f"{wheel.resolve().as_uri()}#sha256={digest}", quote=True)
        text = html.escape(wheel.name, quote=True)
        links_by_project[name].append(f'<a href="{href}">{text}</a>')
    for name, links in links_by_project.items():
        project_dir = index_root / name
        project_dir.mkdir()
        page = "\n".join(links)
        (project_dir / "index.html").write_text(
            f"<!DOCTYPE html><html><body>\n{page}\n</body></html>\n", encoding="utf-8"
        )


@asynccontextmanager
async def _package_sources(
    wheelhouse: Path | None, offline: bool = False
) -> AsyncIterator[tuple[str, ...]]:
    """Yield the uv options that say where packages come from, for as long as they hold.

    A wheelhouse is offered as an index of its own, not as `--find-links`: uv merges
    `--find-links` with the public index, so a public package of the same name and a
    higher version (or a better-fitting platform wheel) would replace the organization's
    wheel. With `first-index`, a name found in the first index is never looked up in
    the next, which prevents dependency confusion. The index is temporary and lives
    until the caller's block ends, so it must cover every uv command that reads the lock.
    """
    if offline:
        local_wheels = () if wheelhouse is None else ("--find-links", str(wheelhouse))
        yield ("--offline", "--no-index", *local_wheels)
    elif wheelhouse is None:
        yield ()
    else:
        with tempfile.TemporaryDirectory() as directory:
            index_root = Path(directory)
            await asyncio.to_thread(_write_wheelhouse_index, wheelhouse, index_root)
            yield ("--index", index_root.as_uri(), "--index-strategy", "first-index")


def _normalize(stderr: str) -> str:
    """Flatten uv's report onto one line.

    uv spreads its explanation over several lines (0.11 wraps it to the terminal
    width, mid-sentence; 0.13 continues a cause on an indented line), so the
    sentences below cannot be matched line by line. Collapsing whitespace also
    reduces the markers each uv version decorates the report with (0.11 draws a box,
    0.12 and later write `error:`/`cause:`) to tokens the patterns step over.
    """
    return " ".join(stderr.split())


def _parse_stderr(args: Sequence[str], stderr: str) -> BaseError:
    """Turn the stderr of a failed uv command into a domain error.

    Only dependency resolution (`uv pip compile` and `uv pip sync`) and `uv build`
    report failures a user can act on; every other command and every unrecognised
    cause falls back to the generic build error.

    A build failure is passed on rather than recognised: its cause belongs to the
    source's own build backend, so there is no fixed set of causes to match against.
    """
    if tuple(args[:1]) == ("build",):
        parts = [match.group(0).strip() for match in BUILD_EXCEPTION_PATTERN.finditer(stderr)][-1:]
        parts += [cause.strip() for cause in BUILD_CAUSE_PATTERN.findall(stderr)]
        if not parts:
            return EnvironmentBuildError("Could not build a wheel from this source.")
        detail = "; ".join(parts)[:MAX_BUILD_FAILURE_LENGTH]
        return EnvironmentBuildError(f"Could not build a wheel from this source: {detail}")

    if tuple(args[:2]) not in PARSED_COMMANDS:
        return EnvironmentBuildError()

    cause = _normalize(stderr)
    if RESOLUTION_FAILURE not in cause:
        return EnvironmentBuildError()

    not_found = PACKAGE_NOT_FOUND_PATTERN.search(cause)
    if not_found is not None:
        return PackageNotFoundError(package=canonicalize_name(not_found["name"]))

    for pattern in (MISSING_VERSION_PATTERN, UNSATISFIED_RANGE_PATTERN):
        no_version = pattern.search(cause)
        if no_version is not None:
            return PackageVersionNotFoundError(
                package=canonicalize_name(no_version["name"]),
                specification=no_version["specification"].rstrip(",."),
            )

    conflict = CONFLICT_PATTERN.search(cause)
    if conflict is not None:
        return DependencyConflictError(package=canonicalize_name(conflict["name"]))

    return EnvironmentBuildError()


class UVProvider(AbstractUVProvider):
    PYTHON_VERSION = "3.12"

    @staticmethod
    async def run(
        *args: str,
        input=None,
        env=None,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        cwd=None,
        user=None,
        group=None,
        extra_groups=None,
        launcher: Sequence[str] = (),
    ):
        """Run uv with `args`; under `launcher`, a command that execs what follows it.

        Cancelling the call kills uv and every process it started: asyncio would
        otherwise leave uv running after the awaiting task is gone (a stopped venv build
        would keep downloading), and killing uv alone would leave the build backend of
        an sdist it was building running on, reparented to init.
        """
        process = await asyncio.create_subprocess_exec(
            *launcher,
            "uv",
            *args,
            stdin=stdin,
            stdout=stdout,
            stderr=stderr,
            env=env,
            cwd=cwd,
            user=user,
            group=group,
            extra_groups=extra_groups,
            # A process group of its own, so a cancel reaches uv's children too. A child
            # that leaves the group on purpose (setsid) escapes it.
            start_new_session=True,
        )
        if input is not None:
            input = input.encode()
        try:
            _, error = await process.communicate(input)
        except asyncio.CancelledError:
            with suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
            await process.wait()
            raise
        if process.returncode != 0:
            if stderr == asyncio.subprocess.PIPE:
                error = error.decode()
            logger.error("uv {} failed:\n{}", " ".join(args), error)
            raise _parse_stderr(args, error or "")

    @classmethod
    async def init_venv(cls, venv_path: Path):
        if venv_path.exists():
            raise ValueError("Venv was inited yet.")
        await cls.run(
            "venv",
            "--no-config",
            "--no-progress",
            "--python",
            cls.PYTHON_VERSION,
            str(venv_path),
        )

    @classmethod
    async def apply(
        cls,
        venv_path: Path,
        *libs: LibraryString,
        wheelhouse: Path | None = None,
        offline: bool = False,
    ):
        if not venv_path.exists():
            raise ValueError(f"Venv is not initialized yet. Path: {venv_path}")
        python_binary = cls.get_python_binary(venv_path)
        lock_file = cls.get_lock_file(venv_path)
        # On both commands below, not only the compile: the lock pins a version that
        # only the wheelhouse holds, so the sync reading that lock needs it as well.
        async with _package_sources(wheelhouse, offline) as package_sources:
            await cls.run(
                "pip",
                "compile",
                "--no-config",
                "--no-progress",
                "--generate-hashes",
                "--no-header",
                "--no-annotate",
                *package_sources,
                "--python",
                str(python_binary),
                "--output-file",
                str(lock_file),
                "-",
                input="\n".join(libs),
            )
            await cls.run(
                "pip",
                "sync",
                "--no-config",
                "--no-progress",
                *package_sources,
                "--python",
                str(python_binary),
                str(lock_file),
            )

    @classmethod
    async def resolve(
        cls,
        venv_path: Path,
        *libs: LibraryString,
        wheelhouse: Path | None = None,
    ) -> dict[str, str]:
        if not venv_path.exists():
            raise ValueError(f"Venv is not initialized yet. Path: {venv_path}")
        # Written beside, never over, the venv's own lock: that one says what is installed.
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "resolution.txt"
            async with _package_sources(wheelhouse) as package_sources:
                await cls.run(
                    "pip",
                    "compile",
                    "--no-config",
                    "--no-progress",
                    "--no-header",
                    "--no-annotate",
                    *package_sources,
                    "--python",
                    str(cls.get_python_binary(venv_path)),
                    "--output-file",
                    str(output),
                    "-",
                    input="\n".join(libs),
                )
            return _read_pins(output)

    @classmethod
    def read_resolved_versions(cls, venv_path: Path) -> dict[str, str]:
        return _read_pins(cls.get_lock_file(venv_path))

    @classmethod
    async def install_local(cls, venv_path: Path, *packages: str, wheelhouse: Path):
        if not packages:
            return
        python_binary = cls.get_python_binary(venv_path)
        # Our packages never change their version, so without a forced reinstall a
        # venv that already has one would keep the copy from an older image.
        reinstall = [option for package in packages for option in ("--reinstall-package", package)]
        await cls.run(
            "pip",
            "install",
            "--no-config",
            "--no-progress",
            "--offline",
            "--no-index",
            "--no-build",
            "--find-links",
            str(wheelhouse),
            "--python",
            str(python_binary),
            *reinstall,
            *packages,
        )

    @classmethod
    async def build_wheel(cls, source_dir: Path, output_dir: Path) -> Path:
        """Build `source_dir` in the build sandbox (see build_isolation) into `output_dir`.

        Raises:
            EnvironmentBuildError: The source could not be built or produced no single
                wheel, or the manager runs as root and the build sandbox could not be
                set up (no Landlock, no firewall), so no source is built at all.
        """
        if build_isolation.runs_as_root() and not build_isolation.is_isolated():
            raise EnvironmentBuildError(
                "Source builds are unavailable: the build sandbox could not be set up."
            )
        async with build_isolation.one_build_at_a_time:
            return await cls._build_in_workspace(source_dir, output_dir)

    @classmethod
    async def _build_in_workspace(cls, source_dir: Path, output_dir: Path) -> Path:
        workspace = await asyncio.to_thread(build_isolation.prepare_workspace, source_dir)
        try:
            await cls.run(
                "build",
                "--wheel",
                "--no-config",
                "--no-progress",
                "--out-dir",
                str(workspace.output),
                str(workspace.source),
                env=cls._build_env(workspace),
                cwd=workspace.source,
                launcher=build_isolation.launcher(workspace),
                **build_isolation.spawn_kwargs(),
            )
            # The build backend decides what it writes; a source declaring several
            # distributions would leave this ambiguous, so only an unambiguous result is
            # taken.
            return await build_isolation.collect_wheel(workspace, output_dir)
        finally:
            await build_isolation.discard_workspace(workspace)

    @staticmethod
    def _build_env(workspace: BuildWorkspace) -> dict[str, str]:
        """The environment a wheel build runs in: what uv needs, and nothing else.

        A source distribution's build backend is arbitrary code that inherits this
        mapping, so the manager's own environment is not passed on. Absent above all
        are the object-store credentials, which would otherwise hand a crafted source
        the key to every bucket, and PYTHONPATH, which would put this service's code
        on the backend's import path.

        This scrub alone does not keep the secrets from a build: running as root, the
        backend could still read them from /proc/1/environ. That is what running it as
        the build user is for (build_isolation).

        The uv cache, HOME and TMPDIR are the build's own, inside its workspace. The
        image's shared cache (UV_CACHE_DIR) is what every venv install reads, so a
        build writing to it could plant packages in any organization's venv.
        """
        env = {
            # uv is resolved through it, and so is whatever toolchain a build shells out to.
            "PATH": os.environ.get("PATH", os.defpath),
            "LANG": "C.UTF-8",
            "PYTHONUTF8": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
            "UV_CACHE_DIR": str(workspace.cache),
            "HOME": str(workspace.home),
            "TMPDIR": str(workspace.tmp),
        }
        # Carried over so a wheel build uses the interpreter policy the image pins for
        # venv builds, rather than downloading its own Python.
        value = os.environ.get("UV_PYTHON_DOWNLOADS")
        if value is not None:
            env["UV_PYTHON_DOWNLOADS"] = value
        return env
