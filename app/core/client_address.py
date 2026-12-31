"""The address a request really came from, for per-address limits.

Behind a proxy, uvicorn's `--forwarded-allow-ips "*"` makes `request.client`
the *left-most* X-Forwarded-For entry — which the client writes itself. A
script could send a fresh made-up address with every sign-in attempt and never
meet the per-address limits (2026-12 security audit).

A proxy appends the address it saw, so the trustworthy entry is counted from
the right: with one proxy in front (Render), it is the last one. TRUSTED_PROXY_HOPS
says how many proxies there are; 0, the default, means none, and the socket
address is used as before.
"""
from fastapi import Request

from app.core.config import settings


def client_address(request: Request) -> str | None:
    hops = settings.TRUSTED_PROXY_HOPS
    if hops > 0:
        forwarded = [part.strip() for part in
                     request.headers.get("x-forwarded-for", "").split(",") if part.strip()]
        if len(forwarded) >= hops:
            return forwarded[-hops]
    return request.client.host if request.client else None
