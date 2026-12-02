#!/usr/bin/env node
/**
 * Knowledge Wiki 静态单文件 HTML 生成器。
 *
 * 用法：
 *   node build.mjs --data ./graph.json --out ./knowledge-wiki/index.html
 */

import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import esbuild from 'esbuild';

const __dirname = path.dirname(fileURLToPath(import.meta.url));

function parseArgs(argv) {
  const args = {};
  for (let i = 0; i < argv.length; i += 1) {
    const key = argv[i];
    if (key === '--data' || key === '-d') {
      args.data = argv[++i];
    } else if (key === '--out' || key === '-o') {
      args.out = argv[++i];
    } else if (key === '--help' || key === '-h') {
      console.log('用法: node build.mjs --data <graph.json> --out <index.html>');
      process.exit(0);
    }
  }
  return args;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  if (!args.data || !args.out) {
    console.error('错误: 必须同时指定 --data <graph.json> 和 --out <index.html>');
    process.exit(1);
  }

  const dataPath = path.resolve(args.data);
  const outPath = path.resolve(args.out);
  const rawJson = fs.readFileSync(dataPath, 'utf-8');
  // 校验 JSON 合法性并转义 </script> 防止闭合脚本标签
  const parsed = JSON.parse(rawJson);
  const safeJson = JSON.stringify(parsed).replace(/<\/script/gi, '<\\/script');

  // 使用 esbuild 内存打包 Cytoscape.js + marked + 前端交互逻辑
  const result = await esbuild.build({
    entryPoints: [path.join(__dirname, 'src', 'app.js')],
    bundle: true,
    minify: true,
    format: 'iife',
    target: ['es2020'],
    write: false,
  });

  const jsCode = result.outputFiles[0].text.replace(/<\/script/gi, '<\\/script');
  const cssCode = fs.readFileSync(path.join(__dirname, 'src', 'styles.css'), 'utf-8');
  const template = fs.readFileSync(path.join(__dirname, 'src', 'template.html'), 'utf-8');

  const modelName = parsed?.meta?.entityModel?.name || 'Knowledge Wiki';
  const html = template
    .replace('__PAGE_TITLE__', `Knowledge Wiki 可视化 · ${modelName}`)
    .replace('/*__INLINE_CSS__*/', () => cssCode)
    .replace('/*__WIKI_DATA__*/', () => `window.__WIKI_DATA__ = ${safeJson};`)
    .replace('/*__INLINE_JS__*/', () => jsCode);

  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  fs.writeFileSync(outPath, html, 'utf-8');
  const kb = (Buffer.byteLength(html, 'utf-8') / 1024).toFixed(1);
  console.log(`已生成单文件可视化页面: ${outPath} (${kb} KB)`);
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
