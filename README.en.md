# Knowledge Wiki

[中文文档](./README.md)

A **general-purpose, extensible, locally runnable** toolkit for distilling slow-changing, multi-format document corpora into a structured Markdown **Knowledge Wiki** — complete with provenance tracking, temporal versioning (`valid_from` / `valid_to`), explicit conflict preservation (`CONFLICT`), and a **self-contained interactive Web visualization**.

- **Python CLI & 4-stage pipeline** — no Jupyter Notebook required.
- **Node.js static visualization builder** — bundles **Cytoscape.js** + **marked** via `esbuild` into a single offline-ready `index.html`.
- **Pluggable Store Providers** — defaults to a local folder (`./knowledge-wiki` if unspecified), easily extensible to S3, OSS, Git, or databases.
- **Customizable Entity Model** — defaults to a **technical documentation / technical product** perspective, replaceable via YAML for any domain.
- **Multiple Agent Executors** — OpenAI-compatible Chat Completions API (default) as well as local Agent CLIs (`claude -p` and `codex exec`).

---

## Key Capabilities

1. **Four-Stage Build Pipeline (Read-Once, Query-Many)**
   - **Extract**: Reads normalized document batches in parallel, writing shared `entities/` nodes and single-writer `relations/`, `metrics/`, and `open_questions/` files.
   - **Resolve**: Works the highest-value open questions across the wiki and source corpus; explicitly marks missing facts as `CONFIRMED UNRESOLVABLE` without guessing.
   - **Analyze**: Verifies and enriches wiki pages against raw source batches in parallel, catching missed conflicts and stale claims.
   - **Organize**: Runs single-threaded to merge duplicate entities, sweep rename stubs, audit cross-file conflicts, and generate `_index.md`, `escalations.md`, and `SKILL.md`.
2. **Strict Epistemic Discipline**
   - Every fact carries `[source: <doc-slug> | as-of: <date>]`.
   - Contradictions across documents remain explicit `CONFLICT:` entries with both sides preserved.
   - Superseded specs/configs are closed with `valid_to` rather than deleted.
3. **Interactive Single-File Web Visualization**
   - **Structured Graph (Cytoscape.js)**: Switch between *Entity Graph*, *Document-Entity Provenance Graph*, and *Conflict Subgraph* with multiple layouts; nodes with conflicts glow with a red warning border.
   - **Conflict Review Dashboard**: Lists every `CONFLICT` and cross-document metric discrepancy side by side, with one-click jump to the node in the graph.
   - **Timeline, Source Docs, Metrics Table, Open Questions, Lint Report, and Markdown Detail Drawer** with clickable `[[wikilink]]` navigation.

---

## Quickstart

### 1. Install dependencies

Requires **Python >= 3.11** and **Node.js >= 18**.

```bash
pip install -e .
cd web && npm install && cd ..
```

### 2. Configure an executor

**Option A: OpenAI-compatible API (default)**

```bash
export OPENAI_API_KEY="your-api-key"
# Optional for DeepSeek / OpenRouter / vLLM / Ollama:
export OPENAI_BASE_URL="https://api.deepseek.com/v1"
export OPENAI_MODEL="deepseek-chat"
```

**Option B: Local Agent CLI**

```bash
kwiki build ./examples/sample-tech-docs --executor claude-cli
# or
kwiki build ./examples/sample-tech-docs --executor codex-cli
```

### 3. Build & Visualize

```bash
# Creates ./knowledge-wiki and ./knowledge-wiki/index.html by default
kwiki build ./examples/sample-tech-docs

# Specify a custom local wiki name or directory
kwiki build ./examples/sample-tech-docs --name nebula-wiki
kwiki build ./examples/sample-tech-docs --store-dir /path/to/my-wiki
```

Open `./knowledge-wiki/index.html` directly in your browser (works completely offline over `file://`).

### 4. Ask, Lint & Re-render

```bash
# Read-only Q&A with citations and conflict reporting
kwiki ask "What is the enterprise default rate limit, and do any docs disagree?" --name nebula-wiki

# Run integrity checks (broken links, duplicates, missing index entries)
kwiki lint --name nebula-wiki

# Re-render the static HTML visualization
kwiki render --name nebula-wiki -o ./nebula-wiki/index.html
```

---

## Customizing the Entity Model

Out of the box, `kwiki` uses a technical-product entity model (`service`, `component`, `api`, `data_model`, `config`, `concept`, `decision`, `release`, `error_code`, `team`).

To customize it for your own domain:

```bash
kwiki export-entity-model -o my-entities.yaml
# Edit entity_types, focus_areas, metrics_focus, and custom_rules
kwiki build ./my-docs --entity-model ./my-entities.yaml
```

See [examples/custom-entity-model-business.yaml](./examples/custom-entity-model-business.yaml) for a business/operations example.

---

## Extending Store Providers

Implement the [`StoreProvider`](./src/kwiki/store/base.py) interface (`list_files`, `read`, `write`, `edit`, `delete`, `sync_from_local`, `sync_to_local`) and connect it via:

- **Module path in config**: `store.type: "my_pkg.s3_store:S3StoreProvider"`
- **Entry point**: `[project.entry-points."kwiki.store_providers"]`
- **Runtime registration**: `kwiki.store.register_provider("my-store", factory)`

See [examples/custom_store_provider.py](./examples/custom_store_provider.py) for a minimal template.

---

## Testing

```bash
pip install -e ".[dev]"
pytest
```
