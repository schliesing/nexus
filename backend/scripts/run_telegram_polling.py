from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException

from nexus_api.main import _handle_message
from nexus_core.brain import NexusBrain
from nexus_core.channel_adapters import TelegramAdapter
from nexus_core.graph import IntelligenceGraph
from nexus_core.memory_atlas import MemoryAtlasStore
from nexus_core.models import InboundMessage
from nexus_core.proactive import build_coach_message, consolidate_memory, humanized_nudge, ReminderStore
from nexus_core.proactive.sleep_time import maybe_sleep_time
from nexus_core.rsi.reflexion import should_pause_proactive
from nexus_core.voice import decide_format, is_available as tts_available, synthesize_voice

try:
    from zoneinfo import ZoneInfo

    _LOCAL_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:  # pragma: no cover
    _LOCAL_TZ = None


MAX_TELEGRAM_TEXT_LENGTH = 4096


class TelegramAPI:
    def __init__(self, token: str, timeout_seconds: int = 45):
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.api_base = f"https://api.telegram.org/bot{token}"
        self.file_base = f"https://api.telegram.org/file/bot{token}"

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        payload = urllib.parse.urlencode(params or {}).encode("utf-8")
        request = urllib.request.Request(
            f"{self.api_base}/{method}",
            data=payload,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError(f"Telegram API call failed for {method}: {data}")
        return data.get("result")

    def download_file(self, file_id: str) -> str:
        file_info = self.request("getFile", {"file_id": file_id})
        file_path = file_info.get("file_path")
        if not file_path:
            raise RuntimeError(f"Telegram file has no file_path: {file_info}")

        suffix = Path(file_path).suffix or ".oga"
        safe_id = "".join(char if char.isalnum() else "_" for char in file_id)[:48]
        destination = Path("/tmp") / f"nexus-telegram-{safe_id}{suffix}"
        with urllib.request.urlopen(f"{self.file_base}/{file_path}", timeout=self.timeout_seconds) as response:
            destination.write_bytes(response.read())
        return str(destination)

    def send_message(self, chat_id: int | str, text: str, reply_markup: dict | None = None) -> None:
        chunks = _split_telegram_text(text)
        for index, chunk in enumerate(chunks):
            params: dict[str, Any] = {
                "chat_id": str(chat_id),
                "text": chunk,
                "disable_web_page_preview": "true",
            }
            # Botões inline vão só no último pedaço (mensagem longa não duplica teclado).
            if reply_markup and index == len(chunks) - 1:
                params["reply_markup"] = json.dumps(reply_markup, ensure_ascii=False)
            self.request("sendMessage", params)

    def answer_callback(self, callback_query_id: str, text: str = "") -> None:
        params: dict[str, Any] = {"callback_query_id": str(callback_query_id)}
        if text:
            params["text"] = text[:200]
        self.request("answerCallbackQuery", params)

    def edit_message_text(self, chat_id: int | str, message_id: int | str, text: str) -> None:
        self.request(
            "editMessageText",
            {
                "chat_id": str(chat_id),
                "message_id": str(message_id),
                "text": text[:MAX_TELEGRAM_TEXT_LENGTH],
                "disable_web_page_preview": "true",
            },
        )

    def send_voice(self, chat_id: int | str, ogg_bytes: bytes, caption: str | None = None) -> None:
        """Envia OGG/Opus como voice message via multipart/form-data."""
        boundary = "nexus-voice-boundary-" + str(int(time.time() * 1000))
        parts: list[bytes] = []
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n')
        parts.append(str(chat_id).encode() + b"\r\n")
        if caption:
            parts.append(f"--{boundary}\r\n".encode())
            parts.append(b'Content-Disposition: form-data; name="caption"\r\n\r\n')
            parts.append(caption.encode("utf-8") + b"\r\n")
        parts.append(f"--{boundary}\r\n".encode())
        parts.append(b'Content-Disposition: form-data; name="voice"; filename="voice.ogg"\r\n')
        parts.append(b"Content-Type: audio/ogg\r\n\r\n")
        parts.append(ogg_bytes)
        parts.append(b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        body = b"".join(parts)

        request = urllib.request.Request(
            f"{self.api_base}/sendVoice",
            data=body,
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(body)),
            },
        )
        with urllib.request.urlopen(request, timeout=self.timeout_seconds) as response:
            data = json.loads(response.read().decode("utf-8"))
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendVoice failed: {data}")

    def send_chat_action(self, chat_id: int | str, action: str = "typing") -> None:
        self.request("sendChatAction", {"chat_id": str(chat_id), "action": action})


