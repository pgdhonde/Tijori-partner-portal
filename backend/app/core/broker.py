"""Message broker port (T-012, ADR-08).

``Broker`` is all the relay and workers depend on. ``InMemoryBroker`` implements the same
semantics as the RabbitMQ setup (topic routing, per-consumer queues, retries, dead-letter
queue) for tests and local development; ``AmqpBroker`` is the production adapter.
"""

from __future__ import annotations

import asyncio
import fnmatch
from collections import defaultdict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

EXCHANGE = "tijori.partner"
MAX_DELIVERIES = 5

Handler = Callable[[bytes, int], Awaitable[None]]  # (body, delivery attempt) -> None; raise to retry


class BrokerUnavailable(Exception):  # noqa: N818 - reads naturally at call sites
    """Publishing could not be confirmed. The outbox row stays unpublished and is retried."""


class Broker(Protocol):
    async def publish(self, routing_key: str, body: bytes, *, message_id: str) -> None:
        """Return only once the broker has confirmed the message (publisher confirms)."""

    async def subscribe(self, queue: str, pattern: str, handler: Handler) -> None: ...


def _amqp_match(pattern: str, key: str) -> bool:
    """AMQP topic semantics: ``*`` is one word, ``#`` is zero or more words."""
    if pattern == "#":
        return True
    return (
        fnmatch.fnmatchcase(key, pattern.replace("#", "*"))
        if "#" in pattern
        else (
            len(pattern.split(".")) == len(key.split("."))
            and all(p in ("*", k) for p, k in zip(pattern.split("."), key.split("."), strict=True))
        )
    )


@dataclass
class _Queue:
    pattern: str
    handler: Handler
    pending: asyncio.Queue[tuple[bytes, str, int]] = field(default_factory=asyncio.Queue)


class InMemoryBroker:
    """Test/dev broker with the production retry and dead-letter behaviour."""

    def __init__(self, *, max_deliveries: int = MAX_DELIVERIES) -> None:
        self._queues: dict[str, _Queue] = {}
        self.dead_letters: dict[str, list[bytes]] = defaultdict(list)
        self.published: list[tuple[str, str]] = []  # (routing_key, message_id)
        self.fail_publish = False
        self._max = max_deliveries

    async def publish(self, routing_key: str, body: bytes, *, message_id: str) -> None:
        if self.fail_publish:
            raise BrokerUnavailable(routing_key)
        self.published.append((routing_key, message_id))
        for queue in self._queues.values():
            if _amqp_match(queue.pattern, routing_key):
                queue.pending.put_nowait((body, message_id, 1))

    async def subscribe(self, queue: str, pattern: str, handler: Handler) -> None:
        self._queues[queue] = _Queue(pattern, handler)

    async def drain(self) -> None:
        """Deliver everything queued, including retries, until all queues are empty."""
        progressed = True
        while progressed:
            progressed = False
            for name, queue in self._queues.items():
                while not queue.pending.empty():
                    body, message_id, attempt = queue.pending.get_nowait()
                    progressed = True
                    try:
                        await queue.handler(body, attempt)
                    except Exception:
                        if attempt >= self._max:
                            self.dead_letters[name].append(body)
                        else:
                            queue.pending.put_nowait((body, message_id, attempt + 1))


class AmqpBroker:  # pragma: no cover - needs a RabbitMQ server; exercised in staging (T-017)
    """RabbitMQ via aio-pika: topic exchange, publisher confirms, quorum queues, DLX per queue.

    Retries use the delivery count RabbitMQ keeps on quorum queues (``x-delivery-count``); after
    ``MAX_DELIVERIES`` the message is rejected without requeue and lands in ``<queue>.dlq``.
    """

    def __init__(self, url: str) -> None:
        self._url = url
        self._connection: Any = None
        self._channel: Any = None
        self._exchange: Any = None

    async def connect(self) -> None:
        import aio_pika  # noqa: PLC0415

        self._connection = await aio_pika.connect_robust(self._url)
        self._channel = await self._connection.channel(publisher_confirms=True)
        await self._channel.set_qos(prefetch_count=20)
        self._exchange = await self._channel.declare_exchange(
            EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True
        )

    async def publish(self, routing_key: str, body: bytes, *, message_id: str) -> None:
        import aio_pika  # noqa: PLC0415

        try:
            await self._exchange.publish(
                aio_pika.Message(
                    body,
                    message_id=message_id,
                    content_type="application/json",
                    delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                ),
                routing_key=routing_key,
                mandatory=False,
                timeout=5,
            )
        except Exception as exc:
            raise BrokerUnavailable(routing_key) from exc

    async def subscribe(self, queue: str, pattern: str, handler: Handler) -> None:
        dlx = await self._channel.declare_exchange(f"{queue}.dlx", "fanout", durable=True)
        dlq = await self._channel.declare_queue(
            f"{queue}.dlq", durable=True, arguments={"x-queue-type": "quorum"}
        )
        await dlq.bind(dlx)
        q = await self._channel.declare_queue(
            queue,
            durable=True,
            arguments={
                "x-queue-type": "quorum",
                "x-dead-letter-exchange": f"{queue}.dlx",
                "x-delivery-limit": MAX_DELIVERIES,
            },
        )
        await q.bind(self._exchange, routing_key=pattern)

        async def on_message(message: Any) -> None:
            attempt = int((message.headers or {}).get("x-delivery-count", 0)) + 1
            try:
                await handler(message.body, attempt)
            except Exception:
                await message.nack(requeue=attempt < MAX_DELIVERIES)
            else:
                await message.ack()

        await q.consume(on_message)

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
