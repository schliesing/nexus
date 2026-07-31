from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..models import CalendarEvent, InboundMessage
from .providers import NoopCalendarSyncProvider
from .types import CalendarSyncContext, CalendarSyncProvider


@dataclass
class CalendarSyncService:
    providers: list[CalendarSyncProvider] = field(default_factory=list)

    def sync_confirmed_event(
        self,
        event: CalendarEvent,
        message: InboundMessage,
        tags: list[str] | None = None,
        graph_links: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        providers = self.providers or [NoopCalendarSyncProvider()]
        context = CalendarSyncContext(
            message=message,
            user_id=message.user_id,
            source=message.channel.value,
            tags=tags or [],
            graph_links=graph_links or [],
        )
        return [provider.sync_event(event, context) for provider in providers]

