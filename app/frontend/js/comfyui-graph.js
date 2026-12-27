/**
 * ComfyUI 工作流节点图可视化与 V1 参数编辑器（零依赖原生 SVG + HTML）。
 *
 * 将 ComfyUI API workflow JSON（nodeId -> { class_type, inputs }）按拓扑层级
 * 自动排布为左右流向的节点卡片与彩色贝塞尔曲线连线，支持缩放平移、点选节点
 * 修改标量/文本参数，并一键保存为平台工作流模板或直接回传 ComfyUI 重跑。
 */
import { escapeHtml, errorBox } from './util.js';
import { api } from './api.js';
import { store } from './store.js';

const LINK_COLORS = {
  model: '#8b5cf6',
  clip: '#f59e0b',
  conditioning: '#f97316',
  positive: '#f97316',
  negative: '#ef4444',
  latent: '#ec4899',
  samples: '#ec4899',
  vae: '#dc2626',
  image: '#3b82f6',
  pixels: '#3b82f6',
};

function isLink(val) {
  return Array.isArray(val) && val.length === 2 && (typeof val[0] === 'string' || typeof val[0] === 'number');
}

function linkColor(inputName) {
  const k = String(inputName || '').toLowerCase();
  for (const [key, color] of Object.entries(LINK_COLORS)) {
    if (k.includes(key)) return color;
  }
  return '#64748b';
}

const NODE_CATEGORIES = [
  { key: 'output', label: '输出', color: '#10b981', re: /(SaveImage|PreviewImage|SaveVideo|VHS_VideoCombine|Output)/i },
  { key: 'sampler', label: '采样', color: '#8b5cf6', re: /(KSampler|Sampler|Scheduler|Noise|Guider)/i },
  { key: 'cond', label: '条件/提示词', color: '#f59e0b', re: /(CLIPTextEncode|Conditioning|FluxGuidance|ReferenceLatent|ControlNetApply|Prompt)/i },
  { key: 'latent', label: '潜空间/VAE', color: '#ec4899', re: /(Latent|VAEEncode|VAEDecode|InpaintModelConditioning)/i },
  { key: 'loader', label: '加载/素材', color: '#3b82f6', re: /(Loader|LoadImage|LoadVideo|Checkpoint|UNET|CLIP|ControlNet|Lora)/i },
  { key: 'other', label: '其他', color: '#64748b', re: /.*/ },
];

function nodeCategory(classType) {
  const s = String(classType || '');
  return NODE_CATEGORIES.find((c) => c.re.test(s)) || NODE_CATEGORIES[NODE_CATEGORIES.length - 1];
}