class TelegramPollingWorker:
    def __init__(
        self,
        api: TelegramAPI,
        webhook_secret: str,
        allowed_user_ids: set[str],
        poll_timeout_seconds: int,
        poll_interval_seconds: float,
    ):
        self.api = api
        self.webhook_secret = webhook_secret
        self.allowed_user_ids = allowed_user_ids
        self.poll_timeout_seconds = poll_timeout_seconds
        self.poll_interval_seconds = poll_interval_seconds
        self.adapter = TelegramAdapter()
        self._atlas: MemoryAtlasStore | None = None

    @property
    def atlas(self) -> MemoryAtlasStore:
        """Atlas preguiçoso e ÚNICO do worker (não instancia store/DDL a cada callback)."""
        if self._atlas is None:
            self._atlas = MemoryAtlasStore()
        return self._atlas

    def run_forever(self) -> None:
        offset: int | None = None
        conflict_streak = 0
        print("Nexus Telegram polling worker started.", flush=True)
        while True:
            try:
                offset = self.poll_once(offset)
                conflict_streak = 0
            except urllib.error.HTTPError as exc:
                if exc.code == 409:
                    # 409 = OUTRO consumidor faz getUpdates no MESMO token (2ª instância do Nexus
                    # em outra máquina, ou webhook ativo). Loga esparso (não inunda) e recua mais
                    # pra não brigar em loop de 1s. Correção definitiva = rotacionar token no BotFather.
                    conflict_streak += 1
                    if conflict_streak == 1 or conflict_streak % 20 == 0:
                        print(
                            f"Telegram getUpdates 409 Conflict (x{conflict_streak}): outro "
                            "consumidor no mesmo token de bot. Rotacione o token no BotFather "
                            "ou desligue a instância duplicada.",
                            file=sys.stderr, flush=True,
                        )
                    time.sleep(min(30.0, 5.0 + conflict_streak))
                    continue
                print(f"Telegram polling network error: {exc}", file=sys.stderr, flush=True)
                time.sleep(max(self.poll_interval_seconds, 5.0))
            except urllib.error.URLError as exc:
                print(f"Telegram polling network error: {exc}", file=sys.stderr, flush=True)
                time.sleep(max(self.poll_interval_seconds, 5.0))
            except Exception as exc:
                print(f"Telegram polling error: {exc}", file=sys.stderr, flush=True)
                time.sleep(max(self.poll_interval_seconds, 5.0))
            time.sleep(self.poll_interval_seconds)

    def poll_once(self, offset: int | None) -> int | None:
        params: dict[str, Any] = {
            "timeout": str(self.poll_timeout_seconds),
            "allowed_updates": json.dumps(["message", "edited_message", "callback_query"]),
        }
        if offset is not None:
            params["offset"] = str(offset)

        updates = self.api.request("getUpdates", params) or []
        for update in updates:
            update_id = int(update["update_id"])
            self.handle_update(update)
            offset = update_id + 1
        return offset

    def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            self._handle_callback(update.get("callback_query") or {})
            return
        message = self.adapter.parse_update(update)
        chat_id = message.metadata.get("reply_chat_id")
        if chat_id is None:
            return
        if not self._is_allowed(message):
            print(f"Ignoring Telegram user outside allowlist: {message.user_id}", flush=True)
            return

        message = self._with_downloaded_audio(update, message)
        typing_stop = self._start_typing_indicator(chat_id)
        try:
            response = _handle_message(message, provided_secret=self.webhook_secret)
            reply = response.get("channel_reply") or response.get("reply") or "Recebido."
        except HTTPException as exc:
            print(f"Nexus rejected Telegram update {message.message_id}: {exc.detail}", file=sys.stderr, flush=True)
            reply = "Nao consegui autenticar essa mensagem no Nexus."
        except Exception as exc:
            print(f"Nexus failed Telegram update {message.message_id}: {exc}", file=sys.stderr, flush=True)
            reply = "Nao consegui processar agora. Registrei a falha nos logs do Nexus."
        finally:
            typing_stop.set()

        self._dispatch_reply(chat_id, str(reply))

    def _handle_callback(self, callback_query: dict[str, Any]) -> None:
        """Botão apertado no Telegram (merge de duplicata / faxina de tarefa).

        Mesma allowlist das mensagens; a decisão em si vive em proactive.approvals
        (lógica pura) — aqui é só o I/O: responder o callback e editar a mensagem."""
        from nexus_core.proactive import approvals

        callback_id = str(callback_query.get("id") or "")
        sender_id = str(((callback_query.get("from") or {}).get("id")) or "").strip()
        if self.allowed_user_ids and sender_id not in self.allowed_user_ids:
            self._answer_callback_safe(callback_id, "Sem permissão.")
            return

        parsed = approvals.parse_callback(str(callback_query.get("data") or ""))
        if parsed is None:
            self._answer_callback_safe(callback_id, "Ação desconhecida.")
            return
        kind, action, ident = parsed

        try:
            if kind == approvals.CB_MERGE_PREFIX:
                token = os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", "").strip() or None
                result = approvals.handle_merge_action(self.atlas, action, ident, token)
            elif kind == approvals.CB_FEEDBACK_PREFIX:
                result = approvals.handle_feedback_action(self.atlas, action, ident)
            elif kind == approvals.CB_SELFEDIT_PREFIX:
                token = os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", "").strip() or None
                result = approvals.handle_self_edit_action(self.atlas, action, ident, token)
            elif kind == approvals.CB_PROMPT_PREFIX:
                token = os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", "").strip() or None
                result = approvals.handle_prompt_action(self.atlas, action, ident, token)
            else:
                result = approvals.handle_stale_action(self.atlas, action, ident)
        except Exception as exc:
            print(f"Callback {kind}:{action} failed: {exc}", file=sys.stderr, flush=True)
            result = f"Tive um soluço aqui ({type(exc).__name__}) — tenta de novo daqui a pouco."

        self._answer_callback_safe(callback_id)
        message = callback_query.get("message") or {}
        chat_id = (message.get("chat") or {}).get("id")
        message_id = message.get("message_id")
        if chat_id is None or message_id is None:
            return
        try:
            # Edita a mensagem dos botões pro resultado final (some o teclado, fica o registro).
            self.api.edit_message_text(chat_id, message_id, result)
        except Exception as exc:
            print(f"editMessageText failed: {exc}", file=sys.stderr, flush=True)
            try:
                self.api.send_message(chat_id, result)
            except Exception:
                pass

    def _answer_callback_safe(self, callback_id: str, text: str = "") -> None:
        if not callback_id:
            return
        try:
            self.api.answer_callback(callback_id, text)
        except Exception as exc:
            print(f"answerCallbackQuery failed: {exc}", file=sys.stderr, flush=True)

    def _dispatch_reply(self, chat_id: int | str, reply: str) -> None:
        """Decide voice OU text (nunca os dois) e despacha pro Telegram."""
        if not reply.strip():
            return
        fmt = decide_format(reply) if tts_available() else "text_only"

        if fmt == "voice_only":
            ogg = synthesize_voice(reply)
            if ogg:
                try:
                    self.api.send_voice(chat_id, ogg)
                    return
                except Exception as exc:
                    print(f"sendVoice failed, falling back to text: {exc}", file=sys.stderr, flush=True)
            self.api.send_message(chat_id, reply)
            return

        self.api.send_message(chat_id, reply)

    def _start_typing_indicator(self, chat_id: int | str) -> threading.Event:
        stop = threading.Event()

        def keep_typing() -> None:
            while not stop.is_set():
                try:
                    self.api.send_chat_action(chat_id, "typing")
                except Exception as exc:
                    print(f"Telegram typing indicator failed: {exc}", file=sys.stderr, flush=True)
                    return
                stop.wait(4.0)

        thread = threading.Thread(target=keep_typing, name="telegram-typing-indicator", daemon=True)
        thread.start()
        return stop

    def _with_downloaded_audio(self, update: dict[str, Any], message: InboundMessage) -> InboundMessage:
        file_id = _telegram_audio_file_id(update)
        if not file_id:
            return message
        audio_path = self.api.download_file(file_id)
        metadata = dict(message.metadata)
        audio = dict(metadata.get("audio") or {})
        audio["local_path"] = audio_path
        metadata["audio"] = audio
        return replace(message, audio_url=audio_path, metadata=metadata)

    def _is_allowed(self, message: InboundMessage) -> bool:
        if not self.allowed_user_ids:
            return True
        sender = message.metadata.get("sender") or {}
        sender_id = str(sender.get("id") or "").strip()
        return sender_id in self.allowed_user_ids or message.user_id in self.allowed_user_ids


