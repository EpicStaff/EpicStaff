import asyncio
import socket

from application.ports import AbstractHostResolver


class AsyncioHostResolver(AbstractHostResolver):
    """The system resolver (getaddrinfo, in the loop's thread pool), as the HTTP client would use it."""

    async def resolve(self, host: str) -> list[str]:
        try:
            answers = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
        except UnicodeError as error:
            # A name IDNA cannot encode reaches no host at all.
            raise socket.gaierror(socket.EAI_NONAME, "Name cannot be encoded") from error
        # A dict keeps the resolver's order and drops the repeats of each address family.
        return list(dict.fromkeys(str(sockaddr[0]) for *_, sockaddr in answers))
