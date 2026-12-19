/** 命名搭配保留所选图的版本。生成仍经分镜原有交接入口，只有历史回执代表执行过。 */
import { api } from '../api.js';
import { escapeHtml as esc } from '../util.js';
import { referenceDialog } from './asset-reference-actions.js';

const description = ref => `${ref.label} / ${ref.purpose || '未标用途'}`;
const thumbnail = ref => `<img src="/files/${esc(encodeURI(ref.path))}?thumb=true&amp;v=${esc(ref.sha256)}"
  alt="${esc(description(ref))}" loading="lazy">`;
const sameImage = (ref, other) => ['asset_id', 'variant_id', 'path', 'sha256', 'label', 'purpose']
  .every(key => ref[key] === other[key]);

function referenceRow(ref, data) {
  const current = data?.images.some(img => img.sha256 && sameImage(ref, img));
  const receipt = data?.receipts?.find(row => row.path === ref.path);
  const fact = !current ? '来源已失效或版本变化，请重选'
    : data.receipts === null ? '无权查看作业回执'
    : receipt ? `本集同路径回执 · #${receipt.job_id} 第 ${receipt.seq} 镜${receipt.field === 'first_frame_image' ? '首帧' : '尾帧'}`
    : '本集暂无该图的传图回执';
  return `${current ? thumbnail(ref) : ''}<span>${esc(description(ref))}
    <small title="SHA-256 · ${esc(ref.sha256)}">版本 ${esc(ref.sha256.slice(0, 10))} · ${esc(fact)}</small></span>`;
}

function body({ presets, models }) {
  return `<div id="sr-edit">
    <div class="sr-pair">
      <label>本集搭配<select id="sr-presets" class="ctl"><option value="">新建场景参考</option>
        ${presets.map((p, i) => `<option value="${i}">${esc(p.name)}</option>`).join('')}</select></label>
      <label>搭配名称<input class="ctl" id="sr-name" maxlength="60" placeholder="如 海风回眸"></label>
    </div>
    <div class="sr-pair">
      <label>查找资产<input type="search" id="sr-search" class="ctl" placeholder="@角色名、场景或别名"></label>
      <div><div class="sr-source"><label for="sr-assets">选择来源</label>
        <button type="button" id="sr-refresh" class="btn xs">刷新图片</button></div>
        <select id="sr-assets" class="ctl"></select></div>
    </div>
    <div id="sr-gallery" aria-live="polite"></div>
    <div id="sr-slots" class="sr-pair"></div>
    <label>核对视频模型的接图能力<select class="ctl" id="sr-model">
      ${models.map(m => `<option value="${esc(m.key)}">${esc(m.label)} · ${m.limit ? `最多 ${m.limit} 张` : '仅文字'}</option>`).join('')}
    </select></label>
    <p class="hint">仅按参数表核对。保存不会传图，实际模型与提交参数在生成中心确认。</p>
    <strong>应用到哪些镜头</strong>
    <div id="sr-shots"></div>
    <div class="sr-tools"><span id="sr-state" role="status"></span>
      <button class="btn primary" type="button" id="sr-review" disabled>核对改动</button></div>
  </div>
  <div id="sr-confirm" hidden>
    <div id="sr-summary"></div>
    <div class="sr-tools">
      <button type="button" class="btn" id="sr-back">返回修改</button>
      <button type="button" class="btn primary" id="sr-apply">确认锁定并应用</button>
    </div>
  </div><p id="sr-error" role="alert"></p>`;
}

