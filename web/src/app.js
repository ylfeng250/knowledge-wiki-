import cytoscape from 'cytoscape';
import { marked } from 'marked';

const DATA = window.__WIKI_DATA__ || {
  meta: {},
  stats: {},
  entities: [],
  documents: [],
  edges: [],
  provenanceEdges: [],
  conflicts: [],
  timeline: [],
  metrics: [],
  openQuestions: [],
  rootDocs: {},
  lint: {},
};

const entityById = new Map(DATA.entities.map((e) => [e.id, e]));
const docById = new Map(DATA.documents.map((d) => [d.id, d]));

const state = {
  tab: 'graph',
  graphMode: 'entity', // entity | provenance | conflict
  layout: 'cose',
  showRedlinks: true,
  showWikilinks: true,
  searchQuery: '',
  disabledTypes: new Set(),
  conflictKind: 'all',
  timelineFilter: 'all',
  activeRootDoc: '_index.md',
  selectedNodeId: null,
};

let cy = null;

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function renderMarkdownWithWikilinks(mdText) {
  if (!mdText) return '<p class="muted">暂无正文内容</p>';
  let html = marked.parse(mdText, { breaks: true, gfm: true });
  // 将 [[slug]] 替换为可点击跳转按钮
  html = html.replace(/\[\[([^\]|#]+?)(?:\|([^\]]+))?\]\]/g, (_, slug, label) => {
    const clean = slug.trim();
    const target = entityById.get(clean);
    const isRed = !target || target.isRedlink;
    const text = label ? label.trim() : clean;
    return `<button type="button" class="wikilink-pill ${isRed ? 'redlink' : ''}" data-jump="${esc(clean)}">${esc(text)}</button>`;
  });
  // 高亮 [source: ...] 溯源标记
  html = html.replace(/\[source:([^\]]+)\]/gi, (_, inner) => {
    return `<span class="source-chip">source:${esc(inner)}</span>`;
  });
  // 高亮 CONFLICT:
  html = html.replace(/(CONFLICT\s*[:：])/gi, '<span class="conflict-inline">$1</span>');
  return html;
}

function initHeaderAndStats() {
  const model = DATA.meta?.entityModel || {};
  document.getElementById('model-badge').textContent = model.name || 'default';
  const builtAt = DATA.meta?.builtAt ? new Date(DATA.meta.builtAt).toLocaleString('zh-CN') : '未记录构建时间';
  const loc = DATA.meta?.wikiLocation || '';
  document.getElementById('wiki-subtitle').textContent = `${loc} · 更新于 ${builtAt}`;

  const s = DATA.stats || {};
  if ((s.conflicts || 0) > 0) {
    const badge = document.getElementById('tab-conflict-badge');
    badge.textContent = String(s.conflicts);
    badge.classList.remove('hidden');
  }

  const strip = document.getElementById('stats-strip');
  const cards = [
    { label: '实体节点', val: s.entities ?? 0, tab: 'graph' },
    { label: '源文档', val: s.documents ?? 0, tab: 'docs' },
    { label: '结构化关系', val: s.relations ?? 0, tab: 'graph' },
    { label: '内容冲突', val: s.conflicts ?? 0, tab: 'conflicts', alert: (s.conflicts || 0) > 0 },
    { label: '已取代历史值', val: s.supersededItems ?? 0, tab: 'timeline' },
    { label: '量化指标', val: s.metrics ?? 0, tab: 'docs' },
    { label: '待解问题', val: s.openQuestions ?? 0, tab: 'issues' },
    { label: '质量体检项', val: s.lintIssues ?? 0, tab: 'issues' },
  ];
  strip.innerHTML = cards
    .map(
      (c) => `
      <div class="stat-card clickable ${c.alert ? 'alert' : ''}" data-stat-tab="${c.tab}">
        <span class="stat-val">${c.val}</span>
        <span class="stat-label">${c.label}</span>
      </div>`
    )
    .join('');

  strip.querySelectorAll('[data-stat-tab]').forEach((el) => {
    el.addEventListener('click', () => switchTab(el.dataset.statTab));
  });
}

function initTypeFilters() {
  const container = document.getElementById('type-filters');
  const counts = new Map();
  const typeMeta = new Map();

  for (const t of DATA.meta?.entityModel?.entity_types || []) {
    typeMeta.set(t.id, { label: t.label || t.id, color: t.color || '#64748b' });
  }
  for (const e of DATA.entities) {
    if (e.isRedlink) continue;
    counts.set(e.type, (counts.get(e.type) || 0) + 1);
    if (!typeMeta.has(e.type)) {
      typeMeta.set(e.type, { label: e.typeLabel || e.type, color: e.color || '#64748b' });
    }
  }

  const entries = [...counts.entries()].sort((a, b) => b[1] - a[1]);
  container.innerHTML = entries
    .map(([tid, cnt]) => {
      const m = typeMeta.get(tid);
      return `
        <div class="type-chip" data-type="${esc(tid)}">
          <span class="type-chip-left">
            <span class="type-dot" style="background:${esc(m.color)}"></span>
            <span>${esc(m.label)}</span>
          </span>
          <span class="type-count">${cnt}</span>
        </div>`;
    })
    .join('');

  container.querySelectorAll('.type-chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      const tid = chip.dataset.type;
      if (state.disabledTypes.has(tid)) {
        state.disabledTypes.delete(tid);
        chip.classList.remove('off');
      } else {
        state.disabledTypes.add(tid);
        chip.classList.add('off');
      }
      rebuildGraph();
    });
  });
}