function layoutWorkflow(workflow) {
  const ids = Object.keys(workflow || {});
  const parents = new Map(ids.map((id) => [id, []]));
  const children = new Map(ids.map((id) => [id, []]));
  ids.forEach((id) => {
    const inputs = (workflow[id]?.inputs && typeof workflow[id].inputs === 'object') ? workflow[id].inputs : {};
    for (const val of Object.values(inputs)) {
      if (isLink(val)) {
        const src = String(val[0]);
        if (workflow[src]) {
          parents.get(id).push(src);
          children.get(src).push(id);
        }
      }
    }
  });

  // 1) ASAP 拓扑层级
  const depth = new Map();
  const visiting = new Set();
  const calcDepth = (id) => {
    if (depth.has(id)) return depth.get(id);
    if (visiting.has(id)) return 0;
    visiting.add(id);
    let maxParent = -1;
    for (const src of parents.get(id) || []) {
      maxParent = Math.max(maxParent, calcDepth(src));
    }
    visiting.delete(id);
    const d = maxParent + 1;
    depth.set(id, d);
    return d;
  };
  ids.forEach((id) => calcDepth(id));

  // 2) ALAP 向右靠拢：把孤立在最左列的加载器/Latent 拉到紧邻下游消费者，提升画布利用率并缩短跨列连线
  const byDepthDesc = [...ids].sort((a, b) => (depth.get(b) || 0) - (depth.get(a) || 0));
  byDepthDesc.forEach((id) => {
    const ch = children.get(id) || [];
    if (!ch.length) return;
    const minChild = Math.min(...ch.map((c) => depth.get(c) || 0));
    const cur = depth.get(id) || 0;
    if (minChild - 1 > cur) depth.set(id, minChild - 1);
  });

  const cols = new Map();
  ids.forEach((id) => {
    const col = depth.get(id) || 0;
    if (!cols.has(col)) cols.set(col, []);
    cols.get(col).push(id);
  });

  const NODE_W = 212;
  const COL_GAP = 54;
  const ROW_GAP = 16;
  const PAD_X = 20;
  const PAD_Y = 20;

  // 先预估每个节点尺寸，再按列总高做垂直居中与上游重心排序
  const nodeMeta = new Map();
  ids.forEach((id) => {
    const node = workflow[id] || {};
    const inputs = (node.inputs && typeof node.inputs === 'object') ? node.inputs : {};
    const linkEntries = Object.entries(inputs).filter(([, v]) => isLink(v));
    const scalarEntries = Object.entries(inputs).filter(([, v]) => !isLink(v));
    const headerH = 34;
    const slotsH = Math.max(1, linkEntries.length) * 20;
    const previewH = Math.min(3, scalarEntries.length) * 18 + (scalarEntries.length ? 8 : 0);
    const h = headerH + slotsH + previewH + 10;
    const classType = String(node.class_type || 'Unknown');
    nodeMeta.set(id, {
      id,
      classType,
      category: nodeCategory(classType),
      inputs,
      linkEntries,
      scalarEntries,
      headerH,
      h,
    });
  });

  const sortedCols = [...cols.keys()].sort((a, b) => a - b);
  const colHeights = new Map();
  let maxColH = 240;
  sortedCols.forEach((colIdx) => {
    const colIds = cols.get(colIdx);
    const totalH = colIds.reduce((sum, id) => sum + nodeMeta.get(id).h, 0) + Math.max(0, colIds.length - 1) * ROW_GAP;
    colHeights.set(colIdx, totalH);
    maxColH = Math.max(maxColH, totalH);
  });

  const nodes = new Map();
  const edges = [];
  let maxX = 480;
  let maxY = maxColH + PAD_Y * 2;
  const yCenterMap = new Map();

  sortedCols.forEach((colIdx, visualCol) => {
    const colIds = cols.get(colIdx);
    // 依据已排好左侧上游节点的 Y 中心排序，减少连线交叉
    colIds.sort((a, b) => {
      const avgY = (id) => {
        const ps = (parents.get(id) || []).filter((p) => yCenterMap.has(p));
        if (!ps.length) return Number.MAX_SAFE_INTEGER;
        return ps.reduce((s, p) => s + yCenterMap.get(p), 0) / ps.length;
      };
      return avgY(a) - avgY(b);
    });

    const colH = colHeights.get(colIdx) || 0;
    let curY = PAD_Y + Math.max(0, Math.round((maxColH - colH) / 2));
    colIds.forEach((id) => {
      const meta = nodeMeta.get(id);
      const x = PAD_X + visualCol * (NODE_W + COL_GAP);
      const y = curY;

      const inputAnchors = {};
      meta.linkEntries.forEach(([key], idx) => {
        inputAnchors[key] = { x, y: y + meta.headerH + 10 + idx * 20 };
      });
      const outputAnchor = { x: x + NODE_W, y: y + meta.headerH + 10 };

      nodes.set(id, {
        ...meta,
        x,
        y,
        w: NODE_W,
        inputAnchors,
        outputAnchor,
      });
      yCenterMap.set(id, y + meta.h / 2);
      curY += meta.h + ROW_GAP;
      maxX = Math.max(maxX, x + NODE_W + PAD_X);
      maxY = Math.max(maxY, y + meta.h + PAD_Y);
    });
  });

  nodes.forEach((target) => {
    target.linkEntries.forEach(([inputName, val]) => {
      const srcId = String(val[0]);
      const srcSlot = Number(val[1] || 0);
      const src = nodes.get(srcId);
      if (!src) return;
      const from = {
        x: src.outputAnchor.x,
        y: src.outputAnchor.y + Math.min(2, srcSlot) * 14,
      };
      const to = target.inputAnchors[inputName];
      edges.push({
        fromId: srcId,
        toId: target.id,
        inputName,
        color: linkColor(inputName),
        from,
        to,
      });
    });
  });

  return { nodes, edges, width: maxX, height: maxY };
}

