#!/usr/bin/env bash
# Starts Blender (with the Blender Lab MCP bridge) and the chat agent in one
# container, and exits as soon as either process stops, so the platform
# (Cloud Run, Docker restart policy) replaces the broken instance.
set -euo pipefail

BRIDGE_HOST="${BLENDER_BRIDGE_HOST:-127.0.0.1}"
BRIDGE_PORT="${BLENDER_BRIDGE_PORT:-9876}"
BRIDGE_TIMEOUT="${BLENDER_START_TIMEOUT:-90}"
PORT="${PORT:-8080}"
HOST="${HOST:-0.0.0.0}"

log() { echo "[entrypoint] $*"; }

# Same command as the main Dockerfile's CMD.
log "starting Blender"
xvfb-run -a -s "-screen 0 1280x720x24" \
    blender --online-mode --python /app/startup.py &
blender_pid=$!

log "waiting up to ${BRIDGE_TIMEOUT}s for the Blender bridge on ${BRIDGE_HOST}:${BRIDGE_PORT}"
for ((i = 0; i < BRIDGE_TIMEOUT; i++)); do
    if (exec 3<>"/dev/tcp/${BRIDGE_HOST}/${BRIDGE_PORT}") 2>/dev/null; then
        log "Blender bridge is up after ${i}s"
        break
    fi
    if ! kill -0 "$blender_pid" 2>/dev/null; then
        log "Blender exited before its bridge started"
        exit 1
    fi
    sleep 1
done
if ((i >= BRIDGE_TIMEOUT)); then
    log "Blender bridge did not start within ${BRIDGE_TIMEOUT}s"
    exit 1
fi

log "starting chat agent on ${HOST}:${PORT}"
uvicorn chat_agent.main:app --host "$HOST" --port "$PORT" \
    --proxy-headers --forwarded-allow-ips='*' &
agent_pid=$!

# Forward termination signals (Cloud Run sends SIGTERM) to both processes.
shutdown() {
    log "stopping"
    kill -TERM "$agent_pid" "$blender_pid" 2>/dev/null || true
}
trap shutdown TERM INT

# Exit when the first of the two processes exits.
set +e
wait -n "$blender_pid" "$agent_pid"
status=$?
set -e

if ! kill -0 "$blender_pid" 2>/dev/null; then
    log "Blender exited with status $status"
else
    log "chat agent exited with status $status"
fi
shutdown
wait
exit "$status"
