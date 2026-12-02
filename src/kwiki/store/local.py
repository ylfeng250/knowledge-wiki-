"""本地文件系统 StoreProvider（默认 Provider）。"""

from __future__ import annotations

import shutil
import threading
from pathlib import Path, PurePosixPath

from kwiki.store.base import StoreError, StoreProvider


def normalize_rel_path(rel_path: str) -> str:
    """规范化相对路径，防止路径穿越。"""
    cleaned = rel_path.strip().replace("\\", "/").lstrip("/")
    if not cleaned:
        raise StoreError("路径不能为空")
    parts = PurePosixPath(cleaned).parts
    if any(p in ("..", "") for p in parts):
        raise StoreError(f"非法相对路径: {rel_path}")
    return "/".join(parts)


class LocalStore(StoreProvider):
    """基于本地目录的存储后端，内置按文件粒度的可重入锁保障并发写入安全。"""

    provider_type = "local"

    def __init__(self, root: Path) -> None:
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._meta_lock = threading.Lock()
        self._file_locks: dict[str, threading.RLock] = {}

    def _lock_for(self, norm_path: str) -> threading.RLock:
        with self._meta_lock:
            lock = self._file_locks.get(norm_path)
            if lock is None:
                lock = threading.RLock()
                self._file_locks[norm_path] = lock
            return lock

    def _resolve_safe(self, rel_path: str) -> tuple[str, Path]:
        norm = normalize_rel_path(rel_path)
        full = (self.root / norm).resolve()
        if full != self.root and self.root not in full.parents:
            raise StoreError(f"路径越界: {rel_path}")
        return norm, full

    def describe(self) -> str:
        return f"local://{self.root}"

    def list_files(self, prefix: str = "") -> list[str]:
        norm_prefix = prefix.strip().replace("\\", "/").lstrip("/")
        results: list[str] = []
        if not self.root.exists():
            return results
        for path in sorted(self.root.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(self.root).as_posix()
            # 排除隐藏元数据目录（如 .kwiki-state）
            if any(part.startswith(".") for part in PurePosixPath(rel).parts):
                continue
            if norm_prefix and not rel.startswith(norm_prefix):
                continue
            results.append(rel)
        return results

    def exists(self, rel_path: str) -> bool:
        _, full = self._resolve_safe(rel_path)
        return full.is_file()

    def read(self, rel_path: str) -> str:
        norm, full = self._resolve_safe(rel_path)
        with self._lock_for(norm):
            if not full.is_file():
                raise FileNotFoundError(f"Wiki 中不存在文件: {norm}")
            return full.read_text(encoding="utf-8")

    def write(self, rel_path: str, content: str) -> None:
        norm, full = self._resolve_safe(rel_path)
        with self._lock_for(norm):
            full.parent.mkdir(parents=True, exist_ok=True)
            tmp = full.with_suffix(full.suffix + ".tmp")
            tmp.write_text(content, encoding="utf-8")
            tmp.replace(full)

    def edit(
        self,
        rel_path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> bool:
        norm, full = self._resolve_safe(rel_path)
        with self._lock_for(norm):
            if not full.is_file():
                raise FileNotFoundError(f"Wiki 中不存在文件: {norm}")
            current = full.read_text(encoding="utf-8")
            if old_text not in current:
                return False
            if replace_all:
                updated = current.replace(old_text, new_text)
            else:
                updated = current.replace(old_text, new_text, 1)
            tmp = full.with_suffix(full.suffix + ".tmp")
            tmp.write_text(updated, encoding="utf-8")
            tmp.replace(full)
            return True

    def append_lines(self, rel_path: str, text: str) -> None:
        """并发安全的原子追加，适合向共享文件补充事实行。"""
        norm, full = self._resolve_safe(rel_path)
        with self._lock_for(norm):
            full.parent.mkdir(parents=True, exist_ok=True)
            existing = full.read_text(encoding="utf-8") if full.is_file() else ""
            if existing and not existing.endswith("\n"):
                existing += "\n"
            tmp = full.with_suffix(full.suffix + ".tmp")
            tmp.write_text(existing + text, encoding="utf-8")
            tmp.replace(full)

    def delete(self, rel_path: str) -> None:
        norm, full = self._resolve_safe(rel_path)
        with self._lock_for(norm):
            if full.is_file():
                full.unlink()

    def sync_from_local(self, local_dir: Path) -> list[str]:
        src = local_dir.resolve()
        if src == self.root:
            return self.list_files()
        return super().sync_from_local(src)

    def sync_to_local(self, local_dir: Path) -> list[str]:
        dst = local_dir.resolve()
        if dst == self.root:
            return self.list_files()
        dst.mkdir(parents=True, exist_ok=True)
        pulled: list[str] = []
        for rel in self.list_files():
            src_file = self.root / rel
            dst_file = dst / rel
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            pulled.append(rel)
        return pulled
