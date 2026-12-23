import { api } from '../api.js';
import { store } from '../store.js';
import { HEALTH_LABEL } from '../validation.js';
import { escapeHtml as esc } from '../util.js';
import { reusableParams } from '../episode-work.js';
import { catalogQuote, estimateMicros, modelSpec, paramError, quoteMoney } from '../model-submission.js';
import { referenceLibrary } from '../ui/reference-library.js';
import { frameUrl } from '../ui/media-url.js';

function routePrice(option, values, current) {
  if (option.backend === 'local') return '本地 · 不计费';
  const spec = modelSpec(option);
  const defaults = Object.fromEntries((spec?.params || []).map(p => [p.name, p.default]));
  const e = catalogQuote(spec, option === current ? values : defaults)?.estimate;
  return e ? `${option === current ? '当前规格' : '默认规格'} · ${quoteMoney(estimateMicros(e), e.currency)}` : '云端 · 待报价';
}

export function bindGenerationTools(modal, signal, hooks) {
  const q = s => modal.querySelector(s);
  const host = q('.gp-tools');
  const canRead = store.can('asset:read');
  host.innerHTML = `<nav class="wr-tabs" aria-label="生成辅助工具">
      <button type="button" data-gp-tool="models">模型比选</button>
      ${canRead ? '<button type="button" data-gp-tool="refs">参考图库</button>' : ''}
      <button type="button" data-gp-tool="presets">参数预设</button></nav>
    <section data-tool="models"><input class="ctl" type="search" id="gp-search" placeholder="搜索引擎或模型" aria-label="搜索引擎或模型">
      <div class="gp-models"></div></section>
    <section data-tool="refs" hidden><select id="gp-target" class="ctl" aria-label="参考图用途"></select>
      <div class="hint" role="status" id="gp-ref-note"></div><div id="gp-gallery"></div></section>
    <section data-tool="presets" hidden><div id="gp-saved"></div>
      <p class="hint">仅保存当前模型和普通参数。提示词、参考文件、工作流和计费确认均不带入。</p>
      <input id="gp-name" class="ctl" maxlength="60" aria-label="项目预设名" placeholder="预设名称">
      <button type="button" class="btn sm" id="gp-save">保存为项目预设</button>
      <div class="hint" role="status" id="gp-note"></div></section>`;
  const fields = () => [...modal.querySelectorAll('#jm-params [data-type="image"][data-param]')];
  const gallery = canRead && referenceLibrary(q('#gp-gallery'), { signal, context:'本镜相关', choose(img,a) {
    const field = fields().find(f => f.dataset.param === q('#gp-target').value);
    const note = q('#gp-ref-note');
    if (!field || field.disabled || !frameUrl(img?.path)) {
      note.textContent = '请选择有图像输入的模型，或在图库中查看大图。';
      return;
    }
    field.value = img.path;
    for (const type of ['input','change']) field.dispatchEvent(new Event(type,{ bubbles:true }));
    note.textContent = `已填入 ${a.name} · ${img.label}。编排多镜时整组共用。`;
  }});
  let choices = [], activeSignal, assets, shot, frozen, loading;
  function show(key) {
    host.querySelectorAll('[data-gp-tool]').forEach(el => {
      if (el.dataset.gpTool === key) el.setAttribute('aria-current','page');
      else el.removeAttribute('aria-current');
    });
    host.querySelectorAll('[data-tool]').forEach(el => { el.hidden = el.dataset.tool !== key; });
    if (key === 'refs' && canRead) {
      if (!assets && !loading) void loadAssets();
      else gallery.reveal();
    }
  }
  function related(row) {
    shot = row;
    q('#gp-ref-note').textContent = '选择用途后点「选用此图」，多镜共用。';
    if (assets) gallery.update(assets, row?.asset_ids, row?.variant_ids, true);
  }
  async function loadAssets() {
    const request = activeSignal;
    const pid = Number(q('#jm-project').value);
    if (!pid || !request || request.aborted) return;
    loading = true;
    const galleryHost = q('#gp-gallery');
    galleryHost.hidden = true;
    q('#gp-ref-note').textContent = '正在加载参考图库…';
    try {
      const rows = await api.assets(pid, undefined, 'all', { signal:request, includeForms:true });
      if (request.aborted) return;
      assets = rows;
      galleryHost.hidden = false;
      related(shot);
    } catch {
      if (!request.aborted) q('#gp-ref-note').textContent = '图库读取失败，点「参考图库」重试。';
    } finally { if (!request.aborted) loading = false; }
  }
  function models() {
    const current = hooks.selectedOption();
    const search = q('#gp-search').value.trim().toLowerCase();
    const values = hooks.readParams();
    choices = hooks.optionsFor(q('#jm-capability').value).filter(o =>
      [o.provider,o.model,modelSpec(o)?.name].join(' ').toLowerCase().includes(search));
    const html = choices.map((o,i) => {
      const images = (modelSpec(o)?.params || []).filter(p => p.type === 'image');
      return `<button type="button" data-gp-model="${i}" aria-pressed="${current === o}">
        <span>${esc(o.provider)} · ${esc(HEALTH_LABEL[o.health_state] || o.health_state || '待检')}</span>
        <b>${esc(o.model)}</b><small>${esc(routePrice(o, values, current))}${images.length ? ' · 支持参考图' : ''}</small></button>`;
    }).join('') || '<p class="hint">没有匹配的模型。</p>';
    const list = q('.gp-models');
    if (list.innerHTML !== html) list.innerHTML = html;
  }
  function sync() {
    if (!activeSignal || activeSignal.aborted) return;
    models();
    const target = q('#gp-target');
    const last = target.value;
    const options = frozen ? [] : fields();
    target.innerHTML = options.map(f => {
      const key = f.dataset.param;
      const name = key === 'image' ? '参考图 / 首帧' : key === 'last_frame_image' ? '尾帧' : key;
      return `<option value="${esc(key)}">${esc(name)}</option>`;
    }).join('') || '<option value="">仅浏览 · 无可替换的图像输入</option>';
    if (options.some(f => f.dataset.param === last)) target.value = last;
    target.disabled = !options.length;
    q('#gp-gallery').classList.toggle('gp-browse', !options.length);
    const sel = q('#jm-template');
    q('#gp-saved').innerHTML = [...sel.options].filter(o => o.value).map(o =>
      `<button type="button" class="btn sm" data-gp-profile="${esc(o.value)}" ${sel.disabled ? 'disabled' : ''}>${esc(o.textContent)}</button>`
    ).join('') || '<span class="hint">当前能力还没有预设。</span>';
  }
  q('#gp-search').oninput = models;
  host.onclick = e => {
    const btn = e.target.closest('button');
    if (!btn) return;
    const d = btn.dataset;
    if (d.gpTool) show(d.gpTool);
    if (d.gpModel) {
      const o = choices[Number(d.gpModel)];
      if (!o || o === hooks.selectedOption() && q('#jm-mode').value !== 'default') return;
      q('#jm-mode').value = o.backend;
      hooks.refreshRouteSelect(o.provider);
      const route = q('#jm-route');
      route.value = String(hooks.optionsFor(o.capability, o.backend).indexOf(o));
      route.dispatchEvent(new Event('change', { bubbles:true }));
    }
    if (d.gpProfile) {
      const sel = q('#jm-template');
      sel.value = d.gpProfile;
      sel.dispatchEvent(new Event('change', { bubbles:true }));
    }
  };
  q('#gp-save').onclick = async e => {
    const request = activeSignal;
    const name = q('#gp-name').value.trim();
    const option = hooks.selectedOption();
    const project_id = Number(q('#jm-project').value);
    const note = q('#gp-note');
    if (!project_id || !name || !option) { note.textContent = '请选择项目和模型，填写预设名。'; return; }
    const params = reusableParams(hooks.readParams());
    const problem = paramError({ params:modelSpec(option)?.params?.filter(p => p.type !== 'image') },params);
    if (problem) { note.textContent = problem; return; }
    const save = e.currentTarget;
    save.disabled = true;
    try {
      await api.createGenerationProfile({ name, project_id, capability:option.capability, execution_mode:option.backend,
        provider_code:option.provider, model_code:option.model, params, is_default:false });
      if (request.aborted) return;
      note.textContent = '已保存 · ' + name;
      q('#gp-name').value = '';
      await hooks.loadJobTemplates();
    } catch (err) { if (!request.aborted) note.textContent = err.message; }
    finally { if (!request.aborted) save.disabled = false; }
  };
  return { sync, related, reset(request, segment) {
    activeSignal = request;
    assets = shot = loading = null;
    frozen = segment;
    q('#gp-gallery').hidden = true;
    q('#gp-search').value = q('#gp-name').value = q('#gp-note').textContent = '';
    q('#gp-save').disabled = false;
    show('models');
    sync();
  }};
}
