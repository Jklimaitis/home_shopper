"""Identidade de origem no BFF; proxy local sobrescreve X-Forwarded-For.

Só se aceita um IP, não uma cadeia arbitrária fornecida pelo navegador.
Loopback é uma fronteira de implantação, não autenticação de processo local.
"""
from ipaddress import ip_address


def normalized_ip(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 64 or "%" in value:
        return None
    try:
        address = ip_address(value.strip())
    except ValueError:
        return None
    mapped = getattr(address, "ipv4_mapped", None)
    return str(mapped or address)


def request_client_ip(request) -> str | None:
    peer = normalized_ip(request.META.get("REMOTE_ADDR"))
    if peer in {"127.0.0.1", "::1"}:
        forwarded = normalized_ip(request.META.get("HTTP_X_FORWARDED_FOR"))
        if forwarded is not None:
            return forwarded
    return peer
