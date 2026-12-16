#!/usr/bin/env sh
set -eu

# Stage mounted servermods/@mco_curator ONLY via --stage-only (avoids racing arma3 on compose up)
if [ "${1:-}" = "--stage-only" ]; then
    if [ -d /servermods ] && [ -d /staged/@mco_curator ]; then
        rm -rf /servermods/@mco_curator
        cp -r /staged/@mco_curator /servermods/@mco_curator
        echo "[curator] Staged /servermods/@mco_curator"
    fi
    exit 0
fi

exec python3 /app/sidecar/server.py \
    --host "${CURATOR_BIND:-127.0.0.1}" \
    --port "${CURATOR_PORT:-18770}" \
    --ingest-host "${CURATOR_INGEST_BIND:-127.0.0.1}" \
    --ingest-port "${CURATOR_INGEST_PORT:-18771}" \
    --mode "${CURATOR_MODE:-SHADOW}" \
    --model "${CURATOR_MODEL:-gemini-4-neon}" \
    --thinking "${CURATOR_THINKING:-high}" \
    --hat-b-model "${CURATOR_HAT_B_MODEL:-gemini-4-hydrogen}" \
    --hat-b-thinking "${CURATOR_HAT_B_THINKING:-high}"
