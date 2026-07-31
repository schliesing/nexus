# Nexus Agent Framework Decision

## Decisao recomendada

O framework recomendado para a primeira versao agêntica real do Nexus e `Pydantic AI`.

Status no codigo:

- dependencia instalada como `pydantic-ai-slim[google,openai,retries]==1.107.0`;
- provider `PydanticAIAgentProvider` implementado em `backend/nexus_core/llm/providers.py`;
- bootstrap conectado em `backend/nexus_api/main.py` via `LLM_PROVIDER=pydantic-ai`;
- Gemini via Pydantic AI usa `PYDANTIC_AI_MODEL=google:gemini-flash-latest`;
- o Nexus aceita `GEMINI_API_KEY` e faz ponte automatica para `GOOGLE_API_KEY`, que e a variavel esperada pelo provider Google do Pydantic AI.

Motivos:

- encaixa naturalmente no backend Python/FastAPI/Pydantic que ja existe;
- trabalha com saidas estruturadas e validacao forte, essencial para classificacao final, grafo, agenda e seguranca;
- suporta varios provedores/modelos, incluindo Gemini, Ollama e provedores customizados;
- tem ferramentas, dependencias tipadas, MCP, human-in-the-loop, avaliacoes, observabilidade e execucao duravel;
- permite evoluir para grafos sem forcar uma arquitetura pesada agora.

## Papel do framework no Nexus

O Pydantic AI deve substituir gradualmente a camada `nexus_core/agents` propria apenas onde fizer sentido:

1. receber o pacote ja mastigado pelo pre-LLM;
2. validar risco de prompt injection e dados sensiveis;
3. produzir resposta final estruturada;
4. decidir se cria nota, tarefa, evento ou insight;
5. acionar ferramentas aprovadas: calendario, grafo, notificacao, busca, memoria;
6. registrar rastreabilidade e custo por chamada.

## Politica de experiencia do usuario

O Nexus nao deve mostrar reasoning, chain-of-thought, `<think>`, trace de pipeline, nomes de etapas internas ou logs tecnicos no WhatsApp/Telegram.

A resposta ao canal deve usar apenas `channel_reply`.

O backend pode manter diagnostico interno para auditoria, observabilidade e testes, mas isso fica separado da mensagem enviada ao usuario.

O indicador de digitação deve ficar ativo por padrao nos adapters de canal. Esse indicador e uma experiencia de interface, nao um vazamento de raciocinio.

## Hermes Agent

Hermes Agent fica como opcao observada, mas nao como base do Nexus agora.

Motivos:

- ate a pesquisa atual, nao encontrei documentacao publica oficial e madura comparavel a Pydantic AI, LangGraph, CrewAI, AutoGen ou OpenAI Agents SDK;
- trabalhos recentes citam Hermes Agent como stack de agente pessoal, mas tambem apontam riscos de agentes sempre ligados com memoria, agenda, ferramentas e execucao no mesmo limite de autoridade;
- para o Nexus, que vai receber WhatsApp/Telegram com conteudo nao confiavel, precisamos de um framework com guardrails, tipagem e observabilidade muito claros.

## Alternativas avaliadas

### LangGraph

Muito forte para workflows longos, estado persistente, human-in-the-loop, memoria e grafo de execucao.

Uso futuro recomendado:

- quando o Nexus tiver varios agentes rodando em paralelo;
- quando houver tarefas longas com retry/resume;
- quando a orquestracao virar mais importante que a classificacao estruturada.

### CrewAI

Bom para times de agentes e flows. Pode ser interessante para crews especializadas, por exemplo:

- agente de agenda;
- agente de memoria;
- agente de documentos;
- agente de recomendacoes.

Nao recomendo como nucleo inicial porque o Nexus precisa primeiro de decisao estruturada, custo baixo e controle fino, nao de um time grande de agentes conversando.

### AutoGen

Forte para multi-agent e pesquisa, mas tende a ser mais pesado para o primeiro runtime conversacional do Nexus.

### OpenAI Agents SDK

Muito bom para handoffs, guardrails, MCP, sessoes e tracing. Fica como opcao excelente se o runtime principal for OpenAI. Como o Nexus precisa Gemini, MiniMax, Ollama/PH0 e modelos locais, Pydantic AI fica mais neutro.

## Fontes consultadas

- Pydantic AI docs: https://pydantic.dev/docs/ai/overview/
- LangGraph docs: https://docs.langchain.com/oss/python/langgraph/overview
- CrewAI docs: https://docs.crewai.com/
- AutoGen docs: https://microsoft.github.io/autogen/stable/
- OpenAI Agents SDK docs: https://openai.github.io/openai-agents-python/
- Sleeper Channels paper: https://arxiv.org/abs/2605.13471
- OpenJarvis paper: https://arxiv.org/abs/2605.17172
