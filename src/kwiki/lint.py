"""Wiki 质量检查（断链、重复实体名、索引一致性、超大文件、残留存根）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

WIKILINK_RE = re.compile(r"\[\[([^\]|#]+?)(?:\|[^\]]+)?\]\]")
STUB_RE = re.compile(r"^\s*MOVED\s+TO\s+\[\[[^\]]+\]\]\s*$", re.IGNORECASE)
ROOT_SPECIAL_FILES = {"_index.md", "_schema.md", "SKILL.md"}


@dataclass
class LintReport:
    broken_links: list[dict[str, str]] = field(default_factory=list)
    duplicate_names: list[dict[str, Any]] = field(default_factory=list)
    missing_from_index: list[str] = field(default_factory=list)
    orphan_index_entries: list[str] = field(default_factory=list)
    oversized_files: list[dict[str, Any]] = field(default_factory=list)
    leftover_stubs: list[str] = field(default_factory=list)
    invalid_entity_types: list[dict[str, str]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "broken_links": self.broken_links,
            "duplicate_names": self.duplicate_names,
            "missing_from_index": self.missing_from_index,
            "orphan_index_entries": self.orphan_index_entries,
            "oversized_files": self.oversized_files,
            "leftover_stubs": self.leftover_stubs,
            "invalid_entity_types": self.invalid_entity_types,
            "issue_count": self.issue_count,
        }

    @property
    def issue_count(self) -> int:
        return (
            len(self.broken_links)
            + len(self.duplicate_names)
            + len(self.missing_from_index)
            + len(self.orphan_index_entries)
            + len(self.oversized_files)
            + len(self.leftover_stubs)
            + len(self.invalid_entity_types)
        )


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """解析 Markdown 顶部的 YAML Frontmatter，返回 (meta_dict, body)。"""
    if not text.startswith("---"):
        return {}, text
    lines = text.splitlines()
    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return {}, text
    raw_yaml = "\n".join(lines[1:end_idx])
    body = "\n".join(lines[end_idx + 1 :]).lstrip("\n")
    try:
        parsed = yaml.safe_load(raw_yaml)
        if isinstance(parsed, dict):
            return parsed, body
    except Exception:
        pass
    return {}, body


def extract_wikilinks(text: str) -> list[str]:
    """提取文本中所有 [[slug]] 引用（去重保序）。"""
    seen: set[str] = set()
    result: list[str] = []
    for match in WIKILINK_RE.finditer(text):
        slug = match.group(1).strip()
        if slug and slug not in seen:
            seen.add(slug)
            result.append(slug)
    return result


def wiki_lint(
    files: dict[str, str],
    *,
    allowed_entity_types: set[str] | None = None,
    large_bytes: int = 20_000,
) -> LintReport:
    """对内存中的 {rel_path: content} Wiki 文件集合执行全面质量检查。"""
    report = LintReport()
    md_files = {k: v for k, v in files.items() if k.endswith(".md")}

    # 建立已知 slug 集合
    slug_to_paths: dict[str, list[str]] = {}
    name_claims: dict[str, list[str]] = {}

    for rel, content in sorted(md_files.items()):
        if STUB_RE.match(content.strip()):
            report.leftover_stubs.append(rel)
            continue

        byte_size = len(content.encode("utf-8"))
        if byte_size > large_bytes and rel not in ROOT_SPECIAL_FILES:
            report.oversized_files.append({"path": rel, "bytes": byte_size})

        stem = Path(rel).stem
        slug_to_paths.setdefault(stem, []).append(rel)

        fm, _ = parse_frontmatter(content)
        fm_name = str(fm.get("name") or "").strip()
        if fm_name:
            name_claims.setdefault(fm_name, []).append(rel)
            slug_to_paths.setdefault(fm_name, []).append(rel)

        if rel.startswith("entities/") and allowed_entity_types:
            meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
            etype = str((meta or {}).get("type") or fm.get("type") or "").strip()
            if etype and etype not in allowed_entity_types:
                report.invalid_entity_types.append(
                    {"path": rel, "type": etype}
                )

    for name, paths in sorted(name_claims.items()):
        if len(paths) > 1:
            report.duplicate_names.append({"name": name, "paths": paths})

    known_slugs = set(slug_to_paths.keys())

    # 检查断链
    for rel, content in sorted(md_files.items()):
        if rel == "_schema.md":
            continue
        for target in extract_wikilinks(content):
            # 忽略文档占位符如 <slug> 或 target-slug
            if target.startswith("<") and target.endswith(">"):
                continue
            if target not in known_slugs:
                report.broken_links.append({"source": rel, "target": target})

    # 检查 _index.md 一致性
    index_text = md_files.get("_index.md", "")
    indexed_slugs = set(extract_wikilinks(index_text)) if index_text else set()

    for rel in sorted(md_files.keys()):
        if rel in ROOT_SPECIAL_FILES or rel in report.leftover_stubs:
            continue
        if rel.startswith(("relations/", "metrics/", "open_questions/")):
            continue
        stem = Path(rel).stem
        if stem not in indexed_slugs:
            report.missing_from_index.append(rel)

    for slug in sorted(indexed_slugs):
        if slug not in known_slugs and not (slug.startswith("<") and slug.endswith(">")):
            report.orphan_index_entries.append(slug)

    return report
