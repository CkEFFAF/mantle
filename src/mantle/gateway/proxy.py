from collections.abc import Iterable
from ipaddress import IPv4Address, IPv6Address, ip_address

from mantle.core.settings import TrustedProxies

type Address = IPv4Address | IPv6Address


def _canonical(address: Address) -> Address:
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def _trusted(address: Address, proxies: TrustedProxies) -> bool:
    canonical = _canonical(address)
    return any(address in proxy or canonical in proxy for proxy in proxies)


def resolve_client_ip(
    client: tuple[str, int] | None,
    headers: Iterable[tuple[bytes, bytes]],
    trusted_proxies: TrustedProxies,
) -> str | None:
    if client is None:
        return None
    try:
        peer = ip_address(client[0])
    except ValueError:
        return None
    peer_ip = str(_canonical(peer))
    if not _trusted(peer, trusted_proxies):
        return peer_ip

    # Repeated fields form a single list, with each successive proxy at its right edge.
    forwarded_for = [value for name, value in headers if name.lower() == b"x-forwarded-for"]
    for header in reversed(forwarded_for):
        for hop in reversed(header.split(b",")):
            try:
                if b"%" in hop:
                    return peer_ip
                address = ip_address(hop.decode("ascii").strip(" \t"))
            except ValueError:
                return peer_ip
            if not _trusted(address, trusted_proxies):
                return str(_canonical(address))
    return peer_ip
