from src.shared.models import BaseTunnelConfigData, DirectConfigData

from .tunnels.base import AbstractTunnelProvider
from .tunnels.direct_tunnel import DirectTunnel


class ProviderNotFoundError(ValueError):
    """Raised when the requested tunnel provider is not in the registry."""


def get_provider(config: BaseTunnelConfigData) -> AbstractTunnelProvider:
    """
    Factory function to get an instance of a tunnel provider.
    """
    if isinstance(config, DirectConfigData):
        return DirectTunnel()
    raise ProviderNotFoundError(f"No tunnel provider for type {type(config)}")
