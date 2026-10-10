"""Generates the Grafana dashboards in ``dashboards/`` (T-135, design §24).

    python ops/grafana/generate.py            # rewrite the JSON files
    python ops/grafana/generate.py --check    # exit 1 if a committed file is out of date

The JSON is generated so the dashboards stay consistent (units, datasources, layout) and can be
reviewed as Python. Edit this file, run it, and commit both.

PII rule (REQ-OBS-002): panels group only by the labels in ``ALLOWED_LABELS``. org_id is a UUID.
SQL panels on the reporting replica return aggregates only. ``backend/tests/unit/
test_ops_as_code.py`` enforces both rules.

Datasources (provisioned by ``provisioning/datasources.yaml``):
  prometheus    the metrics store fed by the OTel collector, the RabbitMQ plugin, the blackbox
                exporter and the CloudWatch exporter (YACE)
  reporting-pg  read-only role on the PostgreSQL read replica, granted ``admin_read``
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

OUT = Path(__file__).parent / "dashboards"
PROM = {"type": "prometheus", "uid": "prometheus"}
PG = {"type": "grafana-postgresql-datasource", "uid": "reporting-pg"}
ALLOWED_LABELS = frozenset(
    {"job", "route", "method", "status", "reason", "type", "org_id", "queue", "channel", "event_type", "le"}
)


class Board:
    def __init__(self, uid: str, title: str, description: str, *, job_variable: bool = False) -> None:
        self.uid, self.title, self.description = uid, title, description
        self.panels: list[dict[str, Any]] = []
        self.job_variable = job_variable
        self._x = self._y = self._line_h = 0

    def _place(self, w: int, h: int) -> dict[str, int]:
        if self._x + w > 24:
            self._x, self._y, self._line_h = 0, self._y + self._line_h, 0
        pos = {"x": self._x, "y": self._y, "w": w, "h": h}
        self._x += w
        self._line_h = max(self._line_h, h)
        return pos

    def row(self, title: str) -> None:
        self._x, self._y, self._line_h = 0, self._y + self._line_h, 0
        self.panels.append(
            {"type": "row", "title": title, "id": len(self.panels) + 1, "collapsed": False,
             "gridPos": {"x": 0, "y": self._y, "w": 24, "h": 1}, "panels": []}
        )
        self._y += 1

    def _panel(self, kind: str, title: str, targets: list[dict[str, Any]], unit: str, w: int, h: int,
               description: str, **extra: Any) -> None:
        self.panels.append(
            {
                "type": kind,
                "title": title,
                "description": description,
                "id": len(self.panels) + 1,
                "gridPos": self._place(w, h),
                "datasource": targets[0]["datasource"],
                "targets": targets,
                "fieldConfig": {"defaults": {"unit": unit}, "overrides": []},
                **extra,
            }
        )

    def graph(self, title: str, *queries: tuple[str, str], unit: str = "short", w: int = 12,
              description: str = "") -> None:
        self._panel("timeseries", title, _prom(queries), unit, w, 8, description,
                    options={"legend": {"displayMode": "table", "placement": "bottom"}})

    def stat(self, title: str, expr: str, *, unit: str = "short", w: int = 6, description: str = "",
             thresholds: list[tuple[float | None, str]] | None = None) -> None:
        steps = [{"value": v, "color": c} for v, c in (thresholds or [(None, "green")])]
        self._panel("stat", title, _prom([(expr, "")]), unit, w, 5, description,
                    options={"reduceOptions": {"calcs": ["lastNotNull"]}, "colorMode": "background"})
        self.panels[-1]["fieldConfig"]["defaults"]["thresholds"] = {"mode": "absolute", "steps": steps}

    def table(self, title: str, expr: str, *, unit: str = "short", w: int = 12, description: str = "") -> None:
        targets = [{"datasource": PROM, "expr": expr, "format": "table", "instant": True, "refId": "A"}]
        self._panel("table", title, targets, unit, w, 8, description)

    def sql(self, title: str, query: str, *, unit: str = "short", w: int = 12, description: str = "") -> None:
        targets = [{"datasource": PG, "rawSql": query, "format": "time_series", "rawQuery": True, "refId": "A"}]
        self._panel("timeseries", title, targets, unit, w, 8, description)

    def json(self) -> dict[str, Any]:
        variables = []
        if self.job_variable:
            variables.append(
                {"name": "job", "type": "query", "datasource": PROM, "label": "Service",
                 "query": {"query": "label_values(http_server_duration_seconds_count, job)", "refId": "job"},
                 "current": {"text": "tijori-partner-api", "value": "tijori-partner-api"},
                 "refresh": 2, "includeAll": False, "multi": False}
            )
        return {
            "uid": self.uid,
            "title": self.title,
            "description": self.description,
            "tags": ["tijori", "partner-portal"],
            "timezone": "browser",
            "schemaVersion": 39,
            "version": 1,
            "editable": False,
            "graphTooltip": 1,
            "time": {"from": "now-6h", "to": "now"},
            "refresh": "1m",
            "templating": {"list": variables},
            "annotations": {"list": []},
            "links": [],
            "panels": self.panels,
        }


def _prom(queries: Any) -> list[dict[str, Any]]:
    return [
        {"datasource": PROM, "expr": expr, "legendFormat": legend, "refId": chr(65 + i)}
        for i, (expr, legend) in enumerate(queries)
    ]


J = 'job="$job"'


def golden_signals() -> Board:
    b = Board("tj-api", "API golden signals", "Traffic, errors and latency per API surface.", job_variable=True)
    b.stat("Availability (30 d)",
           f'1 - (sum(increase(http_server_duration_seconds_count{{{J},status=~"5.."}}[30d]))'
           f" / sum(increase(http_server_duration_seconds_count{{{J}}}[30d])))",
           unit="percentunit", description="SLO 99.9% (REQ-AVAIL-001).",
           thresholds=[(None, "red"), (0.999, "green")])
    b.stat("Error budget left (30 d)",
           f'1 - (sum(increase(http_server_duration_seconds_count{{{J},status=~"5.."}}[30d]))'
           f" / sum(increase(http_server_duration_seconds_count{{{J}}}[30d]))) / 0.001",
           unit="percentunit", thresholds=[(None, "red"), (0.25, "orange"), (0.5, "green")])
    b.stat("Requests ≤ 250 ms (1 h)", f"1 - tj:http_slow:ratio_rate1h{{{J}}}", unit="percentunit",
           description="SLO 95% (REQ-PERF-002).", thresholds=[(None, "red"), (0.95, "green")])
    b.stat("Request rate", f"tj:http_requests:rate5m{{{J}}}", unit="reqps")
    b.row("Traffic and errors")
    b.graph("Requests by status",
            (f"sum by (status) (rate(http_server_duration_seconds_count{{{J}}}[5m]))", "{{status}}"),
            unit="reqps")
    b.graph("Error ratio (5xx) and burn thresholds",
            (f"tj:http_errors:ratio_rate5m{{{J}}}", "5 m"),
            (f"tj:http_errors:ratio_rate1h{{{J}}}", "1 h"),
            ("14.4 * 0.001", "fast burn"), ("6 * 0.001", "slow burn"), unit="percentunit")
    b.row("Latency")
    b.graph("Latency p50 / p95 / p99",
            *[(f"histogram_quantile({q}, sum by (le) (rate(http_server_duration_seconds_bucket{{{J}}}[5m])))",
               f"p{int(q * 100)}") for q in (0.5, 0.95, 0.99)],
            unit="s", description="Targets: cached reads 150 ms, normal 250 ms, complex 400 ms (p95).")
    b.table("Slowest routes (p95, 5 m)", f"topk(15, tj:http_latency:p95_5m{{{J}}})", unit="s",
            description="Route templates only; IDs never appear in labels.")
    b.graph("5xx by route",
            (f'topk(10, sum by (route) (rate(http_server_duration_seconds_count{{{J},status=~"5.."}}[5m])))',
             "{{route}}"), unit="reqps", w=24)
    return b


def auth() -> Board:
    b = Board("tj-auth", "AuthN / AuthZ", "Sign-in failures, permission denials and PDP health.")
    b.stat("Sign-in failures (5 m rate)", "tj:auth_failures:rate5m", unit="reqps",
           thresholds=[(None, "green"), (0.2, "orange")])
    b.stat("Failures vs daily baseline", "tj:auth_failures:rate5m / tj:auth_failures:rate1d", unit="short",
           description="Pages above 5x (AuthFailureSpike).", thresholds=[(None, "green"), (5, "red")])
    b.stat("PDP errors (1 h)", 'sum(increase(authz_denials_total{reason="PDP_ERROR"}[1h]))',
           thresholds=[(None, "green"), (1, "red")])
    b.stat("Denials (1 h)", 'sum(increase(authz_denials_total{reason!="PDP_ERROR"}[1h]))')
    b.graph("Sign-in failures by type", ("sum by (type) (rate(auth_failures_total[5m]))", "{{type}}"),
            unit="reqps")
    b.graph("Permission denials by reason",
            ('sum by (reason) (rate(authz_denials_total{reason!="PDP_ERROR"}[5m]))', "{{reason}}"),
            unit="reqps")
    b.table("Organisations with most denials (1 h)",
            'topk(10, sum by (org_id) (increase(authz_denials_total{reason!="PDP_ERROR"}[1h])))',
            description="Organisation UUIDs; look them up on the admin API.")
    b.graph("Rate-limited responses",
            ('sum by (job) (rate(http_server_duration_seconds_count{status="429"}[5m]))', "{{job}}"),
            unit="reqps")
    return b


def sharing() -> Board:
    b = Board("tj-sharing", "Consent & sharing funnel",
              "Invitations → access requests → documents opened, from route counts. No family data.")

    def route(method: str, path: str, status: str = '2..') -> str:
        return (f'sum(increase(http_server_duration_seconds_count{{job="tijori-partner-api",method="{method}",'
                f'route="/api/v1/partner{path}",status=~"{status}"}}[$__range]))')

    b.stat("Invitations sent", route("POST", "/families/invitations"), w=6)
    b.stat("Access requests", route("POST", "/permissions/request"), w=6)
    b.stat("Keys released", "sum(increase(share_key_released_total[$__range]))", w=6,
           description="Each is one document key unwrapped on a partner device.")
    b.stat("Integrity failures", "sum(increase(share_integrity_failures_total[$__range]))", w=6,
           thresholds=[(None, "green"), (1, "red")], description="Any value pages Security.")
    b.graph("Funnel over time",
            (route("POST", "/families/invitations").replace("[$__range]", "[1h]"), "invitations"),
            (route("POST", "/permissions/request").replace("[$__range]", "[1h]"), "access requests"),
            ("sum(increase(share_key_released_total[1h]))", "keys released"), w=24)
    b.graph("Key release outcomes",
            ('sum by (status) (rate(http_server_duration_seconds_count{job="tijori-partner-api",'
             'route="/api/v1/partner/shares/{share_id}/key"}[5m]))', "{{status}}"),
            unit="reqps", description="403/410 after revocation or expiry are expected; 404 may be a binding failure.")
    b.graph("Revocations (relinquished by partner)",
            ('sum(rate(http_server_duration_seconds_count{job="tijori-partner-api",method="POST",'
             'route="/api/v1/partner/permissions/{grant_id}/relinquish",status=~"2.."}[1h]))', "relinquished"))
    return b


def workers() -> Board:
    b = Board("tj-workers", "Workers & queues", "Outbox relay, RabbitMQ queues and delivery failures.")
    b.stat("Outbox lag", "max(outbox_lag_seconds)", unit="s", thresholds=[(None, "green"), (300, "red")])
    b.stat("Relay heartbeat age", "time() - max(outbox_relay_heartbeat_timestamp_seconds)", unit="s",
           thresholds=[(None, "green"), (120, "red")])
    b.stat("Dead-lettered messages", 'sum(rabbitmq_detailed_queue_messages{queue=~".+\\\\.dlq"})',
           thresholds=[(None, "green"), (1, "orange")])
    b.stat("Notification failures (24 h)", "sum(increase(notification_failures_total[24h]))")
    b.graph("Outbox lag", ("max(outbox_lag_seconds)", "lag"), unit="s")
    b.graph("Queue depth", ('sum by (queue) (rabbitmq_detailed_queue_messages{queue!~".+\\\\.dlq"})', "{{queue}}"))
    b.graph("Dead-letter queues", ('sum by (queue) (rabbitmq_detailed_queue_messages{queue=~".+\\\\.dlq"})',
                                   "{{queue}}"))
    b.graph("Failures by channel / event",
            ("sum by (channel) (increase(notification_failures_total[1h]))", "notification {{channel}}"),
            ("sum by (event_type) (increase(commission_processing_failures_total[1h]))", "commission {{event_type}}"))
    return b


def database() -> Board:
    b = Board("tj-db", "Database", "RDS PostgreSQL primary and DR replica (CloudWatch via YACE).")
    b.stat("CPU", "max(aws_rds_cpuutilization_average)", unit="percent",
           thresholds=[(None, "green"), (70, "orange"), (90, "red")])
    b.stat("Connections", "max(aws_rds_database_connections_average)")
    b.stat("Free storage", "min(aws_rds_free_storage_space_average)", unit="bytes",
           thresholds=[(None, "red"), (20e9, "orange"), (50e9, "green")])
    b.stat("DR replica lag", "max(aws_rds_replica_lag_average)", unit="s",
           description="RPO ≤ 5 minutes (REQ-AVAIL-002).", thresholds=[(None, "green"), (60, "orange"), (300, "red")])
    b.graph("CPU", ("max(aws_rds_cpuutilization_average)", "cpu"), unit="percent")
    b.graph("Read / write latency", ("max(aws_rds_read_latency_average)", "read"),
            ("max(aws_rds_write_latency_average)", "write"), unit="s")
    b.graph("Pool connections in use", ("sum by (job) (db_client_connections_usage)", "{{job}}"),
            description="SQLAlchemy pool, from the OTel instrumentation.")
    b.graph("Replica lag", ("max(aws_rds_replica_lag_average)", "lag"), unit="s")
    return b


def business() -> Board:
    b = Board("tj-business", "Business: referrals and commissions",
              "Daily aggregates from the reporting replica. Counts and sums only; no partner or customer fields.")
    b.sql("Referral clicks per day",
          "SELECT day::timestamptz AS time, sum(clicks) AS clicks\n"
          "FROM partner_referral_click_daily WHERE $__timeFilter(day::timestamptz)\nGROUP BY 1 ORDER BY 1")
    b.sql("Attributed referrals per day",
          "SELECT date_trunc('day', attributed_at) AS time, count(*) AS referrals\n"
          "FROM partner_referrals WHERE $__timeFilter(attributed_at)\nGROUP BY 1 ORDER BY 1")
    b.sql("Commission accrued per day (INR)",
          "SELECT date_trunc('day', occurred_at) AS time, status AS metric, sum(amount_minor) / 100.0 AS value\n"
          "FROM partner_commissions WHERE currency = 'INR' AND $__timeFilter(occurred_at)\n"
          "GROUP BY 1, 2 ORDER BY 1", unit="currencyINR")
    b.sql("First payments per day",
          "SELECT date_trunc('day', first_paid_at) AS time, count(*) AS paying\n"
          "FROM partner_referrals WHERE first_paid_at IS NOT NULL AND $__timeFilter(first_paid_at)\n"
          "GROUP BY 1 ORDER BY 1")
    b.graph("Commission processing failures",
            ("sum by (event_type) (increase(commission_processing_failures_total[1h]))", "{{event_type}}"), w=24)
    return b


BOARDS = {
    "api-golden-signals.json": golden_signals,
    "authn-authz.json": auth,
    "consent-sharing.json": sharing,
    "workers-queues.json": workers,
    "database.json": database,
    "business.json": business,
}


def render() -> dict[str, str]:
    return {name: json.dumps(build().json(), indent=2, ensure_ascii=False) + "\n" for name, build in BOARDS.items()}


def main() -> int:
    check = "--check" in sys.argv
    stale = []
    OUT.mkdir(exist_ok=True)
    for name, text in render().items():
        path = OUT / name
        if check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(name)
        else:
            path.write_text(text, encoding="utf-8", newline="\n")
    if stale:
        print("Out of date; run python ops/grafana/generate.py:", ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
