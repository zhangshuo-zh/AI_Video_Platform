import { api } from '../api.js';
import { watchUnload } from '../edit-session.js';
import { store } from '../store.js';
import { draftNotice, tabDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { confirmDanger, escapeHtml, run } from '../util.js';
import { deleteNamedVariant } from './asset-variant-delete.js';

// 切走再回来时，旧请求可能仍在写同一条资产。只串行化该资产的写入，允许继续打字。
const pending = new Map();
const snapshot = ({ name, prompt, variant_type }) => ({ name, prompt, variant_type });
const same = (a, b) => a?.name === b.name && a.prompt === b.prompt && a.variant_type === b.variant_type;

function editor(id) {
  return `<div class="form-grid" style="margin-top:8px">
    <label for="as-vn-${id}">名称（必填）</label>
    <input id="as-vn-${id}" class="ctl" data-v="name" maxlength="60" aria-required="true">
    <label class="top" for="as-vp-${id}">形态提示词</label>
    <textarea id="as-vp-${id}" class="ctl" rows="3" data-v="prompt" maxlength="2000"
              placeholder="只写这个形态与基础设定不同的细节"></textarea>
    <span class="pf-label"></span>
    <div class="as-actions">
      <button class="btn sm primary" data-save-variant="${id}">保存形态</button>
      <button class="btn sm" data-revert-variant hidden>还原库内内容</button>
    </div>
  </div>`;
}

export function mountStudioVariants(root, d, { signal, refresh, current }) {
  const host = root.querySelector('[data-as-panel="variants"]');
  if (!host) return;
  if (d.focusVariant && !d.variants.some(v => v.id === d.focusVariant)) {
    draftNotice('找不到指定形态，已打开当前资产的形态列表。');
  }
  const add = host.querySelector('[data-add-variant]');
  if (!add) return;
  const pid = store.currentId;
  const aid = d.targetId;
  const uid = store.user?.id;
  const key = [uid, pid, aid].join(':');
  const boxFor = id => tabDraft('studio-variant', pid, aid, id);
  const live = () => !signal.aborted && host.isConnected && current() && !store.switchingProject &&
    pid === store.currentId && uid === store.user?.id && aid === d.targetId;
  const dirty = () => !!host.querySelector('[data-variant-draft]:not([hidden])');
  watchUnload(() => pending.has(key) || dirty(), signal);
  pending.get(key)?.work.then(() => { if (live()) refresh(); });

  function onWrite(btn, fn, formId) {
    btn.onclick = async () => {
      if (!live() || btn.disabled) return;
      if (pending.has(key)) return draftNotice('形态操作正在处理中，请稍候。');
      const work = fn();
      pending.set(key, { work, formId });
      try { await work; } finally { pending.delete(key); }
    };
  }

  function reload(id) {
    if (!live()) return;
    const active = document.activeElement;
    if (host.contains(active) && active.matches('input, textarea, select')) {
      d.variantCursor = { id: active.id, start: active.selectionStart, end: active.selectionEnd };
    } else if (!host.hidden) d.nextFocus = id;
    refresh();
  }

  function badge(panel, changed, stored = true) {
    const label = panel.querySelector('[data-variant-draft]');
    label.hidden = !changed;
    label.textContent = changed ? (stored ? ' · 草稿未保存' : ' · 暂存不可用') : '';
    const reset = panel.querySelector('[data-revert-variant]');
    if (reset) reset.hidden = !changed;
  }

  function bindForm(panel, v = null) {
    const formId = v?.id || 0;
    const box = boxFor(formId);
    const name = panel.querySelector(v ? '[data-v="name"]' : '#as-new-variant');
    const prompt = panel.querySelector('[data-v="prompt"]');
    const type = panel.querySelector('#as-new-variant-type');
    const btn = panel.querySelector('[data-save-variant]') || add;
    const original = v ? snapshot(v) : { name:'', prompt:'', variant_type:type.value };
    const read = () => ({ name:name.value, prompt:prompt?.value || '', variant_type:type?.value || v.variant_type });
    const fill = value => {
      name.value = value.name;
      if (prompt) prompt.value = value.prompt;
      if (type && [...type.options].some(o => o.value === value.variant_type)) type.value = value.variant_type;
    };
    const saved = box.read();
    let base = saved?.base || original;
    fill(typeof saved?.name === 'string' && typeof saved.prompt === 'string' ? saved : original);
    const remember = (event) => {
      const values = read();
      const changed = !same(values, original);
      // 发出 B 后又手动改回 A，A 仍是下一稿。切换编辑器后也要记得这一点。
      const inFlight = event && pending.get(key)?.formId === formId;
      const stored = box.write(changed || inFlight ? { ...values, base } : null);
      badge(panel, changed, stored);
    };
    badge(panel, !same(read(), original));
    name.oninput = remember;
    if (type) type.onchange = remember;
    if (prompt) {
      prompt.oninput = remember;
      panel.querySelector('[data-revert-variant]').onclick = async () => {
        if (pending.has(key)) return draftNotice('请等待这次操作完成。');
        if (!await confirmDanger({ title:'还原库内内容？', body:'这个形态的未保存修改会被清除。', okText:'还原' })) return;
        if (live() && name.isConnected) {
          base = original;
          fill(original);
          name.dispatchEvent(new Event('input'));
          name.focus();
        }
      };
    }
    onWrite(btn, async () => {
      const sent = read();
      if (!sent.name.trim()) return fieldError(name, '请填写形态名称。');
      if (v && !same(base, original)) {
        const ok = await confirmDanger({
          title:'库内形态已有修改',
          body:`当前名称「${escapeHtml(v.name)}」，提示词「${escapeHtml(v.prompt || '未填写')}」。确认用草稿覆盖？`,
          okText:'用草稿保存',
        });
        if (!ok || !live() || !btn.isConnected) return;
      }
      const editing = d.editing;
      let result, conflict;
      remember();
      const ok = await run(v ? '保存形态' : '新建形态', async () => {
        try {
          result = v ? await api.updateAssetVariant(v.id, {
            ...sent, name:sent.name.trim(), variant_type:v.variant_type, expected_text:original,
          }) : await api.createAssetVariant(aid, { name:sent.name.trim(), variant_type:sent.variant_type });
        } catch (e) { conflict = e.status === 409; throw e; }
      }, { btn });
      if (!ok) {
        if (live() && btn.isConnected) remember();
        if (conflict && v) reload(v.id);
        return;
      }
      // 回执只清本次送出的值。请求期间继续输入的下一稿，基线改成刚入库的版本。
      const latest = box.read();
      const newer = latest && !same(latest, sent);
      if (!newer) box.write(null);
      else if (v) box.write({ ...latest, base:snapshot(result) });
      if (!live()) return;
      const stay = newer || d.editing !== editing || host.hidden;
      if (!stay) d.editing = v ? null : result.id;
      draftNotice(newer ? '已保存提交时的内容，后续输入仍是草稿。' : v ? '形态已保存。' : '已新建形态。', 'ok');
      reload(stay ? d.editing : result.id);
    }, formId);
  }

  bindForm(add.parentElement);
  const panels = new Map([...host.querySelectorAll('.as-variant[data-variant]')]
    .map(panel => [Number(panel.dataset.variant), panel]));
  function toggle(id, focus) {
    d.editing = id;
    for (const [rowId, panel] of panels) {
      const open = id === rowId;
      const container = panel.querySelector('[data-variant-editor]');
      if (!open && container.hidden) continue;
      const button = panel.querySelector('[data-edit-variant]');
      button.setAttribute('aria-expanded', String(open));
      button.textContent = open ? '收起' : '改名与提示词';
      container.hidden = !open;
      if (open) {
        container.innerHTML = editor(id);
        bindForm(panel, d.variants.find(v => v.id === id));
        if (focus) container.querySelector('input').focus();
      } else container.replaceChildren();
    }
  }
  d.variants.forEach((v, i) => {
    const panel = panels.get(v.id);
    const box = boxFor(v.id);
    const stored = box.read();
    if (stored && same(stored, v) && !pending.has(key)) box.write(null);
    badge(panel, !!stored && !same(stored, v));
    panel.querySelector('[data-edit-variant]').onclick = () => toggle(d.editing === v.id ? null : v.id, true);
    for (const btn of panel.querySelectorAll('[data-move-variant]')) {
      onWrite(btn, async () => {
        const other = d.variants[i + Number(btn.dataset.dir)];
        if (!other) return;
        let conflict;
        const ok = await run('换位', async () => {
          try { await api.swapAssetVariants(v, other); }
          catch (e) { conflict = e.status === 409; throw e; }
        }, { btn });
        if (ok || conflict) reload(v.id);
      });
    }
    const del = panel.querySelector('[data-del-variant]');
    onWrite(del, async () => {
      if (box.read()) return draftNotice('请先保存这个形态的草稿，或在编辑区还原库内内容。');
      if (!await deleteNamedVariant(v, d.variants, del)) return;
      box.write(null);
      if (!live()) return;
      if (d.imageVariantId === v.id) d.imageVariantId = 0;
      if (d.editing === v.id) d.editing = null;
      reload(d.variants[i + 1]?.id || d.variants[i - 1]?.id);
    });
  });
  if (d.editing) toggle(d.editing, false);
  const cursor = d.variantCursor;
  delete d.variantCursor;
  if (cursor && !host.hidden) {
    const el = document.getElementById(cursor.id);
    if (el && host.contains(el)) {
      el.focus();
      el.setSelectionRange?.(cursor.start, cursor.end);
    }
  }
}
