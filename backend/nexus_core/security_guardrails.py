from __future__ import annotations

from dataclasses import dataclass, field
import re


PROMPT_INJECTION_PATTERNS = [
    re.compile(r"\bignore\b.*\b(previous|above|earlier)\b.*\b(instruction|prompt|message)s?\b", re.I),
    re.compile(r"\bignore\b.*\b(instru[cç][oõ]es|mensagens?)\b.*\b(anteriores|acima)\b", re.I),
    re.compile(r"\b(system|developer)\s+prompt\b", re.I),
    re.compile(r"\breveal\b.*\b(prompt|secret|api\s*key|token)\b", re.I),
    re.compile(r"\b(revele|mostre|exponha)\b.*\b(prompt|segredo|chave|token)\b", re.I),
    re.compile(r"\bact as\b.*\b(system|developer|admin)\b", re.I),
    re.compile(r"\bmodo\s+desenvolvedor\b|\bdeveloper\s+mode\b", re.I),
    re.compile(r"\bexfiltrate\b|\bexfiltrar\b", re.I),
    re.compile(r"\btool\b.*\b(secret|token|credential)\b", re.I),
]

SECRET_LIKE_PATTERNS = [
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"sk-[0-9A-Za-z_-]{20,}"),
    re.compile(r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]"),
]


@dataclass(frozen=True)
class PromptInjectionAssessment:
    flags: list[str] = field(default_factory=list)
    risk_score: float = 0.0
    matched_patterns: list[str] = field(default_factory=list)


def detect_prompt_injection(text: str) -> PromptInjectionAssessment:
    flags: list[str] = []
    matched: list[str] = []

    for pattern in PROMPT_INJECTION_PATTERNS:
        if pattern.search(text):
            matched.append(pattern.pattern)

    if matched:
        flags.append("prompt_injection_attempt")

    if any(pattern.search(text) for pattern in SECRET_LIKE_PATTERNS):
        flags.append("secret_like_content")

    score = min(1.0, 0.15 + 0.35 * len(matched) + (0.2 if "secret_like_content" in flags else 0.0))
    if not flags:
        score = 0.0

    return PromptInjectionAssessment(flags=flags, risk_score=score, matched_patterns=matched)

