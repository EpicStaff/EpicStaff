"""The sandbox a custom library's source archive is built in.

A source archive's build backend (setup.py, an in-tree PEP 517 backend) is arbitrary
code that an organization uploads. Run as the manager's root it could read the
manager's /proc/1/environ (the storage root key, database passwords, the
secrets-transport key), write every organization's venvs, poison the uv cache every
venv install reads, call the manager's own API on 127.0.0.1 and reach crewdb, Redis and
storage over the Docker networks. Scrubbing the build's environment closes none of that.

Nor does running it as an unprivileged user alone: root writes the venvs world-readable
(the worker's sandboxuser has to read them), so any uid could read every organization's
installed custom libraries, and the uv cache root fills while installing them, and send
them out over the public internet the build is allowed to reach.

So when the manager runs as root (in its image) a build runs:
- as `sandboxbuild`, an unprivileged user without a supplementary group;
- under a Landlock ruleset (common/landlock.py), applied by the build's own launcher
  before it execs uv, and inherited by everything uv and the backend start. It can
  read and execute the system's interpreter, uv and toolchain (/usr, /lib, /lib64,
  /bin), read /etc and the random devices, write /dev/null and read and write its
  workspace. Nothing else: not the venvs directory, not the shared uv cache, not /tmp,
  not /proc (so no other process's environment or command line), not /app. A path
  that is not on the list is denied whatever its mode;
- in a workspace of its own: a root-owned 0711 directory holding a copy of the source,
  the output directory, a fresh uv cache, HOME and TMPDIR, all handed to that user;
- behind a per-uid egress firewall: DNS and the public internet (PyPI, for build
  requirements) stay open; every private range and all of loopback are rejected, except
  DNS to a loopback resolver (Docker's 127.0.0.11), matched on port 53 as the packet
  was addressed before Docker's DNAT. Any other port on 127.0.0.11 is closed like the
  rest of loopback: the manager's API listens on 0.0.0.0 and answers there too;
- and everything that user still runs once the build is over is killed, before the
  wheel is handed over and before its files are removed. The build user itself hands
  the wheel to root over a file descriptor: root lacks CAP_DAC_OVERRIDE, so it could not
  read a wheel a backend wrote 0600, and it never opens a path the build controls.

Builds run one at a time (`one_build_at_a_time`), so one build user is enough: two
builds as the same uid could write into each other's workspace, and the kill at the end
of one would take down the other.

The manager holds CAP_NET_ADMIN only to install that firewall: `set_up` drops it for
good once it is done (common/capabilities.py), on every way out of it, the failed ones
included, and with no_new_privs no child can get it back. A drop that cannot be proven
stops the manager from starting, so no process the manager starts, root or not, can
flush the firewall builds rely on or install rules of its own.

That drop covers the manager's process tree only. A process `docker exec` starts in the
container (the compose healthcheck included) is not the manager's child: it starts with
the container's cap_add set, NET_ADMIN included. Nothing a build or the manager starts
can run one, but root code that can rewrite what such a process runs (the image's
interpreter under /usr) could use NET_ADMIN there the next time the healthcheck fires.
Only the root sdist builds below can write there; not running them as root closes it,
and is left to the change that confines them.

Only custom-library source archives are built here. The sdists `UVProvider.apply`
builds while it creates or updates a venv from PyPI still run as root, unconfined: a
separate gap this sandbox does not cover. Those backends also inherit SETUID, SETGID
and CHOWN, which the manager keeps because every build needs them (to start as the
build user and to hand it its workspace). With them a backend can take any uid or gid,
the build user's included, so it can signal a running source build or write into its
workspace, and it can hand any file it owns to another user. As unconfined root it
could already read the manager's secrets and write every venv; what it cannot do is
touch the firewall, because CAP_NET_ADMIN is gone. Such a build's duration is bounded
only by SANDBOX_VENV_BUILD_TIMEOUT, and ending it kills uv's process group: a backend
that leaves the group (setsid) outlives it.

Not running as root (local development, CI) there is nothing to drop from, so the build
runs as the current user in the same workspace, without Landlock or the firewall.
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import common
from common import capabilities
from common.egress_firewall import (
    build_ipv4_rules,
    build_ipv6_rules,
    read_ipv4_nameservers,
    restore,
)
from loguru import logger

from manager.application.ports.errors import EnvironmentBuildError

__all__ = [
    "BUILD_GID",
    "BUILD_UID",
    "BuildSandboxUnavailableError",
    "BuildWorkspace",
    "collect_wheel",
    "discard_workspace",
    "is_isolated",
    "launcher",
    "one_build_at_a_time",
    "prepare_workspace",
    "runs_as_root",
    "set_up",
    "spawn_kwargs",
]

BUILD_USER = "sandboxbuild"
# The uid Dockerfile.manager gives BUILD_USER; separate from the worker's sandboxuser (1000).
_FALLBACK_BUILD_ID = 1001

# Landlock ABI 1 refuses every rename or link from one directory to another, which uv's
# cache and the build backends do throughout; ABI 2 (kernel 5.19) makes it a right.
_MIN_LANDLOCK_ABI = 2

# What a build may reach besides its workspace. Widening any of these is a
# security-relevant change: whatever they cover, a build can read and send out.
# The interpreter uv builds with, uv itself and the compilers a backend may call.
_READ_EXEC_PATHS = ("/usr", "/lib", "/lib64", "/bin")
# /etc for TLS roots, name resolution and the passwd entry; nothing in it is an
# organization's. The random devices for the interpreter and the TLS stack.
_READ_ONLY_PATHS = ("/etc", "/dev/zero", "/dev/urandom", "/dev/random")
# Opened read-write by uv and the build's subprocesses for their standard streams.
_READ_WRITE_DEVICES = ("/dev/null",)

# Where the Landlock binding is imported from: the sandbox's root, which holds common/.
_SANDBOX_ROOT = Path(common.__file__).resolve().parent.parent

RESOLV_CONF_PATH = Path("/etc/resolv.conf")
# Lists the netns's IPv6 addresses; absent when the kernel has IPv6 disabled,
# in which case there is no IPv6 traffic to filter and ip6tables may not work.
_IF_INET6_PATH = Path("/proc/net/if_inet6")

_CHAIN = "SOURCE_BUILD_EGRESS"

# Runs as the build user and applies the jail to itself before it execs uv, so uv and
# all it starts inherit it. Isolated (-I): neither the working directory nor PYTHONPATH
# is on its path, only the sandbox root it is given, and that only to import the
# binding. A ruleset that cannot be applied raises, so uv is never exec'd unconfined.
_CONFINE_AND_EXEC_SCRIPT = """
import json, os, sys

