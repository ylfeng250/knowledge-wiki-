"""将 Knowledge Wiki Markdown 目录解析为结构化图谱与冲突 JSON 数据，供前端 Web 页面展示。"""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from kwiki.entity_model import EntityModel, default_tech_entity_model
from kwiki.lint import extract_wikilinks, parse_frontmatter, wiki_lint
from kwiki.store.base import StoreProvider

SOURCE_TAG_RE = re.compile(r"\[source:\s*([^|\]]+?)(?:\s*\|\s*as-of:\s*([^\]]+))?\]", re.IGNORECASE)
CONFLICT_LINE_RE = re.compile(r"(?:^[-*]\s*)?(?:\*\*)?CONFLICT(?:\*\*)?\s*[:：]\s*(.+)", re.IGNORECASE)
VALID_FROM_RE = re.compile(r"valid_from\s*=\s*([0-9A-Za-z._-]+)")
VALID_TO_RE = re.compile(r"valid_to\s*=\s*([0-9A-Za-z._-]+)")
RELATION_ROW_RE = re.compile(
    r"^\s*(?:[-*]\s*)?\[\[([^\]]+)\]\]\s*\|\s*([^|]+?)\s*\|\s*\[\[([^\]]+)\]\](.*)$"
)
OPEN_Q_STATUS_RE = re.compile(
    r"^\s*[-*]\s*\[(OPEN|RESOLVED(?:\s*->\s*\[\[([^\]]+)\]\])?|CONFIRMED\s+UNRESOLVABLE)\]\s*(.+)$",
    re.IGNORECASE,
)


def _extract_sources(text: str) -> list[tuple[str, str]]:
    """提取文本中所有 (source_doc, as_of) 溯源对。"""
    results: list[tuple[str, str]] = []
    for match in SOURCE_TAG_RE.finditer(text):
        raw_docs = match.group(1).strip()
        as_of = (match.group(2) or "").strip()
        for part in re.split(r"[,，;；]+", raw_docs):
            doc = part.strip()
            if doc:
                results.append((doc, as_of))
    return results


def _split_conflict_sides(detail: str) -> list[str]:
    """尝试把 `CONFLICT: A 指出…；B 指出…` 拆分为并列双方便于前端对比渲染。"""
    # 去掉尾部 [source: ...]
    cleaned = SOURCE_TAG_RE.sub("", detail).strip()
    parts = [p.strip() for p in re.split(r"[；;]+|\s+vs\.?\s+|\s+而\s+", cleaned) if p.strip()]
    return parts if len(parts) >= 2 else [cleaned]


