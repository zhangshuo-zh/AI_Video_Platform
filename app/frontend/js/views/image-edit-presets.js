/** 快捷模板只预填现有的 ComfyUI API 图。这里的控件不属于作业参数。 */
import { outpaintWorkflow, localEditWorkflow } from '../image-workflows.js';
import { confirmDanger } from '../util.js';

export function imageEditMarkup() {
  return `<details data-image-edit>
    <summary>单图编辑 · 延展四边 / 局部重绘</summary>
    <p class="hint">在下方 image 填写一张参考图，选择 SD 1.x 单文件底模。加载只改节点图、画幅和重绘强度。</p>
    <div class="edit-controls">
      <label>模板<select data-edit-mode class="ctl">
        <option value="outpaint">延展四边</option><option value="local">局部重绘</option>
      </select></label>
      <label data-edit-out>底图长边<input class="ctl" type="number" data-edit-long value="768" min="128" max="4080" step="8"></label>
      <label data-edit-out>单侧扩边<input class="ctl" type="number" data-edit-pad value="128" min="8" step="8"></label>
      <label data-edit-in hidden>左上 X<input class="ctl" type="number" data-edit-x min="0"></label>
      <label data-edit-in hidden>左上 Y<input class="ctl" type="number" data-edit-y min="0"></label>
      <label data-edit-in hidden>边长<input class="ctl" type="number" data-edit-size min="32"></label>
    </div>
    <div data-edit-in hidden>
      <p class="hint">点图移动选区，或输入原图像素坐标。请在提示词里描述框内希望出现的内容。</p>
      <button type="button" data-edit-preview hidden aria-label="点击定位选区，键盘确认移到中心">
        <img alt="局部重绘底图"><span data-edit-box hidden></span>
      </button>
    </div>
    <p class="hint" data-edit-hint role="status"></p>
    <div class="actions"><button type="button" class="btn xs" data-edit-apply>加载模板</button>
      <button type="button" class="btn xs" data-edit-restore>恢复内置</button></div>
  </details>`;
}

// 选择框里还包括独立 UNet 与自动推荐项，不能交给 CheckpointLoaderSimple。
function checkModel(checkpoint, catalog) {
  if (!catalog) throw new Error('正在读取当前实例的 checkpoint 清单。');
  if (!catalog.ok) throw new Error('当前实例的 checkpoint 清单不可用，请检查连接后重试。');
  const name = checkpoint.split(/[\\/]/).pop();
  const sd1 = /(?:^v1[_.-]|(?:^|[_. -])(?:sd|stable[_. -]?diffusion)[_. -]?v?1[_. -]?)[0-5](?:[_. -]|$)/i;
  if (!sd1.test(name) || !/\.(safetensors|ckpt)$/i.test(name) || /inpaint|flux|qwen|sdxl|kontext|unet/i.test(name)) {
    throw new Error('请明确选择 SD 1.x 单文件 checkpoint，不支持自动匹配和独立 UNet。');
  }
  if (!catalog.checkpoints.includes(checkpoint)) {
    throw new Error('当前实例的 checkpoint 清单不含这个单文件底模。');
  }
}

function readMarker(raw) {
  if (!raw) return null;
  try {
    const node = Object.values(JSON.parse(raw)).find(n => n?.class_type === 'SaveImage');
    const info = node?._meta?.platform_image_edit;
    if (info?.version === 1 && ['local', 'outpaint'].includes(info.mode)) return info;
  } catch { /* 手写 JSON 交给原有预检 */ }
  return null;
}