class ProactiveWorker:
    """Thread de proatividade: cutuca lembretes e manda o pulso diario.

    Roda em paralelo ao long-poll do getUpdates. Le os lembretes do mesmo
    SQLite do Atlas, entao funciona mesmo entre reinicios.
    """

    def __init__(
        self,
        api: TelegramAPI,
        reminders: ReminderStore,
        pulse_chat_id: str | None,
        tick_seconds: float = 30.0,
        pulse_hour: int = 8,
        consolidate_hours: float = 6.0,
    ):
        self.api = api
        self.reminders = reminders
        self.pulse_chat_id = pulse_chat_id
        self.tick_seconds = tick_seconds
        self.pulse_hour = pulse_hour
        self.consolidate_hours = consolidate_hours
        # Cadência agora é DURÁVEL (tabela settings) — sobrevive a restart. Ver
        # MemoryAtlasStore.cadence_* . Sem estado de cadência em RAM (item 13).
        # Atlas ÚNICO do worker: instanciar a cada tick rodava o DDL inteiro de 30 em 30s
        # e multiplicava conexões (higiene pós-EMFILE). Conexões são por-chamada, thread-safe.
        self.atlas = MemoryAtlasStore()
        self._announced_self_edits: set[str] = set()  # anti-spam do anúncio de auto-edição
        self._freeze_integrity_baseline()

    def _freeze_integrity_baseline(self) -> None:
        """Congela no BOOT o hash das imutáveis (invariante #10) — antes de qualquer ação RSI.
        É esse baseline que dá dente à checagem de auto-edição: comparar o hash vivo contra ELE
        (não contra um auto-hash do momento, que passaria sempre). Nunca derruba o boot."""
        try:
            from nexus_core.rsi import integrity

            integrity.persist_baseline(self.atlas)
        except Exception as exc:  # pragma: no cover
            print(f"Integrity baseline freeze failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        self._check_rsi_readiness()

    def _check_rsi_readiness(self) -> None:
        """Honestidade anti-footgun: várias capacidades de Fase B/C precisam do worker-host
        (ausente) e o promptbreeder precisa de uma ligação em build_system_prompt que ainda NÃO
        existe. Se alguém ligar essas flags achando que muda algo, o boot GRITA — evita a falsa
        sensação de controle (aprovar uma variante e nada acontecer). Nunca derruba o boot."""
        try:
            from nexus_core.rsi import config as rsi_config

            # promptbreeder e self_edit agora ESTÃO wired (build_system_prompt lê o prompt evoluído;
            # o worker-host aplica self-edits). Só skill_library/mad/echo seguem biblioteca dormente.
            unwired: list[str] = []
            if any((rsi_config.skill_library_enabled(), rsi_config.echo_enabled(),
                    rsi_config.mad_enabled())):
                unwired.append("skill_library/echo/mad: biblioteca testada mas ainda SEM ligação no fluxo de produção")
            if unwired:
                print(f"⚠️  RSI: flag(s) LIGADA(S) mas NÃO operante(s): {unwired}", file=sys.stderr, flush=True)
                self.atlas.log_event(
                    event_type="rsi.flag_unwired", component="boot", site="boot",
                    ok=0, severity="critical", details={"unwired": unwired},
                )
        except Exception as exc:  # pragma: no cover
            print(f"RSI readiness check failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def start(self) -> None:
        thread = threading.Thread(target=self._run_forever, name="nexus-proactive", daemon=True)
        thread.start()

    def _now_local(self):
        from datetime import datetime, timezone

        now = datetime.now(timezone.utc)
        if _LOCAL_TZ is not None:
            return now.astimezone(_LOCAL_TZ).replace(tzinfo=None)
        return now.replace(tzinfo=None)

    def _run_forever(self) -> None:
        print("Nexus proactive worker started.", flush=True)
        while True:
            try:
                self._tick()
            except Exception as exc:  # pragma: no cover
                print(f"Proactive worker error: {exc}", file=sys.stderr, flush=True)
            time.sleep(self.tick_seconds)

    def _tick(self) -> None:
        from datetime import datetime, timezone

        now = self._now_local()
        # Kill-switch IN-CONTAINER (CB-1 secundário; o primário é o watchdog host). Se o Maestro
        # criar o arquivo HALT, o Nexus congela TODO o proativo na hora — sem depender do host.
        halt_file = os.getenv("NEXUS_HALT_FILE", "/data/rsi.HALT")
        if halt_file and os.path.exists(halt_file):
            return
        # Lembretes do Rafa sempre saem (não são proativo autônomo).
        for due in self.reminders.due(now):
            self.api.send_message(due.chat_id, humanized_nudge(due))
        # CB-2: se o cérebro está degradando demais, pausa o PROATIVO (pulso/consolidação/sonho).
        atlas = self.atlas
        if should_pause_proactive(atlas, datetime.now(timezone.utc)):
            atlas.log_event(
                event_type="proactive.paused", component="proactive", site="cron",
                ok=0, severity="warning", details={"reason": "CB-2 brain.degraded"},
            )
            return
        self._maybe_pulse(now)
        self._maybe_consolidate(now)
        self._maybe_sleep_time(now, atlas)
        self._maybe_stale_sweep(now, atlas)
        self._maybe_promise_followup(now, atlas)
        self._maybe_routine_advice(now, atlas)
        self._maybe_backfill_embeddings(atlas)
        self._maybe_prune_snapshots(atlas)
        self._maybe_rsi_self_improve(now, atlas)
        self._maybe_promptbreeder(now, atlas)
        self._maybe_announce_self_edits(atlas)

    def _maybe_promptbreeder(self, now, atlas: MemoryAtlasStore) -> None:
        """Fase B — evolução do PROMPT (persona) por promptbreeder (gated NEXUS_PROMPTBREEDER_ENABLED).
        Semanal, e SÓ quando o fitness (falhas externas) indica que vale mexer. Propõe uma variante,
        deixa staged e MANDA pro Maestro aprovar por botão. Aplicar troca só settings (sem restart),
        reversível (CB-5). Nunca derruba o worker."""
        from datetime import datetime, timezone
        from nexus_core.rsi.config import promptbreeder_enabled

        if not promptbreeder_enabled() or not self.pulse_chat_id:
            return
        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("promptbreeder", 7 * 86400, utc_now):
            return
        atlas.cadence_mark_ran("promptbreeder", utc_now)
        try:
            from nexus_core.brain.prompt import PERSONA
            from nexus_core.proactive.approvals import prompt_variant_message
            from nexus_core.rsi import promptbreeder as pb

            if pb.fitness(atlas, now=now) > 0.85:  # semana boa: não mexe no que está funcionando
                return
            variant = pb.propose_variant(atlas, "system_persona", PERSONA, NexusBrain().client)
            if not variant or not pb.stage_variant(atlas, "system_persona", variant):
                return
            text, keyboard = prompt_variant_message("system_persona", variant)
            self.api.send_message(self.pulse_chat_id, text, reply_markup=keyboard)
        except Exception as exc:  # pragma: no cover
            print(f"Promptbreeder failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_rsi_self_improve(self, now, atlas: MemoryAtlasStore) -> None:
        """Fase C — o Nexus PROPÕE melhoria do próprio prompt (gated NEXUS_SELF_EDIT_ENABLED, OFF
        por padrão). Semanal, guiado por telemetria de falha. Só PROPÕE: o Maestro aprova por botão
        e só o worker-host aplica, com sandbox + rollback. Nunca derruba o worker."""
        from datetime import datetime, timezone
        from nexus_core.rsi.config import self_edit_enabled

        if not self_edit_enabled():
            return
        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("rsi_self_improve", 7 * 86400, utc_now):
            return
        atlas.cadence_mark_ran("rsi_self_improve", utc_now)
        try:
            from nexus_core.rsi.self_improve import maybe_propose_prompt_improvement

            res = maybe_propose_prompt_improvement(atlas, NexusBrain(), now=now)
            if res:
                print(f"Nexus self-improve proposal: {res.get('status')}", flush=True)
        except Exception as exc:  # pragma: no cover
            print(f"RSI self-improve failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_announce_self_edits(self, atlas: MemoryAtlasStore) -> None:
        """Anuncia ao Maestro as propostas de AUTO-EDIÇÃO pendentes, com botões aprovar/recusar.
        Anti-spam por id (memória). A GERAÇÃO das propostas é gated (self_edit off por padrão);
        quando existir, é aqui que o Rafa decide — e só o worker-host aplica, com rollback."""
        if not self.pulse_chat_id:
            return
        try:
            pending = atlas.list_self_edit_proposals(status="pending", limit=5)
        except Exception:
            return
        from nexus_core.proactive.approvals import self_edit_message

        for prop in pending:
            if prop["id"] in self._announced_self_edits:
                continue
            try:
                text, keyboard = self_edit_message(prop)
                self.api.send_message(self.pulse_chat_id, text, reply_markup=keyboard)
                self._announced_self_edits.add(prop["id"])
            except Exception as exc:  # pragma: no cover
                print(f"Self-edit announce failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_prune_snapshots(self, atlas: MemoryAtlasStore) -> None:
        """Faxina diária dos snapshots de DB (retenção por contagem+tempo) — impede que
        /data/snapshots cresça sem limite até estourar disco (o que travaria CB-6). Protege
        o v0-baseline. Nunca derruba o worker."""
        from datetime import datetime, timezone

        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("snapshot_prune", 24 * 3600, utc_now):
            return
        atlas.cadence_mark_ran("snapshot_prune", utc_now)
        try:
            from nexus_core.rsi.snapshots import default_snapshot_dir, prune

            result = prune(default_snapshot_dir(atlas.db_path), protected=("v0-baseline",))
            if result.get("deleted"):
                print(f"Nexus snapshot prune: removeu {len(result['deleted'])}", flush=True)
        except Exception as exc:  # pragma: no cover
            print(f"Snapshot prune failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_sleep_time(self, now, atlas: MemoryAtlasStore) -> None:
        try:
            result = maybe_sleep_time(atlas, now)
            if result:
                print(
                    f"Nexus sleep-time: obs={result.get('observations', 0)} "
                    f"events={result.get('events_seen', 0)}",
                    flush=True,
                )
                # Boletim diário: o Nexus se conta pro Rafa no Telegram (sai junto do "sonho").
                self._send_daily_report(atlas)
        except Exception as exc:  # pragma: no cover
            print(f"Sleep-time failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_backfill_embeddings(self, atlas: MemoryAtlasStore) -> None:
        """Fase 5 — preenche embeddings pendentes em lotes pequenos. Rate-limited por cadência
        (UTC absoluto) p/ não martelar o Ollama compartilhado do VPS. Nunca derruba o worker."""
        from datetime import datetime, timezone

        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("embed_backfill", 120, utc_now):
            return
        atlas.cadence_mark_ran("embed_backfill", utc_now)
        try:
            done = atlas.backfill_embeddings(limit=12)
            if done:
                print(f"Nexus embed backfill: {done} nós", flush=True)
        except Exception as exc:  # pragma: no cover
            print(f"Embed backfill failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _send_daily_report(self, atlas: MemoryAtlasStore) -> None:
        """Boletim GATEADO: dia redondo = silêncio; percalço/recuperação = boletim;
        domingo = resumo da semana. Nunca derruba o worker."""
        if not self.pulse_chat_id:
            return
        try:
            from datetime import datetime, timezone
            from nexus_core.rsi.report import build_daily_report_if_notable
            text = build_daily_report_if_notable(atlas, datetime.now(timezone.utc))
            if text:
                self.api.send_message(self.pulse_chat_id, text)
        except Exception as exc:  # pragma: no cover
            print(f"Daily report failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_stale_sweep(self, now, atlas: MemoryAtlasStore) -> None:
        """Faxina semanal (Onda 1.1): RESOLVE sozinha por evidência da conversa e manda
        UM resumo do que fez. Sem lote de botões — feedback do Rafa (2026-07-17):
        organizar é trabalho do assistente, não dele. Nunca derruba o worker."""
        if not self.pulse_chat_id or now.hour < 9:
            return
        from datetime import datetime, timezone

        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("stale_sweep", 7 * 86400, utc_now):
            return
        atlas.cadence_mark_ran("stale_sweep", utc_now)  # marca já: evita retry-storm de LLM
        try:
            from nexus_core.conversation.history import ConversationStore
            from nexus_core.proactive.stale_tasks import reconcile_stale_tasks

            result = reconcile_stale_tasks(atlas, ConversationStore(), NexusBrain(), now)
            if result.get("message"):
                self.api.send_message(self.pulse_chat_id, result["message"])
            atlas.log_event(
                event_type="proactive.stale_sweep", component="proactive", site="cron", ok=1,
                details={key: result.get(key) for key in ("completed", "archived", "kept")},
            )
        except Exception as exc:  # pragma: no cover
            print(f"Stale sweep failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_routine_advice(self, now, atlas: MemoryAtlasStore) -> None:
        """Conselheiro de rotina (plano original do Rafa): 1x/semana (domingo de manhã) o Nexus cruza
        rotina + anotações e manda FEEDBACK + SUGESTÕES + OPÇÕES de melhoria, com 👍/👎. Reusa o
        anti-repetição e o aprendizado por feedback. Nunca derruba o worker."""
        if not self.pulse_chat_id or now.weekday() != 6 or now.hour < self.pulse_hour or now.hour >= 21:
            return
        from datetime import datetime, timezone

        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("routine_advice", 6 * 86400, utc_now):
            return
        atlas.cadence_mark_ran("routine_advice", utc_now)  # marca já: evita retry-storm de LLM
        try:
            from nexus_core.proactive.advisor import build_routine_advice

            result = build_routine_advice(atlas, NexusBrain(), now)
            if result:
                from nexus_core.proactive.approvals import feedback_keyboard
                text, batch = result
                keyboard = feedback_keyboard(batch) if batch else None
                self.api.send_message(self.pulse_chat_id, text, reply_markup=keyboard)
            atlas.log_event(
                event_type="proactive.routine_advice", component="proactive", site="cron",
                ok=1, details={"sent": bool(result)},
            )
        except Exception as exc:  # pragma: no cover
            print(f"Routine advice failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_promise_followup(self, now, atlas: MemoryAtlasStore) -> None:
        """Follow-through de promessas: cobra gentilmente (e específico) o que o Rafa disse que ia
        fazer, resolve as que a conversa já mostra feitas. Roda de dia, a cada ~12h, com cooldown/
        teto por promessa (na própria promessa). Nunca derruba o worker."""
        if not self.pulse_chat_id or now.hour < 9 or now.hour >= 21:
            return
        from datetime import datetime, timezone

        utc_now = datetime.now(timezone.utc)
        if not atlas.cadence_should_run("promise_followup", 12 * 3600, utc_now):
            return
        atlas.cadence_mark_ran("promise_followup", utc_now)  # marca já: evita retry-storm de LLM
        try:
            from nexus_core.conversation.history import ConversationStore
            from nexus_core.proactive.promises import reconcile_promises

            result = reconcile_promises(atlas, ConversationStore(), NexusBrain(), now)
            if result.get("message"):
                self.api.send_message(self.pulse_chat_id, result["message"])
            atlas.log_event(
                event_type="proactive.promise_followup", component="proactive", site="cron", ok=1,
                details={key: result.get(key) for key in ("resolved", "nudged")},
            )
        except Exception as exc:  # pragma: no cover
            print(f"Promise follow-up failed: {type(exc).__name__}", file=sys.stderr, flush=True)

    def _maybe_consolidate(self, now) -> None:
        from datetime import datetime, timezone

        # Cadência usa relógio UTC ABSOLUTO (independe de fuso/zoneinfo) — robusto a
        # restart. `now` (local) só serve de contexto pro cérebro na consolidação.
        utc_now = datetime.now(timezone.utc)
        atlas = self.atlas
        if not atlas.cadence_should_run("consolidate", self.consolidate_hours * 3600, utc_now):
            return
        # Lock: se outra rodada já está em andamento, não pisa em cima.
        if not atlas.cadence_try_lock("consolidate", utc_now, ttl_seconds=self.consolidate_hours * 3600):
            return
        atlas.cadence_mark_ran("consolidate", utc_now)  # marca já: evita retry-storm a cada tick se falhar
        try:
            stats = consolidate_memory(atlas, NexusBrain(), now)
            print(f"Nexus consolidation: {stats}", flush=True)
            self._announce_merge_summary(stats.get("auto_merged") or [])
        except Exception as exc:  # pragma: no cover
            print(f"Consolidation failed: {exc}", file=sys.stderr, flush=True)
        finally:
            atlas.cadence_release_lock("consolidate")

    def _announce_merge_summary(self, merged: list[dict]) -> None:
        """Fusões que o Nexus fez SOZINHO viram UM aviso curto, sem botão (resolve-e-avisa).
        O Rafa não decide organização de grafo — o assistente organiza e conta. É reversível,
        então se algo ficou errado ele só pede pra desfazer."""
        if not merged or not self.pulse_chat_id:
            return
        linhas = "\n".join(f"• {m.get('resumo', '')}" for m in merged[:6])
        extra = "" if len(merged) <= 6 else f"\n(+{len(merged) - 6} outras)"
        text = (
            "🧹 Organizei umas memórias duplicadas no seu grafo:\n"
            f"{linhas}{extra}\n"
            "Foi reversível — se alguma não era duplicata, é só falar que eu desfaço."
        )
        try:
            self.api.send_message(self.pulse_chat_id, text)
        except Exception as exc:  # pragma: no cover
            print(f"Merge summary announce failed: {exc}", file=sys.stderr, flush=True)

    def _maybe_pulse(self, now) -> None:
        if not self.pulse_chat_id:
            return
        today = now.strftime("%Y-%m-%d")
        atlas = self.atlas
        # Guarda de data DURÁVEL (settings): não manda o pulso 2x no mesmo dia mesmo após restart.
        if atlas.get_setting("cadence.pulse.last_date", "") == today or now.hour < self.pulse_hour:
            return
        try:
            coach_mode = atlas.get_setting("coach_mode", "on") != "off"
            supportive_mode = atlas.get_setting("supportive_mode", "off") != "off"
            result = build_coach_message(atlas, NexusBrain(), now, coach_mode, supportive_mode)
        except Exception as exc:  # pragma: no cover
            # Falha ao CONSTRUIR => NÃO marca o dia: tenta de novo no próximo tick (não perde o pulso).
            print(f"Daily coach failed: {exc}", file=sys.stderr, flush=True)
            return
        # Construiu (result pode ser None): marca o dia p/ não reconstruir a cada tick (evita gastar LLM).
        atlas.set_setting("cadence.pulse.last_date", today)
        if result:
            from nexus_core.proactive.approvals import feedback_keyboard
            text, batch = result
            keyboard = feedback_keyboard(batch) if batch else None
            self.api.send_message(self.pulse_chat_id, text, reply_markup=keyboard)


def _pulse_chat_id() -> str | None:
    explicit = os.getenv("NEXUS_PULSE_CHAT_ID", "").strip()
    if explicit:
        return explicit
    allowed = _allowed_user_ids(os.getenv("TELEGRAM_ALLOWED_USER_IDS", ""))
    return next(iter(sorted(allowed)), None)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Nexus Telegram in polling mode.")
    parser.add_argument("--once", action="store_true", help="Poll once and exit.")
    args = parser.parse_args()

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        print("TELEGRAM_BOT_TOKEN is required to run Telegram polling.", file=sys.stderr)
        return 2

    webhook_secret = os.getenv("NEXUS_WEBHOOK_SECRET", "").strip()
    if not webhook_secret:
        print("NEXUS_WEBHOOK_SECRET is required to run Telegram polling.", file=sys.stderr)
        return 2

    # Invariante #4 do RSI: snapshot ANTES de toda destruição HARD, SEM exceção configurável.
    # Em produção, recusa iniciar com snapshot desligado (mesmo rigor do webhook_secret).
    if os.getenv("NEXUS_ENV", "local").strip().lower() in {"prod", "production"} and \
            os.getenv("NEXUS_SNAPSHOT_ENABLED", "true").strip().lower() in {"0", "false", "no", "off"}:
        print("NEXUS_SNAPSHOT_ENABLED=false é proibido em produção (invariante #4 do RSI).", file=sys.stderr)
        return 2

    api = TelegramAPI(token)
    worker = TelegramPollingWorker(
        api=api,
        webhook_secret=webhook_secret,
        allowed_user_ids=_allowed_user_ids(os.getenv("TELEGRAM_ALLOWED_USER_IDS", "")),
        poll_timeout_seconds=_int_env("TELEGRAM_POLL_TIMEOUT_SECONDS", 25),
        poll_interval_seconds=_float_env("TELEGRAM_POLL_INTERVAL_SECONDS", 1.0),
    )
    if args.once:
        worker.poll_once(None)
        return 0

    proactive = ProactiveWorker(
        api=api,
        reminders=ReminderStore(),
        pulse_chat_id=_pulse_chat_id(),
        tick_seconds=_float_env("NEXUS_PROACTIVE_TICK_SECONDS", 30.0),
        pulse_hour=_int_env("NEXUS_PULSE_HOUR", 8),
        consolidate_hours=_float_env("NEXUS_CONSOLIDATE_HOURS", 6.0),
    )
    proactive.start()

    worker.run_forever()
    return 0


def _telegram_audio_file_id(update: dict[str, Any]) -> str | None:
    message = update.get("message") or update.get("edited_message") or {}
    for key in ("voice", "audio"):
        media = message.get(key) or {}
        file_id = media.get("file_id")
        if file_id:
            return str(file_id)
    return None


def _allowed_user_ids(raw: str) -> set[str]:
    return {part.strip() for part in raw.split(",") if part.strip()}


def _int_env(key: str, default: int) -> int:
    raw = os.getenv(key, "").strip()
    return int(raw) if raw else default


def _float_env(key: str, default: float) -> float:
    raw = os.getenv(key, "").strip()
    return float(raw) if raw else default


def _split_telegram_text(text: str) -> list[str]:
    clean = text.strip() or "Recebido."
    return [clean[index : index + MAX_TELEGRAM_TEXT_LENGTH] for index in range(0, len(clean), MAX_TELEGRAM_TEXT_LENGTH)]


if __name__ == "__main__":
    raise SystemExit(main())
