"""Print a surface's OpenAPI document to stdout for client generation (T-022).

Usage: python -m app.tools.export_openapi [partner|customer|admin]
"""

from __future__ import annotations

import sys

import orjson

from app.core.app_factory import create_app
from app.core.config import Environment, Settings, Surface


def main(argv: list[str]) -> int:
    surface = Surface(argv[1]) if len(argv) > 1 else Surface.PARTNER
    module = {
        Surface.PARTNER: "app.entrypoints.partner_api",
        Surface.CUSTOMER: "app.entrypoints.customer_partner_api",
        Surface.ADMIN: "app.entrypoints.admin_partner_api",
    }[surface]
    routers = __import__(module, fromlist=["ROUTERS"]).ROUTERS
    app = create_app(surface, Settings(env=Environment.CI), routers=routers)
    sys.stdout.write(orjson.dumps(app.openapi(), option=orjson.OPT_INDENT_2 | orjson.OPT_SORT_KEYS).decode())
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
