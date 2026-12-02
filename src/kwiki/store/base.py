"""存储 Provider 抽象接口。

所有存储后端（本地目录、S3/OSS、Git、数据库等）都实现此接口。
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path


class StoreError(RuntimeError):
    """存储操作异常。"""


class StoreProvider(ABC):
    """Knowledge Wiki 存储提供者基类。"""

    provider_type: str = "base"

    @abstractmethod
    def describe(self) -> str:
        """返回面向用户的存储位置描述（如本地路径或 bucket URI）。"""

    @abstractmethod
    def list_files(self, prefix: str = "") -> list[str]:
        """列出存储内匹配前缀的相对路径（使用 POSIX 斜杠，不带前导 /）。"""

    @abstractmethod
    def exists(self, rel_path: str) -> bool:
        """判断指定相对路径的文件是否存在。"""

    @abstractmethod
    def read(self, rel_path: str) -> str:
        """读取文件全部文本（UTF-8）。"""

    @abstractmethod
    def write(self, rel_path: str, content: str) -> None:
        """写入或覆盖文件（自动创建父目录）。"""

    @abstractmethod
    def edit(self, rel_path: str, old_text: str, new_text: str, replace_all: bool = False) -> bool:
        """原子查找替换；若未找到 old_text 返回 False，成功返回 True。"""

    @abstractmethod
    def delete(self, rel_path: str) -> None:
        """删除指定文件（不存在时静默忽略）。"""

    def sync_from_local(self, local_dir: Path) -> list[str]:
        """将本地目录中的所有 Wiki 文件发布到当前存储后端。"""
        written: list[str] = []
        root = local_dir.resolve()
        for path in sorted(root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            if rel.startswith(".") or "/." in rel:
                continue
            self.write(rel, path.read_text(encoding="utf-8"))
            written.append(rel)
        return written

    def sync_to_local(self, local_dir: Path) -> list[str]:
        """将当前存储后端中的文件拉取到本地目录（供只读查询或渲染使用）。"""
        local_dir.mkdir(parents=True, exist_ok=True)
        pulled: list[str] = []
        for rel in self.list_files():
            target = (local_dir / rel).resolve()
            if not str(target).startswith(str(local_dir.resolve())):
                raise StoreError(f"检测到非法路径: {rel}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(self.read(rel), encoding="utf-8")
            pulled.append(rel)
        return pulled
