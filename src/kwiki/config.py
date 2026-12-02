"""配置加载与合并（配置文件 + 环境变量 + CLI 参数）。"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

from kwiki.entity_model import EntityModel, default_tech_entity_model


DEFAULT_WIKI_NAME = "knowledge-wiki"


@dataclass
class StoreConfig:
    type: str = "local"
    name: str = DEFAULT_WIKI_NAME
    path: str = ""
    options: dict[str, Any] = field(default_factory=dict)

    def resolved_local_path(self) -> Path:
        if self.path:
            return Path(self.path).expanduser().resolve()
        folder = self.name.strip() or DEFAULT_WIKI_NAME
        return (Path.cwd() / folder).resolve()


@dataclass
class CliExecutorConfig:
    claude_bin: str = "claude"
    codex_bin: str = "codex"
    extra_args: list[str] = field(default_factory=list)
    timeout_seconds: int = 900


@dataclass
class ExecutorConfig:
    type: str = "openai"  # openai | claude-cli | codex-cli
    api_key_env: str = "OPENAI_API_KEY"
    base_url: str = ""
    model: str = "gpt-4o-mini"
    stage_models: dict[str, str] = field(default_factory=dict)
    max_turns: int = 40
    temperature: float = 0.1
    cli: CliExecutorConfig = field(default_factory=CliExecutorConfig)

    def model_for(self, stage: str) -> str:
        override = (self.stage_models or {}).get(stage, "").strip()
        if override:
            return override
        env_stage = os.getenv(f"KWIKI_{stage.upper()}_MODEL", "").strip()
        if env_stage:
            return env_stage
        env_model = os.getenv("OPENAI_MODEL", "").strip()
        if env_model:
            return env_model
        # 自动回退 DeepSeek 时，若仍为默认 gpt-4o-mini 则切到 deepseek-chat
        if (
            self.model == "gpt-4o-mini"
            and not os.getenv("OPENAI_API_KEY")
            and os.getenv("DEEPSEEK_API_KEY")
        ):
            return "deepseek-chat"
        return self.model

    def resolve_api_key(self) -> str:
        # 优先取配置的 api_key_env，其次回退常见兼容环境变量
        for env_name in [self.api_key_env, "OPENAI_API_KEY", "DEEPSEEK_API_KEY"]:
            if not env_name:
                continue
            val = os.getenv(env_name, "").strip()
            if val:
                return val
        return ""

    def resolve_base_url(self) -> str:
        if self.base_url.strip():
            return self.base_url.strip()
        env_url = os.getenv("OPENAI_BASE_URL", "").strip()
        if env_url:
            return env_url
        if not os.getenv("OPENAI_API_KEY") and os.getenv("DEEPSEEK_API_KEY"):
            return "https://api.deepseek.com/v1"
        return ""


@dataclass
class PipelineConfig:
    batch_max_chars: int = 100_000
    concurrency: int = 4
    resolve_limit: int = 10
    max_retries: int = 1
    budget_usd: float = 0.0
    auto_render: bool = True
    render_output: str = "index.html"


@dataclass
class KwikiConfig:
    store: StoreConfig = field(default_factory=StoreConfig)
    executor: ExecutorConfig = field(default_factory=ExecutorConfig)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)
    entity_model: EntityModel = field(default_factory=default_tech_entity_model)


def load_config(
    config_path: Path | None = None,
    entity_model_path: Path | None = None,
) -> KwikiConfig:
    """从 YAML 文件和环境变量加载配置。"""
    load_dotenv(override=False)

    raw: dict[str, Any] = {}
    if config_path is not None:
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
    else:
        for candidate in [Path("kwiki.config.yaml"), Path("kwiki.config.yml")]:
            if candidate.exists():
                raw = yaml.safe_load(candidate.read_text(encoding="utf-8")) or {}
                break

    store_raw = raw.get("store") or {}
    store_cfg = StoreConfig(
        type=str(store_raw.get("type") or "local"),
        name=str(store_raw.get("name") or DEFAULT_WIKI_NAME),
        path=str(store_raw.get("path") or ""),
        options=dict(store_raw.get("options") or {}),
    )

    exec_raw = raw.get("executor") or {}
    cli_raw = exec_raw.get("cli") or {}
    exec_cfg = ExecutorConfig(
        type=str(os.getenv("KWIKI_EXECUTOR") or exec_raw.get("type") or "openai"),
        api_key_env=str(exec_raw.get("api_key_env") or "OPENAI_API_KEY"),
        base_url=str(exec_raw.get("base_url") or ""),
        model=str(exec_raw.get("model") or "gpt-4o-mini"),
        stage_models=dict(exec_raw.get("stage_models") or {}),
        max_turns=int(exec_raw.get("max_turns") or 40),
        temperature=float(exec_raw.get("temperature", 0.1)),
        cli=CliExecutorConfig(
            claude_bin=str(cli_raw.get("claude_bin") or "claude"),
            codex_bin=str(cli_raw.get("codex_bin") or "codex"),
            extra_args=list(cli_raw.get("extra_args") or []),
            timeout_seconds=int(cli_raw.get("timeout_seconds") or 900),
        ),
    )

    pipe_raw = raw.get("pipeline") or {}
    pipe_cfg = PipelineConfig(
        batch_max_chars=int(pipe_raw.get("batch_max_chars") or 100_000),
        concurrency=int(pipe_raw.get("concurrency") or 4),
        resolve_limit=int(pipe_raw.get("resolve_limit") or 10),
        max_retries=int(pipe_raw.get("max_retries", 1)),
        budget_usd=float(pipe_raw.get("budget_usd", 0.0)),
        auto_render=bool(pipe_raw.get("auto_render", True)),
        render_output=str(pipe_raw.get("render_output") or "index.html"),
    )

    if entity_model_path is not None:
        entity_model = EntityModel.from_yaml_file(entity_model_path)
    elif raw.get("entity_model"):
        entity_model = EntityModel.from_dict(raw["entity_model"])
    else:
        entity_model = default_tech_entity_model()

    return KwikiConfig(
        store=store_cfg,
        executor=exec_cfg,
        pipeline=pipe_cfg,
        entity_model=entity_model,
    )
