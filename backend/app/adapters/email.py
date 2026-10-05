"""Email adapters. Production delivery (SES/provider via the queue, T-106) replaces LoggingEmail."""

from __future__ import annotations

from pathlib import Path

from app.core.clock import utcnow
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


class DevMailbox:
    """Dev only: writes each message to a file, so links (invitations, resets) can be followed.

    The directory is ``backend/.devdb/mail`` (gitignored). Never used outside the dev stack.
    """

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)

    async def send(self, message: EmailMessage) -> None:
        stamp = utcnow().strftime("%Y%m%dT%H%M%S%f")
        safe_to = "".join(ch if ch.isalnum() or ch in "@._-" else "_" for ch in message.to)
        lines = [f"To: {message.to}", f"Template: {message.template}", ""]
        lines += [f"{key}: {value}" for key, value in sorted(message.params.items())]
        path = self._dir / f"{stamp}-{safe_to}-{message.template}.txt"
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        log.info("email_written_to_dev_mailbox", template=message.template)