sys.path.insert(0, sys.argv[1])
from common import landlock

jail = json.loads(sys.argv[2])
landlock.apply(
    rw_paths=jail["read_write"],
    ro_paths=jail["read_only"],
    roexec_paths=jail["read_exec"],
)
os.execvp(sys.argv[3], sys.argv[3:])
"""

# Signals every process the caller may signal except itself and init, which for an
# unprivileged uid means exactly that uid's processes; kill(-1) fails with ESRCH once none
# is left. The loop catches a process forked while the previous kill was in flight.
# The prelude of every script below that runs as the build user once its build is over.
_KILL_LEFTOVERS = """
import os, signal

for _ in range(100):
    try:
        os.kill(-1, signal.SIGKILL)
    except ProcessLookupError:
        break
"""

# Hands the single wheel in the output directory (argv[1]) over to root on stdout, which
# root has opened onto a file of its own, and reports on stderr, as one JSON object, the
# wheel's name or why it was refused. It runs as the wheel's owner, because root (with no
# CAP_DAC_OVERRIDE) cannot read a wheel its backend wrote 0600, as flit_core's mkstemp
# does. Run after `_KILL_LEFTOVERS`, nothing of the build is left to swap the file while
# it is read; the checks below hold the name to what was left there, whatever it is:
# - O_NOFOLLOW, then a regular file with a single link, checked on the opened file: the
#   name could be a symlink or a hard link to a file this uid may read but the build's
#   Landlock jail kept from it (another organization's world-readable venv: this
#   process runs outside the jail), or a FIFO;
# - O_NONBLOCK: opening a FIFO otherwise waits for a writer that never comes, while this
#   build holds the lock every other build waits on. Reads from a regular file ignore it.
# The build may have locked its output directory down; its owner opens it up again. It
# cannot be swapped for a link: it sits in the workspace's root-owned directory.
_HAND_OVER_WHEEL_SCRIPT = """
import json, os, shutil, stat, sys

def report(**verdict):
    sys.stderr.write(json.dumps(verdict))
    sys.exit(0)

