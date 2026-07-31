from __future__ import annotations

from pydantic import BaseModel, Field


class GraphLinkOut(BaseModel):
    """Uma conexao neural proposta pelo cerebro entre dois nos do grafo.

    source e target usam o formato "tipo:chave", por exemplo "project:Nexus"
    ou "person:Marcal". O cerebro pode inventar nos novos livremente; o
    executor cria o que ainda nao existe.
    """

    source: str
    relation: str
    target: str
    confidence: float = Field(default=0.8, ge=0, le=1)


class MemoryOut(BaseModel):
    """Um item que o Nexus decidiu memorizar, com entendimento proprio."""

    type: str = "note"  # idea|note|decision|question|contact_note|project_update|reminder
    label: str
    summary: str = ""
    tags: list[str] = Field(default_factory=list)
    # Concatenacao: se preenchido com a key de um no existente, ATUALIZA aquele no
    # (soma o entendimento novo) em vez de criar uma nota/ideia duplicada.
    key: str | None = None
    # Classe da informacao: "personal" (vida/trabalho do Rafa — so ele sabe) ou "public" (fato do
    # mundo, ex.: o que e o PNCP). Default personal. So "public" quando veio de busca web/fato geral.
    info_class: str = "personal"


class TaskOut(BaseModel):
    title: str
    due_date: str | None = None  # YYYY-MM-DD
    due_time: str | None = None  # HH:MM
    key: str | None = None  # se preenchido com a key de um item existente, ATUALIZA em vez de criar
    # True quando é uma PROMESSA/COMPROMISSO que o Rafa assumiu (ex.: "vou mandar msg pro Fulano",
    # "prometi ao João", "preciso ligar pro contador") — o Nexus acompanha e cobra gentilmente depois.
    promise: bool = False


class EventOut(BaseModel):
    title: str
    date: str  # YYYY-MM-DD
    time: str  # HH:MM
    duration_min: int = 60
    person: str | None = None
    key: str | None = None  # se preenchido com a key de um item existente, ATUALIZA em vez de criar


class MergeOp(BaseModel):
    """Funde dois itens duplicados: move tudo de `from_key` para `into_key` e apaga o primeiro."""

    from_key: str
    into_key: str


class ReminderOut(BaseModel):
    """Compromisso que deve gerar cutucadas proativas antes da hora."""

    label: str
    due_at: str  # ISO local "YYYY-MM-DDTHH:MM"
    lead_minutes: list[int] = Field(default_factory=lambda: [60, 30, 15])


class BrainDecision(BaseModel):
    """Saida estruturada do cerebro do Nexus.

    O campo `reply` e a mensagem humanizada que vai direto para o usuario.
    Os demais campos sao executados deterministicamente pelo pipeline.
    """

    reply: str
    intent: str = "conversation"  # conversation|capture|question|smalltalk|command
    should_remember: bool = False
    memories: list[MemoryOut] = Field(default_factory=list)
    tasks: list[TaskOut] = Field(default_factory=list)
    events: list[EventOut] = Field(default_factory=list)
    reminders: list[ReminderOut] = Field(default_factory=list)
    graph_links: list[GraphLinkOut] = Field(default_factory=list)
    insights: list[str] = Field(default_factory=list)
    # Edicao do que ja existe (o cerebro referencia keys reais que recebeu no contexto):
    complete: list[str] = Field(default_factory=list)  # keys de itens concluidos/feitos
    delete: list[str] = Field(default_factory=list)  # keys de itens a remover (errados/cancelados)
    merge: list[MergeOp] = Field(default_factory=list)  # funde duplicatas
    # Ficha do Rafa (pre-form): campos de vida que o cerebro extraiu desta mensagem.
    # Ex.: {"spouse": "Tati", "workplace": "Quartel"}. Mesclado em person:rafael.
    profile: dict[str, str] = Field(default_factory=dict)
    # Situacao do Rafa HOJE (efemero, do dia): ex. "trabalhando de casa", "no quartel", "de folga".
    # Alimenta a logica contextual (inferir onde ele esta). None = nao mudou nada.
    day_status: str | None = None
    # Fase 6 — BUSCA WEB: preencha com a CONSULTA a pesquisar quando precisar de um fato PUBLICO que
    # voce nao tem (ou quando o Rafa pedir "pesquisa X"). O pipeline busca e te chama DE NOVO com o
    # resultado em `web_result` pra voce incorporar. None/"" = nao buscar. NUNCA use pra dado pessoal.
    web_search: str | None = None
    confidence: float = Field(default=0.7, ge=0, le=1)