export function bindImageEditPresets(modal) {
  const panel = modal.querySelector('[data-image-edit]');
  if (!panel) return null;
  const grid = panel.closest('.param-grid');
  const param = name => grid.querySelector(`[data-param="${name}"]`);
  const value = name => param(name)?.value.trim() || '';
  const get = name => panel.querySelector(`[data-edit-${name}]`);
  const num = name => get(name).valueAsNumber;
  const wf = param('workflow_json');
  const hint = get('hint');
  const errorHost = modal.querySelector('#jm-error');
  const preview = get('preview');
  const box = get('box');
  const fields = ['width', 'height', 'denoise'];
  let catalog, source, active, previous, pending = false;
  let lastError, lastJson = wf.value;
  const saved = readMarker(lastJson);
  if (saved) {
    panel.open = true;
    get('mode').value = saved.mode;
    for (const key of ['pad', 'long', 'x', 'y', 'size']) {
      if (Number.isInteger(saved[key])) get(key).value = saved[key];
    }
    // 草稿和跨项目复制的图可能来自另一张底图，须核对预览后重新加载。
    active = { json: wf.value, info: saved };
  }

  function move(cx, cy) {
    const size = num('size');
    if (!source || !Number.isInteger(size)) return;
    for (const [key, center, edge] of [['x', cx, source.width], ['y', cy, source.height]]) {
      get(key).value = Math.max(0, Math.min(edge - size, Math.round(center - size / 2)));
    }
  }

  function reference() {
    // 只复用已通过路径白名单且已加载的原生预览。过期 load / error 事件只触发重读当前元素。
    const image = modal.querySelector('#jm-reference-preview img[data-reference="image"]');
    const src = image?.getAttribute('src');
    if (!image || src !== '/files/' + value('image').replace(/^\/files\//, '')) {
      throw new Error('请先填写可预览的项目参考图路径。');
    }
    if (!image.complete) throw new Error('正在读取参考图尺寸。');
    if (!image.naturalWidth || !image.naturalHeight) throw new Error('参考图读取失败，请核对路径与访问权限。');
    if (source?.src !== src || source.width !== image.naturalWidth || source.height !== image.naturalHeight) {
      const initial = !source && saved?.mode === 'local';
      source = { src, width: image.naturalWidth, height: image.naturalHeight };
      if (!initial) {
        get('size').value = Math.max(32, Math.round(Math.min(source.width, source.height) / 4));
        move(source.width / 2, source.height / 2);
      }
    }
    return source;
  }

  function prepare({ width, height }) {
    const mode = get('mode').value;
    const local = mode === 'local';
    const info = { version: 1, mode };
    let graph, w = width, h = height;
    if (local) {
      const x = num('x'), y = num('y'), size = num('size');
      Object.assign(info, { x, y, size });
      graph = localEditWorkflow({ width, height, x, y, size });
    } else {
      const long = num('long'), pad = num('pad');
      if (!Number.isInteger(long) || long < 128 || long % 8) throw new Error('底图长边至少 128 像素，且须为 8 的倍数。');
      const aligned = n => Math.round(n * long / Math.max(width, height) / 8) * 8;
      Object.assign(info, { long, pad });
      graph = outpaintWorkflow({ width: aligned(width), height: aligned(height), pad });
      w = aligned(width) + 2 * pad;
      h = aligned(height) + 2 * pad;
    }
    const save = Object.values(graph).find(n => n.class_type === 'SaveImage');
    save._meta = { platform_image_edit: info };
    return { json: JSON.stringify(graph), key: JSON.stringify([source, info]), w, h, info,
      strength: local ? '0.80' : '0.30',
      description: `原图 ${width}×${height} · 成图 ${w}×${h}` };
  }

  function evaluate() {
    // 重新粘贴、撤销或格式化模板 JSON 不能绕过底图核对。
    if (lastJson !== wf.value) {
      lastJson = wf.value;
      if (active?.json !== lastJson) {
        const info = readMarker(lastJson);
        active = info ? { json: lastJson, info } : null;
        if (!active) previous = null;
      }
    }
    for (const key of ['width', 'height']) param(key).readOnly = !!active;
    if (!panel.open && !active) return {};
    const local = get('mode').value === 'local';
    panel.querySelectorAll('[data-edit-out]').forEach(el => { el.hidden = local; });
    panel.querySelectorAll('[data-edit-in]').forEach(el => { el.hidden = !local; });
    get('restore').disabled = pending || (!wf.value && !previous);
    let image, next;
    try {
      if (value('image2') || value('image3')) throw new Error('模板只支持一张参考图，请先移除额外引用。');
      if (value('lora')) throw new Error('模板不加载 LoRA，请先选择不使用 LoRA。');
      image = reference();
      if (local && preview.firstElementChild.getAttribute('src') !== image.src) {
        preview.firstElementChild.src = image.src;
      }
      next = prepare(image);
      if (local) {
        const { x, y, size } = next.info;
        Object.assign(box.style, { left: x / image.width * 100 + '%', top: y / image.height * 100 + '%',
          width: size / image.width * 100 + '%', height: size / image.height * 100 + '%' });
      }
      checkModel(value('checkpoint'), catalog);
      const changed = active && (active.key !== next.key || next.w !== Number(value('width'))
        || next.h !== Number(value('height')));
      get('apply').disabled = pending;
      const status = !active ? '加载后可调整重绘强度。' : changed ? '请重新加载模板或恢复内置。' : '已加载，画幅由节点图固定。';
      hint.textContent = `${next.description} · ${status}`;
      return { next, error: changed ? status : '' };
    } catch (err) {
      get('apply').disabled = true;
      hint.textContent = err.message;
      return { error: err.message };
    } finally {
      preview.hidden = !local || !image;
      box.hidden = !local || !next;
    }
  }

  function sync() {
    const result = evaluate();
    if (lastError && !pending && (!active || !result.error)) {
      if (errorHost.textContent === lastError) errorHost.textContent = '';
      lastError = '';
    }
    return result;
  }

  async function write(restore) {
    if (pending) return;
    const { next } = sync();
    if (!restore && !next) return;
    const raw = wf.value;
    if (raw.trim() && !active?.key) {
      pending = true;
      sync();
      const accepted = await confirmDanger({ title: '替换现有节点图？',
        body: restore ? '将清空当前 API JSON，恢复内置工作流。' : '将替换当前 API JSON，并同步画幅与重绘强度。',
        okText: restore ? '恢复内置' : '替换并加载', danger: false, scope: panel });
      pending = false;
      if (!panel.isConnected || modal.hidden) return;
      const current = sync().next;
      if (!accepted || wf.value !== raw || (!restore && current?.key !== next.key)) return;
    }
    if (restore) {
      if (previous) fields.forEach((key, i) => { param(key).value = previous[i]; });
      active = previous = null;
      wf.value = '';
    } else {
      previous ??= fields.map(key => param(key).value);
      param('width').value = next.w;
      param('height').value = next.h;
      if (active?.info?.mode !== next.info.mode) param('denoise').value = next.strength;
      wf.value = next.json;
      active = next;
    }
    wf.dispatchEvent(new Event('input', { bubbles: true }));
    wf.dispatchEvent(new Event('change', { bubbles: true }));
    sync();
  }

  preview.addEventListener('click', event => {
    const image = preview.firstElementChild;
    if (!image.complete || !image.naturalWidth || source?.src !== image.getAttribute('src')) return;
    const r = image.getBoundingClientRect();
    if (!r.width || !r.height) return;
    const fx = event.detail ? (event.clientX - r.left) / r.width : 0.5;
    const fy = event.detail ? (event.clientY - r.top) / r.height : 0.5;
    move(fx * source.width, fy * source.height);
    sync();
  });
  panel.addEventListener('toggle', sync);
  grid.addEventListener('change', sync);
  get('apply').addEventListener('click', () => write(false));
  get('restore').addEventListener('click', () => write(true));
  return {
    sync,
    setCatalog(data) { catalog = data; sync(); },
    blocksSubmit() {
      const { error } = sync();
      if (!pending && !(active && error)) return false;
      panel.open = true;
      lastError = error || '请先完成工作流确认。';
      errorHost.textContent = lastError;
      return true;
    },
  };
}
