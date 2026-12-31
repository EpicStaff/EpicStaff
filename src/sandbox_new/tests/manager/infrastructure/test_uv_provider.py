"""Parsing of the lock file `uv pip compile --generate-hashes` writes and of uv's stderr,
and the sandbox a source-archive build runs in.

Most of ``UVProvider`` shells out to uv and is covered only through its parsing. The
exception is ``build_wheel``: it runs a custom library's build backend, which is
arbitrary code, so who it runs as and what it can see are pinned here with uv faked.

The stderr samples are copied verbatim from the uv the image pins (0.13.8), run with
stderr on a pipe as the manager runs it, because that is the shape the parser meets in
production. One sample from an older uv (0.11) is kept as well: it draws a box and wraps
mid-sentence, and a developer running the service outside the image may still see that.
"""

import asyncio
import contextlib
import ctypes
import importlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import common
import pytest
from common import capabilities

from manager.application.ports.errors import (
    DependencyConflictError,
    EnvironmentBuildError,
    PackageNotFoundError,
    PackageVersionNotFoundError,
)
from manager import settings
from manager.bootstrap.source_build_sandbox import isolate_source_builds
from manager.infrastructure.providers import UVProvider
from manager.infrastructure.providers.uv_provider import (
    MAX_BUILD_FAILURE_LENGTH,
    _parse_stderr,
)

# Captured before any fixture fakes it.
REAL_DROP_FOR_GOOD = capabilities.drop_for_good

# Modelled on uv's output, plus one name uv itself never emits: it normalizes names, so
# `zope.interface` would reach the lock as `zope-interface`. The non-normalized spelling
# is kept as a defensive case -- the parser normalizes names rather than trusting them.
LOCK_FILE = """\
litestar==2.9.1 \\
    --hash=sha256:1111111111111111111111111111111111111111111111111111111111111111 \\
    --hash=sha256:2222222222222222222222222222222222222222222222222222222222222222
Pillow==11.0.0 \\
    --hash=sha256:3333333333333333333333333333333333333333333333333333333333333333
zope.interface==7.1 ; python_version >= "3.9" \\
    --hash=sha256:4444444444444444444444444444444444444444444444444444444444444444
uvicorn[standard]==0.30.0
"""


def write_lock(venv_path, content: str):
    venv_path.mkdir(parents=True, exist_ok=True)
    lock_file = UVProvider.get_lock_file(venv_path)
    lock_file.write_text(content)
    return lock_file


def test_every_pin_resolves_to_its_version(tmp_path):
    write_lock(tmp_path / "venv-1", LOCK_FILE)

    assert UVProvider.read_resolved_versions(tmp_path / "venv-1") == {
        "litestar": "2.9.1",
        "pillow": "11.0.0",
        "zope-interface": "7.1",
        "uvicorn": "0.30.0",
    }


def test_an_environment_marker_stays_out_of_the_version(tmp_path):
    write_lock(tmp_path / "venv-1", 'httpx==0.27.0 ; python_version >= "3.9"\n')

    assert UVProvider.read_resolved_versions(tmp_path / "venv-1") == {"httpx": "0.27.0"}


def test_hash_continuation_lines_are_not_mistaken_for_pins(tmp_path):
    write_lock(
        tmp_path / "venv-1",
        "httpx==0.27.0 \\\n"
        "    --hash=sha256:5555555555555555555555555555555555555555555555555555555555555555\n",
    )

    assert UVProvider.read_resolved_versions(tmp_path / "venv-1") == {"httpx": "0.27.0"}


def test_a_venv_without_a_lock_file_resolves_nothing(tmp_path):
    (tmp_path / "venv-1").mkdir()

    assert UVProvider.read_resolved_versions(tmp_path / "venv-1") == {}


def test_a_local_version_segment_survives_parsing(tmp_path):
    write_lock(tmp_path / "venv-1", "torch==2.1.0+cu118\n")

    assert UVProvider.read_resolved_versions(tmp_path / "venv-1") == {"torch": "2.1.0+cu118"}


COMPILE_ARGS = (
    "pip",
    "compile",
    "--no-config",
    "--no-progress",
    "--generate-hashes",
    "--no-header",
    "--no-annotate",
    "--python",
    "/venv/bin/python",
    "--output-file",
    "/venv/requirements.lock",
    "-",
)
VENV_ARGS = ("venv", "--no-config", "--no-progress", "--python", "3.12", "/venv")

PACKAGE_NOT_FOUND_STDERR = (
    "error: No solution found when resolving dependencies\n"
    "  cause: Because pydanticsdf was not found in the package registry and you require "
    "pydanticsdf, we can conclude that your requirements are unsatisfiable.\n"
)

NO_SUCH_VERSION_STDERR = (
    "error: No solution found when resolving dependencies\n"
    "  cause: Because there is no version of requests==99.99.99 and you require "
    "requests==99.99.99, we can conclude that your requirements are unsatisfiable.\n"
)

NO_VERSION_IN_RANGE_STDERR = (
    "error: No solution found when resolving dependencies\n"
    "  cause: Because only requests<=2.34.2 is available and you require requests>=99.0, "
    "we can conclude that your requirements are unsatisfiable.\n"
)

