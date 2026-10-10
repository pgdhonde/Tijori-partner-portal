"""T-135: alert rules, dashboards and routing are consistent, linked to runbooks and PII-free.

The promtool tests (``ops/prometheus/tests``) check what the rules compute. These tests check
what promtool cannot: every alert has a runbook that exists, every metric the backend is
expected to export is one it declares, dashboards are generated and group only by safe labels,
and no receiver secret is inline.
"""

from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from app.core import telemetry

ROOT = Path(__file__).resolve().parents[3]
RULES = sorted((ROOT / "ops/prometheus/rules").glob("*.yaml"))
RUNBOOKS = ROOT / "ops/runbooks"
# Metrics that come from exporters, not from the backend's own OTel instruments.
EXTERNAL = ("rabbitmq_", "probe_", "aws_", "db_client_", "tj:")
PROMQL_FUNCTIONS = {
    "sum",
    "max",
    "min",
    "rate",
    "increase",
    "histogram_quantile",
    "topk",
    "time",
    "absent",
    "by",
    "and",
    "or",
    "unless",
    "bool",
    "offset",
    "without",
    "le",
}
# Personal or free-text fields that must never be selected or grouped by on a dashboard.
PERSONAL = re.compile(
    r"\b(email|phone|pan|name|display_name|legal_name|address|customer_id|family_id|user_id|actor_id|"
    r"source_ref|attribution_inputs|params|details)\b"
)


def _alerts() -> list[dict[str, Any]]:
    return [
        rule
        for path in RULES
        for group in yaml.safe_load(path.read_text(encoding="utf-8"))["groups"]
        for rule in group["rules"]
        if "alert" in rule
    ]


def _generator() -> Any:
    spec = importlib.util.spec_from_file_location("grafana_generate", ROOT / "ops/grafana/generate.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _exprs(dashboard: dict[str, Any]) -> list[str]:
    return [t["expr"] for p in dashboard["panels"] for t in p.get("targets", []) if "expr" in t]


def test_every_alert_is_routed_and_has_an_existing_runbook() -> None:
    alerts = _alerts()
    assert len(alerts) >= 15
    for alert in alerts:
        name = alert["alert"]
        assert alert["labels"]["severity"] in {"page", "ticket"}, name
        assert alert["labels"]["team"] in {"platform", "security"}, name
        url = alert["annotations"]["runbook_url"]
        prefix = "{{ $externalLabels.runbook_base }}/"
        assert url.startswith(prefix), name
        assert (RUNBOOKS / url.removeprefix(prefix)).is_file(), f"{name}: missing {url}"
        assert alert["annotations"]["summary"], name


def test_the_design_alerts_are_all_defined() -> None:
    names = {a["alert"] for a in _alerts()}
    assert {
        "PartnerApiErrorBudgetBurnFast",
        "PartnerApiErrorBudgetBurnSlow",
        "PartnerApiLatencyBudgetBurnFast",
        "PartnerApiLatencyBudgetBurnSlow",
        "AuthFailureSpike",
        "AuthzDenialSpikeForOrg",
        "ShareIntegrityFailure",
        "AuditWriteFailure",
        "OutboxLagHigh",
        "DeadLetterQueueNotEmpty",
        "CertificateExpiresSoon",
        "BackupJobFailed",
    } <= names


def test_rules_and_dashboards_only_use_metrics_the_backend_exports() -> None:
    declared = {getattr(telemetry.instruments, f)._name for f in telemetry.Instruments.__dataclass_fields__}
    exprs = [
        r["expr"]
        for p in RULES
        for g in yaml.safe_load(p.read_text(encoding="utf-8"))["groups"]
        for r in g["rules"]
    ]
    exprs += [e for d in _generator().render().values() for e in _exprs(yaml.safe_load(d))]
    for expr in exprs:
        unquoted = re.sub(r'"[^"]*"', "", expr)  # label values first: they may contain braces
        cleaned = re.sub(r"\{[^}]*\}|\[[^\]]*\]", "", unquoted)
        for word in set(re.findall(r"[a-z_:][a-z0-9_:]*", cleaned)) - PROMQL_FUNCTIONS:
            if word.startswith(EXTERNAL) or word in {
                "job",
                "route",
                "status",
                "reason",
                "type",
                "org_id",
                "queue",
                "channel",
                "event_type",
                "instance",
                "e",
            }:
                continue
            base = re.sub(r"_(bucket|count|sum)$", "", word)
            assert base in declared, f"{word!r} in {expr!r} is not a declared instrument"


def test_dashboards_are_generated_and_current() -> None:
    gen = _generator()
    for name, text in gen.render().items():
        path = ROOT / "ops/grafana/dashboards" / name
        assert path.read_text(encoding="utf-8") == text, f"{name} is stale: run ops/grafana/generate.py"


@pytest.mark.parametrize("name", sorted(_generator().BOARDS))
def test_dashboards_have_no_pii_panels(name: str) -> None:
    gen = _generator()
    dashboard = yaml.safe_load((ROOT / "ops/grafana/dashboards" / name).read_text(encoding="utf-8"))
    for panel in dashboard["panels"]:
        for target in panel.get("targets", []):
            if "expr" in target:
                for clause in re.findall(r"\bby \(([^)]*)\)", target["expr"]):
                    labels = {label.strip() for label in clause.split(",")}
                    assert labels <= gen.ALLOWED_LABELS, (panel["title"], labels)
                for placeholder in re.findall(r"\{\{(\w+)\}\}", target.get("legendFormat", "")):
                    assert placeholder in gen.ALLOWED_LABELS, (panel["title"], placeholder)
            if "rawSql" in target:
                sql = target["rawSql"]
                assert re.search(r"\b(count|sum)\(", sql), (panel["title"], "aggregates only")
                assert not PERSONAL.search(sql.replace("$__timeFilter", "")), (panel["title"], sql)


def test_receiver_secrets_are_files_not_values() -> None:
    config = (ROOT / "ops/alertmanager/alertmanager.yml").read_text(encoding="utf-8")
    parsed = yaml.safe_load(config)
    for receiver in parsed["receivers"]:
        for pd in receiver.get("pagerduty_configs", []):
            assert "routing_key" not in pd
            assert "service_key" not in pd
            assert pd["routing_key_file"]
        for slack in receiver.get("slack_configs", []):
            assert "api_url" not in slack
            assert slack["api_url_file"]
    used = {r["receiver"] for r in parsed["route"]["routes"]} | {parsed["route"]["receiver"]}
    assert used == {r["name"] for r in parsed["receivers"]}
