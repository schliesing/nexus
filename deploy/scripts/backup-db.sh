#!/usr/bin/env bash
# Backup diário do memory-atlas do Nexus (Onda 0).
# VACUUM INTO lê via WAL = cópia consistente sem parar os containers.
# Antes, um checkpoint PASSIVE empurra o WAL pro arquivo principal (leitores
# externos mode=ro enxergam dados velhos quando o WAL cresce sem checkpoint).
set -euo pipefail

DB=/opt/nexus/data/memory-atlas.sqlite3
DEST_DIR=/opt/nexus/data/backups
LOG="$DEST_DIR/backup.log"
STAMP=$(date +%Y%m%d-%H%M%S)
DEST="$DEST_DIR/memory-atlas-$STAMP.sqlite3"

mkdir -p "$DEST_DIR"
sqlite3 "$DB" "PRAGMA busy_timeout=15000; PRAGMA wal_checkpoint(PASSIVE); VACUUM INTO '$DEST';"

# Rotação: mantém os 7 backups diários mais recentes (padrão memory-atlas-*.sqlite3).
ls -1t "$DEST_DIR"/memory-atlas-*.sqlite3 2>/dev/null | tail -n +8 | xargs -r rm -f

echo "$(date -Is) ok: $DEST ($(du -h "$DEST" | cut -f1))" >> "$LOG"
