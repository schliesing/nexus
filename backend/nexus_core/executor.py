from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .brain.schema import BrainDecision
from .calendar import CalendarIndex
from .graph import IntelligenceGraph
from .identity import canonical_key, slugify
from .models import CalendarEvent, Idea, Task
from .proactive import ReminderStore

try:
    from zoneinfo import ZoneInfo

    _LOCAL_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    _LOCAL_TZ = None


@dataclass
class ExecutionOutcome:
    tasks: list[Task] = field(default_factory=list)
    events: list[CalendarEvent] = field(default_factory=list)
    ideas: list[Idea] = field(default_factory=list)
    scheduled_reminders: list[str] = field(default_factory=list)
    conflicts: list[CalendarEvent] = field(default_factory=list)
    completed: list[tuple[str, str]] = field(default_factory=list)  # (type, key)
    deleted: list[tuple[str, str]] = field(default_factory=list)
    merges: list[tuple[str, str, str, str]] = field(default_factory=list)  # (ftype,fkey,itype,ikey)


@dataclass
class DecisionExecutor:
    """Aplica a decisao do cerebro no mundo: grafo, calendario e lembretes.

    Diferente do desenho antigo: (1) sem guard impedindo o cerebro de criar nos;
    (2) identidade CANONICA (assunto+dia) — re-mencionar atualiza em vez de duplicar;
    (3) o cerebro pode editar o que ja existe: corrigir, concluir, apagar e mesclar.
    """

    graph: IntelligenceGraph
    calendar: CalendarIndex
    reminders: ReminderStore | None = None

    def apply(
        self,
        decision: BrainDecision,
        *,
        user_id: str,
        chat_id: str | None,
        auto_reminders: bool = True,
        auto_reminder_leads: list[int] | None = None,
    ) -> ExecutionOutcome:
        outcome = ExecutionOutcome()
        auto_reminder_leads = auto_reminder_leads or [60, 30]

        # 1) Edicoes do que ja existe primeiro (corrigir/concluir/apagar/mesclar).
        self._apply_merges(decision, outcome)
        self._apply_completions(decision, outcome)
        self._apply_deletions(decision, outcome)

        # 2) Tarefas (canonicas; `key` referencia item existente -> atualiza).
        for task_out in decision.tasks:
            title = task_out.title.strip()
            due_date = _clean(task_out.due_date)
            key = _strip_type(task_out.key) or canonical_key(title, due_date)
            task = Task(title=title, due_date=due_date, due_time=_clean(task_out.due_time), id=key)
            # `promise` só é passado quando True: put_node faz MERGE, então uma task que já é
            # promessa NUNCA perde a flag num update posterior (invariante do follow-through).
            promise_prop = {"promise": True} if getattr(task_out, "promise", False) else {}
            self.graph.put_node(
                "task", key, title, due_date=due_date, due_time=task.due_time, status="open", **promise_prop
            )
            outcome.tasks.append(task)

        # 3) Eventos (canonicos).
        for event_out in decision.events:
            starts_at = _parse_local(event_out.date, event_out.time)
            if starts_at is None:
                continue
            title = event_out.title.strip()
            key = _strip_type(event_out.key) or canonical_key(title, event_out.date.strip())
            event = CalendarEvent(
                title=title,
                starts_at=starts_at,
                ends_at=starts_at + timedelta(minutes=max(event_out.duration_min, 1)),
                person=_clean(event_out.person),
                id=key,
            )
            # "Atualização" = já existe um evento com essa key no calendário (vindo do SQLite).
            updating = any(existing.id == key for existing in self.calendar.events)
            conflicts = [c for c in self.calendar.find_conflicts(event) if c.id != key]
            if conflicts and not updating:
                outcome.conflicts.extend(conflicts)
                continue
            self.calendar.events = [e for e in self.calendar.events if e.id != key]
            self.calendar.add(event)
            self.graph.put_node(
                "event",
                key,
                title,
                starts_at=event.starts_at.isoformat(),
                ends_at=event.ends_at.isoformat(),
                duration_min=event_out.duration_min,
            )
            if event.person:
                pkey = slugify(event.person)
                self.graph.put_node("person", pkey, event.person)
                self.graph.add_edge("event", key, "with_person", "person", pkey)
            outcome.events.append(event)

        # 4) Memorias (ideias/notas). `key` referencia no existente -> ATUALIZA (concatena);
        #    senao, chave canonica do label cria um no novo.
        for memory in decision.memories:
            if memory.type in {"task", "event"}:
                continue
            ref_type, ref_key = _memory_ref(memory.key)
            node_type = ref_type or memory.type or "note"
            label = memory.label.strip()
            key = ref_key or canonical_key(label)
            info_class = getattr(memory, "info_class", "personal") or "personal"
            if node_type == "idea":
                idea = Idea(text=label, topic=_first(memory.tags), id=key)
                self.graph.put_node("idea", key, label, summary=memory.summary, info_class=info_class)
                outcome.ideas.append(idea)
            else:
                self.graph.put_node(node_type, key, label, summary=memory.summary, info_class=info_class)

        # 5) Conexoes neurais propostas pelo cerebro (sem guard).
        #    Links NAO criam placeholders de task/event/idea. Quando o cerebro referencia
        #    um evento/tarefa que ELE acabou de criar (com uma key inventada diferente da
        #    canonica), RELIGAMOS essa referencia ao no canonico real criado nesta mensagem,
        #    para que as coligacoes (evento<->personagem) realmente se conectem.
        structured = {"task", "event", "idea"}
        created = {
            "task": [t.id for t in outcome.tasks],
            "event": [e.id for e in outcome.events],
            "idea": [i.id for i in outcome.ideas],
        }
        for link in decision.graph_links:
            s_type, s_raw = _resolve_link_ref(*_split_ref(link.source), structured, created)
            t_type, t_raw = _resolve_link_ref(*_split_ref(link.target), structured, created)
            if not s_raw or not t_raw:
                continue
            # Personagens/conceitos têm key NORMALIZADA (slug) para "Pedro" e "pedro"
            # não virarem dois nós. Estruturados (task/event/idea) já vêm com key canônica.
            s_key = s_raw if s_type in structured else slugify(s_raw)
            t_key = t_raw if t_type in structured else slugify(t_raw)
            if s_type not in structured:
                self.graph.put_node(s_type, s_key, _pretty_label(s_raw))
            if t_type not in structured:
                self.graph.put_node(t_type, t_key, _pretty_label(t_raw))
            if self.graph.has_node(s_type, s_key) and self.graph.has_node(t_type, t_key):
                self.graph.add_edge(s_type, s_key, link.relation or "relates_to", t_type, t_key)

        # Tudo emana do Rafa: o usuário é o nó CENTRAL. Conecta automaticamente cada
        # tarefa/evento a ele, mesmo que o cérebro não tenha ligado explicitamente.
        if outcome.tasks or outcome.events:
            self.graph.put_node("person", "rafael", "Rafael")
            for created_task in outcome.tasks:
                self.graph.add_edge("person", "rafael", "involves", "task", created_task.id)
            for created_event in outcome.events:
                self.graph.add_edge("person", "rafael", "involves", "event", created_event.id)

        # 6) Lembretes proativos — só quando o botão "Lembretes" está ligado.
        if self.reminders is not None and chat_id and auto_reminders:
            covered: set[str] = set()
            for reminder in decision.reminders:
                due_at = _parse_iso_local(reminder.due_at)
                if due_at is None:
                    continue
                reminder_id = self.reminders.schedule(
                    user_id=user_id,
                    chat_id=str(chat_id),
                    label=reminder.label.strip(),
                    due_at=due_at,
                    lead_minutes=reminder.lead_minutes or auto_reminder_leads,
                )
                outcome.scheduled_reminders.append(reminder_id)
                covered.add(slugify(reminder.label))
            # GARANTIA: todo evento com hora ganha lembrete automático, mesmo que o
            # cérebro não tenha proposto um. É o "marquei horário => já lembra antes".
            for event in outcome.events:
                if slugify(event.title) in covered:
                    continue
                due_local = event.starts_at.replace(tzinfo=None)
                reminder_id = self.reminders.schedule(
                    user_id=user_id,
                    chat_id=str(chat_id),
                    label=event.title,
                    due_at=due_local,
                    lead_minutes=auto_reminder_leads,
                )
                outcome.scheduled_reminders.append(reminder_id)

        return outcome

    def _apply_merges(self, decision: BrainDecision, outcome: ExecutionOutcome) -> None:
        for op in decision.merge:
            f_type, f_key = _split_ref(op.from_key)
            i_type, i_key = _split_ref(op.into_key)
            if not f_key or not i_key:
                continue
            self.graph.merge_nodes(f_type, f_key, i_type, i_key)
            outcome.merges.append((f_type, f_key, i_type, i_key))
            self._cancel_reminders_for(f_key)

    def _apply_completions(self, decision: BrainDecision, outcome: ExecutionOutcome) -> None:
        for ref in decision.complete:
            node_type, key = _split_ref(ref)
            if not key:
                continue
            if self.graph.has_node(node_type, key):
                self.graph.put_node(node_type, key, status="done")
            outcome.completed.append((node_type, key))
            self._cancel_reminders_for(key)

    def _apply_deletions(self, decision: BrainDecision, outcome: ExecutionOutcome) -> None:
        for ref in decision.delete:
            node_type, key = _split_ref(ref)
            if not key:
                continue
            self.graph.remove_node(node_type, key)
            self.calendar.events = [e for e in self.calendar.events if e.id != key]
            outcome.deleted.append((node_type, key))
            self._cancel_reminders_for(key)

    def _cancel_reminders_for(self, key: str) -> None:
        if self.reminders is None:
            return
        # key canonica e "slug|data"; o slug do label do lembrete costuma bater.
        slug = key.split("|", 1)[0]
        try:
            self.reminders.cancel_matching(slug)
        except Exception:  # pragma: no cover - cancelamento e best-effort
            pass


