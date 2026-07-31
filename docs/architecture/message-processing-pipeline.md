# Nexus Message Processing Pipeline

## Objetivo

Este documento explica como uma mensagem entra no Nexus, como ela e transformada em informacao estruturada, quando o LLM e chamado e onde os conectores externos entram.

## Caminhos externos planejados

### Telegram

- Webhook HTTP: `POST /webhooks/telegram`
- Adapter interno: `backend/nexus_core/channel_adapters/telegram.py`
- Texto: `payload.message.text`
- Voz: `payload.message.voice.file_id`
- Audio simbolico interno: `telegram://file/<file_id>`
- Proxima etapa externa: chamar `getFile` e baixar `https://api.telegram.org/file/bot<TOKEN>/<file_path>`.

### WhatsApp via Baileys

- Bridge local Node/TypeScript: Baileys
- Recebimento de mensagens: `POST /webhooks/baileys/whatsapp`
- Adapter interno: `backend/nexus_core/channel_adapters/whatsapp.py`
- Evento esperado: `messages.upsert`
- Texto: `message.conversation` ou `message.extendedTextMessage.text`
- Audio: `message.audioMessage`
- Audio interno: `media.local_path` quando a bridge ja baixou o arquivo, ou `baileys://message/<id>/audio`
- Proxima etapa externa: bridge Baileys baixa a midia e envia o caminho local ao backend.

### Alternativas WhatsApp pesquisadas

- `whatsapp-web.js`: biblioteca Node.js sobre WhatsApp Web, usa Puppeteer/Chrome. E popular e madura, mas mais pesada operacionalmente.
- `WPPConnect` / `Venom`: alternativas open-source para WhatsApp Web, tambem nao oficiais.
- Decisao atual: manter Baileys como default por ser mais leve via WebSocket e implementar outros conectores apenas como providers adicionais se houver ganho real.

Todos esses caminhos sao nao oficiais e podem violar regras/limites do WhatsApp. Para producao comercial regulada, a API oficial continua sendo a opcao mais segura.

## Fluxo ponta a ponta

```mermaid
flowchart TD
    A["Telegram / WhatsApp webhook"] --> B["Channel adapter"]
    B --> C["InboundMessage"]
    C --> D{"Tem audio sem texto?"}
    D -- "sim" --> E["VoiceTranscriptionService"]
    E --> F["TranscriptionProvider<br/>Whisper large-v3 / turbo / local / API"]
    F --> G["Mensagem com transcript"]
    D -- "nao" --> H["Mensagem textual"]
    G --> I["PreLLMProcessor"]
    H --> I
    I --> I1["sanitize_text"]
    I1 --> I2["filter_noise"]
    I2 --> I3["deduplicate"]
    I3 --> I4["normalize_text"]
    I4 --> I5["classify_information_type"]
    I5 --> I6["extract_entities"]
    I6 --> I7["extract_temporal_signals"]
    I7 --> I8["extract_priority"]
    I8 --> I9["build_associations"]
    I9 --> I10["detect_calendar_conflicts"]
    I10 --> I11["detect_prompt_injection"]
    I11 --> I12["decide_llm_need"]
    I12 --> J["LLMInputPackage mastigado"]
    J --> K["LLMDecisionEngine"]
    K --> L["Tags, links de grafo, recomendacoes"]
    L --> M["NexusPipeline aplica regras"]
    M --> N{"Evento com conflito?"}
    N -- "sim" --> O["Responder conflito e nao sincronizar agenda"]
    N -- "nao" --> P["Persistir no CalendarIndex"]
    P --> Q["CalendarSyncService"]
    Q --> R["Google Calendar MCP / webhook generico / outro calendario"]
    M --> S["IntelligenceGraph"]
    S --> U["Note notifications<br/>missao concluida / ligacoes / insights"]
    U --> T["Resposta natural ao usuario"]
```

## Sequencia pre-LLM obrigatoria

Cada mensagem deve carregar `stage_trace` com esta ordem:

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

## O que o LLM recebe

O LLM nao recebe o payload cru. Ele recebe um pacote estruturado:

- `message_id`
- texto sanitizado
- tipo primario classificado
- confianca
- `needs_external_llm`
- entidades detectadas
- datas/horarios/duracao
- associacoes candidatas
- conflitos
- snapshot do grafo
- flags de seguranca
- score de risco

## O que o LLM devolve

O LLM devolve uma decisao estruturada:

- intencao principal;
- resumo;
- tags;
- propostas de links no grafo;
- recomendacoes;
- se deve notificar o usuario;
- se precisa de LLM externo/local mais forte;
- racional de decisao.

## Resposta de nota e insights

Quando uma nota/ideia e criada, Nexus gera uma notificacao de "Missao concluida" contendo:

- confirmacao de nota criada;
- classificacao;
- confianca;
- resumo;
- tags;
- pessoas e projetos detectados;
- recomendacoes.

Quando uma nota estabelece ligacao com outro ponto do grafo, Nexus tambem gera uma notificacao de "Ligacao criada" explicando:

- qual ponto foi ligado a qual outro ponto;
- qual relacao foi usada;
- qual observacao foi feita;
- que padrao de rotina, sequencia, costume ou organizacao pode estar surgindo.

## Agenda

Eventos so sao enviados para agenda externa depois de:

1. parsing do canal;
2. transcricao, se necessario;
3. triagem pre-LLM;
4. deteccao de conflito;
5. julgamento estruturado;
6. confirmacao de que nao existe conflito.

Se houver conflito, `CalendarSyncService` nao e chamado.

## Estado atual

Implementado e testado:

- adapters de payload para Telegram e WhatsApp;
- WhatsApp via Baileys `messages.upsert`;
- transcricao plugavel;
- pre-LLM com `stage_trace`;
- LLM estruturado;
- recibos de nota criada e insights de ligacao;
- grafo em memoria;
- sync de agenda plugavel;
- testes automatizados.

Ainda pendente:

- servidor HTTP real com endpoints `POST /webhooks/telegram` e `POST /webhooks/baileys/whatsapp`;
- bridge Baileys real em Node enviando payloads ao backend;
- download real de audio do Telegram e Baileys;
- STT real local/API;
- envio real de resposta para Telegram/WhatsApp;
- autenticacao real Google Calendar/MCP;
- persistencia Postgres/pgvector.
