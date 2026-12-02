"""调用 Node.js 静态站点生成器，将图谱 JSON 渲染为可离线打开的单文件 HTML。"""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from pathlib import Path

from kwiki.entity_model import EntityModel
from kwiki.store.base import StoreProvider
from kwiki.store.local import LocalStore
from kwiki.viz.graph import extract_graph_data


def locate_web_dir() -> Path:
    """定位仓库中的 `web/` Node.js 静态站点工程目录。"""
    # 从 src/kwiki/viz/renderer.py 向上查找仓库根目录的 web/
    candidates = [
        Path(__file__).resolve().parents[3] / "web",
        Path.cwd() / "web",
    ]
    for c in candidates:
        if (c / "build.mjs").is_file():
            return c
    raise FileNotFoundError(
        "未找到 Node.js 可视化工程目录 `web/build.mjs`。请在仓库根目录运行或确认 web/ 目录完整。"
    )


def render_wiki_html(
    store: StoreProvider,
    output_path: Path | None = None,
    *,
    entity_model: EntityModel | None = None,
    export_json_path: Path | None = None,
    auto_install_npm: bool = False,
) -> Path:
    """从 StoreProvider 提取图谱数据并调用 Node.js 构建单文件 HTML 可视化页面。"""
    node_bin = shutil.which("node")
    if node_bin is None:
        raise RuntimeError("未检测到 Node.js（`node` 不在 PATH 中），无法生成静态可视化页面。")

    web_dir = locate_web_dir()
    if not (web_dir / "node_modules").exists():
        if auto_install_npm:
            npm_bin = shutil.which("npm")
            if npm_bin is None:
                raise RuntimeError("未找到 npm，无法自动安装 web/ 依赖。")
            subprocess.run([npm_bin, "install"], cwd=str(web_dir), check=True)
        else:
            raise RuntimeError(
                f"前端依赖尚未安装。请先执行 `cd {web_dir} && npm install`，或传入 --auto-install-web。"
            )

    graph_data = extract_graph_data(store, fallback_entity_model=entity_model)

    if output_path is None:
        if isinstance(store, LocalStore):
            output_path = store.root / "index.html"
        else:
            output_path = Path.cwd() / "knowledge-wiki-viz.html"
    output_path = output_path.expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    # 写入图谱 JSON（支持显式导出）
    temp_json: Path | None = None
    if export_json_path is not None:
        data_file = export_json_path.expanduser().resolve()
        data_file.parent.mkdir(parents=True, exist_ok=True)
    else:
        tmp = tempfile.NamedTemporaryFile(
            prefix="kwiki-graph-", suffix=".json", delete=False
        )
        tmp.close()
        temp_json = Path(tmp.name)
        data_file = temp_json

    try:
        data_file.write_text(
            json.dumps(graph_data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        proc = subprocess.run(
            [
                node_bin,
                str(web_dir / "build.mjs"),
                "--data",
                str(data_file),
                "--out",
                str(output_path),
            ],
            cwd=str(web_dir),
            capture_output=True,
            text=True,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                f"Node.js 静态站点生成失败: {proc.stderr.strip() or proc.stdout.strip()}"
            )
        return output_path
    finally:
        if temp_json is not None and temp_json.exists():
            temp_json.unlink()
