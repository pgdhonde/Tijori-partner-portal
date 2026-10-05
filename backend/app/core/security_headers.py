"""Security response headers for API surfaces (T-004, REQ-SEC-001, REQ-SEC-003).

API responses are JSON only, so their CSP is the most restrictive possible. The SPA's own CSP is
served by the frontend container (T-019).
"""

from __future__ import annotations

from starlette.types import ASGIApp, Message, Receive, Scope, Send

API_CSP = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
HSTS = "max-age=63072000; includeSubDomains; preload"
PERMISSIONS_POLICY = (
    "accelerometer=(), camera=(), geolocation=(), gyroscope=(), magnetometer=(), microphone=(), "
    "payment=(), usb=(), interest-cohort=()"
)


def _security_headers(send_hsts: bool) -> list[tuple[bytes, bytes]]:
    headers = [
        (b"content-security-policy", API_CSP.encode()),
        (b"x-content-type-options", b"nosniff"),
        (b"x-frame-options", b"DENY"),
        (b"referrer-policy", b"no-referrer"),
        (b"permissions-policy", PERMISSIONS_POLICY.encode()),
        (b"cross-origin-opener-policy", b"same-origin"),
        (b"cross-origin-resource-policy", b"same-origin"),
    ]
    if send_hsts:
        headers.append((b"strict-transport-security", HSTS.encode()))
    return headers


class SecurityHeadersMiddleware:
    """Adds security headers to every HTTP response and defaults ``Cache-Control: no-store``."""

    def __init__(self, app: ASGIApp, *, send_hsts: bool) -> None:
        self.app = app
        self._headers = _security_headers(send_hsts)
        self._names = {name for name, _ in self._headers}

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                existing = [(k, v) for k, v in message.get("headers", []) if k.lower() not in self._names]
                if not any(k.lower() == b"cache-control" for k, _ in existing):
                    existing.append((b"cache-control", b"no-store"))
                message["headers"] = existing + self._headers
            await send(message)

        await self.app(scope, receive, send_with_headers)
