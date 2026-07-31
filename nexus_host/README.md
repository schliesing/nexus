# nexus_host — worker-host do RSI (Fase C)

A peça que faltava pra auto-melhoria: roda **no HOST**, fora do container, com git + docker.
O container do Nexus só **PROPÕE** (enfileira em `sandbox_jobs` / `self_edit_proposals`); só o
worker-host **APLICA** — com sandbox isolado, snapshot, health-check e rollback automático.

## Fluxo de uma auto-edição
1. Nexus (container) gera proposta → `self_edit_proposals` (status `pending`).
2. Poller anuncia ao Rafa no Telegram (botões ✅/❌). Aprovar exige HMAC do Maestro → `approved`.
3. worker-host pega a `approved`, re-verifica TUDO (whitelist/imutável/ast_scan/hash), testa no
   **sandbox `--network none`** com o conteúdo aplicado.
4. **DESARMADO** (`NEXUS_HOST_APPLY_ENABLED=false`, default): para aqui, registra "dry-run OK".
5. **ARMADO**: `snapshot de código (git tag)` → escreve o arquivo → `rebuild+restart` →
   `health-check`. Saudável ⇒ `applied`. Não saudável ⇒ **rollback automático (CB-7)** pro
   snapshot → rebuild → `rolled_back` + alerta crítico.

## Salvaguardas (nunca violadas)
- Só edita a **whitelist estreita** (`brain/prompt.py`, `models.py`); **nunca** a lista imutável.
- Re-verificação **independente** no host (não confia no container).
- **Nunca** `git push`/`fetch`/`remote` — só tags/checkouts locais.
- Sandbox **sem rede**, em cópia temporária do backend — nunca no processo do host.
- **Kill-switch**: `touch /opt/nexus/data/rsi.HALT` ⇒ o watchdog PARA os containers no próximo tick.

## Operar
```bash
# instalar o serviço (uma vez)
sudo cp /opt/nexus/nexus_host/nexus-host.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now nexus-host

# ver estado / logs
systemctl status nexus-host
journalctl -u nexus-host -f

# ARMAR (só depois do game-day de rollback provado):
sudo systemctl edit nexus-host   # setar Environment=NEXUS_HOST_APPLY_ENABLED=true
sudo systemctl restart nexus-host

# PARADA DE EMERGÊNCIA:
touch /opt/nexus/data/rsi.HALT    # worker para os containers; remover o arquivo pra religar
```

## Rodar o game-day (prova de rollback) sem systemd
```bash
cd /opt/nexus && python3 -m nexus_host.gameday
```
