from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from ..pre_llm import PreLLMItem


@dataclass(frozen=True)
class GraphLinkProposal:
    source: str
    relation: str
    target: str
    confidence: float


@dataclass(frozen=True)
class LLMInputPackage:
    message_id: str
    sanitized_text: str
    primary_type: str
    confidence: float
    needs_external_llm: bool
    entities: dict[str, list[str]]
    temporal: dict[str, object]
    associations: list[tuple[str, str, str]]
    conflicts: list[str]
    graph_snapshot: dict[str, object]
    security_flags: list[str] = field(default_factory=list)
    security_risk_score: float = 0.0


@dataclass(frozen=True)
class LLMJudgement:
    primary_intent: str
    summary: str
    tags: list[str]
    graph_links: list[GraphLinkProposal]
    recommendations: list[str]
    should_notify_user: bool
    needs_external_llm: bool
    confidence: float
    rationale: list[str] = field(default_factory=list)


class LLMProvider(Protocol):
    def judge(self, package: LLMInputPackage) -> LLMJudgement:
        raise NotImplementedError


def package_from_pre_llm(item: PreLLMItem, graph_snapshot: dict[str, object]) -> LLMInputPackage:
    return LLMInputPackage(
        message_id=item.message.message_id,
        sanitized_text=item.sanitized_text,
        primary_type=item.primary_type.value,
        confidence=item.confidence,
        needs_external_llm=item.needs_llm,
        entities=item.entities,
        temporal=item.temporal,
        associations=item.associations,
        conflicts=[conflict.title for conflict in item.conflicts],
        graph_snapshot=graph_snapshot,
        security_flags=item.security_flags,
        security_risk_score=item.security_risk_score,
    )
