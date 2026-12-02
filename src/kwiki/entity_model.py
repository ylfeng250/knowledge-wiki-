"""可配置的实体模型定义（默认采用技术文档 / 技术产品视角）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml


@dataclass
class EntityTypeSpec:
    """单个实体类型的规范定义。"""

    id: str
    label: str
    description: str = ""
    color: str = "#64748b"
    aliases: list[str] = field(default_factory=list)


@dataclass
class EntityModel:
    """领域实体模型配置，动态驱动 _schema.md、Prompt 以及可视化配色。"""

    name: str = "tech-product-default"
    description: str = "技术文档与技术产品视角的默认实体模型"
    language: str = "zh"
    entity_types: list[EntityTypeSpec] = field(default_factory=list)
    focus_areas: list[str] = field(default_factory=list)
    metrics_focus: list[str] = field(default_factory=list)
    custom_rules: list[str] = field(default_factory=list)

    @property
    def type_ids(self) -> list[str]:
        return [t.id for t in self.entity_types]

    def type_map(self) -> dict[str, EntityTypeSpec]:
        return {t.id: t for t in self.entity_types}

    def color_for(self, type_id: str) -> str:
        spec = self.type_map().get(type_id)
        return spec.color if spec else "#64748b"

    def label_for(self, type_id: str) -> str:
        spec = self.type_map().get(type_id)
        return spec.label if spec else type_id

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "language": self.language,
            "entity_types": [
                {
                    "id": t.id,
                    "label": t.label,
                    "description": t.description,
                    "color": t.color,
                    "aliases": t.aliases,
                }
                for t in self.entity_types
            ],
            "focus_areas": list(self.focus_areas),
            "metrics_focus": list(self.metrics_focus),
            "custom_rules": list(self.custom_rules),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EntityModel:
        if not data:
            return default_tech_entity_model()

        raw_types = data.get("entity_types") or []
        parsed_types: list[EntityTypeSpec] = []
        fallback_palette = [
            "#3b82f6",
            "#06b6d4",
            "#8b5cf6",
            "#10b981",
            "#f59e0b",
            "#ec4899",
            "#6366f1",
            "#14b8a6",
            "#ef4444",
            "#64748b",
            "#84cc16",
            "#f97316",
        ]
        for idx, item in enumerate(raw_types):
            if isinstance(item, str):
                # 简写支持：entity_types: [service, api, config]
                parsed_types.append(
                    EntityTypeSpec(
                        id=item.strip(),
                        label=item.strip(),
                        color=fallback_palette[idx % len(fallback_palette)],
                    )
                )
            elif isinstance(item, dict):
                tid = str(item.get("id") or item.get("name") or "").strip()
                if not tid:
                    continue
                parsed_types.append(
                    EntityTypeSpec(
                        id=tid,
                        label=str(item.get("label") or tid),
                        description=str(item.get("description") or ""),
                        color=str(
                            item.get("color")
                            or fallback_palette[idx % len(fallback_palette)]
                        ),
                        aliases=list(item.get("aliases") or []),
                    )
                )

        if not parsed_types:
            parsed_types = default_tech_entity_model().entity_types

        defaults = default_tech_entity_model()
        return cls(
            name=str(data.get("name") or "custom-entity-model"),
            description=str(data.get("description") or ""),
            language=str(data.get("language") or "zh"),
            entity_types=parsed_types,
            focus_areas=list(data.get("focus_areas") or defaults.focus_areas),
            metrics_focus=list(data.get("metrics_focus") or defaults.metrics_focus),
            custom_rules=list(data.get("custom_rules") or []),
        )

    @classmethod
    def from_yaml_file(cls, path: Path) -> EntityModel:
        raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if "entity_model" in raw and isinstance(raw["entity_model"], dict):
            raw = raw["entity_model"]
        return cls.from_dict(raw)


def default_tech_entity_model() -> EntityModel:
    """默认实体模型：技术文档与技术类产品视角。"""
    return EntityModel(
        name="tech-product-default",
        description="技术文档与技术产品视角的默认实体模型（服务、组件、接口、数据模型、配置、概念、架构决策、版本、错误码、团队）",
        language="zh",
        entity_types=[
            EntityTypeSpec(
                id="service",
                label="服务 / 子系统",
                color="#3b82f6",
                description="独立部署的后端服务、微服务、网关、任务引擎或子系统",
            ),
            EntityTypeSpec(
                id="component",
                label="组件 / 模块",
                color="#06b6d4",
                description="SDK、库、前端模块、核心类、中间件或可复用组件",
            ),
            EntityTypeSpec(
                id="api",
                label="接口 / 端点",
                color="#8b5cf6",
                description="REST/gRPC/GraphQL 接口、Webhook、CLI 命令或 SDK 方法契约",
            ),
            EntityTypeSpec(
                id="data_model",
                label="数据模型 / 存储",
                color="#10b981",
                description="数据库表、Schema、索引、缓存键空间、消息队列 Topic 或存储对象",
            ),
            EntityTypeSpec(
                id="config",
                label="配置项 / 开关",
                color="#f59e0b",
                description="环境变量、配置文件项、限流配额、Feature Flag 或运行参数",
            ),
            EntityTypeSpec(
                id="concept",
                label="核心概念 / 协议",
                color="#ec4899",
                description="领域术语、架构模式、认证协议、状态机或算法机制",
            ),
            EntityTypeSpec(
                id="decision",
                label="架构决策 / RFC",
                color="#6366f1",
                description="ADR、设计提案、技术选型结论或关键权衡",
            ),
            EntityTypeSpec(
                id="release",
                label="版本 / 里程碑",
                color="#14b8a6",
                description="发布版本、重大升级、弃用计划或迁移里程碑",
            ),
            EntityTypeSpec(
                id="error_code",
                label="错误码 / 故障模式",
                color="#ef4444",
                description="业务错误码、典型故障现象、已知缺陷或排障模式",
            ),
            EntityTypeSpec(
                id="team",
                label="团队 / 负责人",
                color="#64748b",
                description="研发团队、系统 Owner、值班组或外部协作方",
            ),
        ],
        focus_areas=[
            "接口契约与破坏性变更（参数、鉴权、返回值、兼容策略）",
            "架构依赖与数据流向（上游/下游服务、同步/异步调用、存储归属）",
            "配置项、默认阈值与限流配额（特别是不同文档口径不一致处）",
            "版本演进、弃用（deprecated）与迁移路径",
            "故障模式、已知限制与待确认风险",
        ],
        metrics_focus=[
            "QPS / 吞吐量 / 并发上限",
            "P50 / P95 / P99 延迟与超时时间",
            "SLA / 可用性目标 / RTO / RPO",
            "限流配额 / 文件大小限制 / Token 或内存配额",
        ],
        custom_rules=[
            "遇到 API 路径、错误码、配置键名、环境变量名、CLI 命令时必须逐字保留原样，不得随意改写或翻译。",
            "遇到不同文档对同一配置默认值、限流阈值、接口行为或架构归属描述不一致时，必须保留双方并显式标注 CONFLICT。",
            "遇到新版本废弃或修改旧配置、旧接口、旧阈值时，保留旧记录并标记 valid_to，同时记录新记录与 valid_from。",
        ],
    )
