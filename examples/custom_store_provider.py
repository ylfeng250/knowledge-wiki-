"""自定义 StoreProvider 扩展示例。

演示如何实现一个自定义存储后端并通过以下两种方式挂载：
1. 在配置文件 `kwiki.config.yaml` 中设置:
   store:
     type: "examples.custom_store_provider:MemoryDictStore"
     name: "my-wiki"
2. 或在自己的 Python 包中通过 pyproject.toml 注册 entry point:
   [project.entry-points."kwiki.store_providers"]
   s3 = "my_pkg.s3_store:create_s3_store"
"""

from __future__ import annotations

from kwiki.config import StoreConfig
from kwiki.store.base import StoreProvider


class MemoryDictStore(StoreProvider):
    """最简内存字典存储示例（仅用于演示接口契约）。"""

    provider_type = "memory-example"

    def __init__(self, cfg: StoreConfig) -> None:
        self.name = cfg.name
        self._data: dict[str, str] = {}

    def describe(self) -> str:
        return f"memory://{self.name}"

    def list_files(self, prefix: str = "") -> list[str]:
        return sorted(k for k in self._data if not prefix or k.startswith(prefix))

    def exists(self, rel_path: str) -> bool:
        return rel_path.lstrip("/") in self._data

    def read(self, rel_path: str) -> str:
        key = rel_path.lstrip("/")
        if key not in self._data:
            raise FileNotFoundError(key)
        return self._data[key]

    def write(self, rel_path: str, content: str) -> None:
        self._data[rel_path.lstrip("/")] = content

    def edit(
        self,
        rel_path: str,
        old_text: str,
        new_text: str,
        replace_all: bool = False,
    ) -> bool:
        key = rel_path.lstrip("/")
        if key not in self._data or old_text not in self._data[key]:
            return False
        if replace_all:
            self._data[key] = self._data[key].replace(old_text, new_text)
        else:
            self._data[key] = self._data[key].replace(old_text, new_text, 1)
        return True

    def delete(self, rel_path: str) -> None:
        self._data.pop(rel_path.lstrip("/"), None)
