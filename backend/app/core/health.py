"""Liveness and readiness endpoints (T-004).

``/healthz`` reports only that the process is alive. ``/readyz`` runs registered dependency checks.
T-007 adds the database and clock-skew checks, T-011 Redis, T-012 the broker. A failing or
timed-out check makes the node unready (design §20), so the load balancer stops sending traffic.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from fastapi import APIRouter
from fastapi.responses import JSONResponse

ReadinessCheck = Callable[[], Awaitable[None]]

CHECK_TIMEOUT_SECONDS = 2.0


@dataclass
class ReadinessRegistry:
    checks: dict[str, ReadinessCheck] = field(default_factory=dict)

    def register(self, name: str, check: ReadinessCheck) -> None:
        if name in self.checks:
            raise ValueError(f"readiness check {name!r} already registered")
        self.checks[name] = check

    async def run(self) -> dict[str, str]:
        async def run_one(check: ReadinessCheck) -> str:
            try:
                await asyncio.wait_for(check(), timeout=CHECK_TIMEOUT_SECONDS)
            except Exception:
                return "fail"
            return "ok"

        names = list(self.checks)
        results = await asyncio.gather(*(run_one(self.checks[n]) for n in names))
        return dict(zip(names, results, strict=True))


def health_router(registry: ReadinessRegistry) -> APIRouter:
    router = APIRouter(include_in_schema=False)

    @router.get("/healthz")
    async def healthz() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @router.get("/readyz")
    async def readyz() -> JSONResponse:
        results = await registry.run()
        ready = all(r == "ok" for r in results.values())
        # Check names only; never error details (REQ-SEC-017).
        return JSONResponse(
            {"status": "ok" if ready else "unavailable", "checks": results},
            status_code=200 if ready else 503,
        )

    return router
