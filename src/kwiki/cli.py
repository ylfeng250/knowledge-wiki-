"""Knowledge Wiki 命令行入口 (`kwiki`)。"""

from __future__ import annotations

import json
from pathlib import Path

import click
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.table import Table

from kwiki.ask import ask_wiki
from kwiki.config import DEFAULT_WIKI_NAME, KwikiConfig, load_config
from kwiki.entity_model import EntityModel
from kwiki.ingest.normalizer import normalize_directory
from kwiki.lint import wiki_lint
from kwiki.pipeline.orchestrator import ALL_STAGES, WikiOrchestrator
from kwiki.store.local import LocalStore
from kwiki.store.registry import create_store, list_providers
from kwiki.viz.graph import extract_graph_data
from kwiki.viz.renderer import render_wiki_html

console = Console()


def _apply_common_overrides(
    cfg: KwikiConfig,
    *,
    store_type: str | None = None,
    wiki_name: str | None = None,
    store_dir: Path | None = None,
    executor: str | None = None,
    model: str | None = None,
) -> KwikiConfig:
    if store_type:
        cfg.store.type = store_type
    if wiki_name:
        cfg.store.name = wiki_name
    if store_dir is not None:
        cfg.store.path = str(store_dir)
    if executor:
        cfg.executor.type = executor
    if model:
        cfg.executor.model = model
    return cfg


@click.group(help="Knowledge Wiki：通用结构化知识库构建、问答与可视化工具。")
def main() -> None:
    pass


@main.command(help="从文档目录构建 Knowledge Wiki，并在完成后自动生成可视化 HTML。")
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None, help="YAML 配置文件路径。")
@click.option("--entity-model", "entity_model_path", type=click.Path(exists=True, path_type=Path), default=None, help="自定义实体模型 YAML 文件路径（默认使用技术文档/技术产品实体模型）。")
@click.option("--store-type", default=None, help="存储 Provider 类型（默认 local）。")
@click.option("--name", "wiki_name", default=None, help=f"本地 Wiki 目录名（未指定目录时默认 {DEFAULT_WIKI_NAME}）。")
@click.option("--store-dir", type=click.Path(path_type=Path), default=None, help="显式指定本地 Wiki 存储目录路径。")
@click.option("--executor", type=click.Choice(["openai", "claude-cli", "codex-cli"]), default=None, help="Agent 执行器类型。")
@click.option("--model", default=None, help="覆盖默认模型名。")
@click.option("--stages", default=",".join(ALL_STAGES), show_default=True, help="执行的阶段列表（逗号分隔）：extract,resolve,analyze,organize。")
@click.option("--concurrency", type=int, default=None, help="并行度。")
@click.option("--resolve-limit", type=int, default=None, help="Resolve 阶段最多处理的问题数。")
@click.option("--ignore-unsupported", is_flag=True, help="忽略不支持的文件格式而不是中止。")
@click.option("--clean", is_flag=True, help="构建前清空目标 Wiki 目录中的旧文件。")
@click.option("--no-render", is_flag=True, help="构建完成后跳过生成可视化 HTML 页面。")
@click.option("--auto-install-web", is_flag=True, help="若 web/node_modules 缺失则自动运行 npm install。")
def build(
    input_path: Path,
    config_path: Path | None,
    entity_model_path: Path | None,
    store_type: str | None,
    wiki_name: str | None,
    store_dir: Path | None,
    executor: str | None,
    model: str | None,
    stages: str,
    concurrency: int | None,
    resolve_limit: int | None,
    ignore_unsupported: bool,
    clean: bool,
    no_render: bool,
    auto_install_web: bool,
) -> None:
    cfg = load_config(config_path=config_path, entity_model_path=entity_model_path)
    _apply_common_overrides(
        cfg,
        store_type=store_type,
        wiki_name=wiki_name,
        store_dir=store_dir,
        executor=executor,
        model=model,
    )
    if concurrency is not None:
        cfg.pipeline.concurrency = concurrency
    if resolve_limit is not None:
        cfg.pipeline.resolve_limit = resolve_limit

    stage_list = tuple(s.strip().lower() for s in stages.split(",") if s.strip())
    for s in stage_list:
        if s not in ALL_STAGES:
            raise click.BadParameter(f"未知阶段 '{s}'，可选: {', '.join(ALL_STAGES)}")

    store = create_store(cfg.store)
    console.print(
        Panel.fit(
            f"[bold cyan]Knowledge Wiki 构建任务[/bold cyan]\n"
            f"输入路径: {input_path.resolve()}\n"
            f"存储目标: {store.describe()} (provider={store.provider_type})\n"
            f"执行器  : {cfg.executor.type} (model={cfg.executor.model_for('extract')})\n"
            f"实体模型: {cfg.entity_model.name} ({len(cfg.entity_model.entity_types)} 类实体)\n"
            f"执行阶段: {' -> '.join(stage_list)}",
            border_style="cyan",
        )
    )

    orch = WikiOrchestrator(cfg, store=store, log=lambda m: console.print(m))
    summary = orch.build(
        input_path,
        stages=stage_list,
        ignore_unsupported=ignore_unsupported,
        clean=clean,
    )

    console.print(
        f"\n[bold green]✓ Wiki 构建完成！[/bold green]"
        f" 耗时 {summary.duration_seconds}s | Tokens: in={summary.total_input_tokens:,}, out={summary.total_output_tokens:,}"
    )

    if not no_render and cfg.pipeline.auto_render:
        try:
            out_html = (
                store.root / cfg.pipeline.render_output
                if isinstance(store, LocalStore)
                else Path.cwd() / cfg.pipeline.render_output
            )
            html_path = render_wiki_html(
                store,
                output_path=out_html,
                entity_model=cfg.entity_model,
                auto_install_npm=auto_install_web,
            )
            console.print(f"[bold green]✓ 可视化 Web 页面已生成:[/bold green] {html_path}")
        except Exception as exc:
            console.print(f"[yellow]! 可视化生成跳过/失败:[/yellow] {exc}")


