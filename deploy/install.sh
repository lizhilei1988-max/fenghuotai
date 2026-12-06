#!/bin/bash
# 烽火台 · Mac 一键安装（建虚拟环境、装依赖、生成配置、设置防休眠、注册开机自启）
# 用法：在项目文件夹里执行  bash deploy/install.sh
#       不想改电脑的休眠设置：bash deploy/install.sh --no-pmset
#       只装依赖、先不注册开机自启：bash deploy/install.sh --no-launchd
set -e
cd "$(dirname "$0")/.."
PROJECT="$(pwd)"
LABEL="com.fenghuotai.monitor"
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
NO_PMSET=0; NO_LAUNCHD=0
for a in "$@"; do
  case "$a" in --no-pmset) NO_PMSET=1 ;; --no-launchd) NO_LAUNCHD=1 ;; esac
done

if [ "$(uname)" != "Darwin" ]; then
  echo "目前只支持 macOS（开机自启用 launchd，看图识字用 macOS 自带的文字识别）。"
  echo "Linux 上可以手动运行：python3 -m venv .venv && .venv/bin/pip install -r requirements.txt && .venv/bin/python run.py run"
  exit 1
fi

echo "== 1. 检查 Python（需要 3.11 或以上）"
PY=""
for c in /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12 /opt/homebrew/bin/python3.11 /usr/local/bin/python3.13 /usr/local/bin/python3.12 /usr/local/bin/python3.11 python3; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3,11) else 1)' 2>/dev/null; then
    PY="$(command -v "$c")"; break
  fi
done
if [ -z "$PY" ]; then
  echo "没有找到 Python 3.11+。请先安装 Homebrew（https://brew.sh），然后执行：brew install python@3.12"
  exit 1
fi
echo "   使用 $PY"

echo "== 2. 创建虚拟环境并安装依赖"
"$PY" -m venv .venv
.venv/bin/pip install --upgrade pip -q
.venv/bin/pip install -r requirements.txt -q

echo "== 3. 准备配置文件"
if [ ! -f config.toml ]; then
  cp config.example.toml config.toml
  echo "   已生成 config.toml。接下来运行 .venv/bin/python run.py setup 填写（或按 AGENTS.md 用参数一次填好）"
else
  echo "   config.toml 已存在，保持不变"
fi

if [ "$NO_PMSET" = "0" ]; then
  echo "== 4. 设置防休眠（显示器可以关，电脑不睡），需要输入开机密码"
  sudo pmset -a sleep 0 disksleep 0 powernap 0 || true
  sudo pmset -a autorestart 1 || true   # 断电来电后自动开机
else
  echo "== 4. 跳过防休眠设置（--no-pmset）。电脑睡着时监控会暂停"
fi

if [ "$NO_LAUNCHD" = "0" ]; then
  echo "== 5. 注册开机自启（launchd）"
  LARK="$(command -v lark-cli 2>/dev/null || true)"
  [ -z "$LARK" ] && [ -x "$HOME/.lark-cli-npm/bin/lark-cli" ] && LARK="$HOME/.lark-cli-npm/bin/lark-cli"
  LARK_DIR="$(dirname "${LARK:-/opt/homebrew/bin/lark-cli}")"
  NODE_DIR="$(dirname "$(command -v node 2>/dev/null || echo /opt/homebrew/bin/node)")"
  mkdir -p "$HOME/Library/LaunchAgents"
  sed -e "s#__PROJECT__#$PROJECT#g" -e "s#__PATH__#$LARK_DIR:$NODE_DIR:$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin#g" \
      deploy/com.fenghuotai.monitor.plist > "$PLIST"
  launchctl unload "$PLIST" 2>/dev/null || true
  launchctl load "$PLIST"
  echo "   已注册并启动。配置改了不用重启，程序会自己重新加载"
else
  echo "== 5. 跳过开机自启（--no-launchd）。手动启动：.venv/bin/python run.py run"
fi

echo
echo "安装完成。常用命令："
echo "  填写配置：  .venv/bin/python run.py setup"
echo "  选飞书群：  .venv/bin/python run.py setup-feishu"
echo "  检查连通：  .venv/bin/python run.py check"
echo "  查看状态：  .venv/bin/python run.py status"
echo "  桌面图标：  .venv/bin/python run.py app"
echo "  看日志：    tail -f ~/fenghuotai_data/logs/monitor.log"
echo "  停止：      launchctl unload $PLIST"
echo "  启动：      launchctl load $PLIST"
