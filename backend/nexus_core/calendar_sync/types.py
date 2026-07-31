from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

from ..models import CalendarEvent, InboundMessage


@dataclass(frozen=True)
class CalendarSyncContext:
    message: InboundMessage
    user_id: str
    source: str
    tags: list[str] = field(default_factory=list)
    graph_links: list[str] = field(default_factory=list)


class CalendarSyncProvider(Protocol):
    def sync_event(self, event: CalendarEvent, context: CalendarSyncContext) -> dict[str, Any]:
        raise NotImplementedError

