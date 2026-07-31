from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass(frozen=True)
class ConversationTurn:
    role: str  # "user" | "nexus"
    text: str
    created_at: str


@dataclass(frozen=True)
class BrainContext:
    """Tudo que o cerebro recebe para pensar sobre UMA mensagem.

    O pre-LLM aqui entra como DICA (entidades, sinais temporais), nunca como
    decisao final. Quem decide tipo, resposta e conexoes e o cerebro.
    """

    message_text: str
    now: datetime
    timezone_name: str = "America/Sao_Paulo"
    history: list[ConversationTurn] = field(default_factory=list)
    entity_hints: dict[str, list[str]] = field(default_factory=dict)
    temporal_hints: dict[str, object] = field(default_factory=dict)
    graph_nodes: list[str] = field(default_factory=list)  # "tipo:chave" existentes
    open_tasks: list[str] = field(default_factory=list)
    existing_items: list[dict] = field(default_factory=list)  # itens editaveis: {key,type,label,when,status}
    security_flags: list[str] = field(default_factory=list)
    # Memórias recuperadas por RELEVÂNCIA à mensagem (não por recência), COM conteúdo.
    # Vazio quando o RAG está off — é o que faz o Nexus "ligar os pontos" do que importa.
    relevant_memories: list[dict] = field(default_factory=list)  # {key,type,label,summary,score}
    # Ficha central do Rafa (person:rafael) e o que ainda falta preencher (pre-form).
    self_profile: dict = field(default_factory=dict)  # {full_name, spouse, workplace, work_schedule, ...}
    missing_profile_fields: list[dict] = field(default_factory=list)  # [{field, pergunta}, ...]
    # Situação de HOJE (ex.: "trabalhando de casa") — lógica contextual de onde o Rafa está.
    day_status: str = ""
    # True quando a transcrição de voz veio com baixa confiança (STT pode ter trocado palavras).
    stt_uncertain: bool = False
    # Contagem de atividades recorrentes nos últimos 7 dias — pro Nexus responder "treinei X dias".
    weekly_activity: list[dict] = field(default_factory=list)  # [{atividade, vezes, ultima}, ...]
    # Resultado de uma BUSCA NA WEB (Fase 6), quando o cérebro pediu na passada anterior. None =
    # nenhuma busca feita. {summary, sources:[{title,uri}], query} — fato público pro cérebro usar.
    web_result: dict | None = None
