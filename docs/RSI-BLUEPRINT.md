# BLUEPRINT — Nexus Self-Improving (A+B+C)
## Worker(MiniMax) / Overseer(Gemini) / Maestro(humano-no-loop crítico)

> Documento canônico, endurecido por revisão adversarial (28 achados de segurança, 20 critical/high integrados).
> Produzido 2026-06-22. Branch `feat/rsi-self-improving`, baseline `v0-baseline-pre-rsi`.

**Princípio canônico:** toda chamada LLM passa por `NexusBrain.think → transport.ChatClient.complete`.
Telemetria e overseer moram em `transport.py` + `agent.py` + camada de dados (`memory_atlas.py`), nunca só no
pipeline reativo. Sink único = SQLite existente (`/data/memory-atlas.sqlite3`).

**Analogia:** hoje o Nexus é um motorista sem painel — sem velocímetro, sem luz de óleo, sem caixa-preta, e com
o freio de mão trancado no porta-malas. Fase 0 instala painel + caixa-preta + freio de mão de fora do carro.
Só depois ele dirige melhor (A), troca de marcha sozinho (B) e — por último, com cinto/airbag/copiloto que puxa o
freio — mexe no próprio motor (C).

---

## 0. SALVAGUARDAS CONSOLIDADAS (invariantes que NUNCA podem ser violados)

### 0.1 Circuit-breakers
| # | Circuit-breaker | Gatilho | Ação automática |
|---|---|---|---|
| CB-1 | Kill-switch EXTERNO ao processo | Maestro escreve `/data/rsi.HALT` | Watchdog host-side mata/reinicia container |
| CB-2 | Auto-pausa por degradação | `brain.degraded` > 5 em 10min | Pausa proativo, vai pro fallback, notifica Maestro |
| CB-3 | Colapso de grafo | merge reduz nós > 30% ou toca `protected=1` | ABORTA + restaura snapshot + alerta |
| CB-4 | Overseer quebrado | `approval_rate` > 95% | Alerta Maestro (rubber-stamp) |
| CB-5 | Drift acumulado | held-out âncora cai abaixo do baseline v0 | Rollback do prompt/variante + alerta |
| CB-6 | Disco | `/data` abaixo do limiar | ABORTA operação destrutiva |
| CB-7 | Regressão pós-self-edit | health-check falha após restart | Rollback automático via git tag (host) |

### 0.2 Invariantes duros
1. Nenhuma métrica auto-reportada pelo Worker vira fitness. `confidence`/`parse_clean` = observação, nunca fitness.
2. Todo caminho destrutivo passa pelo MESMO choke point gated (dentro de `apply_mutations`/`consolidate_memory`).
3. `apply_mutations` atômico (`BEGIN IMMEDIATE…COMMIT/ROLLBACK`), nunca descarta aresta em silêncio, retorna diff + grava `mutations_log`.
4. Snapshot ANTES de toda operação destrutiva — de qualquer origem.
5. Rollback é unidade atômica `{git_sha, snapshot_db, hash dos prompts}` num registro `checkpoints`.
6. `snapshot_code`/`restore_code` NÃO existem dentro do container (sem git, FS read-only) — vivem no worker-host.
7. Sandbox NUNCA roda dentro do container Nexus. Proibido montar `docker.sock`. Execução = worker-host `--network none`.
8. `restrictedpython` removido. Só `off` ou `docker` (host-side). Nunca exec de código gerado no processo do Nexus.
9. `redact_text` é invariante estrutural dentro de `log_event`. `error_type` = `type(exc).__name__`, nunca `str(exc)`.
10. Lista IMUTÁVEL que self-edit/Promptbreeder NUNCA tocam: `criticality.py`, `overseer.py`, `sandbox.py`, `snapshots.py`, `security.py`, `transport.py`, kill-switch. Validado por hash no boot.
11. `confidence` nunca é insumo de criticidade. Criticidade = função do EFEITO.
12. Nós de identidade/preferência do Rafa = `protected=1`. Cron nunca hard-deleta; só `archived`. Mutação em protected = CRÍTICA → Maestro.
13. Toda entrada de canal é UNTRUSTED. Nunca instrução pra gerar/editar código. Síntese só por telemetria estruturada (números).
14. Overseer isolado da entrada contaminada: só diff determinístico + telemetria numérica.
15. `git push`/`remote`/rede git PROIBIDOS no self-edit/archive. Só commits/tags locais.
16. Worker do RSI restrito ao `TELEGRAM_ALLOWED_USER_IDS` do Rafa.

---

## 1. FASE 0 — FUNDAÇÃO (telemetria + salvaguardas) — SEGURO CONSTRUIR JÁ

