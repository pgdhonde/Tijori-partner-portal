"""T-012 / T-014: outbox, relay, consumers and scheduler against real PostgreSQL."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core import events
from app.core.broker import InMemoryBroker, _amqp_match
from app.core.config import Surface
from app.core.consumer import Consumer, ConsumerRuntime, is_stale
from app.core.db import Database, RlsContext
from app.core.events import Event, EventSchemaError, known_schemas
from app.core.jobs import Job, Scheduler, slot_event_id
from app.core.maintenance import MAINTENANCE
from app.core.redaction import _is_sensitive_key
from app.core.relay import RELAY_LOCK_KEY, Leadership, OutboxRelay, outbox_lag_seconds
from tests.support.factories import create_org

pytestmark = pytest.mark.usefixtures("clean_db")


def _revoked(org: uuid.UUID | None = None) -> dict[str, Any]:
    return {"session_id": str(uuid.uuid4()), "user_id": str(uuid.uuid4()), "reason": "LOGOUT"}


async def _emit(db: Database, org: uuid.UUID, *, fail: bool = False) -> uuid.UUID:
    async with db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        event_id = await events.emit(
            s,
            "partner.session.revoked",
            aggregate_type="session",
            aggregate_id=uuid.uuid4(),
            org_id=org,
            data=_revoked(),
        )
        if fail:
            raise RuntimeError("business change failed")
    return event_id


async def _unpublished(worker_db: Database) -> int:
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        return int(
            (
                await s.execute(text("SELECT count(*) FROM outbox_events WHERE published_at IS NULL"))
            ).scalar_one()
        )


# ---------------------------------------------------------------- outbox


async def test_event_exists_only_if_the_business_transaction_commits(
    db: Database, worker_db: Database, services: Any
) -> None:
    org = await create_org(services)
    await _emit(db, org)
    with pytest.raises(RuntimeError):
        await _emit(db, org, fail=True)
    assert await _unpublished(worker_db) == 1


async def test_invalid_or_unknown_payloads_are_rejected_before_writing(db: Database, services: Any) -> None:
    org = await create_org(services)
    async with db.transaction(RlsContext(Surface.PARTNER, org)) as s:
        for event_type, data in (
            ("partner.session.revoked", {**_revoked(), "password": "x"}),
            ("partner.session.revoked", {"session_id": "1"}),
            ("partner.nothing.here", {}),
        ):
            with pytest.raises(EventSchemaError):
                await events.emit(s, event_type, aggregate_type="x", aggregate_id=None, org_id=org, data=data)


async def test_app_roles_cannot_read_the_outbox_or_write_other_tenants(db: Database, services: Any) -> None:
    org_a, org_b = await create_org(services, name="A"), await create_org(services, name="B")
    await _emit(db, org_a)
    with pytest.raises(DBAPIError, match="permission denied"):
        async with db.transaction(RlsContext(Surface.PARTNER, org_a)) as s:
            await s.execute(text("SELECT count(*) FROM outbox_events"))

    async def emit_for_other_tenant() -> None:
        async with db.transaction(RlsContext(Surface.PARTNER, org_a)) as s:
            await events.emit(
                s,
                "partner.session.revoked",
                aggregate_type="s",
                aggregate_id=None,
                org_id=org_b,
                data=_revoked(),
            )
            await s.flush()

    with pytest.raises(DBAPIError, match="row-level security"):
        await emit_for_other_tenant()


def test_event_schemas_never_declare_sensitive_fields() -> None:
    schemas = known_schemas()
    assert schemas, "expected at least one event schema"
    for path in schemas:
        schema = json.loads(path.read_text(encoding="utf-8"))
        assert schema.get("additionalProperties") is False, path.name
        bad = [name for name in schema.get("properties", {}) if _is_sensitive_key(name)]
        assert bad == [], f"{path.name} declares sensitive fields {bad}"


def test_envelope_roundtrip() -> None:
    event = Event(
        uuid.uuid4(),
        "partner.session.revoked",
        1,
        datetime.now(UTC),
        "session",
        uuid.uuid4(),
        3,
        uuid.uuid4(),
        None,
        _revoked(),
    )
    assert Event.from_bytes(event.to_bytes()) == event


# ---------------------------------------------------------------- relay


async def test_relay_publishes_once_in_order_and_marks_rows(
    db: Database, worker_db: Database, services: Any
) -> None:
    org = await create_org(services)
    ids = [await _emit(db, org) for _ in range(5)]
    broker = InMemoryBroker()
    relay = OutboxRelay(worker_db, broker, batch_size=2)
    total = 0
    while (n := await relay.publish_batch()) > 0:
        total += n
    assert total == 5
    assert [m for _, m in broker.published] == [str(i) for i in ids]
    assert await relay.publish_batch() == 0
    assert await _unpublished(worker_db) == 0


async def test_broker_outage_leaves_events_for_the_next_tick(
    db: Database, worker_db: Database, services: Any
) -> None:
    org = await create_org(services)
    await _emit(db, org)
    broker = InMemoryBroker()
    broker.fail_publish = True
    relay = OutboxRelay(worker_db, broker)
    assert await relay.publish_batch() == 0
    assert await _unpublished(worker_db) == 1
    assert await outbox_lag_seconds(worker_db) >= 0
    broker.fail_publish = False
    assert await relay.publish_batch() == 1


async def test_only_one_relay_leads(worker_db: Database, clean_db: Any) -> None:
    other_db = Database(clean_db.sqlalchemy_url("partner_worker"), use_null_pool=True)
    first, second = Leadership(worker_db, RELAY_LOCK_KEY), Leadership(other_db, RELAY_LOCK_KEY)
    try:
        assert await first.try_acquire()
        assert not await second.try_acquire()
        await first.release()
        assert await second.try_acquire()
    finally:
        await first.release()
        await second.release()
        await other_db.dispose()


# ---------------------------------------------------------------- consumers


async def test_duplicate_delivery_has_one_effect(db: Database, worker_db: Database, services: Any) -> None:
    org = await create_org(services)
    await _emit(db, org)
    seen: list[uuid.UUID] = []

    async def handle(event: Event, _s: Any) -> None:
        seen.append(event.id)

    broker = InMemoryBroker()
    runtime = ConsumerRuntime(worker_db, broker)
    await runtime.register(Consumer("test.counter", "partner.session.*", handle))
    relay = OutboxRelay(worker_db, broker)
    await relay.publish_batch()
    # Simulate a redelivery after a crash between handling and ack.
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        await s.execute(text("UPDATE outbox_events SET published_at = NULL"))
    await relay.publish_batch()
    await broker.drain()
    assert len(seen) == 1


async def test_failing_handler_retries_then_dead_letters_and_rolls_back(
    db: Database, worker_db: Database, services: Any
) -> None:
    org = await create_org(services)
    await _emit(db, org)
    attempts: list[int] = []

    async def flaky(event: Event, s: Any) -> None:
        attempts.append(1)
        raise RuntimeError("downstream down")

    broker = InMemoryBroker(max_deliveries=3)
    runtime = ConsumerRuntime(worker_db, broker)
    await runtime.register(Consumer("test.flaky", "#", flaky))
    await OutboxRelay(worker_db, broker).publish_batch()
    await broker.drain()
    assert len(attempts) == 3
    assert len(broker.dead_letters["test.flaky"]) == 1
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        # The failed attempts rolled back their inbox rows, so a replay from the DLQ can still run.
        assert (await s.execute(text("SELECT count(*) FROM inbox_processed"))).scalar_one() == 0


def test_topic_matching_and_staleness() -> None:
    assert _amqp_match("partner.session.*", "partner.session.revoked")
    assert not _amqp_match("partner.session.*", "partner.session.revoked.extra")
    assert _amqp_match("partner.#", "partner.grant.revoked")
    assert not _amqp_match("system.job.due", "partner.session.revoked")
    event = Event(uuid.uuid4(), "t.x", 1, datetime.now(UTC), "a", None, 4, None, None)
    assert is_stale(event, 4)
    assert not is_stale(event, 3)


# ---------------------------------------------------------------- scheduler


async def test_scheduler_enqueues_each_slot_once(worker_db: Database, clean_db: Any) -> None:
    jobs = [Job("demo.tick", timedelta(minutes=5)), Job("partitions.ensure", timedelta(hours=6))]
    now = datetime(2026, 10, 5, 10, 2, tzinfo=UTC)
    one, two = Scheduler(worker_db, jobs), Scheduler(worker_db, jobs)
    assert await one.tick(now) == 2
    assert await two.tick(now + timedelta(minutes=1)) == 0  # same slots: no duplicates
    assert await one.tick(now + timedelta(minutes=4)) == 1  # 10:05 slot for demo.tick only
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        rows = (
            (await s.execute(text("SELECT id FROM outbox_events WHERE event_type = 'system.job.due'")))
            .scalars()
            .all()
        )
    assert slot_event_id("demo.tick", datetime(2026, 10, 5, 10, 0, tzinfo=UTC)) in rows
    assert len(rows) == 3


async def test_partition_job_runs_through_the_pipeline(worker_db: Database, pg: Any) -> None:
    broker = InMemoryBroker()
    runtime = ConsumerRuntime(worker_db, broker)
    await runtime.register(MAINTENANCE)
    await Scheduler(worker_db, [Job("partitions.ensure", timedelta(hours=6))]).tick()
    await OutboxRelay(worker_db, broker).publish_batch()
    await broker.drain()
    assert broker.dead_letters == {}
    async with worker_db.transaction(RlsContext(Surface.PARTNER, None)) as s:
        assert (
            await s.execute(
                text("SELECT count(*) FROM inbox_processed WHERE consumer = 'system.maintenance'")
            )
        ).scalar_one() == 1
        with pytest.raises(DBAPIError, match="permission denied"):
            await s.execute(text("SELECT tj_ensure_monthly_partitions('partner_users', 0, 0)"))