output = sys.argv[1]
os.chmod(output, 0o700)
wheels = [entry.name for entry in os.scandir(output) if entry.name.endswith(".whl")]
if len(wheels) != 1:
    report(wheels=len(wheels))
flags = os.O_RDONLY
for name in ("O_NOFOLLOW", "O_NONBLOCK", "O_BINARY"):
    flags |= getattr(os, name, 0)
try:
    descriptor = os.open(os.path.join(output, wheels[0]), flags)
except OSError:
    report(refused="unreadable")
with os.fdopen(descriptor, "rb") as wheel:
    status = os.fstat(wheel.fileno())
    if not stat.S_ISREG(status.st_mode) or status.st_nlink != 1:
        report(refused="not a regular file")
    shutil.copyfileobj(wheel, sys.stdout.buffer)
sys.stdout.flush()
report(wheel=wheels[0])
"""

# The workspace's directories are opened up and emptied by the build user, because root
# (with no CAP_DAC_OVERRIDE) can neither list nor delete what the build user owns and has
# locked down. Iterative, not recursive: the tree is the build's, and can be deeper than
# the recursion limit.
_EMPTY_WORKSPACE_SCRIPT = """
import os, shutil, sys

for top in sys.argv[1:]:
    pending = [top]
    while pending:
        directory = pending.pop()
        os.chmod(directory, 0o700)
        pending.extend(
            entry.path for entry in os.scandir(directory) if entry.is_dir(follow_symlinks=False)
        )
    for entry in os.scandir(top):
        if entry.is_dir(follow_symlinks=False):
            shutil.rmtree(entry.path)
        else:
            os.unlink(entry.path)
    os.chmod(top, 0o755)
