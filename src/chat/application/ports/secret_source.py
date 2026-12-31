import abc

from .flow_runner import CallerCredentials


class AbstractSecretSource(abc.ABC):
    """EpicStaff's organization secrets, handed over only for a user who may use them."""

    @abc.abstractmethod
    async def sealed_value(self, caller: CallerCredentials, secret_id: int) -> str:
        """The secret's value, encrypted for the way between services; never in the clear.

        Raises:
            InvalidTokenError: The caller's token is no longer valid.
            SecretUseForbiddenError: The caller may not use the org's secrets.
            UnknownSecretError: The caller's org has no such secret.
            UpstreamUnavailableError: EpicStaff gave no usable answer.
        """
