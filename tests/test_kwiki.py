"""Knowledge Wiki 核心单元测试与端到端构建/可视化测试。"""

from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from kwiki.agent.executors import AgentResult, BaseExecutor
from kwiki.agent.tools import WikiToolbox
from kwiki.config import DEFAULT_WIKI_NAME, KwikiConfig, StoreConfig
from kwiki.entity_model import EntityModel, default_tech_entity_model
from kwiki.ingest.batcher import create_batches
from kwiki.ingest.normalizer import normalize_directory
from kwiki.lint import wiki_lint
from kwiki.pipeline.orchestrator import WikiOrchestrator
from kwiki.pipeline.prompts import render_schema
from kwiki.store.base import StoreError
from kwiki.store.local import LocalStore
from kwiki.store.registry import create_store
from kwiki.viz.graph import extract_graph_data
from kwiki.viz.renderer import render_wiki_html

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_default_store_name_is_knowledge_wiki(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    cfg = StoreConfig()
    assert cfg.name == DEFAULT_WIKI_NAME == "knowledge-wiki"
    assert cfg.resolved_local_path() == (tmp_path / "knowledge-wiki").resolve()


def test_local_store_concurrency_and_sandbox(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "wiki")
    store.write("entities/api-gateway.md", "# Header\n")

    # 路径穿越防护
    with pytest.raises(StoreError):
        store.write("../escape.md", "bad")

    # 多线程并发追加不丢行
    def worker(i: int) -> None:
        for j in range(10):
            store.append_lines("entities/api-gateway.md", f"- fact-{i}-{j}\n")

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    lines = [l for l in store.read("entities/api-gateway.md").splitlines() if l.startswith("- fact-")]
    assert len(lines) == 60


def test_custom_store_provider_dynamic_loading() -> None:
    import sys

    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))

    cfg = StoreConfig(
        type="examples.custom_store_provider:MemoryDictStore",
        name="in-mem-test",
    )
    store = create_store(cfg)
    assert store.provider_type == "memory-example"
    store.write("entities/demo.md", "hello")
    assert store.read("entities/demo.md") == "hello"
    assert store.edit("entities/demo.md", "hello", "world") is True
    assert store.read("entities/demo.md") == "world"


def test_entity_model_default_and_custom_yaml() -> None:
    default_model = default_tech_entity_model()
    assert "service" in default_model.type_ids
    assert "api" in default_model.type_ids
    assert "config" in default_model.type_ids

    schema = render_schema(default_model)
    assert "service" in schema
    assert "CONFLICT" in schema

    custom = EntityModel.from_yaml_file(REPO_ROOT / "examples/custom-entity-model-business.yaml")
    assert custom.name == "business-ops"
    assert "policy" in custom.type_ids
    assert "service" not in custom.type_ids


def test_ingest_and_batcher(tmp_path: Path) -> None:
    docs, skipped = normalize_directory(REPO_ROOT / "examples/sample-tech-docs")
    assert len(docs) == 3
    assert skipped == []
    assert all(d.text.startswith("[SOURCE:") for d in docs)

    # 用较小的 max_chars 测试自动切批
    batches = create_batches(docs, staging_dir=tmp_path / "staging", max_chars=900)
    assert len(batches) >= 2
    assert all(b.directory.exists() for b in batches)


def test_toolbox_protections(tmp_path: Path) -> None:
    store = LocalStore(tmp_path / "wiki")
    store.write("_schema.md", "schema content")
    store.write("entities/svc.md", "hello world\n")

    rw_box = WikiToolbox(store, read_only=False)
    err = rw_box.dispatch("wiki_write", {"path": "_schema.md", "content": "hacked"})
    assert err.startswith("ERROR:")
    assert store.read("_schema.md") == "schema content"

    ro_box = WikiToolbox(store, read_only=True)
    err2 = ro_box.dispatch("wiki_write", {"path": "entities/svc.md", "content": "x"})
    assert err2.startswith("ERROR:")
    grep_res = ro_box.dispatch("wiki_grep", {"pattern": "hello"})
    assert "entities/svc.md:1:" in grep_res


