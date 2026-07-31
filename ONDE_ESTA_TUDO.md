# Onde Esta Tudo - Nexus

Esta pasta e a copia organizada do projeto Nexus na Area de Trabalho.

## Local

`/Users/rafaelschliesing/Desktop/Nexus`

## Principais arquivos

- `README.md`: explicacao geral do projeto, estado atual e comandos.
- `docs/architecture/message-processing-pipeline.md`: pipeline explicativo de processamento de mensagens.
- `docs/architecture/agent-framework-decision.md`: decisao recomendada para o framework agêntico do Nexus.
- `docs/brand/identity.md`: identidade visual, paleta, tipografia e uso da marca.
- `docs/integrations/external-requirements.md`: lista de plugins, APIs, MCPs, conectores e variaveis externas.
- `docs/security/security-model.md`: modelo de ameacas, guardrails e checklist de seguranca.
- `docs/ingestion/multimodal-ingestion.md`: ingestao de imagem, PDF, Word, TXT e Excel.
- `deploy/VPS_DEPLOY.md`: guia de deploy em VPS com Docker.
- `docs/superpowers/specs/2026-06-18-nexus-product-spec.md`: especificacao consolidada do produto.
- `docs/superpowers/plans/2026-06-18-nexus-mvp.md`: plano de implementacao do MVP.
- `backend/nexus_core/`: codigo Python do nucleo do Nexus.
- `backend/nexus_core/channel_adapters/`: adapters de payload para Telegram e WhatsApp via Baileys.
- `backend/nexus_core/agents/`: runtime agêntico conversacional autônomo.
- `backend/nexus_core/ingestion/`: ingestao multimodal, classificacao e decisao de armazenamento.
- `backend/nexus_core/transcription/`: estrutura de transcricao de voz com provider plugavel para Whisper/local/API.
- `backend/nexus_core/pre_llm/`: scripts Python de filtragem, classificacao, extracao, associacao e conflito antes do LLM.
- `backend/nexus_core/llm/`: camada de julgamento estruturado para tags, links de grafo, insights e recomendacoes.
- `backend/nexus_core/calendar_sync/`: providers plugaveis para enviar eventos confirmados ao Google Calendar/MCP ou outros calendarios.
- `backend/scripts/run_pre_llm_triage.py`: script de linha de comando para testar triagem pre-LLM manualmente.
- `backend/scripts/run_ingestion.py`: script para classificar imagem/documento e perguntar decisao de armazenamento.
- `backend/tests/test_nexus_core.py`: testes automatizados do nucleo.
- `backend/tests/test_channel_adapters.py`: testes dos adapters Telegram/WhatsApp.
- `backend/tests/test_agent_runtime.py`: testes da camada agêntica.
- `backend/tests/test_pre_llm.py`: testes automatizados da camada pre-LLM.
- `backend/tests/test_voice_llm_pipeline.py`: testes de voz transcrita entrando no pipeline e julgamento LLM estruturado.
- `backend/tests/test_triage_sequence_calendar_sync.py`: testes da sequencia pre-LLM e sincronizacao de agenda.
- `backend/.env.example`: variaveis de ambiente previstas para Telegram, WhatsApp, Whisper, Ollama, PH0, Gemini, Postgres e Redis.
- `backend/.venv/`: ambiente Python 3.12 local com FastAPI, parsers reais e Pydantic AI instalado; esta pasta fica ignorada no git.

## Paginas visuais

- `.superpowers/brainstorm/59296-1781824911/content/brand-and-architecture-v1.html`
- `.superpowers/brainstorm/59296-1781824911/content/logo-motion-storyboard-v1.html`
- `.superpowers/brainstorm/59296-1781824911/content/decision-board-v1.html`

## Imagem gerada

- `assets/generated-images/nexus-4-spheres.png`
- `assets/icons/nexus-icon-1024.png`
- `assets/icons/nexus-icon-512.png`
- `assets/icons/nexus-icon-256.png`
- `assets/icons/nexus-icon-128.png`

## Rodar testes

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
.venv/bin/python -m unittest discover -s tests -v
```

## Testar triagem pre-LLM

```bash
cd /Users/rafaelschliesing/Desktop/Nexus/backend
.venv/bin/python scripts/run_pre_llm_triage.py "Me lembra amanha as 09:00 de ligar para Ana sobre Nexus"
```

## Observacao honesta

Este pacote ja contem codigo funcional do nucleo do Nexus, adapter Baileys, transcricao plugavel, pre-LLM, julgamento LLM estruturado com Pydantic AI conectado por `LLM_PROVIDER=pydantic-ai`, camada agêntica, notificacoes de nota/insight, sync de calendario plugavel, deploy basico para VPS, identidade visual e icon set. Ele ainda nao contem bridge Baileys rodando, Whisper instalado/rodando localmente, Google Calendar autenticado ou banco persistente.
