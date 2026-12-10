"""Check a market's files under hard limits, in a process of its own; run by IsolatedMarketCheck.

Started as `python -I market_check_child.py <cpu seconds> <memory bytes>` with only PATH and
LANG in its environment: `-I` leaves this directory, the working directory and every PYTHON*
variable off `sys.path`, so only the standard library and the installed packages
(`epicstaff_plugin`) can be imported, never django_app or its settings, and no secret is in
reach. It sets its own limits before it reads any input; the parent cannot set them
(`preexec_fn` is unsafe in its threaded process).

Input on stdin: one JSON line `{"keys": [<public key text>], "files": [{"kind", "raw",
"signature"}]}` naming each file's kind and its two lengths, then the bytes of each file and its
signature in that order. Output on stdout: one line naming each file's kind as its check
starts, so the parent can say which file went over a limit. Nothing else is reported: the
parent reads only how this process ended and then checks the same bytes itself, so a result
from here is never trusted.

Exit status: 0 when every check finished, whether the files were accepted or refused (the
parent's own check says which); 3 when memory ran out; 2 when the input does not follow the
framing above (a bug in the parent); 4 when the system refused to set a limit, before any input
is read, so no file is ever checked without every limit in force. Linux sets them all; macOS
refuses a 1 GiB address-space limit, so the check works only on a Linux host. Over the CPU
limit, the kernel ends it with SIGXCPU.
"""

import json
import os
import resource
import sys

from epicstaff_plugin.contracts.market import (
    MARKET_FILE_KINDS,
    MARKET_FILES,
    MAX_MARKET_SIGNATURE_BYTES,
    MAX_SIGNING_KEYS,
)
from epicstaff_plugin.market_signing import read_market_file
from epicstaff_plugin.signing import PublicKey, SignatureFormatError

EXIT_BAD_INPUT = 2
EXIT_OUT_OF_MEMORY = 3
EXIT_LIMITS_REFUSED = 4
# The header lists at most three files and the source's pinned keys (56 characters each).
MAX_HEADER_BYTES = 16 * 1024
# A source pins the keys market.json lists, at most MAX_SIGNING_KEYS of them; a key rotation
# keeps the old ones for a while, so allow a few times that.
MAX_PINNED_KEYS = 4 * MAX_SIGNING_KEYS
OPEN_FILES_LIMIT = 16


class BadInputError(Exception):
    """The parent's input does not follow the framing."""


def set_limits(cpu_seconds: int, memory_bytes: int) -> None:
    # The hard CPU limit one second above the soft one: SIGXCPU at the soft limit ends this
    # process (nothing here handles it); SIGKILL at the hard one if it somehow does not.
    resource.setrlimit(resource.RLIMIT_CPU, (cpu_seconds, cpu_seconds + 1))
    resource.setrlimit(resource.RLIMIT_AS, (memory_bytes, memory_bytes))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (OPEN_FILES_LIMIT, OPEN_FILES_LIMIT))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def read_exactly(stream, length: int) -> bytes:
    data = stream.read(length)
    if len(data) != length:
        raise BadInputError(f"expected {length} bytes, got {len(data)}")
    return data


def read_input(stream) -> tuple[list[PublicKey], list[tuple[str, bytes, bytes]]]:
    header_line = stream.readline(MAX_HEADER_BYTES + 1)
    if len(header_line) > MAX_HEADER_BYTES or not header_line.endswith(b"\n"):
        raise BadInputError("the header line is missing or too long")
    try:
        header = json.loads(header_line)
        key_texts = header["keys"]
        file_entries = header["files"]
    except (ValueError, KeyError, TypeError):
        raise BadInputError("the header is not the expected JSON object") from None
    if not isinstance(key_texts, list) or len(key_texts) > MAX_PINNED_KEYS:
        raise BadInputError("the keys are not a short list")
    if not isinstance(file_entries, list) or len(file_entries) > len(MARKET_FILE_KINDS):
        raise BadInputError("the files are not a short list")
    try:
        keys = [PublicKey.from_text(text) for text in key_texts]
    except (SignatureFormatError, TypeError, AttributeError):
        raise BadInputError("a key is not a minisign public key") from None
    lengths = []
    for entry in file_entries:
        if not isinstance(entry, dict):
            raise BadInputError("a file entry is not an object")
        kind, raw_length, signature_length = (
            entry.get("kind"),
            entry.get("raw"),
            entry.get("signature"),
        )
        if kind not in MARKET_FILE_KINDS:
            raise BadInputError("a file entry names no market file")
        # Lengths are checked against the caps before anything is read: a length beyond them
        # never makes this process allocate it.
        for length, cap in (
            (raw_length, MARKET_FILES[kind].max_bytes),
            (signature_length, MAX_MARKET_SIGNATURE_BYTES),
        ):
            if type(length) is not int or not 0 <= length <= cap:
                raise BadInputError(f"a length of {kind} is not within its cap")
        lengths.append((kind, raw_length, signature_length))
    files = [
        (kind, read_exactly(stream, raw_length), read_exactly(stream, signature_length))
        for kind, raw_length, signature_length in lengths
    ]
    if stream.read(1):
        raise BadInputError("more input than the header announced")
    return keys, files


def check_files(keys: list[PublicKey], files: list[tuple[str, bytes, bytes]], progress) -> None:
    for kind, raw, signature in files:
        progress.write(f"{kind}\n".encode("ascii"))
        progress.flush()
        try:
            read_market_file(kind, raw, signature, keys)
        except MemoryError:
            raise
        except Exception:
            # A refusal (MarketFileError) or an error the reader did not expect: either way the
            # parent's own check of the same bytes reports it, with its traceback in the
            # parent's log. The cost is all this process measures, and it has finished.
            return


def main(arguments: list[str]) -> int:
    try:
        cpu_seconds, memory_bytes = (int(argument) for argument in arguments)
    except ValueError:
        return EXIT_BAD_INPUT
    try:
        set_limits(cpu_seconds, memory_bytes)
    except (ValueError, OSError):
        return EXIT_LIMITS_REFUSED
    try:
        keys, files = read_input(sys.stdin.buffer)
        check_files(keys, files, sys.stdout.buffer)
    except BadInputError:
        return EXIT_BAD_INPUT
    except MemoryError:
        return EXIT_OUT_OF_MEMORY
    return 0


if __name__ == "__main__":
    # os._exit: no interpreter teardown, which can itself need memory after a MemoryError.
    status = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(status)