class _MockPipelineExecutor(BaseExecutor):
    """模拟四阶段写入真实格式的 Knowledge Wiki（含冲突、取代值、存根与红链）。"""

    executor_type = "mock"

    def run(
        self,
        *,
        stage: str,
        system_prompt: str,
        user_prompt: str,
        wiki_store: LocalStore,
        corpus_dir: Path | None = None,
        read_only: bool = False,
    ) -> AgentResult:
        written: list[str] = []
        if stage == "extract":
            wiki_store.write(
                "entities/nebula-gateway.md",
                """---
name: nebula-gateway
description: 公司统一 API 入口网关，负责鉴权、限流与灰度路由
aliases: ["Nebula Gateway", "统一网关"]
metadata:
  type: service
---

## 核心职责
- 负责 TLS 终止、JWT 鉴权（依赖 [[auth-service]]）与计量上报（依赖 [[billing-metering]]） [source: 01-architecture | as-of: 2026-01-15]
- 暴露统一推理端点 [[post-v2-chat-completions]] [source: 01-architecture | as-of: 2026-01-15]

## 限流与冲突
- 免费版默认限流为每分钟 60 次请求 [source: 01-architecture | as-of: 2026-01-15]
- CONFLICT: 01-architecture (2026-01-15) 称企业版默认限流为 3000 RPM；02-release-v2-4 (2026-03-10) 称调整为 2000 RPM；03-ops-handbook (2026-03-18) 称企业版默认限流为 5000 RPM [source: 01-architecture, 02-release-v2-4, 03-ops-handbook | as-of: 2026-03-18]

## 超时配置演进
- 旧配置 GATEWAY_UPSTREAM_TIMEOUT_MS 默认 30000ms (valid_from=2026-01-15, valid_to=2026-03-10) [source: 01-architecture | as-of: 2026-01-15]
- 新配置 [[upstream-read-timeout-ms]] 默认 60000ms (valid_from=2026-03-10, valid_to=open) [source: 02-release-v2-4 | as-of: 2026-03-10]
""",
            )
            wiki_store.write(
                "entities/auth-service.md",
                """---
name: auth-service
description: JWT Token 鉴权服务
aliases: ["Auth Service"]
metadata:
  type: service
---

## 核心职责
- 校验 [[nebula-gateway]] 转发的 JWT Token，过期返回 ERR_TOKEN_EXPIRED [source: 03-ops-handbook | as-of: 2026-03-18]
""",
            )
            wiki_store.write(
                "entities/upstream-read-timeout-ms.md",
                """---
name: upstream-read-timeout-ms
description: 网关上游读取超时配置项（取代 GATEWAY_UPSTREAM_TIMEOUT_MS）
aliases: ["UPSTREAM_READ_TIMEOUT_MS"]
metadata:
  type: config
---

## 配置规则
- 默认值 60000ms (valid_from=2026-03-10, valid_to=open) [source: 02-release-v2-4 | as-of: 2026-03-10]
""",
            )
            wiki_store.write(
                "entities/post-v2-chat-completions.md",
                """---
name: post-v2-chat-completions
description: 统一推理代理 HTTP 接口
aliases: ["POST /v2/chat/completions"]
metadata:
  type: api
---

## 接口契约
- 由 [[nebula-gateway]] 提供，需要 Bearer Token [source: 01-architecture | as-of: 2026-01-15]
""",
            )
            wiki_store.write(
                "entities/gw-dup.md",
                "---\nname: gw-dup\ndescription: 重复节点\nmetadata:\n  type: service\n---\n- 临时重复\n",
            )
            wiki_store.write(
                "relations/01-architecture.md",
                "[[nebula-gateway]] | depends_on | [[auth-service]] | valid_from=2026-01-15 | valid_to=open | [source: 01-architecture]\n"
                "[[nebula-gateway]] | exposes | [[post-v2-chat-completions]] | valid_from=2026-01-15 | valid_to=open | [source: 01-architecture]\n"
                "[[nebula-gateway]] | reports_to | [[billing-metering]] | valid_from=2026-01-15 | valid_to=open | [source: 01-architecture]\n",
            )
            wiki_store.write(
                "metrics/01-architecture.md",
                "企业版默认限流 | 3000 RPM | 按组织维度 | v2.3 | [source: 01-architecture]\n"
                "网关 SLA | 99.95% | 核心可用性目标 | 2026 | [source: 01-architecture]\n",
            )
            wiki_store.write(
                "metrics/03-ops-handbook.md",
                "企业版默认限流 | 5000 RPM | 按全局租户池 | 2026-03 | [source: 03-ops-handbook]\n",
            )
            wiki_store.write(
                "open_questions/02-release-v2-4.md",
                "- [OPEN] [[billing-metering]] 切换到 metering.events.v3 的时间表是什么？ [source: 02-release-v2-4]\n",
            )
            written.append("entities/nebula-gateway.md")
        elif stage == "resolve":
            wiki_store.write(
                "open_questions/02-release-v2-4.md",
                "- [CONFIRMED UNRESOLVABLE] [[billing-metering]] 切换到 metering.events.v3 的时间表是什么？（需补充：计费团队排期文档）\n",
            )
            written.append("open_questions/02-release-v2-4.md")
        elif stage == "organize":
            wiki_store.write("entities/gw-dup.md", "MOVED TO [[nebula-gateway]]\n")
            wiki_store.write(
                "_index.md",
                """# Knowledge Wiki 总目录

## 阅读起点
- 核心入口服务：[[nebula-gateway]]
- 关键冲突与风险：参见 `escalations.md`

## 服务 (service)
- [[nebula-gateway]] — 公司统一 API 入口网关
- [[auth-service]] — JWT Token 鉴权服务

## 接口与配置 (api / config)
- [[post-v2-chat-completions]] — 统一推理代理接口
- [[upstream-read-timeout-ms]] — 上游读取超时配置
""",
            )
            wiki_store.write(
                "escalations.md",
                "# 关键冲突与风险清单\n\n- **高优冲突**：[[nebula-gateway]] 企业版默认限流在三份文档中存在 3000 / 2000 / 5000 RPM 三个不同数值。\n",
            )
            wiki_store.write(
                "SKILL.md",
                "---\nname: nebula-wiki\ndescription: Nebula Gateway 技术文档知识库\n---\n\n请先读 `_index.md` 定位节点，再按需阅读。\n",
            )
            written.extend(["_index.md", "escalations.md", "SKILL.md"])

        return AgentResult(
            stage=stage,
            executor_type="mock",
            model="mock-model",
            output_text="ok",
            input_tokens=100,
            output_tokens=50,
            turns=1,
            files_written=written,
            duration_seconds=0.01,
        )


