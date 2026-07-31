"""Loop principal do worker-host: kill-switch → sandbox jobs → auto-edições aprovadas.

Roda como `python -m nexus_host.worker` (systemd, no host). Desarmado por padrão
(NEXUS_HOST_APPLY_ENABLED=false): valida tudo em dry-run, mas não escreve código nem reinicia
container até ser armado conscientemente (pós game-day). Nunca derruba o loop.
"""

from __future__ import annotations

import json
import time

from . import apply, config, db, sandbox, watchdog


def _handle_sandbox_job(job: dict) -> None:
    try:
        payload = json.loads(job.get("payload_json") or "{}")
    except Exception:
        payload = {}
    env = payload.get("env") or {}
    code = payload.get("code")
    if (job.get("op") or "") == "self_edit_test" and code is not None:
        res = sandbox.run_tests(target_rel=env.get("NEXUS_TARGET_PATH"), content=code)
    else:
        res = sandbox.run_tests()  # validação genérica: roda a suíte
    db.finish_sandbox_job(job["id"], ok=res["ok"], result=res)


def run_once(seen_dryrun: set[str]) -> None:
    if watchdog.enforce():
        return  # HALT ativo: containers parados, não processa nada
    armed = config.apply_enabled()
    for job in db.claim_sandbox_jobs():
        _handle_sandbox_job(job)
    for p in db.approved_self_edits():
        if not armed and p["id"] in seen_dryrun:
            continue
        apply.process_self_edit(p, armed=armed)
        if not armed:
            seen_dryrun.add(p["id"])


def loop() -> None:
    armed = "ARMADO" if config.apply_enabled() else "DESARMADO (dry-run)"
    print(f"nexus-host worker started [{armed}]", flush=True)
    seen: set[str] = set()
    while True:
        try:
            run_once(seen)
        except Exception as exc:  # pragma: no cover
            print(f"worker error: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(config.POLL_INTERVAL_SEC)


if __name__ == "__main__":
    loop()
