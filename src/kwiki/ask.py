"""只读问答接口：基于已构建的 Knowledge Wiki 低成本回答问题。"""

from __future__ import annotations

import json
import shutil
import tempfile
from pathlib import Path

from kwiki.agent.executors import AgentResult, BaseExecutor, create_executor
from kwiki.config import KwikiConfig
from kwiki.entity_model import EntityModel
from kwiki.pipeline.prompts import analyst_system_prompt
from kwiki.store.base import StoreProvider
from kwiki.store.local import LocalStore
from kwiki.store.registry import create_store


def ask_wiki(
    question: str,
    config: KwikiConfig,
    *,
    store: StoreProvider | None = None,
    executor: BaseExecutor | None = None,
) -> AgentResult:
    """以只读方式挂载 Wiki 并回答单个问题。"""
    target_store = store or create_store(config.store)
    exec_impl = executor or create_executor(config.executor)

    temp_dir: Path | None = None
    if isinstance(target_store, LocalStore):
        read_store = target_store
    else:
        temp_dir = Path(tempfile.mkdtemp(prefix="kwiki-ask-"))
        target_store.sync_to_local(temp_dir)
        read_store = LocalStore(temp_dir)

    try:
        # 优先采用 Wiki 内保存的实体模型元信息
        entity_model = config.entity_model
        if read_store.exists("_entity_model.json"):
            try:
                raw = json.loads(read_store.read("_entity_model.json"))
                entity_model = EntityModel.from_dict(raw)
            except Exception:
                pass

        sys_prompt = analyst_system_prompt(entity_model, exec_impl.executor_type)
        return exec_impl.run(
            stage="ask",
            system_prompt=sys_prompt,
            user_prompt=question,
            wiki_store=read_store,
            corpus_dir=None,
            read_only=True,
        )
    finally:
        if temp_dir is not None:
            shutil.rmtree(temp_dir, ignore_errors=True)
