"""StoreProvider 注册与动态加载机制。

支持：
1. 内置 Provider（默认 local）
2. 通过 `register_provider()` 在代码中注册
3. 通过 Python entry points (`kwiki.store_providers`) 自动发现第三方插件
4. 通过 `module.path:ClassName` 直接在配置 `store.type` 中指定自定义类
"""

from __future__ import annotations

import importlib
from importlib.metadata import entry_points
from typing import Callable

from kwiki.config import StoreConfig
from kwiki.store.base import StoreError, StoreProvider
from kwiki.store.local import LocalStore

StoreFactory = Callable[[StoreConfig], StoreProvider]

_REGISTRY: dict[str, StoreFactory] = {}


def register_provider(name: str, factory: StoreFactory) -> None:
    """注册一个 StoreProvider 工厂函数。"""
    _REGISTRY[name.strip().lower()] = factory


def _local_factory(cfg: StoreConfig) -> StoreProvider:
    return LocalStore(cfg.resolved_local_path())


register_provider("local", _local_factory)


def list_providers() -> list[str]:
    """列出所有已注册（含 entry points）的 StoreProvider 名称。"""
    names = set(_REGISTRY.keys())
    try:
        for ep in entry_points(group="kwiki.store_providers"):
            names.add(ep.name.lower())
    except Exception:
        pass
    return sorted(names)


def create_store(cfg: StoreConfig) -> StoreProvider:
    """根据 StoreConfig 实例化对应的 StoreProvider。"""
    ptype = (cfg.type or "local").strip()
    key = ptype.lower()

    if key in _REGISTRY:
        return _REGISTRY[key](cfg)

    # 尝试从 entry points 加载第三方 Provider 插件
    try:
        for ep in entry_points(group="kwiki.store_providers"):
            if ep.name.lower() == key:
                factory = ep.load()
                return factory(cfg)
    except Exception as exc:
        raise StoreError(f"加载存储插件 '{ptype}' 失败: {exc}") from exc

    # 支持 module.path:ClassName 动态加载
    if ":" in ptype:
        mod_name, attr_name = ptype.split(":", 1)
        try:
            mod = importlib.import_module(mod_name)
            cls_or_fn = getattr(mod, attr_name)
            return cls_or_fn(cfg)
        except Exception as exc:
            raise StoreError(f"动态加载存储后端 '{ptype}' 失败: {exc}") from exc

    available = ", ".join(list_providers())
    raise StoreError(
        f"未知的存储 Provider: '{ptype}'。当前可用: {available}。"
        "你也可以在 store.type 中使用 'your_module:YourProvider' 动态挂载自定义后端。"
    )
