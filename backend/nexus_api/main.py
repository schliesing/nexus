from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from nexus_core.calendar import CalendarIndex
from nexus_core.calendar_sync import build_calendar_sync_service_from_env
from nexus_core.agents import AgentRuntime
from nexus_core.channel_adapters import TelegramAdapter, WhatsAppAdapter
from nexus_core.graph import IntelligenceGraph
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.models import Channel, InboundMessage
from nexus_core.pipeline import NexusPipeline, PipelineConfig
from nexus_core.pre_llm import PreLLMProcessor
from nexus_core.transcription import build_transcription_service_from_env


APP_VERSION = "0.1.0"
UNSAFE_WEBHOOK_SECRETS = {"", "change-me", "changeme", "replace-me"}


def resolve_webhook_secret(env: str | None = None, secret: str | None = None) -> str:
    runtime_env = (env if env is not None else os.getenv("NEXUS_ENV", "local")).lower()
    configured_secret = secret if secret is not None else os.getenv("NEXUS_WEBHOOK_SECRET", "change-me")
    if runtime_env in {"prod", "production"} and configured_secret.strip() in UNSAFE_WEBHOOK_SECRETS:
        raise RuntimeError("NEXUS_WEBHOOK_SECRET must be configured before starting Nexus in production")
    return configured_secret


app = FastAPI(title="Nexus API", version=APP_VERSION)
STATIC_DIR = Path(__file__).resolve().parent / "static"
ATLAS_DIR = STATIC_DIR / "atlas"

intelligence_graph = IntelligenceGraph()
memory_atlas = MemoryAtlasStore()

pipeline = NexusPipeline(
    config=PipelineConfig(webhook_secret=resolve_webhook_secret()),
    graph=intelligence_graph,
    calendar=CalendarIndex(),
    transcription=build_transcription_service_from_env(),
    calendar_sync=build_calendar_sync_service_from_env(),
    memory_atlas=memory_atlas,
)
agent_runtime = AgentRuntime()

app.mount("/atlas/assets", StaticFiles(directory=ATLAS_DIR), name="atlas-assets")


class TriageRequest(BaseModel):
    text: str
    user_id: str = "local-user"


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "nexus", "version": APP_VERSION}


@app.get("/ready")
def ready() -> dict[str, Any]:
    runtime_env = os.getenv("NEXUS_ENV", "local")
    webhook_secret = os.getenv("NEXUS_WEBHOOK_SECRET", "change-me")
    return {
        "status": "ready",
        "service": "nexus",
        "version": APP_VERSION,
        "environment": runtime_env,
        "checks": {
            "webhook_secret_configured": webhook_secret.strip() not in UNSAFE_WEBHOOK_SECRETS,
            "brain_provider": os.getenv("NEXUS_BRAIN_PROVIDER", "minimax"),
            "stt_provider": os.getenv("STT_PROVIDER", "local-whisper-command"),
            "memory_atlas": memory_atlas.db_path.exists(),
        },
    }


@app.get("/atlas")
def atlas_index() -> FileResponse:
    return FileResponse(ATLAS_DIR / "index.html")


@app.get("/favicon.svg")
def favicon_svg() -> FileResponse:
    return FileResponse(ATLAS_DIR / "favicon.svg")


@app.get("/favicon.png")
def favicon_png() -> FileResponse:
    return FileResponse(ATLAS_DIR / "favicon.png")


@app.get("/atlas/graph")
def atlas_graph(limit: int = Query(default=500, ge=1, le=1500)) -> dict[str, Any]:
    return memory_atlas.graph_payload(limit=limit)


def _current_settings() -> dict[str, Any]:
    return {
        "auto_reminders": memory_atlas.get_setting("auto_reminders", "on") != "off",
        "coach_mode": memory_atlas.get_setting("coach_mode", "on") != "off",
        "supportive_mode": memory_atlas.get_setting("supportive_mode", "off") != "off",
    }


@app.get("/atlas/settings")
def get_settings() -> dict[str, Any]:
    return _current_settings()


class SettingsUpdate(BaseModel):
    auto_reminders: bool | None = None
    coach_mode: bool | None = None
    supportive_mode: bool | None = None


