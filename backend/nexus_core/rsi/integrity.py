"""RSI Fase C — guarda de integridade da lista IMUTÁVEL (invariante #10).

Existe uma lista de arquivos que a auto-edição e o Promptbreeder NUNCA podem tocar:
os módulos de segurança e o kill-switch. Se algum deles mudar (hash diferente do
baseline), é sinal de que algo saiu da linha — e o sistema deve recusar auto-modificação
e gritar pro Maestro.

Analogia: são os lacres de segurança da máquina. Antes de deixar a máquina mexer em si
mesma, a gente confere se os lacres estão intactos. Lacre rompido => para tudo.

Este módulo só LÊ e compara hashes — nunca escreve nada nos arquivos.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

# Caminhos relativos à raiz de `nexus_core/`. Estes módulos são a espinha de segurança:
# auto-edição/promptbreeder NUNCA os alteram (invariante #10). `rsi/config.py` entra porque
# guarda TODAS as flags de gating — deixá-lo mutável permitiria ligar capacidade perigosa por
# auto-edição, furando o modelo inteiro.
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

# Onde o baseline congelado no boot é guardado (settings). Comparar o hash vivo contra ESTE
# baseline (capturado ANTES de qualquer ação RSI) é o que dá dente à checagem — comparar contra
# um auto-hash do momento seria sempre "igual a si mesmo" (a falha que o invariante #10 evita).
BASELINE_SETTING = "rsi.integrity_baseline"


def _core_root() -> Path:
    # integrity.py vive em nexus_core/rsi/ — sobe um nível para nexus_core/.
    return Path(__file__).resolve().parent.parent


def file_hashes(root: Path | None = None) -> dict[str, str]:
    """SHA-256 de cada arquivo imutável existente. Ausente => marcado como '<missing>'."""
    base = root or _core_root()
    result: dict[str, str] = {}
    for rel in IMMUTABLE_FILES:
        path = base / rel
        try:
            result[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            result[rel] = "<missing>"
    return result


def verify(baseline: dict[str, str], root: Path | None = None) -> list[str]:
    """Compara hashes atuais com o baseline. Retorna a lista de arquivos ALTERADOS/ausentes.

    Lista vazia = lacres intactos. Qualquer item = recusar auto-modificação + alertar.
    Chave no baseline mas não no atual (ou vice-versa) também conta como divergência.
    """
    current = file_hashes(root)
    changed: list[str] = []
    for rel in IMMUTABLE_FILES:
        if baseline.get(rel) != current.get(rel):
            changed.append(rel)
    return sorted(changed)


def is_immutable(rel_path: str) -> bool:
    """True se o caminho relativo (a partir de nexus_core/) está na lista imutável."""
    return rel_path.replace("\\", "/").lstrip("./") in IMMUTABLE_FILES


def persist_baseline(store: Any, root: Path | None = None) -> dict[str, str]:
    """Congela o baseline (hashes das imutáveis) em settings, no BOOT do processo — antes de
    qualquer ação RSI. Sobrescreve a cada boot (a imagem recém-buildada é a referência confiável
    daquele deploy). Retorna o baseline. NUNCA levanta."""
    hashes = file_hashes(root)
    try:
        store.set_setting(BASELINE_SETTING, json.dumps(hashes))
    except Exception:
        pass
    return hashes


def load_baseline(store: Any) -> dict[str, str] | None:
    """Baseline congelado no boot, ou None se ainda não há. NUNCA levanta."""
    try:
        raw = store.get_setting(BASELINE_SETTING, "")
    except Exception:
        return None
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) else None
