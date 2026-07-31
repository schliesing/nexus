from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class AgentStep:
    name: str
    status: str
    detail: str


@dataclass(frozen=True)
class AgentRunResult:
    mode: str
    objective: str
    reply: str
    channel_reply: str
    typing_indicator: bool
    steps: list[AgentStep]
    next_actions: list[str] = field(default_factory=list)
