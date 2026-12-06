#!/bin/bash
# 烽火台 · 飞书登录：安装飞书官方命令行 lark-cli，绑定你的飞书应用，用你的飞书账号授权，然后选要监控的群
# 双击运行即可。详细说明见 docs/信息来源接入.md 第一节
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
PY="$PROJECT/.venv/bin/python"; [ -x "$PY" ] || PY="python3"

find_lark() {
  command -v lark-cli 2>/dev/null && return
  for c in "$HOME/.lark-cli-npm/bin/lark-cli" /opt/homebrew/bin/lark-cli /usr/local/bin/lark-cli; do
    [ -x "$c" ] && { echo "$c"; return; }
  done
}

echo "===== 飞书登录 $(date) ====="
echo
echo "== 1/4 检查 lark-cli"
LARK="$(find_lark)"
if [ -z "$LARK" ]; then
  if ! command -v npx >/dev/null 2>&1; then
    echo "   没找到 Node.js（npx）。请先安装：brew install node ，再重新双击本脚本。"
    read -p "按回车关闭窗口..."; exit 1
  fi
  echo "   正在安装飞书官方命令行（npx @larksuite/cli@latest install）..."
  npx -y @larksuite/cli@latest install
  LARK="$(find_lark)"
fi
[ -z "$LARK" ] && { echo "   ❌ 安装后仍找不到 lark-cli，请看上面的报错"; read -p "按回车关闭窗口..."; exit 1; }
echo "   ✅ $LARK"

# 代理地址写成 https:// 时 lark-cli 连不上，本窗口内改成 http://（不改你的系统设置）
for v in HTTPS_PROXY https_proxy HTTP_PROXY http_proxy ALL_PROXY all_proxy; do
  val="${!v}"
  if [[ "$val" == https://* ]]; then export $v="http://${val#https://}"; echo "   已修正代理 $v → ${!v}"; fi
done

echo
echo "== 2/4 绑定飞书应用（只需要做一次）"
echo "   接下来 lark-cli 会让你选择：可以「一键创建应用」，也可以「手动输入应用凭证」"
echo "   （手动方式：到 飞书开放平台 open.feishu.cn 创建一个企业自建应用，复制 App ID 和 App Secret 粘贴进来）"
echo "   读取群消息需要应用开通「获取群组信息」「读取群消息」相关权限，lark-cli 授权时会列出来。"
read -p "   看完了按回车开始..."
"$LARK" config init

echo
echo "== 3/4 用你的飞书账号授权（会打开浏览器，点「授权」）"
"$LARK" auth login --recommend
"$LARK" auth status

echo
echo "== 4/4 选择要监控的群"
"$PY" run.py setup-feishu

PLIST="$HOME/Library/LaunchAgents/com.fenghuotai.monitor.plist"
if [ -f "$PLIST" ]; then
  launchctl unload "$PLIST" 2>/dev/null; launchctl load "$PLIST" && echo "   ✅ 监控已重启"
fi
echo
echo "===== 完成 ====="
read -p "按回车关闭窗口..."
