"""Outbound email port (T-015). Messages carry a template name and safe parameters only.

Templates never contain vault data (REQ-NOTIF-003). Links carry only single-use tokens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class EmailMessage:
    to: str
    template: str
    params: dict[str, str] = field(default_factory=dict)


class EmailSender(Protocol):
    async def send(self, message: EmailMessage) -> None: ...
