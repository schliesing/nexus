from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import uuid4


class Channel(str, Enum):
    TELEGRAM = "telegram"
    WHATSAPP = "whatsapp"


@dataclass(frozen=True)
class InboundMessage:
    message_id: str
    channel: Channel
    user_id: str
    text: str
    received_at: datetime
    audio_url: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Task:
    title: str
    due_date: str | None = None
    due_time: str | None = None
    id: str = field(default_factory=lambda: f"task-{uuid4().hex[:12]}")


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    starts_at: datetime
    ends_at: datetime
    topic: str | None = None
    person: str | None = None
    id: str = field(default_factory=lambda: f"event-{uuid4().hex[:12]}")


@dataclass(frozen=True)
class Idea:
    text: str
    topic: str | None = None
    id: str = field(default_factory=lambda: f"idea-{uuid4().hex[:12]}")


@dataclass(frozen=True)
class AuditEvent:
    event_type: str
    request_id: str
    message_id: str
    user_id: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphNode:
    node_type: str
    key: str
    label: str
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GraphEdge:
    source_type: str
    source_key: str
    relation: str
    target_type: str
    target_key: str


@dataclass(frozen=True)
class NotificationMessage:
    title: str
    body: str
    severity: str = "info"
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class PipelineResult:
    kind: str
    reply: str
    graph: Any
    audit_events: list[AuditEvent]
    pre_llm_item: Any | None = None
    transcription: Any | None = None
    llm_judgement: Any | None = None
    calendar_sync_results: list[dict[str, Any]] = field(default_factory=list)
    notification_messages: list[NotificationMessage] = field(default_factory=list)
    task: Task | None = None
    event: CalendarEvent | None = None
    idea: Idea | None = None
    conflicts: list[CalendarEvent] = field(default_factory=list)
    decision: Any | None = None
    insights: list[str] = field(default_factory=list)
    scheduled_reminders: list[str] = field(default_factory=list)
    graph_mutations: dict[str, Any] = field(default_factory=dict)
