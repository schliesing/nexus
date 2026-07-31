# Nexus External Requirements

## Objetivo

Este arquivo lista tudo que fica fora do codigo Python principal do Nexus e precisa ser instalado, conectado, autenticado ou configurado para uma operacao real.

## Canais

### Telegram

- Tipo: Bot API oficial.
- Necessario:
  - `TELEGRAM_BOT_TOKEN`;
  - webhook apontando para `POST /webhooks/telegram`;
  - download real de audio via `getFile`;
  - envio real de resposta ao chat.
- Status no Nexus:
  - adapter de payload implementado;
  - endpoint FastAPI criado;
  - token e envio real pendentes.

### WhatsApp via Baileys

- Tipo: bridge local Node/TypeScript usando WhatsApp Web.
- Necessario:
  - processo Node rodando Baileys;
  - QR/login de sessao;
  - envio de `messages.upsert` para `POST /webhooks/baileys/whatsapp`;
  - download local de audio e envio do caminho ao backend;
  - envio real de respostas ao usuario.
- Status no Nexus:
  - adapter Baileys implementado;
  - endpoint FastAPI criado;
  - bridge Node ainda pendente.
- Observacao:
  - Baileys nao e API oficial do WhatsApp.
  - Alternativas pesquisadas: `whatsapp-web.js`, `WPPConnect`, `Venom`.
  - `whatsapp-web.js` parece maduro, mas usa Puppeteer/Chrome e tende a ser mais pesado que Baileys.

## Voz / STT

- Preferencia:
  - Whisper large-v3;
  - Whisper large-v3-turbo;
  - faster-whisper;
  - whisper.cpp;
  - endpoint STT local/API.
- Variaveis:
  - `STT_PROVIDER`;
  - `LOCAL_WHISPER_COMMAND`;
  - `LOCAL_WHISPER_MODEL`;
  - `LOCAL_WHISPER_LANGUAGE`;
  - `LOCAL_WHISPER_ENDPOINT`.
- Status:
  - contrato e provider plugavel implementados;
  - modelo real ainda pendente.

## Parsers reais de documentos e imagens

### PDF

- Biblioteca: `pypdf==4.3.1`.
- Uso: extrair texto de PDFs simples/localmente.
- Status:
  - dependencia adicionada em `backend/requirements.txt`;
  - parser integrado em `nexus_core/ingestion/extractors.py`;
  - instalado no ambiente local `backend/venv`;
  - coberto por teste automatizado de fallback em PDF invalido.

### Word

- Biblioteca: `python-docx==1.1.2`.
- Uso: extrair paragrafos de `.docx`.
- Status:
  - dependencia adicionada;
  - parser integrado;
  - instalado no ambiente local `backend/venv`;
  - teste com DOCX real.

### Excel

- Biblioteca: `openpyxl==3.1.5`.
- Uso: ler celulas de `.xlsx`.
- Status:
  - dependencia adicionada;
  - parser integrado;
  - instalado no ambiente local `backend/venv`;
  - teste com XLSX real.

### CSV/TXT

- Biblioteca: stdlib Python.
- Uso: leitura local.
- Status:
  - implementado.

### Imagem

- Biblioteca: `pillow==10.4.0`.
- Uso: metadata local, dimensoes, modo de cor.
- Status:
  - dependencia adicionada;
  - metadata integrada;
  - instalado no ambiente local `backend/venv`;
  - teste com imagem real.
- Ainda pendente:
  - OCR;
  - modelo de visao para descricao semantica.

## LLMs

## Framework agêntico

### Recomendado: Pydantic AI

- Uso previsto: runtime conversacional agêntico para receber o pacote pre-LLM, validar saida estruturada, acionar ferramentas aprovadas e gerar resposta final.
- Motivo:
  - combina com FastAPI/Pydantic;
  - suporta provedores variados;
  - tem saidas estruturadas, ferramentas, MCP, human-in-the-loop, observabilidade e avaliacoes.
- Status:
  - decisao documentada em `docs/architecture/agent-framework-decision.md`;
  - dependencia instalada como `pydantic-ai-slim[google,openai,retries]==1.107.0`;
  - adapter `PydanticAIAgentProvider` implementado;
  - conectado ao bootstrap FastAPI via `LLM_PROVIDER=pydantic-ai`.
- Variaveis:
  - `LLM_PROVIDER=pydantic-ai`;
  - `PYDANTIC_AI_MODEL=google:gemini-flash-latest`;
  - `PYDANTIC_AI_API_KEY_ENV=GEMINI_API_KEY`;
  - `GEMINI_API_KEY`.

### Observado: Hermes Agent

- Preferencia inicial do usuario.
- Status:
  - mantido em observacao;
  - nao recomendado como nucleo inicial sem documentacao publica estavel e revisao de seguranca.

### Futuros complementos

- LangGraph: para workflows longos, estado persistente e grafo de execucao.
- CrewAI: para times de agentes especializados.
- OpenAI Agents SDK: se o runtime principal virar OpenAI.

### MiniMax M3

- Uso previsto: LLM remoto pelo Token Plan.
- Variaveis:
  - `LLM_PROVIDER=minimax`;
  - `MINIMAX_API_KEY`;
  - `MINIMAX_BASE_URL`;
  - `MINIMAX_MODEL=minimax-m3`.
- Status:
  - registrado no `.env`, `.env.example` e `load_llm_provider_config`;
  - chamada HTTP real ainda pendente.

### Gemini Flash

- Uso previsto: LLM remoto com chave Gemini API.
- Variaveis:
  - `LLM_PROVIDER=pydantic-ai`;
  - `PYDANTIC_AI_MODEL=google:gemini-flash-latest`;
  - `GEMINI_API_KEY`;
  - `GEMINI_MODEL=gemini-flash-latest`.
- Observacao:
  - o nome exato do modelo pode mudar no Google AI Studio/API.
  - manter `GEMINI_MODEL` configuravel evita travar no codigo.
- Status:
  - registrado no `.env`, `.env.example` e `load_llm_provider_config`;
  - chamada real acontece pelo Pydantic AI quando `LLM_PROVIDER=pydantic-ai` e a chave esta configurada.

### Locais

- Ollama:
  - `LLM_PROVIDER=ollama`;
  - `OLLAMA_BASE_URL`;
  - `OLLAMA_MODEL=gemma4:12b-mlx`.
- PH0/MLX:
  - `LLM_PROVIDER=ph0`;
  - `PH0_BASE_URL`;
  - `PH0_MODEL=Devstral 24B`.

## Agenda / MCP

### Google Calendar

- Tipo: MCP/plugin ou provider autenticado.
- Necessario:
  - login/OAuth do Google Calendar;
  - calendar id;
  - provider real chamando ferramenta MCP/plugin;
  - politica de conflito antes de criar evento.
- Variaveis:
  - `GOOGLE_CALENDAR_PROVIDER=mcp`;
  - `GOOGLE_CALENDAR_ID=primary`.
- Status:
  - camada `calendar_sync` implementada;
  - provider MCP real ainda pendente.

## Infra VPS

- Docker;
- Docker Compose;
- reverse proxy HTTPS;
- dominio/subdominio;
- `.env` configurado;
- logs;
- persistencia.

Arquivos existentes:

- `backend/Dockerfile`;
- `docker-compose.yml`;
- `deploy/VPS_DEPLOY.md`;
- `deploy/nginx/nexus.conf`;
- `deploy/systemd/nexus.service`.

## Banco e fila

- Postgres/pgvector:
  - `DATABASE_URL`;
  - pendente.
- Redis:
  - `REDIS_URL`;
  - pendente para workers de audio, notificacao e lembrete.
