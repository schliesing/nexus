# Nexus — Concatenação, Ficha Central & Lógica Contextual (plano 2026-06-23)

Meta do Rafa (palavra-chave: **CONCATENAR**): ao ouvir um assunto, o Nexus visita o grafo,
vê o que já existe e decide o que a info nova **adiciona / modifica / resolve / agrega / mescla** —
em vez de empilhar cópias. Em cima disso: ficha central (pre-form), lógica contextual de rotina,
insights, busca semântica e robustez a STT.

## Diagnóstico técnico (mapeado 2026-06-23)
- Grafo NÃO tem bug de banco: `graph_nodes UNIQUE(type,key)` + `_upsert_node ON CONFLICT DO UPDATE`.
- Infla porque a **key varia** pro mesmo assunto: `canonical_key = slugify(título)|data` (identity.py).
  Título muda → slug muda → nó novo. (Ex.: dispensas viraram 6+ nós.)
- 3 causas da concatenação quebrada:
  1. **RAG off** (`NEXUS_MEMORY_RAG_ENABLED`) → `relevant_memories=[]` → cérebro cego (pipeline.py:267).
  2. **MemoryOut sem `key`** (schema.py) → notas/ideias/decisões não podem ATUALIZAR, só duplicar.
  3. Sem **protocolo de concatenação** no prompt.
- Ficha central JÁ existe: `person:rafael` protegido (memory_atlas SELF_USER_KEY, is_self, star dourada),
  conectado a tasks/events via `involves` (executor.py:151-156). Falta popular + usar.

## Fases — STATUS (2026-06-23, deployado)
- **F1 — Concatenação (base): ✅ FEITO + PROVADO E2E.** RAG ligado (`NEXUS_MEMORY_RAG_ENABLED=true`) +
  `key` em MemoryOut + protocolo de concatenação no prompt. E2E com MiniMax-M3 real: "publicar dispensas"
  → "as dispensas saíram" NÃO duplicou (1 nó, concluído). Antes virava nota nova.
- **F2 — Ficha central + pre-form: ✅ FEITO + PROVADO E2E.** 11 campos (`nexus_core/profile.py`), extração
  via `BrainDecision.profile`, pre-form (pergunta faltantes 1/vez). A ficha mora em `settings`
  (`SELF_PROFILE_SETTING`), NÃO nas properties do nó — senão o `_upsert_node` do person:rafael a
  sobrescreveria. Aditiva: E2E acumulou nome+esposa+trabalho e depois cidade+bairro sem perder nada.
  Aplicada em `main._handle_message` DEPOIS do record (ordem importa).
- **F3 — Lógica contextual de rotina: ✅ FEITO.** `day_status` (efêmero do dia, em `settings:day_status:<data>`)
  + regra no prompt cruzando ficha (horário/local) × dia/hora × situação de hoje.
- **F4 — Insights de rotina: ✅ FEITO.** `atlas.activity_counts(days=7)` (determinístico) no `behavioral_digest`
  (coach) e no contexto reativo (`resumo_semana`) → responde "treinei X dias".
- **F6 — Robustez STT: ✅ FEITO.** low_quality NÃO barra mais; vai ao cérebro com `audio_incerto`=true →
  infere o provável ou pergunta só a palavra duvidosa. Só áudio vazio pede reenvio.
- **F5 — Busca semântica: ✅ FEITO + PROVADO E2E (2026-06-23).** Bloqueios resolvidos: (a) CONECTIVIDADE —
  `extra_hosts: host.docker.internal:172.28.0.1` (gateway da rede nexus; o `host-gateway`/172.17.0.1 dá
  timeout — o firewall só libera 172.17/18/19, não a subnet 172.28 do nexus) + subnet FIXA no compose;
  o Ollama do host já escutava em 0.0.0.0 (não precisou mexer). (b) PERSISTÊNCIA — colunas `embedding_json`
  + `embedding_src` em graph_nodes (migração idempotente); `_upsert_node` computa o vetor AMORTIZADO (só
  quando o texto-fonte muda — re-upsert idêntico = zero chamada); `search_relevant_nodes` virou HÍBRIDO:
  embeda a query 1x e rankeia por COSSENO contra os vetores persistidos, com fallback LEXICAL por nó sem
  vetor / Ollama fora. `backfill_embeddings` (tick proativo, lotes de 12, rate-limited) popula o histórico.
  `NEXUS_EMBED_URL`/`NEXUS_EMBED_MODEL=nomic-embed-text` no `.env`. Degradação graciosa em TODAS as pontas —
  nunca derruba o fluxo. E2E real: "edital de licitação" trouxe pregão/dispensa/contrato por SIGNIFICADO
  (cosine ~0.44), sem a palavra "edital" aparecer. Trocar p/ bge-m3 (PT melhor) = mudar env + re-backfill.

249 testes verdes (242 + 7 da F5). Deploy: `docker compose --profile telegram up -d --build --force-recreate nexus-api nexus-telegram-poller`
(código é COPY na imagem; restart simples NÃO basta).

## Referências de código (file:line)
- prompt/cérebro: `nexus_core/brain/{prompt,schema,context,agent}.py`
- executor: `nexus_core/executor.py` (apply 46-189; memories 108-120; ficha 151-156)
- atlas: `nexus_core/memory_atlas.py` (_upsert_node 1397; search_relevant_nodes 940; editable_items 774;
  behavioral_digest 849; SELF_USER_KEY 60)
- identity: `nexus_core/identity.py` (canonical_key 13; slugify 7)
- consolidação: `nexus_core/proactive/consolidation.py` (dry-run sem overseer)
- embeddings: `nexus_core/rsi/embeddings.py` (OllamaEmbedder, cosine, lexical_overlap)
- STT: `nexus_core/transcription/providers.py` (_is_low_quality 543; logprob 530)
