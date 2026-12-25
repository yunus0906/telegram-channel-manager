#!/bin/bash
set -euo pipefail

# 传入命令时直接执行，便于一次性任务：
#   docker run --rm -it <image> python scripts/hash_admin_password.py
if [ "$#" -gt 0 ]; then
  exec "$@"
fi

HOST_TO_USE="${HOST:-127.0.0.1}"
PORT_TO_USE="${PORT:-8000}"

echo "[tcm] starting backend on ${HOST_TO_USE}:${PORT_TO_USE}" >&2
python -m uvicorn app.main:create_app --factory --host "$HOST_TO_USE" --port "$PORT_TO_USE" &
BACKEND_PID=$!

echo "[tcm] starting nginx on :80" >&2
nginx -g 'daemon off;' &
NGINX_PID=$!

shutdown() {
  trap - TERM INT
  kill -TERM "$BACKEND_PID" "$NGINX_PID" 2>/dev/null || true
  wait "$BACKEND_PID" 2>/dev/null || true
  wait "$NGINX_PID" 2>/dev/null || true
}
trap 'shutdown; exit 143' TERM
trap 'shutdown; exit 130' INT

# 任一进程退出即关闭整个容器，交由 Docker 重启策略处理
set +e
wait -n "$BACKEND_PID" "$NGINX_PID"
STATUS=$?
set -e
shutdown
exit "$STATUS"
