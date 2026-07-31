from __future__ import annotations

from dataclasses import dataclass, field

from .models import CalendarEvent


@dataclass
class CalendarIndex:
    events: list[CalendarEvent] = field(default_factory=list)

    def find_conflicts(self, candidate: CalendarEvent) -> list[CalendarEvent]:
        conflicts: list[CalendarEvent] = []
        for event in self.events:
            if candidate.starts_at < event.ends_at and candidate.ends_at > event.starts_at:
                conflicts.append(event)
        return conflicts

    def add(self, event: CalendarEvent) -> None:
        self.events.append(event)