@app.post("/atlas/settings")
def update_settings(update: SettingsUpdate) -> dict[str, Any]:
    for field in ("auto_reminders", "coach_mode", "supportive_mode"):
        value = getattr(update, field)
        if value is not None:
            memory_atlas.set_setting(field, "on" if value else "off")
    return _current_settings()


@app.post("/webhooks/telegram")
def telegram_webhook(payload: dict[str, Any], x_nexus_secret: Optional[str] = Header(default=None)) -> dict[str, Any]:
    message = TelegramAdapter().parse_update(payload)
    return _handle_message(message, x_nexus_secret)


@app.post("/webhooks/baileys/whatsapp")
def baileys_whatsapp_webhook(
    payload: dict[str, Any],
    x_nexus_secret: Optional[str] = Header(default=None),
) -> dict[str, Any]:
    messages = WhatsAppAdapter().parse_webhook(payload)
    return {"results": [_handle_message(message, x_nexus_secret) for message in messages]}


@app.post("/debug/pre-llm")
def debug_pre_llm(request: TriageRequest) -> dict[str, Any]:
    message = InboundMessage(
        message_id="debug-pre-llm",
        channel=Channel.TELEGRAM,
        user_id=request.user_id,
        text=request.text,
        received_at=datetime.now(timezone.utc),
    )
    report = PreLLMProcessor().process_batch([message])
    return {
        "items": [
            {
                "type": item.primary_type.value,
                "confidence": item.confidence,
                "needs_llm": item.needs_llm,
                "entities": item.entities,
                "temporal": item.temporal,
                "stage_trace": [stage.name for stage in item.stage_trace],
            }
            for item in report.items
        ],
        "filtered": [{"message_id": item.message_id, "reason": item.reason} for item in report.filtered],
    }


def _handle_message(message: InboundMessage, provided_secret: Optional[str]) -> dict[str, Any]:
    try:
        result = pipeline.handle_message(message, provided_secret=provided_secret)
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if result.kind not in {"conversation", "filtered"}:
        memory_atlas.record_pipeline_result(message, result)
    mutations = result.graph_mutations or {}
    if any(mutations.get(k) for k in ("completed", "deleted", "merges")):
        memory_atlas.apply_mutations(
            completed=mutations.get("completed"),
            deleted=mutations.get("deleted"),
            merges=mutations.get("merges"),
        )
    # Ficha do Rafa: aplicada por ÚLTIMO (depois do record/mutations), pra o profile não ser
    # sobrescrito pelo _upsert_node do person:rafael — que reescreve as properties sem a ficha.
    # Roda mesmo em papo casual ("minha esposa é a Tati"), que não passa pelo record acima.
    decision = getattr(result, "decision", None)
    if decision is not None and getattr(decision, "profile", None):
        try:
            memory_atlas.update_self_profile(decision.profile)
        except Exception:
            pass
    agent_result = agent_runtime.coordinate(result)

    return {
        "kind": result.kind,
        "reply": result.reply,
        "channel_reply": agent_result.channel_reply,
        "presentation": {
            "typing_indicator": agent_result.typing_indicator,
            "show_reasoning": False,
            "show_internal_steps": False,
        },
        "agent": {
            "mode": agent_result.mode,
            "objective": agent_result.objective,
            "reply": agent_result.reply,
            "channel_reply": agent_result.channel_reply,
            "steps": [
                {"name": step.name, "status": step.status, "detail": step.detail}
                for step in agent_result.steps
            ],
            "next_actions": agent_result.next_actions,
        },
        "pre_llm": {
            "type": result.pre_llm_item.primary_type.value if result.pre_llm_item else None,
            "confidence": result.pre_llm_item.confidence if result.pre_llm_item else None,
            "needs_llm": result.pre_llm_item.needs_llm if result.pre_llm_item else None,
        },
        "calendar_sync": result.calendar_sync_results,
        "notifications": [
            {
                "title": notice.title,
                "body": notice.body,
                "severity": notice.severity,
                "metadata": notice.metadata,
            }
            for notice in result.notification_messages
        ],
        "audit_events": [event.event_type for event in result.audit_events],
    }
