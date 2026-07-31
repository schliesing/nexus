# Nexus

Nexus e o assistente pessoal com interface principal por Telegram e, depois, WhatsApp. Ele transforma texto/audio em tarefas, compromissos, lembretes e ideias conectadas em um grafo de inteligencia pessoal.

## Estado Atual

Ja existe codigo efetivo no backend core:

- validacao de segredo de webhook;
- adapters de payload para Telegram e WhatsApp via Baileys;
- redacao de email, telefone e API keys em texto/logs;
- estrutura de transcricao de voz com provider plugavel para Whisper/local/API;
- camada pre-LLM com filtros, deduplicacao, classificacao, extracao de entidades, associacao e conflitos;
- camada LLM estruturada que recebe o pacote pre-LLM, propoe tags, links de grafo, insights e recomendacoes;
- runtime Pydantic AI conectado como provider `pydantic-ai` para julgamento agêntico estruturado;
- camada agêntica conversacional autônoma que coordena resposta, próximos passos e confirmação de missão;
- ingestão multimodal de imagem, PDF, Word, TXT, CSV e Excel com decisão explícita de armazenamento;
- notificacoes de "missao concluida" para nota criada e "ligacao criada" para insights no grafo;
- camada de sincronizacao de agenda com providers plugaveis para Google Calendar/MCP e webhooks genericos;
- modelos de mensagem, tarefa, evento, ideia e auditoria;
- triagem deterministica inicial para `tarefa:`, `evento:` e `ideia:`;
- grafo em memoria para ligar tarefa/evento/ideia a pessoa e projeto;
- indice de calendario com deteccao de conflitos;
- pipeline orquestrando validacao, transcricao, pre-LLM, julgamento LLM, grafo, calendario, sync de agenda, auditoria e resposta;
- app HTTP FastAPI, Dockerfile, docker-compose e guia de deploy VPS;
- identidade visual formal, tokens de marca e ícones PNG em multiplas resoluções;
- testes automatizados cobrindo o comportamento acima.

Ainda nao existe servidor HTTP real recebendo webhooks externos, bridge Baileys rodando em Node, download real de midia, envio de resposta para Telegram/WhatsApp, Whisper rodando localmente ou banco persistente. O Pydantic AI ja esta instalado e conectado; para chamada real via Gemini, configure `LLM_PROVIDER=pydantic-ai`, `PYDANTIC_AI_MODEL=google:gemini-flash-latest` e `GEMINI_API_KEY`.

## Rodar Testes

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m unittest discover -s tests -v
```

## Rodar Triagem Pre-LLM Manualmente

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
.venv/bin/python scripts/run_pre_llm_triage.py "Preciso revisar proposta do Nexus com Ana ate 2026-06-21"
```

## Rodar Ingestao De Arquivo

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
.venv/bin/python scripts/run_ingestion.py /caminho/do/arquivo.pdf --decision ask
```

Decisoes:

- `ask`: pergunta se deve absorver/classificar ou guardar inteiro.
- `absorb`: guarda resumo/classificacao, nao o documento completo.
- `store-full`: registra decisao de guardar documento inteiro.

## Sequencia Pre-LLM

Cada mensagem passa por esta ordem antes do LLM:

1. `sanitize_text`
2. `filter_noise`
3. `deduplicate`
4. `normalize_text`
5. `classify_information_type`
6. `extract_entities`
7. `extract_temporal_signals`
8. `extract_priority`
9. `build_associations`
10. `detect_calendar_conflicts`
11. `detect_prompt_injection`
12. `decide_llm_need`

O resultado carrega `stage_trace`, permitindo auditar por quais etapas a mensagem passou e por que o LLM foi ou nao foi chamado.

## Caminhos Externos

- Telegram: `POST /webhooks/telegram`, adapter `backend/nexus_core/channel_adapters/telegram.py`
- WhatsApp: `POST /webhooks/baileys/whatsapp` recebendo payload da bridge Baileys, adapter `backend/nexus_core/channel_adapters/whatsapp.py`
- Agenda: `backend/nexus_core/calendar_sync/` com Google Calendar MCP/plugin e webhooks genericos

## Exemplo De Entrada MVP

```text
tarefa: revisar proposta Nexus com Ana ate 2026-06-21
evento: call com Ana em 2026-06-20 15:00 por 60min sobre Nexus
ideia: conectar agenda e grafo no Nexus
```

## Arquitetura Alvo

- `nexus_core`: regras de negocio testaveis sem servico externo.
- `adapters/telegram`: webhook, download de audio e envio de resposta.
- `adapters/whatsapp`: bridge Baileys, download de audio e envio de resposta via WhatsApp Web.
- `transcription`: contratos para Whisper large-v3, large-v3-turbo, whisper.cpp, faster-whisper, OpenAI Speech-to-Text ou endpoint compativel.
- `llm`: pacote estruturado com Pydantic AI para Gemini/OpenAI-compatible e adapters futuros para Ollama/Gemma, PH0/Devstral e MiniMax.
- `calendar_sync`: Google Calendar via MCP/plugin, webhooks genericos e outros calendarios.
- `agents`: runtime agêntico conversacional, compatível com futura troca por LangGraph/Agents SDK.
- `storage`: Postgres, pgvector e politica de retencao.
- `workers`: Redis/Celery para audio, lembretes e notificacoes.
- `observability`: logs JSON, audit trail, metricas e tracing.

## Documentos

- Spec consolidada: `docs/superpowers/specs/2026-06-18-nexus-product-spec.md`
- Pipeline explicativo: `docs/architecture/message-processing-pipeline.md`
- Decisão do framework agêntico: `docs/architecture/agent-framework-decision.md`
- Identidade visual: `docs/brand/identity.md`
- Integrações externas: `docs/integrations/external-requirements.md`
- Deploy VPS: `deploy/VPS_DEPLOY.md`
- Segurança: `docs/security/security-model.md`
- Ingestão multimodal: `docs/ingestion/multimodal-ingestion.md`
- Plano MVP: `docs/superpowers/plans/2026-06-18-nexus-mvp.md`
