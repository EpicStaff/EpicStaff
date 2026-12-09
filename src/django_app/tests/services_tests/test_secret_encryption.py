import pytest
from tables.models import Secret
from tables.services.secrets import (
    MAX_TEXT_BYTES,
    SecretDecryptionError,
    SecretTooLargeError,
    secret_encryption,
)


@pytest.mark.parametrize("text", ["sk-live-abc123", "pässwörd-日本語-🔑"], ids=["ascii", "unicode"])
def test_decrypt_encrypt_roundtrip(text):
    sealed = secret_encryption.encrypt(text=text)
    assert secret_encryption.decrypt(encryptedtext=sealed.encryptedtext) == text


def test_encryptedtext_hides_the_text_and_differs_per_call():
    first = secret_encryption.encrypt(text="super-secret-token-value")
    second = secret_encryption.encrypt(text="super-secret-token-value")

    assert "super-secret-token-value" not in first.encryptedtext
    assert first.encryptedtext != second.encryptedtext


def test_decrypt_rejects_tampered_encryptedtext():
    sealed = secret_encryption.encrypt(text="tamper-me")
    tampered = list(sealed.encryptedtext)
    middle = len(tampered) // 2
    tampered[middle] = "A" if tampered[middle] != "A" else "B"
    with pytest.raises(SecretDecryptionError):
        secret_encryption.decrypt(encryptedtext="".join(tampered))


def test_encrypt_at_max_text_fits_column():
    text = "a" * MAX_TEXT_BYTES
    sealed = secret_encryption.encrypt(text=text)
    max_length = Secret._meta.get_field("value").max_length
    assert len(sealed.encryptedtext) <= max_length


def test_encrypt_above_max_text_is_refused_by_its_encoded_size():
    # 4097 characters, 8194 bytes: the limit counts bytes.
    with pytest.raises(SecretTooLargeError):
        secret_encryption.encrypt(text="\u00e9" * 4097)


@pytest.mark.parametrize(
    ("text", "tail"),
    [
        ("123456789", "6789"),
        ("12345678", ""),
    ],
)
def test_tail_shows_the_last_four_characters_from_nine_on(text, tail):
    assert secret_encryption.encrypt(text=text).tail == tail
