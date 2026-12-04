"""Decryption of the secret values django_app seals with the transport key.

The transport key opens values only while they travel from django_app to this service; the
values stored in the database are sealed under django_app's own at-rest key, with a
different HKDF info, so a copied key cannot cross from one domain into the other.
"""

import re
from collections.abc import Callable

from foundation.cryptographer import AbstractCryptographer

# Wire contract with django_app's utils/secret_marker.py (the producer): keep byte-identical.
SECRET_MARKER_RE = re.compile(
    r"epicstaff_secret\(\s*((?!epicstaff_secret\()[^)\s](?:(?:(?!epicstaff_secret\()[^)])*[^)\s])?)\s*\)"
)


def decrypt_header_markers(
    headers: dict | None,
    cryptographer: AbstractCryptographer,
    *,
    register_secret: Callable[[str], None],
) -> dict | None:
    """Return `headers` with `epicstaff_secret(<ciphertext>)` markers replaced by plaintext.

    Returns a new dict; the input is never modified. None and an empty dict are returned
    as is, and non-str values are kept unchanged.

    Args:
        register_secret: Called with each plaintext a marker opens to (the run's
            `Emitter.register_secret`), so the run can keep it out of what it publishes.

    Raises:
        DecryptDataError: A marker holds a value the cryptographer cannot decrypt.
    """
    if not headers:
        return headers

    def open_marker(match: re.Match) -> str:
        plaintext = cryptographer.decrypt(match.group(1))
        register_secret(plaintext)
        return plaintext

    return {
        key: SECRET_MARKER_RE.sub(open_marker, value) if isinstance(value, str) else value
        for key, value in headers.items()
    }
