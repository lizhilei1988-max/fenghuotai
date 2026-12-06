"""飞书付费群：用 lark-cli 以你本人身份轮询群消息（含图片、PDF）"""
from __future__ import annotations

import json
import shutil
from datetime import datetime, timedelta
from pathlib import Path

from ..media import image_little_text, ocr_image, pdf_text, run, sniff_type, to_data_url
from ..timeutil import BJ, parse_time, ts
from .base import Collector


def extract_text(msg: dict) -> str:
    """从飞书消息里取出文字。兼容 text / post / 卡片 / 已渲染文本等格式"""
    c = msg.get("content")
    if c is None:
        c = msg.get("body", {}).get("content") if isinstance(msg.get("body"), dict) else None
    if c is None:
        return ""
    if isinstance(c, str):
        s = c.strip()
        if s.startswith("{") or s.startswith("["):
            try:
                c = json.loads(s)
            except json.JSONDecodeError:
                return s
        else:
            return s
    out: list[str] = []

    def walk(o):
        if isinstance(o, dict):
            for k in ("title", "text", "content", "file_name", "name"):
                v = o.get(k)
                if isinstance(v, str) and v.strip() and not v.strip().startswith(("img_", "file_")):
                    out.append(v.strip())
            for k, v in o.items():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(c)
    # 去重保序
    seen, res = set(), []
    for t in out:
        if t not in seen:
            seen.add(t)
            res.append(t)
    return "\n".join(res)


def msg_time(v) -> int:
    """飞书消息时间。lark-cli 输出的是本机时区、不带时区的"年-月-日 时:分"，所以按本机时区理解
    （以前按北京时间理解，在美国西部时区的 Mac 上会早 16 小时）。
    兜底：结果比现在晚 10 分钟以上（说明时区理解错了）就改按北京时间；仍不对就用当前时间。"""
    now = ts()
    t = parse_time(v, naive_tz=None)
    if t is None:
        return now
    if t > now + 600:
        t2 = parse_time(v)
        return t2 if t2 is not None and t2 <= now + 600 else now
    return t


def sender_name(msg: dict) -> str:
    s = msg.get("sender") or {}
    if isinstance(s, dict):
        return s.get("name") or s.get("sender_name") or s.get("id") or ""
    return str(s)


class FeishuCollector(Collector):
    name = "feishu"

    def enabled(self) -> bool:
        return bool(self.ctx.cfg.get("feishu", "enabled", True)) and bool(
            self.ctx.cfg.get("feishu", "chats", [])
        )

    def _cli(self) -> str:
        cli = self.ctx.cfg.get("feishu", "cli", "lark-cli")
        return shutil.which(cli) or cli

    def list_chats(self) -> str:
        p = run([self._cli(), "im", "+chat-list", "--as", "user", "--format", "json", "--page-size", "100"])
        return p.stdout or p.stderr

    def run(self) -> int:
        cfg = self.ctx.cfg
        total = 0
        errors = []
        for chat in cfg.get("feishu", "chats", []):
            try:
                total += self._run_chat(chat)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{chat.get('name')}: {e}")
                self.log.warning("飞书群 %s 拉取失败：%s", chat.get("name"), e)
        if errors and len(errors) == len(cfg.get("feishu", "chats", [])):
            raise RuntimeError("; ".join(errors)[:400])
        return total

    def _run_chat(self, chat: dict) -> int:
        cid, cname = chat["id"], chat.get("name", chat["id"])
        db = self.ctx.db
        key = f"feishu_cursor:{cid}"
        last = db.get_state(key) or (ts() - 3 * 3600)
        start = datetime.fromtimestamp(last - 120, BJ).isoformat(timespec="seconds")
        end = (datetime.now(BJ) + timedelta(minutes=1)).isoformat(timespec="seconds")
        media_dir = self.ctx.cfg.data_dir / "media" / "feishu"
        media_dir.mkdir(parents=True, exist_ok=True)
        cmd = [
            self._cli(), "im", "+chat-messages-list",
            "--chat-id", cid, "--as", self.ctx.cfg.get("feishu", "identity", "user"),
            "--start", start, "--end", end, "--order", "asc",
            "--page-all", "--page-limit", "20", "--no-reactions", "--format", "json",
        ]
        if self.ctx.cfg.get("feishu", "download_resources", True):
            cmd.append("--download-resources")
        p = run(cmd, cwd=media_dir, timeout=300)
        if p.returncode != 0:
            err = (p.stderr or p.stdout or "").strip()
            raise RuntimeError(err[:300] or f"lark-cli 退出码 {p.returncode}")
        data = _parse_output(p.stdout)
        msgs = data.get("messages") or data.get("items") or data.get("data", {}).get("items", []) or []
        new = 0
        max_ts = last
        trusted = set(self.ctx.cfg.get("feishu", "trusted_senders", []))
        for m in msgs:
            if m.get("deleted"):
                continue
            mid = m.get("message_id") or m.get("id")
            if not mid:
                continue
            t = msg_time(m.get("create_time"))
            max_ts = max(max_ts, t)
            if db.one("SELECT 1 FROM items WHERE source='feishu' AND source_id=?", (mid,)):
                continue  # 已入库：不再重复识别图片、调用 AI 看图
            text = extract_text(m)
            atts = []
            for r in m.get("resources") or []:
                lp = r.get("local_path")
                if not lp:
                    continue
                path = Path(lp)
                if not path.is_absolute():
                    path = media_dir / path
                atts.append(self._process_attachment(path, r))
            for a in atts:
                if a.get("text"):
                    text += f"\n[{a['label']}] {a['text']}"
            if not text.strip() and not atts:
                continue
            author = sender_name(m)
            item = {
                "source": "feishu",
                "source_id": mid,
                "channel": cname,
                "author": author,
                "ts": t,
                "text": text.strip(),
                "attachments": atts,
                "meta": {"msg_type": m.get("msg_type"), "trusted": author in trusted},
            }
            if self.save(item):
                new += 1
        if max_ts > last:
            db.set_state(key, max_ts)
        return new

    def _process_attachment(self, path: Path, res: dict) -> dict:
        kind = sniff_type(path) if path.exists() else (res.get("type") or "other")
        a = {"type": kind, "path": str(path), "label": "附件"}
        if not path.exists():
            return a
        if kind == "image":
            a["label"] = "图片文字"
            ocr = ocr_image(path)
            a["ocr"] = ocr
            hit = self.ctx.kw.match(ocr)["priority"] if ocr else False
            # 文字很少的图（走势图/表格图）或命中关键词的图，交给 AI 看图
            if image_little_text(ocr) or hit:
                try:
                    desc = self.ctx.kimi.describe_image(to_data_url(path))
                except Exception:  # noqa: BLE001
                    desc = ""
                if desc:
                    a["vision"] = desc
                    a["label"] = "图片内容"
                    a["text"] = (ocr + "\n" + desc).strip() if ocr else desc
                    return a
            a["text"] = ocr
        elif kind == "pdf":
            a["label"] = "PDF摘录"
            txt, pages = pdf_text(path, keywords=self.ctx.kw.match)
            a["pages"] = pages
            a["text"] = txt
        return a


def _parse_output(out: str) -> dict:
    out = (out or "").strip()
    if not out:
        return {}
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        # 有些版本在 JSON 前打印提示行
        a = out.find("{")
        d = json.loads(out[a:]) if a != -1 else {}
    if isinstance(d, list):
        return {"messages": d}
    if "data" in d and isinstance(d["data"], dict) and "messages" in d["data"]:
        return d["data"]
    return d
