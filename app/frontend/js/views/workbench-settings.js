/** 单镜设定。这里只处理编辑中的值，版本校验和差异提交仍由工作台统一负责。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { watchUnload } from '../edit-session.js';
import { draftNotice, offerDraft, tabDraft } from '../studio/drafts.js';
import { shotDraft } from '../studio/memory.js';
import { fieldError, clearFieldError } from '../ui/form-feedback.js';
import { frameUrl } from '../ui/media-url.js';
import { bindModalDismiss, escapeHtml, mergeShotSpecsToPrompt, openModal } from '../util.js';

const moves = ['固定', '推镜', '拉镜', '摇镜', '移镜', '环绕', '跟随', '升降'];
const slots = { first: '首帧', last: '尾帧' };
const limits = { summary: 500, prompt: 2000, neg: 2000, size: 40, move: 40, aspect: 20, style: 60,
  'first-frame': 300, 'last-frame': 300 };
const count = value => [...value.trim()].length;

function frameCard(slot, path, choose) {
  const title = slots[slot];
  return `<div class="wse-frame">
    <div class="wse-line"><label for="sw-${slot}-frame">${title}</label>
      <button type="button" class="btn xs" data-remove-path="${slot}" aria-label="清空${title}路径">清空</button>
    </div>
    <div class="wse-preview" data-preview="${slot}" aria-live="polite"></div>
    <input class="ctl" id="sw-${slot}-frame" value="${escapeHtml(path || '')}" aria-label="${title}参考路径"
      placeholder="${title}参考路径" spellcheck="false" autocomplete="off">
    ${choose ? `<button type="button" class="btn sm" data-pick-path="${slot}" aria-controls="sw-reference"
        aria-expanded="false" aria-label="选用本镜引用图作为${title}">从引用图选择</button>` : ''}
  </div>`;
}

export function workbenchSettingsHtml({ setting: s, refs }, transitions) {
  const choose = store.can('asset:read') && refs.assets.length;
  const text = (key, label, value, rows, required = false) => `<div class="wse-text">
    <div class="wse-line">
      <label for="sw-${key}"${required ? ' class="field-required"' : ''}>${label}</label>
      <span data-count="${key}" id="sw-${key}-count"></span>
    </div>
    <textarea class="ctl" id="sw-${key}" rows="${rows}" aria-describedby="sw-${key}-count"${required
      ? ' aria-required="true"' : ''}>${escapeHtml(value || '')}</textarea></div>`;
  return `<div class="modal ui-dialog ui-form" id="sw-modal" hidden><div class="modal-box">
    <div class="modal-head neutral" tabindex="-1">编辑镜头设定 <span>第 ${s.seq} 镜</span></div>
    <div class="wse-links" role="group" aria-label="定位镜头设定">
      ${[['base','镜头'],['words','提示词'],['frames','首尾帧'],['cut','粗剪']].map(([key,title]) =>
        `<button type="button" data-wse-go="${key}" class="btn xs">${title}</button>`).join('')}
    </div>
    <div class="modal-body">
      <div id="sw-cut-source" class="draft-offer" hidden>
        <span role="status"></span>
        <button type="button" class="btn xs" id="sw-use-cut">改用工作台粗剪</button>
      </div>
      <div class="wse-grid">
        <div class="wse-column">
          <section id="wse-base" tabindex="-1" aria-label="镜头">
            ${text('summary', '内容摘要', s.summary, 2, true)}
            <div class="wse-spec">
              <div><label for="sw-duration" class="field-required">时长（秒）</label>
                <input class="ctl" id="sw-duration" aria-required="true" type="number" min="0" max="60" step="any"
                  inputmode="decimal" aria-describedby="sw-duration-hint" value="${s.duration}"></div>
              <div><label for="sw-aspect">画面比例</label>
                <input class="ctl" id="sw-aspect" value="${escapeHtml(s.aspect)}" placeholder="16:9"></div>
              <div><label for="sw-size">景别</label>
                <input class="ctl" id="sw-size" value="${escapeHtml(s.shot_size)}" placeholder="如中景"></div>
              <div><label for="sw-move">运镜</label>
                <input class="ctl" id="sw-move" list="sw-camera-moves" value="${escapeHtml(s.camera_move)}" placeholder="如环绕">
                <datalist id="sw-camera-moves">${moves.map(m => `<option value="${m}">`).join('')}</datalist></div>
            </div>
            <small id="sw-duration-hint">时长大于 0，最多 60 秒，可填小数。</small>
            <div class="wse-style"><label for="sw-style">镜头风格</label>
              <input class="ctl" id="sw-style" value="${escapeHtml(s.style)}" placeholder="如电影感、柔和逆光"></div>
          </section>
          <section id="wse-words" tabindex="-1" aria-label="提示词">
            ${text('prompt', '生成提示词', s.prompt, 3)}
            <div class="wse-merge"><button type="button" class="btn xs" id="sw-merge-summary">加入摘要</button>
              <button type="button" class="btn xs" id="sw-merge-spec">加入景别、运镜与风格</button></div>
            <small id="sw-merge-msg" role="status"></small>
            ${text('neg', '负面提示词', s.negative_prompt, 2)}
            <small>Wan 可带入指定画幅和负面词，内置 LTX 模板不读负面词。请在生成参数中核对。</small>
          </section>
        </div>
        <div class="wse-column">
          <section id="wse-frames" tabindex="-1" aria-label="首尾帧">
            <div class="wse-line"><strong>首尾帧参考</strong>
              <button type="button" class="btn xs" id="sw-swap-frames">交换首尾帧</button></div>
            <div class="wse-pair">${Object.keys(slots).map(key =>
              frameCard(key, s[key + '_frame_image'], choose)).join('')}</div>
            <small>可手填平台内路径，如 shots/1/frame.png。是否支持双帧控制取决于所选模型。</small>
            <div id="sw-reference" hidden>
              <div class="wse-line"><strong id="sw-reference-title" tabindex="-1"></strong>
                <button type="button" class="btn xs" id="sw-close-reference">收起</button></div>
              <div id="sw-reference-list" aria-live="polite"></div>
            </div>
          </section>
          <section id="wse-cut" tabindex="-1" aria-label="粗剪">
            <div class="wse-line"><strong>粗剪</strong><span>单位 · 毫秒</span></div>
            <div class="wse-pair">
              ${[['in', '入点'], ['out','出点']].map(([key,title]) => `<div>
                <label for="sw-trim-${key}">${title}</label>
                <input class="ctl" id="sw-trim-${key}" type="number" min="0" step="1" inputmode="numeric"
                  placeholder="留空按 0" value="${Number(s['trim_' + key + '_ms'] || 0)}"></div>`).join('')}
            </div>
            <small id="sw-trim-hint"></small>
            <div class="wse-style"><label for="sw-transition">入镜转场</label>
              <select class="ctl" id="sw-transition">${Object.entries(transitions).map(([key, title]) =>
                `<option value="${key}"${key === (s.transition || 'cut') ? ' selected' : ''}>${title}</option>`).join('')}</select></div>
          </section>
        </div>
      </div>
    </div>
    <div class="modal-actions"><p class="modal-err" id="sw-error" role="alert"></p>
      <button class="btn" data-close="sw-modal">取消</button>
      <button class="btn primary" id="sw-save">保存设定</button>
    </div>
  </div></div>`;
}

// 同一标签页、账号、项目、集、镜和版本。沿用原来的字段 ID，旧草稿缺省的新字段保留原值。
function settingsDraft(d, host, fields, restored, signal, pendingCut) {
  const box = tabDraft('shot-settings', d.project_id, d.episode_id, d.shot_id, d.setting.revision);
  const read = () => Object.fromEntries(fields.map(el => [el.id, el.value]));
  const initial = read();
  const changed = obj => fields.some(el => typeof obj[el.id] === 'string' && obj[el.id] !== initial[el.id]);
  let dirty = false;
  let persisted = false;
  let offer;
  const save = () => {
    const next = read();
    dirty = changed(next);
    offer?.remove();
    persisted = box.write(dirty ? next : null);
  };
  const saved = box.read();
  if (saved && changed(saved)) {
    const conflict = pendingCut && ['sw-trim-in', 'sw-trim-out', 'sw-transition']
      .some(id => typeof saved[id] === 'string' && saved[id] !== initial[id]);
    offer = offerDraft(host, () => {
      for (const el of fields) {
        if (typeof saved[el.id] === 'string') el.value = saved[el.id];
      }
      restored();
      save();
      fields[0].focus();
    }, () => box.write(null), conflict
      ? '设定草稿的粗剪与工作台不同。恢复后可切回工作台粗剪。'
      : '本镜有未保存的设定。恢复后请核对首尾帧与转场。');
  }
  watchUnload(() => dirty && host.isConnected, signal);
  signal.addEventListener('abort', () => offer?.remove(), { once: true });
  return {
    save,
    clear: () => box.write(null),
    notify() {
      if (dirty && persisted) draftNotice('镜头设定已暂存，重新打开可恢复。', 'ok');
    },
  };
}

function framePreview(host, slot, path) {
  const url = frameUrl(path, true);
  if (!url) {
    host.textContent = path ? '仅预览平台内图片' : '暂未设置';
    return;
  }
  if (host.firstElementChild?.getAttribute('src') === url) return;
  const img = new Image();
  img.alt = slots[slot] + '参考图';
  img.onerror = () => {
    if (img.parentNode === host) host.textContent = '无法预览，请核对路径';
  };
  img.src = url;
  host.replaceChildren(img);
}

// 只显示本镜已关联的资产与形态。选择仅修改当前输入，不改引用关系，也不发生成请求。
function referenceImages(assets, refs) {
  const linked = new Set(refs.assets.map(a => a.id));
  const forms = new Set(refs.variants.map(v => v.id));
  const images = [];
  for (const asset of assets) {
    if (!linked.has(asset.id)) continue;
    const add = (owner, title) => (owner.ref_images || []).forEach((path, i) => {
      const url = frameUrl(path, true);
      if (url) images.push({ path, url, title: title + ' · 图 ' + (i + 1) });
    });
    add(asset, asset.name);
    for (const form of asset.library_forms || []) {
      if (forms.has(form.id)) add(form, asset.name + ' / ' + form.name);
    }
  }
  return images;
}

function bindReferences(modal, d, active, set, signal) {
  const panel = modal.querySelector('#sw-reference');
  const heading = panel.querySelector('#sw-reference-title');
  const list = panel.querySelector('#sw-reference-list');
  const buttons = [...modal.querySelectorAll('[data-pick-path]')];
  const opts = { signal };
  let target;
  let choices;
  let pending = false;
  const close = () => {
    panel.hidden = true;
    buttons.forEach(btn => btn.setAttribute('aria-expanded', 'false'));
    target?.focus();
    target = null;
  };
  const show = async btn => {
    if (!active() || !store.can('asset:read') || !btn) return;
    target = btn;
    buttons.forEach(el => el.setAttribute('aria-expanded', String(btn === el)));
    heading.textContent = '选择' + slots[btn.dataset.pickPath] + ' · 本镜引用';
    panel.hidden = false;
    heading.focus({ preventScroll: true });
    panel.scrollIntoView({ block: 'nearest' });
    if (choices || pending) return;
    pending = true;
    list.textContent = '正在读取引用图…';
    try {
      const assets = await api.assets(d.project_id, null, 'all', { signal, includeForms: true });
      if (!active() || !store.can('asset:read')) return;
      choices = referenceImages(assets, d.refs);
      list.innerHTML = choices.map(({ url, title }, i) => `<button type="button" data-reference-index="${i}">
        <img loading="lazy" src="${escapeHtml(url)}" alt=""><span>${escapeHtml(title)}</span></button>`).join('');
      if (!choices.length) list.textContent = '本镜引用暂无可用图片。可手填路径，或在资产中心补图。';
      if (target && document.activeElement === heading) panel.scrollIntoView({ block: 'nearest' });
    } catch {
      if (!active()) return;
      list.innerHTML = '<span>引用图读取失败，仍可手填路径。</span><button type="button" class="btn sm" data-retry>重试</button>';
    } finally {
      pending = false;
    }
  };
  buttons.forEach(btn => btn.addEventListener('click', () => target === btn ? close() : show(btn), opts));
  panel.querySelector('#sw-close-reference').addEventListener('click', close, opts);
  list.addEventListener('click', e => {
    if (!active() || !target || !store.can('asset:read')) return;
    if (e.target.closest('[data-retry]')) return void show(target);
    const item = choices?.[e.target.closest('[data-reference-index]')?.dataset.referenceIndex];
    if (!item) return;
    set(target.dataset.pickPath, item.path);
    close();
  }, opts);
  signal.addEventListener('abort', () => {
    panel.hidden = true;
    list.replaceChildren();
    buttons.forEach(btn => btn.setAttribute('aria-expanded', 'false'));
  }, { once: true });
}

export function bindWorkbenchSettings(root, d, { signal, current, saveShotFields, onDraft }) {
  const modal = root.querySelector('#sw-modal');
  const edit = root.querySelector('#sw-edit');
  if (!modal || !edit) return;

  const body = modal.querySelector('.modal-body');
  const field = key => modal.querySelector('#sw-' + key);
  const fields = [...body.querySelectorAll('input.ctl, textarea.ctl, select.ctl')];
  const error = field('error');
  const mergeMsg = field('merge-msg');
  const value = key => field(key).value.trim();
  const frame = slot => field(slot + '-frame');
  const userId = store.user?.id;
  const writable = () => current() && userId === store.user?.id && store.can('doc:write')
    && !store.switchingProject && !store.pendingEpisodeWrite;
  const cut = [field('trim-in'), field('trim-out'), field('transition')];
  const source = field('cut-source');
  let pendingCut;
  let session;
  let draft;

  function update() {
    source.hidden = !pendingCut;
    if (pendingCut) {
      const different = cut.some((el, i) => el.value !== pendingCut[i]);
      source.querySelector('span').textContent = different
        ? '当前粗剪与工作台暂存不同，保存设定将替换暂存。'
        : '已带入工作台暂存的粗剪，保存设定时一并提交。';
      field('use-cut').hidden = !different;
    }
    for (const el of modal.querySelectorAll('[data-count]')) {
      const key = el.dataset.count;
      const len = count(value(key));
      el.textContent = len + ' / ' + limits[key];
      el.classList.toggle('over', len > limits[key]);
    }
    for (const slot of Object.keys(slots)) {
      const path = frame(slot).value.trim();
      modal.querySelector(`[data-remove-path="${slot}"]`).disabled = !path;
    }
    field('swap-frames').disabled = frame('first').value === frame('last').value;
    const start = Number(value('trim-in'));
    const end = Number(value('trim-out'));
    const valid = [start, end].every(v => Number.isSafeInteger(v) && v >= 0);
    field('trim-hint').textContent = !valid ? '入点和出点须为非负整数。'
      : !end ? '出点为 0 或留空时保留到片尾。'
      : end > start ? `保留 ${end - start} 毫秒 · 出点填 0 可保留到片尾。` : '出点应大于入点，或填 0 保留到片尾。';
  }
  function preview(slot) {
    framePreview(modal.querySelector(`[data-preview="${slot}"]`), slot, frame(slot).value.trim());
  }
  const refresh = () => {
    update();
    Object.keys(slots).forEach(preview);
  };
  const close = () => {
    if (field('save').hasAttribute('aria-busy')) return;
    draft?.notify();
    session?.abort();
    onDraft(null);
    modal.hidden = true;
  };
  modal.querySelector('[data-close]').addEventListener('click', close);
  bindModalDismiss(modal, close);
  signal.addEventListener('abort', () => session?.abort(), { once: true });

  edit.addEventListener('click', () => {
    if (!writable() || !modal.hidden) return;
    for (const el of fields) el.value = el.tagName === 'SELECT' ? d.setting.transition || 'cut' : el.defaultValue;
    pendingCut = shotDraft(userId, d).read();
    const useCut = () => cut.forEach((el, i) => { el.value = pendingCut[i]; });
    if (pendingCut) useCut();
    error.textContent = mergeMsg.textContent = '';
    clearFieldError(modal);
    refresh();
    const controller = session = new AbortController();
    const active = () => !controller.signal.aborted && writable() && !modal.hidden;
    draft = settingsDraft(d, body, fields, refresh, controller.signal, pendingCut);
    onDraft({ clear() { draft.clear(); controller.abort(); } });
    const opts = { signal: controller.signal };
    field('use-cut').addEventListener('click', () => {
      if (!pendingCut || !active()) return;
      useCut();
      clearFieldError(modal);
      update();
      draft.save();
    }, opts);
    const changed = e => {
      if (!active() || !fields.includes(e.target)) return;
      mergeMsg.textContent = '';
      update();
      draft.save();
    };
    body.addEventListener('input', changed, opts);
    field('transition').addEventListener('change', changed, opts);
    const inputEvent = el => el.dispatchEvent(new Event('input', { bubbles: true }));
    const set = (slot, path) => {
      if (!active()) return;
      frame(slot).value = path;
      inputEvent(frame(slot));
      preview(slot);
    };
    for (const slot of Object.keys(slots)) {
      let timer;
      frame(slot).addEventListener('input', () => {
        clearTimeout(timer);
        timer = setTimeout(() => preview(slot), 260);
      }, opts);
      controller.signal.addEventListener('abort', () => clearTimeout(timer), { once: true });
      modal.querySelector(`[data-remove-path="${slot}"]`).addEventListener('click', () => set(slot, ''), opts);
    }
    field('swap-frames').addEventListener('click', () => {
      const first = frame('first').value;
      set('first', frame('last').value);
      set('last', first);
    }, opts);
    bindReferences(modal, d, active, set, controller.signal);

    const merge = summary => {
      const prompt = field('prompt');
      const before = value('prompt');
      const item = value('summary');
      const next = summary
        ? [before, before.includes(item) ? '' : item].filter(Boolean).join('；')
        : mergeShotSpecsToPrompt(before, { shot_size: value('size'), camera_move: value('move'), style: value('style') });
      if (next === before) {
        mergeMsg.textContent = '没有可补充的新内容。';
      } else if (count(next) > limits.prompt) {
        mergeMsg.textContent = '合并后超出 2000 字，已保留原提示词。请缩短后重试。';
      } else {
        prompt.value = next;
        inputEvent(prompt);
        mergeMsg.textContent = summary ? '已加入摘要。' : '已加入未重复的设定。';
      }
      prompt.focus();
    };
    field('merge-summary').addEventListener('click', () => merge(true), opts);
    field('merge-spec').addEventListener('click', () => merge(false), opts);
    openModal(modal, modal.querySelector('.modal-head'), edit);
  });

  for (const btn of modal.querySelectorAll('[data-wse-go]')) {
    btn.addEventListener('click', () => {
      const section = modal.querySelector('#wse-' + btn.dataset.wseGo);
      section.focus({ preventScroll:true });
      section.scrollIntoView({ block: 'start' });
    });
  }
  field('save').addEventListener('click', e => {
    if (!writable() || modal.hidden || body.inert) return;
    for (const [key, limit] of Object.entries(limits)) {
      if (count(value(key)) > limit) {
        const name = modal.querySelector(`label[for="sw-${key}"]`).textContent;
        return fieldError(field(key), `${name}最多 ${limit} 字，请缩短后再保存。`, error);
      }
    }
    saveShotFields(error, {
      summary: value('summary'), prompt: value('prompt'), duration: Number(value('duration')),
      shot_size: value('size'), camera_move: value('move'), aspect: value('aspect'),
      style: value('style'), negative_prompt: value('neg'),
      trim_in_ms: Number(value('trim-in')), trim_out_ms: Number(value('trim-out')),
      transition: value('transition') || 'cut',
      first_frame_image: value('first-frame'), last_frame_image: value('last-frame'),
    }, e.currentTarget, true);
  });
}