function buildCytoscapeElements() {
  const q = state.searchQuery.trim().toLowerCase();
  const nodes = [];
  const edges = [];
  const includedNodeIds = new Set();

  // 计算与冲突直接相关的实体和文档集合（用于 conflict 模式）
  const conflictEntityIds = new Set();
  const conflictDocIds = new Set();
  for (const c of DATA.conflicts) {
    if (c.entitySlug) conflictEntityIds.add(c.entitySlug);
    for (const s of c.sources || []) conflictDocIds.add(`doc:${s}`);
  }
  for (const e of DATA.entities) {
    if (e.hasConflict) conflictEntityIds.add(e.id);
  }
  // 把冲突节点的直接邻居也纳入冲突子图，便于看清上下游影响
  const conflictNeighborhood = new Set(conflictEntityIds);
  for (const edge of DATA.edges) {
    if (conflictEntityIds.has(edge.source)) conflictNeighborhood.add(edge.target);
    if (conflictEntityIds.has(edge.target)) conflictNeighborhood.add(edge.source);
  }

  for (const e of DATA.entities) {
    if (e.isRedlink && !state.showRedlinks) continue;
    if (!e.isRedlink && state.disabledTypes.has(e.type)) continue;
    if (state.graphMode === 'conflict' && !conflictNeighborhood.has(e.id)) continue;

    const matchSearch =
      !q ||
      e.slug.toLowerCase().includes(q) ||
      (e.label || '').toLowerCase().includes(q) ||
      (e.description || '').toLowerCase().includes(q) ||
      (e.aliases || []).some((a) => a.toLowerCase().includes(q)) ||
      (e.body || '').toLowerCase().includes(q);

    includedNodeIds.add(e.id);
    const size = Math.min(62, Math.max(28, 28 + (e.degree || 0) * 4));
    nodes.push({
      data: {
        id: e.id,
        label: e.hasConflict ? `⚠ ${e.label}` : e.label,
        nodeKind: 'entity',
        color: e.color || '#64748b',
        size,
        hasConflict: e.hasConflict ? 'yes' : 'no',
        isRedlink: e.isRedlink ? 'yes' : 'no',
        dimmed: q && !matchSearch ? 'yes' : 'no',
      },
    });
  }

  if (state.graphMode === 'provenance' || state.graphMode === 'conflict') {
    for (const d of DATA.documents) {
      if (state.graphMode === 'conflict' && !conflictDocIds.has(d.id) && !d.hasConflict) continue;
      const matchSearch = !q || d.label.toLowerCase().includes(q) || d.slug.toLowerCase().includes(q);
      includedNodeIds.add(d.id);
      nodes.push({
        data: {
          id: d.id,
          label: d.hasConflict ? `⚠ ${d.label}` : d.label,
          nodeKind: 'document',
          color: '#0ea5e9',
          size: 34,
          hasConflict: d.hasConflict ? 'yes' : 'no',
          isRedlink: 'no',
          dimmed: q && !matchSearch ? 'yes' : 'no',
        },
      });
    }
  }

  // 实体间边
  for (const edge of DATA.edges) {
    if (edge.kind === 'wikilink' && !state.showWikilinks) continue;
    if (!includedNodeIds.has(edge.source) || !includedNodeIds.has(edge.target)) continue;
    edges.push({
      data: {
        id: edge.id,
        source: edge.source,
        target: edge.target,
        label: edge.kind === 'relation' ? edge.label : '',
        kind: edge.kind,
        superseded: edge.superseded ? 'yes' : 'no',
      },
    });
  }

  // 溯源边（文档 -> 实体）
  if (state.graphMode === 'provenance' || state.graphMode === 'conflict') {
    for (const pe of DATA.provenanceEdges) {
      if (!includedNodeIds.has(pe.source) || !includedNodeIds.has(pe.target)) continue;
      edges.push({
        data: {
          id: pe.id,
          source: pe.source,
          target: pe.target,
          label: '',
          kind: 'provenance',
          superseded: 'no',
        },
      });
    }
  }

  return [...nodes, ...edges];
}

