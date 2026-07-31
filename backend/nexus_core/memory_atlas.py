from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any

from datetime import timedelta
from uuid import uuid4

from .models import CalendarEvent, GraphEdge, GraphNode, InboundMessage, PipelineResult
from .security import redact_text, validate_webhook_secret

# Sentinel p/ o cache lazy do embedder: distingue "ainda não construído" de "construído = None".
_UNSET = object()


def _humanize_age(iso_ts: str | None, now: datetime | None = None) -> str:
    """Idade de um timestamp ISO em pt-BR aproximado ('hoje', 'ontem', 'há 3 dias',
    'há 2 semanas', 'há 4 meses'). Vazio/ilegível -> ''. Nunca levanta.

    É o que dá ao cérebro noção de TEMPORALIDADE das memórias recuperadas: sem isto,
    uma nota de um mês atrás parece tão atual quanto a de hoje (bug de 'não entende
    quando a nota foi feita')."""
    if not iso_ts:
        return ""
    try:
        ts = datetime.fromisoformat(str(iso_ts))
    except (TypeError, ValueError):
        return ""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    ref = now or datetime.now(timezone.utc)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=timezone.utc)
    days = (ref - ts).days
    if days < 0:
        return ""
    if days == 0:
        return "hoje"
    if days == 1:
        return "ontem"
    if days < 7:
        return f"há {days} dias"
    if days < 30:
        weeks = days // 7
        return "há 1 semana" if weeks == 1 else f"há {weeks} semanas"
    if days < 365:
        months = days // 30
        return "há 1 mês" if months == 1 else f"há {months} meses"
    years = days // 365
    return "há 1 ano" if years == 1 else f"há {years} anos"


# CB-3 (colapso de grafo) para lotes SOFT: acima deste nº de nós arquivados num único
# apply_mutations, o efeito vira CRÍTICO (alerta o Maestro) mesmo sendo reversível — o gate de
# massa do choke point só conta destruição HARD, então sem isto um arquivamento gigante (bug de
# cron / LLM fora do trilho) passava como "rotina", sem sinal nenhum.
_SOFT_MASS_THRESHOLD = 25


NODE_COLORS = {
    "idea": "#2dd4bf",
    "task": "#f59e0b",
    "event": "#a78bfa",
    "note": "#38bdf8",
    "decision": "#fb7185",
    "document": "#818cf8",
    "concept": "#eab308",
    "person": "#f472b6",
    "org": "#10b981",
    "place": "#7dd3fc",
    "project": "#22c55e",
    "message": "#94a3b8",
    "contact_note": "#f472b6",
    "project_update": "#22c55e",
    "question": "#60a5fa",
    "unknown": "#cbd5e1",
}

NODE_SHAPES = {
    "idea": "sphere",
    "task": "cube",
    "event": "hexagon",
    "note": "sphere",
    "decision": "octagon",
    "document": "cube",
    "concept": "diamond",
    "person": "triangle",
    "org": "octagon",
    "place": "diamond",
    "project": "hexagon",
    "message": "sphere",
    "contact_note": "triangle",
    "project_update": "hexagon",
    "question": "diamond",
    "unknown": "sphere",
}

HIDDEN_GRAPH_NODE_TYPES = {"message"}

# O nó do próprio usuário (Rafa) é o centro de tudo: estrela dourada, única no grafo.
SELF_USER_KEY = "rafael"
SELF_USER_COLOR = "#FFD700"


def _node_embed_text(label: str, properties: dict[str, Any] | None) -> str:
    """Texto-fonte do embedding de um nó: rótulo + resumo + tags.

    Fórmula ÚNICA, espelhada em _upsert_node, search_relevant_nodes e backfill_embeddings — o
    vetor persistido PRECISA vir do mesmo texto que a busca compara, senão o cosseno mente.
    """
    props = properties if isinstance(properties, dict) else {}
    summary = str(props.get("summary", "") or "")
    tags = props.get("tags") or []
    tags_text = " ".join(t for t in tags if isinstance(t, str)) if isinstance(tags, list) else ""
    return f"{label} {summary} {tags_text}".strip()
# A ficha do Rafa (pre-form) mora numa setting própria — NÃO nas properties do nó person:rafael,
# que o _upsert_node reescreve a cada mensagem. Assim a ficha é aditiva e nunca é sobrescrita.
SELF_PROFILE_SETTING = "self_profile"

# Ciclo de vida de uma skill (RSI Fase B). Enum fechado: estados fora disto somem das queries.
_VALID_SKILL_STATUSES = {"candidate", "quarantine", "active", "rejected"}


def _approved(approval_tok: str | None) -> bool:
    """Token do Maestro válido = HMAC contra NEXUS_MAESTRO_APPROVAL_SECRET.

    Fail-closed: sem o segredo no ambiente, NENHUM token autoriza. Truthiness sozinha
    JAMAIS libera mutação destrutiva (qualquer string passaria — invariante crítico:
    "mutação crítica → Maestro"). Mesmo gate da Fase B (rsi/promptbreeder._approved),
    agora também no choke point #2 (apply_mutations).
    """
    return validate_webhook_secret(approval_tok, os.getenv("NEXUS_MAESTRO_APPROVAL_SECRET", ""))


