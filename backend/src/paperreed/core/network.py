from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

from paperreed.core.storage import DomainError


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_outbound_url(url: str, *, allow_private: bool) -> str:
    """Validate user-supplied model/parser base_url against SSRF to private networks."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise DomainError(
            "INVALID_URL",
            "URL must use http or https with a valid hostname",
            status_code=400,
        )

    host = parsed.hostname.strip().lower()
    if allow_private:
        return cleaned

    if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
        raise DomainError(
            "OUTBOUND_PRIVATE_DENIED",
            "Private or loopback addresses are disabled by instance policy",
            status_code=400,
        )

    try:
        if _is_forbidden_ip(host):
            raise DomainError(
                "OUTBOUND_PRIVATE_DENIED",
                "Private or loopback IP addresses are disabled by instance policy",
                status_code=400,
            )
        return cleaned
    except ValueError:
        pass

    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
    except socket.gaierror:
        # DNS resolution may fail in offline environments; let actual HTTP client surface error.
        return cleaned

    for info in infos:
        sockaddr = info[4]
        ip_text = str(sockaddr[0])
        try:
            if _is_forbidden_ip(ip_text):
                raise DomainError(
                    "OUTBOUND_PRIVATE_DENIED",
                    "Resolved target points to a private/loopback network",
                    status_code=400,
                )
        except ValueError:
            continue

    return cleaned
