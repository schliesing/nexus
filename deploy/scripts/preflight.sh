#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
ENV_FILE="${NEXUS_ENV_FILE:-$ROOT_DIR/backend/.env}"
FAILED=0

ok() {
  printf 'OK   %s\n' "$1"
}

warn() {
  printf 'WARN %s\n' "$1"
}

fail() {
  printf 'FAIL %s\n' "$1"
  FAILED=1
}

env_value() {
  local key="$1"
  if [ ! -f "$ENV_FILE" ]; then
    return 0
  fi
  awk -F= -v key="$key" '$1 == key {print substr($0, index($0, "=") + 1)}' "$ENV_FILE" | tail -n 1
}

file_mode() {
  if stat -c '%a' "$1" >/dev/null 2>&1; then
    stat -c '%a' "$1"
  else
    stat -f '%Lp' "$1"
  fi
}

cd "$ROOT_DIR"

for required in \
  backend/Dockerfile \
  backend/requirements.txt \
  backend/nexus_api/main.py \
  docker-compose.yml \
  deploy/nginx/nexus.conf \
  deploy/systemd/nexus.service
do
  if [ -f "$required" ]; then
    ok "found $required"
  else
    fail "missing $required"
  fi
done

if command -v docker >/dev/null 2>&1; then
  ok "docker command found"
else
  fail "docker command not found"
fi

if docker compose version >/dev/null 2>&1; then
  ok "docker compose plugin found"
else
  fail "docker compose plugin not available"
fi

if [ -f "$ENV_FILE" ]; then
  ok "env file found at $ENV_FILE"
  mode="$(file_mode "$ENV_FILE")"
  case "$mode" in
    400|600|640) ok "env file permissions look restricted ($mode)" ;;
    *) warn "env file permissions are broad ($mode); use chmod 600 backend/.env on VPS" ;;
  esac
else
  fail "env file missing at $ENV_FILE; copy deploy/env.production.example to backend/.env"
fi

webhook_secret="$(env_value NEXUS_WEBHOOK_SECRET)"
case "$webhook_secret" in
  ""|"change-me"|"changeme"|"replace-me"|"replace-with-a-long-random-secret")
    fail "NEXUS_WEBHOOK_SECRET is not production-safe"
    ;;
  *)
    ok "webhook secret configured"
    ;;
esac

llm_provider="$(env_value LLM_PROVIDER)"
case "$llm_provider" in
  pydantic-ai)
    [ -n "$(env_value PYDANTIC_AI_MODEL)" ] && ok "Pydantic AI model configured" || fail "LLM_PROVIDER=pydantic-ai but PYDANTIC_AI_MODEL is empty"
    key_env="$(env_value PYDANTIC_AI_API_KEY_ENV)"
    [ -n "$key_env" ] || key_env="GEMINI_API_KEY"
    [ -n "$(env_value "$key_env")" ] && ok "Pydantic AI key configured via $key_env" || fail "LLM_PROVIDER=pydantic-ai but $key_env is empty"
    ;;
  gemini)
    [ -n "$(env_value GEMINI_API_KEY)" ] && ok "Gemini key configured" || fail "LLM_PROVIDER=gemini but GEMINI_API_KEY is empty"
    ;;
  minimax)
    [ -n "$(env_value MINIMAX_API_KEY)" ] && ok "MiniMax key configured" || fail "LLM_PROVIDER=minimax but MINIMAX_API_KEY is empty"
    ;;
  deterministic|"")
    warn "LLM_PROVIDER is deterministic; fine for smoke tests, not enough for real autonomous Nexus"
    ;;
  *)
    ok "LLM provider set to ${llm_provider}"
    ;;
esac

if docker compose config >/dev/null 2>&1; then
  ok "docker compose config is valid"
else
  fail "docker compose config failed"
fi

if [ "$FAILED" -eq 0 ]; then
  printf '\nNexus preflight passed.\n'
else
  printf '\nNexus preflight failed. Fix the FAIL lines before deploying.\n'
fi

exit "$FAILED"
