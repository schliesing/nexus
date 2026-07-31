from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone

from .brain import BrainContext, NexusBrain
from .brain.context import ConversationTurn
from .brain.schema import BrainDecision
from .calendar import CalendarIndex
from .calendar_sync import CalendarSyncService
from .conversation import ConversationStore
from .executor import DecisionExecutor
from .graph import IntelligenceGraph
from .llm.types import GraphLinkProposal, LLMJudgement
from .models import InboundMessage, PipelineResult
from .observability import audit, new_request_id
from .pre_llm import PreLLMProcessor
from .proactive import ReminderStore
from .rsi.telemetry import resolve_telemetry
from .security import validate_webhook_secret
from .transcription import VoiceTranscriptionService

try:
    from zoneinfo import ZoneInfo

    _LOCAL_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    _LOCAL_TZ = None


@dataclass(frozen=True)
class PipelineConfig:
    webhook_secret: str


class NexusPipeline:
    """Pipeline com o LLM no comando.

    Ordem: seguranca -> transcricao -> pre-LLM como DICAS -> cerebro decide tudo
    -> executor materializa (grafo, calendario, lembretes) -> memoria conversacional.
    O cerebro gera a propria resposta humanizada; nada de templates fixos.
    """

    def __init__(
        self,
        config: PipelineConfig,
        graph: IntelligenceGraph,
        calendar: CalendarIndex,
        transcription: VoiceTranscriptionService | None = None,
        brain: NexusBrain | None = None,
        conversation: ConversationStore | None = None,
        reminders: ReminderStore | None = None,
        calendar_sync: CalendarSyncService | None = None,
        memory_atlas: object | None = None,
    ):
        self.config = config
        self.graph = graph  # mantido por compat; o processamento usa grafo efêmero por mensagem
        self.calendar = calendar
        self.pre_llm = PreLLMProcessor(calendar=calendar)
        self.transcription = transcription or VoiceTranscriptionService()
        self.brain = brain  # NexusBrain (com telemetria) é construído abaixo se None
        self.conversation = conversation or ConversationStore()
        self.reminders = reminders or ReminderStore()
        self.calendar_sync = calendar_sync or CalendarSyncService()
        # Fonte ÚNICA de verdade do grafo = SQLite (memory_atlas). O contexto do
        # cérebro é lido dele; cada mensagem grava só o seu delta. Sem isso (testes),
        # cai no grafo efêmero local.
        self.memory_atlas = memory_atlas
        # RSI Fase 0: a store (se tiver log_event) vira o sink de telemetria.
        # O cérebro recebe o mesmo sink pra gravar 'brain.degraded' (o "soluço").
        self.telemetry = resolve_telemetry(memory_atlas)
        if brain is None:
            # store=memory_atlas => o cérebro usa o prompt EVOLUÍDO (promptbreeder) quando ligado.
            self.brain = NexusBrain(telemetry=self.telemetry, store=memory_atlas)

    def handle_message(self, message: InboundMessage, provided_secret: str | None) -> PipelineResult:
        turn_id = new_request_id()
        if not validate_webhook_secret(provided_secret, self.config.webhook_secret):
            raise PermissionError("invalid webhook secret")

        # RSI: correlaciona feedback ("você não entendeu") com o turno anterior.
        prev_turn = ""
        if self.memory_atlas is not None:
            prev_turn = self.memory_atlas.get_setting(f"last_turn:{message.user_id}", "")
            self.memory_atlas.set_setting(f"last_turn:{message.user_id}", turn_id)

        audit_events = [audit("pipeline.started", message, channel=message.channel.value)]
        working_message = message

        # Grafo EFÊMERO por mensagem = só o delta desta interação. Persistir só
        # ele (no main) torna a escrita incremental: nunca reescrevemos o caderno
        # inteiro, então uma cópia velha em memória não tem como sobrescrever nada.
        graph = IntelligenceGraph()
        # Calendário de conflitos também a partir do SQLite (fonte única): detecta
        # choque contra eventos já salvos, sobrevive a restart e independe do processo.
        if self.memory_atlas is not None:
            calendar = CalendarIndex(events=list(self.memory_atlas.load_events()))
        else:
            calendar = self.calendar
        executor = DecisionExecutor(graph=graph, calendar=calendar, reminders=self.reminders)

        stt_uncertain = False
        transcription_result = self.transcription.transcribe_message(message)
        if transcription_result is not None:
            working_message = self.transcription.message_with_transcript(message, transcription_result)
            audit_events.append(
                audit(
                    "voice.transcribed",
                    working_message,
                    provider=transcription_result.provider,
                    model=transcription_result.model,
                    confidence=transcription_result.confidence,
                )
            )
            meta = transcription_result.metadata or {}
            empty = not transcription_result.text.strip()
            low_quality = bool(meta.get("stt_low_quality"))
            # Áudio VAZIO: não há texto nenhum — pede reenvio (única coisa a fazer).
            if empty:
                self.telemetry.log_event(
                    event_type="voice.empty", component="stt", site="reactive",
                    turn_id=turn_id, user_id=message.user_id, message_id=message.message_id,
                    severity="warning", ok=0, confidence=transcription_result.confidence,
                )
                return self._conversation_result(
                    working_message,
                    "Pô, Rafa, não consegui entender esse áudio direito. Me manda de novo ou escreve pra mim?",
                    audit_events,
                    transcription_result,
                    graph,
                )
            # Áudio de BAIXA QUALIDADE (texto não-vazio, mas o STT pode ter TROCADO palavras):
            # não barra mais. Vai pro cérebro AVISADO — ele infere o provável pelo contexto OU
            # pergunta só a palavra duvidosa ("é 'frango assado'?"), em vez de um "não entendi" seco.
            if low_quality:
                self.telemetry.log_event(
                    event_type="voice.low_quality", component="stt", site="reactive",
                    turn_id=turn_id, user_id=message.user_id, message_id=message.message_id,
                    severity="warning", ok=0, confidence=transcription_result.confidence,
                    details={
                        "mean_avg_logprob": meta.get("stt_mean_avg_logprob"),
                        "max_no_speech_prob": meta.get("stt_max_no_speech_prob"),
                        "chars": meta.get("stt_chars"),
                    },
                )
                stt_uncertain = True

        # RSI: o Rafa reclamou? Registra como auto-observação ligada ao turno
        # anterior. É o elo que faltava — agora o Nexus tem o que consultar
        # quando perguntado "você está com problema?".
        if _detect_negative_feedback(working_message.text):
            self.telemetry.log_event(
                event_type="user.negative_feedback", component="channel", site="reactive",
                turn_id=turn_id, user_id=working_message.user_id,
                message_id=working_message.message_id, severity="warning", ok=1,
                details={"refers_to_turn": prev_turn or None, "snippet": working_message.text[:120]},
            )

        # Pre-LLM roda como DICA/seguranca, nao como decisor.
        pre_item = self.pre_llm.process_message(working_message)
        audit_events.append(
            audit(
                "pre_llm.hints",
                working_message,
                type=pre_item.primary_type.value,
                security=",".join(pre_item.security_flags) or "none",
            )
        )

        context = self._build_context(working_message, pre_item, graph, stt_uncertain=stt_uncertain)
        decision = self.brain.think(context)
        # Fase 6 — BUSCA WEB: se o cérebro pediu uma pesquisa, executa e re-pensa com o resultado.
        decision = self._maybe_web_search(decision, context)
        audit_events.append(
            audit(
                "brain.decided",
                working_message,
                intent=decision.intent,
                remember=decision.should_remember,
                confidence=decision.confidence,
            )
        )

        # Situação do dia → settings (tabela própria), persiste mesmo em papo casual.
        # A FICHA (profile) NÃO é aplicada aqui: ela é gravada DEPOIS do record_pipeline_result
        # (em main._handle_message), senão o _upsert_node do person:rafael — que não carrega o
        # profile — sobrescreveria os campos da ficha. A ficha tem que ser a ÚLTIMA palavra.
        if self.memory_atlas is not None and decision.day_status and decision.day_status.strip():
            try:
                today = self._now_local().strftime("%Y-%m-%d")
                self.memory_atlas.set_setting(f"day_status:{today}", decision.day_status.strip()[:200])
            except Exception:
                pass

        auto_reminders, auto_leads = True, [60, 30]
        if self.memory_atlas is not None:
            auto_reminders = self.memory_atlas.get_setting("auto_reminders", "on") != "off"
            raw_leads = self.memory_atlas.get_setting("auto_reminder_leads", "60,30")
            parsed = [int(x) for x in raw_leads.split(",") if x.strip().isdigit()]
            auto_leads = parsed or [60, 30]
        outcome = executor.apply(
            decision,
            user_id=working_message.user_id,
            chat_id=str(working_message.metadata.get("reply_chat_id") or "") or None,
            auto_reminders=auto_reminders,
            auto_reminder_leads=auto_leads,
        )
        if outcome.scheduled_reminders:
            audit_events.append(
                audit("reminders.scheduled", working_message, count=len(outcome.scheduled_reminders))
            )

        calendar_sync_results: list[dict] = []
        for event in outcome.events:
            results = self.calendar_sync.sync_confirmed_event(
                event,
                working_message,
                tags=[link.relation for link in decision.graph_links],
                graph_links=[f"{link.source}-{link.relation}-{link.target}" for link in decision.graph_links],
            )
            calendar_sync_results.extend(results)
        if calendar_sync_results:
            audit_events.append(audit("calendar.synced", working_message, providers=len(calendar_sync_results)))

        # Memoria conversacional: registra os dois lados.
        self.conversation.append(working_message.user_id, "user", working_message.text)
        self.conversation.append(working_message.user_id, "nexus", decision.reply)

        kind = self._kind_for(decision, outcome)
        audit_events.append(audit("pipeline.completed", working_message, kind=kind))

        return PipelineResult(
            kind=kind,
            reply=decision.reply,
            graph=graph,
            audit_events=audit_events,
            pre_llm_item=pre_item,
            transcription=transcription_result,
            llm_judgement=_judgement_from_decision(decision),
            decision=decision,
            insights=decision.insights,
            scheduled_reminders=outcome.scheduled_reminders,
            calendar_sync_results=calendar_sync_results,
            graph_mutations={
                "completed": outcome.completed,
                "deleted": outcome.deleted,
                "merges": outcome.merges,
            },
            task=outcome.tasks[0] if outcome.tasks else None,
            event=outcome.events[0] if outcome.events else None,
            idea=outcome.ideas[0] if outcome.ideas else None,
            conflicts=outcome.conflicts,
        )

    def _maybe_web_search(self, decision: BrainDecision, context: BrainContext) -> BrainDecision:
        """Se o cérebro pediu pesquisa (web_search), busca na web e RE-PENSA com o resultado — 1
        rodada só (sem loop). Degradação graciosa: flag off, sem chave, ou falha => decisão original
        intacta. NUNCA derruba o fluxo. A 2ª passada recebe `web_result` e responde + cria os nós."""
        query = (getattr(decision, "web_search", None) or "").strip()
        if not query:
            return decision
        try:
            from .web import web_search, web_search_enabled
            if not web_search_enabled():
                return decision
            result = web_search(query)
        except Exception:
            return decision
        if not result:
            return decision  # busca falhou/vazia: mantém a resposta que o cérebro já deu
        if self.memory_atlas is not None:
            try:
                self.memory_atlas.log_event(
                    event_type="web.search", component="pipeline",
                    details={"query": query[:120], "sources": len(result.get("sources", []))},
                )
            except Exception:
                pass
        from dataclasses import replace
        try:
            return self.brain.think(replace(context, web_result=result))
        except Exception:
            return decision

    def _build_context(self, message: InboundMessage, pre_item, graph: IntelligenceGraph, stt_uncertain: bool = False) -> BrainContext:
        history = self.conversation.recent(message.user_id, limit=12)
        # Fonte única: lê o estado real do SQLite. Sem memory_atlas (testes), usa o grafo local.
        if self.memory_atlas is not None:
            existing_items = self.memory_atlas.editable_items(now=self._now_local())
            graph_nodes = self.memory_atlas.node_refs()
        else:
            existing_items = []
            for (node_type, key), node in graph.nodes.items():
                if node_type not in {"task", "event", "idea"} or str(key).startswith("memory:"):
                    continue
                props = node.properties or {}
                when = props.get("due_date") or props.get("starts_at") or ""
                if props.get("due_time"):
                    when = f"{when} {props['due_time']}".strip()
                existing_items.append(
                    {"key": f"{node_type}:{key}", "type": node_type, "label": node.label,
                     "when": when, "status": props.get("status", "open")}
                )
            graph_nodes = [f"{t}:{k}" for (t, k) in graph.nodes.keys()]
        open_tasks = [it["label"] for it in existing_items if it.get("type") == "task"]
        # Memória Relevante (RAG): busca o conteúdo relevante ao ASSUNTO da mensagem.
        # Gated por NEXUS_MEMORY_RAG_ENABLED; só leitura, nunca derruba o fluxo.
        relevant_memories: list[dict] = []
        self_profile: dict = {}
        missing_profile: list[dict] = []
        day_status: str = ""
        weekly_activity: list[dict] = []
        if self.memory_atlas is not None:
            try:
                from .rsi.config import memory_rag_enabled
                if memory_rag_enabled():
                    relevant_memories = self.memory_atlas.search_relevant_nodes(
                        message.text, limit=8, now=self._now_local()
                    )
            except Exception:
                relevant_memories = []
            # Ficha central do Rafa (pre-form) — contexto-base de toda resposta + o que falta perguntar.
            try:
                from .profile import missing_fields
                self_profile = self.memory_atlas.get_self_profile()
                missing_profile = missing_fields(self_profile)
            except Exception:
                self_profile, missing_profile = {}, []
            # Situação de hoje (ex.: "trabalhando de casa") — só vale pro dia corrente.
            try:
                today = self._now_local().strftime("%Y-%m-%d")
                day_status = self.memory_atlas.get_setting(f"day_status:{today}", "")
            except Exception:
                day_status = ""
            # Rotina da semana (contagens) — pro cérebro responder "treinei quantos dias?".
            try:
                weekly_activity = self.memory_atlas.activity_counts(days=7)
            except Exception:
                weekly_activity = []
        return BrainContext(
            message_text=message.text,
            now=self._now_local(),
            history=history,
            entity_hints=pre_item.entities,
            temporal_hints=pre_item.temporal,
            graph_nodes=graph_nodes,
            open_tasks=open_tasks,
            existing_items=existing_items,
            security_flags=pre_item.security_flags,
            relevant_memories=relevant_memories,
            self_profile=self_profile,
            missing_profile_fields=missing_profile,
            day_status=day_status,
            stt_uncertain=stt_uncertain,
            weekly_activity=weekly_activity,
        )

    def _now_local(self) -> datetime:
        now = datetime.now(timezone.utc)
        if _LOCAL_TZ is not None:
            return now.astimezone(_LOCAL_TZ)
        return now

    def _kind_for(self, decision: BrainDecision, outcome) -> str:
        if outcome.conflicts:
            return "conflict"
        if outcome.tasks:
            return "task"
        if outcome.events:
            return "event"
        if outcome.ideas:
            return "idea"
        if decision.should_remember and decision.memories:
            mem_type = decision.memories[0].type
            return mem_type if mem_type else "note"
        return "conversation"

    def _conversation_result(self, message, reply, audit_events, transcription_result, graph) -> PipelineResult:
        self.conversation.append(message.user_id, "user", message.text)
        self.conversation.append(message.user_id, "nexus", reply)
        return PipelineResult(
            kind="conversation",
            reply=reply,
            graph=graph,
            audit_events=audit_events,
            transcription=transcription_result,
        )


