from django.conf import settings
from foundation.cryptographer import FernetRotatedCryptographer

_HKDF_INFO = b"epicstaff.session-checkpoints.v1"


class CheckpointCipher:
    """Encrypts the checkpoint of a paused session at rest.

    Its own cryptographer, not `SecretEncryption`: that one caps input at 8 KB, a
    checkpoint holds the whole run state. Same master key and previous keys, a different
    HKDF info, so a checkpoint and a secret never share a derived key.
    """

    def _cryptographer(self) -> FernetRotatedCryptographer:
        # Built per call: the size limit is a setting tests change.
        return FernetRotatedCryptographer(
            settings.SECRETS_ENCRYPTION_KEY,
            settings.SECRETS_ENCRYPTION_PREVIOUS_KEYS,
            hkdf_info=_HKDF_INFO,
            max_data_size=settings.SESSION_CHECKPOINT_MAX_BYTES,
        )

    def encrypt(self, checkpoint: str) -> str:
        return self._cryptographer().encrypt(checkpoint)

    def decrypt(self, encrypted_checkpoint: str) -> str:
        return self._cryptographer().decrypt(encrypted_checkpoint)