def extract_graph_data(
    store: StoreProvider,
    fallback_entity_model: EntityModel | None = None,
) -> dict[str, Any]:
    """读取整个 Wiki Store，输出可视化前端所需的完整 JSON 结构。"""
    all_files: dict[str, str] = {}
    for rel in store.list_files():
        if rel.endswith((".md", ".json", ".yaml", ".yml", ".txt")):
            try:
                all_files[rel] = store.read(rel)
            except Exception:
                continue

    # 1. 加载构建元数据与实体模型
    build_meta: dict[str, Any] = {}
    if "_build_meta.json" in all_files:
        try:
            build_meta = json.loads(all_files["_build_meta.json"])
        except Exception:
            build_meta = {}

    entity_model = fallback_entity_model or default_tech_entity_model()
    if "_entity_model.json" in all_files:
        try:
            entity_model = EntityModel.from_dict(json.loads(all_files["_entity_model.json"]))
        except Exception:
            pass
    elif isinstance(build_meta.get("entity_model"), dict):
        try:
            entity_model = EntityModel.from_dict(build_meta["entity_model"])
        except Exception:
            pass

    # 2. 解析实体节点
    entities: dict[str, dict[str, Any]] = {}
    conflicts: list[dict[str, Any]] = []
    timeline: list[dict[str, Any]] = []
    doc_entity_map: dict[str, set[str]] = defaultdict(set)
    doc_conflict_counts: Counter[str] = Counter()

    def scan_lines_for_conflicts_and_timeline(
        rel_path: str,
        body: str,
        entity_slug: str | None,
        entity_label: str | None,
    ) -> tuple[int, int]:
        c_count = 0
        s_count = 0
        current_section = ""
        for line_no, raw_line in enumerate(body.splitlines(), start=1):
            stripped = raw_line.strip()
            if stripped.startswith("#"):
                current_section = stripped.lstrip("#").strip()
                continue

            # 冲突行识别
            cm = CONFLICT_LINE_RE.search(stripped)
            if cm:
                detail = cm.group(1).strip()
                srcs = _extract_sources(stripped)
                doc_slugs = [d for d, _ in srcs]
                for d in doc_slugs:
                    doc_conflict_counts[d] += 1
                as_of_vals = [a for _, a in srcs if a]
                c_count += 1
                conflicts.append(
                    {
                        "id": f"conflict-{len(conflicts) + 1}",
                        "kind": "fact_conflict",
                        "file": rel_path,
                        "line": line_no,
                        "entitySlug": entity_slug or "",
                        "entityLabel": entity_label or rel_path,
                        "section": current_section,
                        "raw": stripped,
                        "summary": SOURCE_TAG_RE.sub("", detail).strip(),
                        "sides": _split_conflict_sides(detail),
                        "sources": doc_slugs,
                        "asOf": as_of_vals[0] if as_of_vals else "",
                    }
                )

            # 时间演进 / 取代行识别
            vf = VALID_FROM_RE.search(stripped)
            vt = VALID_TO_RE.search(stripped)
            if vf or vt:
                valid_from = vf.group(1) if vf else ""
                valid_to = vt.group(1) if vt else ""
                is_superseded = bool(valid_to and valid_to.lower() != "open")
                if is_superseded:
                    s_count += 1
                srcs = _extract_sources(stripped)
                timeline.append(
                    {
                        "id": f"tl-{len(timeline) + 1}",
                        "file": rel_path,
                        "line": line_no,
                        "entitySlug": entity_slug or "",
                        "entityLabel": entity_label or rel_path,
                        "section": current_section,
                        "text": SOURCE_TAG_RE.sub("", stripped).lstrip("-* ").strip(),
                        "validFrom": valid_from,
                        "validTo": valid_to,
                        "superseded": is_superseded,
                        "sources": [d for d, _ in srcs],
                    }
                )
        return c_count, s_count

    for rel, text in sorted(all_files.items()):
        if not rel.startswith("entities/") or not rel.endswith(".md"):
            continue
        fm, body = parse_frontmatter(text)
        slug = str(fm.get("name") or Path(rel).stem).strip()
        meta = fm.get("metadata") if isinstance(fm.get("metadata"), dict) else {}
        etype = str((meta or {}).get("type") or fm.get("type") or "concept").strip()
        aliases_raw = fm.get("aliases") or []
        aliases = [str(a) for a in aliases_raw] if isinstance(aliases_raw, list) else [str(aliases_raw)]
        description = str(fm.get("description") or "").strip()

        srcs = _extract_sources(body)
        src_docs = sorted({d for d, _ in srcs})
        for d in src_docs:
            doc_entity_map[d].add(slug)

        links = [t for t in extract_wikilinks(body) if t != slug]
        c_count, s_count = scan_lines_for_conflicts_and_timeline(rel, body, slug, slug)

        entities[slug] = {
            "id": slug,
            "slug": slug,
            "path": rel,
            "label": aliases[0] if aliases and len(aliases[0]) <= 24 else slug,
            "description": description,
            "aliases": aliases,
            "type": etype,
            "typeLabel": entity_model.label_for(etype),
            "color": entity_model.color_for(etype),
            "sources": src_docs,
            "wikilinks": links,
            "conflictCount": c_count,
            "hasConflict": c_count > 0,
            "supersededCount": s_count,
            "charCount": len(text),
            "content": text,
            "body": body,
            "isRedlink": False,
        }

    # 3. 解析 relations/<doc>.md
    explicit_edges: list[dict[str, Any]] = []
    explicit_pair_set: set[tuple[str, str]] = set()
    for rel, text in sorted(all_files.items()):
        if not rel.startswith("relations/") or not rel.endswith(".md"):
            continue
        doc_slug = Path(rel).stem
        for line_no, raw_line in enumerate(text.splitlines(), start=1):
            m = RELATION_ROW_RE.match(raw_line)
            if not m:
                continue
            subj, pred, obj, rest = m.group(1).strip(), m.group(2).strip(), m.group(3).strip(), m.group(4)
            vf = VALID_FROM_RE.search(rest)
            vt = VALID_TO_RE.search(rest)
            srcs = _extract_sources(rest)
            src_doc = srcs[0][0] if srcs else doc_slug
            doc_entity_map[src_doc].add(subj)
            doc_entity_map[src_doc].add(obj)
            explicit_pair_set.add((subj, obj))
            explicit_edges.append(
                {
                    "id": f"rel-{len(explicit_edges) + 1}",
                    "source": subj,
                    "target": obj,
                    "label": pred,
                    "kind": "relation",
                    "sourceDoc": src_doc,
                    "validFrom": vf.group(1) if vf else "",
                    "validTo": vt.group(1) if vt else "",
                    "superseded": bool(vt and vt.group(1).lower() != "open"),
                }
            )

    # 4. 从实体正文 [[wikilink]] 补充隐式关联边 + 收集红链（未建档节点）
    wikilink_edges: list[dict[str, Any]] = []
    redlink_slugs: set[str] = set()
    for slug, ent in entities.items():
        for target in ent["wikilinks"]:
            if target.startswith("<") and target.endswith(">"):
                continue
            if target not in entities:
                redlink_slugs.add(target)
            if (slug, target) not in explicit_pair_set:
                wikilink_edges.append(
                    {
                        "id": f"wl-{len(wikilink_edges) + 1}",
                        "source": slug,
                        "target": target,
                        "label": "关联",
                        "kind": "wikilink",
                        "sourceDoc": "",
                        "validFrom": "",
                        "validTo": "",
                        "superseded": False,
                    }
                )
    for e in explicit_edges:
        for endpoint in (e["source"], e["target"]):
            if endpoint not in entities:
                redlink_slugs.add(endpoint)

    # 5. 解析 metrics/<doc>.md 并检测同指标不同口径/数值冲突
    metrics: list[dict[str, Any]] = []
    metrics_by_name: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for rel, text in sorted(all_files.items()):
        if not rel.startswith("metrics/") or not rel.endswith(".md"):
            continue
        doc_slug = Path(rel).stem
        _, body = parse_frontmatter(text)
        for line in body.splitlines():
            stripped = line.strip().lstrip("-* ").strip()
            if not stripped or stripped.startswith("#") or stripped.startswith("|---"):
                continue
            if "|" not in stripped:
                continue
            parts = [p.strip() for p in stripped.strip("|").split("|")]
            if len(parts) < 2:
                continue
            # 跳过表头
            if parts[0].lower() in ("metric", "指标", "指标名称"):
                continue
            srcs = _extract_sources(stripped)
            src_doc = srcs[0][0] if srcs else doc_slug
            metric_row = {
                "metric": parts[0],
                "value": parts[1] if len(parts) > 1 else "",
                "basis": parts[2] if len(parts) > 2 else "",
                "period": parts[3] if len(parts) > 3 else "",
                "sourceDoc": src_doc,
                "file": rel,
                "hasDiscrepancy": False,
            }
            metrics.append(metric_row)
            metrics_by_name[parts[0].strip().lower()].append(metric_row)

    for mkey, rows in metrics_by_name.items():
        distinct_vals = {r["value"] for r in rows if r["value"]}
        if len(distinct_vals) > 1:
            for r in rows:
                r["hasDiscrepancy"] = True
            conflicts.append(
                {
                    "id": f"conflict-{len(conflicts) + 1}",
                    "kind": "metric_discrepancy",
                    "file": rows[0]["file"],
                    "line": 0,
                    "entitySlug": "",
                    "entityLabel": f"指标口径差异：{rows[0]['metric']}",
                    "section": "metrics",
                    "raw": " ; ".join(f"{r['sourceDoc']}: {r['value']} ({r['basis']})" for r in rows),
                    "summary": f"指标「{rows[0]['metric']}」在不同文档/口径中存在 {len(distinct_vals)} 个不同数值",
                    "sides": [
                        f"{r['sourceDoc']}（{r['period'] or '未标版本'}）：{r['value']}"
                        + (f" — 口径：{r['basis']}" if r["basis"] else "")
                        for r in rows
                    ],
                    "sources": sorted({r["sourceDoc"] for r in rows}),
                    "asOf": "",
                }
            )

    # 6. 解析 open_questions/<doc>.md
    open_questions: list[dict[str, Any]] = []
    for rel, text in sorted(all_files.items()):
        if not rel.startswith("open_questions/") or not rel.endswith(".md"):
            continue
        doc_slug = Path(rel).stem
        _, body = parse_frontmatter(text)
        for line in body.splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            qm = OPEN_Q_STATUS_RE.match(stripped)
            if qm:
                raw_status = qm.group(1).upper()
                target_slug = (qm.group(2) or "").strip()
                qtext = qm.group(3).strip()
                if raw_status.startswith("RESOLVED"):
                    status = "RESOLVED"
                elif "UNRESOLVABLE" in raw_status:
                    status = "UNRESOLVABLE"
                else:
                    status = "OPEN"
            elif stripped.startswith(("-", "*")):
                status = "OPEN"
                target_slug = ""
                qtext = stripped.lstrip("-* ").strip()
            else:
                continue
            open_questions.append(
                {
                    "status": status,
                    "targetSlug": target_slug,
                    "text": SOURCE_TAG_RE.sub("", qtext).strip(),
                    "sourceDoc": doc_slug,
                    "file": rel,
                }
            )

    # 7. 构建文档节点与文档->实体溯源边
    meta_docs_by_slug = {
        str(d.get("slug")): d for d in (build_meta.get("documents") or []) if isinstance(d, dict)
    }
    all_doc_slugs = set(meta_docs_by_slug.keys()) | set(doc_entity_map.keys())
    for rel in all_files:
        if rel.startswith(("relations/", "metrics/", "open_questions/")) and rel.endswith(".md"):
            all_doc_slugs.add(Path(rel).stem)

    documents: list[dict[str, Any]] = []
    provenance_edges: list[dict[str, Any]] = []
    for dslug in sorted(all_doc_slugs):
        dmeta = meta_docs_by_slug.get(dslug, {})
        linked = sorted(e for e in doc_entity_map.get(dslug, set()) if e in entities)
        documents.append(
            {
                "id": f"doc:{dslug}",
                "slug": dslug,
                "label": dmeta.get("source_rel_path") or dslug,
                "format": dmeta.get("format") or "",
                "docDate": dmeta.get("doc_date") or "",
                "charCount": dmeta.get("char_count") or 0,
                "linkedEntities": linked,
                "conflictCount": doc_conflict_counts.get(dslug, 0),
                "hasConflict": doc_conflict_counts.get(dslug, 0) > 0,
            }
        )
        for ent_slug in linked:
            provenance_edges.append(
                {
                    "id": f"prov-{dslug}-{ent_slug}",
                    "source": f"doc:{dslug}",
                    "target": ent_slug,
                    "label": "溯源",
                    "kind": "provenance",
                    "sourceDoc": dslug,
                }
            )

    # 8. 统计节点度数并汇总实体列表 + 红链节点
    all_entity_edges = explicit_edges + wikilink_edges
    in_deg: Counter[str] = Counter()
    out_deg: Counter[str] = Counter()
    for e in all_entity_edges:
        out_deg[e["source"]] += 1
        in_deg[e["target"]] += 1

    entity_list: list[dict[str, Any]] = []
    for slug, ent in sorted(entities.items()):
        ent["inDegree"] = in_deg[slug]
        ent["outDegree"] = out_deg[slug]
        ent["degree"] = in_deg[slug] + out_deg[slug]
        entity_list.append(ent)

    for rslug in sorted(redlink_slugs):
        entity_list.append(
            {
                "id": rslug,
                "slug": rslug,
                "path": "",
                "label": f"{rslug} (待建档)",
                "description": "该实体被其他节点通过 [[wikilink]] 引用，但当前 Wiki 中尚未建立独立节点。",
                "aliases": [],
                "type": "redlink",
                "typeLabel": "待建档 (Redlink)",
                "color": "#94a3b8",
                "sources": [],
                "wikilinks": [],
                "conflictCount": 0,
                "hasConflict": False,
                "supersededCount": 0,
                "charCount": 0,
                "content": "",
                "body": "",
                "isRedlink": True,
                "inDegree": in_deg[rslug],
                "outDegree": out_deg[rslug],
                "degree": in_deg[rslug] + out_deg[rslug],
            }
        )

    # 9. 运行 Lint 检查
    lint_report = wiki_lint(all_files, allowed_entity_types=set(entity_model.type_ids))

    # 10. 根目录说明文档
    root_docs = {
        name: all_files.get(name, "")
        for name in ("_index.md", "escalations.md", "SKILL.md", "_schema.md")
        if name in all_files
    }

    return {
        "meta": {
            "builtAt": build_meta.get("built_at") or "",
            "wikiLocation": build_meta.get("wiki_location") or store.describe(),
            "storeProvider": build_meta.get("store_provider") or store.provider_type,
            "executorType": build_meta.get("executor_type") or "",
            "totalInputTokens": build_meta.get("total_input_tokens") or 0,
            "totalOutputTokens": build_meta.get("total_output_tokens") or 0,
            "durationSeconds": build_meta.get("duration_seconds") or 0,
            "entityModel": entity_model.to_dict(),
        },
        "stats": {
            "entities": len(entities),
            "redlinks": len(redlink_slugs),
            "documents": len(documents),
            "relations": len(explicit_edges),
            "wikilinks": len(wikilink_edges),
            "conflicts": len(conflicts),
            "timelineItems": len(timeline),
            "supersededItems": sum(1 for t in timeline if t["superseded"]),
            "metrics": len(metrics),
            "openQuestions": sum(1 for q in open_questions if q["status"] == "OPEN"),
            "resolvedQuestions": sum(1 for q in open_questions if q["status"] == "RESOLVED"),
            "lintIssues": lint_report.issue_count,
        },
        "entities": entity_list,
        "documents": documents,
        "edges": all_entity_edges,
        "provenanceEdges": provenance_edges,
        "conflicts": conflicts,
        "timeline": timeline,
        "metrics": metrics,
        "openQuestions": open_questions,
        "rootDocs": root_docs,
        "lint": lint_report.to_dict(),
    }
