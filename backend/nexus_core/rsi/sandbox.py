"""RSI Fase 0 — sandbox STUB (invariantes #7, #8).

NUNCA executa código dentro do processo/container do Nexus. Na Fase 0 isto é só uma
FILA: pedidos de execução são enfileirados na tabela `sandbox_jobs` para o worker-host
(que ainda será construído, do lado de FORA do container) puxar e rodar isolado
(docker `--network none`). Sem `restrictedpython`, sem `exec`/`eval` — nunca.

Analogia: aqui a gente só ANOTA o pedido num caderninho ("testar esse código"). Quem
faz o teste é o quartinho blindado lá fora. Dentro de casa, nada de acender fósforo.

Modos (NEXUS_SANDBOX_MODE):
- `off` (default): recusa — não enfileira nada. A auto-melhoria que precisa de sandbox
  simplesmente não roda enquanto o worker-host não existir e for validado.
- `docker`: enfileira o job pro worker-host. (O executor real vive no host, não aqui.)
"""

from __future__ import annotations

import os
from typing import Any


def sandbox_mode() -> str:
    return os.getenv("NEXUS_SANDBOX_MODE", "off").strip().lower()


def enqueue_job(
    store: Any,
    *,
    code: str,
    language: str = "python",
    env: dict[str, str] | None = None,
    timeout_sec: int = 30,
    source: str = "worker",
    op: str = "run",
) -> str | None:
    """Enfileira um job de sandbox para o worker-host. NUNCA executa nada.

    Retorna o job_id se enfileirado, ou None se o modo é `off` (recusa segura).
    Levanta ValueError só se o modo for um valor inválido (config errada).
    """
    mode = sandbox_mode()
    if mode == "off":
        return None  # recusa segura: a Fase 0 não tem executor; nada roda
    if mode != "docker":
        raise ValueError(f"NEXUS_SANDBOX_MODE inválido: {mode!r} (use 'off' ou 'docker')")
    return store.enqueue_sandbox_job(
        code=code, language=language, env=env or {}, timeout_sec=timeout_sec, source=source, op=op
    )


def run_in_process(*_args: Any, **_kwargs: Any) -> None:
    """Barreira explícita: executar no processo do Nexus é PROIBIDO (invariante #7)."""
    raise NotImplementedError(
        "Sandbox NUNCA roda dentro do processo/container do Nexus (invariante #7). "
        "Use o worker-host (docker --network none) via enqueue_job."
    )