class MemoryAtlasStore:
    def __init__(self, db_path: str | os.PathLike[str] | None = None):
        self.db_path = Path(db_path or os.getenv("NEXUS_MEMORY_DB", "/data/memory-atlas.sqlite3"))
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._embedder_cache: Any = _UNSET  # Fase 5: embedder semântico, construído no 1º uso
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        return connection

    @contextmanager
    def _db(self):
        """Conexão com commit-no-sucesso E close garantido. `with sqlite3.connect(...)` sozinho
        só commita — NÃO fecha o file descriptor; era candidato ao vazamento de FDs que derrubou
        o poller com EMFILE (fix paliativo: ulimit 65536). Aqui o FD morre no bloco, sempre."""
        connection = self._connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _get_embedder(self):
        """Embedder semântico (Ollama), lazy e cacheado. None = modo lexical — quando não há
        NEXUS_EMBED_URL, o host está fora da allowlist anti-SSRF, ou o import falha. Construir
        é barato (não conecta); a conexão só acontece em .embed(). NUNCA derruba o chamador."""
        if self._embedder_cache is _UNSET:
            try:
                from .rsi.embeddings import build_embedder_from_env
                self._embedder_cache = build_embedder_from_env()
            except Exception:
                self._embedder_cache = None
        return self._embedder_cache

    def get_setting(self, key: str, default: str) -> str:
        with self._db() as connection:
            row = connection.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        with self._db() as connection:
            connection.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # --- Cadência durável + lock (RSI item 13, pré-requisito da Fase A) ------
    # O estado de "quando rodou pela última vez" mora em `settings` (sobrevive a
    # restart) e um lock simples evita duas rodadas concorrentes pisarem uma na outra.

    def cadence_should_run(self, key: str, interval_seconds: float, now: datetime) -> bool:
        """True se já passou `interval_seconds` desde a última execução de `key`."""
        last = self.get_setting(f"cadence.{key}.last", "")
        if not last:
            return True
        try:
            last_dt = datetime.fromisoformat(last)
            return (now - last_dt).total_seconds() >= interval_seconds
        except Exception:
            return True  # valor corrompido OU mistura naive/aware => roda (default seguro)

    def cadence_mark_ran(self, key: str, now: datetime) -> None:
        self.set_setting(f"cadence.{key}.last", now.isoformat())

    def cadence_try_lock(self, key: str, now: datetime, ttl_seconds: float = 900) -> bool:
        """Adquire o lock de `key` atomicamente (BEGIN IMMEDIATE). False se outro o
        segura e ainda não expirou. TTL evita lock preso para sempre se um processo morrer."""
        lock_key = f"cadence.{key}.lock_until"
        connection = None
        try:
            connection = self._connect_tx()
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute("SELECT value FROM settings WHERE key = ?", (lock_key,)).fetchone()
            if row and row["value"]:
                try:
                    if datetime.fromisoformat(row["value"]) > now:
                        connection.execute("ROLLBACK")
                        return False
                except Exception:
                    pass  # valor corrompido/naive: trata como livre (e sobrescreve = self-heal)
            until = (now + timedelta(seconds=ttl_seconds)).isoformat()
            connection.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (lock_key, until),
            )
            connection.execute("COMMIT")
            return True
        except Exception:
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                except Exception:
                    pass
            return False
        finally:
            if connection is not None:
                connection.close()

    def cadence_release_lock(self, key: str) -> None:
        self.set_setting(f"cadence.{key}.lock_until", "")

    # --- RSI Fase 0: telemetria estruturada (caixa-preta) -------------------

    _EVENT_COLUMNS = (
        "request_id", "turn_id", "site", "component", "event_type", "severity",
        "user_id", "message_id", "provider", "model", "latency_ms", "tokens_in",
        "tokens_out", "http_status", "ok", "used_fallback", "parse_clean",
        "error_type", "confidence",
    )

    def log_event(self, *, event_type: str, component: str, details: dict | None = None, **fields: Any) -> None:
        """Grava um evento estruturado, append-only. NUNCA levanta (não derruba o hot-path).

        INVARIANTE de segurança: `details` é redatado por `redact_text` AQUI DENTRO
        (não confia no chamador) e truncado, antes de virar JSON. Assim é impossível
        gravar um segredo em `details_json`. `error_type` deve ser só o nome da classe
        da exceção (`type(exc).__name__`), nunca `str(exc)`.
        """
        try:
            row: dict[str, Any] = {key: fields.get(key) for key in self._EVENT_COLUMNS}
            row["event_type"] = event_type
            row["component"] = component
            row.setdefault("site", "reactive")
            if not row.get("site"):
                row["site"] = "reactive"
            row.setdefault("severity", "info")
            if not row.get("severity"):
                row["severity"] = "info"
            row["ok"] = 1 if row.get("ok", 1) in (1, True, None) else 0
            row["used_fallback"] = 1 if row.get("used_fallback") in (1, True) else 0

            details_json = None
            if details:
                # Limita a ENTRADA do regex antes de redigir: string gigante poderia causar
                # backtracking catastrófico e ser engolida em silêncio (perderia o evento).
                safe = {
                    key: (redact_text(value[:1000])[:500] if isinstance(value, str) else value)
                    for key, value in details.items()
                }
                details_json = json.dumps(safe, ensure_ascii=False)[:2000]

            columns = ["id", "ts", *self._EVENT_COLUMNS, "details_json", "redacted"]
            values = [
                f"evt-{uuid4().hex[:16]}",
                datetime.now(timezone.utc).isoformat(),
                *[row.get(col) for col in self._EVENT_COLUMNS],
                details_json,
                1,
            ]
            placeholders = ", ".join("?" for _ in columns)
            with self._db() as connection:
                connection.execute(
                    f"INSERT INTO events ({', '.join(columns)}) VALUES ({placeholders})",
                    values,
                )
        except Exception:  # nunca derruba quem está só tentando registrar um evento
            return None

    def recent_events(
        self,
        *,
        since_iso: str | None = None,
        event_types: list[str] | None = None,
        site: str | None = None,
        limit: int = 500,
    ) -> list[dict]:
        """Lê eventos estruturados. NÃO retorna details_json cru para consumidores
        de auto-melhoria — só os campos estruturados + um resumo do tamanho."""
        clauses = []
        params: list[Any] = []
        if since_iso:
            clauses.append("ts >= ?")
            params.append(since_iso)
        if site:
            clauses.append("site = ?")
            params.append(site)
        if event_types:
            placeholders = ", ".join("?" for _ in event_types)
            clauses.append(f"event_type IN ({placeholders})")
            params.extend(event_types)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        with self._db() as connection:
            rows = connection.execute(
                f"""
                SELECT id, ts, request_id, turn_id, site, component, event_type, severity,
                       provider, model, latency_ms, http_status, ok, used_fallback,
                       parse_clean, error_type, confidence
                FROM events {where}
                ORDER BY ts DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(row) for row in rows]

    def daily_event_rollup(self, day_iso: str) -> dict:
        """Resumo numérico de um dia (para o sleep-time da Fase A consultar)."""
        start = f"{day_iso}T00:00:00"
        end = f"{day_iso}T23:59:59.999999"
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT event_type, COUNT(*) AS n, SUM(CASE WHEN ok=0 THEN 1 ELSE 0 END) AS fails
                FROM events WHERE ts >= ? AND ts <= ?
                GROUP BY event_type
                """,
                (start, end),
            ).fetchall()
        by_type = {row["event_type"]: {"n": row["n"], "fails": row["fails"]} for row in rows}
        return {
            "day": day_iso,
            "brain_degraded": by_type.get("brain.degraded", {}).get("n", 0),
            "parse_dirty": by_type.get("brain.parse_dirty", {}).get("n", 0),
            "fallbacks": by_type.get("llm.fallback_triggered", {}).get("n", 0),
            "voice_empty": by_type.get("voice.empty", {}).get("n", 0),
            "voice_low_quality": by_type.get("voice.low_quality", {}).get("n", 0),
            "negative_feedback": by_type.get("user.negative_feedback", {}).get("n", 0),
            "by_type": by_type,
        }

    def enqueue_sandbox_job(
        self, *, code: str, language: str = "python", env: dict | None = None,
        timeout_sec: int = 30, source: str = "worker", op: str = "run",
    ) -> str:
        """Enfileira um job para o worker-host executar isolado. NÃO executa nada aqui.

        O payload (código + env) fica em payload_json com status 'pending'. O worker-host
        (fora do container) é quem puxa e roda. Ver rsi/sandbox.py (invariantes #7/#8).
        """
        job_id = f"sbx-{uuid4().hex[:16]}"
        payload = json.dumps(
            {"code": code, "env": dict(env or {}), "timeout_sec": int(timeout_sec)},
            ensure_ascii=False,
        )
        with self._db() as connection:
            connection.execute(
                "INSERT INTO sandbox_jobs (id, ts, source, op, language, payload_json, status) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending')",
                (job_id, datetime.now(timezone.utc).isoformat(), source, op, language, payload),
            )
        return job_id

    # --- RSI Fase A: auto-observações + contagem de eventos (CB-2) -----------

    def count_events_since(self, event_type: str, since_iso: str) -> int:
        """Quantos eventos de um tipo desde `since_iso` (para o circuit-breaker CB-2)."""
        with self._db() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS n FROM events WHERE event_type = ? AND ts >= ?",
                (event_type, since_iso),
            ).fetchone()
        return int(row["n"]) if row else 0

    def add_self_observation(
        self, *, kind: str, observation: str, confidence: float = 0.3, source_count: int = 0
    ) -> str:
        """Grava uma auto-observação (low-confidence, não-corroborada). NUNCA levanta."""
        obs_id = f"obs-{uuid4().hex[:16]}"
        try:
            with self._db() as connection:
                connection.execute(
                    "INSERT INTO self_observations (id, ts, kind, observation, confidence, corroborated, source_count) "
                    "VALUES (?, ?, ?, ?, ?, 0, ?)",
                    (obs_id, datetime.now(timezone.utc).isoformat(), kind,
                     redact_text(observation)[:1000], float(confidence), int(source_count)),
                )
        except Exception:
            return obs_id
        return obs_id

    def recent_self_observations(self, *, limit: int = 20) -> list[dict]:
        with self._db() as connection:
            rows = connection.execute(
                "SELECT id, ts, kind, observation, confidence, corroborated, source_count "
                "FROM self_observations ORDER BY ts DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    # --- Anti-repetição do proativo: memória do que o Nexus JÁ FALOU ----------

    def record_proactive_sent(
        self, *, kind: str, text: str, embedding: str | None = None, batch: str | None = None
    ) -> str | None:
        """Registra um proativo (pulso/coach/insight) que FOI enviado ao Rafa, p/ não repetir.
        Embeda o texto (se houver embedder) pra permitir dedup semântica depois. `batch` agrupa os
        insights de UMA mensagem (o 👍/👎 do Rafa vale pro batch todo). NUNCA levanta."""
        text = (text or "").strip()
        if not text:
            return None
        if embedding is None:
            embedder = self._get_embedder()
            if embedder is not None:
                try:
                    from .rsi.embeddings import to_json
                    embedding = to_json(embedder.embed(text))
                except Exception:
                    embedding = None
        sent_id = f"psent-{uuid4().hex[:16]}"
        try:
            with self._db() as connection:
                connection.execute(
                    "INSERT INTO proactive_sent (id, ts, kind, text, embedding_json, batch) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (sent_id, datetime.now(timezone.utc).isoformat(),
                     kind[:40], redact_text(text)[:1000], embedding, batch),
                )
        except Exception:
            return None
        return sent_id

    def set_proactive_feedback(self, batch: str, feedback: str) -> int:
        """Grava o 👍/👎 do Rafa em TODOS os insights de um batch. Retorna quantas linhas marcou.
        `feedback` = 'up' (útil) | 'down' (ruído). NUNCA levanta."""
        batch = (batch or "").strip()
        if not batch or feedback not in ("up", "down"):
            return 0
        try:
            with self._db() as connection:
                cur = connection.execute(
                    "UPDATE proactive_sent SET feedback = ? WHERE batch = ?", (feedback, batch)
                )
            return cur.rowcount
        except Exception:
            return 0

    def recent_proactive_feedback(
        self, *, days: int = 30, limit: int = 40, now: datetime | None = None
    ) -> dict[str, list[str]]:
        """O que o Rafa marcou como útil (👍) vs ruído (👎) nos últimos `days` dias — pro cérebro
        aprender O QUE dizer. Retorna {'up': [...textos...], 'down': [...]}. NUNCA levanta."""
        ref = now or datetime.now(timezone.utc)
        cutoff = (ref - timedelta(days=max(days, 1))).isoformat()
        out: dict[str, list[str]] = {"up": [], "down": []}
        try:
            with self._db() as connection:
                rows = connection.execute(
                    "SELECT text, feedback FROM proactive_sent "
                    "WHERE feedback IN ('up','down') AND ts >= ? ORDER BY ts DESC LIMIT ?",
                    (cutoff, int(limit)),
                ).fetchall()
        except Exception:
            return out
        for row in rows:
            bucket = out.get(row["feedback"])
            if bucket is not None and row["text"]:
                bucket.append(row["text"])
        return out

    def recent_knowledge(self, *, days: int = 30, limit: int = 40, now: datetime | None = None) -> list[dict]:
        """As ANOTAÇÕES recentes do Rafa concatenadas (notas/ideias/decisões/projetos/conceitos) — a
        matéria-prima do conselheiro de rotina, que cruza tudo pra sugerir melhorias. Cada item leva a
        idade (`quando`). NUNCA levanta."""
        ref = now or datetime.now(timezone.utc)
        cutoff = (ref - timedelta(days=max(days, 1))).isoformat()
        types = ("note", "idea", "decision", "project", "project_update", "concept", "contact_note")
        placeholders = ",".join("?" * len(types))
        try:
            with self._db() as connection:
                rows = connection.execute(
                    f"SELECT type, key, label, properties_json, created_at FROM graph_nodes "
                    f"WHERE type IN ({placeholders}) AND archived = 0 AND key NOT LIKE 'memory:%' "
                    f"AND created_at >= ? ORDER BY created_at DESC LIMIT ?",
                    (*types, cutoff, int(limit)),
                ).fetchall()
        except Exception:
            return []
        out: list[dict] = []
        for row in rows:
            try:
                props = json.loads(row["properties_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
            except (TypeError, ValueError):
                props = {}
            out.append({
                "type": row["type"], "label": row["label"],
                "summary": str(props.get("summary", "") or "")[:200],
                "quando": _humanize_age(row["created_at"], ref),
            })
        return out

    def recent_proactive(self, *, days: int = 14, limit: int = 200, now: datetime | None = None) -> list[dict]:
        """Proativos enviados nos últimos `days` dias (texto + embedding). NUNCA levanta."""
        ref = now or datetime.now(timezone.utc)
        cutoff = (ref - timedelta(days=max(days, 1))).isoformat()
        try:
            with self._db() as connection:
                rows = connection.execute(
                    "SELECT ts, kind, text, embedding_json FROM proactive_sent "
                    "WHERE ts >= ? ORDER BY ts DESC LIMIT ?",
                    (cutoff, int(limit)),
                ).fetchall()
        except Exception:
            return []
        return [dict(row) for row in rows]

    def is_proactive_repeat(
        self, text: str, *, days: int = 14, threshold: float = 0.86,
        lexical_threshold: float = 0.6, now: datetime | None = None,
    ) -> bool:
        """True se `text` é ~duplicata de algo já enviado nos últimos `days` dias — pra o Nexus
        não repetir insight. Semântico (cosseno ≥ threshold) quando há embedder; senão lexical
        (sobreposição ≥ lexical_threshold). Conservador: sem base de comparação => False (passa)."""
        text = (text or "").strip()
        if not text:
            return False
        recent = self.recent_proactive(days=days, now=now)
        if not recent:
            return False
        from .rsi.embeddings import cosine, from_json, lexical_overlap
        q_vec = None
        embedder = self._get_embedder()
        if embedder is not None:
            try:
                q_vec = embedder.embed(text)
            except Exception:
                q_vec = None
        for row in recent:
            if q_vec is not None:
                n_vec = from_json(row.get("embedding_json"))
                if n_vec is not None and cosine(q_vec, n_vec) >= threshold:
                    return True
            if lexical_overlap(text, row.get("text", "")) >= lexical_threshold:
                return True
        return False

    # --- RSI Fase B: biblioteca de skills ------------------------------------
    # Ciclo de vida: candidate (guardada, não testada) → quarantine (passou no
    # sandbox host, em N execuções de prova) → active (promovida) | rejected.
    # success_count só sobe com confirmação INDEPENDENTE (record_skill_run).

    def add_skill(
        self, *, name: str, description: str, code: str,
        tags: str = "", embedding: str | None = None, status: str = "candidate",
    ) -> str:
        """Guarda uma skill (status inicial `candidate`). NUNCA executa o código.

        `code` é preservado íntegro (precisa rodar no worker-host) mas com teto de
        tamanho; `description` é redatada (pode conter eco de texto do usuário).
        """
        if status not in _VALID_SKILL_STATUSES:
            raise ValueError(f"status de skill inválido: {status!r}")
        skill_id = f"skill-{uuid4().hex[:16]}"
        with self._db() as connection:
            connection.execute(
                "INSERT INTO skills (id, ts, name, description, code, tags, embedding, "
                "status, quarantine_runs, success_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0)",
                (skill_id, datetime.now(timezone.utc).isoformat(), name[:200],
                 redact_text(description)[:2000], code[:50000], tags[:500], embedding, status),
            )
        return skill_id

    def get_skill(self, skill_id: str) -> dict | None:
        with self._db() as connection:
            row = connection.execute("SELECT * FROM skills WHERE id = ?", (skill_id,)).fetchone()
        return dict(row) if row else None

    def list_skills(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        with self._db() as connection:
            if status is None:
                rows = connection.execute(
                    "SELECT * FROM skills ORDER BY ts DESC LIMIT ?", (int(limit),)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM skills WHERE status = ? ORDER BY ts DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
        return [dict(row) for row in rows]

    def set_skill_status(self, skill_id: str, status: str) -> None:
        if status not in _VALID_SKILL_STATUSES:
            raise ValueError(f"status de skill inválido: {status!r}")
        with self._db() as connection:
            connection.execute("UPDATE skills SET status = ? WHERE id = ?", (status, skill_id))

    def record_skill_run(self, skill_id: str, *, success: bool) -> None:
        """Registra UMA execução de prova (quarentena). success_count só com confirmação
        independente do worker-host — nunca a auto-avaliação da própria skill."""
        with self._db() as connection:
            connection.execute(
                "UPDATE skills SET quarantine_runs = quarantine_runs + 1, "
                "success_count = success_count + ? WHERE id = ?",
                (1 if success else 0, skill_id),
            )

    def corroborate_self_observation(self, obs_id: str) -> bool:
        """Marca uma auto-observação como corroborada (ex: confirmação externa do Rafa, ECHO).

        Só a partir daqui ela poderia realimentar evolução. Retorna True se atualizou algo.
        """
        with self._db() as connection:
            cur = connection.execute(
                "UPDATE self_observations SET corroborated = 1 WHERE id = ?", (obs_id,)
            )
        return cur.rowcount > 0

    # --- RSI Fase C: propostas de auto-edição + archive de variantes ---------

    def add_self_edit_proposal(self, *, target_path: str, reason: str, content: str) -> str:
        """Registra uma PROPOSTA de auto-edição (status pending). NUNCA aplica o código.

        Guarda o conteúdo (cap) + um sha256 pra auditoria; o worker-host é quem aplica.
        """
        proposal_id = f"edit-{uuid4().hex[:16]}"
        # Hash DEPOIS do truncamento: tem que bater com o que ficou gravado (cadeia de
        # custódia — o worker-host valida o conteúdo da tabela por este hash). `content`
        # fica puro (não-redatado): é código que o host precisa aplicar íntegro.
        stored_content = content[:50000]
        content_hash = hashlib.sha256(stored_content.encode("utf-8")).hexdigest()
        with self._db() as connection:
            connection.execute(
                "INSERT INTO self_edit_proposals (id, ts, target_path, reason, content, "
                "content_hash, status) VALUES (?, ?, ?, ?, ?, ?, 'pending')",
                (proposal_id, datetime.now(timezone.utc).isoformat(), target_path[:500],
                 redact_text(reason)[:1000], stored_content, content_hash),
            )
        return proposal_id

    def list_self_edit_proposals(self, *, status: str | None = None, limit: int = 100) -> list[dict]:
        with self._db() as connection:
            if status is None:
                rows = connection.execute(
                    "SELECT * FROM self_edit_proposals ORDER BY ts DESC LIMIT ?", (int(limit),)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM self_edit_proposals WHERE status = ? ORDER BY ts DESC LIMIT ?",
                    (status, int(limit)),
                ).fetchall()
        return [dict(row) for row in rows]

    def get_self_edit_proposal(self, proposal_id: str) -> dict | None:
        with self._db() as connection:
            row = connection.execute(
                "SELECT * FROM self_edit_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
        return dict(row) if row else None

    _VALID_SELF_EDIT_STATUSES = {
        "pending", "approved", "rejected", "applied", "rolled_back",
        "sandbox_failed", "rejected_host",
    }

    def set_self_edit_proposal_status(self, proposal_id: str, status: str) -> bool:
        """Atualiza o status de uma proposta de auto-edição. O fluxo de aprovação (Maestro por
        botão) leva pending->approved; o worker-host leva approved->applied/rolled_back/etc.
        Retorna True se atualizou algo. Status inválido é recusado (não corrompe o campo)."""
        if status not in self._VALID_SELF_EDIT_STATUSES:
            return False
        with self._db() as connection:
            cur = connection.execute(
                "UPDATE self_edit_proposals SET status = ? WHERE id = ?", (status, proposal_id)
            )
        return cur.rowcount > 0

    def add_variant(self, *, kind: str, summary: str, fitness: float = 0.0,
                    parent_id: str | None = None, ref: str = "") -> str:
        """Arquiva uma variante (DGM stepping stone). Só metadados — git fica no host."""
        variant_id = f"var-{uuid4().hex[:16]}"
        with self._db() as connection:
            connection.execute(
                "INSERT INTO variants (id, ts, kind, summary, fitness, parent_id, ref) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (variant_id, datetime.now(timezone.utc).isoformat(), kind[:50],
                 redact_text(summary)[:1000], float(fitness), parent_id, ref[:200]),
            )
        return variant_id

    def get_variant(self, variant_id: str) -> dict | None:
        with self._db() as connection:
            row = connection.execute("SELECT * FROM variants WHERE id = ?", (variant_id,)).fetchone()
        return dict(row) if row else None

    def list_variants(self, *, kind: str | None = None, limit: int = 200) -> list[dict]:
        with self._db() as connection:
            if kind is None:
                rows = connection.execute(
                    "SELECT * FROM variants ORDER BY ts DESC LIMIT ?", (int(limit),)
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM variants WHERE kind = ? ORDER BY ts DESC LIMIT ?",
                    (kind, int(limit)),
                ).fetchall()
        return [dict(row) for row in rows]

    def _initialize(self) -> None:
        with self._db() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    label TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    text TEXT NOT NULL,
                    source TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    message_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    metadata_json TEXT NOT NULL
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS graph_nodes (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    key TEXT NOT NULL,
                    label TEXT NOT NULL,
                    color TEXT NOT NULL,
                    shape TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    properties_json TEXT NOT NULL,
                    UNIQUE(type, key)
                )
                """
            )
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS graph_edges (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    target_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    strength REAL NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(source_id, target_id, relation)
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_memories_created_at ON memories(created_at)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_nodes_type ON graph_nodes(type)")
            # RSI Fase 0 — telemetria estruturada (caixa-preta do Nexus). Append-only.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    id            TEXT PRIMARY KEY,
                    ts            TEXT NOT NULL,
                    request_id    TEXT,
                    turn_id       TEXT,
                    site          TEXT NOT NULL DEFAULT 'reactive',
                    component     TEXT NOT NULL,
                    event_type    TEXT NOT NULL,
                    severity      TEXT NOT NULL DEFAULT 'info',
                    user_id       TEXT,
                    message_id    TEXT,
                    provider      TEXT,
                    model         TEXT,
                    latency_ms    REAL,
                    tokens_in     INTEGER,
                    tokens_out    INTEGER,
                    http_status   INTEGER,
                    ok            INTEGER NOT NULL DEFAULT 1,
                    used_fallback INTEGER NOT NULL DEFAULT 0,
                    parse_clean   INTEGER,
                    error_type    TEXT,
                    confidence    REAL,
                    details_json  TEXT,
                    redacted      INTEGER NOT NULL DEFAULT 1
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_events_request ON events(request_id)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_events_site_sev ON events(site, severity)")

            # RSI Fase 0 — salvaguardas de mutação reversível (invariantes #3, #12).
            # Migração idempotente: bancos antigos ganham as colunas sem perder dados.
            node_cols = {row["name"] for row in connection.execute("PRAGMA table_info(graph_nodes)").fetchall()}
            if "protected" not in node_cols:
                connection.execute("ALTER TABLE graph_nodes ADD COLUMN protected INTEGER NOT NULL DEFAULT 0")
            if "archived" not in node_cols:
                connection.execute("ALTER TABLE graph_nodes ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_nodes_archived ON graph_nodes(archived)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_nodes_updated ON graph_nodes(updated_at)")
            # Fase 5 — busca semântica: vetor do nó persistido (amortizado, computado no upsert
            # só quando o texto-fonte muda). embedding_src = o texto que gerou o vetor (detecta
            # staleness sem recomputar à toa). Ambos NULL = nó sem vetor → busca cai pro lexical
            # pra ele; backfill_embeddings preenche o histórico aos poucos. Migração idempotente.
            if "embedding_json" not in node_cols:
                connection.execute("ALTER TABLE graph_nodes ADD COLUMN embedding_json TEXT")
            if "embedding_src" not in node_cols:
                connection.execute("ALTER TABLE graph_nodes ADD COLUMN embedding_src TEXT")
            # O nó do próprio Rafa (identidade) é protegido: cron nunca o destrói; só some
            # com approval_tok do Maestro. Reforçado a cada boot.
            connection.execute(
                "UPDATE graph_nodes SET protected = 1 WHERE type = 'person' AND key = ?", (SELF_USER_KEY,)
            )
            # mutations_log — trilha append-only de TODA mutação destrutiva (aplicada OU recusada).
            # Sem isto, uma fusão/remoção some sem deixar rastro (mesma cegueira do "soluço").
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS mutations_log (
                    id           TEXT PRIMARY KEY,
                    ts           TEXT NOT NULL,
                    source       TEXT NOT NULL,
                    op           TEXT NOT NULL,
                    ref          TEXT,
                    from_ref     TEXT,
                    into_ref     TEXT,
                    approval_tok TEXT,
                    status       TEXT NOT NULL,
                    detail_json  TEXT
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_mutations_ts ON mutations_log(ts)")
            # sandbox_jobs — FILA de execução para o worker-host (RSI Fase 0, invariantes #7/#8).
            # O Nexus só ENFILEIRA aqui; quem executa é o worker-host (fora do container).
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS sandbox_jobs (
                    id           TEXT PRIMARY KEY,
                    ts           TEXT NOT NULL,
                    source       TEXT NOT NULL,
                    op           TEXT NOT NULL,
                    language     TEXT NOT NULL DEFAULT 'python',
                    payload_json TEXT NOT NULL,
                    status       TEXT NOT NULL DEFAULT 'pending',
                    claimed_at   TEXT,
                    finished_at  TEXT,
                    result_json  TEXT
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_sandbox_status ON sandbox_jobs(status, ts)")
            # self_observations — o que o Nexus aprende SOBRE SI no sleep-time (RSI Fase A).
            # Sempre nasce low-confidence e `corroborated=0`: NÃO realimenta evolução até ser
            # confirmada por telemetria real (evita o Nexus acreditar nas próprias alucinações).
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS self_observations (
                    id           TEXT PRIMARY KEY,
                    ts           TEXT NOT NULL,
                    kind         TEXT NOT NULL,
                    observation  TEXT NOT NULL,
                    confidence   REAL NOT NULL DEFAULT 0.3,
                    corroborated INTEGER NOT NULL DEFAULT 0,
                    source_count INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_self_obs_ts ON self_observations(ts)")
            connection.execute("CREATE INDEX IF NOT EXISTS idx_self_obs_kind ON self_observations(kind)")
            # skills — biblioteca de habilidades (RSI Fase B). O CÓDIGO fica guardado, mas
            # NUNCA executa dentro do container: síntese/execução só pelo worker-host (sandbox).
            # status: candidate → quarantine → active | rejected. success_count exige
            # confirmação independente (record_skill_run), nunca auto-avaliação.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS skills (
                    id              TEXT PRIMARY KEY,
                    ts              TEXT NOT NULL,
                    name            TEXT NOT NULL,
                    description     TEXT NOT NULL DEFAULT '',
                    code            TEXT NOT NULL DEFAULT '',
                    tags            TEXT NOT NULL DEFAULT '',
                    embedding       TEXT,
                    status          TEXT NOT NULL DEFAULT 'candidate',
                    quarantine_runs INTEGER NOT NULL DEFAULT 0,
                    success_count   INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_skills_status ON skills(status)")
            # self_edit_proposals — propostas de auto-edição (RSI Fase C). O Nexus só PROPÕE;
            # a aplicação real (git/escrita/restart) é do worker-host, após Maestro (inv. #6/#7).
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS self_edit_proposals (
                    id           TEXT PRIMARY KEY,
                    ts           TEXT NOT NULL,
                    target_path  TEXT NOT NULL,
                    reason       TEXT NOT NULL DEFAULT '',
                    content      TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    status       TEXT NOT NULL DEFAULT 'pending'
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_self_edit_status ON self_edit_proposals(status)")
            # variants — archive darwinista (DGM stepping stones). Só metadados; git no host.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS variants (
                    id        TEXT PRIMARY KEY,
                    ts        TEXT NOT NULL,
                    kind      TEXT NOT NULL,
                    summary   TEXT NOT NULL DEFAULT '',
                    fitness   REAL NOT NULL DEFAULT 0.0,
                    parent_id TEXT,
                    ref       TEXT NOT NULL DEFAULT ''
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_variants_kind ON variants(kind)")
            # merge_proposals — fusões que a consolidação PROPÕE e o Rafa decide por botão no
            # Telegram (Onda 1). Sem overseer, fundir era dry-run eterno; agora vira pergunta.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS merge_proposals (
                    id          TEXT PRIMARY KEY,
                    ts          TEXT NOT NULL,
                    from_ref    TEXT NOT NULL,
                    into_ref    TEXT NOT NULL,
                    source      TEXT NOT NULL DEFAULT 'consolidation',
                    status      TEXT NOT NULL DEFAULT 'pending',
                    resolved_at TEXT,
                    detail_json TEXT
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_merge_props_status ON merge_proposals(status)")

            # proactive_sent — o que o Nexus JÁ FALOU proativo (pulso/coach/insight). É a memória
            # que impede ele de repetir a mesma observação dia após dia (raiz do "fica repetindo
            # coisas"). Guarda o texto + embedding p/ dedup semântica antes de mandar de novo.
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS proactive_sent (
                    id             TEXT PRIMARY KEY,
                    ts             TEXT NOT NULL,
                    kind           TEXT NOT NULL,
                    text           TEXT NOT NULL,
                    embedding_json TEXT,
                    batch          TEXT,
                    feedback       TEXT
                )
                """
            )
            connection.execute("CREATE INDEX IF NOT EXISTS idx_proactive_sent_ts ON proactive_sent(ts)")
            # Migração p/ DBs criados antes das colunas de feedback (Onda 3). Idempotente.
            for _col in ("batch", "feedback"):
                try:
                    connection.execute(f"ALTER TABLE proactive_sent ADD COLUMN {_col} TEXT")
                except Exception:
                    pass
            connection.execute("CREATE INDEX IF NOT EXISTS idx_proactive_sent_batch ON proactive_sent(batch)")

    def record_pipeline_result(self, message: InboundMessage, result: PipelineResult) -> None:
        now = datetime.now(timezone.utc).isoformat()
        memory_id = f"memory:{message.channel.value}:{message.message_id}"
        memory_type = self._memory_type(result)
        label = self._label_for_result(message, result)
        summary = self._summary_for_result(message, result)
        metadata = self._metadata_for_result(result)

        with self._db() as connection:
            connection.execute(
                """
                INSERT INTO memories (
                    id, type, label, summary, text, source, user_id, message_id, created_at, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    type=excluded.type,
                    label=excluded.label,
                    summary=excluded.summary,
                    text=excluded.text,
                    metadata_json=excluded.metadata_json
                """,
                (
                    memory_id,
                    memory_type,
                    label,
                    summary,
                    message.text,
                    message.channel.value,
                    message.user_id,
                    message.message_id,
                    message.received_at.isoformat(),
                    json.dumps(metadata, ensure_ascii=True, default=str),
                ),
            )
            self._upsert_node(
                connection,
                GraphNode(memory_type, memory_id, label, {"summary": summary, "source": message.channel.value}),
                now,
            )

            for node in result.graph.nodes.values():
                self._upsert_node(connection, node, now)
            for edge in result.graph.edges:
                self._upsert_edge(connection, edge, now)

            target_node = self._target_node_for_result(result)
            if target_node is not None:
                self._upsert_edge(
                    connection,
                    GraphEdge(memory_type, memory_id, "captured_as", target_node[0], target_node[1]),
                    now,
                    strength=0.95,
                )
                for edge in result.graph.edges:
                    if edge.source_type == target_node[0] and edge.source_key == target_node[1]:
                        self._upsert_edge(
                            connection,
                            GraphEdge(memory_type, memory_id, edge.relation, edge.target_type, edge.target_key),
                            now,
                            strength=0.72,
                        )

            # Tags ficam como METADADO da memória (em metadata_json), não como nós.
            # Antes, cada tag virava um nó "#tag" + aresta "tagged", o que inundava o
            # grafo de ruído (chegou a 65% das conexões). O grafo deve mostrar assuntos
            # reais e suas relações, não nuvens de hashtag.

    def hydrate_graph(self, graph: Any, limit: int = 400) -> None:
        """Carrega nos persistidos de volta no grafo em memoria.

        Sem isso, ao reiniciar o processo o cerebro perde a visao do que ja
        foi conectado — e o Nexus pareceria "esquecer" o conhecimento antigo.
        """
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT type, key, label, properties_json
                FROM graph_nodes
                WHERE type NOT IN ('message') AND archived = 0
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        for row in rows:
            try:
                properties = json.loads(row["properties_json"] or "{}")
            except json.JSONDecodeError:
                properties = {}
            graph.add_node(row["type"], row["key"], row["label"], **properties)

    def editable_items(self, limit: int = 60, now: datetime | None = None) -> list[dict[str, Any]]:
        """Itens que o cerebro pode editar (tarefas/eventos/ideias), com keys reais.

        Alimenta o contexto do cerebro para que ele possa corrigir, concluir, apagar e mesclar em
        vez de duplicar. Cada item leva `quando` (idade desde o último toque) — o cérebro pesa a
        recência (tarefa velha pode já estar feita) e não trata um label com data relativa
        congelada ('amanhã') como se fosse de hoje. `promise` marca a palavra dada acompanhada.
        """
        ref_now = now or datetime.now(timezone.utc)
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT type, key, label, properties_json, updated_at, created_at
                FROM graph_nodes
                WHERE type IN ('task', 'event', 'idea') AND archived = 0
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        items: list[dict[str, Any]] = []
        for row in rows:
            if str(row["key"]).startswith("memory:"):
                continue  # nó-espelho de memória; o item canônico aparece separado
            try:
                props = json.loads(row["properties_json"] or "{}")
            except json.JSONDecodeError:
                props = {}
            when = props.get("due_date") or props.get("starts_at") or ""
            if props.get("due_time"):
                when = f"{when} {props['due_time']}".strip()
            item = {
                "key": f"{row['type']}:{row['key']}",
                "type": row["type"],
                "label": row["label"],
                "when": when,
                "status": props.get("status", "open"),
                "quando": _humanize_age(row["updated_at"], ref_now),
                "criada_em": (row["created_at"] or "")[:10],
            }
            if props.get("promise"):
                item["promise"] = True
            items.append(item)
        return items

    def load_events(self, limit: int = 500) -> list[CalendarEvent]:
        """Eventos persistidos como CalendarEvent, para detecção de conflito a partir
        do SQLite (fonte única) — sobrevive a restart e independe do processo."""
        events: list[CalendarEvent] = []
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT key, label, properties_json FROM graph_nodes
                WHERE type = 'event' AND key NOT LIKE 'memory:%' AND archived = 0
                ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        for row in rows:
            try:
                props = json.loads(row["properties_json"] or "{}")
            except json.JSONDecodeError:
                props = {}
            starts_raw = props.get("starts_at")
            if not starts_raw:
                continue
            try:
                starts_at = datetime.fromisoformat(starts_raw)
            except ValueError:
                continue
            ends_raw = props.get("ends_at")
            if ends_raw:
                try:
                    ends_at = datetime.fromisoformat(ends_raw)
                except ValueError:
                    ends_at = starts_at + timedelta(minutes=int(props.get("duration_min", 60) or 60))
            else:
                ends_at = starts_at + timedelta(minutes=int(props.get("duration_min", 60) or 60))
            events.append(CalendarEvent(title=row["label"], starts_at=starts_at, ends_at=ends_at, id=row["key"]))
        return events

    def behavioral_digest(self) -> dict[str, Any]:
        """Resumo temporal para o coach detectar padrões: tarefas abertas, atividade
        recente (eventos/tarefas) e memórias recentes (onde moram promessas como
        'vou mandar mensagem pro X')."""
        with self._db() as connection:
            node_rows = connection.execute(
                """
                SELECT type, key, label, properties_json, created_at FROM graph_nodes
                WHERE type IN ('task', 'event') AND key NOT LIKE 'memory:%' AND archived = 0
                ORDER BY created_at DESC LIMIT 80
                """
            ).fetchall()
            mem_rows = connection.execute(
                "SELECT label, summary, created_at FROM memories ORDER BY created_at DESC LIMIT 30"
            ).fetchall()
        open_tasks, activity = [], []
        for r in node_rows:
            try:
                props = json.loads(r["properties_json"] or "{}")
            except json.JSONDecodeError:
                props = {}
            when = props.get("due_date") or props.get("starts_at") or ""
            if props.get("due_time"):
                when = f"{when} {props['due_time']}".strip()
            entry = {"type": r["type"], "label": r["label"], "when": when, "status": props.get("status", "open")}
            activity.append(entry)
            if r["type"] == "task" and props.get("status") != "done":
                open_tasks.append(entry)
        memories = [{"label": r["label"], "summary": r["summary"], "at": (r["created_at"] or "")[:10]} for r in mem_rows]
        return {
            "open_tasks": open_tasks,
            "activity": activity,
            "recent_memories": memories,
            "resumo_semana": self.activity_counts(days=7),
        }

    def activity_counts(self, days: int = 7, limit: int = 12) -> list[dict]:
        """Contagem de atividades recorrentes na janela (eventos/tarefas), agrupadas por slug do rótulo.

        Base DETERMINÍSTICA pros insights de rotina ('treinou 3x essa semana'): entrega os números
        crus por rótulo; o cérebro agrupa sinônimos (academia/treino/malhar) e interpreta. Best-effort."""
        from .identity import slugify
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(days, 1))).isoformat()
        try:
            with self._db() as connection:
                rows = connection.execute(
                    """
                    SELECT label, type, created_at FROM graph_nodes
                    WHERE type IN ('event','task') AND key NOT LIKE 'memory:%' AND archived = 0
                      AND created_at >= ?
                    ORDER BY created_at DESC
                    """,
                    (cutoff,),
                ).fetchall()
        except Exception:
            return []
        buckets: dict[str, dict] = {}
        for r in rows:
            slug = slugify(r["label"] or "")
            if not slug:
                continue
            bucket = buckets.get(slug)
            if bucket is None:
                buckets[slug] = {"atividade": r["label"], "vezes": 1, "ultima": (r["created_at"] or "")[:10]}
            else:
                bucket["vezes"] += 1
        ranked = sorted(buckets.values(), key=lambda item: item["vezes"], reverse=True)
        return ranked[:limit]

    def consolidation_snapshot(self, limit: int = 150) -> list[dict[str, Any]]:
        """Fotografa os nós reais com o GRAU (nº de conexões) — nós soltos têm grau 0.

        Alimenta o consolidador: o cérebro vê o que está isolado e religa.
        """
        with self._db() as connection:
            node_rows = connection.execute(
                """
                SELECT type, key, label FROM graph_nodes
                WHERE type NOT IN ('message') AND archived = 0
                ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
            # Só arestas entre nós VIVOS contam grau — senão um nó que perdeu o vizinho
            # (arquivado) pareceria conectado e nunca seria religado pelo cron.
            edge_rows = connection.execute(
                """
                SELECT source_id, target_id FROM graph_edges
                WHERE source_id IN (SELECT id FROM graph_nodes WHERE archived = 0)
                  AND target_id IN (SELECT id FROM graph_nodes WHERE archived = 0)
                """
            ).fetchall()
        degree: dict[str, int] = {}
        for e in edge_rows:
            degree[e["source_id"]] = degree.get(e["source_id"], 0) + 1
            degree[e["target_id"]] = degree.get(e["target_id"], 0) + 1
        items: list[dict[str, Any]] = []
        for row in node_rows:
            if str(row["key"]).startswith("memory:"):
                continue
            ref = f"{row['type']}:{row['key']}"
            items.append({"ref": ref, "type": row["type"], "label": row["label"], "degree": degree.get(ref, 0)})
        return items

    def connect_existing(self, links: list[tuple[str, str, str]], strength: float = 0.7) -> int:
        """Insere arestas SOMENTE entre nós que já existem (consolidação não cria nós).

        links: lista de (source_ref, relation, target_ref) no formato 'tipo:chave'.
        """
        created = 0
        with self._db() as connection:
            existing = {r["id"] for r in connection.execute("SELECT id FROM graph_nodes WHERE archived = 0")}
            now = datetime.now(timezone.utc).isoformat()
            for source, relation, target in links:
                source, target, relation = source.strip(), target.strip(), (relation or "relates_to").strip()
                if source not in existing or target not in existing or source == target:
                    continue
                edge_id = f"{source}->{relation}->{target}"
                cur = connection.execute(
                    """
                    INSERT INTO graph_edges (id, source_id, target_id, relation, strength, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, target_id, relation) DO NOTHING
                    """,
                    (edge_id, source, target, relation, strength, now),
                )
                created += cur.rowcount
        return created

    # --- Onda 1: propostas de merge com aprovação do Rafa por botão -----------

    def add_merge_proposal(self, *, from_ref: str, into_ref: str, source: str = "consolidation") -> str | None:
        """Registra uma proposta de fusão pendente. Retorna o id, ou None se o par já foi
        proposto antes (pendente ou já decidido) — decisão do Rafa não é re-perguntada."""
        from_ref, into_ref = (from_ref or "").strip(), (into_ref or "").strip()
        if not from_ref or not into_ref or from_ref == into_ref:
            return None
        proposal_id = f"mprop-{uuid4().hex[:16]}"
        with self._db() as connection:
            existing = connection.execute(
                "SELECT id FROM merge_proposals WHERE from_ref = ? AND into_ref = ? "
                "AND status IN ('pending', 'approved', 'rejected')",
                (from_ref, into_ref),
            ).fetchone()
            if existing is not None:
                return None
            connection.execute(
                "INSERT INTO merge_proposals (id, ts, from_ref, into_ref, source, status) "
                "VALUES (?, ?, ?, ?, ?, 'pending')",
                (proposal_id, datetime.now(timezone.utc).isoformat(), from_ref, into_ref, source),
            )
        return proposal_id

    def get_merge_proposal(self, proposal_id: str) -> dict | None:
        with self._db() as connection:
            row = connection.execute(
                "SELECT * FROM merge_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
        return dict(row) if row else None

    def set_merge_proposal_status(self, proposal_id: str, status: str, detail: dict | None = None) -> None:
        with self._db() as connection:
            connection.execute(
                "UPDATE merge_proposals SET status = ?, resolved_at = ?, detail_json = ? WHERE id = ?",
                (status, datetime.now(timezone.utc).isoformat(),
                 json.dumps(detail, ensure_ascii=False, default=str) if detail else None, proposal_id),
            )

    def pending_merge_proposals(self, limit: int = 20) -> list[dict]:
        with self._db() as connection:
            rows = connection.execute(
                "SELECT * FROM merge_proposals WHERE status = 'pending' ORDER BY ts LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    def neighbor_hints(
        self, refs: list[str], *, top_k: int = 4, min_score: float = 0.35, pool: int = 400
    ) -> dict[str, list[str]]:
        """Vizinhos PROVÁVEIS de cada ref por cosseno dos embeddings já persistidos — o
        pré-pass determinístico da consolidação (o cérebro recebe candidatos em vez de
        adivinhar ligações no escuro). Sem vetores => {} (fluxo segue como antes). Nunca levanta."""
        from .rsi.embeddings import cosine, from_json
        want = [r for r in refs if r]
        if not want:
            return {}
        try:
            with self._db() as connection:
                rows = connection.execute(
                    """
                    SELECT id, embedding_json FROM graph_nodes
                    WHERE archived = 0 AND type NOT IN ('message') AND key NOT LIKE 'memory:%'
                      AND embedding_json IS NOT NULL
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (int(pool),),
                ).fetchall()
        except Exception:
            return {}
        vectors: dict[str, list[float]] = {}
        for row in rows:
            vec = from_json(row["embedding_json"])
            if vec:
                vectors[row["id"]] = vec
        hints: dict[str, list[str]] = {}
        for ref in want:
            base = vectors.get(ref)
            if base is None:
                continue
            scored: list[tuple[float, str]] = []
            for other, vec in vectors.items():
                if other == ref:
                    continue
                try:
                    score = cosine(base, vec)
                except Exception:
                    continue
                if score >= min_score:
                    scored.append((score, other))
            scored.sort(reverse=True)
            if scored:
                hints[ref] = [other for _, other in scored[:top_k]]
        return hints

    # --- Onda 1: faxina de tarefas paradas (pergunta com botões) --------------

    def stale_open_tasks(self, *, days: int = 14, limit: int = 5) -> list[dict]:
        """Tarefas ABERTAS sem toque há mais de `days` dias — candidatas à pergunta
        'ainda vale?'. rowid vai junto p/ caber no callback_data do Telegram (64 bytes)."""
        cutoff = (datetime.now(timezone.utc) - timedelta(days=max(days, 1))).isoformat()
        try:
            with self._db() as connection:
                rows = connection.execute(
                    """
                    SELECT rowid AS rid, type, key, label, properties_json, updated_at
                    FROM graph_nodes
                    WHERE type = 'task' AND archived = 0 AND key NOT LIKE 'memory:%'
                      AND updated_at < ?
                    ORDER BY updated_at ASC LIMIT ?
                    """,
                    (cutoff, int(limit) * 3),
                ).fetchall()
        except Exception:
            return []
        items: list[dict] = []
        for row in rows:
            try:
                props = json.loads(row["properties_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
            except (TypeError, ValueError):
                props = {}
            if props.get("status") == "done":
                continue
            items.append({
                "rowid": row["rid"],
                "ref": f"{row['type']}:{row['key']}",
                "type": row["type"],
                "key": row["key"],
                "label": row["label"],
                "since": (row["updated_at"] or "")[:10],
            })
            if len(items) >= limit:
                break
        return items

    def node_by_rowid(self, rowid: int) -> dict | None:
        with self._db() as connection:
            row = connection.execute(
                "SELECT rowid AS rid, id, type, key, label, archived FROM graph_nodes WHERE rowid = ?",
                (int(rowid),),
            ).fetchone()
        return dict(row) if row else None

    def touch_node(self, ref: str) -> bool:
        """Renova updated_at do nó ('⏳ mantém' na faxina: sai da mira por mais um ciclo)."""
        with self._db() as connection:
            cursor = connection.execute(
                "UPDATE graph_nodes SET updated_at = ? WHERE id = ?",
                (datetime.now(timezone.utc).isoformat(), (ref or "").strip()),
            )
        return cursor.rowcount > 0

    # --- Follow-through de promessas (task com props.promise=true) ------------

    def open_promises(
        self, *, min_age_hours: int = 36, nudge_cooldown_hours: int = 72,
        max_nudges: int = 3, limit: int = 3, now: datetime | None = None,
    ) -> list[dict]:
        """Promessas ABERTAS do Rafa candidatas a um follow-up gentil: task com props.promise=true,
        feita há ≥`min_age_hours` (não cobra no mesmo dia), NÃO cobrada nas últimas
        `nudge_cooldown_hours`, e ainda não cobrada `max_nudges` vezes (para de encher). NUNCA levanta."""
        ref_now = now or datetime.now(timezone.utc)
        made_before = (ref_now - timedelta(hours=max(min_age_hours, 0))).isoformat()
        nudge_before = (ref_now - timedelta(hours=max(nudge_cooldown_hours, 0))).isoformat()
        try:
            with self._db() as connection:
                rows = connection.execute(
                    "SELECT rowid AS rid, type, key, label, properties_json, created_at "
                    "FROM graph_nodes WHERE type='task' AND archived=0 AND key NOT LIKE 'memory:%' "
                    "AND created_at <= ? ORDER BY created_at DESC LIMIT ?",
                    (made_before, int(limit) * 10),
                ).fetchall()
        except Exception:
            return []
        out: list[dict] = []
        for row in rows:
            try:
                props = json.loads(row["properties_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
            except (TypeError, ValueError):
                props = {}
            if not props.get("promise") or props.get("status") == "done":
                continue
            if int(props.get("promise_nudges", 0) or 0) >= max_nudges:
                continue
            last = props.get("promise_nudged_at") or ""
            if last and last > nudge_before:  # cobrado recentemente => respeita cooldown
                continue
            out.append({
                "rowid": row["rid"], "ref": f"{row['type']}:{row['key']}",
                "type": row["type"], "key": row["key"], "label": row["label"],
                "since": (row["created_at"] or "")[:10], "nudges": int(props.get("promise_nudges", 0) or 0),
            })
            if len(out) >= limit:
                break
        return out

    def mark_promise_nudged(self, ref: str, *, now: datetime | None = None) -> bool:
        """Registra que o Nexus cobrou a promessa (bump contador + timestamp), p/ cooldown e teto.
        NUNCA levanta."""
        ref = (ref or "").strip()
        if not ref:
            return False
        ts = (now or datetime.now(timezone.utc)).isoformat()
        try:
            with self._db() as connection:
                row = connection.execute(
                    "SELECT properties_json FROM graph_nodes WHERE id = ?", (ref,)
                ).fetchone()
                if row is None:
                    return False
                try:
                    props = json.loads(row["properties_json"] or "{}")
                    if not isinstance(props, dict):
                        props = {}
                except (TypeError, ValueError):
                    props = {}
                props["promise_nudged_at"] = ts
                props["promise_nudges"] = int(props.get("promise_nudges", 0) or 0) + 1
                connection.execute(
                    "UPDATE graph_nodes SET properties_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(props, ensure_ascii=True, default=str), ts, ref),
                )
        except Exception:
            return False
        return True

    def search_relevant_nodes(
        self, query: str, *, limit: int = 8, pool: int = 500, now: datetime | None = None
    ) -> list[dict]:
        """Memórias mais RELEVANTES à mensagem (não as mais recentes), COM conteúdo.

        É o coração da "Memória Relevante": em vez de despejar as keys recentes, busca por
        sobreposição de palavras entre a mensagem e o (rótulo + resumo + tags) de cada nó,
        e devolve os melhores com o conteúdo — pro cérebro ligar os pontos do ASSUNTO.

        SEMÂNTICO quando há embedder (Ollama): embeda a query 1x e compara por cosseno com os
        vetores PERSISTIDOS dos nós (Fase 5). Cai pro LEXICAL (sobreposição de palavras) quando
        não há embedder, a query não embeda, ou o nó ainda não tem vetor (durante o backfill).
        Degradação graciosa em todas as pontas — nunca levanta.
        """
        from .rsi.embeddings import cosine, from_json, lexical_overlap
        if not (query or "").strip():
            return []
        ref_now = now or datetime.now(timezone.utc)
        # Embeda a query UMA vez (não 500 nós/msg — esse era o gargalo que mantinha a Fase 5
        # bloqueada). Se falhar/indisponível, q_vec=None e tudo cai pro lexical.
        q_vec = None
        embedder = self._get_embedder()
        if embedder is not None:
            try:
                q_vec = embedder.embed(query)
            except Exception:
                q_vec = None
        # Fase 5 (OPCIONAL, gated NEXUS_SQLITE_VEC_ENABLED): restringe o pool aos vizinhos por KNN
        # vetorial (sqlite-vec) em vez de varrer os `pool` mais recentes. None (flag off, extensão
        # ausente ou erro) => segue exatamente no scan atual (fallback total, comportamento idêntico).
        vec_ids: list[str] | None = None
        if q_vec is not None:
            try:
                from .rsi.config import sqlite_vec_enabled
                if sqlite_vec_enabled():
                    from .vec_search import knn_relevant_node_ids
                    vec_ids = knn_relevant_node_ids(self.db_path, q_vec, k=max(limit * 4, 24))
            except Exception:
                vec_ids = None
        try:
            with self._db() as connection:
                if vec_ids:
                    placeholders = ",".join("?" * len(vec_ids))
                    rows = connection.execute(
                        f"SELECT type, key, label, properties_json, embedding_json, updated_at, "
                        f"created_at FROM graph_nodes WHERE id IN ({placeholders}) AND archived = 0",
                        tuple(vec_ids),
                    ).fetchall()
                else:
                    rows = connection.execute(
                        """
                        SELECT type, key, label, properties_json, embedding_json,
                               updated_at, created_at FROM graph_nodes
                        WHERE type NOT IN ('message') AND archived = 0
                        ORDER BY updated_at DESC LIMIT ?
                        """,
                        (pool,),
                    ).fetchall()
        except Exception:
            return []
        scored: list[tuple[float, str, dict]] = []
        for row in rows:
            if str(row["key"]).startswith("memory:"):
                continue
            try:
                props = json.loads(row["properties_json"] or "{}")
                if not isinstance(props, dict):  # 'null'/'[]' são JSON válido mas não-dict
                    props = {}
            except (TypeError, ValueError):
                props = {}
            summary = str(props.get("summary", "") or "")
            n_vec = from_json(row["embedding_json"]) if q_vec is not None else None
            if q_vec is not None and n_vec is not None:
                score = cosine(q_vec, n_vec)  # semântico
            else:
                score = lexical_overlap(query, _node_embed_text(row["label"], props))  # fallback
            if score > 0.0:
                updated_at = row["updated_at"] or ""
                # `quando`/`idade_dias` dão ao cérebro a TEMPORALIDADE da nota (Onda 2): saber
                # se é de hoje ou de um mês atrás pra não recitar memória velha como se fosse atual.
                quando = _humanize_age(updated_at, ref_now)
                scored.append((round(score, 3), updated_at, {
                    "key": f"{row['type']}:{row['key']}", "type": row["type"],
                    "label": row["label"], "summary": summary[:300], "score": round(score, 3),
                    "quando": quando, "atualizado_em": (updated_at or "")[:10],
                }))
        # Ordena por relevância; recência (updated_at ISO, ordena cronologicamente) só DESEMPATA
        # — mantém o ranking semântico intacto, mas entre iguais a nota mais nova ganha.
        scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
        return [item for _, _, item in scored[:limit]]

    def backfill_embeddings(self, *, limit: int = 12) -> int:
        """Preenche o vetor de nós ainda SEM embedding (coluna nova, falha de rede anterior, ou
        texto mudado). Idempotente e amortizado: processa um LOTE pequeno por chamada (tick
        proativo / sleep-time), nunca o grafo inteiro — embeddar 500 nós de um golpe era o que
        inviabilizava a Fase 5. Retorna quantos embeddou. NUNCA levanta: se o Ollama cair no
        meio, para o lote e retoma o resto no próximo ciclo."""
        embedder = self._get_embedder()
        if embedder is None:
            return 0
        try:
            with self._db() as connection:
                rows = connection.execute(
                    """
                    SELECT id, label, properties_json FROM graph_nodes
                    WHERE embedding_json IS NULL AND type NOT IN ('message') AND archived = 0
                      AND key NOT LIKE 'memory:%'
                    ORDER BY updated_at DESC LIMIT ?
                    """,
                    (int(limit),),
                ).fetchall()
        except Exception:
            return 0
        from .rsi.embeddings import to_json
        done = 0
        for row in rows:
            try:
                props = json.loads(row["properties_json"] or "{}")
                if not isinstance(props, dict):
                    props = {}
            except (TypeError, ValueError):
                props = {}
            src = _node_embed_text(row["label"], props)
            if not src:
                continue
            try:
                vec = to_json(embedder.embed(src))
            except Exception:
                vec = None
            if vec is None:
                break  # Ollama indisponível agora: para e retoma o lote no próximo ciclo
            try:
                with self._db() as connection:
                    connection.execute(
                        "UPDATE graph_nodes SET embedding_json = ?, embedding_src = ? WHERE id = ?",
                        (vec, src, row["id"]),
                    )
                done += 1
            except Exception:
                pass
        return done

    def node_refs(self, limit: int = 200) -> list[str]:
        """Refs 'tipo:chave' dos nós reais (fonte única para o contexto do cérebro)."""
        with self._db() as connection:
            rows = connection.execute(
                """
                SELECT type, key FROM graph_nodes
                WHERE type NOT IN ('message') AND archived = 0
                ORDER BY updated_at DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [f"{r['type']}:{r['key']}" for r in rows if not str(r["key"]).startswith("memory:")]

    def get_self_profile(self) -> dict[str, str]:
        """Ficha do Rafa (pre-form). Guardada numa setting própria, NÃO nas properties do nó —
        assim o _upsert_node do person:rafael nunca a sobrescreve. O nó person:rafael segue como
        o HUB de relações (edges pra esposa/trabalho/lugar via graph_links); a ficha é desacoplada."""
        from .profile import normalize_profile
        raw = self.get_setting(SELF_PROFILE_SETTING, "")
        if not raw:
            return {}
        try:
            return normalize_profile(json.loads(raw))
        except (TypeError, ValueError):
            return {}

    def update_self_profile(self, fields: dict[str, str]) -> dict[str, str]:
        """Mescla campos na ficha (ADITIVO e idempotente) e garante o nó central person:rafael.

        É como o Nexus vai 'conhecendo' o Rafa — todo o resto do grafo orbita esse nó central."""
        from .profile import normalize_profile
        clean = normalize_profile(fields)
        if not clean:
            return self.get_self_profile()
        merged = self.get_self_profile()
        merged.update(clean)
        self.set_setting(SELF_PROFILE_SETTING, json.dumps(merged, ensure_ascii=False))
        self._ensure_self_node()
        return merged

    def _ensure_self_node(self) -> None:
        """Garante o nó central person:rafael (hub de relações) sem tocar em properties já gravadas."""
        now = datetime.now(timezone.utc).isoformat()
        try:
            with self._db() as connection:
                connection.execute(
                    "INSERT OR IGNORE INTO graph_nodes (id, type, key, label, color, shape, "
                    "created_at, updated_at, properties_json, protected, archived) "
                    "VALUES (?,?,?,?,?,?,?,?,?,1,0)",
                    (f"person:{SELF_USER_KEY}", "person", SELF_USER_KEY, "Rafael",
                     SELF_USER_COLOR, "star", now, now, json.dumps({"is_self": True})),
                )
                connection.commit()
        except Exception:
            pass

    @staticmethod
    def _snapshot_enabled() -> bool:
        return os.getenv("NEXUS_SNAPSHOT_ENABLED", "true").strip().lower() in {"1", "true", "yes", "on"}

    def _connect_tx(self) -> sqlite3.Connection:
        """Conexão em autocommit (isolation_level=None) para controlarmos BEGIN
        IMMEDIATE / COMMIT / ROLLBACK na mão — toda mutação destrutiva é uma única
        transação atômica que pega o write-lock cedo (evita TOCTOU)."""
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        connection.isolation_level = None
        return connection

    def _migrate_edges(
        self, connection: sqlite3.Connection, from_id: str, into_id: str, now: str
    ) -> tuple[int, int, int]:
        """Move TODAS as arestas de `from_id` para `into_id` SEM descartar em silêncio
        (invariante #3). Colisão com aresta já existente => funde mantendo a maior força
        e contabiliza. Self-loop resultante (into->into) => descarta, mas contado.
        Retorna (migradas, fundidas, self_loops_descartadas)."""
        migrated = merged = selfloop = 0
        rows = connection.execute(
            "SELECT id, source_id, target_id, relation, strength FROM graph_edges "
            "WHERE source_id = ? OR target_id = ?",
            (from_id, from_id),
        ).fetchall()
        for edge in rows:
            new_src = into_id if edge["source_id"] == from_id else edge["source_id"]
            new_tgt = into_id if edge["target_id"] == from_id else edge["target_id"]
            connection.execute("DELETE FROM graph_edges WHERE id = ?", (edge["id"],))
            if new_src == new_tgt:
                selfloop += 1
                continue
            existing = connection.execute(
                "SELECT id, strength FROM graph_edges WHERE source_id = ? AND target_id = ? AND relation = ?",
                (new_src, new_tgt, edge["relation"]),
            ).fetchone()
            if existing is not None:
                connection.execute(
                    "UPDATE graph_edges SET strength = ? WHERE id = ?",
                    (max(existing["strength"], edge["strength"]), existing["id"]),
                )
                merged += 1
            else:
                connection.execute(
                    "INSERT INTO graph_edges (id, source_id, target_id, relation, strength, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (f"{new_src}->{edge['relation']}->{new_tgt}", new_src, new_tgt, edge["relation"],
                     edge["strength"], now),
                )
                migrated += 1
        return migrated, merged, selfloop

    def apply_mutations(
        self,
        completed: list[tuple[str, str]] | None = None,
        deleted: list[tuple[str, str]] | None = None,
        merges: list[tuple[str, str, str, str]] | None = None,
        *,
        source: str = "reactive",
        soft_delete: bool = False,
        approval_tok: str | None = None,
        max_mass: int = 3,
        snapshot: bool | None = None,
    ) -> dict:
        """Persiste edições do cérebro no SQLite de forma ATÔMICA e reversível.

        Choke point único (invariante #2): concluir (não-destrutivo), apagar e mesclar.
        Salvaguardas:
        - Transação única BEGIN IMMEDIATE…COMMIT/ROLLBACK (invariante #3).
        - `approval_tok` é validado por HMAC (NEXUS_MAESTRO_APPROVAL_SECRET), fail-closed:
          truthiness do token JAMAIS autoriza — só um token que case com o segredo (#12).
        - `protected` (ex.: nó do Rafa) nunca é destruído/arquivado sem token VÁLIDO (#12).
        - Mais de `max_mass` operações destrutivas HARD num lote sem token válido => recusadas em bloco.
        - `soft_delete=True` (usado pelo cron) ARQUIVA em vez de apagar — reversível (#12).
        - Migração de aresta explícita, nunca `UPDATE OR IGNORE` cego (#3).
        - `mutations_log` grava cada operação (aplicada ou recusada) + telemetria `memory.mutation`.

        Retorna um diff estruturado. NUNCA propaga exceção (não derruba o hot-path).
        """
        completed = completed or []
        deleted = deleted or []
        merges = merges or []
        # Autorização do Maestro: HMAC fail-closed. A presença de uma string em
        # `approval_tok` NÃO basta — só um token que case com o segredo libera os
        # gates de proteção/massa abaixo (invariante "mutação crítica → Maestro").
        approved = _approved(approval_tok)
        diff: dict[str, Any] = {
            "source": source,
            "soft_delete": bool(soft_delete),
            "applied": {"completed": [], "deleted": [], "archived": [], "merged": []},
            "refused": [],
            "edges": {"migrated": 0, "merged": 0, "selfloop_dropped": 0},
        }
        log_rows: list[tuple] = []

        # Snapshot ANTES de destruição HARD irreversível (invariantes #4, #5; CB-6).
        # Soft-delete (cron) é reversível via `archived`, então dispensa snapshot.
        # Sem snapshot por disco apertado => NÃO destrói (fail-safe), mas `completed` segue.
        block_destructive = False
        want_hard = (not soft_delete) and bool(deleted or merges)
        snap_on = self._snapshot_enabled() if snapshot is None else snapshot
        if want_hard and snap_on:
            from .rsi.snapshots import snapshot_db
            snap = snapshot_db(self.db_path, label=f"pre-{source}")
            diff["snapshot"] = {"ok": snap["ok"], "reason": snap.get("reason"), "path": snap.get("path")}
            if not snap["ok"]:
                block_destructive = True

        connection = None
        try:
            connection = self._connect_tx()  # dentro do try: falha de conexão não propaga
            connection.execute("BEGIN IMMEDIATE")
            now = datetime.now(timezone.utc).isoformat()

            def is_protected(node_id: str) -> bool:  # TOCTOU re-check dentro da tx
                row = connection.execute(
                    "SELECT protected FROM graph_nodes WHERE id = ?", (node_id,)
                ).fetchone()
                return bool(row and row["protected"])

            # 1) completed — NÃO destrutivo, sempre aplica (mesmo nós protegidos podem ser concluídos)
            for node_type, key in completed:
                node_id = _node_id(node_type, key)
                row = connection.execute(
                    "SELECT properties_json FROM graph_nodes WHERE id = ?", (node_id,)
                ).fetchone()
                if row is None:
                    continue
                try:
                    props = json.loads(row["properties_json"] or "{}")
                except json.JSONDecodeError:
                    props = {}
                props["status"] = "done"
                connection.execute(
                    "UPDATE graph_nodes SET properties_json = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(props, ensure_ascii=True, default=str), now, node_id),
                )
                diff["applied"]["completed"].append(node_id)
                log_rows.append((source, "completed", node_id, None, None, approval_tok, "applied", None))

            # 2) Gate de proteção (por item) — protegido sem token nunca é destruído/arquivado
            safe_del: list[str] = []
            for node_type, key in deleted:
                node_id = _node_id(node_type, key)
                if is_protected(node_id) and not approved:
                    diff["refused"].append({"op": "delete", "ref": node_id, "reason": "protected"})
                    log_rows.append((source, "delete", node_id, None, None, approval_tok, "refused_protected", None))
                else:
                    safe_del.append(node_id)
            safe_merges: list[tuple[str, str]] = []
            for f_type, f_key, i_type, i_key in merges:
                from_id = _node_id(f_type, f_key)
                into_id = _node_id(i_type, i_key)
                if from_id == into_id:
                    continue
                # Protege os DOIS lados: destruir o from-node protegido E absorver lixo
                # para DENTRO de um nó protegido (ex.: person:rafael) exigem token (#12, CB-3).
                if (is_protected(from_id) or is_protected(into_id)) and not approved:
                    diff["refused"].append({"op": "merge", "ref": from_id, "into": into_id, "reason": "protected"})
                    log_rows.append((source, "merge", from_id, from_id, into_id, approval_tok, "refused_protected", None))
                else:
                    safe_merges.append((from_id, into_id))

            # 3a) Sem snapshot (disco apertado, CB-6): recusa toda destruição HARD do lote.
            if block_destructive and (safe_del or safe_merges):
                for node_id in safe_del:
                    diff["refused"].append({"op": "delete", "ref": node_id, "reason": "no_snapshot"})
                    log_rows.append((source, "delete", node_id, None, None, approval_tok, "refused_no_snapshot", None))
                for from_id, into_id in safe_merges:
                    diff["refused"].append({"op": "merge", "ref": from_id, "into": into_id, "reason": "no_snapshot"})
                    log_rows.append((source, "merge", from_id, from_id, into_id, approval_tok, "refused_no_snapshot", None))
                safe_del, safe_merges = [], []

            # 3) Gate de massa — só conta destrutivas HARD (soft/archive é reversível, não conta)
            if not soft_delete:
                hard_count = len(safe_del) + len(safe_merges)
                if hard_count > max_mass and not approved:
                    for node_id in safe_del:
                        diff["refused"].append({"op": "delete", "ref": node_id, "reason": "mass_without_token"})
                        log_rows.append((source, "delete", node_id, None, None, approval_tok, "refused_mass", None))
                    for from_id, into_id in safe_merges:
                        diff["refused"].append({"op": "merge", "ref": from_id, "into": into_id, "reason": "mass_without_token"})
                        log_rows.append((source, "merge", from_id, from_id, into_id, approval_tok, "refused_mass", None))
                    safe_del, safe_merges = [], []

            # 4) Deletes (hard) ou Arquivamentos (soft)
            for node_id in safe_del:
                if connection.execute("SELECT 1 FROM graph_nodes WHERE id = ?", (node_id,)).fetchone() is None:
                    continue
                if soft_delete:
                    connection.execute(
                        "UPDATE graph_nodes SET archived = 1, updated_at = ? WHERE id = ?", (now, node_id)
                    )
                    diff["applied"]["archived"].append(node_id)
                    log_rows.append((source, "archived", node_id, None, None, approval_tok, "applied", None))
                else:
                    connection.execute("DELETE FROM graph_nodes WHERE id = ?", (node_id,))
                    connection.execute(
                        "DELETE FROM graph_edges WHERE source_id = ? OR target_id = ?", (node_id, node_id)
                    )
                    diff["applied"]["deleted"].append(node_id)
                    log_rows.append((source, "deleted", node_id, None, None, approval_tok, "applied", None))

            # 5) Merges — migra arestas (explícito) e então apaga/arquiva o nó de origem
            for from_id, into_id in safe_merges:
                if connection.execute("SELECT 1 FROM graph_nodes WHERE id = ?", (from_id,)).fetchone() is None:
                    continue
                # Destino tem de existir: sem isto, migraríamos arestas para um nó-fantasma
                # E destruiríamos o from-node — corrompendo o grafo em silêncio.
                if connection.execute("SELECT 1 FROM graph_nodes WHERE id = ?", (into_id,)).fetchone() is None:
                    diff["refused"].append({"op": "merge", "ref": from_id, "into": into_id, "reason": "into_not_found"})
                    log_rows.append((source, "merge", from_id, from_id, into_id, approval_tok, "refused_into_missing", None))
                    continue
                migrated, merged_e, selfloop = self._migrate_edges(connection, from_id, into_id, now)
                diff["edges"]["migrated"] += migrated
                diff["edges"]["merged"] += merged_e
                diff["edges"]["selfloop_dropped"] += selfloop
                if soft_delete:
                    connection.execute(
                        "UPDATE graph_nodes SET archived = 1, updated_at = ? WHERE id = ?", (now, from_id)
                    )
                    op = "merged_soft"
                else:
                    connection.execute("DELETE FROM graph_nodes WHERE id = ?", (from_id,))
                    op = "merged"
                diff["applied"]["merged"].append(
                    {"from": from_id, "into": into_id, "edges_migrated": migrated, "edges_merged": merged_e}
                )
                log_rows.append((
                    source, op, from_id, from_id, into_id, approval_tok, "applied",
                    json.dumps({"migrated": migrated, "merged": merged_e, "selfloop": selfloop}),
                ))

            # 6) Trilha append-only (mesma transação — atômica com a mutação).
            # Token NUNCA em texto puro: grava só hash truncado (auditável, não vaza segredo).
            for src, op, ref, fref, iref, tok, status, detail in log_rows:
                tok_hash = ("sha256:" + hashlib.sha256(tok.encode()).hexdigest()[:16]) if tok else None
                connection.execute(
                    "INSERT INTO mutations_log (id, ts, source, op, ref, from_ref, into_ref, approval_tok, status, detail_json) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (f"mut-{uuid4().hex[:16]}", now, src, op, ref, fref, iref, tok_hash, status, detail),
                )
            connection.execute("COMMIT")
        except Exception as exc:  # atomicidade: nada parcial fica no banco
            if connection is not None:
                try:
                    connection.execute("ROLLBACK")
                except Exception:
                    pass
            diff["error"] = type(exc).__name__
            diff["criticality"] = "smalltalk"  # nada persistiu; a chave existe SEMPRE
            self.log_event(
                event_type="memory.mutation_failed", component="memory_atlas",
                site=source, ok=0, error_type=type(exc).__name__,
            )
            return diff
        finally:
            if connection is not None:
                connection.close()

        # Observabilidade pós-commit (criticidade + overseer). Bloco DEFENSIVO: a mutação
        # já está commitada e segura — nada aqui pode derrubar o hot-path ou propagar erro.
        try:
            from .rsi.criticality import classify, effect_from_mutation_diff
            from .rsi.overseer import Overseer, overseer_enabled

            # Criticidade por EFEITO (pura, sem confidence/texto — invariante #11).
            effect = effect_from_mutation_diff(diff)
            criticality = classify(effect)
            # CB-3 para lotes SOFT: arquivamento em massa (archived + origens de merge soft) escala
            # pra crítico. Reversível => não aborta, mas ALERTA o Maestro em vez de passar calado.
            soft_archived = len(diff["applied"]["archived"]) + len(diff["applied"]["merged"])
            if diff.get("soft_delete") and soft_archived > _SOFT_MASS_THRESHOLD:
                criticality = "critico"
                effect = {**effect, "soft_mass": soft_archived}
            diff["criticality"] = criticality

            self.log_event(
                event_type="memory.mutation", component="memory_atlas", site=source, ok=1,
                severity=("warning" if criticality == "critico" else "info"),
                details={
                    "completed": len(diff["applied"]["completed"]),
                    "deleted": len(diff["applied"]["deleted"]),
                    "archived": len(diff["applied"]["archived"]),
                    "merged": len(diff["applied"]["merged"]),
                    "refused": len(diff["refused"]),
                    "edges_migrated": diff["edges"]["migrated"],
                    "edges_merged": diff["edges"]["merged"],
                    "criticality": criticality,
                },
            )
            if criticality == "critico":
                self.log_event(
                    event_type="memory.critical_mutation", component="memory_atlas", site=source,
                    ok=1, severity="warning", details={**effect, "source": source},
                )
                # Overseer DRY-RUN: só quando LIGADO (default off => zero custo/latência) e só
                # em efeito crítico (raro). Pós-commit, observacional, fail-safe. Vê só números.
                if overseer_enabled():
                    day = datetime.now(timezone.utc).date().isoformat()
                    verdict = Overseer(telemetry=self).review_if_enabled(effect, self.daily_event_rollup(day))
                    if verdict is not None:
                        diff["overseer"] = verdict
        except Exception as exc:
            diff.setdefault("criticality", "smalltalk")
            self.log_event(
                event_type="memory.criticality_failed", component="memory_atlas",
                site=source, ok=0, error_type=type(exc).__name__,
            )
        return diff

    def graph_payload(self, limit: int = 500) -> dict[str, Any]:
        with self._db() as connection:
            node_rows = connection.execute(
                """
                SELECT id, type, key, label, color, shape, created_at, updated_at, properties_json
                FROM graph_nodes
                WHERE type NOT IN ({}) AND archived = 0
                ORDER BY updated_at DESC
                LIMIT ?
                """.format(",".join("?" for _ in HIDDEN_GRAPH_NODE_TYPES)),
                (*sorted(HIDDEN_GRAPH_NODE_TYPES), limit),
            ).fetchall()
            captured_target_rows = connection.execute(
                """
                SELECT target_id
                FROM graph_edges
                WHERE relation = 'captured_as'
                  AND source_id LIKE 'memory:%'
                """
            ).fetchall()
            captured_target_ids = {row["target_id"] for row in captured_target_rows}
            node_rows = [row for row in node_rows if row["id"] not in captured_target_ids]
            node_ids = {row["id"] for row in node_rows}
            edge_rows = connection.execute(
                """
                SELECT id, source_id, target_id, relation, strength, created_at
                FROM graph_edges
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (limit * 2,),
            ).fetchall()
            memory_rows = connection.execute(
                """
                SELECT id, type, label, summary, text, source, user_id, message_id, created_at, metadata_json
                FROM memories
                ORDER BY created_at DESC
                LIMIT 80
                """
            ).fetchall()

        nodes = [
            {
                "id": row["id"],
                "type": row["type"],
                "key": row["key"],
                "label": row["label"],
                "color": row["color"],
                "shape": row["shape"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "properties": json.loads(row["properties_json"] or "{}"),
            }
            for row in reversed(node_rows)
        ]
        edges = [
            {
                "id": row["id"],
                "source": row["source_id"],
                "target": row["target_id"],
                "relation": row["relation"],
                "strength": row["strength"],
                "created_at": row["created_at"],
            }
            for row in edge_rows
            if row["source_id"] in node_ids and row["target_id"] in node_ids
        ]
        memories = [
            {
                "id": row["id"],
                "type": row["type"],
                "label": row["label"],
                "summary": row["summary"],
                "text": row["text"],
                "source": row["source"],
                "user_id": row["user_id"],
                "message_id": row["message_id"],
                "created_at": row["created_at"],
                "metadata": json.loads(row["metadata_json"] or "{}"),
            }
            for row in memory_rows
        ]
        return {
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "counts": {"nodes": len(nodes), "edges": len(edges), "memories": len(memories)},
            "nodes": nodes,
            "edges": edges,
            "memories": memories,
        }

    def _upsert_node(self, connection: sqlite3.Connection, node: GraphNode, timestamp: str) -> None:
        node_id = _node_id(node.node_type, node.key)
        properties = dict(node.properties)
        label = node.label
        color = NODE_COLORS.get(node.node_type, NODE_COLORS["unknown"])
        shape = NODE_SHAPES.get(node.node_type, NODE_SHAPES["unknown"])
        # O nó do PRÓPRIO Rafa é o centro do universo: forma e cor exclusivas
        # (estrela dourada), distinta de qualquer outro nó. Tudo emana dele.
        protected = 0
        if node.node_type == "person" and node.key == SELF_USER_KEY:
            label = "Rafael"
            color = SELF_USER_COLOR
            shape = "star"
            properties["is_self"] = True
            protected = 1  # identidade do Rafa: nunca destruída sem approval_tok (invariante #12)
        # Fase 5 — embedding semântico do nó, amortizado: só (re)computa quando o texto-fonte
        # muda (re-upsert idêntico = zero chamada ao Ollama). best-effort, nunca derruba a escrita.
        embed_src = _node_embed_text(label, properties)
        embedding_json, embedding_src = self._node_embedding_for_upsert(connection, node_id, embed_src)
        connection.execute(
            """
            INSERT INTO graph_nodes (id, type, key, label, color, shape, created_at, updated_at, properties_json, protected, embedding_json, embedding_src)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(type, key) DO UPDATE SET
                label=excluded.label,
                color=excluded.color,
                shape=excluded.shape,
                updated_at=excluded.updated_at,
                properties_json=excluded.properties_json,
                protected=MAX(graph_nodes.protected, excluded.protected),
                embedding_json=excluded.embedding_json,
                embedding_src=excluded.embedding_src
            """,
            (
                node_id,
                node.node_type,
                node.key,
                label,
                color,
                shape,
                timestamp,
                timestamp,
                json.dumps(properties, ensure_ascii=True, default=str),
                protected,
                embedding_json,
                embedding_src,
            ),
        )

    def _node_embedding_for_upsert(
        self, connection: sqlite3.Connection, node_id: str, embed_src: str
    ) -> tuple[str | None, str]:
        """(embedding_json, embedding_src) p/ o nó. Reusa o vetor se o texto-fonte não mudou
        (amortização: zero chamada ao Ollama num re-upsert idêntico). Sem embedder ou falha de
        rede => (None, embed_src): o nó fica pendente e a busca usa lexical pra ele até o
        backfill completar. NUNCA levanta — o embedding é best-effort, jamais derruba a escrita."""
        try:
            row = connection.execute(
                "SELECT embedding_json, embedding_src FROM graph_nodes WHERE id = ?", (node_id,)
            ).fetchone()
        except Exception:
            row = None
        if row is not None and row["embedding_src"] == embed_src and row["embedding_json"]:
            return row["embedding_json"], embed_src  # inalterado: reusa (custo zero)
        embedder = self._get_embedder()
        if embedder is None or not embed_src:
            return None, embed_src
        try:
            from .rsi.embeddings import to_json
            return to_json(embedder.embed(embed_src)), embed_src
        except Exception:
            return None, embed_src

    def _upsert_edge(
        self,
        connection: sqlite3.Connection,
        edge: GraphEdge,
        timestamp: str,
        strength: float = 0.72,
    ) -> None:
        source_id = _node_id(edge.source_type, edge.source_key)
        target_id = _node_id(edge.target_type, edge.target_key)
        edge_id = f"{source_id}->{edge.relation}->{target_id}"
        connection.execute(
            """
            INSERT INTO graph_edges (id, source_id, target_id, relation, strength, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id, target_id, relation) DO UPDATE SET strength=excluded.strength
            """,
            (edge_id, source_id, target_id, edge.relation, strength, timestamp),
        )

    def _memory_type(self, result: PipelineResult) -> str:
        if result.kind in NODE_COLORS:
            return result.kind
        if result.pre_llm_item is not None:
            return result.pre_llm_item.primary_type.value
        return "message"

    def _label_for_result(self, message: InboundMessage, result: PipelineResult) -> str:
        if result.task is not None:
            return result.task.title
        if result.event is not None:
            return result.event.title
        if result.idea is not None:
            return result.idea.text[:80]
        if result.llm_judgement is not None and result.llm_judgement.summary:
            return result.llm_judgement.summary[:80]
        return message.text[:80] or "Mensagem"

    def _summary_for_result(self, message: InboundMessage, result: PipelineResult) -> str:
        if result.llm_judgement is not None and result.llm_judgement.summary:
            return result.llm_judgement.summary
        return result.reply or message.text

    def _metadata_for_result(self, result: PipelineResult) -> dict[str, Any]:
        pre_llm = result.pre_llm_item
        judgement = result.llm_judgement
        return {
            "kind": result.kind,
            "reply": result.reply,
            "pre_llm": {
                "type": pre_llm.primary_type.value,
                "confidence": pre_llm.confidence,
                "priority": pre_llm.priority.value,
                "entities": pre_llm.entities,
                "temporal": pre_llm.temporal,
                "reasons": pre_llm.reasons,
            }
            if pre_llm is not None
            else None,
            "llm": {
                "intent": judgement.primary_intent,
                "summary": judgement.summary,
                "tags": judgement.tags,
                "recommendations": judgement.recommendations,
                "confidence": judgement.confidence,
            }
            if judgement is not None
            else None,
            "tags": judgement.tags if judgement is not None else [],
            "calendar_sync": result.calendar_sync_results,
            "notifications": [asdict(notification) for notification in result.notification_messages],
        }

    def _target_node_for_result(self, result: PipelineResult) -> tuple[str, str] | None:
        if result.task is not None:
            return ("task", result.task.id)
        if result.event is not None:
            return ("event", result.event.id)
        if result.idea is not None:
            return ("idea", result.idea.id)
        return None


def _node_id(node_type: str, key: str) -> str:
    if key.startswith("memory:"):
        return key
    return f"{node_type}:{key}"
