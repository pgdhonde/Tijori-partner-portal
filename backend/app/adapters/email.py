"""Email adapters. Production delivery (SES/provider via the queue, T-106) replaces LoggingEmail."""

from __future__ import annotations

from app.core.logging import get_logger
from app.ports.email import EmailMessage

log = get_logger(__name__)


class RecordingEmail:
    """Test double: keeps every message in memory."""

    def __init__(self) -> None:
        self.sent: list[EmailMessage] = []

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)

    def last_to(self, address: str) -> EmailMessage:
        for message in reversed(self.sent):
            if message.to == address:
                return message
        raise LookupError(f"no email sent to {address}")


class LoggingEmail:
    """Dev only: logs the template name. Recipient and parameters are redacted by the logger."""

    async def send(self, message: EmailMessage) -> None:
        log.info("email_sent", template=message.template, email=message.to, params=message.params)
