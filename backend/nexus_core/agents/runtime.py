from __future__ import annotations

from dataclasses import dataclass
import hashlib

from ..models import PipelineResult
from .types import AgentRunResult, AgentStep


@dataclass
class AgentRuntime:
    mode: str = "autonomous_conversational"
    objective: str = "organize_personal_intelligence"
    expose_reasoning_to_channel: bool = False
    typing_indicator: bool = True

    def coordinate(self, result: PipelineResult) -> AgentRunResult:
        steps = [
            AgentStep("read_pipeline_result", "done", f"kind={result.kind}"),
            AgentStep("review_pre_llm_trace", "done", self._trace_summary(result)),
            AgentStep("review_llm_judgement", "done", self._judgement_summary(result)),
        ]
        next_actions: list[str] = []

        if result.notification_messages:
            steps.append(AgentStep("confirm_note_creation", "done", "note receipt prepared"))
            steps.append(AgentStep("surface_connection_insights", "done", "graph insight notifications prepared"))
            next_actions.append("Enviar resumo de missão concluída ao canal de origem.")
            next_actions.append("Mostrar ligações novas e padrões observados.")

        if result.kind == "conflict":
            steps.append(AgentStep("protect_calendar", "done", "conflict detected before sync"))
            next_actions.append("Sugerir alternativa de horário antes de criar evento.")

        if result.kind == "conversation":
            next_actions.append("Responder de forma curta sem registrar no grafo.")

        if not next_actions:
            next_actions.append("Responder com confirmação curta e registrar no grafo.")

        return AgentRunResult(
            mode=self.mode,
            objective=self.objective,
            reply=self._reply(result),
            channel_reply=self._channel_reply(result),
            typing_indicator=self.typing_indicator,
            steps=steps,
            next_actions=next_actions,
        )

    def _reply(self, result: PipelineResult) -> str:
        if result.notification_messages:
            return "\n\n".join(f"{notice.title}\n{notice.body}" for notice in result.notification_messages)
        return result.reply

    def _channel_reply(self, result: PipelineResult) -> str:
        """Return only user-facing text — the brain's own reply.

        The brain already writes a humanized, context-aware answer. We only
        scrub any internal fragment that could leak (defense in depth).
        """
        reply = result.reply or ""
        blocked_fragments = (
            "stage_trace",
            "review_pre_llm_trace",
            "review_llm_judgement",
            "read_pipeline_result",
            "<think>",
            "</think>",
        )
        for fragment in blocked_fragments:
            reply = reply.replace(fragment, "")
        return reply.strip()

    def _conversational_channel_reply(self, result: PipelineResult) -> str:
        if result.kind == "conversation":
            return result.reply.strip()

        if result.kind == "task" and result.task is not None:
            prefix = _stable_choice(
                result.task.title,
                [
                    "Anotei como tarefa:",
                    "Ficou assim:",
                    "Coloquei na lista:",
                    "Organizei a tarefa:",
                ],
            )
            due = _task_due_text(result.task.due_date, result.task.due_time)
            return f"{prefix} {result.task.title}.{due}"

        if result.kind == "event" and result.event is not None:
            when = result.event.starts_at.strftime("%d/%m %H:%M")
            return f"Fechado, Rafa. Agendei: {result.event.title}, em {when}."

        if result.kind == "conflict" and result.event is not None:
            conflict = result.conflicts[0].title if result.conflicts else "outro compromisso"
            return f"Rafa, segurei esse agendamento porque bate com {conflict}. Quer que eu procure outro horario?"

        if result.kind == "idea" and result.idea is not None:
            summary = result.llm_judgement.summary if result.llm_judgement else result.idea.text
            tags = []
            if result.llm_judgement:
                tags = [tag for tag in result.llm_judgement.tags[:3] if tag]
            tag_text = f" Tags: {', '.join(tags)}." if tags else ""
            prefix = _stable_choice(
                result.idea.text,
                [
                    "Boa, Rafa.",
                    "Essa vale guardar.",
                    "Capturei a ideia.",
                    "Ficou registrada como ideia.",
                ],
            )
            return f"{prefix} Vou guardar assim: {summary}{tag_text}"

        return ""

    def _trace_summary(self, result: PipelineResult) -> str:
        if not result.pre_llm_item:
            return "no pre-llm item"
        return " -> ".join(stage.name for stage in result.pre_llm_item.stage_trace)

    def _judgement_summary(self, result: PipelineResult) -> str:
        if not result.llm_judgement:
            return "no judgement"
        return f"intent={result.llm_judgement.primary_intent}; tags={','.join(result.llm_judgement.tags)}"


def _stable_choice(seed: str, options: list[str]) -> str:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    index = int.from_bytes(digest[:4], "big") % len(options)
    return options[index]


def _task_due_text(due_date: str | None, due_time: str | None) -> str:
    if due_date and due_time:
        return f" Até {_format_date(due_date)}, {due_time}."
    if due_date:
        return f" Até {_format_date(due_date)}."
    if due_time:
        return f" Até {due_time}."
    return ""


def _format_date(value: str) -> str:
    parts = value.split("-")
    if len(parts) == 3:
        return f"{parts[2]}/{parts[1]}"
    return value
