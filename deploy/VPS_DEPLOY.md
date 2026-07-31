# Nexus VPS Deploy

## Status

Este pacote agora tem arquivos basicos para subir o backend em VPS com Docker:

- `backend/Dockerfile`
- `docker-compose.yml`
- `backend/requirements.txt`
- `backend/nexus_api/main.py`
- `backend/.env.example`
- `deploy/env.production.example`
- `deploy/nginx/nexus.conf`
- `deploy/systemd/nexus.service`
- `deploy/scripts/preflight.sh`
- `deploy/scripts/package-for-vps.sh`

## Preparar VPS

1. Copiar a pasta `Nexus` para a VPS.
2. Entrar na pasta:

```bash
cd Nexus
```

3. Criar `.env` de producao:

```bash
cp deploy/env.production.example backend/.env
chmod 600 backend/.env
```

4. Editar `backend/.env` e trocar:

```text
NEXUS_WEBHOOK_SECRET=uma-chave-forte
LLM_PROVIDER=pydantic-ai
PYDANTIC_AI_MODEL=google:gemini-flash-latest
GEMINI_API_KEY=sua-chave
```

5. Rodar preflight:

```bash
deploy/scripts/preflight.sh
```

6. Subir:

```bash
docker compose up -d --build
```

7. Testar:

```bash
curl http://127.0.0.1:8010/health
curl http://127.0.0.1:8010/ready
```

## Registro De Porta Na VPS

Em 2026-06-19, o Nexus foi configurado para publicar o backend somente em
`127.0.0.1:8010`, mantendo a porta interna do container em `8000`.

Motivo: `127.0.0.1:8000` ja estava ocupada pelo `chroma.service` existente na
VPS. O Chroma deve permanecer nessa porta; o Nexus nao deve mover nem parar esse
servico para ocupar `8000`.

O Nginx/HTTPS deve encaminhar `nexus.licitatech.online` para
`http://127.0.0.1:8010`.

## Telegram Primeiro, Sem DNS Obrigatorio

Para usar o Nexus primeiro pelo Telegram, o caminho recomendado e polling:

- o container `nexus-telegram-poller` pergunta ao Telegram por novas mensagens;
- o Telegram responde pela API oficial usando `TELEGRAM_BOT_TOKEN`;
- o Nexus processa e o worker envia de volta apenas a resposta de canal;
- nenhum endpoint publico, DNS ou webhook Telegram e necessario para esse modo.

O DNS/HTTPS fica opcional para webhook publico, WhatsApp/Baileys remoto, outras
integracoes externas ou uma interface futura. Ele nao e requisito para conversar
com o bot Telegram via polling.

Para ativar Telegram polling em producao:

```bash
docker compose --profile telegram up -d --build
```

Variaveis relevantes:

```text
TELEGRAM_BOT_TOKEN=token-do-bot
TELEGRAM_ALLOWED_USER_IDS=id-telegram-permitido-opcional
```

## Google Agenda Via MCP

O conector Google Calendar existe no ambiente Codex/MCP. Dentro do container, o
Nexus nao chama ferramentas MCP diretamente; ele emite um payload de despacho
quando `CALENDAR_SYNC_PROVIDER=google-calendar-mcp`.

Variaveis:

```text
CALENDAR_SYNC_PROVIDER=google-calendar-mcp
GOOGLE_CALENDAR_ID=primary
```

Eventos detectados pelo pipeline passam a retornar `calendar_sync` com status
`pending_mcp_dispatch`. Esse payload e a fronteira correta para um bridge
Codex/ORION/Hermes executar `create_event` no MCP do Google Calendar.

## LLM Fallback MiniMax

Gemini/Pydantic AI continua como runtime principal. MiniMax M3 pode ser usado
como fallback automatico:

```text
LLM_PROVIDER=pydantic-ai
LLM_FALLBACK_PROVIDER=minimax
MINIMAX_BASE_URL=https://api.minimax.io/anthropic
MINIMAX_MODEL=MiniMax-M3
MINIMAX_API_KEY=...
```

## Endpoints

- `GET /health`
- `POST /webhooks/telegram`
- `POST /webhooks/baileys/whatsapp`
- `POST /debug/pre-llm`

Todos os webhooks devem enviar header:

```text
X-Nexus-Secret: valor-do-NEXUS_WEBHOOK_SECRET
```

## Ainda pendente para producao real

- `TELEGRAM_BOT_TOKEN` real para subir o worker `nexus-telegram-poller`.
- Whisper real instalado/configurado dentro do container, com o modelo `large-v3-turbo` baixado.
- Download real de audio Telegram/Baileys no modo webhook; o polling Telegram ja baixa audio antes de chamar o pipeline.
- HTTPS/reverse proxy no dominio final apenas se for usar webhook publico ou integracoes externas.
- Bridge Codex/ORION/Hermes para executar no MCP os payloads `pending_mcp_dispatch` do Google Agenda.
- Bridge Baileys rodando em Node e enviando payload para `/webhooks/baileys/whatsapp`.
- Banco persistente.
- Google Calendar autenticado.

## Observacao

Este deploy sobe o backend, os endpoints e o runtime Pydantic AI quando as variaveis de LLM estao configuradas. Ele nao cria automaticamente a bridge Baileys nem autentica Google Calendar.
