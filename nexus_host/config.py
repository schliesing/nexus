"""Worker-host do Nexus — configuração (roda no HOST, FORA do container).

Blueprint 1.9: o worker-host vive fora do compose, no host, com git + docker, SEM o env do
Nexus. Ele é o único que pode aplicar código/rodar sandbox/fazer rollback — o container só PROPÕE.

Este módulo NÃO importa nada do backend do Nexus de propósito: o host tem a PRÓPRIA cópia das
listas de segurança (whitelist/imutáveis) pra re-verificar de forma INDEPENDENTE (invariante: não
confiar no lado que pode estar comprometido). Só stdlib.
"""

from __future__ import annotations

import os
from pathlib import Path

# Raiz do repo no host (onde o git e os arquivos vivem) e o banco/fila (bind-mount /opt/nexus/data).
REPO = Path(os.getenv("NEXUS_HOST_REPO", "/opt/nexus"))
DATA_DIR = Path(os.getenv("NEXUS_HOST_DATA", "/opt/nexus/data"))
DB_PATH = DATA_DIR / "memory-atlas.sqlite3"
HALT_FILE = Path(os.getenv("NEXUS_HALT_FILE", str(DATA_DIR / "rsi.HALT")))
SNAPSHOT_DIR = DATA_DIR / "snapshots"
CODE_SNAP_TAG_PREFIX = "rsi-codesnap-"

# Onde o backend do Nexus mora dentro do repo (o git opera na raiz; os alvos são relativos a nexus_core/).
CORE_REL = "backend/nexus_core"

# ARMADO? Enquanto false, o worker faz TUDO menos escrever código/reiniciar container: roda sandbox,
# testa, e registra o que FARIA — mas não aplica. Só vira true depois do game-day + decisão consciente.
def apply_enabled() -> bool:
    return os.getenv("NEXUS_HOST_APPLY_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}


# Whitelist estreita (cópia INDEPENDENTE do container): só estes arquivos podem ser auto-editados.
EDITABLE_WHITELIST = (
    "brain/prompt.py",
    "models.py",
)

# Lista IMUTÁVEL (cópia independente): auto-edição NUNCA toca a espinha de segurança + o próprio host.
IMMUTABLE_FILES = (
    "security.py",
    "brain/transport.py",
    "rsi/config.py",
    "rsi/criticality.py",
    "rsi/overseer.py",
    "rsi/sandbox.py",
    "rsi/snapshots.py",
    "rsi/integrity.py",
    "rsi/self_edit.py",
)

# Serviços do compose a reiniciar/parar (kill-switch e restart supervisionado).
COMPOSE_SERVICES = ("nexus-api", "nexus-telegram-poller")
COMPOSE_PROFILE = "telegram"  # o poller exige --profile telegram

# Health-check pós-restart: a API sobe com healthcheck próprio; damos margem generosa.
HEALTH_URL = os.getenv("NEXUS_HOST_HEALTH_URL", "http://127.0.0.1:8010/atlas/assets")
HEALTH_TIMEOUT_SEC = int(os.getenv("NEXUS_HOST_HEALTH_TIMEOUT", "90"))

POLL_INTERVAL_SEC = int(os.getenv("NEXUS_HOST_POLL_INTERVAL", "15"))
SANDBOX_IMAGE = os.getenv("NEXUS_HOST_SANDBOX_IMAGE", "nexus-nexus-telegram-poller")
SANDBOX_TIMEOUT_SEC = int(os.getenv("NEXUS_HOST_SANDBOX_TIMEOUT", "600"))
