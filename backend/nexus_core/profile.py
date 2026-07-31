"""Ficha central do Rafa (pre-form) — os dados de vida que dão contexto e personalidade ao Nexus.

Ficam nas `properties.profile` do nó central `person:rafael` (o hub do grafo). O cérebro:
  • EXTRAI esses dados sempre que aparecem na conversa (sem precisar de formulário);
  • USA a ficha como contexto-base de toda resposta (intimidade);
  • no modo pre-form, PERGUNTA os campos que faltam, um de cada vez, de forma natural.

A lógica contextual de rotina (Fase 3) lê `work_schedule`/`workplace` daqui pra inferir, p.ex.,
que num dia de semana às 10h o Rafa provavelmente está no quartel — a menos que tenha dito que
está de casa.
"""
from __future__ import annotations

# campo canônico -> pergunta natural em PT-BR (usada no pre-form)
SELF_PROFILE_FIELDS: dict[str, str] = {
    "full_name": "Qual é o seu nome completo?",
    "birth_date": "Qual a sua data de nascimento?",
    "city": "Em qual cidade você mora?",
    "neighborhood": "Qual o seu bairro?",
    "address": "Qual o seu endereço (rua e número)?",
    "phone": "Qual o seu telefone/WhatsApp?",
    "marital_status": "Você é casado?",
    "spouse": "Qual o nome da sua esposa?",
    "workplace": "Onde você trabalha?",
    "occupation": "Qual a sua profissão / com o que você trabalha?",
    "work_schedule": "Qual o seu horário de trabalho (entrada, saída e dias)?",
}


def normalize_profile(profile: dict | None) -> dict[str, str]:
    """Mantém só campos canônicos com valor não-vazio (string limpa)."""
    if not isinstance(profile, dict):
        return {}
    clean: dict[str, str] = {}
    for key, value in profile.items():
        if key in SELF_PROFILE_FIELDS and str(value or "").strip():
            clean[key] = str(value).strip()
    return clean


def missing_fields(profile: dict | None) -> list[dict[str, str]]:
    """Campos ainda não preenchidos, com a pergunta pronta pro pre-form."""
    have = normalize_profile(profile)
    return [
        {"field": key, "pergunta": question}
        for key, question in SELF_PROFILE_FIELDS.items()
        if key not in have
    ]