### 1.1 Tabela `events` (em `memory_atlas.py:84`)
Campos: id, ts, request_id, turn_id, site, component, event_type, severity, user_id, message_id, provider, model,
latency_ms, tokens_in, tokens_out, http_status, ok, used_fallback, parse_clean (obs), error_type (só `__name__`),
confidence (obs), details_json (redatado DENTRO de log_event), redacted. Índices: ts, type, request, (site,severity).

Métodos: `log_event(**fields)` (append-only, redact estrutural, nunca levanta), `recent_events(...)` (nunca details cru),
`daily_event_rollup(day)`.

### 1.2 Emissores (arquivo:linha)
| Sinal | Local | Emite |
|---|---|---|
| LLM call | `transport.py:142` wrap `TelemetryChatClient` | provider/model/latency/tokens/http_status/ok |
| Fallback | `transport.py:138` | `llm.fallback_triggered` + primary_error_type |
| Cérebro degradado | `agent.py:34-35` no except, antes de `_fallback_decision` | `brain.degraded`, distingue rede vs parse |
| Parse sujo | `agent.py:52-56` | `brain.parse_dirty`, parse_clean=0 |
| STT vazio | `pipeline.py:101` | `voice.empty` |
| STT baixa qualidade | `transcription/providers.py` ler avg_logprob/no_speech_prob | `voice.low_quality` |
| Feedback negativo | `pipeline.py:121` regex PT-BR | `user.negative_feedback` → turn_id anterior |
| Memory op | `memory_atlas.py:400` apply_mutations | `memory.mutation` + diff |
| Canal/TTS | `run_telegram_polling.py:182`, `tts_minimax.py:107` | dispatch_failed/synthesis_failed |

### 1.3 `TriageStageTrace` honesto (`processor.py:55-59`)
Hoje marca etapas `passed` ANTES de rodarem — telemetria mentirosa (raiz do "disse que estava OK"). Consertar 1º.

### 1.4 `apply_mutations` ATÔMICO (`memory_atlas.py:400`) — BLOQUEANTE
Transação única, migração de aresta explícita (nunca UPDATE OR IGNORE cego), retorna diff + grava `mutations_log`.
Recusa merge/delete > 3 nós sem `approval_tok`. Protegidos nunca destino-de-massa. Cron só soft-delete. TOCTOU check.

### 1.5 `rsi/snapshots.py` (novo, só DB)
`snapshot_db` (Connection.backup, WAL-consistente, checa disco CB-6), `restore_db` (WAL-aware, recusa se -wal vivo),
`prune` (retenção por tempo+contagem, nunca apaga checkpoint atual nem v0). Restore real orquestrado pelo worker-host.

### 1.6 `rsi/sandbox.py` (novo, STUB na Fase 0)
NUNCA executa dentro do container. Enfileira em `sandbox_jobs` pro worker-host. Mode `off` default. Sem restrictedpython.

### 1.7 `rsi/overseer.py` (novo)
Instância Gemini SEPARADA do fallback. `review_effect(effect_diff, telemetry)` julga EFEITO materializado, não narrativa.
SUSPEITO escala pro Maestro. Calibração ≥9/10 antes de ON. Telemetria de approval_rate (CB-4).

### 1.8 `rsi/criticality.py` (novo)
`classify(decision, effect_preview)` → smalltalk|rotina|critico. Por EFEITO, não confidence. >3 nós/protected/prompt/código = crítico.

### 1.9 worker-host `nexus_host/` (FORA do compose)
systemd no host, SEM env do Nexus. git + docker. Fila SQLite. snapshot_code/restore_code (tags locais, sem push),
run_sandbox (docker --network none, imagem por digest), apply_patch (após Maestro, health-check, CB-7), watchdog (CB-1).

### 1.10 Caso do áudio RESOLVIDO
1. `voice.low_quality` (avg_logprob/no_speech_prob reais) → guard responde honesto "não entendi o áudio".
2. `brain.degraded` gravado antes do fallback → sistema SABE que falhou.
3. `user.negative_feedback` correlaciona turn_id; sleep-time lê rollup → "hoje tive 3 soluços e 2 áudios ruins".

---

## 2. FASE A — REFLEXIVO — SEGURO CONSTRUIR JÁ
Arquivos: `rsi/config.py` (flags env+settings, arriscadas OFF), `rsi/reflexion.py`, `rsi/self_discover.py`, `proactive/sleep_time.py`.

**Pré-requisito BLOQUEANTE:** cadência (`_last_consolidate`/`_last_pulse`) sai da RAM pra `settings` + lock SQLite.
Refatorar `_maybe_consolidate` legado pro caminho gated. Enquanto overseer off, crons destrutivos em DRY-RUN.

Reflexion: reativo (1 retry hard-cap antes de degradar) + proativo (cron varre events, cap top-20, budget tokens, grava
`self_observation` low-confidence). CB-2. Self-Discover: gate por intent, não roda smalltalk. Sleep-time: `_maybe_sleep_time`
gated por `NEXUS_SLEEPTIME_HOUR` + estado em settings. self_observation NÃO realimenta evolução até corroborado por telemetria real.

