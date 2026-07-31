from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .normalizer import normalized_for_rules
from .types import Priority


DATE_RE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
TIME_RE = re.compile(r"\b([01]\d|2[0-3]):([0-5]\d)\b")
DURATION_RE = re.compile(r"\bpor\s+(\d+)\s*min\b", re.I)
PERSON_RE = re.compile(
    r"\b(?:com|para|pra|de|do|da|ao|à)\s+"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚáéíóúÂÊÔâêôÃÕãõÇç]+)\b"
)
PROJECT_RE = re.compile(r"\b(Nexus)\b", re.I)
DOCUMENT_INEXIGIBILITY_RE = re.compile(
    r"\b(documentos?)\s+da\s+inexigibilidade(?:\s+(?:do|da|de)\s+"
    r"([A-ZÁÉÍÓÚÂÊÔÃÕÇ][A-Za-zÁÉÍÓÚáéíóúÂÊÔâêôÃÕãõÇç]+))?",
    re.I,
)
DOCUMENT_RE = re.compile(r"\b(documentos?|processo)\b", re.I)
ROLE_RE = re.compile(r"\b(comandante)\b", re.I)
CONCEPT_RE = re.compile(r"\b(inexigibilidade|empenho)\b", re.I)


def extract_people(text: str) -> list[str]:
    people: list[str] = []
    for match in PERSON_RE.finditer(text):
        person = match.group(1)
        if person.casefold() in {"nexus"}:
            continue
        if person not in people:
            people.append(person)
    for match in ROLE_RE.finditer(text):
        role = match.group(1).lower()
        if role not in people:
            people.append(role)
    return people


def extract_projects(text: str) -> list[str]:
    projects: list[str] = []
    for match in PROJECT_RE.finditer(text):
        project = "Nexus"
        if project not in projects:
            projects.append(project)
    return projects


def extract_documents(text: str) -> list[str]:
    documents: list[str] = []
    for match in DOCUMENT_INEXIGIBILITY_RE.finditer(text):
        base = f"{match.group(1).lower()} da inexigibilidade"
        owner = match.group(2)
        document = f"{base} do {owner}" if owner else base
        if document not in documents:
            documents.append(document)
    for match in DOCUMENT_RE.finditer(text):
        document = match.group(1).lower()
        if document not in documents and not any(document in item for item in documents):
            documents.append(document)
    return documents


def extract_concepts(text: str) -> list[str]:
    concepts: list[str] = []
    for match in CONCEPT_RE.finditer(text):
        concept = match.group(1).lower()
        if concept not in concepts:
            concepts.append(concept)
    return concepts


def extract_priority(text: str) -> Priority:
    normalized = normalized_for_rules(text)
    if any(word in normalized for word in ("urgente", "agora", "imediato", "critico", "crítico")):
        return Priority.URGENT
    if any(word in normalized for word in ("alta", "importante", "prioridade")):
        return Priority.HIGH
    if any(word in normalized for word in ("baixa", "quando der")):
        return Priority.LOW
    return Priority.NORMAL


def extract_temporal(text: str, received_at: datetime) -> dict[str, object]:
    dates = DATE_RE.findall(text)
    times = [match.group(0) for match in TIME_RE.finditer(text)]
    duration_match = DURATION_RE.search(text)
    duration_minutes = int(duration_match.group(1)) if duration_match else None
    normalized = normalized_for_rules(text)

    relative_date = None
    if "amanha" in normalized:
        relative_date = (received_at.astimezone(timezone.utc) + timedelta(days=1)).date().isoformat()
    elif "hoje" in normalized:
        relative_date = received_at.astimezone(timezone.utc).date().isoformat()

    return {
        "dates": dates,
        "times": times,
        "relative_date": relative_date,
        "duration_minutes": duration_minutes,
    }

def extract_entities(text: str) -> dict[str, list[str]]:
    return {
        "people": extract_people(text),
        "projects": extract_projects(text),
        "documents": extract_documents(text),
        "concepts": extract_concepts(text),
    }