function getCyStyles() {
  const isDark = document.documentElement.getAttribute('data-theme') === 'dark';
  const textColor = isDark ? '#e5e9f2' : '#1e293b';
  const edgeTextBg = isDark ? '#131926' : '#ffffff';
  const mutedEdge = isDark ? '#475569' : '#94a3b8';

  return [
    {
      selector: 'node',
      style: {
        label: 'data(label)',
        'background-color': 'data(color)',
        width: 'data(size)',
        height: 'data(size)',
        color: textColor,
        'font-size': 11,
        'font-weight': 600,
        'text-valign': 'bottom',
        'text-margin-y': 6,
        'text-max-width': 130,
        'text-wrap': 'ellipsis',
        'border-width': 2,
        'border-color': isDark ? '#0c1018' : '#ffffff',
        'transition-property': 'opacity, border-width',
        'transition-duration': '0.15s',
      },
    },
    {
      selector: 'node[nodeKind = "document"]',
      style: {
        shape: 'round-rectangle',
        width: 'label',
        padding: '10px',
        height: 28,
        'text-valign': 'center',
        'text-margin-y': 0,
        color: '#ffffff',
        'font-size': 11,
        'background-color': '#0284c7',
      },
    },
    {
      selector: 'node[isRedlink = "yes"]',
      style: {
        'background-color': isDark ? '#1e293b' : '#f1f5f9',
        'border-style': 'dashed',
        'border-width': 2,
        'border-color': '#94a3b8',
      },
    },
    {
      selector: 'node[hasConflict = "yes"]',
      style: {
        'border-color': '#ef4444',
        'border-width': 4,
        'shadow-blur': 14,
        'shadow-color': 'rgba(239, 68, 68, 0.55)',
        'shadow-opacity': 1,
      },
    },
    {
      selector: 'node[dimmed = "yes"]',
      style: { opacity: 0.18 },
    },
    {
      selector: 'node:selected',
      style: {
        'border-color': '#2563eb',
        'border-width': 5,
      },
    },
    {
      selector: 'edge',
      style: {
        width: 1.6,
        'line-color': mutedEdge,
        'target-arrow-color': mutedEdge,
        'target-arrow-shape': 'triangle',
        'arrow-scale': 0.85,
        'curve-style': 'bezier',
        label: 'data(label)',
        'font-size': 9,
        color: textColor,
        'text-background-color': edgeTextBg,
        'text-background-opacity': 0.85,
        'text-background-padding': 2,
        'text-rotation': 'autorotate',
      },
    },
    {
      selector: 'edge[kind = "relation"]',
      style: {
        width: 2.1,
        'line-color': '#3b82f6',
        'target-arrow-color': '#3b82f6',
      },
    },
    {
      selector: 'edge[kind = "wikilink"]',
      style: {
        'line-style': 'dashed',
        opacity: 0.55,
      },
    },
    {
      selector: 'edge[kind = "provenance"]',
      style: {
        'line-style': 'dotted',
        'line-color': '#0ea5e9',
        'target-arrow-color': '#0ea5e9',
        opacity: 0.55,
      },
    },
    {
      selector: 'edge[superseded = "yes"]',
      style: {
        'line-style': 'dashed',
        'line-color': '#f59e0b',
        'target-arrow-color': '#f59e0b',
      },
    },
    {
      selector: '.faded',
      style: { opacity: 0.14 },
    },
    {
      selector: '.highlighted',
      style: { opacity: 1, 'z-index': 99 },
    },
  ];
}

function layoutConfig(name) {
  if (name === 'cose') {
    return { name: 'cose', animate: false, nodeRepulsion: 9000, idealEdgeLength: 120, padding: 36 };
  }
  if (name === 'breadthfirst') {
    return { name: 'breadthfirst', directed: true, spacingFactor: 1.35, padding: 36 };
  }
  if (name === 'concentric') {
    return {
      name: 'concentric',
      padding: 36,
      minNodeSpacing: 45,
      concentric: (n) => (n.data('hasConflict') === 'yes' ? 10 : n.degree()),
    };
  }
  return { name: 'circle', padding: 36 };
}