CONFLICT_STDERR = (
    "error: No solution found when resolving dependencies\n"
    "  cause: Because requests==2.31.0 depends on urllib3>=1.21.1,<3 and you require "
    "requests==2.31.0, we can conclude that you require urllib3>=1.21.1,<3.\n"
    "         And because you require urllib3==1.0, we can conclude that your requirements "
    "are unsatisfiable.\n"
)

UNPARSEABLE_REQUIREMENT_STDERR = (
    "error: Couldn't parse requirement in `-` at position 0\n"
    "  cause: Expected one of `@`, `(`, `<`, `=`, `>`, `~`, `!`, `;`, found `i`\n"
    "         this is not a requirement!!\n"
    "              ^\n"
)

OLDER_UV_PACKAGE_NOT_FOUND_STDERR = (
    "  \u00d7 No solution found when resolving dependencies:\n"
    "  \u2570\u2500\u25b6 Because pydanticsdf was not found in the package registry and you\n"
    "      require pydanticsdf, we can conclude that your requirements are\n"
    "      unsatisfiable.\n"
)

BUILD_ARGS = (
    "build",
    "--wheel",
    "--no-config",
    "--no-progress",
    "--out-dir",
    "/wheels",
    "/sources/acme-core",
)

# A setup.py that raises: the backend's traceback, which uv passes through, then uv's own
# report. The traceback is shortened to its outermost and innermost frames.
BUILD_FAILURE_STDERR = (
    "Building wheel...\n"
    "Traceback (most recent call last):\n"
    '  File "<string>", line 14, in <module>\n'
    '  File "<string>", line 1, in <module>\n'
    "RuntimeError: boom from setup.py\n"
    "error: Failed to build `/sources/acme-core`\n"
    "  cause: The build backend returned an error\n"
    "  cause: Call to `setuptools.build_meta:__legacy__.get_requires_for_build_wheel` "
    "failed (exit status: 1)\n"
    "\n"
    "hint: Build failures usually indicate a problem with the package or the build "
    "environment\n"
)


def test_a_missing_package_names_the_package():
    error = _parse_stderr(COMPILE_ARGS, PACKAGE_NOT_FOUND_STDERR)

    assert isinstance(error, PackageNotFoundError)
    assert str(error) == "Package 'pydanticsdf' does not exist."


def test_a_missing_package_is_named_whichever_way_uv_words_it():
    error = _parse_stderr(COMPILE_ARGS, OLDER_UV_PACKAGE_NOT_FOUND_STDERR)

    assert isinstance(error, PackageNotFoundError)
    assert str(error) == "Package 'pydanticsdf' does not exist."


def test_a_pinned_version_that_does_not_exist_names_package_and_pin():
    error = _parse_stderr(COMPILE_ARGS, NO_SUCH_VERSION_STDERR)

    assert isinstance(error, PackageVersionNotFoundError)
    assert str(error) == "Package 'requests' has no version matching '==99.99.99'."


def test_a_range_no_release_satisfies_names_package_and_range():
    error = _parse_stderr(COMPILE_ARGS, NO_VERSION_IN_RANGE_STDERR)

    assert isinstance(error, PackageVersionNotFoundError)
    assert str(error) == "Package 'requests' has no version matching '>=99.0'."


def test_conflicting_requirements_name_the_package_whose_dependencies_clash():
    error = _parse_stderr(COMPILE_ARGS, CONFLICT_STDERR)

    assert isinstance(error, DependencyConflictError)
    assert "requests" in str(error)


def test_a_failure_that_is_not_a_resolution_failure_falls_back_to_the_build_error():
    error = _parse_stderr(COMPILE_ARGS, UNPARSEABLE_REQUIREMENT_STDERR)

    assert type(error) is EnvironmentBuildError


def test_a_resolution_failure_uv_words_differently_falls_back_to_the_build_error():
    error = _parse_stderr(
        COMPILE_ARGS,
        "error: No solution found when resolving dependencies\n"
        "  cause: Because the moon is in the wrong phase, we can conclude that your "
        "requirements are unsatisfiable.\n",
    )

    assert type(error) is EnvironmentBuildError


def test_the_fallback_message_does_not_send_the_user_to_the_logs():
    """The message reaches the venv list in the UI, where no log is in reach."""
    message = str(_parse_stderr(COMPILE_ARGS, UNPARSEABLE_REQUIREMENT_STDERR))

    assert "log" not in message.lower()


def test_a_command_other_than_pip_compile_or_sync_is_not_parsed():
    error = _parse_stderr(VENV_ARGS, PACKAGE_NOT_FOUND_STDERR)

    assert type(error) is EnvironmentBuildError
    assert "pydanticsdf" not in str(error)


def test_pip_sync_is_parsed_like_pip_compile():
    error = _parse_stderr(
        ("pip", "sync", "--no-config", "/venv/requirements.lock"),
        PACKAGE_NOT_FOUND_STDERR,
    )

    assert isinstance(error, PackageNotFoundError)
    assert "pydanticsdf" in str(error)


