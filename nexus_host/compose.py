"""Operações docker-compose do worker-host (restart supervisionado + parada do kill-switch)."""

from __future__ import annotations

import subprocess

from . import config


def _compose(*args: str, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["docker", "compose", "--profile", config.COMPOSE_PROFILE, *args],
        cwd=str(config.REPO), capture_output=True, text=True, timeout=timeout,
    )


def rebuild_up() -> bool:
    """Rebuild + recreate (aplica código novo — o código é COPY na imagem). True se ok."""
    return _compose("up", "-d", "--build").returncode == 0


def stop() -> bool:
    """Para os serviços (kill-switch CB-1). True se ok."""
    return _compose("stop", timeout=120).returncode == 0
