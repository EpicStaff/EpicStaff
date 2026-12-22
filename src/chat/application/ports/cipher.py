import abc


class AbstractCipher(abc.ABC):
    """Encryption at rest for the few secrets the chat database keeps (the desks' bot keys)."""

    @abc.abstractmethod
    def encrypt(self, plaintext: str) -> str:
        """The ciphertext of `plaintext`, under the current key."""

    @abc.abstractmethod
    def decrypt(self, ciphertext: str) -> str:
        """The plaintext of a value encrypted under the current key or a previous one.

        Raises:
            UndecryptableError: No key the service holds decrypts it, or it is corrupt.
        """
