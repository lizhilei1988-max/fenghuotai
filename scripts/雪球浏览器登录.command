#!/bin/bash
# 可选：打开一个单独的 Chrome 窗口登录雪球（和平时用的 Chrome 分开），退出后自动测试
cd "$(dirname "$0")/.."
PROFILE="$HOME/fenghuotai_data/xueqiu_browser"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
if [ ! -x "$CHROME" ]; then echo "没找到 Google Chrome（/Applications/Google Chrome.app）"; read -p "按回车关闭..."; exit 1; fi
mkdir -p "$PROFILE"
echo "马上会打开一个新的 Chrome 窗口，和你平时用的 Chrome 分开："
echo "  1. 在里面登录雪球（可以用雪球 App 扫码）"
echo "  2. 登录好后按 Command+Q 退出这个 Chrome"
echo "  3. 回到这个窗口，会自动测试"
"$CHROME" --user-data-dir="$PROFILE" --no-first-run --no-default-browser-check "https://xueqiu.com/" >/dev/null 2>&1
echo
bash "$(pwd)/scripts/雪球测试.command"