@main.command(help="以只读方式向 Knowledge Wiki 提问（附带溯源与冲突提示）。")
@click.argument("question")
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--store-type", default=None)
@click.option("--name", "wiki_name", default=None)
@click.option("--store-dir", type=click.Path(path_type=Path), default=None)
@click.option("--executor", type=click.Choice(["openai", "claude-cli", "codex-cli"]), default=None)
@click.option("--model", default=None)
def ask(
    question: str,
    config_path: Path | None,
    store_type: str | None,
    wiki_name: str | None,
    store_dir: Path | None,
    executor: str | None,
    model: str | None,
) -> None:
    cfg = load_config(config_path=config_path)
    _apply_common_overrides(
        cfg,
        store_type=store_type,
        wiki_name=wiki_name,
        store_dir=store_dir,
        executor=executor,
        model=model,
    )
    res = ask_wiki(question, cfg)
    console.print(Markdown(res.output_text))
    console.print(
        f"\n[dim]executor={res.executor_type} | model={res.model} | "
        f"turns={res.turns} | tokens=({res.input_tokens:,}/{res.output_tokens:,}) | {res.duration_seconds}s[/dim]"
    )


@main.command(help="为已有 Knowledge Wiki 生成可离线打开的可视化 HTML 页面（由 Node.js 构建）。")
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--entity-model", "entity_model_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--store-type", default=None)
@click.option("--name", "wiki_name", default=None)
@click.option("--store-dir", type=click.Path(path_type=Path), default=None)
@click.option("-o", "--output", "output_path", type=click.Path(path_type=Path), default=None, help="输出 HTML 路径（默认 <wiki>/index.html）。")
@click.option("--export-json", type=click.Path(path_type=Path), default=None, help="可选：同时导出图谱原始 JSON 文件。")
@click.option("--auto-install-web", is_flag=True, help="若 web/node_modules 缺失则自动运行 npm install。")
def render(
    config_path: Path | None,
    entity_model_path: Path | None,
    store_type: str | None,
    wiki_name: str | None,
    store_dir: Path | None,
    output_path: Path | None,
    export_json: Path | None,
    auto_install_web: bool,
) -> None:
    cfg = load_config(config_path=config_path, entity_model_path=entity_model_path)
    _apply_common_overrides(
        cfg, store_type=store_type, wiki_name=wiki_name, store_dir=store_dir
    )
    store = create_store(cfg.store)
    html_path = render_wiki_html(
        store,
        output_path=output_path,
        entity_model=cfg.entity_model,
        export_json_path=export_json,
        auto_install_npm=auto_install_web,
    )
    console.print(f"[bold green]✓ 已生成可视化页面:[/bold green] {html_path}")