function rebuildGraph() {
  const container = document.getElementById('cy');
  const emptyEl = document.getElementById('graph-empty');
  const elements = buildCytoscapeElements();

  if (cy) {
    cy.destroy();
    cy = null;
  }

  if (elements.length === 0) {
    emptyEl.classList.remove('hidden');
    return;
  }
  emptyEl.classList.add('hidden');

  cy = cytoscape({
    container,
    elements,
    style: getCyStyles(),
    layout: layoutConfig(state.layout),
    wheelSensitivity: 0.25,
  });

  cy.on('tap', 'node', (evt) => {
    const id = evt.target.id();
    openNodeDrawer(id);
  });

  cy.on('tap', (evt) => {
    if (evt.target === cy) {
      cy.elements().removeClass('faded highlighted');
    }
  });

  cy.on('mouseover', 'node', (evt) => {
    const node = evt.target;
    const hood = node.closedNeighborhood();
    cy.elements().addClass('faded');
    hood.removeClass('faded').addClass('highlighted');
  });

  cy.on('mouseout', 'node', () => {
    cy.elements().removeClass('faded highlighted');
  });
}

function focusNodeInGraph(nodeId) {
  switchTab('graph');
  if (!cy) rebuildGraph();
  if (!cy) return;
  let ele = cy.getElementById(nodeId);
  if (ele.length === 0) {
    // 若节点在当前筛选中被隐藏，自动切回全量实体视图
    state.graphMode = nodeId.startsWith('doc:') ? 'provenance' : 'entity';
    state.disabledTypes.clear();
    document.querySelectorAll('.type-chip').forEach((c) => c.classList.remove('off'));
    syncModeButtons();
    rebuildGraph();
    ele = cy ? cy.getElementById(nodeId) : null;
  }
  if (ele && ele.length > 0) {
    cy.elements().unselect();
    ele.select();
    cy.animate({ center: { eles: ele }, zoom: Math.max(cy.zoom(), 1.15) }, { duration: 280 });
    openNodeDrawer(nodeId);
  }
}

