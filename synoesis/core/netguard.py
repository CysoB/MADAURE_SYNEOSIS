"""Outbound requests only reach the public internet.

A source address, a redirect or a DNS answer could point at this machine, at the local network
or at a cloud metadata service. The check is made where the connection opens, on the address
that is really used: redirects and a name that changes its answer between two calls are covered.
Local services (database, models, object store) do not go through here."""

from __future__ import annotations

import ipaddress
import socket
import typing
from collections.abc import Iterable
from urllib.parse import urlsplit

import httpcore
import httpx


class BlockedAddress(httpx.ConnectError):
    """The address is not public. Nothing was sent."""


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        inner = ip.ipv4_mapped or ip.sixtofour or (ip.teredo[1] if ip.teredo else None)
        if ip in ipaddress.ip_network("64:ff9b::/96"):  # NAT64
            inner = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            return inner.is_global and not inner.is_multicast
    return ip.is_global and not ip.is_multicast


def resolve(host: str, port: int) -> list[str]:
    """Addresses of a host. One private answer among several is enough to refuse."""
    try:
        found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise httpcore.ConnectError(f"unknown host: {type(exc).__name__}") from exc
    addresses = list(dict.fromkeys(str(entry[4][0]) for entry in found))
    if not addresses or not all(is_public(a) for a in addresses):
        raise BlockedAddress("address outside the public internet refused")
    return addresses


class _Backend(httpcore.SyncBackend):
    def connect_tcp(
        self, host: str, port: int, timeout: float | None = None,
        local_address: str | None = None, socket_options: Iterable[typing.Any] | None = None,
    ) -> httpcore.NetworkStream:  # fmt: skip
        error: Exception | None = None
        for address in resolve(host, port):
            try:
                # The checked address, not the name: no second resolution.
                return super().connect_tcp(address, port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as exc:
                error = exc
        raise error or httpcore.ConnectError("no address")


def public_transport() -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport(limits=httpx.Limits(max_connections=20))
    transport._pool._network_backend = _Backend()  # type: ignore[attr-defined]
    return transport


def refuse_private_url(url: str) -> None:
    """For an address typed by a person: said at once, before the source is recorded."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ValueError("adresse refusée : http ou https attendu")
    try:
        public = is_public(parts.hostname)
    except ValueError:
        public = not (
            parts.hostname == "localhost" or parts.hostname.endswith((".localhost", ".local",
            ".internal", ".lan"))
        )  # fmt: skip
    if not public:
        raise ValueError("adresse refusée : réseau privé ou local")