def test_a_package_name_is_normalized():
    error = _parse_stderr(
        COMPILE_ARGS,
        "error: No solution found when resolving dependencies\n"
        "  cause: Because there is no version of Zope.Interface==99.0 and you require "
        "Zope.Interface==99.0, we can conclude that your requirements are unsatisfiable.\n",
    )

    assert isinstance(error, PackageVersionNotFoundError)
    assert str(error) == "Package 'zope-interface' has no version matching '==99.0'."


def test_a_failed_build_names_the_backend_exception_and_each_cause_uv_gives():
    error = _parse_stderr(BUILD_ARGS, BUILD_FAILURE_STDERR)

    assert type(error) is EnvironmentBuildError
    assert str(error) == (
        "Could not build a wheel from this source: RuntimeError: boom from setup.py; "
        "The build backend returned an error; "
        "Call to `setuptools.build_meta:__legacy__.get_requires_for_build_wheel` "
        "failed (exit status: 1)"
    )


def test_a_failed_build_that_says_nothing_recognisable_still_gets_a_message():
    error = _parse_stderr(BUILD_ARGS, "Building wheel...\nKilled\n")

    assert type(error) is EnvironmentBuildError
    assert str(error) == "Could not build a wheel from this source."


def test_a_build_backend_flooding_stderr_is_cut_to_the_limit():
    stderr = f"RuntimeError: {'x' * (MAX_BUILD_FAILURE_LENGTH * 2)}\n"

    message = str(_parse_stderr(BUILD_ARGS, stderr))

    assert len(message) == len("Could not build a wheel from this source: ") + 2000


# --- The source-archive build sandbox ---------------------------------------------------
#
# A custom library's build backend runs as the manager's build user, never as root: as
# root it could read the manager's /proc/1/environ (the storage root key, database
# passwords), write any organization's venvs and poison the shared uv cache.

BUILD_ISOLATION_MODULE = "manager.infrastructure.providers.build_isolation"
# The fixtures fake subprocess.run (iptables); the launcher tests run it for real.
_run_for_real = subprocess.run
# The hand-over of the wheel runs for real (`_ProcessTable`).
_create_subprocess_exec_for_real = asyncio.create_subprocess_exec
BUILD_UID = 1001
BUILD_GID = 1001
WHEEL_NAME = "acme_core-1.0-py3-none-any.whl"
SHARED_UV_CACHE = "/tmp/uv_cache"
CURATED_BUILD_ENV_KEYS = {
    "PATH",
    "LANG",
    "PYTHONUTF8",
    "PYTHONDONTWRITEBYTECODE",
    "UV_PYTHON_DOWNLOADS",
    "UV_CACHE_DIR",
    "HOME",
    "TMPDIR",
}


class _FakeProcess:
    def __init__(self, returncode: int, stderr: bytes = b""):
        self.returncode = returncode
        self._stderr = stderr

    async def communicate(self, input=None):
        return b"", self._stderr

    async def wait(self):
        return self.returncode


class _Spawn:
    def __init__(self, argv: tuple[str, ...], kwargs: dict):
        self.argv = argv
        self.kwargs = kwargs

    @property
    def runs_as_build_user(self) -> bool:
        return self.kwargs.get("user") == BUILD_UID

    @property
    def _uv_at(self) -> int | None:
        for index in range(len(self.argv) - 1):
            if self.argv[index : index + 2] == ("uv", "build"):
                return index
        return None

    @property
    def is_uv_build(self) -> bool:
        return self._uv_at is not None

    @property
    def launcher(self) -> tuple[str, ...]:
        """The command `uv build` is exec'd by, which confines it first."""
        return self.argv[: self._uv_at]


def _one_wheel(out_dir: Path) -> None:
    (out_dir / WHEEL_NAME).write_bytes(b"the built wheel")


def _a_fifo(out_dir: Path) -> None:
    os.mkfifo(out_dir / WHEEL_NAME)


def _no_wheel(out_dir: Path) -> None:
    (out_dir / "acme_core-1.0.tar.gz").write_bytes(b"an sdist, not a wheel")


def _two_wheels(out_dir: Path) -> None:
    _one_wheel(out_dir)
    (out_dir / "acme_extras-1.0-py3-none-any.whl").write_bytes(b"a second wheel")


def _a_wheel_with_a_second_name(out_dir: Path) -> None:
    _one_wheel(out_dir)
    os.link(out_dir / WHEEL_NAME, out_dir.parent / "tmp" / "second-name")


def _a_symlink_to_another_file(out_dir: Path) -> None:
    secret = out_dir.parent / "home" / "another-orgs-file.py"
    secret.write_text("ANOTHER_ORGS_SECRET = 1\n")
    try:
        os.symlink(secret, out_dir / WHEEL_NAME)
    except OSError as error:
        # Windows lets only privileged users create symlinks.
        pytest.skip(f"cannot create a symlink here: {error}")


def _a_hidden_wheel(out_dir: Path) -> None:
    (out_dir / f".{WHEEL_NAME}").write_bytes(b"the built wheel")


