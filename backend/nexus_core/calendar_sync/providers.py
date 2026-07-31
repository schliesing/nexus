from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from ..models import CalendarEvent
from .types import CalendarSyncContext, CalendarSyncProvider


@dataclass(frozen=True)
class NoopCalendarSyncProvider:
    provider_name: str = "noop-calendar"

    def sync_event(self, event: CalendarEvent, context: CalendarSyncContext) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "status": "skipped",
            "reason": "no calendar provider configured",
            "event_id": event.id,
        }


@dataclass(frozen=True)
class GoogleCalendarMCPProvider:
    calendar_id: str = "primary"
    provider_name: str = "google-calendar-mcp"

    def sync_event(self, event: CalendarEvent, context: CalendarSyncContext) -> dict[str, Any]:
        # This adapter boundary is where an MCP/plugin call should be made by the app layer.
        # The core returns a deterministic payload so tests never hit a real calendar.
        return {
            "provider": self.provider_name,
            "status": "pending_mcp_dispatch",
            "calendar_id": self.calendar_id,
            "summary": event.title,
            "starts_at": event.starts_at.isoformat(),
            "ends_at": event.ends_at.isoformat(),
            "user_id": context.user_id,
            "source": context.source,
        }


@dataclass(frozen=True)
class GenericCalendarWebhookProvider:
    endpoint_name: str
    provider_name: str = "generic-calendar-webhook"

    def sync_event(self, event: CalendarEvent, context: CalendarSyncContext) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "status": "pending_webhook_dispatch",
            "endpoint_name": self.endpoint_name,
            "summary": event.title,
            "starts_at": event.starts_at.isoformat(),
            "ends_at": event.ends_at.isoformat(),
            "tags": context.tags,
        }

