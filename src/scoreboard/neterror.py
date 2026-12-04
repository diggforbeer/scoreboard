"""One readable line for a failed HTTP request (#317).

``requests`` puts the whole connection-pool repr, with an object address, into its message
(``HTTPSConnectionPool(host=..., port=443): Max retries exceeded ... NameResolutionError(...
object at 0x7f9b ...``), which is unreadable on the admin page's status card on a phone and
identical every time. The clients put this short cause on the card and log the full
exception text beside it.
"""

from __future__ import annotations

import socket
from urllib.parse import urlparse

import requests
from urllib3.exceptions import (
    ConnectTimeoutError,
    MaxRetryError,
    NameResolutionError,
    NewConnectionError,
    ReadTimeoutError,
)
from urllib3.exceptions import SSLError as Urllib3SSLError


def _causes(exc: BaseException | None) -> list[BaseException]:
    """``exc`` and everything under it: ``__cause__`` / ``__context__``, a urllib3
    ``MaxRetryError``'s ``reason``, and an exception passed as the first argument (how ``requests``
    wraps the urllib3 one)."""
    seen: list[BaseException] = []
    stack = [exc]
    while stack:
        current = stack.pop()
        if current is None or any(current is s for s in seen):
            continue
        seen.append(current)
        stack.append(current.__cause__)
        stack.append(current.__context__)
        if isinstance(current, MaxRetryError):
            stack.append(current.reason)
        stack.extend(a for a in current.args if isinstance(a, BaseException))
    return seen


def short_reason(exc: BaseException, url: str) -> str:
    """What went wrong, in one short line naming the host: ``DNS lookup failed for
    api-web.nhle.com``."""
    host = urlparse(url).hostname or url
    chain = _causes(exc)

    def has(*types: type) -> bool:
        return any(isinstance(c, types) for c in chain)

    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return f"{host} answered HTTP {exc.response.status_code}"
    if has(NameResolutionError, socket.gaierror):
        return f"DNS lookup failed for {host}"
    if has(ConnectionRefusedError):  # before the timeouts: urllib3's NewConnectionError is a
        return f"connection to {host} was refused"  # ConnectTimeoutError subclass
    if has(requests.ConnectTimeout) or any(
        isinstance(c, ConnectTimeoutError) and not isinstance(c, NewConnectionError) for c in chain
    ):
        return f"connecting to {host} timed out"
    if has(requests.ReadTimeout, ReadTimeoutError):
        return f"{host} did not answer in time"
    if has(requests.Timeout, TimeoutError):
        return f"request to {host} timed out"
    if has(requests.exceptions.SSLError, Urllib3SSLError):
        return f"secure connection to {host} failed"
    if has(NewConnectionError, requests.ConnectionError, ConnectionError):
        return f"could not connect to {host}"
    return f"request to {host} failed ({type(exc).__name__})"
