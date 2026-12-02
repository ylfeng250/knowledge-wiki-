"""面向 OpenAI Tool Calling 的本地 Wiki / Corpus 沙箱文件工具集。"""

from __future__ import annotations

import fnmatch
import json
import re
from pathlib import Path
from typing import Any

from kwiki.store.local import LocalStore, normalize_rel_path


PROTECTED_FILES = {"_schema.md"}


class WikiToolbox:
    """将 LocalStore 和只读语料目录封装为 OpenAI function tools。"""

    def __init__(
        self,
        wiki_store: LocalStore,
        corpus_dir: Path | None = None,
        read_only: bool = False,
    ) -> None:
        self.wiki_store = wiki_store
        self.corpus_dir = corpus_dir.expanduser().resolve() if corpus_dir else None
        self.read_only = read_only
        self.files_written: set[str] = set()
        self.tool_call_count: int = 0

    def openai_tools(self) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = [
            {
                "type": "function",
                "function": {
                    "name": "wiki_list",
                    "description": "列出 Wiki 目录中的文件，支持按前缀或 glob 模式筛选。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "prefix": {
                                "type": "string",
                                "description": "相对路径前缀，例如 'entities/' 或留空列出全部。",
                            },
                            "pattern": {
                                "type": "string",
                                "description": "可选 glob 匹配模式，例如 '*gateway*'。",
                            },
                        },
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "wiki_read",
                    "description": "按行范围读取 Wiki 中的指定文件（返回带行号文本和总行数）。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "path": {
                                "type": "string",
                                "description": "Wiki 内相对路径，例如 '_schema.md' 或 'entities/api-gateway.md'。",
                            },
                            "start_line": {
                                "type": "integer",
                                "description": "起始行号（从 1 开始，默认 1）。",
                            },
                            "end_line": {
                                "type": "integer",
                                "description": "结束行号（默认 250）。",
                            },
                        },
                        "required": ["path"],
                    },
                },
            },
            {
                "type": "function",
                "function": {
                    "name": "wiki_grep",
                    "description": "在 Wiki 文件中按正则或关键字搜索匹配行。",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "pattern": {
                                "type": "string",
                                "description": "正则表达式或关键词。",
                            },
                            "prefix": {
                                "type": "string",
                                "description": "可选路径前缀限制搜索范围，例如 'entities/'。",
                            },
                            "case_sensitive": {
                                "type": "boolean",
                                "description": "是否区分大小写（默认 false）。",
                            },
                        },
                        "required": ["pattern"],
                    },
                },
            },
        ]

        if not self.read_only:
            tools.extend(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "wiki_write",
                            "description": "创建或完整写入一个 Wiki 文件（不可修改 _schema.md）。新建实体前务必先 wiki_list 避免重复。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string", "description": "Wiki 内相对路径。"},
                                    "content": {"type": "string", "description": "完整 UTF-8 文件内容。"},
                                },
                                "required": ["path", "content"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "wiki_edit",
                            "description": "对已有 Wiki 文件做精确查找替换（并发安全，带文件锁）。共享实体页优先使用本工具或 wiki_append。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string", "description": "Wiki 内相对路径。"},
                                    "old_text": {"type": "string", "description": "原文件中需要被替换的精确片段。"},
                                    "new_text": {"type": "string", "description": "替换后的新片段。"},
                                    "replace_all": {
                                        "type": "boolean",
                                        "description": "是否替换全部出现处（默认 false）。",
                                    },
                                },
                                "required": ["path", "old_text", "new_text"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "wiki_append",
                            "description": "并发安全地向 Wiki 文件末尾追加内容（文件不存在时自动创建）。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {"type": "string", "description": "Wiki 内相对路径。"},
                                    "content": {"type": "string", "description": "要追加的文本内容。"},
                                },
                                "required": ["path", "content"],
                            },
                        },
                    },
                ]
            )

        if self.corpus_dir is not None:
            tools.extend(
                [
                    {
                        "type": "function",
                        "function": {
                            "name": "corpus_list",
                            "description": "列出只读原始语料目录中的文档文件。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "subdir": {
                                        "type": "string",
                                        "description": "可选子目录（例如 'batch-001'），留空列出当前语料目录全部文件。",
                                    }
                                },
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "corpus_read",
                            "description": "按行范围读取只读原始文档内容（请完整分页阅读，勿中途跳过）。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "path": {
                                        "type": "string",
                                        "description": "corpus_list 返回的相对路径。",
                                    },
                                    "start_line": {
                                        "type": "integer",
                                        "description": "起始行号（从 1 开始，默认 1）。",
                                    },
                                    "end_line": {
                                        "type": "integer",
                                        "description": "结束行号（默认 300）。",
                                    },
                                },
                                "required": ["path"],
                            },
                        },
                    },
                    {
                        "type": "function",
                        "function": {
                            "name": "corpus_grep",
                            "description": "在只读原始文档中按关键词或正则检索匹配行。",
                            "parameters": {
                                "type": "object",
                                "properties": {
                                    "pattern": {"type": "string", "description": "正则或关键词。"},
                                    "subdir": {"type": "string", "description": "可选子目录限制范围。"},
                                },
                                "required": ["pattern"],
                            },
                        },
                    },
                ]
            )

        return tools

    def _resolve_corpus_path(self, rel: str) -> Path:
        if self.corpus_dir is None:
            raise ValueError("当前会话未挂载原始语料目录")
        norm = normalize_rel_path(rel)
        full = (self.corpus_dir / norm).resolve()
        if full != self.corpus_dir and self.corpus_dir not in full.parents:
            raise ValueError(f"语料路径越界: {rel}")
        return full

    @staticmethod
    def _slice_lines(text: str, start_line: int, end_line: int) -> str:
        lines = text.splitlines()
        total = len(lines)
        start = max(1, int(start_line or 1))
        end = min(total, max(start, int(end_line or (start + 249))))
        if total == 0:
            return "(空文件，共 0 行)"
        if start > total:
            return f"(请求起始行 {start} 超出文件总行数 {total})"
        numbered = [f"{i}: {lines[i - 1]}" for i in range(start, end + 1)]
        header = f"[行 {start}-{end} / 共 {total} 行]"
        if end < total:
            header += f" (还有 {total - end} 行，请继续翻页)"
        return header + "\n" + "\n".join(numbered)

    def dispatch(self, name: str, raw_arguments: str | dict[str, Any]) -> str:
        """执行一次工具调用并返回字符串结果。"""
        self.tool_call_count += 1
        try:
            args = (
                json.loads(raw_arguments)
                if isinstance(raw_arguments, str)
                else dict(raw_arguments or {})
            )
        except json.JSONDecodeError as exc:
            return f"ERROR: 工具参数 JSON 解析失败: {exc}"

        try:
            if name == "wiki_list":
                prefix = str(args.get("prefix") or "")
                pattern = str(args.get("pattern") or "")
                files = self.wiki_store.list_files(prefix=prefix)
                if pattern:
                    files = [f for f in files if fnmatch.fnmatch(f, pattern) or fnmatch.fnmatch(Path(f).name, pattern)]
                return "\n".join(files) if files else "(无匹配文件)"

            if name == "wiki_read":
                path = str(args["path"])
                text = self.wiki_store.read(path)
                return self._slice_lines(text, args.get("start_line", 1), args.get("end_line", 250))

            if name == "wiki_grep":
                pattern = str(args["pattern"])
                prefix = str(args.get("prefix") or "")
                flags = 0 if args.get("case_sensitive") else re.IGNORECASE
                try:
                    regex = re.compile(pattern, flags)
                except re.error:
                    regex = re.compile(re.escape(pattern), flags)
                matches: list[str] = []
                for rel in self.wiki_store.list_files(prefix=prefix):
                    if not rel.endswith((".md", ".txt", ".yaml", ".yml", ".json")):
                        continue
                    try:
                        lines = self.wiki_store.read(rel).splitlines()
                    except Exception:
                        continue
                    for idx, line in enumerate(lines, start=1):
                        if regex.search(line):
                            matches.append(f"{rel}:{idx}: {line[:240]}")
                            if len(matches) >= 80:
                                matches.append("... (已截断，最多返回 80 条匹配)")
                                return "\n".join(matches)
                return "\n".join(matches) if matches else "(无匹配结果)"

            if name == "wiki_write":
                if self.read_only:
                    return "ERROR: 当前为只读模式，禁止写入。"
                norm = normalize_rel_path(str(args["path"]))
                if norm in PROTECTED_FILES:
                    return f"ERROR: {norm} 为受保护的 schema 文件，禁止修改。"
                content = str(args["content"])
                if len(content.encode("utf-8")) > 100 * 1024:
                    return "ERROR: 单个文件不得超过 100 KB，请拆分为多个关联文件。"
                self.wiki_store.write(norm, content)
                self.files_written.add(norm)
                return f"OK: 已写入 {norm} ({len(content)} 字符)"

            if name == "wiki_edit":
                if self.read_only:
                    return "ERROR: 当前为只读模式，禁止编辑。"
                norm = normalize_rel_path(str(args["path"]))
                if norm in PROTECTED_FILES:
                    return f"ERROR: {norm} 为受保护的 schema 文件，禁止修改。"
                ok = self.wiki_store.edit(
                    norm,
                    str(args["old_text"]),
                    str(args["new_text"]),
                    replace_all=bool(args.get("replace_all", False)),
                )
                if not ok:
                    return f"ERROR: 在 {norm} 中未找到完全匹配的 old_text，请先 wiki_read 确认当前文本。"
                self.files_written.add(norm)
                return f"OK: 已更新 {norm}"

            if name == "wiki_append":
                if self.read_only:
                    return "ERROR: 当前为只读模式，禁止追加。"
                norm = normalize_rel_path(str(args["path"]))
                if norm in PROTECTED_FILES:
                    return f"ERROR: {norm} 为受保护的 schema 文件，禁止修改。"
                self.wiki_store.append_lines(norm, str(args["content"]))
                self.files_written.add(norm)
                return f"OK: 已追加到 {norm}"

            if name == "corpus_list":
                if self.corpus_dir is None:
                    return "ERROR: 未挂载原始语料目录。"
                sub = str(args.get("subdir") or "").strip()
                base = self._resolve_corpus_path(sub) if sub else self.corpus_dir
                if not base.exists():
                    return f"ERROR: 目录不存在: {sub}"
                files = [
                    p.relative_to(self.corpus_dir).as_posix()
                    for p in sorted(base.rglob("*"))
                    if p.is_file() and not p.name.startswith(".")
                ]
                return "\n".join(files) if files else "(空目录)"

            if name == "corpus_read":
                full = self._resolve_corpus_path(str(args["path"]))
                if not full.is_file():
                    return f"ERROR: 语料文件不存在: {args['path']}"
                text = full.read_text(encoding="utf-8", errors="replace")
                return self._slice_lines(text, args.get("start_line", 1), args.get("end_line", 300))

            if name == "corpus_grep":
                if self.corpus_dir is None:
                    return "ERROR: 未挂载原始语料目录。"
                pattern = str(args["pattern"])
                sub = str(args.get("subdir") or "").strip()
                base = self._resolve_corpus_path(sub) if sub else self.corpus_dir
                try:
                    regex = re.compile(pattern, re.IGNORECASE)
                except re.error:
                    regex = re.compile(re.escape(pattern), re.IGNORECASE)
                matches = []
                for p in sorted(base.rglob("*")):
                    if not p.is_file() or p.name.startswith("."):
                        continue
                    rel = p.relative_to(self.corpus_dir).as_posix()
                    for idx, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                        if regex.search(line):
                            matches.append(f"{rel}:{idx}: {line[:240]}")
                            if len(matches) >= 80:
                                matches.append("... (已截断，最多返回 80 条匹配)")
                                return "\n".join(matches)
                return "\n".join(matches) if matches else "(无匹配结果)"

            return f"ERROR: 未知工具 '{name}'"
        except Exception as exc:
            return f"ERROR: {type(exc).__name__}: {exc}"
