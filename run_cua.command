#!/bin/bash
# 双击或终端启动 BD2 主线剧情 CUA（默认启用自动跳过剧情 + 小怪自动战斗）
# 自动按优先级探测可用的 Python 环境：
#   1. 环境变量 BD2_CUA_PYTHON
#   2. MFABD2 内置 Python（优先 $MFABD2_ROOT，其次 ~/Applications/MFABD2 和 /Applications/MFABD2）
#   3. 项目本地虚拟环境 .venv/bin/python3
#   4. 系统 PATH 中的 python3
cd "$(dirname "$0")"

# 若存在 .env 且设置了 MFABD2_ROOT / BD2_CUA_PYTHON，温和提取这两个路径变量
if [ -f ".env" ]; then
  while IFS='=' read -r k v; do
    case "$k" in
      MFABD2_ROOT|BD2_CUA_PYTHON)
        v="${v%\"}"
        v="${v#\"}"
        v="${v%\'}"
        v="${v#\'}"
        export "$k=$v"
        ;;
    esac
  done < <(grep -E '^(MFABD2_ROOT|BD2_CUA_PYTHON)=' .env 2>/dev/null)
fi

PY_BIN=""
for candidate in \
  "${BD2_CUA_PYTHON:-}" \
  "${MFABD2_ROOT:+${MFABD2_ROOT}/python/bin/python3}" \
  "$HOME/Applications/MFABD2/python/bin/python3" \
  "/Applications/MFABD2/python/bin/python3" \
  "$(pwd)/.venv/bin/python3" \
  "$(command -v python3 2>/dev/null || true)"; do
  if [ -n "$candidate" ] && [ -x "$candidate" ]; then
    PY_BIN="$candidate"
    break
  fi
done

if [ -z "$PY_BIN" ]; then
  echo "❌ 未找到可用的 Python 3 解释器。"
  echo "   请安装 MFABD2（内置 MaaFramework Python），或在当前目录创建 .venv 并安装 requirements.txt。"
  read -p "按回车键退出..."
  exit 1
fi

echo "🐍 使用解释器: $PY_BIN"
"$PY_BIN" main.py "$@"
EXIT_CODE=$?
echo ""
read -p "程序已结束（退出码 $EXIT_CODE），按回车键关闭窗口..."
