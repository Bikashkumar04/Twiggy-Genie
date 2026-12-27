#!/bin/sh
set -eu

port="${PORT:-8000}"
export GENIE_MCP_URL="${GENIE_MCP_URL:-http://127.0.0.1:${port}/mcp}"
python -m scripts.seed_deployment
exec python -m uvicorn backend.app.main:app --host 0.0.0.0 --port "$port"
