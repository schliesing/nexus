# Prompt de Gênese — Nexus (assistente pessoal de inteligência)

> Cole este prompt para um agente de codificação. Ele descreve **o que construir** e,
> principalmente, **o racional e os anti-padrões** para sair certo de primeira.

---

Construa o **Nexus**: um assistente pessoal por **Telegram** (depois WhatsApp) que transforma o que o
usuário fala (texto e áudio) em **tarefas, compromissos, lembretes, ideias e um grafo de conhecimento
pessoal vivo**. Ele conversa de forma humana, é **proativo** (lembra e dá insights sem ser pedido) e fica
mais inteligente a cada mensagem.

## PRINCÍPIO #1 — O LLM ESTÁ NO COMANDO (não negociável)

O LLM (um "cérebro") **decide tudo numa única chamada estruturada**: a resposta humanizada ao usuário, o
tipo da mensagem, o que memorizar, as tarefas/eventos/lembretes, **as conexões do grafo**, os insights e as
edições do que já existe. Os scripts determinísticos (regex, classificadores) **só servem de DICA e de
EXECUTORES** — eles NUNCA decidem o tipo nem a resposta.

❌ NÃO faça o oposto (foi o erro original): regras decidindo o tipo e o LLM só "enfeitando" no fim.
❌ NÃO gere a resposta ao usuário por templates fixos / escolha de frases por hash. A resposta é **gerada
pelo LLM lendo a mensagem + o histórico**. Sem isso o bot "fala coisas descasadas".

## Stack

- Python 3.12, **FastAPI** + uvicorn (HTTP/webhooks/atlas), **Pydantic v2** (saída estruturada).
- LLM cérebro: **MiniMax-M3** via API Anthropic Messages (`https://api.minimax.io/anthropic/v1/messages`,
  header `Authorization: Bearer`). Transporte plugável (`NEXUS_BRAIN_PROVIDER`, default `minimax`).
  *(Pydantic AI/Gemini podem existir como provider alternativo, mas o cérebro conversacional é o MiniMax.)*
- Persistência: **SQLite** (um arquivo, WAL). É a **fonte única de verdade**.
- Voz: Whisper local (`openai-whisper`, modelo `large-v3-turbo`, idioma `pt`, **preload** ligado) + VAD silero.
- Telegram em **long-polling** (`getUpdates`/`sendMessage` via urllib), allowlist por user id.
- **Docker compose**: serviço `nexus-api` (FastAPI) e `nexus-telegram-poller` (profile `telegram`). `tzdata`
  presente; fuso `America/Sao_Paulo`.

## Estrutura de módulos (`backend/nexus_core/`)

- `brain/` — o cérebro: `schema.py` (modelos Pydantic da decisão), `prompt.py` (persona + contrato + modelo
  do grafo), `transport.py` (cliente MiniMax + fábrica por env), `context.py` (o que o cérebro recebe),
  `agent.py` (`NexusBrain.think()` com parse tolerante de JSON + **fallback humano** se a API cair).
- `pipeline.py` — orquestra: segurança → transcrição → pré-LLM(dicas) → cérebro → executor → memória.
- `executor.py` — aplica a decisão no grafo/calendário/lembretes (cria, **atualiza, conclui, apaga, mescla**).
- `identity.py` — `slugify` + `canonical_key(titulo, data)`.
- `graph.py` — grafo em memória (`put_node` upsert, `remove_node`, `merge_nodes`).
- `memory_atlas.py` — SQLite: grava delta, `editable_items`, `node_refs`, `load_events`, `apply_mutations`,
  `hydrate_graph`, `graph_payload` (para o Atlas 3D).
- `conversation/history.py` — memória conversacional (últimas trocas por usuário).
- `proactive/` — `reminders.py` (store com leads), `nudges.py` (frases humanizadas), `pulse.py` (insight diário).
- `pre_llm/` — sanitização, anti-injection, extração de entidades/temporais (apenas **dicas**).
- `transcription/`, `channel_adapters/` (telegram/whatsapp), `calendar.py` + `calendar_sync/`, `models.py`,
  `security.py` (webhook secret + redação PII/segredos), `observability.py` (audit).
- `scripts/run_telegram_polling.py` — poller + **thread proativa**.

## Contrato do cérebro (saída JSON estrita — Pydantic)

```
BrainDecision {
  reply: str                      # resposta humanizada (1–3 linhas), vai direto ao usuário
  intent: str                     # conversation|capture|question|smalltalk|command
  should_remember: bool
  memories: [{type,label,summary,tags[]}]
  tasks:    [{title, due_date?, due_time?, key?}]   # key = atualizar item existente
  events:   [{title, date, time, duration_min, person?, key?}]
  reminders:[{label, due_at, lead_minutes[]}]       # due_at = HORA DO COMPROMISSO (não da cutucada)
  graph_links: [{source:"tipo:chave", relation, target:"tipo:chave", confidence}]
  insights: [str]
  complete: ["tipo:key"]          # marcar concluído
  delete:   ["tipo:key"]          # remover errado/cancelado
  merge:    [{from_key, into_key}]# fundir duplicatas
  confidence: float
}
```

O cérebro recebe no contexto: mensagem, **agora (fuso local)**, **histórico** da conversa, **ITENS_EXISTENTES**
(com keys reais, vindos do SQLite) e o **grafo existente** (refs), além das dicas do pré-LLM. Persona: braço-
direito atento, PT-BR, próximo, sem formalidade; lê de verdade o que foi dito; nunca expõe raciocínio/trace.

## Pipeline (ordem por mensagem)

