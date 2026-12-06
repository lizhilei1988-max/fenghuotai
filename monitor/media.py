"""图片识字（Mac 自带文字识别）与 PDF 提取"""
from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".heic", ".tiff"}
PDF_EXT = {".pdf"}


def ocr_image(path: Path) -> str:
    """用 macOS Vision 识别图中文字（中英文）。非 Mac 或未安装 ocrmac 时返回空字符串。"""
    if sys.platform != "darwin":
        return ""
    try:
        from ocrmac import ocrmac  # pip install ocrmac
    except ImportError:
        log.warning("未安装 ocrmac，图片文字识别不可用：pip install ocrmac")
        return ""
    try:
        res = ocrmac.OCR(
            str(path), language_preference=["zh-Hans", "en-US"], recognition_level="accurate"
        ).recognize()
        return "\n".join(r[0] for r in res if r and r[0]).strip()
    except Exception as e:  # noqa: BLE001
        log.warning("图片识字失败 %s: %s", path, e)
        return ""


def pdf_text(path: Path, keywords=None, head_pages: int = 3, max_chars: int = 6000) -> tuple[str, int]:
    """提取 PDF 文字：前几页 + 命中关键词的页面。返回 (摘录, 总页数)"""
    try:
        from pypdf import PdfReader
    except ImportError:
        log.warning("未安装 pypdf：pip install pypdf")
        return "", 0
    try:
        reader = PdfReader(str(path))
    except Exception as e:  # noqa: BLE001
        log.warning("PDF 打开失败 %s: %s", path, e)
        return "", 0
    pages = reader.pages
    n = len(pages)
    chunks: list[str] = []
    picked = set()
    for i in range(min(head_pages, n)):
        picked.add(i)
    texts: dict[int, str] = {}
    for i in range(n):
        try:
            t = pages[i].extract_text() or ""
        except Exception:  # noqa: BLE001
            t = ""
        texts[i] = t
        if keywords and i not in picked and keywords(t)["priority"]:
            picked.add(i)
        if sum(len(texts[j]) for j in picked if j in texts) > max_chars * 2:
            break
    for i in sorted(picked):
        t = texts.get(i, "").strip()
        if t:
            chunks.append(f"[第{i + 1}页] {t}")
    out = "\n".join(chunks)
    if not out.strip() and n:
        out = "[扫描版 PDF，未能提取文字]"
    return out[:max_chars], n


def is_image(p: Path) -> bool:
    return p.suffix.lower() in IMAGE_EXT


def is_pdf(p: Path) -> bool:
    return p.suffix.lower() in PDF_EXT


def sniff_type(p: Path) -> str:
    """lark-cli 下载的文件可能没有扩展名，按文件头判断"""
    try:
        head = p.read_bytes()[:12]
    except OSError:
        return "other"
    if head.startswith(b"%PDF"):
        return "pdf"
    if head[:3] == b"\xff\xd8\xff" or head.startswith(b"\x89PNG") or head[:4] in (b"GIF8", b"RIFF"):
        return "image"
    if is_image(p):
        return "image"
    if is_pdf(p):
        return "pdf"
    return "other"


def image_little_text(ocr: str) -> bool:
    """文字很少的图片（走势图、表格图）需要 AI 看图"""
    return len(ocr.replace("\n", "").strip()) < 40


def to_data_url(p: Path) -> str:
    import base64
    t = sniff_type(p)
    mime = "image/png"
    head = p.read_bytes()[:4]
    if head[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif head == b"GIF8":
        mime = "image/gif"
    elif head == b"RIFF":
        mime = "image/webp"
    if t != "image":
        raise ValueError("not an image")
    return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()


def run(cmd: list[str], cwd: Path | None = None, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