function previewScalar(val) {
  if (typeof val === 'string') return val.length > 22 ? `${val.slice(0, 22)}…` : val;
  return String(val);
}

/**
 * 在指定容器内渲染 ComfyUI 工作流节点图与参数编辑面板。
 */
export function mountComfyGraphEditor(container, {
  workflow,
  endpoint = '',
  hasLiveFile = false,
  canEdit = false,
  onSaveTemplate = null,
  onRerun = null,
}) {
  if (!container) return;
  let working = JSON.parse(JSON.stringify(workflow || {}));
  const nodeIds = Object.keys(working);
  if (!nodeIds.length) {
    container.innerHTML = '<p class="t-dim">当前作业暂无可解析的 ComfyUI 工作流节点。</p>';
    return;
  }

  let selectedId = nodeIds.find((id) => /KSampler/i.test(working[id]?.class_type || '')) || nodeIds[0];
  let scale = 0.86;
  let panX = 0;
  let panY = 0;
  let dirty = false;

  const usedCategories = NODE_CATEGORIES.filter((cat) =>
    nodeIds.some((id) => nodeCategory(working[id]?.class_type).key === cat.key),
  );
  const legendHtml = usedCategories.map((c) =>
    `<span class="cg-leg"><i style="background:${c.color}"></i>${c.label}</span>`,
  ).join('');

  container.innerHTML = `
    <div class="cg-wrap">
      <div class="cg-toolbar">
        <div class="cg-meta">
          <span class="chip ${hasLiveFile ? 'ok' : ''}">${hasLiveFile ? '实发节点快照' : '参数还原快照'}</span>
          <span class="t-dim">${nodeIds.length} 个节点${endpoint ? ` · ${escapeHtml(endpoint)}` : ''}</span>
          <span class="cg-legend">${legendHtml}</span>
          <span class="cg-dirty" data-cg-dirty hidden>● 参数已修改</span>
        </div>
        <div class="cg-tools">
          <button type="button" class="btn xs" data-cg-zoom="-0.12" title="缩小">－</button>
          <span class="cg-zoom-val" data-cg-zoom-label>86%</span>
          <button type="button" class="btn xs" data-cg-zoom="0.12" title="放大">＋</button>
          <button type="button" class="btn xs" data-cg-fit>适应画布</button>
          ${canEdit && onSaveTemplate ? '<button type="button" class="btn xs" data-cg-save-tpl><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-save"/></svg>存为工作流模板</button>' : ''}
          ${canEdit && onRerun ? '<button type="button" class="btn xs primary" data-cg-rerun><svg class="action-icon" width="16" height="16" aria-hidden="true"><use href="#ic-retry"/></svg>用此工作流重跑</button>' : ''}
        </div>
      </div>
      <div class="cg-save-bar" data-cg-save-bar hidden>
        <input class="ctl sm" data-cg-tpl-name placeholder="输入模板名称（如：仙侠 3D Qwen 首图模板）" maxlength="60">
        <button type="button" class="btn sm primary" data-cg-tpl-confirm>确认保存模板</button>
        <button type="button" class="btn sm" data-cg-tpl-cancel>取消</button>
      </div>
      <div class="cg-main">
        <div class="cg-viewport" data-cg-viewport>
          <div class="cg-stage" data-cg-stage></div>
        </div>
        <aside class="cg-inspector" data-cg-inspector></aside>
      </div>
      <p class="cg-status" data-cg-status role="status"></p>
    </div>`;

  const stage = container.querySelector('[data-cg-stage]');
  const viewport = container.querySelector('[data-cg-viewport]');
  const inspector = container.querySelector('[data-cg-inspector]');
  const zoomLabel = container.querySelector('[data-cg-zoom-label]');
  const dirtyBadge = container.querySelector('[data-cg-dirty]');
  const statusEl = container.querySelector('[data-cg-status]');
  const saveBar = container.querySelector('[data-cg-save-bar]');
  const tplNameInput = container.querySelector('[data-cg-tpl-name]');

  const MIN_SCALE = 0.25;
  const MAX_SCALE = 2.2;
  const clampScale = (v) => Math.max(MIN_SCALE, Math.min(MAX_SCALE, v));

  const applyTransform = () => {
    stage.style.transform = `translate(${panX}px, ${panY}px) scale(${scale})`;
    if (zoomLabel) zoomLabel.textContent = `${Math.round(scale * 100)}%`;
  };

  const zoomAt = (nextScale, clientX, clientY) => {
    const clamped = clampScale(nextScale);
    const rect = viewport.getBoundingClientRect();
    const vx = (clientX ?? (rect.left + rect.width / 2)) - rect.left;
    const vy = (clientY ?? (rect.top + rect.height / 2)) - rect.top;
    const sx = (vx - panX) / scale;
    const sy = (vy - panY) / scale;
    scale = clamped;
    panX = vx - sx * scale;
    panY = vy - sy * scale;
    applyTransform();
  };

  const renderInspector = () => {
    const node = working[selectedId];
    if (!node) {
      inspector.innerHTML = '<p class="t-dim">点击左侧任意节点查看或编辑参数。</p>';
      return;
    }
    const entries = Object.entries(node.inputs || {});
    const scalars = entries.filter(([, v]) => !isLink(v));
    const links = entries.filter(([, v]) => isLink(v));

    const scalarHtml = scalars.length ? scalars.map(([k, v]) => {
      const idAttr = `cg-in-${escapeHtml(selectedId)}-${escapeHtml(k)}`;
      const isLong = typeof v === 'string' && (v.length > 48 || k === 'text' || k.includes('prompt'));
      const type = typeof v === 'number' ? 'number' : (typeof v === 'boolean' ? 'checkbox' : 'text');
      if (type === 'checkbox') {
        return `
          <label class="cg-field cg-field-chk" for="${idAttr}">
            <span>${escapeHtml(k)}</span>
            <input id="${idAttr}" type="checkbox" data-cg-key="${escapeHtml(k)}" data-cg-type="boolean"${v ? ' checked' : ''}${canEdit ? '' : ' disabled'}>
          </label>`;
      }
      if (isLong) {
        return `
          <label class="cg-field" for="${idAttr}">
            <span>${escapeHtml(k)}</span>
            <textarea id="${idAttr}" class="ctl sm" rows="4" data-cg-key="${escapeHtml(k)}" data-cg-type="string"${canEdit ? '' : ' disabled'}>${escapeHtml(v)}</textarea>
          </label>`;
      }
      return `
        <label class="cg-field" for="${idAttr}">
          <span>${escapeHtml(k)}</span>
          <input id="${idAttr}" class="ctl sm" type="${type}" step="any" data-cg-key="${escapeHtml(k)}" data-cg-type="${typeof v === 'number' ? (Number.isInteger(v) ? 'int' : 'float') : 'string'}" value="${escapeHtml(String(v))}"${canEdit ? '' : ' disabled'}>
        </label>`;
    }).join('') : '<p class="t-dim">此节点没有可编辑的标量参数。</p>';

    const linksHtml = links.length ? `
      <div class="cg-links-box">
        <div class="cg-sub-h">输入连线</div>
        ${links.map(([k, v]) => {
          const srcNode = working[String(v[0])];
          return `<div class="cg-link-row"><span class="cg-dot" style="background:${linkColor(k)}"></span><b>${escapeHtml(k)}</b> ← #${escapeHtml(String(v[0]))} ${escapeHtml(srcNode?.class_type || '')}</div>`;
        }).join('')}
      </div>` : '';

    inspector.innerHTML = `
      <div class="cg-ins-head">
        <span class="cg-node-id">#${escapeHtml(selectedId)}</span>
        <strong>${escapeHtml(node.class_type || 'Node')}</strong>
      </div>
      <div class="cg-fields">${scalarHtml}</div>
      ${linksHtml}`;

    inspector.querySelectorAll('[data-cg-key]').forEach((el) => {
      el.addEventListener('change', () => {
        const key = el.dataset.cgKey;
        const kind = el.dataset.cgType;
        if (kind === 'boolean') working[selectedId].inputs[key] = el.checked;
        else if (kind === 'int') working[selectedId].inputs[key] = parseInt(el.value, 10) || 0;
        else if (kind === 'float') working[selectedId].inputs[key] = parseFloat(el.value) || 0;
        else working[selectedId].inputs[key] = el.value;
        dirty = true;
        if (dirtyBadge) dirtyBadge.hidden = false;
        renderGraph();
      });
    });
  };

  const renderGraph = () => {
    const layout = layoutWorkflow(working);
    stage.style.width = `${layout.width}px`;
    stage.style.height = `${layout.height}px`;

    const paths = layout.edges.map((e) => {
      const dx = Math.max(40, Math.abs(e.to.x - e.from.x) * 0.5);
      const d = `M ${e.from.x} ${e.from.y} C ${e.from.x + dx} ${e.from.y}, ${e.to.x - dx} ${e.to.y}, ${e.to.x} ${e.to.y}`;
      const active = e.fromId === selectedId || e.toId === selectedId;
      return `<path d="${d}" fill="none" stroke="${e.color}" stroke-width="${active ? 2.6 : 1.8}" stroke-opacity="${active ? 0.95 : 0.55}" />`;
    }).join('');

    const cards = [...layout.nodes.values()].map((n) => {
      const isSel = n.id === selectedId;
      const slots = n.linkEntries.map(([k]) => `
        <div class="cg-slot">
          <span class="cg-port" style="background:${linkColor(k)}"></span>
          <span>${escapeHtml(k)}</span>
        </div>`).join('');
      const previews = n.scalarEntries.slice(0, 3).map(([k, v]) => `
        <div class="cg-param-line"><span>${escapeHtml(k)}</span><b>${escapeHtml(previewScalar(v))}</b></div>`).join('');
      return `
        <button type="button" class="cg-node${isSel ? ' on' : ''}" data-cg-node="${escapeHtml(n.id)}"
                data-cg-cat="${n.category.key}"
                style="--cg-cat:${n.category.color};left:${n.x}px;top:${n.y}px;width:${n.w}px;min-height:${n.h}px">
          <div class="cg-node-head">
            <span class="cg-node-id">#${escapeHtml(n.id)}</span>
            <span class="cg-node-title">${escapeHtml(n.classType)}</span>
          </div>
          <div class="cg-node-body">
            <div class="cg-slots">${slots || '<div class="cg-slot"><span class="t-dim">无输入连线</span></div>'}</div>
            ${previews ? `<div class="cg-params">${previews}</div>` : ''}
          </div>
        </button>`;
    }).join('');

    stage.innerHTML = `
      <svg class="cg-svg" width="${layout.width}" height="${layout.height}" viewBox="0 0 ${layout.width} ${layout.height}">${paths}</svg>
      ${cards}`;

    stage.querySelectorAll('[data-cg-node]').forEach((btn) => {
      btn.addEventListener('click', () => {
        selectedId = btn.dataset.cgNode;
        renderGraph();
        renderInspector();
      });
    });
    applyTransform();
  };

  const fitToViewport = () => {
    const layout = layoutWorkflow(working);
    const vw = viewport.clientWidth || 640;
    const vh = viewport.clientHeight || 360;
    scale = Math.max(0.35, Math.min(1.15, Math.min((vw - 24) / layout.width, (vh - 24) / layout.height)));
    panX = Math.max(12, Math.round((vw - layout.width * scale) / 2));
    panY = Math.max(12, Math.round((vh - layout.height * scale) / 2));
    applyTransform();
  };

  container.querySelectorAll('[data-cg-zoom]').forEach((btn) => {
    btn.addEventListener('click', () => {
      zoomAt(scale + Number(btn.dataset.cgZoom));
    });
  });
  container.querySelector('[data-cg-fit]')?.addEventListener('click', fitToViewport);

  // 触控板双指捏合（ctrlKey wheel / Safari gesture）与双指滑动平移
  viewport.addEventListener('wheel', (e) => {
    e.preventDefault();
    if (e.ctrlKey || e.metaKey) {
      const factor = Math.exp(-e.deltaY * 0.01);
      zoomAt(scale * factor, e.clientX, e.clientY);
      return;
    }
    panX -= e.deltaX;
    panY -= e.deltaY;
    applyTransform();
  }, { passive: false });

  let gestureStartScale = scale;
  viewport.addEventListener('gesturestart', (e) => {
    e.preventDefault();
    gestureStartScale = scale;
  });
  viewport.addEventListener('gesturechange', (e) => {
    e.preventDefault();
    if (typeof e.scale === 'number' && e.scale > 0) {
      zoomAt(gestureStartScale * e.scale, e.clientX, e.clientY);
    }
  });
  viewport.addEventListener('gestureend', (e) => {
    e.preventDefault();
  });

  // 单指/鼠标拖拽平移 + 触屏双指捏合缩放
  const activePointers = new Map();
  let dragAnchor = null;
  let pinchAnchor = null;
  const getPinchState = () => {
    const pts = [...activePointers.values()];
    if (pts.length < 2) return null;
    const [a, b] = pts;
    return {
      dist: Math.hypot(b.x - a.x, b.y - a.y) || 1,
      midX: (a.x + b.x) / 2,
      midY: (a.y + b.y) / 2,
    };
  };

  viewport.addEventListener('pointerdown', (e) => {
    if (activePointers.size === 0 && e.target.closest('[data-cg-node]')) return;
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    viewport.setPointerCapture?.(e.pointerId);
    if (activePointers.size === 1) {
      pinchAnchor = null;
      dragAnchor = { x: e.clientX, y: e.clientY, panX, panY };
    } else if (activePointers.size === 2) {
      dragAnchor = null;
      pinchAnchor = getPinchState();
    }
  });
  viewport.addEventListener('pointermove', (e) => {
    if (!activePointers.has(e.pointerId)) return;
    activePointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (activePointers.size >= 2) {
      const next = getPinchState();
      if (next && pinchAnchor) {
        panX += next.midX - pinchAnchor.midX;
        panY += next.midY - pinchAnchor.midY;
        zoomAt(scale * (next.dist / pinchAnchor.dist), next.midX, next.midY);
        pinchAnchor = next;
      }
      return;
    }
    if (dragAnchor) {
      panX = dragAnchor.panX + (e.clientX - dragAnchor.x);
      panY = dragAnchor.panY + (e.clientY - dragAnchor.y);
      applyTransform();
    }
  });
  const endPointer = (e) => {
    activePointers.delete(e.pointerId);
    if (activePointers.size === 1) {
      const [rem] = activePointers.values();
      dragAnchor = { x: rem.x, y: rem.y, panX, panY };
      pinchAnchor = null;
    } else if (activePointers.size === 0) {
      dragAnchor = null;
      pinchAnchor = null;
    }
  };
  viewport.addEventListener('pointerup', endPointer);
  viewport.addEventListener('pointercancel', endPointer);

  container.querySelector('[data-cg-save-tpl]')?.addEventListener('click', () => {
    if (!saveBar) return;
    saveBar.hidden = false;
    if (tplNameInput && !tplNameInput.value) tplNameInput.value = `ComfyUI 工作流 (${new Date().toLocaleTimeString('zh-CN', { hour12: false })})`;
    tplNameInput?.focus();
  });
  container.querySelector('[data-cg-tpl-cancel]')?.addEventListener('click', () => {
    if (saveBar) saveBar.hidden = true;
  });
  container.querySelector('[data-cg-tpl-confirm]')?.addEventListener('click', async () => {
    const name = tplNameInput?.value.trim() || '';
    if (!name) { tplNameInput?.focus(); return; }
    const btn = container.querySelector('[data-cg-tpl-confirm]');
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    try {
      await onSaveTemplate(name, working);
      if (saveBar) saveBar.hidden = true;
      if (statusEl) statusEl.textContent = `已保存工作流模板「${name}」，可在生图参数模板中选择使用。`;
    } catch (err) {
      if (statusEl) statusEl.textContent = `保存模板失败：${err.message || err}`;
    } finally {
      btn.removeAttribute('aria-busy');
      btn.disabled = false;
    }
  });

  container.querySelector('[data-cg-rerun]')?.addEventListener('click', async () => {
    const btn = container.querySelector('[data-cg-rerun]');
    btn.disabled = true;
    btn.setAttribute('aria-busy', 'true');
    if (statusEl) statusEl.textContent = '正在用当前工作流提交重跑任务…';
    try {
      await onRerun(working);
    } catch (err) {
      if (statusEl) statusEl.textContent = `重跑提交失败：${err.message || err}`;
      btn.disabled = false;
    } finally {
      btn.removeAttribute('aria-busy');
    }
  });

  renderGraph();
  renderInspector();
  requestAnimationFrame(fitToViewport);
}

/**
 * 在全局弹窗中打开指定作业的 ComfyUI 工作流节点图，支持微调保存模板与回传重跑。
 */
export async function openComfyGraphModal(job, { onRerunCreated } = {}) {
  const host = document.createElement('div');
  host.className = 'modal cg-modal-mask';
  host.innerHTML = `
    <div class="modal-box cg-modal-box" role="dialog" aria-modal="true" aria-label="ComfyUI 工作流节点图">
      <div class="cg-modal-head">
        <div>
          <h2 style="margin:0;font-size:var(--ui-size-strong)">作业 #${job.id} · ComfyUI 工作流节点图</h2>
          <p class="t-dim" style="margin:2px 0 0;font-size:var(--ui-size-aux)">点击任意节点可微调参数，支持保存为模板或直接回传 ComfyUI 重跑</p>
        </div>
        <button type="button" class="btn sm" data-cg-close>关闭</button>
      </div>
      <div class="cg-modal-body" data-cg-modal-body>
        <p class="t-dim">正在读取工作流节点快照…</p>
      </div>
    </div>`;
  document.body.appendChild(host);
  const onKey = (e) => {
    if (e.key === 'Escape') closeModal();
  };
  const closeModal = () => {
    window.removeEventListener('keydown', onKey);
    host.remove();
  };
  host.addEventListener('click', (e) => {
    if (e.target === host || e.target.closest('[data-cg-close]')) closeModal();
  });
  window.addEventListener('keydown', onKey);

  const modalBody = host.querySelector('[data-cg-modal-body]');
  try {
    const res = await api.jobComfyWorkflow(job.id);
    if (!host.isConnected) return;
    const canAct = store.can('job:submit');
    mountComfyGraphEditor(modalBody, {
      workflow: res.workflow || {},
      endpoint: res.endpoint || '',
      hasLiveFile: Boolean(res.has_live_file),
      canEdit: canAct,
      onSaveTemplate: async (name, editedWorkflow) => {
        await api.createGenerationProfile({
          project_id: job.project_id || store.currentId || null,
          name,
          capability: job.capability || 'image',
          provider_code: 'comfyui',
          model_code: job.model_code || 'comfyui-workflow',
          execution_mode: 'local',
          params: { workflow_json: JSON.stringify(editedWorkflow) },
          is_default: false,
        });
      },
      onRerun: async (editedWorkflow) => {
        const baseParams = { ...(job.params || {}) };
        delete baseParams.workflow_json;
        const created = await api.submitJob({
          project_id: job.project_id || store.currentId,
          capability: job.capability || 'image',
          execution_mode: 'local',
          provider_code: 'comfyui',
          model_code: job.model_code || 'comfyui-workflow',
          ...(job.shot_id ? { shot_id: job.shot_id } : {}),
          ...(job.episode_id ? { episode_id: job.episode_id } : {}),
          prompt: job.prompt_snapshot || '(ComfyUI custom workflow)',
          params: { ...baseParams, workflow_json: JSON.stringify(editedWorkflow) },
          ...(job.engine_instance_id ? { engine_instance_id: job.engine_instance_id } : {}),
        });
        closeModal();
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `已用修改后的工作流提交新作业 #${created.id}`, kind: 'ok' },
        }));
        if (onRerunCreated) await onRerunCreated(created);
      },
    });
  } catch (err) {
    if (host.isConnected) {
      modalBody.innerHTML = errorBox('ComfyUI 工作流', err);
      modalBody.querySelector('[data-retry]').addEventListener('click', () => {
        closeModal();
        void openComfyGraphModal(job, { onRerunCreated });
      });
    }
  }
}
