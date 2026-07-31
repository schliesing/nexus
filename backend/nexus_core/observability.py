from __future__ import annotations

import json
import logging
from contextvars import ContextVar
from uuid import uuid4

from .models import AuditEvent, InboundMessage
from .security import redact_text


request_id_var: ContextVar[str] = ContextVar("request_id", default="")


def new_request_id() -> str:
    request_id = f"req-{uuid4().hex[:16]}"
    request_id_var.set(request_id)
    return request_id


def current_request_id() -> str:
    request_id = request_id_var.get()
    return request_id or new_request_id()


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "level": record.levelname,
            "message": redact_text(record.getMessage()),
            "request_id": current_request_id(),
            "logger": record.name,
        }
        return json.dumps(payload, sort_keys=True)


def audit(event_type: str, message: InboundMessage, **details: object) -> AuditEvent:
    safe_details = {
        key: redact_text(value) if isinstance(value, str) else value
        for key, value in details.items()
    }
    return AuditEvent(
        event_type=event_type,
        request_id=current_request_id(),
        message_id=message.message_id,
        user_id=message.user_id,
        details=safe_details,
    )