class _ProcessTable:
    """Every process the manager starts, through asyncio or subprocess, with what it got.

    `uv build` is answered like uv would: it writes one wheel into its --out-dir, or fails
    the way a raising setup.py makes it fail. A crafted backend can instead leave
    something else there (`build_leaves`). The state the build sees is captured at the
    moment it starts, because the workspace is gone once build_wheel returns.

    The process that hands the wheel over to root (the only one with its stdout on a
    file) runs for real, as the current user and without its kill of every process that
    user runs, which here would be the developer's or CI's. Every other one is faked.
    """

    def __init__(self):
        self.spawns: list[_Spawn] = []
        self.build_fails = False
        self.build_leaves = _one_wheel
        self.chowned: dict[str, tuple[int, int]] = {}
        # The kernel's answer to iptables: the manager starts out holding CAP_NET_ADMIN,
        # as the compose file gives it; without it iptables exits 4, as the real one does.
        self.net_admin_held = True

    async def create_subprocess_exec(self, program, *args, **kwargs):
        spawn = _Spawn((program, *args), kwargs)
        self.spawns.append(spawn)
        if hasattr(kwargs.get("stdout"), "fileno"):
            return await self._hand_over_for_real(spawn)
        if not spawn.is_uv_build:
            return _FakeProcess(0)
        if self.build_fails:
            return _FakeProcess(1, b"RuntimeError: boom from setup.py\n")
        out_dir = Path(spawn.argv[spawn.argv.index("--out-dir") + 1])
        out_dir.mkdir(parents=True, exist_ok=True)
        self.build_leaves(out_dir)
        return _FakeProcess(0)

    @staticmethod
    async def _hand_over_for_real(spawn: _Spawn):
        build_isolation = sys.modules[BUILD_ISOLATION_MODULE]
        script_at = spawn.argv.index("-c") + 1
        script = spawn.argv[script_at].replace(build_isolation._KILL_LEFTOVERS, "")
        assert "os.kill(-1" not in script, "would kill every process of whoever runs the tests"
        kwargs = {
            name: value
            for name, value in spawn.kwargs.items()
            if name not in ("user", "group", "extra_groups")
        }
        if os.name == "nt":
            # Windows' interpreter cannot start with an empty environment.
            kwargs["env"] = {**kwargs["env"], "SYSTEMROOT": os.environ["SYSTEMROOT"]}
        return await _create_subprocess_exec_for_real(
            *spawn.argv[:script_at], script, *spawn.argv[script_at + 1 :], **kwargs
        )

    def run(self, argv, *args, **kwargs):
        if "iptables" in str(argv[0]) and not self.net_admin_held:
            raise subprocess.CalledProcessError(
                4, argv, "", "Permission denied (you must be root)"
            )
        self.spawns.append(_Spawn(tuple(str(part) for part in argv), kwargs))
        return subprocess.CompletedProcess(argv, 0, "", "")

    @property
    def installed_firewall_rules(self) -> list[str]:
        return [
            spawn.kwargs.get("input", "")
            for spawn in self.spawns
            if spawn.argv and spawn.argv[0].endswith("tables-restore")
        ]

    def chown(self, path, uid, gid, *args, **kwargs):
        self.chowned[str(Path(path))] = (uid, gid)

    @property
    def uv_build(self) -> _Spawn:
        (build,) = [spawn for spawn in self.spawns if spawn.is_uv_build]
        return build

    def leftover_kills_after_the_build(self) -> list[_Spawn]:
        build_index = self.spawns.index(self.uv_build)
        return [
            spawn
            for spawn in self.spawns[build_index + 1 :]
            if spawn.runs_as_build_user and "kill" in " ".join(spawn.argv)
        ]


@pytest.fixture(autouse=True)
def build_isolation_starts_uninstalled():
    """The firewall flag is process state; reloading the module starts each test without it."""

    def _reset():
        module = sys.modules.get(BUILD_ISOLATION_MODULE)
        if module is not None:
            importlib.reload(module)

    _reset()
    yield
    _reset()


@pytest.fixture
def processes(monkeypatch) -> _ProcessTable:
    table = _ProcessTable()
    monkeypatch.setattr(asyncio, "create_subprocess_exec", table.create_subprocess_exec)
    monkeypatch.setattr(subprocess, "run", table.run)
    return table


@pytest.fixture
def kernel_landlock(monkeypatch) -> types.SimpleNamespace:
    """The Landlock ABI the kernel reports; a build host's kernel by default (6.6, ABI 3).

    Faked whole: the binding loads libc on import, which a Windows host lacks."""
    kernel = types.SimpleNamespace(abi=3)
    binding = types.ModuleType("common.landlock")
    binding.abi_version = lambda: kernel.abi
    monkeypatch.setitem(sys.modules, "common.landlock", binding)
    monkeypatch.setattr(common, "landlock", binding, raising=False)
    return kernel


