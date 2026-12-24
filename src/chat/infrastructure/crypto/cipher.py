from application.ports import AbstractCipher
from domain.errors import UndecryptableError
from foundation.cryptographer import DecryptDataError, FernetRotatedCryptographer

# Domain separation for the key derivation: the chat's ciphertexts are no other service's, even
# if an operator gives two services the same encryption key.
HKDF_INFO = b"epicstaff-chat-bot-key"


class FernetCipher(AbstractCipher):
    """Fernet under CHAT_ENCRYPTION_KEY alone.

    No older key decrypts: what it encrypts are the desks' bot keys, which the desks re-issue, so
    a replaced encryption key leaves them unreadable until each desk issues a new one.
    """

    def __init__(self, key: str):
        self._cryptographer = FernetRotatedCryptographer(key, hkdf_info=HKDF_INFO)

    def encrypt(self, plaintext: str) -> str:
        return self._cryptographer.encrypt(plaintext)

    def decrypt(self, ciphertext: str) -> str:
        try:
            return self._cryptographer.decrypt(ciphertext)
        except DecryptDataError as error:
            raise UndecryptableError() from error
