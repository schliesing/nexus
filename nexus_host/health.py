"""Health-check pós-restart (CB-7): se o Nexus não voltar saudável, o apply faz rollback."""

from __future__ import annotations

import subprocess
import time

from . import config


def _container_state(name: str) -> tuple[str, str]:
    """(status, health) do container. health='' se não tem healthcheck."""
    out = subprocess.run(
        ["docker", "inspect", "--format", "{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{end}}", name],
        capture_output=True, text=True,
    )
    if out.returncode != 0:
        return ("missing", "")
    status, _, health = out.stdout.strip().partition("|")
    return (status, health)


def healthy(timeout_sec: int | None = None) -> bool:
    """True se, dentro do timeout, a API fica 'healthy' E o poller está 'running'. CB-7."""
    deadline = time.monotonic() + (timeout_sec if timeout_sec is not None else config.HEALTH_TIMEOUT_SEC)
    api = "nexus-nexus-api-1"
    poller = "nexus-nexus-telegram-poller-1"
    while time.monotonic() < deadline:
        api_status, api_health = _container_state(api)
        poller_status, _ = _container_state(poller)
        api_ok = api_status == "running" and api_health in ("", "healthy")
        poller_ok = poller_status == "running"
        if api_ok and poller_ok:
            return True
        # Se algum já morreu/reiniciando em loop, não adianta esperar o timeout todo.
        if api_status in ("exited", "dead") or poller_status in ("exited", "dead"):
            time.sleep(3)
        else:
            time.sleep(4)
    return False