function edit(dialog, cache, selected, { presets, models }, signal, refresh) {
  const { episodeId, shots, assets } = cache;
  const q = id => dialog.querySelector('#sr-' + id);
  const sources = new Map();
  const targets = new Set(selected);
  let preset = null, first = null, last = null, request, busy = false;
  signal.addEventListener('abort', () => request?.abort(), { once: true });
  const chosen = () => shots.filter(shot => targets.has(shot.id));
  function renderShots() {
    const related = new Set(preset?.related_shot_ids);
    q('shots').innerHTML = shots.map(shot => `<label>
      <input type="checkbox" value="${shot.id}" ${targets.has(shot.id) ? 'checked' : ''}>
      <span>第 ${shot.seq} 镜 · ${esc(shot.summary)}</span>
      ${related.has(shot.id) ? '<strong>引用原图</strong>' : ''}
      <small>${shot.first_frame_image ? '有首帧' : '无首帧'} · ${shot.last_frame_image ? '有尾帧' : '无尾帧'}</small>
    </label>`).join('');
  }
  function state() {
    const rows = chosen();
    const limit = models.find(m => m.key === q('model').value)?.limit;
    const count = Number(!!first) + Number(!!last || rows.some(s => s.last_frame_image));
    const invalid = [first, last].some(ref => ref && !sources.get(ref.asset_id)?.images
      .some(img => img.sha256 && sameImage(ref, img)));
    const problem = limit == null ? '请选择可核对的模型'
      : !limit ? '仅文字模型无法接收参考图，请换模型'
      : count > limit ? '超过模型上限，请检查所选镜头已有的尾帧'
      : invalid ? '来源已失效或版本变化，请重新选图'
      : !first ? '请选择首帧' : !q('name').value.trim() ? '请填写搭配名称'
      : !rows.length ? '请勾选镜头' : rows.length > 100 ? '每次最多应用到 100 镜' : '';
    q('state').textContent = problem || `已选 ${rows.length} 镜 · 每镜最多 ${count} / ${limit} 张 · 未传图`;
    q('review').disabled = !!problem || busy;
  }
  function slots() {
    q('slots').innerHTML = [first, last].map((ref, i) => `<div>
      <b>${i ? '尾帧' : '首帧'}</b>
      ${ref ? referenceRow(ref, sources.get(ref.asset_id)) : `<span>${i ? '保留各镜已有尾帧' : '从上方选择'}</span>`}
      ${i && ref ? '<button class="btn xs" type="button" id="sr-clear">取消选用</button>' : ''}
    </div>`).join('');
    q('clear')?.addEventListener('click', () => { last = null; slots(); });
    state();
  }
  async function loadAsset() {
    const id = Number(q('assets').value);
    request?.abort();
    request = new AbortController();
    const active = request.signal;
    q('error').textContent = '';
    q('gallery').textContent = '正在读取来源版本…';
    busy = true;
    state();
    try {
      const ids = new Set([id, first?.asset_id, last?.asset_id].filter(Boolean));
      const loaded = await Promise.all([...ids].map(async key => {
        // 旧搭配的资产被删除时仍能从其他资产重选。
        const data = sources.get(key) || await api.episodeSceneRefs(episodeId, key, { signal: active }).catch(err => {
          if (err.status === 404) return { images: [], receipts: null };
          throw err;
        });
        return [key, data];
      }));
      if (active.aborted) return;
      loaded.forEach(([key, data]) => sources.set(key, data));
      const images = sources.get(id)?.images || [];
      q('gallery').innerHTML = images.map((img, i) => `<article>
        ${img.sha256 ? thumbnail(img) : ''}<span>${esc(description(img))}
          <small>${img.sha256 ? `版本 ${esc(img.sha256.slice(0, 10))}` : '图片失效或母图已变'}</small></span>
        ${img.sha256 ? `<div><button type="button" class="btn xs" data-first="${i}">用作首帧</button>
          <button type="button" class="btn xs" data-last="${i}">用作尾帧</button></div>` : ''}
      </article>`).join('') || (id ? '这条资产还没有可用的参考图' : '没有符合条件的资产');
    } catch (err) {
      if (active.aborted) return;
      q('gallery').textContent = '读取失败，请重新选择来源';
      q('error').textContent = err.message;
    } finally {
      if (!active.aborted) { busy = false; slots(); }
    }
  }
  function filterAssets(initial) {
    const term = q('search').value.trim().replace(/^[@＠]/, '').toLowerCase();
    const list = assets.filter(a => [a.name, ...(a.aliases || [])].some(v => v.toLowerCase().includes(term)));
    q('assets').innerHTML = list.map(a => `<option value="${a.id}" ${a.id === initial ? 'selected' : ''}>
      ${esc(a.name)} · ${esc(a.kind_label)} · ${a.project_id == null ? '全局' : '项目'} #${a.id}</option>`).join('');
    void loadAsset();
  }
  q('presets').onchange = () => {
    preset = presets[q('presets').value] || null;
    first = preset?.first || null;
    last = preset?.last || null;
    q('name').value = preset?.name || '';
    q('name').readOnly = !!preset;
    q('model').value = preset?.model_key || models[0]?.key || '';
    q('search').value = '';
    renderShots();
    filterAssets(first?.asset_id);
  };
  q('search').oninput = () => filterAssets();
  q('refresh').onclick = () => { sources.clear(); void loadAsset(); };
  q('assets').onchange = () => void loadAsset();
  q('name').oninput = q('model').onchange = state;
  q('gallery').onclick = event => {
    const btn = event.target.closest('button');
    if (!btn) return;
    const images = sources.get(Number(q('assets').value)).images;
    if (btn.dataset.first != null) first = images[btn.dataset.first];
    else last = images[btn.dataset.last];
    slots();
  };
  q('shots').onchange = ({ target }) => {
    if (target.checked) targets.add(Number(target.value));
    else targets.delete(Number(target.value));
    state();
  };
  q('review').onclick = () => {
    const rows = chosen();
    q('summary').innerHTML = `<h3>${preset ? '更新' : '锁定'}「${esc(q('name').value.trim())}」</h3>
      <p>首帧 · ${esc(description(first))}（${esc(first.sha256.slice(0, 10))}）</p>
      <p>尾帧 · ${last ? esc(description(last)) + '（' + esc(last.sha256.slice(0, 10)) + '）' : '保留各镜原值'}</p>
      <p>仅写入以下 ${rows.length} 镜，追加相关资产与形态。未选镜头、历史作业保持原样，本次未传图。</p>
      <ul>${rows.map(s => `<li>第 ${s.seq} 镜 · ${esc(s.summary)} · ${s.first_frame_image ? '替换' : '新增'}首帧${last ? (s.last_frame_image ? '、替换尾帧' : '、新增尾帧') : ''}</li>`).join('')}</ul>`;
    q('edit').hidden = true;
    q('confirm').hidden = false;
    q('back').focus();
  };
  q('back').onclick = () => {
    q('error').textContent = '';
    q('confirm').hidden = true;
    q('edit').hidden = false;
    q('review').focus();
  };
  q('apply').onclick = async () => {
    q('apply').disabled = q('back').disabled = true;
    dialog.querySelector('[value="cancel"]').disabled = true;
    try {
      const result = await api.applySceneRefs(episodeId, {
        name: q('name').value.trim(), expected_version: preset?.version, model_key: q('model').value,
        first, last, targets: chosen().map(s => ({ shot_id: s.id, expected_revision: s.revision })),
      });
      if (signal.aborted) return;
      dialog.close();
      refresh();
      window.dispatchEvent(new CustomEvent('app:toast', { detail: { text: `已锁定 ${result.applied} 镜的参考图，尚未传图` } }));
    } catch (err) {
      if (!signal.aborted) {
        q('error').textContent = err.message;
        q('apply').disabled = q('back').disabled = false;
        dialog.querySelector('[value="cancel"]').disabled = false;
      }
    }
  };
  dialog.addEventListener('cancel', event => {
    if (q('apply').disabled) event.preventDefault();
  });
  dialog.addEventListener('keydown', event => {
    if (event.key === 'Enter' && !event.isComposing && event.target.matches('input')) event.preventDefault();
  });
  dialog.addEventListener('click', event => {
    if (event.target === dialog && q('apply').disabled) event.stopImmediatePropagation();
  }, { capture: true });
  renderShots();
  filterAssets(cache.shots.find(s => selected.has(s.id))?.asset_ids[0]);
}

export function bindSceneReferences(root, cache, selected, refresh) {
  const opener = root.querySelector('#shot-scene-refs');
  if (!opener) return;
  let dialog, controller;
  opener.onclick = async () => {
    const session = new AbortController();
    controller = session;
    const { signal } = session;
    dialog = referenceDialog('场景参考', '<div id="sr-content">正在读取本集搭配…</div>');
    dialog.classList.add('scene-refs');
    dialog.dataset.fluidPicks = '';
    dialog.addEventListener('close', () => session.abort(), { once: true });
    const area = dialog.querySelector('#sr-content');
    try {
      const data = await api.episodeSceneRefs(cache.episodeId, null, { signal });
      if (signal.aborted) return;
      area.innerHTML = body(data);
      edit(dialog, cache, selected, data, signal, refresh);
      dialog.querySelector('#sr-search').focus();
    } catch (err) {
      if (!signal.aborted) area.textContent = err.message;
    }
  };
  return () => { controller?.abort(); dialog?.close(); };
}
