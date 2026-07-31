"""Operações de código do worker-host: snapshot e restore via git LOCAL (invariantes #6/#15).

Só o host mexe em git. NUNCA push/fetch/pull/remote — apenas tags e checkouts locais. O snapshot
é uma tag no HEAD atual (a referência de rollback); o restore é um checkout cirúrgico do(s)
arquivo(s) alvo para aquela referência — não usa `reset --hard` (que poderia varrer trabalho não
relacionado). Só stdlib + git.
"""

from __future__ import annotations

import subprocess

from . import config


class GitError(RuntimeError):
    pass


def _git(*args: str, check: bool = True) -> str:
    """Roda git no repo. BLOQUEIA comandos de rede (push/fetch/pull/remote) por segurança."""
    if args and args[0] in {"push", "fetch", "pull", "remote", "clone"}:
        raise GitError(f"git {args[0]} é PROIBIDO no worker-host (invariante #15)")
    proc = subprocess.run(
        ["git", "-C", str(config.REPO), *args],
        capture_output=True, text=True, timeout=60,
    )
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} falhou: {proc.stderr.strip()}")
    return proc.stdout.strip()


def current_sha() -> str:
    return _git("rev-parse", "HEAD")


def is_clean_tree() -> bool:
    return _git("status", "--porcelain") == ""


def _core_path(rel_to_core: str) -> str:
    """Caminho do arquivo no repo (relativo a nexus_core/) → path git-relativo."""
    return f"{config.CORE_REL}/{rel_to_core}"


def snapshot_code(label: str) -> dict:
    """Cria uma tag de rollback no HEAD atual. Retorna {tag, sha}. Idempotente por label+sha."""
    sha = current_sha()
    tag = f"{config.CODE_SNAP_TAG_PREFIX}{label}"
    # -f: se a tag já existe (retry), reaponta pro HEAD atual.
    _git("tag", "-f", tag, sha)
    return {"tag": tag, "sha": sha}


def restore_file(rel_to_core: str, ref: str) -> None:
    """Restaura UM arquivo (dentro de nexus_core/) para o estado em `ref` (tag/sha). Cirúrgico."""
    _git("checkout", ref, "--", _core_path(rel_to_core))


def read_file_at(rel_to_core: str, ref: str = "HEAD") -> str:
    """Conteúdo do arquivo em `ref` (pra diff/verificação). '' se não existir lá."""
    try:
        return _git("show", f"{ref}:{_core_path(rel_to_core)}", check=True)
    except GitError:
        return ""


def write_file(rel_to_core: str, content: str) -> None:
    """Escreve o conteúdo novo no arquivo alvo (a APLICAÇÃO em si). Só o host faz isto."""
    path = config.REPO / config.CORE_REL / rel_to_core
    if not str(path.resolve()).startswith(str((config.REPO / config.CORE_REL).resolve())):
        raise GitError("alvo fora de nexus_core/ — recusado")  # cinto + suspensório
    path.write_text(content, encoding="utf-8")


def diff_file(rel_to_core: str) -> str:
    """Diff do working tree vs HEAD para o arquivo (pro Maestro ver o que muda)."""
    return _git("diff", "--", _core_path(rel_to_core), check=False)


def list_code_snapshots() -> list[str]:
    return [t for t in _git("tag", "--list", f"{config.CODE_SNAP_TAG_PREFIX}*").splitlines() if t]