function openNodeDrawer(nodeId) {
  state.selectedNodeId = nodeId;
  const drawer = document.getElementById('detail-drawer');
  const titleArea = document.getElementById('drawer-title-area');
  const bodyEl = document.getElementById('drawer-body');
  drawer.classList.remove('collapsed');

  if (nodeId.startsWith('doc:')) {
    const doc = docById.get(nodeId);
    if (!doc) return;
    titleArea.innerHTML = `
      <div class="drawer-title">${esc(doc.label)}</div>
      <div style="display:flex;gap:6px;flex-wrap:wrap;">
        <span class="badge badge-accent">源文档</span>
        ${doc.format ? `<span class="badge badge-muted">${esc(doc.format)}</span>` : ''}
        ${doc.docDate ? `<span class="badge badge-muted">${esc(doc.docDate)}</span>` : ''}
        ${doc.hasConflict ? `<span class="badge badge-danger">涉及 ${doc.conflictCount} 处冲突</span>` : ''}
      </div>
    `;
    const docConflicts = DATA.conflicts.filter((c) => (c.sources || []).includes(doc.slug));
    const docMetrics = DATA.metrics.filter((m) => m.sourceDoc === doc.slug);
    bodyEl.innerHTML = `
      ${
        docConflicts.length
          ? `<div class="drawer-block conflict-block">
              <div class="drawer-block-title">涉及的内容冲突 (${docConflicts.length})</div>
              ${docConflicts.map((c) => `<div style="margin-bottom:6px;font-size:12px;">• ${esc(c.summary)}</div>`).join('')}
            </div>`
          : ''
      }
      <div class="drawer-block">
        <div class="drawer-block-title">关联实体 (${doc.linkedEntities.length})</div>
        <div class="link-pills">
          ${doc.linkedEntities.map((s) => `<button class="wikilink-pill" data-jump="${esc(s)}">${esc(s)}</button>`).join('') || '<span class="muted">无</span>'}
        </div>
      </div>
      ${
        docMetrics.length
          ? `<div class="drawer-block">
              <div class="drawer-block-title">本文档指标 (${docMetrics.length})</div>
              ${docMetrics.map((m) => `<div style="font-size:12px;margin-bottom:4px;"><strong>${esc(m.metric)}</strong>: ${esc(m.value)} <span class="muted">(${esc(m.basis)})</span></div>`).join('')}
            </div>`
          : ''
      }
    `;
    bindJumpButtons(bodyEl);
    return;
  }

  const ent = entityById.get(nodeId);
  if (!ent) return;

  const nodeConflicts = DATA.conflicts.filter((c) => c.entitySlug === ent.slug);
  const outgoing = DATA.edges.filter((e) => e.source === ent.id && e.kind === 'relation');
  const incoming = DATA.edges.filter((e) => e.target === ent.id && e.kind === 'relation');

  titleArea.innerHTML = `
    <div class="drawer-title">${esc(ent.label)}</div>
    <div style="display:flex;gap:6px;flex-wrap:wrap;">
      <span class="badge" style="background:${esc(ent.color)}22;color:${esc(ent.color)};">${esc(ent.typeLabel)}</span>
      <span class="badge badge-muted">${esc(ent.slug)}</span>
      ${ent.hasConflict ? `<span class="badge badge-danger">⚠ ${ent.conflictCount} 处冲突</span>` : ''}
      ${ent.supersededCount ? `<span class="badge badge-warn">${ent.supersededCount} 处历史变更</span>` : ''}
    </div>
  `;

  bodyEl.innerHTML = `
    ${ent.description ? `<div class="muted">${esc(ent.description)}</div>` : ''}
    ${
      ent.aliases && ent.aliases.length
        ? `<div class="drawer-block">
            <div class="drawer-block-title">别名 / 同义称呼</div>
            <div class="link-pills">${ent.aliases.map((a) => `<span class="badge badge-muted">${esc(a)}</span>`).join('')}</div>
          </div>`
        : ''
    }
    ${
      nodeConflicts.length
        ? `<div class="drawer-block conflict-block">
            <div class="drawer-block-title">⚠ 本节点存在内容冲突 (${nodeConflicts.length})</div>
            ${nodeConflicts
              .map(
                (c) => `
              <div style="margin-bottom:8px;font-size:12px;">
                <div><strong>${esc(c.section || '冲突项')}</strong>：${esc(c.summary)}</div>
                <div class="muted" style="margin-top:2px;">来源：${esc((c.sources || []).join(', ') || '未标')}</div>
              </div>`
              )
              .join('')}
          </div>`
        : ''
    }
    ${
      outgoing.length || incoming.length
        ? `<div class="drawer-block">
            <div class="drawer-block-title">结构化关系 (${outgoing.length + incoming.length})</div>
            <div style="display:flex;flex-direction:column;gap:5px;font-size:12px;">
              ${outgoing
                .map(
                  (e) =>
                    `<div>→ <code>${esc(e.label)}</code> <button class="wikilink-pill" data-jump="${esc(e.target)}">${esc(e.target)}</button></div>`
                )
                .join('')}
              ${incoming
                .map(
                  (e) =>
                    `<div>← <button class="wikilink-pill" data-jump="${esc(e.source)}">${esc(e.source)}</button> <code>${esc(e.label)}</code></div>`
                )
                .join('')}
            </div>
          </div>`
        : ''
    }
    ${
      ent.sources && ent.sources.length
        ? `<div class="drawer-block">
            <div class="drawer-block-title">支撑文档 (${ent.sources.length})</div>
            <div class="link-pills">${ent.sources.map((s) => `<button class="wikilink-pill" data-jump="doc:${esc(s)}">${esc(s)}</button>`).join('')}</div>
          </div>`
        : ''
    }
    <div class="markdown-body">${renderMarkdownWithWikilinks(ent.body)}</div>
  `;
  bindJumpButtons(bodyEl);
}

function bindJumpButtons(root) {
  root.querySelectorAll('[data-jump]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = btn.dataset.jump;
      if (target) focusNodeInGraph(target);
    });
  });
}