"""

_UNREADABLE_WHEEL = "Could not build a wheel from this source: the build left an unreadable wheel."
_NOT_A_WHEEL = (
    "Could not build a wheel from this source: the build left a link or a special file, "
    "not a wheel."
)


def _build_ids() -> tuple[int, int]:
    # pwd exists only on POSIX; the manager is also imported on developer machines.
    try:
        import pwd
    except ImportError:
        return _FALLBACK_BUILD_ID, _FALLBACK_BUILD_ID
    try:
        entry = pwd.getpwnam(BUILD_USER)
    except KeyError:
        return _FALLBACK_BUILD_ID, _FALLBACK_BUILD_ID
    return entry.pw_uid, entry.pw_gid


BUILD_UID, BUILD_GID = _build_ids()

_set_up = False


class BuildSandboxUnavailableError(Exception):
    """The kernel cannot confine a build, or the paths it must not read are within reach."""


# The scheduler already awaits one build before the next; this keeps the invariant the
# single build uid relies on from depending on that.
one_build_at_a_time = asyncio.Lock()


@dataclass(frozen=True)
class BuildWorkspace:
    """The directories one build owns. Only `root` belongs to root."""

    root: Path

    @property
    def source(self) -> Path:
        return self.root / "source"

    @property
    def output(self) -> Path:
        return self.root / "out"

    @property
    def cache(self) -> Path:
        return self.root / "uv-cache"

    @property
    def home(self) -> Path:
        return self.root / "home"

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    @property
    def build_owned(self) -> tuple[Path, ...]:
        return (self.source, self.output, self.cache, self.home, self.tmp)


def runs_as_root() -> bool:
    """Whether the manager can, and so must, run builds as the build user."""
    return hasattr(os, "geteuid") and os.geteuid() == 0


def is_isolated() -> bool:
    """Whether builds run as the build user in the sandbox `set_up` completed."""
    return runs_as_root() and _set_up


def set_up(venvs_dir: Path) -> None:
    """Check builds can be confined, install the egress firewall, give up CAP_NET_ADMIN.

    Runs a blocking subprocess: called once from startup, as root, on the thread that
    later starts the builds and before any other thread exists, because the capability
    is dropped from the calling thread only and the drop fails while another thread
    still holds it. CAP_NET_ADMIN is dropped whichever step fails, so a manager whose
    sandbox is broken does not hand it to the root children it starts. Builds stay
    refused unless every step succeeds. A second call fails: the capability the
    firewall needs is gone.

    Raises:
        BuildSandboxUnavailableError: The kernel's Landlock is missing or too old, or
            `venvs_dir` or the shared uv cache lies beneath a path builds may read.
        EgressFirewallUnavailableError: iptables is missing, the container lacks
            CAP_NET_ADMIN, or the kernel lacks the owner match.
        CapabilityDropError: CAP_NET_ADMIN could not be dropped for good, so a root
            child could still remove the firewall. Raised in place of any error a step
            raised, expected or not, which it carries as its context: it is the one the
            manager cannot run with. Any other error means the drop succeeded.
    """
    global _set_up

    try:
        _require_landlock()
        _require_out_of_reach(venvs_dir)
        _install_firewall()
    finally:
        capabilities.drop_for_good(capabilities.CAP_NET_ADMIN)
    _set_up = True


def _install_firewall() -> None:
    restore(
        "iptables-restore",
        build_ipv4_rules(
            uid=BUILD_UID,
            chain=_CHAIN,
            nameservers=read_ipv4_nameservers(RESOLV_CONF_PATH),
            # Loopback is closed but for DNS to its resolver (Docker's 127.0.0.11), which
            # keeps a build off the manager's unauthenticated API: uvicorn listens on
            # 0.0.0.0, so it answers on every loopback address, 127.0.0.11 included.
            open_loopback=False,
            allowed_endpoints=(),
            block_internet=False,
        ),
    )
    if _IF_INET6_PATH.exists():
        restore("ip6tables-restore", build_ipv6_rules(uid=BUILD_UID, allow_loopback=False))


def _require_landlock() -> None:
    # Imported here: the binding loads libc at import, which a developer's Windows
    # machine, importing the manager without ever running a build as root, has not got.
    from common import landlock

    abi = landlock.abi_version()
    if abi < _MIN_LANDLOCK_ABI:
        raise BuildSandboxUnavailableError(
            f"Landlock ABI {abi} cannot confine a build (needs ABI {_MIN_LANDLOCK_ABI}+, "
            "kernel 5.19+)."
        )


def _require_out_of_reach(venvs_dir: Path) -> None:
    # The jail is an allowlist of system paths. A venvs directory or uv cache configured
    # beneath one of them would be readable to every build, so it refuses them all.
    shared_cache = os.environ.get("UV_CACHE_DIR")
    guarded = [venvs_dir, *([Path(shared_cache)] if shared_cache else [])]
    reachable = (*_READ_EXEC_PATHS, *_READ_ONLY_PATHS, *_READ_WRITE_DEVICES)
    for path in guarded:
        resolved = path.resolve()
        for allowed in reachable:
            if resolved.is_relative_to(Path(allowed).resolve()):
                raise BuildSandboxUnavailableError(
                    f"{path} lies beneath {allowed}, which every build may read."
                )


def spawn_kwargs() -> dict[str, object]:
    """Subprocess kwargs that run a child as the build user, or none when not root."""
    if not runs_as_root():
        return {}
    return {"user": BUILD_UID, "group": BUILD_GID, "extra_groups": []}


def launcher(workspace: BuildWorkspace) -> tuple[str, ...]:
    """The command uv is run under to confine it to `workspace`, or none when not root.

    The command applies the build's Landlock jail to itself and then execs the command
    that follows it; it must run as the build user (`spawn_kwargs`).
    """
    if not runs_as_root():
        return ()
    jail = {
        "read_write": [
            *(str(directory) for directory in workspace.build_owned),
            *_READ_WRITE_DEVICES,
        ],
        "read_only": list(_READ_ONLY_PATHS),
        "read_exec": list(_READ_EXEC_PATHS),
    }
    return (
        sys.executable,
        "-I",
        "-c",
        _CONFINE_AND_EXEC_SCRIPT,
        str(_SANDBOX_ROOT),
        json.dumps(jail),
    )


def prepare_workspace(source_dir: Path) -> BuildWorkspace:
    """Create a build's workspace holding a copy of `source_dir`, owned by the build user.

    The source is copied rather than handed over in place: it sits in the caller's
    root-only temporary directory. Symlinks are copied as links, so a link the archive
    carries is never followed by root.
    """
    workspace = BuildWorkspace(Path(tempfile.mkdtemp(prefix="source-build-")))
    try:
        # Traversable but not listable: the build user reaches its own directories,
        # and cannot rename or replace them.
        workspace.root.chmod(0o711)
        shutil.copytree(source_dir, workspace.source, symlinks=True)
        for directory in (workspace.output, workspace.cache, workspace.home, workspace.tmp):
            directory.mkdir()
        if runs_as_root():
            for directory in workspace.build_owned:
                _hand_over(directory)
    except BaseException:
        shutil.rmtree(workspace.root, ignore_errors=True)
        raise
    return workspace


def _hand_over(directory: Path) -> None:
    for parent, directory_names, file_names in os.walk(directory, topdown=False):
        for name in (*directory_names, *file_names):
            os.lchown(os.path.join(parent, name), BUILD_UID, BUILD_GID)
    os.lchown(directory, BUILD_UID, BUILD_GID)


async def collect_wheel(workspace: BuildWorkspace, output_dir: Path) -> Path:
    """Copy the single wheel the build left in its workspace into `output_dir`.

    As root, the build user's leftover processes are killed first and the wheel is then
    read by the build user, who owns it, and streamed into a file root opened: root never
    opens a path in the build's directories, and holds no capability that could read a
    file there it does not own. Not as root, the same script reads it as the current user.

    Raises:
        EnvironmentBuildError: The build left no wheel or several, an unreadable one, or
            a link or a special file in its place.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    # Hidden, so it never shares a name with the wheel (`_accepted_wheel_name`).
    descriptor, partial = tempfile.mkstemp(prefix=".", suffix=".partial", dir=output_dir)
    try:
        with os.fdopen(descriptor, "wb") as target:
            script = _HAND_OVER_WHEEL_SCRIPT
            if runs_as_root():
                script = _KILL_LEFTOVERS + script
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                "-c",
                script,
                str(workspace.output),
                # Empty: nothing of the build may read this process's environment.
                env={},
                cwd="/",
                stdin=asyncio.subprocess.DEVNULL,
                stdout=target,
                stderr=asyncio.subprocess.PIPE,
                **spawn_kwargs(),
            )
            _, verdict = await process.communicate()
        destination = output_dir / _accepted_wheel_name(process.returncode, verdict)
        # A link, not a rename: it fails rather than replace a file already there.
        os.link(partial, destination)
    finally:
        os.unlink(partial)
    return destination


