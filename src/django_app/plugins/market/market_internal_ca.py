"""A market source's own CA certificates: what a SuperAdmin may store, and what the API shows.

A market on the internal network often has a certificate from the company's own CA. Its source
may carry that CA's certificates, trusted on top of the public roots for that source's
connections alone (`MarketNetworkAccess.ssl_context`). Only CA certificates are accepted, in
PEM, a few at most: a private key or any other PEM block is refused, so a pasted key is never
stored.
"""

import datetime
import re
from dataclasses import dataclass

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization

MAX_CA_CERTIFICATES_BYTES = 64 * 1024
MAX_CA_CERTIFICATES = 10
_PEM_BLOCK = re.compile(
    r"-----BEGIN (?P<label>[A-Z0-9 ]+)-----(?P<body>.*?)-----END (?P=label)-----", re.DOTALL
)
_CERTIFICATE_LABEL = "CERTIFICATE"


class CaCertificatesError(ValueError):
    """The text is not a PEM bundle of CA certificates EpicStaff accepts; the message says why
    and never repeats the text."""


@dataclass(frozen=True)
class CaCertificateFacts:
    """What the API shows of a stored CA certificate: never the PEM itself."""

    fingerprint_sha256: str
    subject: str
    expires_at: datetime.datetime


def parse_ca_certificates(text: str) -> str:
    """Return `text` as the bundle to store: each CA certificate in PEM, in the order given.

    Raises:
        CaCertificatesError: The text is over `MAX_CA_CERTIFICATES_BYTES`, holds no
            certificate, more than `MAX_CA_CERTIFICATES`, anything besides PEM certificates
            (a private key above all), a certificate that does not parse, one that is not a CA
            (basicConstraints CA:TRUE), or one that has expired or is not valid yet.
    """
    if len(text.encode("utf-8")) > MAX_CA_CERTIFICATES_BYTES:
        raise CaCertificatesError(
            f"The CA certificates are longer than {MAX_CA_CERTIFICATES_BYTES // 1024} KiB."
        )
    blocks = list(_PEM_BLOCK.finditer(text))
    if _PEM_BLOCK.sub("", text).strip():
        raise CaCertificatesError(
            "The CA certificates must be PEM blocks only (-----BEGIN CERTIFICATE----- ... "
            "-----END CERTIFICATE-----), with nothing else around them."
        )
    if not blocks:
        raise CaCertificatesError("No PEM certificate was given.")
    for block in blocks:
        if block["label"] != _CERTIFICATE_LABEL:
            raise CaCertificatesError(_not_a_certificate(block["label"]))
    if len(blocks) > MAX_CA_CERTIFICATES:
        raise CaCertificatesError(
            f"{len(blocks)} certificates were given; a source keeps at most {MAX_CA_CERTIFICATES}."
        )
    now = datetime.datetime.now(datetime.UTC)
    certificates = [
        _ca_certificate(block.group(0), position, now)
        for position, block in enumerate(blocks, start=1)
    ]
    return "".join(
        certificate.public_bytes(serialization.Encoding.PEM).decode("ascii")
        for certificate in certificates
    )


def ca_certificate_facts(stored: str | None) -> list[CaCertificateFacts]:
    """The fingerprint, subject and expiry of each certificate in a stored bundle."""
    if not stored:
        return []
    return [
        CaCertificateFacts(
            fingerprint_sha256=certificate.fingerprint(hashes.SHA256()).hex(),
            subject=certificate.subject.rfc4514_string(),
            expires_at=certificate.not_valid_after_utc,
        )
        for certificate in x509.load_pem_x509_certificates(stored.encode("ascii"))
    ]


def _not_a_certificate(label: str) -> str:
    if "PRIVATE KEY" in label:
        return (
            "The text holds a private key. Never paste a private key: give only the CA "
            "certificates."
        )
    return f"The text holds a {label} block; give only CA certificates."


def _ca_certificate(pem: str, position: int, now: datetime.datetime) -> x509.Certificate:
    try:
        certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise CaCertificatesError(
            f"Certificate {position} is not a valid X.509 certificate."
        ) from None
    try:
        constraints = certificate.extensions.get_extension_for_class(x509.BasicConstraints).value
    except x509.ExtensionNotFound:
        constraints = None
    except ValueError:
        raise CaCertificatesError(f"Certificate {position} has malformed extensions.") from None
    if constraints is None or not constraints.ca:
        raise CaCertificatesError(
            f"Certificate {position} ({certificate.subject.rfc4514_string()}) is not a CA "
            "certificate (basicConstraints CA:TRUE); give the CA that issued the market's "
            "certificate, not the market's certificate itself."
        )
    if certificate.not_valid_before_utc > now:
        raise CaCertificatesError(
            f"Certificate {position} ({certificate.subject.rfc4514_string()}) is not valid until "
            f"{certificate.not_valid_before_utc.isoformat()}."
        )
    if certificate.not_valid_after_utc <= now:
        raise CaCertificatesError(
            f"Certificate {position} ({certificate.subject.rfc4514_string()}) expired on "
            f"{certificate.not_valid_after_utc.isoformat()}."
        )
    return certificate