function renderConflictsTab() {
  const listEl = document.getElementById('conflicts-list');
  const q = state.searchQuery.trim().toLowerCase();
  const items = DATA.conflicts.filter((c) => {
    if (state.conflictKind !== 'all' && c.kind !== state.conflictKind) return false;
    if (!q) return true;
    return (
      (c.summary || '').toLowerCase().includes(q) ||
      (c.entityLabel || '').toLowerCase().includes(q) ||
      (c.raw || '').toLowerCase().includes(q) ||
      (c.sources || []).some((s) => s.toLowerCase().includes(q))
    );
  });

  if (items.length === 0) {
    listEl.innerHTML = `<div class="card-box muted">当前筛选条件下没有检测到冲突项。</div>`;
    return;
  }

  listEl.innerHTML = items
    .map((c) => {
      const kindBadge =
        c.kind === 'metric_discrepancy'
          ? '<span class="badge badge-warn">指标口径差异</span>'
          : '<span class="badge badge-danger">事实 / 规则冲突</span>';
      const locateBtn = c.entitySlug
        ? `<button class="btn-sm btn-primary" data-jump="${esc(c.entitySlug)}">在图谱中定位</button>`
        : c.sources && c.sources[0]
          ? `<button class="btn-sm" data-jump="doc:${esc(c.sources[0])}">查看相关文档</button>`
          : '';
      return `
        <article class="conflict-card">
          <div class="conflict-card-head">
            <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap;">
              ${kindBadge}
              <strong>${esc(c.entityLabel)}</strong>
              ${c.section ? `<span class="badge badge-muted">${esc(c.section)}</span>` : ''}
            </div>
            <div>${locateBtn}</div>
          </div>
          <div style="font-size:13px;margin-bottom:8px;">${esc(c.summary)}</div>
          <div class="conflict-sides">
            ${(c.sides || [])
              .map(
                (side, idx) => `
              <div class="conflict-side">
                <div class="conflict-side-tag">观点 / 口径 ${idx + 1}</div>
                <div>${esc(side)}</div>
              </div>`
              )
              .join('')}
          </div>
          <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap;font-size:12px;" class="muted">
            <span>涉及来源：</span>
            ${(c.sources || []).map((s) => `<button class="wikilink-pill" data-jump="doc:${esc(s)}">${esc(s)}</button>`).join('') || '未标注'}
            ${c.asOf ? `<span>· as-of: ${esc(c.asOf)}</span>` : ''}
          </div>
        </article>`;
    })
    .join('');

  bindJumpButtons(listEl);
}

function renderDocsAndMetricsTab() {
  const docsEl = document.getElementById('documents-grid');
  const q = state.searchQuery.trim().toLowerCase();

  const docs = DATA.documents.filter(
    (d) => !q || d.label.toLowerCase().includes(q) || d.slug.toLowerCase().includes(q)
  );
  docsEl.innerHTML =
    docs
      .map(
        (d) => `
      <div class="card-box">
        <div class="doc-card-title">${esc(d.label)}</div>
        <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:10px;">
          ${d.format ? `<span class="badge badge-muted">${esc(d.format)}</span>` : ''}
          ${d.docDate ? `<span class="badge badge-muted">${esc(d.docDate)}</span>` : ''}
          <span class="badge badge-accent">${d.linkedEntities.length} 个关联实体</span>
          ${d.hasConflict ? `<span class="badge badge-danger">${d.conflictCount} 处冲突</span>` : ''}
        </div>
        <div class="link-pills">
          ${d.linkedEntities
            .slice(0, 8)
            .map((s) => `<button class="wikilink-pill" data-jump="${esc(s)}">${esc(s)}</button>`)
            .join('')}
          ${d.linkedEntities.length > 8 ? `<span class="muted">+${d.linkedEntities.length - 8}</span>` : ''}
        </div>
      </div>`
      )
      .join('') || '<div class="card-box muted">暂无源文档记录</div>';
  bindJumpButtons(docsEl);

  const metricsWrap = document.getElementById('metrics-table-wrap');
  const metrics = DATA.metrics.filter(
    (m) =>
      !q ||
      m.metric.toLowerCase().includes(q) ||
      m.value.toLowerCase().includes(q) ||
      m.basis.toLowerCase().includes(q) ||
      m.sourceDoc.toLowerCase().includes(q)
  );
  if (!metrics.length) {
    metricsWrap.innerHTML = '<div style="padding:16px;" class="muted">暂无提取到的量化指标。</div>';
    return;
  }
  metricsWrap.innerHTML = `
    <table>
      <thead>
        <tr>
          <th>指标名称</th>
          <th>数值</th>
          <th>口径 / 定义</th>
          <th>版本 / 时间</th>
          <th>来源文档</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        ${metrics
          .map(
            (m) => `
          <tr class="${m.hasDiscrepancy ? 'row-conflict' : ''}">
            <td><strong>${esc(m.metric)}</strong></td>
            <td><code>${esc(m.value)}</code></td>
            <td>${esc(m.basis || '-')}</td>
            <td>${esc(m.period || '-')}</td>
            <td><button class="wikilink-pill" data-jump="doc:${esc(m.sourceDoc)}">${esc(m.sourceDoc)}</button></td>
            <td>${m.hasDiscrepancy ? '<span class="badge badge-danger">多口径差异</span>' : '<span class="badge badge-ok">一致</span>'}</td>
          </tr>`
          )
          .join('')}
      </tbody>
    </table>`;
  bindJumpButtons(metricsWrap);
}

