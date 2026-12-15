#!/usr/bin/env sh
set -eu

# Refresh mounted servermods/@mco_curator on --stage-only or if not yet staged (avoids racing arma3 at compose up)
if [ -d /servermods ] && [ -d /staged/@mco_curator ]; then
    if [ "${1:-}" = "--stage-only" ] || [ ! -f /servermods/@mco_curator/mco_curator_x64.so ]; then
        rm -rf /servermods/@mco_curator
        cp -r /staged/@mco_curator /servermods/@mco_curator
        echo "[curator] Staged /servermods/@mco_curator"
    fi
fi

if [ "${1:-}" = "--stage-only" ]; then
    exit 0
fi

exec python3 /app/sidecar/server.py \
    --host "${CURATOR_BIND:-127.0.0.1}" \
    --port "${CURATOR_PORT:-18770}" \
    --mode "${CURATOR_MODE:-SHADOW}" \
    --model "${CURATOR_MODEL:-gemini-4-hydrogen}" \
    --thinking "${CURATOR_THINKING:-high}"
