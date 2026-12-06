"""读取 config.toml / keywords.toml"""
from __future__ import annotations

import os
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _expand(p: str) -> Path:
    return Path(os.path.expanduser(p)).resolve()


class Config:
    def __init__(self, path: str | Path | None = None):
        path = Path(path) if path else ROOT / "config.toml"
        if not path.exists():
            raise SystemExit(
                f"找不到配置文件 {path}。请先执行：cp config.example.toml config.toml 并填写。"
            )
        with open(path, "rb") as f:
            self.raw = tomllib.load(f)
        self.path = path
        self.data_dir = _expand(self.get("general", "data_dir", "~/fenghuotai_data"))
        for sub in ("logs", "reports", "media", "analysis", "fupan", "live", "x_inbox", "x_inbox/processed", "x_inbox/failed"):
            (self.data_dir / sub).mkdir(parents=True, exist_ok=True)

    # 历史原因，代码里把"通用 API（OpenAI 兼容接口）"叫 kimi；配置文件里写 [api] 或 [kimi] 都认
    def _sec(self, name: str) -> str:
        if name == "kimi" and "api" in self.raw:
            return "api"
        return name

    def get(self, section: str, key: str, default=None):
        return self.raw.get(self._sec(section), {}).get(key, default)

    def section(self, name: str) -> dict:
        return self.raw.get(self._sec(name), {})

    @property
    def db_path(self) -> Path:
        return self.data_dir / "monitor.db"

    @property
    def dry_run(self) -> bool:
        return bool(self.get("general", "dry_run", False))

    @property
    def x_inbox(self) -> Path:
        p = _expand(self.get("x", "inbox_dir", str(self.data_dir / "x_inbox")))
        for sub in ("", "processed", "failed"):
            (p / sub).mkdir(parents=True, exist_ok=True)
        return p


class Keywords:
    """监控词表，支持热更新"""

    def __init__(self, path: Path | None = None):
        self.path = path or ROOT / "keywords.toml"
        self._mtime = 0.0
        self.circles: dict[str, dict] = {}
        self.reload()

    def reload(self):
        try:
            m = self.path.stat().st_mtime
        except FileNotFoundError:
            return
        if m == self._mtime:
            return
        with open(self.path, "rb") as f:
            self.circles = tomllib.load(f)
        self._mtime = m

    def match(self, text: str) -> dict:
        """返回 {'circles': [...], 'labels': [...], 'hits': [...], 'priority': bool, 'tech': bool}"""
        self.reload()
        if not text:
            return {"circles": [], "labels": [], "hits": [], "priority": False, "tech": False}
        low = text.lower()
        circles, labels, hits = [], [], []
        for name, c in self.circles.items():
            if name == "themes":
                continue
            found = [w for w in c.get("words", []) if w.lower() in low]
            if not found:
                continue
            need = c.get("need_any")
            if need and not any(n.lower() in low for n in need):
                continue
            circles.append(name)
            labels.append(c.get("label", name))
            hits.extend(found)
        priority = any(c.startswith(("circle1", "circle2", "circle3")) for c in circles)
        # 母公司命中但只有降权词时不算优先
        if circles == ["circle2_parent"]:
            down = self.circles.get("circle2_parent", {}).get("downweight", [])
            if any(d.lower() in low for d in down):
                priority = False
        return {
            "circles": circles,
            "labels": labels,
            "hits": sorted(set(hits)),
            "priority": priority,
            "tech": "tech_sector" in circles,
        }
