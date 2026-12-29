#!/bin/bash
set -e

echo "====================================="
echo "  IvyeaOps - starting"
echo "====================================="

umask 077
test "$(id -u)" = 21073 && test "$(id -g)" = 21073 || exit 1
if [ "${IVYEA_OPS_CHECK_LEGACY:-0}" = 1 ]; then
    mountpoint -q /app/legacy || exit 1
    python3 -IB -c 'import os,sys; sys.exit(1 if os.listdir("/app/legacy") else 0)' || {
        echo "Legacy storage present or unreadable. Stop and isolate the old installation." >&2
        exit 1
    }
fi
for volume in /app/data /app/control; do
    mountpoint -q "$volume" && test ! -L "$volume" &&
        test "$(stat -c %u:%g:%a "$volume")" = 21073:21073:700 || {
        echo "Expected dedicated private data and control mounts" >&2
        exit 1
    }
done
test ! /app/data -ef /app/control || exit 1
export IVYEA_OPS_CONTROL_DIR=/app/control

export IVYEA_OPS_DATA_DIR=/app/data
export IVYEA_OPS_HOST=0.0.0.0
export IVYEA_OPS_PORT=8001
export PYTHONPATH=/app/server
export PYTHONUNBUFFERED=1

# Let Settings verify ADMIN_PASSWORD with bcrypt in the backend. Generating
# IVYEA_OPS_PASSWORD_HASH here would change its salt every launch and expose
# the plaintext password in the command line.

backend=(python3 -m ivyeaops_asgi)
if [ -z "$IVYEA_OPS_SECRET" ]; then
    backend=(python3 -IB /app/server/app/core/container_signing.py)
fi

echo "  Starting backend..."
cd /app/server
"${backend[@]}" \
    --host 0.0.0.0 --port 8001 \
    --no-access-log &
BACKEND_PID=$!
unset ADMIN_PASSWORD IVYEA_OPS_PASSWORD_HASH IVYEA_OPS_SECRET

ready=0
for i in $(seq 1 30); do
    kill -0 "$BACKEND_PID" 2>/dev/null || { wait "$BACKEND_PID" || true; exit 1; }
    if curl -sf --max-time 2 http://127.0.0.1:8001/api/health > /dev/null 2>&1; then
        echo "  Backend ready"
        ready=1
        break
    fi
    sleep 1
done

if [ "$ready" != 1 ]; then
    kill "$BACKEND_PID" 2>/dev/null || true
    wait "$BACKEND_PID" || true
    echo "Backend did not become healthy" >&2
    exit 1
fi
echo "  Starting nginx..."
nginx -g 'daemon off;' &
NGINX_PID=$!

echo ""
echo "====================================="
echo "  Ready! http://localhost:8080"
echo "====================================="

cleanup() {
    kill $NGINX_PID $BACKEND_PID 2>/dev/null || true
    wait
    exit 0
}
trap cleanup SIGTERM SIGINT

wait -n $BACKEND_PID $NGINX_PID
exit $?
