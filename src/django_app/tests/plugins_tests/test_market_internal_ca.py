"""A market source's own CA certificates: only unexpired CA certificates in PEM, ten at most and 64
KiB at most; a private key or any other text is refused, and what is shown is each certificate's
fingerprint, subject and expiry."""

import hashlib

import pytest
from cryptography.hazmat.primitives import serialization
from plugins.market.market_internal_ca import CaCertificatesError, ca_certificate_facts, parse_ca_certificates

from tests.plugins_tests.tls_certificates import CertificateAuthority


@pytest.fixture(scope="module")
def company_ca():
    return CertificateAuthority("Company root CA")


@pytest.fixture(scope="module")
def second_ca():
    return CertificateAuthority("Company issuing CA")


def _refusal(text) -> str:
    with pytest.raises(CaCertificatesError) as raised:
        parse_ca_certificates(text)
    return str(raised.value)


def test_a_bundle_of_ca_certificates_is_kept_in_order_and_shown_by_fingerprint_subject_and_expiry(
    company_ca, second_ca
):
    stored = parse_ca_certificates("\n" + company_ca.pem.decode() + "\r\n\n" + second_ca.pem.decode())

    facts = ca_certificate_facts(stored)

    assert [fact.subject for fact in facts] == ["CN=Company root CA", "CN=Company issuing CA"]
    assert facts[0].fingerprint_sha256 == hashlib.sha256(
        company_ca.certificate.public_bytes(serialization.Encoding.DER)
    ).hexdigest()
    assert facts[0].expires_at == company_ca.certificate.not_valid_after_utc


def test_nothing_stored_shows_no_certificate():
    assert ca_certificate_facts(None) == []


def test_a_certificate_that_is_not_a_ca_is_refused(company_ca):
    server = company_ca.issue("market.internal.example").pem.decode()

    assert _refusal(server).startswith(
        "Certificate 1 (CN=market.internal.example) is not a CA certificate (basicConstraints CA:TRUE)"
    )


def test_a_certificate_marked_ca_false_is_refused():
    assert "is not a CA certificate" in _refusal(CertificateAuthority("Not a CA", ca=False).pem.decode())


def test_an_expired_ca_certificate_is_refused(company_ca):
    expired = CertificateAuthority("Old CA", expired=True).pem.decode()

    message = _refusal(company_ca.pem.decode() + expired)

    assert message.startswith("Certificate 2 (CN=Old CA) expired on ")


def test_a_ca_certificate_not_valid_yet_is_refused():
    message = _refusal(CertificateAuthority("Future CA", not_yet_valid=True).pem.decode())

    assert message.startswith("Certificate 1 (CN=Future CA) is not valid until ")


@pytest.mark.parametrize("position", ["alone", "after a certificate"])
def test_a_private_key_is_refused_and_never_echoed(company_ca, position):
    key = company_ca.key_pem.decode()
    text = key if position == "alone" else company_ca.pem.decode() + key

    message = _refusal(text)

    assert message == "The text holds a private key. Never paste a private key: give only the CA certificates."
    assert key.splitlines()[1] not in message


def test_more_than_ten_certificates_are_refused(company_ca):
    assert _refusal(company_ca.pem.decode() * 11) == "11 certificates were given; a source keeps at most 10."


def test_ten_certificates_are_accepted(company_ca):
    assert len(ca_certificate_facts(parse_ca_certificates(company_ca.pem.decode() * 10))) == 10


def test_text_over_64_kib_is_refused_before_it_is_parsed():
    assert _refusal("A" * (64 * 1024 + 1)) == "The CA certificates are longer than 64 KiB."


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "No PEM certificate was given."),
        ("   \n", "No PEM certificate was given."),
        ("not a certificate", "The CA certificates must be PEM blocks only"),
        ("-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----\n", "The text holds a PUBLIC KEY block"),
        ("-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n", "Certificate 1 is not a valid X.509 certificate."),
    ],
)
def test_anything_but_pem_certificates_is_refused(text, message):
    assert _refusal(text).startswith(message)


def test_text_around_the_certificates_is_refused(company_ca):
    assert _refusal("my CA:\n" + company_ca.pem.decode()).startswith("The CA certificates must be PEM blocks only")
