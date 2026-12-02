"""多执行器抽象：支持 OpenAI 兼容 API（默认）、Claude CLI (`claude -p`) 与 Codex CLI (`codex exec`)。"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kwiki.agent.tools import WikiToolbox
from kwiki.config import ExecutorConfig
from kwiki.store.local import LocalStore


@dataclass
class AgentResult:
    stage: str
    executor_type: str
    model: str
    output_text: str
    input_tokens: int = 0
    output_tokens: int = 0
    turns: int = 0
    tool_calls: int = 0
    files_written: list[str] = field(default_factory=list)
    duration_seconds: float = 0.0


class BaseExecutor(ABC):
    """单个 Agent 任务的执行器基类。"""

    executor_type: str = "base"

    @abstractmethod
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
        """在指定 Wiki 目录上运行一次 Agent 会话。"""


class OpenAIExecutor(BaseExecutor):
    """默认执行器：通过 OpenAI 兼容 Chat Completions API + 内置并发安全工具运行。"""

    executor_type = "openai"

    def __init__(self, cfg: ExecutorConfig) -> None:
        self.cfg = cfg

    def _build_client(self) -> Any:
        from openai import OpenAI

        api_key = self.cfg.resolve_api_key()
        if not api_key:
            raise RuntimeError(
                f"未找到 API Key。请设置环境变量 {self.cfg.api_key_env}（或 OPENAI_API_KEY / DEEPSEEK_API_KEY），"
                "或切换到 --executor claude-cli / codex-cli。"
            )
        base_url = self.cfg.resolve_base_url()
        kwargs: dict[str, Any] = {"api_key": api_key}
        if base_url:
            kwargs["base_url"] = base_url
        return OpenAI(**kwargs)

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
        t0 = time.monotonic()
        client = self._build_client()
        model = self.cfg.model_for(stage)
        toolbox = WikiToolbox(
            wiki_store=wiki_store,
            corpus_dir=corpus_dir,
            read_only=read_only,
        )
        tools = toolbox.openai_tools()

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        total_in = 0
        total_out = 0
        final_text = ""
        turns = 0

        for turn in range(1, self.cfg.max_turns + 1):
            turns = turn
            resp = self._call_with_retry(client, model, messages, tools)
            if resp.usage:
                total_in += int(getattr(resp.usage, "prompt_tokens", 0) or 0)
                total_out += int(getattr(resp.usage, "completion_tokens", 0) or 0)

            choice = resp.choices[0]
            msg = choice.message
            tool_calls = getattr(msg, "tool_calls", None) or []

            assistant_entry: dict[str, Any] = {
                "role": "assistant",
                "content": msg.content or "",
            }
            if tool_calls:
                assistant_entry["tool_calls"] = [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in tool_calls
                ]
            messages.append(assistant_entry)

            if not tool_calls:
                final_text = msg.content or ""
                break

            for tc in tool_calls:
                result_str = toolbox.dispatch(tc.function.name, tc.function.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result_str,
                    }
                )
        else:
            # 达到最大轮数，请求收尾摘要
            messages.append(
                {
                    "role": "user",
                    "content": "已达到工具调用上限，请停止继续修改，直接输出当前已完成工作的简洁总结。",
                }
            )
            resp = self._call_with_retry(client, model, messages, tools=None)
            if resp.usage:
                total_in += int(getattr(resp.usage, "prompt_tokens", 0) or 0)
                total_out += int(getattr(resp.usage, "completion_tokens", 0) or 0)
            final_text = resp.choices[0].message.content or ""

        return AgentResult(
            stage=stage,
            executor_type=self.executor_type,
            model=model,
            output_text=final_text,
            input_tokens=total_in,
            output_tokens=total_out,
            turns=turns,
            tool_calls=toolbox.tool_call_count,
            files_written=sorted(toolbox.files_written),
            duration_seconds=round(time.monotonic() - t0, 2),
        )

    def _call_with_retry(
        self,
        client: Any,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
    ) -> Any:
        last_exc: Exception | None = None
        for attempt in range(4):
            try:
                kwargs: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "temperature": self.cfg.temperature,
                }
                if tools:
                    kwargs["tools"] = tools
                    kwargs["tool_choice"] = "auto"
                return client.chat.completions.create(**kwargs)
            except Exception as exc:
                last_exc = exc
                if attempt == 3:
                    raise
                time.sleep(min(2.0 ** attempt, 12.0))
        raise RuntimeError(f"LLM 请求失败: {last_exc}")


class ClaudeCliExecutor(BaseExecutor):
    """本地执行器：调用 `claude -p` 直接在本地目录操作文件。"""

    executor_type = "claude-cli"

    def __init__(self, cfg: ExecutorConfig) -> None:
        self.cfg = cfg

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
        t0 = time.monotonic()
        binary = self.cfg.cli.claude_bin
        if shutil.which(binary) is None:
            raise RuntimeError(f"未在 PATH 中找到 '{binary}'，请先安装 Claude Code CLI。")

        before_files = set(wiki_store.list_files())
        allowed = "Read,Glob,Grep" if read_only else "Read,Write,Edit,Glob,Grep"

        env_note = f"\n\n[运行时路径说明]\n- Wiki 根目录（当前工作目录）: {wiki_store.root}\n"
        if corpus_dir is not None:
            env_note += f"- 只读原始语料目录: {corpus_dir.resolve()}（严禁修改其中的任何文件）\n"
        env_note += "- 严禁修改 _schema.md。\n"

        cmd = [
            binary,
            "-p",
            user_prompt + env_note,
            "--append-system-prompt",
            system_prompt,
            "--allowedTools",
            allowed,
            "--permission-mode",
            "bypassPermissions",
            "--output-format",
            "json",
        ]
        if corpus_dir is not None:
            cmd.extend(["--add-dir", str(corpus_dir.resolve())])

        model_override = (self.cfg.stage_models or {}).get(stage, "").strip()
        if model_override:
            cmd.extend(["--model", model_override])
        cmd.extend(self.cfg.cli.extra_args)

        proc = subprocess.run(
            cmd,
            cwd=str(wiki_store.root),
            capture_output=True,
            text=True,
            timeout=self.cfg.cli.timeout_seconds,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"claude-cli 执行失败 (exit={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()[:500]}"
            )

        output_text = proc.stdout.strip()
        in_tok = 0
        out_tok = 0
        turns = 1
        try:
            payload = json.loads(output_text)
            if isinstance(payload, dict):
                output_text = str(payload.get("result") or payload.get("content") or output_text)
                usage = payload.get("usage") or {}
                in_tok = int(usage.get("input_tokens") or 0)
                out_tok = int(usage.get("output_tokens") or 0)
                turns = int(payload.get("num_turns") or 1)
        except json.JSONDecodeError:
            pass

        after_files = set(wiki_store.list_files())
        return AgentResult(
            stage=stage,
            executor_type=self.executor_type,
            model=model_override or "claude-cli-default",
            output_text=output_text,
            input_tokens=in_tok,
            output_tokens=out_tok,
            turns=turns,
            files_written=sorted(after_files - before_files),
            duration_seconds=round(time.monotonic() - t0, 2),
        )


class CodexCliExecutor(BaseExecutor):
    """本地执行器：调用 `codex exec` 直接在本地目录操作文件。"""

    executor_type = "codex-cli"

    def __init__(self, cfg: ExecutorConfig) -> None:
        self.cfg = cfg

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
        t0 = time.monotonic()
        binary = self.cfg.cli.codex_bin
        if shutil.which(binary) is None:
            raise RuntimeError(f"未在 PATH 中找到 '{binary}'，请先安装 Codex CLI。")

        before_files = set(wiki_store.list_files())
        sandbox_mode = "read-only" if read_only else "workspace-write"

        combined_prompt = (
            f"# 系统指令\n{system_prompt}\n\n"
            f"# 运行时路径说明\n"
            f"- Wiki 根目录（当前工作目录）: {wiki_store.root}\n"
            + (
                f"- 只读原始语料目录: {corpus_dir.resolve()}（严禁修改其中的任何文件）\n"
                if corpus_dir is not None
                else ""
            )
            + "- 严禁修改 _schema.md。\n\n"
            f"# 本次任务\n{user_prompt}\n"
        )

        cmd = [
            binary,
            "exec",
            "--sandbox",
            sandbox_mode,
            "-C",
            str(wiki_store.root),
        ]
        if corpus_dir is not None:
            cmd.extend(["--add-dir", str(corpus_dir.resolve())])
        model_override = (self.cfg.stage_models or {}).get(stage, "").strip()
        if model_override:
            cmd.extend(["--model", model_override])
        cmd.extend(self.cfg.cli.extra_args)
        cmd.append(combined_prompt)

        proc = subprocess.run(
            cmd,
            cwd=str(wiki_store.root),
            capture_output=True,
            text=True,
            timeout=self.cfg.cli.timeout_seconds,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"codex-cli 执行失败 (exit={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()[:500]}"
            )

        after_files = set(wiki_store.list_files())
        return AgentResult(
            stage=stage,
            executor_type=self.executor_type,
            model=model_override or "codex-cli-default",
            output_text=proc.stdout.strip(),
            turns=1,
            files_written=sorted(after_files - before_files),
            duration_seconds=round(time.monotonic() - t0, 2),
        )


def create_executor(cfg: ExecutorConfig) -> BaseExecutor:
    etype = (cfg.type or "openai").strip().lower()
    if etype == "openai":
        return OpenAIExecutor(cfg)
    if etype in ("claude", "claude-cli", "claude_cli"):
        return ClaudeCliExecutor(cfg)
    if etype in ("codex", "codex-cli", "codex_cli"):
        return CodexCliExecutor(cfg)
    raise ValueError(f"不支持的执行器类型: '{cfg.type}'。可选: openai, claude-cli, codex-cli")
