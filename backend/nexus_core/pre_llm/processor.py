from __future__ import annotations

from dataclasses import dataclass, field

from ..calendar import CalendarIndex
from ..models import InboundMessage
from ..security_guardrails import detect_prompt_injection
from .associations import build_associations
from .classifiers import classify_text
from .conflicts import build_candidate_event, detect_conflicts
from .extractors import extract_entities, extract_priority, extract_temporal
from .filters import DeduplicationFilter, is_low_signal
from .normalizer import normalize_text, sanitize_text
from .types import FilteredMessage, InformationType, PreLLMItem, PreLLMReport, TriageStageTrace


TRIAGE_STAGE_NAMES = [
    "sanitize_text",
    "filter_noise",
    "deduplicate",
    "normalize_text",
    "classify_information_type",
    "extract_entities",
    "extract_temporal_signals",
    "extract_priority",
    "build_associations",
    "detect_calendar_conflicts",
    "detect_prompt_injection",
    "decide_llm_need",
]


@dataclass
class PreLLMProcessor:
    calendar: CalendarIndex | None = None
    dedupe: DeduplicationFilter = field(default_factory=DeduplicationFilter)
    llm_confidence_threshold: float = 0.72

    def stage_names(self) -> list[str]:
        return list(TRIAGE_STAGE_NAMES)

    def process_batch(self, messages: list[InboundMessage]) -> PreLLMReport:
        report = PreLLMReport()
        for message in messages:
            filtered = self._filter_message(message)
            if filtered is not None:
                report.filtered.append(filtered)
                continue
            report.items.append(self.process_message(message))
        return report

    def process_message(self, message: InboundMessage) -> PreLLMItem:
        trace: list[TriageStageTrace] = []
        sanitized = sanitize_text(message.text)
        trace.append(TriageStageTrace("sanitize_text", "passed", "pii_and_secrets_redacted"))
        normalized = normalize_text(sanitized)
        trace.append(TriageStageTrace("filter_noise", "passed", "message_has_signal"))
        trace.append(TriageStageTrace("deduplicate", "passed", "message_not_seen"))
        trace.append(TriageStageTrace("normalize_text", "passed", "whitespace_normalized"))
        rule_text = normalize_text(message.text)
        classification = classify_text(rule_text)
        trace.append(
            TriageStageTrace(
                "classify_information_type",
                "passed",
                f"{classification.primary_type.value}:{classification.confidence}",
            )
        )
        entities = extract_entities(rule_text)
        trace.append(TriageStageTrace("extract_entities", "passed", str(entities)))
        temporal = extract_temporal(rule_text, message.received_at)
        trace.append(TriageStageTrace("extract_temporal_signals", "passed", str(temporal)))
        priority = extract_priority(normalized)
        trace.append(TriageStageTrace("extract_priority", "passed", priority.value))
        associations = build_associations(message.message_id, entities)
        trace.append(TriageStageTrace("build_associations", "passed", str(len(associations))))
        candidate_event = None
        if classification.primary_type == InformationType.EVENT:
            candidate_event = build_candidate_event(rule_text, entities, temporal)
        conflicts = detect_conflicts(self.calendar, candidate_event)
        trace.append(TriageStageTrace("detect_calendar_conflicts", "passed", str(len(conflicts))))
        security = detect_prompt_injection(rule_text)
        trace.append(
            TriageStageTrace(
                "detect_prompt_injection",
                "flagged" if security.flags else "passed",
                ",".join(security.flags) or "none",
            )
        )
        needs_llm = self._needs_llm(classification.confidence, conflicts, security.flags)
        trace.append(TriageStageTrace("decide_llm_need", "passed", str(needs_llm)))

        return PreLLMItem(
            message=message,
            sanitized_text=sanitized,
            normalized_text=normalized,
            primary_type=classification.primary_type,
            confidence=classification.confidence,
            priority=priority,
            entities=entities,
            temporal=temporal,
            associations=associations,
            conflicts=conflicts,
            needs_llm=needs_llm,
            security_flags=security.flags,
            security_risk_score=security.risk_score,
            stage_trace=trace,
            reasons=classification.reasons,
        )

    def _filter_message(self, message: InboundMessage) -> FilteredMessage | None:
        if is_low_signal(message.text):
            return FilteredMessage(message.message_id, "conversation: low signal greeting or acknowledgement")
        if self.dedupe.is_duplicate(message.user_id, message.text):
            return FilteredMessage(message.message_id, "duplicate: same normalized content already processed")
        return None

    def _needs_llm(self, confidence: float, conflicts: list[object], security_flags: list[str] | None = None) -> bool:
        if security_flags:
            return True
        if conflicts:
            return False
        return confidence < self.llm_confidence_threshold
