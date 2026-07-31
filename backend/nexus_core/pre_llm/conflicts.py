from __future__ import annotations

from datetime import datetime, timedelta, timezone

from ..calendar import CalendarIndex
from ..models import CalendarEvent


def build_candidate_event(text: str, entities: dict[str, list[str]], temporal: dict[str, object]) -> CalendarEvent | None:
    dates = temporal.get("dates") or []
    times = temporal.get("times") or []
    if not dates or not times:
        return None

    starts_at = datetime.fromisoformat(f"{dates[0]}T{times[0]}:00").replace(tzinfo=timezone.utc)
    duration = int(temporal.get("duration_minutes") or 60)
    people = entities.get("people", [])
    projects = entities.get("projects", [])
    return CalendarEvent(
        title=_event_title(text),
        starts_at=starts_at,
        ends_at=starts_at + timedelta(minutes=duration),
        person=people[0] if people else None,
        topic=projects[0] if projects else None,
    )


def detect_conflicts(calendar: CalendarIndex | None, candidate: CalendarEvent | None) -> list[CalendarEvent]:
    if calendar is None or candidate is None:
        return []
    return calendar.find_conflicts(candidate)


def _event_title(text: str) -> str:
    lowered = text.lower()
    for marker in (" em 20", " no dia 20"):
        index = lowered.find(marker)
        if index > 0:
            return text[:index].strip(" :")
    return text.strip()

