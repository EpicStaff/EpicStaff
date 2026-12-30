import asyncio
import ipaddress
from collections.abc import Mapping

import httpx
from application.delivery_url import is_public_address
from application.ports import (
    AbstractDeliverySender,
    AbstractHostResolver,
    PushFailure,
    PushResponse,
)


class HttpDeliverySender(AbstractDeliverySender):
    """Pushes over httpx, to the address the bot's host was checked at.

    Each push resolves the host once and, unless private addresses are allowed, refuses it when
    any address is not public (`is_public_address`). The request then goes to the checked
    addresses in the resolver's order, the next one only when connecting to the one before
    failed, all within the one push time limit. The URL's host stays the `Host` header,
    the TLS SNI and the name the certificate is checked against: DNS gets no second answer
    between the check and the connect.

    No connection is kept alive: a pooled connection is matched by address alone, so it could
    carry one desk's push over a TLS session made for another desk's host on the same address.
    Proxies from the environment are not used, since a proxy would connect wherever it resolves
    the host to.
    """

    def __init__(
        self,
        resolver: AbstractHostResolver,
        *,
        timeout_seconds: float,
        allow_private: bool,
        transport: httpx.AsyncBaseTransport | None = None,
    ):
        self._resolver = resolver
        self._timeout = timeout_seconds
        self._allow_private = allow_private
        self._client = httpx.AsyncClient(
            transport=transport,
            timeout=timeout_seconds,
            follow_redirects=False,
            trust_env=False,
            limits=httpx.Limits(max_keepalive_connections=0),
        )

    async def send(self, url: str, body: bytes, headers: Mapping[str, str]) -> PushResponse:
        try:
            # httpx limits each phase (connect, write, read); this limits the whole push, DNS included.
            async with asyncio.timeout(self._timeout):
                return await self._send(url, body, headers)
        except (TimeoutError, httpx.TimeoutException):
            return PushResponse(None, PushFailure.TIMEOUT)
        # OSError: the host does not resolve.
        except (httpx.TransportError, OSError):
            return PushResponse(None, PushFailure.CONNECTION_ERROR)

    async def _send(self, url: str, body: bytes, headers: Mapping[str, str]) -> PushResponse:
        # Built from the URL as given, so `Host` names the bot's host, not the address.
        request = self._client.build_request("POST", url, content=body, headers=dict(headers))
        host = request.url.raw_host.decode("ascii")
        addresses = await self._checked_addresses(host)
        if addresses is None:
            return PushResponse(None, PushFailure.BLOCKED_ADDRESS)
        for address in addresses[:-1]:
            try:
                return await self._send_to(request, host, address)
            except httpx.ConnectError:
                # Nothing was sent: the next address gets the same push.
                continue
        return await self._send_to(request, host, addresses[-1])

    async def _send_to(self, request: httpx.Request, host: str, address: str) -> PushResponse:
        if address != host:
            request.url = request.url.copy_with(host=address)
            request.extensions["sni_hostname"] = host
        # Streamed and closed unread: only the status counts, and a bot's body could be any size.
        response = await self._client.send(request, stream=True)
        await response.aclose()
        return PushResponse(response.status_code)

    async def _checked_addresses(self, host: str) -> list[str] | None:
        """The addresses to connect to for `host`, in order; None when the deployment may not
        call it.

        Raises:
            OSError: The host does not resolve.
        """
        try:
            ipaddress.ip_address(host)
            addresses = [host]
        except ValueError:
            addresses = await self._resolver.resolve(host)
        if not addresses:
            raise OSError(f"{host} resolved to no address")
        if not self._allow_private and not all(map(is_public_address, addresses)):
            return None
        return addresses

    async def aclose(self) -> None:
        await self._client.aclose()
