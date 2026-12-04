#!/usr/bin/env bash
# Lance HackRF Lab sur http://localhost:8000
set -e
cd "$(dirname "$0")"
if [ ! -x .venv/bin/python ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
# Clé API Claude (assistant d'analyse) : ANTHROPIC_API_KEY=... dans .env
if [ -f .env ]; then set -a; . ./.env; set +a; fi
PORT="${PORT:-8000}"
echo "HackRF Lab → http://localhost:$PORT"
exec .venv/bin/python -m uvicorn hackrf_lab.server:app --host "${HOST:-127.0.0.1}" --port "$PORT" --timeout-graceful-shutdown 3