@main.command(help="对 Knowledge Wiki 执行完整性检查（断链、重复实体、索引缺失、非法类型等）。")
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--store-type", default=None)
@click.option("--name", "wiki_name", default=None)
@click.option("--store-dir", type=click.Path(path_type=Path), default=None)
@click.option("--json-out", is_flag=True, help="以 JSON 格式输出检查结果。")
def lint(
    config_path: Path | None,
    store_type: str | None,
    wiki_name: str | None,
    store_dir: Path | None,
    json_out: bool,
) -> None:
    cfg = load_config(config_path=config_path)
    _apply_common_overrides(
        cfg, store_type=store_type, wiki_name=wiki_name, store_dir=store_dir
    )
    store = create_store(cfg.store)
    files = {rel: store.read(rel) for rel in store.list_files() if rel.endswith((".md", ".json"))}
    entity_model = cfg.entity_model
    if "_entity_model.json" in files:
        try:
            entity_model = EntityModel.from_dict(json.loads(files["_entity_model.json"]))
        except Exception:
            pass

    report = wiki_lint(files, allowed_entity_types=set(entity_model.type_ids))
    if json_out:
        click.echo(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
        return

    table = Table(title=f"Wiki 质量检查 — {store.describe()}")
    table.add_column("检查项", style="cyan")
    table.add_column("问题数", justify="right")
    table.add_column("示例")
    table.add_row(
        "断链 (Broken links)",
        str(len(report.broken_links)),
        ", ".join(f"{b['source']}->[[{b['target']}]]" for b in report.broken_links[:3]) or "-",
    )
    table.add_row(
        "重复实体名",
        str(len(report.duplicate_names)),
        ", ".join(d["name"] for d in report.duplicate_names[:3]) or "-",
    )
    table.add_row(
        "未入索引文件",
        str(len(report.missing_from_index)),
        ", ".join(report.missing_from_index[:3]) or "-",
    )
    table.add_row(
        "悬空索引条目",
        str(len(report.orphan_index_entries)),
        ", ".join(report.orphan_index_entries[:3]) or "-",
    )
    table.add_row(
        "大文件 (>20KB)",
        str(len(report.oversized_files)),
        ", ".join(f"{o['path']} ({o['bytes']//1024}KB)" for o in report.oversized_files[:3]) or "-",
    )
    table.add_row(
        "非法实体类型",
        str(len(report.invalid_entity_types)),
        ", ".join(f"{i['path']}({i['type']})" for i in report.invalid_entity_types[:3]) or "-",
    )
    table.add_row("残留存根", str(len(report.leftover_stubs)), ", ".join(report.leftover_stubs[:3]) or "-")
    console.print(table)


@main.command(help="仅预览文档归一化结果（不调用 LLM），确认文档数量和字符数。")
@click.argument("input_path", type=click.Path(exists=True, path_type=Path))
@click.option("--ignore-unsupported", is_flag=True)
def inspect_docs(input_path: Path, ignore_unsupported: bool) -> None:
    docs, skipped = normalize_directory(input_path, ignore_unsupported=ignore_unsupported)
    table = Table(title=f"源文档预览 — {input_path.resolve()}")
    table.add_column("相对路径", style="cyan")
    table.add_column("Slug")
    table.add_column("格式")
    table.add_column("字符数", justify="right")
    for d in docs:
        table.add_row(d.source_rel_path, d.slug, d.format, f"{d.char_count:,}")
    console.print(table)
    console.print(f"合计 {len(docs)} 篇文档，{sum(d.char_count for d in docs):,} 字符；跳过 {len(skipped)} 个文件。")


@main.command(help="导出当前默认（或指定）实体模型 YAML 模板，便于自定义修改。")
@click.option("-o", "--output", type=click.Path(path_type=Path), default=None, help="写入文件路径；留空打印到终端。")
def export_entity_model(output: Path | None) -> None:
    import yaml

    cfg = load_config()
    text = yaml.safe_dump(
        {"entity_model": cfg.entity_model.to_dict()},
        allow_unicode=True,
        sort_keys=False,
    )
    if output is not None:
        output.write_text(text, encoding="utf-8")
        console.print(f"[green]✓ 实体模型模板已导出至:[/green] {output.resolve()}")
    else:
        click.echo(text)


@main.command(help="列出已注册的 Store Provider。")
def providers() -> None:
    console.print("已注册的 Store Providers: " + ", ".join(list_providers()))


@main.command(help="直接导出 Wiki 图谱 JSON（供调试或二次开发）。")
@click.option("-c", "--config", "config_path", type=click.Path(exists=True, path_type=Path), default=None)
@click.option("--store-type", default=None)
@click.option("--name", "wiki_name", default=None)
@click.option("--store-dir", type=click.Path(path_type=Path), default=None)
@click.option("-o", "--output", type=click.Path(path_type=Path), default=None)
def export_graph(
    config_path: Path | None,
    store_type: str | None,
    wiki_name: str | None,
    store_dir: Path | None,
    output: Path | None,
) -> None:
    cfg = load_config(config_path=config_path)
    _apply_common_overrides(
        cfg, store_type=store_type, wiki_name=wiki_name, store_dir=store_dir
    )
    store = create_store(cfg.store)
    data = extract_graph_data(store, fallback_entity_model=cfg.entity_model)
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if output is not None:
        output.write_text(payload, encoding="utf-8")
        console.print(f"[green]✓ 图谱 JSON 已写入:[/green] {output.resolve()}")
    else:
        click.echo(payload)


if __name__ == "__main__":
    main()
