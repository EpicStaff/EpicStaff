"""ctypes binding that gives up a Linux capability for the rest of a process's life.

A root process that needs a capability only once (the manager's CAP_NET_ADMIN, to
install the source-build egress firewall at startup) must not pass it on to the root
children it starts later: those include build backends it does not trust, which could
otherwise flush the firewall the manager still believes is in place.

Capabilities are per thread, and `capset` changes only the calling thread's. So the
drop is made on the calling thread, then every thread of the process is checked through
/proc: a thread created earlier still holding the capability, and any child it starts,
would keep it, so that counts as a failed drop.

A dropped capability can still come back through `execve`: root's children get every
capability in the bounding set. Removing it from the bounding set needs CAP_SETPCAP,
which the containers do not hold, so the drop relies on `no_new_privs` instead, under
which `execve` never grants a capability its caller did not hold. Without it the drop
counts as failed.

No third-party dependency, like common/landlock.py: `capget`/`capset` are called
through libc with ctypes. Linux only.
"""

import ctypes
import os
from pathlib import Path

__all__ = ["CAP_NET_ADMIN", "CapabilityDropError", "drop_for_good"]

CAP_NET_ADMIN = 12

# The 64-bit capability interface: two 32-bit words per set.
_LINUX_CAPABILITY_VERSION_3 = 0x20080522
_CAPABILITY_WORDS = 2

_TASKS_DIR = Path("/proc/self/task")
# The per-thread sets a capability is held or inherited through.
_HELD_SETS = ("CapInh", "CapPrm", "CapEff", "CapAmb")


class CapabilityDropError(Exception):
    """A capability could not be dropped, or some thread could still hold or regain it."""


class _CapabilityHeader(ctypes.Structure):
    _fields_ = [("version", ctypes.c_uint32), ("pid", ctypes.c_int)]


class _CapabilityData(ctypes.Structure):
    _fields_ = [
        ("effective", ctypes.c_uint32),
        ("permitted", ctypes.c_uint32),
        ("inheritable", ctypes.c_uint32),
    ]


def drop_for_good(capability: int) -> None:
    """Drop `capability` from the calling thread, then prove no thread can use it again.

    Clears it from the calling thread's effective, permitted and inheritable sets (which
    also clears it from the ambient set). Call it from the thread that starts the
    process's children, before any other thread exists, or the check below fails.

    Raises:
        CapabilityDropError: `capset` failed, a thread of this process still holds the
            capability, `execve` could grant it back (still in the bounding set and
            `no_new_privs` off), or the check itself failed (libc or /proc unreadable).
    """
    try:
        _clear_on_calling_thread(capability)
        _require_gone_from_every_thread(capability)
    except CapabilityDropError:
        raise
    except Exception as error:
        # Broad on purpose: callers treat every other error as "dropped, but something
        # else failed" and keep running, so a drop that could not be proven, for any
        # reason, must surface as this error.
        raise CapabilityDropError(
            f"Could not prove capability {capability} dropped: {error!r}"
        ) from error


def _clear_on_calling_thread(capability: int) -> None:
    libc = ctypes.CDLL(None, use_errno=True)
    header = _CapabilityHeader(_LINUX_CAPABILITY_VERSION_3, 0)
    data = (_CapabilityData * _CAPABILITY_WORDS)()
    if libc.capget(ctypes.byref(header), data) != 0:
        errno = ctypes.get_errno()
        raise CapabilityDropError(f"capget failed: {os.strerror(errno)}")

    word, bit = divmod(capability, 32)
    keep = ~(1 << bit) & 0xFFFFFFFF
    data[word].effective &= keep
    data[word].permitted &= keep
    data[word].inheritable &= keep
    if libc.capset(ctypes.byref(header), data) != 0:
        errno = ctypes.get_errno()
        raise CapabilityDropError(f"capset failed: {os.strerror(errno)}")


def _require_gone_from_every_thread(capability: int) -> None:
    mask = 1 << capability
    try:
        thread_ids = os.listdir(_TASKS_DIR)
    except OSError as error:
        raise CapabilityDropError(f"Cannot list this process's threads: {error}") from error

    for thread_id in thread_ids:
        status = _read_status(_TASKS_DIR / thread_id / "status")
        if status is None:
            # The thread exited between the listing and the read.
            continue
        holding = [name for name in _HELD_SETS if int(status.get(name, "0"), 16) & mask]
        if holding:
            raise CapabilityDropError(
                f"Thread {thread_id} still holds capability {capability} ({', '.join(holding)})."
            )
        regainable = int(status["CapBnd"], 16) & mask and status.get("NoNewPrivs") != "1"
        if regainable:
            raise CapabilityDropError(
                f"Capability {capability} is still in thread {thread_id}'s bounding set "
                "and no_new_privs is off, so a root child would get it back on execve."
            )


def _read_status(path: Path) -> dict[str, str] | None:
    try:
        content = path.read_text()
    except FileNotFoundError:
        return None
    fields: dict[str, str] = {}
    for line in content.splitlines():
        name, separator, value = line.partition(":")
        if separator:
            fields[name] = value.strip()
    return fields