# Sinais PT-BR de que o Rafa não ficou satisfeito com a resposta anterior.
# Conservador de propósito (evita falso-positivo em conversa normal).
_NEGATIVE_FEEDBACK_RE = re.compile(
    r"\b("
    r"n[ãa]o\s+entend(eu|i|este)|"
    r"t[áa]\s+errado|"
    r"n[ãa]o\s+(era|foi)\s+isso|"
    r"de\s+novo|"
    r"voc[êe]\s+(falhou|errou|n[ãa]o\s+(entend|consegu|ouv|escut))|"
    r"n[ãa]o\s+(consegu|ouv|escut)|"
    r"t[áa]\s+com\s+problema|"
    r"(t[áa]|est[áa])\s+(bug|quebrad|ruim)|"
    r"resposta\s+(errada|ruim)|"
    r"n[ãa]o\s+foi\s+bem\s+isso"
    r")\b",
    re.IGNORECASE | re.UNICODE,
)


def _detect_negative_feedback(text: str) -> bool:
    return bool(text and _NEGATIVE_FEEDBACK_RE.search(text))


def _judgement_from_decision(decision: BrainDecision) -> LLMJudgement:
    summary = decision.memories[0].summary if decision.memories else decision.reply
    tags: list[str] = []
    for memory in decision.memories:
        tags.extend(memory.tags)
    return LLMJudgement(
        primary_intent=decision.intent,
        summary=summary or decision.reply,
        tags=list(dict.fromkeys(tags)),
        graph_links=[
            GraphLinkProposal(source=link.source, relation=link.relation, target=link.target, confidence=link.confidence)
            for link in decision.graph_links
        ],
        recommendations=decision.insights,
        should_notify_user=decision.should_remember,
        needs_external_llm=True,
        confidence=decision.confidence,
        rationale=["nexus_brain_decision"],
    )