def _accepted_wheel_name(returncode: int | None, verdict: bytes) -> str:
    try:
        outcome = json.loads(verdict) if returncode == 0 else None
    except ValueError:
        outcome = None
    if not isinstance(outcome, dict):
        logger.error(
            "Handing over a built wheel failed ({}): {}",
            returncode,
            verdict.decode(errors="replace"),
        )
        raise EnvironmentBuildError(_UNREADABLE_WHEEL)
    if "wheels" in outcome:
        raise EnvironmentBuildError(
            f"The build produced {outcome['wheels']} wheels, expected exactly one."
        )
    if outcome.get("refused") == "not a regular file":
        raise EnvironmentBuildError(_NOT_A_WHEEL)
    if outcome.get("refused") == "unreadable":
        raise EnvironmentBuildError(_UNREADABLE_WHEEL)
    name = outcome.get("wheel")
    # The build chose the name: it becomes a path of root's only as a plain file name.
    if (
        not isinstance(name, str)
        or not name.endswith(".whl")
        or name.startswith(".")
        or os.path.basename(name) != name
        or "\\" in name
        or "\x00" in name
    ):
        raise EnvironmentBuildError(_UNREADABLE_WHEEL)
    return name


async def discard_workspace(workspace: BuildWorkspace) -> None:
    """Kill whatever the build user still runs, then remove the build's workspace.

    A backend can fork a daemon that outlives `uv build` and keeps running as the build
    user, so the kill comes first, also after a failed build. It runs as the build user
    itself, which needs no CAP_KILL and cannot reach any other uid's process.
    """
    if runs_as_root():
        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-I",
            "-c",
            _KILL_LEFTOVERS + _EMPTY_WORKSPACE_SCRIPT,
            *(str(directory) for directory in workspace.build_owned),
            # Empty: the build user's leftovers could read this process's environment.
            env={},
            cwd="/",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
            **spawn_kwargs(),
        )
        _, error = await process.communicate()
        if process.returncode != 0:
            logger.error(
                "Cleaning up after a source build failed ({}): {}",
                process.returncode,
                (error or b"").decode(errors="replace"),
            )
    await asyncio.to_thread(shutil.rmtree, workspace.root, ignore_errors=True)
    if workspace.root.exists():
        logger.error("Could not remove the source build workspace {}", workspace.root)
