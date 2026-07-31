# Nexus — Rearquitetura "LLM no comando" (2026-06-19)

## Problema do desenho anterior

O pipeline era **determinístico-first, LLM-decorativo**:

- `triage_text()` (regex) e `pre_llm.primary_type` decidiam o tipo da mensagem.
- O `llm_engine.judge()` rodava mas o resultado era quase ignorado.
- A resposta ao usuário vinha de **templates fixos** (`_stable_choice`, 4 frases por hash) — o bot não lia o que o Rafa dizia.
- `apply_graph_links` tinha um **guard que proibia o LLM de criar nós** task/event/idea.
- `_canonical_task_title` era regex com casos pessoais hardcoded ("para o comandante", "Marçal").
- Sem memória conversacional → o bot não lembrava do que foi dito antes.
- Sem proatividade: nenhum scheduler, nenhum lembrete antes da hora, nenhum insight não-solicitado.

Resultado: respostas descasadas, sem atenção ao contexto, grafo pobre.

## Desenho novo

Inversão de controle: **o LLM (MiniMax-M3) é o cérebro; os scripts Python são dicas e executores.**

```
webhook → adapter → pipeline:
  1. valida secret (segurança)
  2. transcreve voz (Whisper)
  3. pre-LLM roda como DICA + sanitização/anti-injection (não decide nada)
  4. monta contexto: histórico da conversa + grafo existente + tarefas em aberto + agora (BRT)
  5. brain.think() → BrainDecision (UMA chamada estruturada decide TUDO):
       reply humanizado | intent | memórias | tasks | events | reminders | graph_links | insights
  6. executor materializa no grafo / calendário / lembretes (sem guard)
  7. memória conversacional grava os dois lados
  8. resposta = decision.reply (fim dos templates)
```

### Módulos novos (`backend/nexus_core/`)

- `brain/` — o cérebro: `schema.py` (BrainDecision pydantic), `prompt.py` (persona + contrato JSON),
  `transport.py` (MiniMax-M3 via Anthropic Messages), `agent.py` (parse tolerante + fallback humano), `context.py`.
- `conversation/history.py` — `ConversationStore`: últimas trocas por usuário (SQLite do Atlas).
- `proactive/` — `reminders.py` (`ReminderStore` com leads 60/30/15), `nudges.py` (cutucadas humanizadas variadas),
  `pulse.py` (pulso diário de insights).
- `executor.py` — `DecisionExecutor`: aplica a decisão no grafo/calendário/lembretes.

### Proatividade (no poller)

`scripts/run_telegram_polling.py` ganhou `ProactiveWorker` (thread paralela ao long-poll):
- a cada `NEXUS_PROACTIVE_TICK_SECONDS` (30s) checa lembretes vencidos e cutuca via `sendMessage`;
- 1×/dia às `NEXUS_PULSE_HOUR` (08h BRT) varre o grafo e manda insights proativos.

### Config (`.env`)

- `NEXUS_BRAIN_PROVIDER=minimax` (MiniMax-M3 como cérebro; Gemini/pydantic-ai legados)
- `NEXUS_PROACTIVE_TICK_SECONDS=30`, `NEXUS_PULSE_HOUR=8`, opcional `NEXUS_PULSE_CHAT_ID`

## Pontos de atenção

- **tzdata**: a imagem `python:3.12-slim` hoje resolve `America/Sao_Paulo` via dep transitiva. Se um rebuild
  futuro quebrar fusos, adicionar `tzdata` ao `requirements.txt` (custa re-baixar torch). Há fallback p/ UTC no código.
- `nexus_core/notifications.py` e `llm/` (DeterministicLLMProvider, engine, guard) viraram **legado** —
  não são usados pelo pipeline novo, mantidos para compatibilidade/testes.
- O grafo em memória é **hidratado** do Atlas no startup (`MemoryAtlasStore.hydrate_graph`).

## Testes

71/71 verdes. Cérebro testado com transporte falso (`tests/_fakes.py`) — nunca bate na rede.
Segurança (injection/PII/webhook), pre-LLM, providers e adapters preservados.

## v2 — Identidade canônica + edição da memória (2026-06-19, tarde)

Feedback do Rafa: o bot **duplicava** ao corrigir (ex.: jogo 7h30 vs 19h30 coexistiam), escrevia respostas longas e não conseguia mesclar/concluir.

- **Identidade canônica** (`nexus_core/identity.py`): tasks/events usam key `slug(titulo)|data`.
  Re-mencionar o mesmo assunto/dia **atualiza** (upsert via `graph.put_node`) em vez de duplicar.
- **Operações de edição** no `BrainDecision`: `tasks/events[].key` (corrige item existente),
  `complete[]` (marca `status=done`), `delete[]` (remove), `merge[]` (funde duplicatas).
  O cérebro recebe `ITENS_EXISTENTES` (keys reais) no contexto para referenciá-los.
- **Executor** aplica edições no grafo; **`MemoryAtlasStore.apply_mutations`** persiste no SQLite
  (UPDATE status / DELETE / merge de arestas). `ReminderStore.cancel_matching` cancela cutucadas de itens concluídos.
- **graph_links não criam mais placeholders** de task/event/idea (era a fonte de duplicatas com key não-canônica).
- **Reply curto** (1–3 linhas) por instrução de prompt.

## v3 — Blindagem: persistência incremental + fonte única (2026-06-19, noite)

Resolvida a limitação acima. Mudanças:
- **Grafo efêmero por mensagem**: `pipeline.handle_message` cria um `IntelligenceGraph()` novo a cada
  mensagem (= só o delta daquela interação). `record_pipeline_result` passa a persistir só esse delta
  (upsert por `type,key` canônica) — **nunca reescreve o grafo inteiro**.
- **Fonte única = SQLite**: o contexto do cérebro (`existing_items`, `node_refs`) é lido do
  `MemoryAtlasStore`, não de um grafo acumulado em memória. Pipeline recebe `memory_atlas=`.
- **Resultado**: uma cópia velha em memória não tem como sobrescrever/ressuscitar dados. Provado em prod:
  nova mensagem só adiciona o delta; `updated_at` dos nós antigos fica intacto.
- Sem mais hidratação de grafo gigante no startup. `self.graph` vira vestigial (compat).

Edições (`complete`/`delete`/`merge`) vão direto ao SQLite via `apply_mutations` (no `main`/poller).

### Conflito de agenda também a partir do SQLite (fonte única)
`MemoryAtlasStore.load_events()` reconstrói os `CalendarEvent` persistidos (usa `starts_at`/`ends_at`/`duration_min`
salvos no nó do evento). O pipeline hidrata um `CalendarIndex` do Atlas **por mensagem** — detecção de conflito
sobrevive a restart e independe do processo. O executor trata "atualização" por `any(e.id == key)` no calendário
(em vez do grafo efêmero) e filtra auto-conflito por `id`. Provado em prod: evento sobreposto a um já salvo → `conflict`.
