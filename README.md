# Knowledge Wiki

[English README](./README.en.md)

一个**通用、可扩展、本地可运行**的 Knowledge Wiki 构建与可视化工具。  
它将零散的多格式文档**一次性蒸馏为结构化 Markdown 知识图谱**，保留每一条事实的出处（Provenance）、版本演进时间线（`valid_from` / `valid_to`）以及跨文档内容冲突（`CONFLICT`），并自动生成**可离线打开的交互式 Web 可视化页面**。

- **Python 负责数据处理与四阶段构建流水线**（无 Jupyter Notebook 依赖，纯 CLI 驱动）
- **Node.js 负责生成静态单文件 HTML 可视化站点**（Cytoscape.js 关系图 + marked 文档渲染，双击即可离线打开）
- **可插拔 Store Provider**：默认写入本地目录（未指定目录时默认创建 `./knowledge-wiki`），可自由扩展 S3 / OSS / Git / 数据库等后端
- **可自定义实体模型**：默认内置「技术文档 / 技术产品」视角，可通过 YAML 一键替换为任意领域模型
- **多执行器支持**：默认使用 OpenAI 兼容 API（支持 OpenAI / DeepSeek / 通义 / vLLM / Ollama 等），也支持直接调用本地 Agent CLI（`claude -p`、`codex exec`）

---

## 核心特性

1. **四阶段构建流水线（Read-Once, Query-Many）**
   - **Extract（并行抽取）**：按批次完整读取文档，按 `_schema.md` 抽取实体（`entities/`）、关系（`relations/`）、量化指标（`metrics/`）和待解问题（`open_questions/`）。
   - **Resolve（定向消疑）**：优先消解高价值待解问题，跨文档补齐知识缺口；确实缺失的显式标为 `CONFIRMED UNRESOLVABLE`，绝不编造。
   - **Analyze（并行核验）**：拿原始文档反向核对已写入的 Wiki，纠偏补漏、降级过度断言、标记隐性冲突。
   - **Organize（全局整理）**：单线程合并重复实体、清理存根、跨文件冲突审计，生成 `_index.md`、`escalations.md` 与 `SKILL.md`。
2. **强事实纪律**
   - **严格溯源**：每条事实均携带 `[source: <doc-slug> | as-of: <日期>]`。
   - **冲突不吞没**：不同文档对同一配置、限流阈值、接口行为或指标口径存在矛盾时，保留双方并显式标出 `CONFLICT:`。
   - **历史不丢失**：新版废弃或修改旧配置时，以 `valid_to` 保留旧值、以 `valid_from` 记录新值。
3. **直观的静态可视化 Web 页面**
   - **结构化关系图（Cytoscape.js）**：支持「实体关系图」「文档↔实体溯源图」「仅冲突子图」三种视图及多种布局，冲突节点自带红色高亮警示边框。
   - **冲突审查面板**：集中展示全库所有事实冲突与指标口径差异，支持一键定位到图谱节点。
   - **变更时间线 / 源文档台账 / 指标对比表 / 待解问题 / Lint 质量体检 / Markdown 详情侧栏**（点击 `[[wikilink]]` 直接在图谱中跳转）。

---

## 目录结构

```text
.
├── README.md                        # 中文说明（默认）
├── README.en.md                     # English README
├── pyproject.toml                   # Python 包配置与 `kwiki` CLI 入口
├── kwiki.config.example.yaml        # 完整配置文件示例
├── src/kwiki/
│   ├── cli.py                       # CLI 命令：build / ask / render / lint / inspect-docs / export-entity-model
│   ├── config.py                    # 配置加载与合并
│   ├── entity_model.py              # 可配置实体模型（默认技术产品视角）
│   ├── store/                       # 可插拔存储 Provider 层（默认 LocalStore）
│   ├── ingest/                      # 多格式文档归一化与自动分批（PDF/DOCX/XLSX/PPTX/HTML/MD/TXT/EML）
│   ├── agent/                       # 多执行器（OpenAI 兼容 API / claude-cli / codex-cli）与并发安全工具集
│   ├── pipeline/                    # 四阶段编排器与动态中文 Prompt/Schema 模板
│   ├── ask.py                       # 只读问答
│   ├── lint.py                      # 断链、重复实体、索引一致性、类型合规性检查
│   └── viz/                         # 图谱解析（graph.py）与 Node.js 渲染桥接（renderer.py）
├── web/                             # Node.js 静态站点生成器（Cytoscape.js + marked + esbuild）
├── examples/
│   ├── sample-tech-docs/            # 示例技术文档（含版本变更与跨文档限流冲突）
│   ├── custom-entity-model-business.yaml
│   └── custom_store_provider.py     # 自定义 StoreProvider 示例
└── tests/                           # 单元测试与端到端渲染测试
```

---

## 快速开始

### 1. 安装依赖

需要 **Python >= 3.11** 和 **Node.js >= 18**。

```bash
# 安装 Python CLI（推荐使用 uv 或虚拟环境）
pip install -e .

# 安装 Node.js 可视化构建依赖
cd web && npm install && cd ..
```

### 2. 配置模型凭据（任选一种执行器）

**方式 A：OpenAI 兼容接口（默认，推荐）**

```bash
export OPENAI_API_KEY="your-api-key"
# 如使用 DeepSeek / 通义 / OneAPI / 本地 vLLM，可额外指定：
export OPENAI_BASE_URL="https://api.deepseek.com/v1"
export OPENAI_MODEL="deepseek-chat"
```

