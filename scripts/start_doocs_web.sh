#!/usr/bin/env bash
# 启动 doocs/md 官方 Web 版（本地 vite dev server）。
#
# 官方项目：https://github.com/doocs/md  （WTFPL v2）
# 本脚本只在 .vendor/doocs-md 下运行官方代码，不修改其源码。
#
# 用法：
#   bash scripts/start_doocs_web.sh          # 前台启动
#   bash scripts/start_doocs_web.sh --daemon # 后台启动，PID 写入 data/logs/doocs_web.pid
#
# 首次使用需先安装依赖：
#   cd .vendor/doocs-md && pnpm install --filter "@md/web..." --ignore-scripts

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VENDOR="$ROOT/.vendor/doocs-md"
WEB_DIR="$VENDOR/apps/web"
LOG_DIR="$ROOT/data/logs"
PID_FILE="$LOG_DIR/doocs_web.pid"
PORT="${DOOCS_WEB_PORT:-5173}"

DAEMON=0
[[ "${1:-}" == "--daemon" ]] && DAEMON=1

if [[ ! -d "$WEB_DIR" ]]; then
  echo "[doocs-web] 未找到官方检出：$WEB_DIR" >&2
  echo "[doocs-web] 请先执行：" >&2
  echo "  git clone https://github.com/doocs/md.git $VENDOR" >&2
  echo "  cd $VENDOR && pnpm install --filter \"@md/web...\" --ignore-scripts" >&2
  exit 2
fi

if [[ ! -x "$WEB_DIR/node_modules/.bin/vite" ]]; then
  echo "[doocs-web] 依赖未安装，请执行：" >&2
  echo "  cd $VENDOR && pnpm install --filter \"@md/web...\" --ignore-scripts" >&2
  exit 2
fi

mkdir -p "$LOG_DIR"

if [[ -f "$PID_FILE" ]] && kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
  echo "[doocs-web] 已在运行（PID $(cat "$PID_FILE")）"
  echo "[doocs-web] 地址：http://127.0.0.1:$PORT/md/"
  exit 0
fi

cd "$WEB_DIR"

if [[ "$DAEMON" == "1" ]]; then
  nohup ./node_modules/.bin/vite --host 127.0.0.1 --port "$PORT" \
    > "$LOG_DIR/doocs_web.log" 2>&1 &
  echo $! > "$PID_FILE"
  echo "[doocs-web] 后台启动（PID $(cat "$PID_FILE")）"
  echo "[doocs-web] 日志：$LOG_DIR/doocs_web.log"
else
  exec ./node_modules/.bin/vite --host 127.0.0.1 --port "$PORT"
fi

echo "[doocs-web] 地址：http://127.0.0.1:$PORT/md/"
