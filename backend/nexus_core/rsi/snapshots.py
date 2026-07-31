"""RSI Fase 0 — snapshots de banco para rollback (invariantes #4 e #5; CB-6).

Analogia: antes de mexer num documento importante, você salva uma cópia "antes
de mexer". Aqui é igual: antes de TODA operação destrutiva na memória do Nexus,
tira-se um snapshot consistente do SQLite. Se algo der errado, dá pra voltar.

Decisões de projeto (do blueprint, seção 1.5):
- `snapshot_db` usa `Connection.backup` (API online do sqlite3): tira uma cópia
  CONSISTENTE mesmo com WAL ativo, sem parar o processo.
- Antes de copiar, checa espaço em disco (CB-6) — snapshot que enche o disco é pior
  que não ter snapshot.
- `restore_db` é WAL-aware: RECUSA restaurar se houver um `-wal` vivo ao lado do
  banco (significa que há escrita pendente; restaurar por baixo corromperia tudo).
  Por isso o restore REAL em produção é orquestrado pelo worker-host, com o processo
  do Nexus parado. Aqui ficam as primitivas puras e testáveis.
- `prune` aplica retenção por tempo E contagem, e NUNCA apaga snapshots protegidos
  (ex.: a baseline v0 ou o checkpoint atual).
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import sqlite3


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)).strip())
    except (TypeError, ValueError):
        return default


def default_snapshot_dir(db_path: str | os.PathLike[str]) -> Path:
    """`/data/snapshots` por padrão (mesmo volume do banco, então persiste)."""
    env = os.getenv("NEXUS_SNAPSHOT_DIR")
    if env:
        return Path(env)
    return Path(db_path).resolve().parent / "snapshots"


_SAFE_LABEL = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_label(label: str) -> str:
    return _SAFE_LABEL.sub("-", label).strip("-")[:48]


def snapshot_db(
    db_path: str | os.PathLike[str],
    snapshot_dir: str | os.PathLike[str] | None = None,
    *,
    label: str = "",
    min_free_pct: int | None = None,
    now: datetime | None = None,
) -> dict:
    """Tira um snapshot consistente do banco. Retorna {ok, path, bytes, reason?}.

    NÃO levanta por falta de espaço/banco ausente — retorna ok=False com motivo,
    para o chamador decidir abortar a operação destrutiva (fail-safe, CB-6).
    """
    db_path = Path(db_path)
    snap_dir = Path(snapshot_dir) if snapshot_dir else default_snapshot_dir(db_path)
    min_free = _env_int("NEXUS_DISK_MIN_FREE_PCT", 15) if min_free_pct is None else min_free_pct
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%S%f")

    if not db_path.exists():
        return {"ok": False, "reason": "db_missing", "path": None, "bytes": 0}

    snap_dir.mkdir(parents=True, exist_ok=True)

    # CB-6: nunca tirar snapshot se o disco está apertado (encheria e travaria tudo).
    db_size = db_path.stat().st_size
    total, _used, free = shutil.disk_usage(snap_dir)
    free_pct = (free / total * 100) if total else 0
    if free_pct < min_free or free < db_size * 2:
        return {
            "ok": False,
            "reason": "low_disk",
            "free_pct": round(free_pct, 1),
            "needed_bytes": db_size * 2,
            "path": None,
            "bytes": 0,
        }

    name = f"{stamp}-{_safe_label(label)}.sqlite3" if label else f"{stamp}.sqlite3"
    snap_path = snap_dir / name

    src = sqlite3.connect(db_path)
    try:
        dst = sqlite3.connect(snap_path)
        try:
            src.backup(dst)  # cópia consistente, WAL incluído
        finally:
            dst.close()
    finally:
        src.close()

    return {"ok": True, "path": str(snap_path), "bytes": snap_path.stat().st_size, "reason": None}


def restore_db(
    snapshot_path: str | os.PathLike[str],
    db_path: str | os.PathLike[str],
    *,
    backup_current: bool = True,
) -> dict:
    """Restaura `db_path` a partir de `snapshot_path`. WAL-aware.

    RECUSA se houver `<db>-wal` vivo (não-vazio): significa escrita pendente — restaurar
    por baixo corromperia o banco. Em produção isto roda com o Nexus PARADO (worker-host).
    Por segurança, guarda o banco atual em `<db>.pre-restore` antes de sobrescrever.
    """
    snapshot_path = Path(snapshot_path)
    db_path = Path(db_path)

    if not snapshot_path.exists():
        return {"ok": False, "reason": "snapshot_missing"}

    wal = db_path.with_name(db_path.name + "-wal")
    if wal.exists() and wal.stat().st_size > 0:
        return {"ok": False, "reason": "wal_alive"}  # pare o processo e faça checkpoint antes

    pre_restore = None
    if backup_current and db_path.exists():
        pre_restore = db_path.with_name(db_path.name + ".pre-restore")
        shutil.copy2(db_path, pre_restore)

    # Remove -wal/-shm órfãos para o banco restaurado não ser "remendado" por um WAL velho.
    for suffix in ("-wal", "-shm"):
        stale = db_path.with_name(db_path.name + suffix)
        if stale.exists():
            stale.unlink()

    shutil.copy2(snapshot_path, db_path)
    return {"ok": True, "restored_from": str(snapshot_path),
            "pre_restore": str(pre_restore) if pre_restore else None}


def list_snapshots(snapshot_dir: str | os.PathLike[str]) -> list[dict]:
    """Lista snapshots existentes, do mais novo para o mais antigo."""
    snap_dir = Path(snapshot_dir)
    if not snap_dir.exists():
        return []
    items = []
    for path in snap_dir.glob("*.sqlite3"):
        st = path.stat()
        items.append({"path": str(path), "name": path.name, "bytes": st.st_size, "mtime": st.st_mtime})
    items.sort(key=lambda x: x["mtime"], reverse=True)
    return items


def prune(
    snapshot_dir: str | os.PathLike[str],
    *,
    keep_count: int | None = None,
    keep_days: int | None = None,
    protected: tuple[str, ...] = (),
    now_ts: float | None = None,
) -> dict:
    """Retenção: mantém os `keep_count` mais novos E todos dentro de `keep_days`.

    NUNCA apaga snapshots cujo nome contenha um dos substrings `protected`
    (ex.: 'v0-baseline', o checkpoint atual). Retorna {kept, deleted}.
    """
    keep_count = _env_int("NEXUS_SNAPSHOT_KEEP_COUNT", 20) if keep_count is None else keep_count
    keep_days = _env_int("NEXUS_SNAPSHOT_KEEP_DAYS", 7) if keep_days is None else keep_days
    snaps = list_snapshots(snapshot_dir)
    if not snaps:
        return {"kept": [], "deleted": []}

    import time
    ref = now_ts if now_ts is not None else time.time()
    cutoff = ref - keep_days * 86400

    kept, deleted = [], []
    for index, snap in enumerate(snaps):  # já ordenado do mais novo p/ o mais antigo
        is_protected = any(token in snap["name"] for token in protected)
        within_count = index < keep_count
        within_time = snap["mtime"] >= cutoff
        if is_protected or within_count or within_time:
            kept.append(snap["name"])
        else:
            try:
                Path(snap["path"]).unlink()
                deleted.append(snap["name"])
            except OSError:
                kept.append(snap["name"])
    return {"kept": kept, "deleted": deleted}
