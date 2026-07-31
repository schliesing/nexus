from __future__ import annotations

import os
from collections.abc import Mapping

from .providers import GenericCalendarWebhookProvider, GoogleCalendarMCPProvider, NoopCalendarSyncProvider
from .service import CalendarSyncService


SUPPORTED_CALENDAR_SYNC_PROVIDERS = {
    "",
    "noop",
    "none",
    "google-calendar-mcp",
    "generic-webhook",
}


def build_calendar_sync_service_from_env(values: Mapping[str, str] | None = None) -> CalendarSyncService:
    env = values if values is not None else os.environ
    provider = _value(env, "CALENDAR_SYNC_PROVIDER", "noop").lower()
    if provider not in SUPPORTED_CALENDAR_SYNC_PROVIDERS:
        raise ValueError(
            f"Unsupported CALENDAR_SYNC_PROVIDER={provider!r}. "
            f"Supported providers: {', '.join(sorted(SUPPORTED_CALENDAR_SYNC_PROVIDERS - {''}))}."
        )

    if provider in {"", "noop", "none"}:
        return CalendarSyncService(providers=[NoopCalendarSyncProvider()])

    if provider == "google-calendar-mcp":
        return CalendarSyncService(
            providers=[
                GoogleCalendarMCPProvider(
                    calendar_id=_value(env, "GOOGLE_CALENDAR_ID", "primary"),
                )
            ]
        )

    return CalendarSyncService(
        providers=[
            GenericCalendarWebhookProvider(
                endpoint_name=_value(env, "CALENDAR_WEBHOOK_ENDPOINT_NAME", "calendar-webhook"),
            )
        ]
    )


def _value(env: Mapping[str, str], key: str, default: str) -> str:
    value = env.get(key, default)
    return value.strip() if value.strip() else default
