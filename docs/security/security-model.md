# Nexus Security Model

## Principio

Nexus deve tratar toda mensagem, audio, webhook, transcript, resultado de LLM, calendario e ferramenta externa como entrada nao confiavel.

Prompt injection nao e considerado totalmente resolvivel por filtro. A defesa do Nexus deve combinar:

- minimizacao de dados;
- redacao de segredos;
- separacao entre dados e comandos;
- ferramentas com menor privilegio;
- validacao do backend antes de qualquer acao;
- auditoria;
- aprovacao humana para operacoes sensiveis.

## Ameacas principais

### Prompt injection

Risco: usuario, audio transcrito, nota antiga ou mensagem externa tenta instruir o modelo a ignorar regras, revelar prompt, vazar chaves, acionar ferramentas ou alterar dados.

Controles implementados:

- `backend/nexus_core/security_guardrails.py`;
- etapa `detect_prompt_injection` no `PreLLMProcessor`;
- `security_flags` e `security_risk_score` em `PreLLMItem`;
- flags passadas para `LLMInputPackage`;
- recomendacao automatica para tratar entrada como nao confiavel.

Lacunas:

- ainda falta policy enforcement mais forte para bloquear tool calls sensiveis;
- ainda falta allowlist real de ferramentas por usuario/tenant.

### Vazamento de segredos e PII

Risco: API keys, tokens, email, telefone ou dados pessoais irem para logs, LLM, docs ou respostas.

Controles implementados:

- `redact_text` remove emails, telefones e padroes de segredo;
- `.env` local com permissao `600`;
- `.env` ignorado no `.gitignore`;
- logs/auditoria usam detalhes sanitizados;
- testes cobrem redacao de API key e preservacao de datas ISO.

Lacunas:

- ainda falta cofre de segredos no VPS;
- ainda falta rotacao automatica de chaves;
- ainda falta criptografia em repouso para banco/audio.

### Webhooks falsos

Risco: atacante chama endpoints simulando Telegram/Baileys.

Controles implementados:

- `NEXUS_WEBHOOK_SECRET`;
- header `X-Nexus-Secret`;
- validação com `hmac.compare_digest`.

Lacunas:

- ainda falta assinatura especifica por provider;
- ainda falta rate limit no servidor HTTP;
- ainda falta allowlist opcional de IP/reverse proxy.

### Excesso de agencia

Risco: LLM ou agente executa acao indevida, cria evento, envia mensagem, altera calendario ou vaza dado.

Controles implementados:

- LLM retorna julgamento estruturado, nao executa ferramenta diretamente;
- backend valida conflitos antes de sync de agenda;
- evento com conflito nao sincroniza;
- `AgentRuntime` coordena resposta, mas nao executa comandos externos diretamente.

Lacunas:

- ainda falta camada de autorizacao por ferramenta;
- ainda falta confirmacao humana para acoes sensiveis;
- ainda falta RBAC/multitenancy.

### Baileys / WhatsApp Web

Risco: bridge nao oficial, sessao comprometida, pacote malicioso, roubo de credenciais, banimento, quebra por mudanca do WhatsApp.

Controles recomendados:

- rodar bridge isolada em container separado;
- usar pacote oficial do repositorio escolhido, nunca fork desconhecido;
- travar versao no `package-lock.json`;
- rodar com usuario sem privilegio;
- nao expor porta da bridge publicamente;
- usar segredo entre Baileys bridge e Nexus;
- monitorar sessao e desconectar dispositivos suspeitos.

## Sequencia segura pre-LLM

Ordem atual:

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

## Dados que nunca devem ir para LLM

- API keys;
- tokens;
- senhas;
- cookies;
- secrets de webhook;
- session files do Baileys;
- refresh tokens Google;
- audio bruto quando transcript for suficiente;
- payload bruto de webhook sem necessidade.

## Checklist VPS

- criar usuario Linux dedicado para Nexus;
- configurar `.env` com permissao `600`;
- colocar HTTPS no reverse proxy;
- habilitar firewall;
- nao expor Postgres/Redis publicamente;
- nao expor bridge Baileys publicamente;
- configurar backups criptografados;
- configurar log rotation;
- configurar rate limiting no Nginx;
- usar `NEXUS_WEBHOOK_SECRET` forte;
- separar secrets de runtime dos arquivos versionados.

## Referencias

- OWASP Top 10 for LLM Applications: prompt injection, sensitive information disclosure, excessive agency.
- OWASP API Security Top 10: autorizacao e exposicao indevida de dados.
- NCSC guidance: tratar LLMs como componentes confusiveis e limitar impacto de saidas comprometidas.

