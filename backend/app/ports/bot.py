"""Bot protection port (T-050, REQ-SEC-006): Cloudflare Turnstile on public forms."""

from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request
from typing import Protocol

from app.core.logging import get_logger

log = get_logger(__name__)
SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"


class BotVerifier(Protocol):
    async def verify(self, token: str, ip: str | None) -> bool: ...


class TurnstileVerifier:  # pragma: no cover - network adapter, exercised in staging
    """Fails closed: any error talking to Cloudflare counts as a failed check."""

    def __init__(self, secret: str, *, timeout_s: float = 5.0) -> None:
        self._secret = secret
        self._timeout = timeout_s

    def _call(self, token: str, ip: str | None) -> bool:
        form = {"secret": self._secret, "response": token}
        if ip:
            form["remoteip"] = ip
        request = urllib.request.Request(
            SITEVERIFY_URL, data=urllib.parse.urlencode(form).encode(), method="POST"
        )
        with urllib.request.urlopen(request, timeout=self._timeout) as response:  # noqa: S310
            return bool(json.loads(response.read()).get("success"))

    async def verify(self, token: str, ip: str | None) -> bool:
        try:
            return await asyncio.to_thread(self._call, token, ip)
        except Exception:
            log.warning("turnstile_unavailable")
            return False


class DevBotVerifier:
    """Dev/CI only: accepts any token except the literal ``bot`` (used to test the rejection path)."""

    async def verify(self, token: str, ip: str | None) -> bool:
        return token != "bot"  # noqa: S105 - a test marker, not a secret
