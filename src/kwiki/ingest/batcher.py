"""将归一化文档切分为受控大小的 Batch 目录，供并发 Extractor / Analyzer 消费。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from kwiki.ingest.normalizer import NormalizedDoc


@dataclass
class BatchSpec:
    batch_id: str
    directory: Path
    files: list[str]
    total_chars: int


def _split_large_doc(doc: NormalizedDoc, max_chars: int) -> list[tuple[str, str]]:
    """按段落边界拆分超大文档，每个分片保留 [SOURCE: ...] 头。"""
    if len(doc.text) <= max_chars:
        return [(f"{doc.slug}.txt", doc.text)]

    lines = doc.text.splitlines()
    header = lines[0] if lines and lines[0].startswith("[SOURCE:") else ""
    body = "\n".join(lines[1:]).strip() if header else doc.text
    paragraphs = body.split("\n\n")

    chunks: list[tuple[str, str]] = []
    buf: list[str] = []
    buf_len = len(header) + 4
    part = 1

    def flush() -> None:
        nonlocal buf, buf_len, part
        if not buf:
            return
        part_header = header.replace("]", f" | PART: {part}]") if header else ""
        content = (part_header + "\n\n" if part_header else "") + "\n\n".join(buf) + "\n"
        chunks.append((f"{doc.slug}-part{part}.txt", content))
        part += 1
        buf = []
        buf_len = len(header) + 4

    for para in paragraphs:
        if len(para) > max_chars - len(header) - 64:
            flush()
            # 极端单段落按字符硬切
            step = max(1000, max_chars - len(header) - 64)
            for i in range(0, len(para), step):
                buf = [para[i : i + step]]
                flush()
            continue

        if buf and buf_len + len(para) + 2 > max_chars:
            flush()
        buf.append(para)
        buf_len += len(para) + 2

    flush()
    return chunks


def create_batches(
    docs: list[NormalizedDoc],
    staging_dir: Path,
    max_chars: int = 100_000,
) -> list[BatchSpec]:
    """将文档打包写入 staging_dir/batch-001, batch-002 ... 目录。"""
    staging_dir.mkdir(parents=True, exist_ok=True)
    # 清理旧 batch
    for child in staging_dir.glob("batch-*"):
        if child.is_dir():
            for f in child.glob("*"):
                if f.is_file():
                    f.unlink()
            child.rmdir()

    pieces: list[tuple[str, str]] = []
    for doc in docs:
        pieces.extend(_split_large_doc(doc, max_chars=max_chars))

    batches: list[BatchSpec] = []
    current_items: list[tuple[str, str]] = []
    current_chars = 0

    def finalize_batch() -> None:
        nonlocal current_items, current_chars
        if not current_items:
            return
        idx = len(batches) + 1
        batch_id = f"batch-{idx:03d}"
        bdir = staging_dir / batch_id
        bdir.mkdir(parents=True, exist_ok=True)
        filenames: list[str] = []
        for fname, content in current_items:
            (bdir / fname).write_text(content, encoding="utf-8")
            filenames.append(fname)
        batches.append(
            BatchSpec(
                batch_id=batch_id,
                directory=bdir,
                files=filenames,
                total_chars=current_chars,
            )
        )
        current_items = []
        current_chars = 0

    for fname, content in pieces:
        if current_items and current_chars + len(content) > max_chars:
            finalize_batch()
        current_items.append((fname, content))
        current_chars += len(content)

    finalize_batch()
    return batches
