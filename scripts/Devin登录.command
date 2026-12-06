#!/bin/bash
# 可选：登录 Devin 命令行，让烽火台用 Devin 会员额度写每天的开盘初稿 / 收盘分析
# 先在 config.toml 的 [devin] 里把 enabled 改成 true（找不到命令行时，可在 [devin] cli 填完整路径）
D="$(command -v devin 2>/dev/null)"
[ -z "$D" ] && D="$(ls /Applications/Devin*.app/Contents/Resources/**/bin/devin 2>/dev/null | head -1)"
[ -z "$D" ] && D="$(find /Applications -path '*Devin*' -name devin -type f 2>/dev/null | head -1)"
[ -z "$D" ] && { echo "没找到 Devin 命令行"; read -n 1 -s -r -p "按任意键关闭"; exit 1; }
echo "将打开浏览器登录 Devin，请在网页上点「授权 / Authorize」……"
"$D" auth login
"$D" auth status
mkdir -p "$HOME/fenghuotai_data/fupan"
echo '{"task":"devin_probe"}' > "$HOME/fenghuotai_data/fupan/_request.json"
echo ""
echo "好了。烽火台会在 1 分钟内自动测试 Devin，之后可以在「AI切换台」里把它排进开盘初稿 / 收盘分析。"
read -n 1 -s -r -p "按任意键关闭"