1. valida `webhook_secret`; 2. transcreve voz (se houver); 3. **sanitiza + detecta prompt-injection** (segurança
ANTES do LLM); 4. roda pré-LLM como **dicas**; 5. monta contexto (histórico + itens existentes do SQLite +
agora); 6. `brain.think()`; 7. `executor.apply()` materializa; 8. grava memória conversacional (os dois lados);
9. resposta ao canal = `decision.reply`.

## Modelo do GRAFO — entidades(personagens) + relações + eventos

Construa um **mapa de personagens e relações** do usuário, como uma árvore mental, com o **usuário no centro**
(`person:rafael`). Vocabulário FIXO:

- Tipos: `person` (pessoas reais), `org` (Igreja, trabalho, grupos), `place` (academia, lugares), `event`,
  `task`, `idea`, `note`, `decision`, `concept`, `document`.
- Relações: `part_of`, `member_of`, `spouse_of`/`family_of`, `works_at`, `located_at`, `meeting_of`,
  `involves`, `at_place`, `for_org`, `about`, `relates_to`.
- Regra das coligações: "vou fazer X (com Y) (em Z)" → conecta a ação/evento ao usuário (`involves`), às
  pessoas (`involves`), ao lugar (`at_place`) e à organização (`meeting_of`/`for_org`).

Identidade e higiene (CRÍTICO — evita os bugs que tivemos):
- **Keys canônicas**: task/event = `slug(titulo)|data`; re-mencionar o mesmo assunto/dia **atualiza** (upsert),
  não duplica. Personagens/conceitos = `slug` **sem data** e **normalizado** (`Pedro` e `pedro` = 1 nó).
- O LLM **pode criar/conectar nós livremente** (sem guard). Mas `graph_links` **não criam placeholders** de
  task/event/idea; o executor **religa** referências de event/task do LLM à **key canônica criada na mensagem**
  (senão as coligações evento↔personagem se perdem por key divergente).
- **Nada de nós de hashtag/tag**: tags ficam só como metadado (não viram nós — senão viram 65% de ruído).
- **Não inventar vínculo**: só afirme relação que o usuário declarou (`spouse_of`/`works_at` etc. só se ele disser);
  sem vínculo claro use `involves`/`related_to`.
- Não criar `note` paralela repetindo um evento/tarefa; não criar nota só para "concluí" (use `complete`).

## Persistência incremental — SQLite é a FONTE ÚNICA

- Cada mensagem usa um **grafo efêmero** (só o delta). Grava **apenas esse delta** (upsert por `tipo,key`).
  ❌ NUNCA reescreva o grafo inteiro a cada mensagem (causa: uma cópia velha em memória sobrescreve/ressuscita dados).
- O **contexto do cérebro** (itens existentes, refs) é lido **do SQLite**, não de um grafo acumulado em memória.
- Edições (`complete`/`delete`/`merge`) vão direto ao SQLite.
- **Conflito de agenda** também lido do SQLite (`load_events`): detecta choque contra eventos salvos e sobrevive
  a restart. O nó de evento guarda `starts_at`, `ends_at` e `duration_min`.

## Proatividade (thread no poller, paralela ao long-poll)

- A cada ~30s, varre lembretes vencidos e **cutuca** com frase humanizada e variada nos leads do compromisso
  (default `[60,30,15]` min antes). `due_at` do lembrete = **hora do compromisso** (os leads cuidam do "antes").
- 1×/dia (ex.: 08h local), **pulso**: lê o grafo e manda 1–3 insights úteis de rotina/trabalho, sem ser pedido.
- Ao concluir/apagar um item, **cancela** os lembretes relacionados.

## Segurança

- `webhook_secret` validado; redação de e-mail/telefone/chaves em texto e logs; **detecção de prompt-injection
  antes do LLM**; allowlist de usuários no Telegram; a resposta ao canal **nunca** contém chain-of-thought,
  `<think>`, trace, nomes de scripts ou logs.

## Testes (unittest)

- Cobertura do pipeline com um **transporte de LLM falso** (JSON roteirizado) — os testes **nunca batem na rede**.
- Casos: cérebro decide tipo/resposta; cria coligações; **re-menção atualiza (não duplica)**; conclui/mescla;
  conflito detectado **a partir do SQLite**; lembrete dispara nos leads certos (sem repetir); segurança
  (injection/PII/webhook); voz transcrita; smalltalk não polui o grafo.

## ⛔ ANTI-PADRÕES (não repita — foram os erros reais corrigidos)

1. LLM decorativo / regras decidindo o tipo. → LLM no comando.
2. Resposta por template fixo. → Resposta gerada pelo LLM com histórico.
3. Guard impedindo o LLM de criar nós. → Liberdade + religamento por key canônica.
4. Identidade por UUID aleatório. → Key canônica `slug|data` (re-menção atualiza).
5. Keys de personagem não normalizadas (`Pedro`≠`pedro`). → `slugify` sempre.
6. Nós de hashtag para cada tag. → Tags só como metadado.
7. Reescrever o grafo inteiro por mensagem. → Persistência incremental (só o delta), SQLite fonte única.
8. Grafo/calendário em memória como fonte. → Ler do SQLite (sobrevive a restart, sem divergência entre processos).
9. `due_at` do lembrete = hora da cutucada. → `due_at` = hora do compromisso; leads cuidam do "antes".
10. Inventar parentesco/vínculo. → Só o que o usuário declarar.
11. Não segmentar múltiplos assuntos de uma mensagem. → Cada assunto vira seu item; o `reply` confirma todos.
12. Expor raciocínio/trace ao usuário. → Só `channel_reply`.

## Entregável

Backend rodando em Docker (api + poller), SQLite persistente, **suíte de testes verde**, e um endpoint
`/atlas` servindo a visualização 3D do grafo. Comece pelos módulos `brain/`, `executor.py`, `pipeline.py`,
`memory_atlas.py` e `proactive/`, guiados pelo contrato e pelos anti-padrões acima.