**方式 B：使用本地 Agent CLI（无需单独配置 OpenAI Key）**

```bash
# 使用本地 Claude Code CLI
kwiki build ./examples/sample-tech-docs --executor claude-cli

# 或使用本地 Codex CLI
kwiki build ./examples/sample-tech-docs --executor codex-cli
```

### 3. 构建你的第一个 Knowledge Wiki

```bash
# 默认在当前目录创建 ./knowledge-wiki，并在构建完成后生成 ./knowledge-wiki/index.html
kwiki build ./examples/sample-tech-docs

# 也可以自定义 Wiki 目录名称或完整路径
kwiki build ./examples/sample-tech-docs --name nebula-wiki
kwiki build ./examples/sample-tech-docs --store-dir /path/to/my-wiki
```

构建完成后，直接用浏览器打开 `./knowledge-wiki/index.html` 即可查看交互式知识图谱与冲突审查面板！

### 4. 向 Wiki 提问、检查与重新渲染

```bash
# 只读问答（自动附带 [source | as-of] 引用并暴露冲突）
kwiki ask "企业版默认限流是多少？不同文档有冲突吗？" --name nebula-wiki

# 执行质量体检（断链、重复实体、索引缺失等）
kwiki lint --name nebula-wiki

# 单独重新生成可视化 HTML 页面
kwiki render --name nebula-wiki -o ./nebula-wiki/index.html

# 预览文档归一化结果（不消耗 LLM Token）
kwiki inspect-docs ./examples/sample-tech-docs
```

---

## 自定义实体模型

默认实体模型面向**技术文档与技术类产品**，包含 10 类实体：

| 实体类型 `id` | 中文标签 | 说明 |
|---|---|---|
| `service` | 服务 / 子系统 | 后端服务、微服务、网关、任务引擎 |
| `component` | 组件 / 模块 | SDK、库、中间件、前端模块 |
| `api` | 接口 / 端点 | REST / gRPC / Webhook / CLI 命令契约 |
| `data_model` | 数据模型 / 存储 | 数据表、Schema、缓存、消息队列 Topic |
| `config` | 配置项 / 开关 | 环境变量、配置键、限流配额、Feature Flag |
| `concept` | 核心概念 / 协议 | 领域术语、架构模式、认证协议 |
| `decision` | 架构决策 / RFC | ADR、技术选型结论与权衡 |
| `release` | 版本 / 里程碑 | 发布版本、弃用计划、迁移节点 |
| `error_code` | 错误码 / 故障模式 | 业务错误码、典型故障与已知缺陷 |
| `team` | 团队 / 负责人 | 研发团队、Owner、值班组 |

### 替换为你的领域实体模型

1. 导出默认模板作为起点：
   ```bash
   kwiki export-entity-model -o my-entities.yaml
   ```
2. 按你的领域修改 `entity_types`、`focus_areas`、`metrics_focus` 和 `custom_rules`（参考 [examples/custom-entity-model-business.yaml](./examples/custom-entity-model-business.yaml)）。
3. 构建时传入即可：
   ```bash
   kwiki build ./my-docs --entity-model ./my-entities.yaml
   ```

实体模型不仅会动态生成 `_schema.md` 和四阶段 Prompt，还会同步控制可视化页面的实体配色与类型筛选器。

---

## 扩展自定义存储 Provider

所有存储后端都实现 [`StoreProvider`](./src/kwiki/store/base.py) 抽象基类（`list_files`、`read`、`write`、`edit`、`delete`、`sync_from_local`、`sync_to_local`）。

扩展新后端（例如 S3、阿里云 OSS、Git 仓库、Notion、对象存储等）有三种方式：

1. **直接通过模块路径动态挂载**（无需修改本仓库代码）：
   ```yaml
   # kwiki.config.yaml
   store:
     type: "my_package.s3_store:S3StoreProvider"
     name: "product-wiki"
     options:
       bucket: "my-wiki-bucket"
       prefix: "wikis/product/"
   ```
2. **Python Entry Points 插件自动发现**：在你的包 `pyproject.toml` 中声明：
   ```toml
   [project.entry-points."kwiki.store_providers"]
   s3 = "my_package.s3_store:S3StoreProvider"
   ```
   之后即可直接使用 `kwiki build ./docs --store-type s3`。
3. **代码中注册**：调用 `kwiki.store.register_provider("custom", factory)`。

完整最简实现可参考 [examples/custom_store_provider.py](./examples/custom_store_provider.py)。构建阶段会先在本地并发安全工作目录完成写入，再通过 `sync_from_local()` 一次性发布到远程 Provider，远程存储无需实现细粒度文件锁。

---

## 常用配置说明

复制 [kwiki.config.example.yaml](./kwiki.config.example.yaml) 为 `kwiki.config.yaml` 即可持久化配置：

- `store.type` / `store.name` / `store.path`：控制存储 Provider 和默认目录名（默认 `knowledge-wiki`）。
- `executor.type`：可选 `openai`（默认）、`claude-cli`、`codex-cli`。
- `executor.stage_models`：为 `extract` / `resolve` / `analyze` / `organize` / `ask` 分别指定不同模型（例如抽取用性价比模型、整理用强模型）。
- `pipeline.concurrency` / `pipeline.batch_max_chars` / `pipeline.resolve_limit`：控制并行度、批次切分粒度与消疑上限。

---

## 开发与测试

```bash
pip install -e ".[dev]"
pytest
```
