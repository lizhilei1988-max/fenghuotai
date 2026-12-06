#!/bin/bash
# 测试雪球能不能读到；成功会自动在 config.toml 打开雪球采集
cd "$(dirname "$0")/.."
PY=".venv/bin/python"; [ -x "$PY" ] || PY="python3"
echo "===== 雪球测试 $(date) ====="
"$PY" run.py xueqiu-test
echo
read -p "按回车关闭窗口..."