def test_end_to_end_orchestrator_graph_and_node_render(tmp_path: Path) -> None:
    cfg = KwikiConfig()
    cfg.store.path = str(tmp_path / "nebula-wiki")
    store = LocalStore(cfg.store.resolved_local_path())

    orch = WikiOrchestrator(cfg, store=store, executor=_MockPipelineExecutor())
    summary = orch.build(REPO_ROOT / "examples/sample-tech-docs")

    assert summary.stages_run == ["extract", "resolve", "analyze", "organize"]
    assert "entities/gw-dup.md" in summary.swept_stubs
    assert not store.exists("entities/gw-dup.md")
    assert store.exists("_build_meta.json")

    # 图谱数据抽取与冲突识别验证
    graph = extract_graph_data(store, fallback_entity_model=cfg.entity_model)
    assert graph["stats"]["entities"] == 4
    assert graph["stats"]["redlinks"] == 1  # billing-metering
    assert graph["stats"]["conflicts"] >= 2  # 事实冲突 + 指标口径差异
    assert graph["stats"]["supersededItems"] >= 1
    assert any(c["kind"] == "fact_conflict" for c in graph["conflicts"])
    assert any(c["kind"] == "metric_discrepancy" for c in graph["conflicts"])

    # Lint 检查验证
    files = {rel: store.read(rel) for rel in store.list_files() if rel.endswith(".md")}
    lint = wiki_lint(files, allowed_entity_types=set(cfg.entity_model.type_ids))
    assert lint.leftover_stubs == []
    assert lint.invalid_entity_types == []
    assert any(b["target"] == "billing-metering" for b in lint.broken_links)

    # 调用真实 Node.js build.mjs 生成离线单文件 HTML
    out_html = render_wiki_html(store, output_path=tmp_path / "nebula-wiki/index.html")
    assert out_html.is_file()
    html_text = out_html.read_text(encoding="utf-8")
    assert "window.__WIKI_DATA__" in html_text
    assert "nebula-gateway" in html_text
    assert "3000 RPM" in html_text
    assert len(html_text) > 100_000  # 包含打包后的 Cytoscape.js + marked
