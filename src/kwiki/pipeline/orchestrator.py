"""四阶段 Knowledge Wiki 构建编排器：Extract -> Resolve -> Analyze -> Organize。"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from kwiki.agent.executors import AgentResult, BaseExecutor, create_executor
from kwiki.config import KwikiConfig
from kwiki.ingest.batcher import BatchSpec, create_batches
from kwiki.ingest.normalizer import NormalizedDoc, normalize_directory
from kwiki.pipeline.prompts import (
    analyzer_system_prompt,
    extractor_system_prompt,
    organizer_system_prompt,
    render_schema,
    resolver_system_prompt,
)
from kwiki.store.base import StoreProvider
from kwiki.store.local import LocalStore
from kwiki.store.registry import create_store

STUB_PATTERN = re.compile(r"^\s*MOVED\s+TO\s+\[\[[^\]]+\]\]\s*$", re.IGNORECASE)
ALL_STAGES = ("extract", "resolve", "analyze", "organize")


@dataclass
class BuildSummary:
    wiki_location: str
    executor_type: str
    entity_model_name: str
    documents_count: int
    batches_count: int
    stages_run: list[str]
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    duration_seconds: float = 0.0
    stage_results: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    swept_stubs: list[str] = field(default_factory=list)
    failures: list[dict[str, str]] = field(default_factory=list)


def sweep_stubs(store: LocalStore) -> list[str]:
    """清理 Organizer 留下的 `MOVED TO [[slug]]` 单行存根文件。"""
    removed: list[str] = []
    for rel in store.list_files():
        if not rel.endswith(".md"):
            continue
        try:
            text = store.read(rel).strip()
        except Exception:
            continue
        if STUB_PATTERN.match(text):
            store.delete(rel)
            removed.append(rel)
    return removed


class WikiOrchestrator:
    """本地多阶段 Knowledge Wiki 构建编排器。"""

    def __init__(
        self,
        config: KwikiConfig,
        store: StoreProvider | None = None,
        executor: BaseExecutor | None = None,
        log: Callable[[str], None] | None = None,
    ) -> None:
        self.config = config
        self.target_store = store or create_store(config.store)
        self.executor = executor or create_executor(config.executor)
        self.log = log or (lambda msg: None)

    def _effective_concurrency(self) -> int:
        c = max(1, int(self.config.pipeline.concurrency))
        # CLI 模式缺乏进程内文件锁，保守限制并发以降低写冲突
        if self.executor.executor_type in ("claude-cli", "codex-cli"):
            return min(c, 3)
        return c

    def _run_with_retry(
        self,
        *,
        stage: str,
        label: str,
        system_prompt: str,
        user_prompt: str,
        wiki_store: LocalStore,
        corpus_dir: Path | None,
        retries: int,
    ) -> AgentResult:
        last_exc: Exception | None = None
        for attempt in range(retries + 1):
            try:
                return self.executor.run(
                    stage=stage,
                    system_prompt=system_prompt,
                    user_prompt=user_prompt,
                    wiki_store=wiki_store,
                    corpus_dir=corpus_dir,
                    read_only=False,
                )
            except Exception as exc:
                last_exc = exc
                if attempt < retries:
                    self.log(f"[重试] {stage}/{label} 失败 ({exc})，准备第 {attempt + 2} 次尝试...")
                    time.sleep(2.0)
        raise RuntimeError(f"{stage}/{label} 失败: {last_exc}") from last_exc

    def build(
        self,
        input_path: Path,
        *,
        stages: tuple[str, ...] = ALL_STAGES,
        ignore_unsupported: bool = False,
        clean: bool = False,
    ) -> BuildSummary:
        t0 = time.monotonic()

        # 1. 文档归一化
        self.log(f"正在归一化源文档: {input_path}")
        docs, skipped = normalize_directory(input_path, ignore_unsupported=ignore_unsupported)
        if skipped:
            self.log(f"已按配置跳过 {len(skipped)} 个不支持格式的文件")
        total_chars = sum(d.char_count for d in docs)
        self.log(f"已加载 {len(docs)} 篇文档，共 {total_chars:,} 字符")

        # 2. 准备工作目录（若目标为 LocalStore 直接在其上构建，否则构建在临时目录再发布）
        temp_work_dir: Path | None = None
        if isinstance(self.target_store, LocalStore):
            work_store = self.target_store
        else:
            temp_work_dir = Path(tempfile.mkdtemp(prefix="kwiki-work-"))
            work_store = LocalStore(temp_work_dir)
            if not clean:
                self.target_store.sync_to_local(temp_work_dir)

        staging_dir = Path(tempfile.mkdtemp(prefix="kwiki-corpus-"))

        try:
            if clean:
                for rel in work_store.list_files():
                    work_store.delete(rel)

            # 写入 _schema.md 和实体模型元数据
            schema_text = render_schema(self.config.entity_model)
            work_store.write("_schema.md", schema_text)
            work_store.write(
                "_entity_model.json",
                json.dumps(self.config.entity_model.to_dict(), ensure_ascii=False, indent=2),
            )

            # 切分 batches
            batches = create_batches(
                docs,
                staging_dir=staging_dir,
                max_chars=self.config.pipeline.batch_max_chars,
            )
            self.log(f"已切分为 {len(batches)} 个处理批次（单批上限 {self.config.pipeline.batch_max_chars:,} 字符）")

            summary = BuildSummary(
                wiki_location=self.target_store.describe(),
                executor_type=self.executor.executor_type,
                entity_model_name=self.config.entity_model.name,
                documents_count=len(docs),
                batches_count=len(batches),
                stages_run=[],
            )

            concurrency = self._effective_concurrency()
            retries = max(0, int(self.config.pipeline.max_retries))

            def record_result(stage_name: str, label: str, res: AgentResult) -> None:
                summary.total_input_tokens += res.input_tokens
                summary.total_output_tokens += res.output_tokens
                summary.stage_results.setdefault(stage_name, []).append(
                    {
                        "label": label,
                        "model": res.model,
                        "input_tokens": res.input_tokens,
                        "output_tokens": res.output_tokens,
                        "turns": res.turns,
                        "tool_calls": res.tool_calls,
                        "files_written": res.files_written,
                        "duration_seconds": res.duration_seconds,
                    }
                )

            # ---------------- Phase 1: Extract ----------------
            if "extract" in stages:
                summary.stages_run.append("extract")
                self.log(f"[Phase 1/4] Extract：并行抽取 {len(batches)} 个批次（并发度={concurrency}）...")
                sys_prompt = extractor_system_prompt(self.config.entity_model, self.executor.executor_type)

                def _extract_batch(batch: BatchSpec) -> tuple[BatchSpec, AgentResult]:
                    file_list = "、".join(batch.files)
                    user_prompt = (
                        f"请完整阅读批次 `{batch.batch_id}` 中的全部原始文档（共 {len(batch.files)} 篇：{file_list}），"
                        "并严格按照 `_schema.md` 抽取实体、关系、指标与待解问题写入 Wiki。"
                    )
                    res = self._run_with_retry(
                        stage="extract",
                        label=batch.batch_id,
                        system_prompt=sys_prompt,
                        user_prompt=user_prompt,
                        wiki_store=work_store,
                        corpus_dir=batch.directory,
                        retries=retries,
                    )
                    return batch, res

                extract_failures: list[dict[str, str]] = []
                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures = {pool.submit(_extract_batch, b): b for b in batches}
                    for fut in as_completed(futures):
                        b = futures[fut]
                        try:
                            _, res = fut.result()
                            record_result("extract", b.batch_id, res)
                            self.log(
                                f"  ✓ extract/{b.batch_id} 完成 "
                                f"({res.duration_seconds}s, 写入 {len(res.files_written)} 文件)"
                            )
                        except Exception as exc:
                            extract_failures.append(
                                {"phase": "extract", "input": b.batch_id, "reason": str(exc)}
                            )
                            self.log(f"  ✗ extract/{b.batch_id} 失败: {exc}")

                if extract_failures:
                    summary.failures.extend(extract_failures)
                    raise RuntimeError(
                        f"Extract 阶段有 {len(extract_failures)} 个批次失败，为避免基于残缺语料构建 Wiki，已终止后续阶段。"
                    )

            # ---------------- Phase 2: Resolve ----------------
            if "resolve" in stages:
                open_q_files = work_store.list_files(prefix="open_questions/")
                if open_q_files:
                    summary.stages_run.append("resolve")
                    self.log(
                        f"[Phase 2/4] Resolve：处理 open_questions/ 中前 {self.config.pipeline.resolve_limit} 个高价值问题..."
                    )
                    sys_prompt = resolver_system_prompt(
                        self.config.entity_model,
                        self.config.pipeline.resolve_limit,
                        self.executor.executor_type,
                    )
                    user_prompt = (
                        f"当前共有 {len(open_q_files)} 个待解问题文件（{', '.join(open_q_files)}）。"
                        f"请按价值从高到低处理最多 {self.config.pipeline.resolve_limit} 个 `[OPEN]` 问题。"
                    )
                    try:
                        res = self._run_with_retry(
                            stage="resolve",
                            label="resolver",
                            system_prompt=sys_prompt,
                            user_prompt=user_prompt,
                            wiki_store=work_store,
                            corpus_dir=staging_dir,
                            retries=0,
                        )
                        record_result("resolve", "resolver", res)
                        self.log(f"  ✓ resolve 完成 ({res.duration_seconds}s)")
                    except Exception as exc:
                        summary.failures.append({"phase": "resolve", "input": "resolver", "reason": str(exc)})
                        self.log(f"  ! resolve 失败（继续后续阶段）: {exc}")
                else:
                    self.log("[Phase 2/4] Resolve：open_questions/ 为空，跳过。")

            # ---------------- Phase 3: Analyze ----------------
            analyzed_ok = 0
            if "analyze" in stages:
                summary.stages_run.append("analyze")
                self.log(f"[Phase 3/4] Analyze：并行核验与补全 {len(batches)} 个批次（并发度={concurrency}）...")
                sys_prompt = analyzer_system_prompt(self.config.entity_model, self.executor.executor_type)

                def _analyze_batch(batch: BatchSpec) -> tuple[BatchSpec, AgentResult]:
                    file_list = "、".join(batch.files)
                    user_prompt = (
                        f"请完整阅读批次 `{batch.batch_id}` 的原始文档（{file_list}），"
                        "并对照原文核验、纠偏、补全 Wiki 中所有相关文件，标注遗漏冲突与时间演进。"
                    )
                    res = self._run_with_retry(
                        stage="analyze",
                        label=batch.batch_id,
                        system_prompt=sys_prompt,
                        user_prompt=user_prompt,
                        wiki_store=work_store,
                        corpus_dir=batch.directory,
                        retries=retries,
                    )
                    return batch, res

                with ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures = {pool.submit(_analyze_batch, b): b for b in batches}
                    for fut in as_completed(futures):
                        b = futures[fut]
                        try:
                            _, res = fut.result()
                            analyzed_ok += 1
                            record_result("analyze", b.batch_id, res)
                            self.log(f"  ✓ analyze/{b.batch_id} 完成 ({res.duration_seconds}s)")
                        except Exception as exc:
                            summary.failures.append(
                                {"phase": "analyze", "input": b.batch_id, "reason": str(exc)}
                            )
                            self.log(f"  ! analyze/{b.batch_id} 失败: {exc}")

            # ---------------- Phase 4: Organize ----------------
            if "organize" in stages:
                if "analyze" in stages and analyzed_ok == 0:
                    self.log("[Phase 4/4] Organize：所有 Analyzer 均失败，跳过 Organize。")
                else:
                    summary.stages_run.append("organize")
                    self.log("[Phase 4/4] Organize：单线程全局整理、合并重复节点并生成索引与冲突清单...")
                    sys_prompt = organizer_system_prompt(self.config.entity_model, self.executor.executor_type)
                    user_prompt = (
                        f"共有 {analyzed_ok or len(batches)} 个批次完成了核验。"
                        "请全面检查并整理整个 Wiki：合并重复实体、核查跨文件冲突、维护长节点概览，"
                        "并生成完整的 `_index.md`、`escalations.md` 与 `SKILL.md`。"
                    )
                    try:
                        res = self._run_with_retry(
                            stage="organize",
                            label="organizer",
                            system_prompt=sys_prompt,
                            user_prompt=user_prompt,
                            wiki_store=work_store,
                            corpus_dir=None,
                            retries=0,
                        )
                        record_result("organize", "organizer", res)
                        self.log(f"  ✓ organize 完成 ({res.duration_seconds}s)")
                    except Exception as exc:
                        summary.failures.append({"phase": "organize", "input": "organizer", "reason": str(exc)})
                        self.log(f"  ! organize 失败: {exc}")

                    swept = sweep_stubs(work_store)
                    summary.swept_stubs = swept
                    if swept:
                        self.log(f"  ✓ 已清理 {len(swept)} 个重命名/合并存根文件")

            summary.duration_seconds = round(time.monotonic() - t0, 2)

            # 写入构建元数据供 Web 页面展示
            meta = {
                "built_at": datetime.now(timezone.utc).isoformat(),
                "wiki_location": summary.wiki_location,
                "store_provider": self.target_store.provider_type,
                "executor_type": summary.executor_type,
                "entity_model": self.config.entity_model.to_dict(),
                "documents": [
                    {
                        "source_rel_path": d.source_rel_path,
                        "slug": d.slug,
                        "char_count": d.char_count,
                        "format": d.format,
                        "doc_date": d.doc_date,
                    }
                    for d in docs
                ],
                "batches_count": summary.batches_count,
                "stages_run": summary.stages_run,
                "total_input_tokens": summary.total_input_tokens,
                "total_output_tokens": summary.total_output_tokens,
                "duration_seconds": summary.duration_seconds,
                "failures": summary.failures,
            }
            work_store.write("_build_meta.json", json.dumps(meta, ensure_ascii=False, indent=2))

            # 若目标是非本地 StoreProvider，同步发布
            if not isinstance(self.target_store, LocalStore):
                self.log(f"正在发布 Wiki 到目标存储: {self.target_store.describe()}")
                published = self.target_store.sync_from_local(work_store.root)
                self.log(f"  ✓ 已同步 {len(published)} 个文件到 {self.target_store.describe()}")

            return summary
        finally:
            shutil.rmtree(staging_dir, ignore_errors=True)
            if temp_work_dir is not None:
                shutil.rmtree(temp_work_dir, ignore_errors=True)
