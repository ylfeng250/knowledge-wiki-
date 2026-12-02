"""多格式文档归一化：将 PDF/Word/Excel/PPT/HTML/Markdown/TXT/EML 转为带溯源头的纯文本。"""

from __future__ import annotations

import csv
import email
from dataclasses import dataclass
from datetime import datetime, timezone
from email import policy
from pathlib import Path
import re


SUPPORTED_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".rst",
    ".pdf",
    ".docx",
    ".xlsx",
    ".csv",
    ".pptx",
    ".html",
    ".htm",
    ".eml",
    ".json",
    ".yaml",
    ".yml",
}


@dataclass
class NormalizedDoc:
    source_rel_path: str
    slug: str
    text: str
    char_count: int
    format: str
    doc_date: str


def slugify_doc_name(name: str) -> str:
    """将文档路径/文件名转换为稳定 slug（支持英文、数字和中文）。"""
    stem = Path(name).with_suffix("").as_posix()
    # 替换路径分隔符与常见标点为短横线，保留字母、数字与常见中文字符
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", stem.lower()).strip("-")
    slug = re.sub(r"-{2,}", "-", slug)
    return slug or "document"


def _file_date_str(path: Path) -> str:
    ts = path.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    parts: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = (page.extract_text() or "").strip()
        if txt:
            parts.append(f"--- Page {idx} ---\n{txt}")
    return "\n\n".join(parts)


def _extract_docx(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(para.text)
    for table in doc.tables:
        rows = []
        for row in table.rows:
            cells = [c.text.strip().replace("\n", " ") for c in row.cells]
            rows.append(" | ".join(cells))
        if rows:
            parts.append("\n".join(rows))
    return "\n\n".join(parts)


def _extract_xlsx(path: Path) -> str:
    import openpyxl

    wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
    parts: list[str] = []
    for name in wb.sheetnames:
        sheet = wb[name]
        lines = [f"## Sheet: {name}"]
        for row in sheet.iter_rows(values_only=True):
            vals = ["" if v is None else str(v).strip() for v in row]
            if any(vals):
                lines.append(" | ".join(vals))
        parts.append("\n".join(lines))
    wb.close()
    return "\n\n".join(parts)


def _extract_csv(path: Path) -> str:
    lines: list[str] = []
    with path.open("r", encoding="utf-8", errors="replace", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if any(c.strip() for c in row):
                lines.append(" | ".join(c.strip() for c in row))
    return "\n".join(lines)


def _extract_pptx(path: Path) -> str:
    from pptx import Presentation

    prs = Presentation(str(path))
    parts: list[str] = []
    for idx, slide in enumerate(prs.slides, start=1):
        lines = [f"--- Slide {idx} ---"]
        for shape in slide.shapes:
            if shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    lines.append(txt)
            if shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if len(lines) > 1:
            parts.append("\n".join(lines))
    return "\n\n".join(parts)


def _extract_html(path: Path) -> str:
    from bs4 import BeautifulSoup
    from markdownify import markdownify

    raw = path.read_text(encoding="utf-8", errors="replace")
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    return markdownify(str(soup), heading_style="ATX").strip()


def _extract_eml(path: Path) -> str:
    with path.open("rb") as f:
        msg = email.message_from_binary_file(f, policy=policy.default)
    headers = [
        f"Subject: {msg.get('Subject', '')}",
        f"From: {msg.get('From', '')}",
        f"To: {msg.get('To', '')}",
        f"Date: {msg.get('Date', '')}",
    ]
    body_parts: list[str] = []
    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            if ctype == "text/plain":
                body_parts.append(part.get_content())
    else:
        body_parts.append(msg.get_content())
    return "\n".join(headers) + "\n\n" + "\n\n".join(str(p) for p in body_parts)


def normalize_file(path: Path, base_dir: Path | None = None) -> NormalizedDoc:
    """读取单个文件并输出带 [SOURCE: ...] 溯源头的规范文本。"""
    ext = path.suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(
            f"不支持的文件类型 '{ext}' ({path})。支持格式: {', '.join(sorted(SUPPORTED_EXTENSIONS))}"
        )

    rel_path = (
        path.relative_to(base_dir).as_posix() if base_dir is not None else path.name
    )
    doc_date = _file_date_str(path)
    slug = slugify_doc_name(rel_path)

    if ext == ".pdf":
        body = _extract_pdf(path)
    elif ext == ".docx":
        body = _extract_docx(path)
    elif ext == ".xlsx":
        body = _extract_xlsx(path)
    elif ext == ".csv":
        body = _extract_csv(path)
    elif ext == ".pptx":
        body = _extract_pptx(path)
    elif ext in (".html", ".htm"):
        body = _extract_html(path)
    elif ext == ".eml":
        body = _extract_eml(path)
    else:
        body = path.read_text(encoding="utf-8", errors="replace")

    body = body.strip()
    if not body.startswith("[SOURCE:"):
        header = f"[SOURCE: {rel_path} | SLUG: {slug} | DATE: {doc_date} | FORMAT: {ext.lstrip('.')}]"
        full_text = f"{header}\n\n{body}\n"
    else:
        full_text = body + ("\n" if not body.endswith("\n") else "")

    return NormalizedDoc(
        source_rel_path=rel_path,
        slug=slug,
        text=full_text,
        char_count=len(full_text),
        format=ext.lstrip("."),
        doc_date=doc_date,
    )


def normalize_directory(
    input_dir: Path,
    ignore_unsupported: bool = False,
) -> tuple[list[NormalizedDoc], list[Path]]:
    """递归归一化目录中的所有文档，显式返回被跳过的未支持文件列表。"""
    root = input_dir.expanduser().resolve()
    if not root.exists():
        raise FileNotFoundError(f"输入路径不存在: {root}")

    if root.is_file():
        return [normalize_file(root)], []

    docs: list[NormalizedDoc] = []
    skipped: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part.startswith(".") for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            if ignore_unsupported:
                skipped.append(path)
                continue
            raise ValueError(
                f"发现不支持的文件格式: {path.relative_to(root)}。"
                "请先转换该文件，或使用 --ignore-unsupported 显式跳过。"
            )
        docs.append(normalize_file(path, base_dir=root))

    if not docs:
        raise ValueError(f"在 {root} 中未找到任何可处理的文档。")
    return docs, skipped
