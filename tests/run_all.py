"""一次跑完全部离线测试（不连外网也能跑；连不上行情网站时会打印一些"获取失败"，不影响结果）
用法：python3 tests/run_all.py
"""
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
bad = []
for t in sorted(HERE.glob("test_*.py")):
    p = subprocess.run([sys.executable, str(t)], capture_output=True, text=True, cwd=HERE.parent, timeout=600)
    last = [ln for ln in p.stdout.splitlines() if ln.strip()][-1:] or ["(无输出)"]
    ok = p.returncode == 0 and "❌" not in p.stdout
    print(f"{'✅' if ok else '❌'} {t.name}: {last[0]}")
    if not ok:
        bad.append(t.name)
        print("\n".join(ln for ln in p.stdout.splitlines() if "❌" in ln) or p.stderr[-1500:])
print("\n全部通过" if not bad else f"\n没通过：{', '.join(bad)}")
sys.exit(1 if bad else 0)