function renderTimelineTab() {
  const el = document.getElementById('timeline-list');
  const q = state.searchQuery.trim().toLowerCase();
  const items = DATA.timeline.filter((t) => {
    if (state.timelineFilter === 'superseded' && !t.superseded) return false;
    if (state.timelineFilter === 'active' && t.superseded) return false;
    if (!q) return true;
    return (
      t.text.toLowerCase().includes(q) ||
      (t.entityLabel || '').toLowerCase().includes(q)
    );
  });
  if (!items.length) {
    el.innerHTML = '<div class="card-box muted">暂无带时间有效性标记（valid_from / valid_to）的记录。</div>';
    return;
  }
  el.innerHTML = items
    .map(
      (t) => `
      <div class="tl-item ${t.superseded ? 'superseded' : 'current'}">
        <div class="tl-meta">
          ${t.superseded ? '<span class="badge badge-warn">已被取代</span>' : '<span class="badge badge-ok">当前生效</span>'}
          ${t.entitySlug ? `<button class="wikilink-pill" data-jump="${esc(t.entitySlug)}">${esc(t.entityLabel)}</button>` : `<strong>${esc(t.entityLabel)}</strong>`}
          ${t.validFrom ? `<span class="badge badge-muted">valid_from: ${esc(t.validFrom)}</span>` : ''}
          ${t.validTo ? `<span class="badge badge-muted">valid_to: ${esc(t.validTo)}</span>` : ''}
        </div>
        <div>${esc(t.text)}</div>
      </div>`
    )
    .join('');
  bindJumpButtons(el);
}

function renderIssuesTab() {
  const qEl = document.getElementById('questions-list');
  if (!DATA.openQuestions.length) {
    qEl.innerHTML = '<div class="card-box muted">暂无待解问题记录。</div>';
  } else {
    qEl.innerHTML = DATA.openQuestions
      .map((item) => {
        const badge =
          item.status === 'RESOLVED'
            ? '<span class="badge badge-ok">已解决</span>'
            : item.status === 'UNRESOLVABLE'
              ? '<span class="badge badge-muted">语料缺失</span>'
              : '<span class="badge badge-warn">待解 OPEN</span>';
        return `
          <div class="q-item">
            <div style="display:flex;gap:8px;align-items:center;margin-bottom:6px;flex-wrap:wrap;">
              ${badge}
              <span class="badge badge-muted">${esc(item.sourceDoc)}</span>
              ${item.targetSlug ? `<button class="wikilink-pill" data-jump="${esc(item.targetSlug)}">→ ${esc(item.targetSlug)}</button>` : ''}
            </div>
            <div style="font-size:13px;">${esc(item.text)}</div>
          </div>`;
      })
      .join('');
    bindJumpButtons(qEl);
  }

  const lint = DATA.lint || {};
  const lintBox = document.getElementById('lint-summary-box');
  lintBox.innerHTML = `
    <h3 style="margin-top:0;">自动化质量检查 (kwiki lint)</h3>
    <div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;font-size:13px;">
      <div>断链 / 红链：<strong>${(lint.broken_links || []).length}</strong></div>
      <div>重复实体名：<strong>${(lint.duplicate_names || []).length}</strong></div>
      <div>未入索引文件：<strong>${(lint.missing_from_index || []).length}</strong></div>
      <div>悬空索引条目：<strong>${(lint.orphan_index_entries || []).length}</strong></div>
      <div>非法实体类型：<strong>${(lint.invalid_entity_types || []).length}</strong></div>
      <div>大文件 (>20KB)：<strong>${(lint.oversized_files || []).length}</strong></div>
    </div>
    ${
      (lint.broken_links || []).length
        ? `<div style="margin-top:10px;font-size:12px;" class="muted">部分断链示例：${lint.broken_links
            .slice(0, 6)
            .map((b) => `<code>${esc(b.source)} → [[${esc(b.target)}]]</code>`)
            .join(' · ')}</div>`
        : ''
    }
  `;

  const escBox = document.getElementById('escalations-box');
  const escMd = DATA.rootDocs?.['escalations.md'];
  escBox.innerHTML = escMd
    ? `<h3>关键风险与升级清单 (escalations.md)</h3>${renderMarkdownWithWikilinks(escMd)}`
    : '<div class="muted">暂无 escalations.md 文件。</div>';
  bindJumpButtons(escBox);
}

