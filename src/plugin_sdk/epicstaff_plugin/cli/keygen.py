"""`epicstaff-plugin keygen`: create a signing key pair in minisign's format."""

import os
import re
import shlex
from pathlib import Path
from typing import Any

from epicstaff_plugin.cli.human import key_values
from epicstaff_plugin.cli.output import FILE_EXISTS, Output, UsageError
from epicstaff_plugin.signing import generate_secret_key

SECRET_KEY_SUFFIX = ".key"
PUBLIC_KEY_SUFFIX = ".pub"
_NAME_CHARACTERS = re.compile(r"[^A-Za-z0-9._-]+")


def keygen(prefix: Path, output: Output) -> dict[str, Any]:
    """Write a new key pair; the key and where it is, the `data` of `--json` (never the secret).

    Raises:
        UsageError: Either file exists (`file_exists`): a key is never overwritten; or a file
            cannot be written (`usage`).
    """
    secret_path = prefix.with_name(prefix.name + SECRET_KEY_SUFFIX)
    public_path = prefix.with_name(prefix.name + PUBLIC_KEY_SUFFIX)
    for path in (secret_path, public_path):
        if path.exists():
            raise UsageError(
                f"{path} already exists; choose another --out prefix", error_code=FILE_EXISTS
            )
    secret_key = generate_secret_key()
    public_key = secret_key.public_key
    for path, text, mode in (
        (secret_path, secret_key.to_file_text(), 0o600),
        (public_path, public_key.to_file_text(), 0o644),
    ):
        try:
            _write_new_file(path, text, mode=mode)
        except FileExistsError:
            # Made between the check above and this write: still never overwritten.
            raise UsageError(
                f"{path} already exists; choose another --out prefix", error_code=FILE_EXISTS
            ) from None
        except OSError as error:
            raise UsageError(f"cannot write {path}: {error.strerror or error}") from None
    trusted_keys_entry = f"{_key_name(prefix)}:{public_key.to_text()}"
    style = output.style
    output.line(style.ok("created a signing key pair"))
    output.lines(
        key_values(
            [
                ("key id", public_key.display_id),
                ("fingerprint", public_key.fingerprint),
                ("secret key", f"{secret_path} (unencrypted; keep it private)"),
                ("public key", str(public_path)),
                ("trust entry", f"{trusted_keys_entry} (a PLUGINS_TRUSTED_SIGNING_KEYS entry)"),
            ],
            style,
        )
    )
    output.hint(
        f"epicstaff-plugin market dev keys register --key {shlex.quote(str(secret_path))} "
        f"--purpose production --label {shlex.quote(_key_name(prefix))}"
    )
    return {
        "key_id": public_key.display_id,
        "fingerprint": public_key.fingerprint,
        "public_key": public_key.to_text(),
        "secret_key_path": str(secret_path),
        "public_key_path": str(public_path),
        "trusted_keys_entry": trusted_keys_entry,
    }


def _write_new_file(path: Path, text: str, *, mode: int) -> None:
    # O_EXCL: never overwrite a key, and create the secret key with its final mode, so it is
    # never readable by others, not even for a moment.
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    with os.fdopen(descriptor, "w", encoding="ascii") as stream:
        stream.write(text)


def _key_name(prefix: Path) -> str:
    name = _NAME_CHARACTERS.sub("-", prefix.name).strip("-._")
    return name[:64] or "plugin-signing-key"
