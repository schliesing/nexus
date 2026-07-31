from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from ..models import CalendarEvent, InboundMessage


class InformationType(str, Enum):
    TASK = "task"
    REMINDER = "reminder"
    EVENT = "event"
    IDEA = "idea"
    PROJECT_UPDATE = "project_update"
    QUESTION = "question"
    CONTACT_NOTE = "contact_note"
    UNKNOWN = "unknown"


class Priority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


@dataclass(frozen=True)
class Classification:
    primary_type: InformationType
    confidence: float
    reasons: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class FilteredMessage:
    message_id: str
    reason: str


@dataclass(frozen=True)
class TriageStageTrace:
    name: str
    status: str
    detail: str = ""


@dataclass
class PreLLMItem:
    message: InboundMessage
    sanitized_text: str
    normalized_text: str
    primary_type: InformationType
    confidence: float
    priority: Priority
    entities: dict[str, list[str]]
    temporal: dict[str, Any]
    associations: list[tuple[str, str, str]]
    conflicts: list[CalendarEvent]
    needs_llm: bool
    security_flags: list[str] = field(default_factory=list)
    security_risk_score: float = 0.0
    stage_trace: list[TriageStageTrace] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class PreLLMReport:
    items: list[PreLLMItem] = field(default_factory=list)
    filtered: list[FilteredMessage] = field(default_factory=list)

    @property
    def needs_llm_count(self) -> int:
        return sum(1 for item in self.items if item.needs_llm)
