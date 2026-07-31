from __future__ import annotations

import hmac
import re


EMAIL_RE = re.compile(r"\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"\b20\d{2}-\d{2}-\d{2}\b")
PHONE_RE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
GOOGLE_API_KEY_RE = re.compile(r"AIza[0-9A-Za-z_-]{20,}")
GENERIC_SECRET_RE = re.compile(
    r"(?i)\b(api[_-]?key|token|secret|password)\s*[:=]\s*['\"]?[^'\"\s]+"
)


def validate_webhook_secret(provided: str | None, expected: str | None) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided, expected)


def redact_text(value: str) -> str:
    protected_dates: list[str] = []

    def protect_date(match: re.Match[str]) -> str:
        protected_dates.append(match.group(0))
        return f"__NEXUS_DATE_{len(protected_dates) - 1}__"

    redacted = ISO_DATE_RE.sub(protect_date, value)
    redacted = EMAIL_RE.sub("[email]", redacted)
    redacted = GOOGLE_API_KEY_RE.sub("[secret]", redacted)
    redacted = GENERIC_SECRET_RE.sub(lambda match: f"{match.group(1)}=[secret]", redacted)
    redacted = PHONE_RE.sub("[phone]", redacted)
    for index, date_value in enumerate(protected_dates):
        redacted = redacted.replace(f"__NEXUS_DATE_{index}__", date_value)
    return redacted
