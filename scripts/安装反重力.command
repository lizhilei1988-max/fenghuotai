#!/bin/bash
# 可选：安装谷歌反重力命令行（agy）并登录，让烽火台可以用你 Google AI 订阅里的额度
# 注意：用订阅额度跑自动程序是否符合 Google 的使用条款，请自己确认
cd "$(dirname "$0")/.."
DATA="$HOME/fenghuotai_data"
OUT="$DATA/agy_setup"; mkdir -p "$OUT" "$DATA/agy_work"
export PATH="$HOME/.local/bin:$PATH"
echo "== 1/3 安装谷歌反重力命令行"
if command -v agy >/dev/null 2>&1; then
  agy update >/dev/null 2>&1
else
  curl -fsSL https://antigravity.google/cli/install.sh | bash
fi
export PATH="$HOME/.local/bin:$PATH"
command -v agy >/dev/null 2>&1 || { echo "❌ 安装没有成功，请看上面的报错"; read -r -p "按回车键关闭…" _; exit 1; }
agy --version | tee "$OUT/version.txt"

echo
echo "== 2/3 登录谷歌账号"
echo "会打开浏览器，请用订阅了 Google AI 的账号登录。看到对话界面后按两次 Ctrl+C（或输入 /quit）退出，脚本会继续。"
read -r -p "准备好了就按回车键…" _
cd "$DATA/agy_work" && agy

echo
echo "== 3/3 测试后台调用（约 1 分钟）"
perl -e 'alarm 120; exec @ARGV' agy -p "只回复两个字：成功" --output-format json > "$OUT/test_json.txt" 2> "$OUT/test_err.txt" < /dev/null
if grep -q "成功" "$OUT/test_json.txt" 2>/dev/null; then
  echo "✅ 后台调用测试通过。最后在 config.toml 的 [antigravity] 里把 enabled 改成 true，"
  echo "   再打开「AI切换台」把它排进各环节的顺序里。"
else
  echo "⚠️ 后台调用没有拿到结果，记录在 $OUT"
fi
read -r -p "按回车键关闭…" _
