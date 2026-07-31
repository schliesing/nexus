# Nexus Product Spec

## Nome

**Nexus** e o nome de trabalho oficial.

O nome comunica conexao, memoria, agenda, decisoes e relacoes entre ideias. Ele substitui as opcoes anteriores discutidas durante a exploracao visual.

## Visao

Nexus e um assistente pessoal operando principalmente dentro do Telegram e, depois, WhatsApp. A pessoa fala ou escreve naturalmente. O sistema entende tarefas, compromissos, ideias, pessoas, projetos e lembretes, cruza agenda e contexto, e responde em linguagem natural.

O produto nao e apenas um chatbot. Ele deve construir uma camada de inteligencia pessoal:

- transformar audio e texto em fatos estruturados;
- detectar tarefas, eventos, lembretes e compromissos;
- evitar conflito de agenda;
- ligar ideias relacionadas em um grafo;
- lembrar contexto relevante;
- sugerir proximas acoes;
- notificar pelo proprio canal de conversa.

## Canais

### Telegram primeiro

Telegram e a interface inicial porque permite bot, webhook, mensagens, audio/voice notes e resposta automatizada com menor atrito operacional.

Caminho interno:

- `POST /webhooks/telegram`;
- adapter `backend/nexus_core/channel_adapters/telegram.py`;
- texto vira `InboundMessage.text`;
- voz vira `InboundMessage.audio_url = telegram://file/<file_id>`.

### WhatsApp depois

WhatsApp entra via bridge Baileys local em Node/TypeScript, nao via WhatsApp Cloud API.

Caminho interno:

- `POST /webhooks/baileys/whatsapp`;
- adapter `backend/nexus_core/channel_adapters/whatsapp.py`;
- evento Baileys `messages.upsert`;
- texto vira `InboundMessage.text`;
- audio vira `InboundMessage.audio_url`, preferencialmente apontando para caminho local ja baixado pela bridge.

Baileys, whatsapp-web.js, WPPConnect e Venom sao opcoes nao oficiais baseadas em WhatsApp Web. Baileys fica como default inicial; alternativas so devem ser implementadas como providers adicionais apos pesquisa e comparacao.

## Entrada

Nexus recebe:

- mensagens de texto;
- audios curtos ou longos;
- ideias soltas;
- compromissos;
- prazos;
- pedidos de lembrete;
- atualizacoes de projeto;
- alteracoes de agenda.

Audios passam por uma camada de transcricao no padrao Whisper. A primeira versao deixa o provedor plugavel: Whisper large-v3, Whisper large-v3-turbo, faster-whisper, whisper.cpp, OpenAI Speech-to-Text, ou outro backend compativel.

Microsoft Edge TTS pode ser usado no futuro para resposta em voz, mas ele e TTS, nao STT. Para entender audio, Nexus deve usar uma camada STT como Whisper ou equivalente.

## Pipeline

1. O canal recebe uma mensagem ou audio.
2. O webhook valida segredo, assinatura e idempotencia.
3. O evento bruto e salvo para auditoria.
4. O normalizador converte Telegram/WhatsApp em um formato interno unico.
5. Se houver audio, o transcritor gera texto e metadados.
6. A triagem extrai sinais deterministas: datas, horarios, intencao, urgencia, projetos, pessoas.
7. A camada pre-LLM filtra ruido, remove duplicatas, classifica tipo de informacao, cria associacoes e detecta conflitos.
8. O LLM julga somente quando necessario e retorna JSON estruturado.
9. O validador do backend confere a decisao do LLM antes de executar.
10. O grafo cria ou liga entidades: pessoa, projeto, tarefa, evento, topico, ideia.
11. O calendario verifica conflitos.
12. O scheduler agenda lembretes e notificacoes.
13. A resposta em linguagem natural volta pelo canal.

## Camada pre-LLM

Antes de qualquer chamada a LLM, Nexus deve tentar resolver o maximo possivel com scripts Python deterministicos:

- `filters.py`: filtra mensagens de baixo sinal e duplicatas.
- `normalizer.py`: normaliza texto e gera versao segura para logs.
- `classifiers.py`: classifica tarefa, lembrete, evento, ideia, update de projeto, pergunta, nota de contato ou desconhecido.
- `extractors.py`: extrai pessoas, projetos, datas, horarios, duracao e prioridade.
- `associations.py`: cria ligacoes candidatas para o grafo.
- `conflicts.py`: monta eventos candidatos e detecta conflitos de calendario.
- `processor.py`: orquestra tudo e marca `needs_llm` somente quando a confianca deterministica for baixa ou o caso exigir julgamento semantico.

Essa camada reduz custo de tokens, aumenta previsibilidade e evita entregar ao LLM decisoes que o backend consegue resolver de forma segura.

A sequencia auditavel de etapas pre-LLM e:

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
11. `decide_llm_need`

Cada `PreLLMItem` deve carregar `stage_trace` para observabilidade e auditoria de tokens.

## Camada de voz e transcricao

O fluxo de audio deve preservar o maximo de detalhe util:

- `TranscriptionRequest`: carrega audio, canal, usuario, idioma esperado e contexto da mensagem.
- `TranscriptionResult`: retorna texto, idioma, confianca, provider, modelo, duracao e segmentos temporais.
- `VoiceTranscriptionService`: decide se a mensagem precisa de STT, chama o provider e gera uma mensagem com transcript.
- `LocalWhisperCommandProvider`: adaptador para um comando local compatvel com Whisper.

Depois da transcricao, o texto resultante entra no mesmo pipeline pre-LLM: filtros, classificacao, extracao, associacao, conflito, julgamento LLM e grafo.

## Camada LLM e grafo inteligente

A camada LLM recebe um pacote ja mastigado:

- texto sanitizado;
- tipo classificado;
- confianca;
- entidades;
- datas e horarios;
- associacoes candidatas;
- conflitos;
- snapshot do grafo.

Ela retorna julgamento estruturado com:

- intencao principal;
- resumo;
- tags;
- propostas de links no grafo;
- recomendacoes;
- decisao sobre notificar o usuario;
- indicacao se precisa de LLM externo/local mais forte.

O LLM nao deve executar acoes diretamente. Ele propoe estrutura; o backend valida, persiste e aplica.

## Grafo de inteligencia

O grafo conecta:

- tarefas a projetos;
- eventos a pessoas;
- ideias a topicos;
- audios a transcripts;
- compromissos a agenda;
- lembretes a tarefas;
- decisoes de LLM aos eventos que as motivaram.

O grafo deve responder perguntas como:

- "O que eu prometi para essa pessoa?"
- "Tem conflito de horario?"
- "Que ideias parecidas eu ja falei?"
- "Qual e o proximo passo desse projeto?"
- "Quais compromissos estao conectados a esse assunto?"

## Agenda e conflitos

Todo evento com janela de tempo deve passar por deteccao de conflito antes de ser confirmado. Quando houver conflito, Nexus deve responder com alternativas em vez de sobrescrever silenciosamente.

Eventos confirmados, sem conflito, devem passar pela camada `calendar_sync`, que suporta:

- Google Calendar via MCP/plugin;
- webhooks genericos para outros calendarios;
- providers futuros para Microsoft Outlook, CalDAV, Notion Calendar ou ferramentas de organizacao.

O nucleo nao deve chamar agenda externa diretamente durante testes. Ele deve produzir payload estruturado e delegar ao provider configurado.

## LLMs

O sistema deve suportar provedores plugaveis:

- local via Ollama, incluindo Gemma 4 12B Unified;
- local via PH0/MLX, incluindo Devstral 24B;
- remoto via Gemini API;
- futuro OpenAI ou outros provedores.

O LLM nao executa acoes diretamente. Ele propoe uma decisao estruturada. O backend valida e executa.

## Camada agêntica

Nexus deve operar com postura agêntica conversacional:

- ler o resultado do pipeline;
- revisar trace pre-LLM;
- revisar julgamento LLM;
- decidir resposta ao usuario;
- confirmar missoes concluidas;
- expor ligacoes e padroes;
- sugerir proxima acao.

A implementacao inicial usa `backend/nexus_core/agents/AgentRuntime`, com fronteira limpa para substituir ou ampliar por LangGraph, OpenAI Agents SDK ou outro framework de orquestracao.

## Observabilidade

Desde a primeira versao:

- logs JSON;
- `request_id` por requisicao;
- mascaramento de PII e segredos;
- eventos de auditoria;
- metricas de pipeline;
- trilha de decisao do LLM;
- health check;
- erros com contexto operacional sem vazar segredo.

## Seguranca

Requisitos iniciais:

- validacao de segredo nos webhooks;
- idempotencia por evento;
- tokens somente via variavel de ambiente;
- nunca logar API keys;
- redacao de telefone, email e tokens em logs;
- separacao por usuario/tenant no modelo de dados;
- validacao rigorosa de JSON vindo de LLM;
- audio e payload bruto com politica de retencao configuravel.

## Identidade visual

Direcao aprovada:

- nome: Nexus;
- marca visual: quatro esferas conectadas por linhas, formando uma estrutura de inteligencia;
- animacao: as esferas surgem, se conectam, giram levemente em 3D e estabilizam como logo;
- estilo: sofisticado, operator premium, menos infantil, menos SaaS generico.
- paleta formal em `assets/brand/tokens.json` e `assets/brand/tokens.css`;
- identidade documentada em `docs/brand/identity.md`;
- icones em `assets/icons/`.

Ativos ja explorados:

- direcao visual em `.superpowers/brainstorm/59296-1781824911/content/brand-and-architecture-v1.html`;
- storyboard de movimento em `.superpowers/brainstorm/59296-1781824911/content/logo-motion-storyboard-v1.html`;
- imagem 3D gerada das quatro esferas conectadas.

## MVP tecnico

O primeiro MVP funcional deve entregar:

- backend Python;
- ingestao normalizada de mensagens;
- suporte inicial a Telegram;
- contratos para WhatsApp, transcricao, LLM e notificacao;
- triagem deterministica inicial;
- criacao de tarefas/eventos/lembretes;
- grafo em memoria no primeiro passo, migravel para Postgres/pgvector;
- deteccao de conflito de agenda;
- logs JSON com redacao;
- testes automatizados.
