#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PROJECT_NAME="$(basename "$ROOT_DIR")"
DIST_DIR="$ROOT_DIR/dist"
OUTPUT="${1:-$DIST_DIR/nexus-vps-$(date +%Y%m%d-%H%M%S).tar.gz}"

mkdir -p "$(dirname "$OUTPUT")"

tar \
  --exclude "$PROJECT_NAME/backend/venv" \
  --exclude "$PROJECT_NAME/backend/.venv" \
  --exclude "$PROJECT_NAME/backend/.env" \
  --exclude "$PROJECT_NAME/.git" \
  --exclude "$PROJECT_NAME/dist" \
  --exclude "$PROJECT_NAME/**/__pycache__" \
  --exclude "$PROJECT_NAME/.DS_Store" \
  -czf "$OUTPUT" \
  -C "$(dirname "$ROOT_DIR")" \
  "$PROJECT_NAME"

printf '%s\n' "$OUTPUT"