def _clean(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text.lower() in {"null", "none", ""}:
        return None
    return text


def _first(values: list[str]) -> str | None:
    return values[0] if values else None


def _strip_type(ref: str | None) -> str | None:
    """Aceita 'task:slug|data' ou 'slug|data' e devolve a key de grafo (sem prefixo de tipo)."""
    if not ref:
        return None
    ref = ref.strip()
    if not ref:
        return None
    for prefix in ("task:", "event:", "idea:", "note:"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def _memory_ref(ref: str | None) -> tuple[str | None, str | None]:
    """(tipo, chave) de uma memoria/nota/ideia que o cerebro referenciou pra ATUALIZAR (concatenar).

    Aceita 'tipo:chave' (a referencia manda no tipo do no existente) ou 'chave' (tipo None ->
    o chamador usa memory.type). Vazio -> (None, None) e cai no canonical_key(label), criando no novo."""
    if not ref or not ref.strip():
        return None, None
    ref = ref.strip()
    if ":" in ref:
        node_type, key = ref.split(":", 1)
        return (node_type.strip() or None), (key.strip() or None)
    return None, ref


def _split_ref(value: str) -> tuple[str, str]:
    if ":" in value:
        node_type, key = value.split(":", 1)
        return (node_type.strip() or "concept"), key.strip()
    return "concept", value.strip()


def _pretty_label(raw: str) -> str:
    text = (raw or "").strip()
    if text and text == text.lower() and ("-" in text or "_" in text):
        return text.replace("-", " ").replace("_", " ").strip().capitalize()
    return text


def _resolve_link_ref(node_type: str, key: str, structured: set[str], created: dict[str, list[str]]) -> tuple[str, str]:
    """Religa referência de task/event/idea ao nó canônico criado nesta mensagem.

    O cérebro às vezes referencia o item por uma key inventada; aqui mapeamos para
    a key canônica real, para a conexão não se perder.
    """
    if node_type not in structured:
        return node_type, key
    candidates = created.get(node_type, [])
    if not candidates:
        return node_type, key  # nada criado deste tipo; edge será ignorada
    if len(candidates) == 1:
        return node_type, candidates[0]
    # múltiplos: casa pelo slug (sobreposição entre a key do link e a key canônica)
    link_slug = slugify(key.split("|", 1)[0])
    for cand in candidates:
        cand_slug = slugify(cand.split("|", 1)[0])
        if link_slug and (link_slug in cand_slug or cand_slug in link_slug):
            return node_type, cand
    return node_type, candidates[0]


def _parse_local(date_value: str, time_value: str) -> datetime | None:
    try:
        naive = datetime.fromisoformat(f"{date_value.strip()}T{time_value.strip()}:00")
    except (ValueError, AttributeError):
        return None
    if _LOCAL_TZ is not None:
        return naive.replace(tzinfo=_LOCAL_TZ)
    return naive


def _parse_iso_local(value: str) -> datetime | None:
    try:
        cleaned = value.strip().replace("Z", "")
        parsed = datetime.fromisoformat(cleaned)
    except (ValueError, AttributeError):
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.replace(tzinfo=None)
    return parsed.replace(microsecond=0)