function renderOverviewTab() {
  const viewer = document.getElementById('root-doc-viewer');
  const md = DATA.rootDocs?.[state.activeRootDoc] || '';
  viewer.innerHTML = md
    ? renderMarkdownWithWikilinks(md)
    : `<div class="muted">当前 Wiki 中未生成 ${esc(state.activeRootDoc)}。</div>`;
  bindJumpButtons(viewer);
}

function switchTab(tabName) {
  state.tab = tabName;
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.tab === tabName);
  });
  document.querySelectorAll('.tab-panel').forEach((panel) => {
    panel.classList.toggle('active', panel.id === `panel-${tabName}`);
  });
  if (tabName === 'graph' && cy) {
    setTimeout(() => {
      cy.resize();
      cy.fit(undefined, 36);
    }, 30);
  }
}

function syncModeButtons() {
  document.querySelectorAll('#graph-mode-group .seg-btn').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mode === state.graphMode);
  });
}

function bindControls() {
  document.querySelectorAll('.nav-tab').forEach((btn) => {
    btn.addEventListener('click', () => switchTab(btn.dataset.tab));
  });

  document.querySelectorAll('#graph-mode-group .seg-btn').forEach((btn) => {
    btn.addEventListener('click', () => {
      state.graphMode = btn.dataset.mode;
      syncModeButtons();
      rebuildGraph();
    });
  });

  document.getElementById('layout-select').addEventListener('change', (e) => {
    state.layout = e.target.value;
    if (cy) cy.layout(layoutConfig(state.layout)).run();
  });

  document.getElementById('btn-fit').addEventListener('click', () => {
    if (cy) cy.fit(undefined, 36);
  });

  document.getElementById('btn-reset').addEventListener('click', () => {
    state.disabledTypes.clear();
    state.searchQuery = '';
    state.graphMode = 'entity';
    document.getElementById('global-search').value = '';
    document.querySelectorAll('.type-chip').forEach((c) => c.classList.remove('off'));
    syncModeButtons();
    rebuildGraph();
    renderConflictsTab();
    renderDocsAndMetricsTab();
    renderTimelineTab();
  });

  document.getElementById('toggle-redlinks').addEventListener('change', (e) => {
    state.showRedlinks = e.target.checked;
    rebuildGraph();
  });

  document.getElementById('toggle-wikilinks').addEventListener('change', (e) => {
    state.showWikilinks = e.target.checked;
    rebuildGraph();
  });

  document.getElementById('drawer-close').addEventListener('click', () => {
    document.getElementById('detail-drawer').classList.add('collapsed');
  });

  let searchTimer = null;
  document.getElementById('global-search').addEventListener('input', (e) => {
    state.searchQuery = e.target.value;
    clearTimeout(searchTimer);
    searchTimer = setTimeout(() => {
      rebuildGraph();
      renderConflictsTab();
      renderDocsAndMetricsTab();
      renderTimelineTab();
    }, 160);
  });

  document.getElementById('theme-toggle').addEventListener('click', () => {
    const html = document.documentElement;
    const next = html.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    html.setAttribute('data-theme', next);
    document.getElementById('theme-toggle').textContent = next === 'dark' ? '☀' : '☾';
    if (cy) cy.style(getCyStyles());
  });

  document.querySelectorAll('#conflict-kind-filter .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.conflictKind = chip.dataset.kind;
      document.querySelectorAll('#conflict-kind-filter .chip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      renderConflictsTab();
    });
  });

  document.querySelectorAll('#timeline-filter .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.timelineFilter = chip.dataset.tl;
      document.querySelectorAll('#timeline-filter .chip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      renderTimelineTab();
    });
  });

  document.querySelectorAll('#root-doc-tabs .chip').forEach((chip) => {
    chip.addEventListener('click', () => {
      state.activeRootDoc = chip.dataset.doc;
      document.querySelectorAll('#root-doc-tabs .chip').forEach((c) => c.classList.remove('active'));
      chip.classList.add('active');
      renderOverviewTab();
    });
  });
}

function boot() {
  initHeaderAndStats();
  initTypeFilters();
  bindControls();
  rebuildGraph();
  renderConflictsTab();
  renderDocsAndMetricsTab();
  renderTimelineTab();
  renderIssuesTab();
  renderOverviewTab();
}

boot();
