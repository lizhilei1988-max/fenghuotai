#!/bin/bash
# 只收集网络信息，不修改任何设置
cd "$(dirname "$0")/.."
LOG="$HOME/fenghuotai_data/net_diag.txt"; mkdir -p "$HOME/fenghuotai_data"
exec > >(tee "$LOG") 2>&1
H=accounts.feishu.cn

echo "===== 网络诊断 $(date) ====="
echo; echo "== 域名解析"
dscacheutil -q host -a name $H 2>&1 | head -8
echo; echo "== 环境代理变量"
env | grep -i proxy || echo "(无)"
echo; echo "== 系统代理"
scutil --proxy 2>&1 | head -30
echo; echo "== VPN / 网络扩展"
scutil --nc list 2>&1 | head -20
echo; echo "== 可能接管网络的程序"
ps axo comm | grep -iE "clash|mihomo|v2ray|xray|surge|shadow|quantumult|stash|sing-?box|loon|vpn|letsvpn|kuai|speed|tunnel|proxy|astrill|express|nord|wireguard|tailscale|zerotier" | sort -u | sed 's#.*/##' | head -20
echo; echo "== 网卡（utun 多通常说明有 VPN）"
ifconfig | grep -E "^(utun|en|bridge)" | cut -d: -f1 | tr '\n' ' '; echo
echo; echo "== 默认路由"
route -n get default 2>&1 | grep -E "gateway|interface"
echo; echo "== HTTPS 连接测试（正常应显示 SSL connection / HTTP 状态码）"
curl -sv --max-time 10 https://$H/ -o /dev/null 2>&1 | grep -E "Trying|Connected|SSL|TLS|HTTP/|error|Failed|refused|Recv" | head -12
echo; echo "== 不走任何代理的 HTTPS 测试"
curl -sv --noproxy '*' --max-time 10 https://$H/ -o /dev/null 2>&1 | grep -E "Trying|Connected|SSL|HTTP/|error|Failed" | head -8
echo; echo "== 443 端口实际回应了什么"
curl -s --max-time 8 http://$H:443/ 2>&1 | head -c 300; echo
echo; echo "== 对照：能否访问飞书开放平台"
curl -s -o /dev/null -w "open.feishu.cn → %{http_code}\n" --max-time 10 https://open.feishu.cn/
echo; echo "== lark-cli 配置（不含密钥）"
"$(command -v lark-cli || echo $HOME/.lark-cli-npm/bin/lark-cli)" config show 2>&1 | grep -viE "secret|token" | head -20

echo; echo "===== 诊断完成，结果也存在 $LOG ====="
read -p "按回车关闭窗口..."