@pytest.fixture
def kernel_capabilities(monkeypatch, processes):
    """The kernel's capability drop, faked: the real one needs Linux and root, and checks
    every thread of the process. Once CAP_NET_ADMIN is dropped, iptables fails for the
    manager and everything it starts (`processes.net_admin_held`)."""

    def drop_for_good(capability):
        if capability == capabilities.CAP_NET_ADMIN:
            processes.net_admin_held = False

    monkeypatch.setattr(capabilities, "drop_for_good", drop_for_good)


@pytest.fixture
def root_manager(monkeypatch, processes, kernel_landlock, kernel_capabilities):
    """The manager as it runs in its image: as root, with the image's uv settings and its
    own secrets in the environment."""
    monkeypatch.setattr(os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(os, "chown", processes.chown, raising=False)
    monkeypatch.setattr(os, "lchown", processes.chown, raising=False)
    monkeypatch.setenv("UV_CACHE_DIR", SHARED_UV_CACHE)
    monkeypatch.setenv("UV_PYTHON_DOWNLOADS", "never")
    monkeypatch.setenv("SANDBOX_DB_PASSWORD", "db-password-do-not-leak")
    monkeypatch.setenv("STORAGE_PASSWORD", "storage-root-key-do-not-leak")


@pytest.fixture
def isolated_root_manager(root_manager, tmp_path):
    """A root manager whose startup set the build sandbox up (iptables is faked)."""
    build_isolation = importlib.import_module(BUILD_ISOLATION_MODULE)
    build_isolation.set_up(tmp_path / "venvs")


@pytest.fixture
def source_dir(tmp_path) -> Path:
    source = tmp_path / "sources" / "acme-core"
    source.mkdir(parents=True)
    (source / "pyproject.toml").write_text('[project]\nname = "acme-core"\nversion = "1.0"\n')
    (source / "setup.py").write_text("raise RuntimeError('boom from setup.py')\n")
    return source


@pytest.fixture
def output_dir(tmp_path) -> Path:
    wheels = tmp_path / "wheels"
    wheels.mkdir()
    return wheels


async def test_a_source_build_runs_as_the_build_user(
    isolated_root_manager, processes, source_dir, output_dir
):
    await UVProvider.build_wheel(source_dir, output_dir)

    build = processes.uv_build
    assert build.kwargs.get("user") == BUILD_UID
    assert build.kwargs.get("group") == BUILD_GID
    assert build.kwargs.get("extra_groups") == []


async def test_a_source_build_sees_only_the_curated_environment_and_a_private_cache(
    isolated_root_manager, processes, source_dir, output_dir
):
    await UVProvider.build_wheel(source_dir, output_dir)

    env = processes.uv_build.kwargs["env"]
    assert set(env) == CURATED_BUILD_ENV_KEYS
    assert "db-password-do-not-leak" not in env.values()
    assert "storage-root-key-do-not-leak" not in env.values()
    # A build that shared the root cache could plant packages every venv install reads.
    cache = Path(env["UV_CACHE_DIR"])
    assert cache != Path(SHARED_UV_CACHE)
    workspace = cache.parent
    assert Path(env["HOME"]).is_relative_to(workspace)
    assert Path(env["TMPDIR"]).is_relative_to(workspace)
    assert processes.chowned.get(str(cache)) == (BUILD_UID, BUILD_GID)
    assert processes.chowned.get(str(Path(env["HOME"]))) == (BUILD_UID, BUILD_GID)


async def test_every_build_gets_a_cache_of_its_own(
    isolated_root_manager, processes, source_dir, tmp_path
):
    first_output, second_output = tmp_path / "first", tmp_path / "second"
    first_output.mkdir()
    second_output.mkdir()

    await UVProvider.build_wheel(source_dir, first_output)
    await UVProvider.build_wheel(source_dir, second_output)

    first_cache, second_cache = (
        spawn.kwargs["env"]["UV_CACHE_DIR"] for spawn in processes.spawns if spawn.is_uv_build
    )
    assert first_cache != second_cache


def test_setting_the_sandbox_up_installs_the_firewall_and_then_gives_up_net_admin(
    isolated_root_manager, processes
):
    """Venv builds run PyPI sdist backends as root, unconfined. Holding CAP_NET_ADMIN they
    could flush the firewall source builds rely on while the manager still counts on it;
    so once it is installed, nothing the manager starts may change it again."""
    (ipv4_rules, *_) = processes.installed_firewall_rules
    assert "SOURCE_BUILD_EGRESS" in ipv4_rules

    with pytest.raises(subprocess.CalledProcessError):
        subprocess.run(["iptables", "-F"], check=True)


async def test_a_root_manager_without_the_build_firewall_refuses_to_build(
    root_manager, processes, source_dir, output_dir
):
    with pytest.raises(EnvironmentBuildError):
        await UVProvider.build_wheel(source_dir, output_dir)

    assert processes.spawns == []
    assert list(output_dir.iterdir()) == []


def _no_iptables(monkeypatch, kernel_landlock, venvs_dir):
    def refuse(argv, *args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", str(argv[0]))

    monkeypatch.setattr(subprocess, "run", refuse)
    return venvs_dir


def _no_landlock(monkeypatch, kernel_landlock, venvs_dir):
    kernel_landlock.abi = 0
    return venvs_dir


def _landlock_without_cross_directory_renames(monkeypatch, kernel_landlock, venvs_dir):
    # ABI 1 (kernels 5.13 to 5.18) refuses the renames uv's cache does throughout.
    kernel_landlock.abi = 1
    return venvs_dir


def _no_ip6tables(monkeypatch, kernel_landlock, venvs_dir):
    # IPv4 is installed; the IPv6 rules, needed because the netns has IPv6, are not.
    build_isolation = importlib.import_module(BUILD_ISOLATION_MODULE)
    if_inet6 = venvs_dir.parent / "if_inet6"
    if_inet6.write_text("00000000000000000000000000000001 01 80 10 80       lo\n")
    monkeypatch.setattr(build_isolation, "_IF_INET6_PATH", if_inet6)
    run = subprocess.run

    def refuse_ipv6(argv, *args, **kwargs):
        if str(argv[0]) == "ip6tables-restore":
            raise subprocess.CalledProcessError(2, argv, "", "can't initialize ip6tables table")
        return run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", refuse_ipv6)
    return venvs_dir


def _venvs_dir_under_a_path_builds_read(monkeypatch, kernel_landlock, venvs_dir):
    return Path("/usr/local/venvs")


def _shared_cache_under_a_path_builds_read(monkeypatch, kernel_landlock, venvs_dir):
    monkeypatch.setenv("UV_CACHE_DIR", "/etc/uv-cache")
    return venvs_dir


def _a_step_fails_unexpectedly(monkeypatch, kernel_landlock, venvs_dir):
    # A bug in a step, not one of the failures the sandbox expects.
    def broken_abi_version():
        raise RuntimeError("a setup step nobody expected to fail")

    monkeypatch.setattr(sys.modules["common.landlock"], "abi_version", broken_abi_version)
    return venvs_dir


def _every_step_succeeds(monkeypatch, kernel_landlock, venvs_dir):
    return venvs_dir


def _a_thread_still_holds_net_admin(monkeypatch):
    # A thread still holding CAP_NET_ADMIN, or no no_new_privs: a root venv-build
    # backend could hold or regain it and flush the firewall builds rely on.
    def refuse(capability):
        raise capabilities.CapabilityDropError(
            f"Thread 8 still holds capability {capability} (CapPrm, CapEff)."
        )

    monkeypatch.setattr(capabilities, "drop_for_good", refuse)


def _libc_cannot_be_loaded(monkeypatch):
    # The real drop, failing before it could prove anything: whatever the reason, an
    # unproven drop is a failed one.
    def no_libc(*args, **kwargs):
        raise OSError("libc.so.6: cannot open shared object file")

    monkeypatch.setattr(capabilities, "drop_for_good", REAL_DROP_FOR_GOOD)
    monkeypatch.setattr(ctypes, "CDLL", no_libc)


@pytest.mark.parametrize(
    "break_the_sandbox",
    [
        _no_iptables,
        _no_ip6tables,
        _no_landlock,
        _landlock_without_cross_directory_renames,
        _venvs_dir_under_a_path_builds_read,
        _shared_cache_under_a_path_builds_read,
        _a_step_fails_unexpectedly,
    ],
    ids=[
        "firewall-not-installed",
        "ipv6-firewall-not-installed",
        "no-landlock",
        "landlock-abi-1",
        "venvs-dir-beneath-usr",
        "shared-uv-cache-beneath-etc",
        "unexpected-error-in-a-step",
    ],
)
async def test_a_sandbox_that_failed_to_set_up_leaves_builds_refused_and_net_admin_dropped(
    root_manager, processes, kernel_landlock, monkeypatch, tmp_path, source_dir, output_dir,
    break_the_sandbox,
):
    """Without the firewall the build reaches the private network; without a working jail,
    or with the venvs or the shared uv cache inside what the jail allows, it reads every
    organization's installed libraries. Either way: no build. The manager still starts,
    for venvs and executions, and it starts root children (PyPI sdist backends): none of
    them may inherit CAP_NET_ADMIN just because the sandbox broke before the drop."""
    venvs_dir = break_the_sandbox(monkeypatch, kernel_landlock, tmp_path / "venvs")
    monkeypatch.setattr(settings, "VENVS_DIR", venvs_dir)

    isolate_source_builds()

    assert processes.net_admin_held is False
    with pytest.raises(EnvironmentBuildError):
        await UVProvider.build_wheel(source_dir, output_dir)
    assert not any(spawn.is_uv_build for spawn in processes.spawns)


@pytest.mark.parametrize(
    "break_the_sandbox",
    [_every_step_succeeds, _no_landlock, _no_iptables, _a_step_fails_unexpectedly],
    ids=[
        "after-every-step-succeeded",
        "after-landlock-failed",
        "after-firewall-failed",
        "after-an-unexpected-step-error",
    ],
)
@pytest.mark.parametrize(
    "fail_the_drop",
    [_a_thread_still_holds_net_admin, _libc_cannot_be_loaded],
    ids=["thread-still-holds-it", "libc-unloadable"],
)
def test_a_manager_that_cannot_drop_net_admin_does_not_start(
    root_manager, kernel_landlock, monkeypatch, tmp_path, break_the_sandbox, fail_the_drop
):
    """A failed sandbox step must not hide a failed drop: either way root children could
    flush or rewrite the container's firewall, so startup stops. So does a drop that
    failed for a reason nobody anticipated: it was never proven."""
    venvs_dir = break_the_sandbox(monkeypatch, kernel_landlock, tmp_path / "venvs")
    monkeypatch.setattr(settings, "VENVS_DIR", venvs_dir)
    fail_the_drop(monkeypatch)

    with pytest.raises(capabilities.CapabilityDropError):
        isolate_source_builds()


# The Landlock binding the launcher imports, replaced by one that writes down the jail it
# is asked for, or refuses it the way a kernel does.
RECORDING_LANDLOCK = """
import json, os

def apply(*, rw_paths, ro_paths, roexec_paths, **options):
    with open(os.environ["JAIL_RECORD"], "w") as record:
        json.dump(
            {"read_write": list(rw_paths), "read_only": list(ro_paths),
             "read_exec": list(roexec_paths)},
            record,
        )
"""
REFUSING_LANDLOCK = """
def apply(**jail):
    raise OSError(1, "landlock_restrict_self: Operation not permitted")
"""


def _run_the_launcher_with(landlock_source, launcher, tmp_path):
    """Run `launcher` for real, with a Landlock binding of `landlock_source`, in front of a
    command standing in for uv that reports what the jail held when it ran."""
    fake_root = tmp_path / "fake-sandbox-root"
    (fake_root / "common").mkdir(parents=True)
    (fake_root / "common" / "__init__.py").write_text("")
    (fake_root / "common" / "landlock.py").write_text(landlock_source)
    sandbox_root = str(Path(common.__file__).resolve().parent.parent)
    assert sandbox_root in launcher, "the launcher no longer imports the binding from the root"
    record, ran = tmp_path / "jail.json", tmp_path / "uv-ran.json"
    stand_in_for_uv = (
        sys.executable,
        "-c",
        # Runs whether or not a jail was applied, and says which one (null: none).
        "import os, pathlib; record = pathlib.Path(os.environ['JAIL_RECORD']); "
        "pathlib.Path(os.environ['UV_RAN']).write_text("
        "record.read_text() if record.exists() else 'null')",
    )
    completed = _run_for_real(
        [*(str(fake_root) if part == sandbox_root else part for part in launcher),
         *stand_in_for_uv],
        env={**os.environ, "JAIL_RECORD": str(record), "UV_RAN": str(ran)},
        capture_output=True,
        text=True,
        check=False,
    )
    return completed, ran


@pytest.mark.skipif(os.name != "posix", reason="execvp replaces the process only on POSIX")
async def test_uv_build_runs_only_inside_a_jail_of_its_own_workspace(
    isolated_root_manager, processes, source_dir, output_dir, tmp_path
):
    """Neither the venvs, the shared uv cache, /proc nor /app is on the list: Landlock
    denies whatever a jail does not name, whatever its file mode."""
    await UVProvider.build_wheel(source_dir, output_dir)
    build = processes.uv_build
    workspace = Path(build.kwargs["env"]["UV_CACHE_DIR"]).parent

    completed, ran = _run_the_launcher_with(RECORDING_LANDLOCK, build.launcher, tmp_path)

    assert completed.returncode == 0, completed.stderr
    # What uv found already applied when it started.
    assert json.loads(ran.read_text()) == {
        "read_write": [
            str(workspace / "source"),
            str(workspace / "out"),
            str(workspace / "uv-cache"),
            str(workspace / "home"),
            str(workspace / "tmp"),
            "/dev/null",
        ],
        "read_only": ["/etc", "/dev/zero", "/dev/urandom", "/dev/random"],
        "read_exec": ["/usr", "/lib", "/lib64", "/bin"],
    }


@pytest.mark.skipif(os.name != "posix", reason="execvp replaces the process only on POSIX")
async def test_a_jail_the_kernel_refuses_never_lets_uv_build_run(
    isolated_root_manager, processes, source_dir, output_dir, tmp_path
):
    await UVProvider.build_wheel(source_dir, output_dir)

    completed, ran = _run_the_launcher_with(
        REFUSING_LANDLOCK, processes.uv_build.launcher, tmp_path
    )

    assert completed.returncode != 0
    assert not ran.exists()


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="FIFOs exist only on POSIX")
async def test_a_fifo_left_in_place_of_the_wheel_fails_the_build_instead_of_hanging_it(
    isolated_root_manager, processes, source_dir, output_dir
):
    """Opening a FIFO waits for a writer that never comes, while the build holds the lock
    every other build waits on."""
    processes.build_leaves = _a_fifo

    build = asyncio.ensure_future(UVProvider.build_wheel(source_dir, output_dir))
    done, _ = await asyncio.wait({build}, timeout=10)
    if not done:
        # Hung on the FIFO: give it a writer, so the thread blocked in open() returns.
        fifo = Path(processes.uv_build.kwargs["env"]["UV_CACHE_DIR"]).parent / "out" / WHEEL_NAME
        os.close(os.open(fifo, os.O_WRONLY | os.O_NONBLOCK))
        with contextlib.suppress(Exception):
            await build
        pytest.fail("copying the wheel out blocked on a FIFO the build left")

    with pytest.raises(EnvironmentBuildError):
        build.result()
    assert list(output_dir.iterdir()) == []


@pytest.mark.parametrize("build_fails", [False, True], ids=["after-success", "after-failure"])
async def test_the_build_users_leftover_processes_are_killed_after_every_build(
    isolated_root_manager, processes, source_dir, output_dir, build_fails
):
    """A backend can fork a daemon that outlives the build and runs on as the build user."""
    processes.build_fails = build_fails

    try:
        await UVProvider.build_wheel(source_dir, output_dir)
    except EnvironmentBuildError:
        assert build_fails
    else:
        assert not build_fails

    assert processes.leftover_kills_after_the_build() != []


async def test_the_wheel_lands_in_the_callers_output_dir_and_the_workspace_is_removed(
    isolated_root_manager, processes, source_dir, output_dir
):
    wheel = await UVProvider.build_wheel(source_dir, output_dir)

    assert wheel == output_dir / WHEEL_NAME
    assert wheel.read_bytes() == b"the built wheel"
    assert list(output_dir.iterdir()) == [wheel]
    workspace = Path(processes.uv_build.kwargs["env"]["UV_CACHE_DIR"]).parent
    assert not workspace.exists()


@pytest.mark.parametrize(
    "build_leaves",
    [
        _no_wheel,
        _two_wheels,
        _a_wheel_with_a_second_name,
        _a_symlink_to_another_file,
        _a_hidden_wheel,
    ],
    ids=["no-wheel", "two-wheels", "hard-link", "symlink", "hidden-name"],
)
async def test_only_a_single_plain_wheel_is_collected(
    isolated_root_manager, processes, source_dir, output_dir, build_leaves
):
    """The build decides what its output directory holds. Root takes only one regular
    file named like a wheel: a link could point at a file only the build's jail kept
    from it, and several wheels leave it unclear which one is the library."""
    processes.build_leaves = build_leaves

    with pytest.raises(EnvironmentBuildError):
        await UVProvider.build_wheel(source_dir, output_dir)

    assert list(output_dir.iterdir()) == []


async def test_a_manager_not_running_as_root_collects_the_wheel_without_killing_anything(
    processes, source_dir, output_dir, monkeypatch
):
    """Not as root the build runs as the user running the manager (a developer, CI):
    killing what that user runs would take their whole session down."""
    monkeypatch.setattr(os, "geteuid", lambda: 1000, raising=False)

    wheel = await UVProvider.build_wheel(source_dir, output_dir)

    assert wheel.read_bytes() == b"the built wheel"
    assert list(output_dir.iterdir()) == [output_dir / WHEEL_NAME]
    assert not any("os.kill(-1" in " ".join(spawn.argv) for spawn in processes.spawns)


async def test_a_failed_build_leaves_no_workspace_behind(
    isolated_root_manager, processes, source_dir, output_dir
):
    processes.build_fails = True

    with pytest.raises(EnvironmentBuildError):
        await UVProvider.build_wheel(source_dir, output_dir)

    workspace = Path(processes.uv_build.kwargs["env"]["UV_CACHE_DIR"]).parent
    assert not workspace.exists()
    assert list(output_dir.iterdir()) == []


def _is_running(pid: int) -> bool:
    """Whether `pid` runs: a killed child nobody reaped yet stays as a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except FileNotFoundError:
        return False
    return stat.rsplit(")", 1)[1].split()[0] != "Z"


async def test_cancelling_a_uv_run_kills_uv_and_the_processes_it_started(
    monkeypatch, tmp_path
):
    """An sdist's build backend is uv's child: killing uv alone would leave it running."""
    child_pid_file = tmp_path / "child.pid"
    # Stands in for uv building an sdist: a child that never ends, and uv waiting on it.
    # The child has pipes of its own, as uv gives a build backend, not uv's.
    stand_in_for_uv = f"sleep 1000 >/dev/null 2>&1 & echo $! > {child_pid_file}; wait"

    async def spawn(*args, **kwargs):
        return await _create_subprocess_exec_for_real("sh", "-c", stand_in_for_uv, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    running = asyncio.create_task(UVProvider.run("pip", "sync", "dependencies.lock"))
    for _ in range(100):
        if child_pid_file.exists() and child_pid_file.read_text().strip():
            break
        await asyncio.sleep(0.01)
    child_pid = int(child_pid_file.read_text())
    assert _is_running(child_pid)

    try:
        running.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await running

        for _ in range(100):
            if not _is_running(child_pid):
                break
            await asyncio.sleep(0.01)
        assert not _is_running(child_pid)
    finally:
        # Left behind only when the assertion above fails.
        with contextlib.suppress(ProcessLookupError):
            os.kill(child_pid, 9)