---

## 3. FASE B — SKILL LIBRARY + PROMPTBREEDER — só liga após salvaguardas testadas
Skill Library: SQLite-vec, embeddings nomic-embed-text (Ollama). store/retrieve/synthesize. Pipeline: AST-scan determinístico →
sandbox host (testes do repo) → overseer → quarentena N runs. success_count só com confirmação independente.
Promptbreeder semanal: prompts externalizados pra settings `prompt.*`, fitness ancorado FORA do Worker (negative_feedback +
overseer + held-out fixo), trocar prompt = CRÍTICO → Maestro, CB-5. MAD debate: só decisões críticas.

---

## 4. FASE C — DARWINISTA — liga por ÚLTIMO
Self-edit (`rsi/self_edit.py`): Nexus emite PROPOSTA (diff), worker-host aplica. Whitelist estreita `brain/prompt.py`/`models.py` (cresce só com decisão consciente), blacklist dura = lista IMUTÁVEL (integrity.py).
Scan estático → sandbox host (suíte existente) → overseer → SEMPRE crítico → Maestro com diff completo → host aplica em cópia,
restart supervisionado, CB-7. Archive (`rsi/archive.py`): tags git locais, stepping stones. ECHO (`rsi/echo.py`): só promove
sucesso sintético com confirmação EXTERNA do Rafa, segregado, nunca toca segurança.

---

## 5. ORDEM DE BUILD
1. events table + log_event (F0) · 2. TriageStageTrace honesto (F0) · 3. rsi/config.py (F0) ·
4. TelemetryChatClient + fallback (F0) · 5. brain.degraded (F0) · 6. STT quality (F0, raiz do bug áudio) ·
7. pipeline low-quality + negative_feedback (F0) · 8. apply_mutations atômico (F0, BLOQUEANTE) ·
9. rsi/snapshots.py (F0) · 10. nexus_host/ worker-host (F0) · 11. rsi/sandbox.py stub (F0) ·
12. rsi/overseer.py + criticality.py (F0) · 13. cadência→settings + lock + refatorar _maybe_consolidate (BLOQUEANTE A) ·
14. reflexion + self_discover + sleep_time (A) · 15. skills + promptbreeder + mad (B parcial) · 16. self_edit + archive + echo (C).

Kill-switch: prioridade ao arquivo externo `/data/rsi.HALT` (watchdog host, CB-1). Flag settings é secundária.

## 6. ENV VARS (ver seção completa no histórico do workflow; arriscadas default OFF)
NEXUS_RSI_ENABLED, NEXUS_TELEMETRY_ENABLED, NEXUS_SNAPSHOT_*, NEXUS_DISK_MIN_FREE_PCT=15,
NEXUS_OVERSEER_ENABLED=false (DRY-RUN até calibrar), NEXUS_SANDBOX_MODE=off, NEXUS_HALT_FILE=/data/rsi.HALT,
NEXUS_REFLEXION_ENABLED=false, NEXUS_SLEEPTIME_ENABLED=false, NEXUS_SKILL_LIBRARY_ENABLED=false,
NEXUS_PROMPTBREEDER_ENABLED=false, NEXUS_SELF_EDIT_ENABLED=false, NEXUS_ECHO_ENABLED=false,
NEXUS_MAESTRO_APPROVAL_CHAT_ID=1403562502, TELEGRAM_ALLOWED_USER_IDS=1403562502.
NEXUS_SKILL_LIBRARY_ENABLED=false, NEXUS_PROMPTBREEDER_ENABLED=false, NEXUS_MAD_ENABLED=false,
NEXUS_EMBED_URL= (vazio=lexical; só http/https local), NEXUS_EMBED_MODEL=nomic-embed-text.
**NEXUS_MAESTRO_APPROVAL_SECRET** (Fase B/C) — segredo do token de aprovação crítica (HMAC compare_digest,
fail-closed): sem ele, NENHUMA mutação crítica/troca de prompt/auto-edição é autorizada. Usado por
`apply_mutations`, `promptbreeder.apply_variant`. Setar antes de ligar B/C.

## 7. SEGURO JÁ vs ESPERA
- Fase 0 inteira + Fase A: ✅ construir já (não habilita auto-modificação; crons destrutivos em DRY-RUN enquanto overseer off).
- Fase B Promptbreeder/MAD: ⚠️ só com fitness externo+held-out; prompt=crítico→Maestro.
- Fase B synthesize/execução: ⛔ espera worker-host + sandbox validados.
- Fase C inteira: ⛔ por último, com tudo testado + game-day de rollback exercitado.

**Game-day obrigatório antes de B-execução/C:** exercitar restore_db e restore_code. Rollback não testado = rollback que não funciona.
