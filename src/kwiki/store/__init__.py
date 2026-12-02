"""Knowledge Wiki 可插拔存储层。"""

from kwiki.store.base import StoreError, StoreProvider
from kwiki.store.local import LocalStore
from kwiki.store.registry import create_store, list_providers, register_provider

__all__ = [
    "LocalStore",
    "StoreError",
    "StoreProvider",
    "create_store",
    "list_providers",
    "register_provider",
]
