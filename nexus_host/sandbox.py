"""Sandbox do worker-host — roda a suíte de testes ISOLADA (docker --network none, invariante #7).

Nunca executa código gerado no processo do host: cria uma CÓPIA do backend num diretório temporário,
sobrepõe o arquivo proposto e roda `pytest` dentro de um container SEM REDE. Retorna pass/fail + a
cauda da saída. Se a imagem de sandbox não existir, tenta buildá-la (com rede) uma vez.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config

SANDBOX_IMAGE = "nexus-sandbox:latest"


def ensure_image() -> bool:
    """Garante a imagem de sandbox (Nexus + pytest). Build só se faltar. True se disponível."""
    exists = subprocess.run(
        ["docker", "image", "inspect", SANDBOX_IMAGE],
        capture_output=True, text=True,
    ).returncode == 0
    if exists:
        return True
    proc = subprocess.run(
        ["docker", "build", "-t", SANDBOX_IMAGE, "-f",
         str(config.REPO / "nexus_host" / "Dockerfile.sandbox"),
         "--build-arg", f"BASE={config.SANDBOX_IMAGE}:latest", str(config.REPO / "nexus_host")],
        capture_output=True, text=True, timeout=600,
    )
    return proc.returncode == 0


def run_tests(target_rel: str | None = None, content: str | None = None) -> dict:
    """Roda a suíte num backend isolado. Se `target_rel`/`content` vierem, aplica o arquivo
    proposto ANTES de testar (valida a auto-edição). Retorna {ok, returncode, tail}.

    Isolamento: `docker run --rm --network none` — sem acesso a rede, ao host ou ao banco vivo.
    """
    if not ensure_image():
        return {"ok": False, "returncode": -1, "tail": "sandbox image build failed"}

    tmp = Path(tempfile.mkdtemp(prefix="nexus-sandbox-"))
    try:
        work = tmp / "backend"
        shutil.copytree(config.REPO / "backend", work, dirs_exist_ok=False,
                        ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))
        if target_rel and content is not None:
            target = work / "nexus_core" / target_rel
            if not str(target.resolve()).startswith(str((work / "nexus_core").resolve())):
                return {"ok": False, "returncode": -1, "tail": "target escapes nexus_core"}
            target.write_text(content, encoding="utf-8")
        proc = subprocess.run(
            ["docker", "run", "--rm", "--network", "none",
             "-v", f"{work}:/app", "-w", "/app", SANDBOX_IMAGE,
             "python", "-m", "pytest", "-q", "--no-header"],
            capture_output=True, text=True, timeout=config.SANDBOX_TIMEOUT_SEC,
        )
        out = (proc.stdout + "\n" + proc.stderr).strip()
        tail = "\n".join(out.splitlines()[-12:])
        return {"ok": proc.returncode == 0, "returncode": proc.returncode, "tail": tail}
    except Exception as exc:  # pragma: no cover
        return {"ok": False, "returncode": -1, "tail": f"{type(exc).__name__}: {exc}"}
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
