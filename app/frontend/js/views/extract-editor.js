import { escapeHtml as esc } from '../util.js';
import { referenceDialog } from './asset-reference-actions.js';
import { draftOf, itemsOf, buildReview } from './extract-review.js';
import { targets, scopeName, label } from './extract-cards.js';

const splitNames = value => [...new Set(value.split(/[\n,，、]/).map(s => s.trim()).filter(Boolean))];
const fields = ['name','aliases','summary','consistency_prompt','tags'];
const words = { name:'资产名 *', aliases:'别名', summary:'简介', consistency_prompt:'一致性提示词', tags:'标签' };
const limits = { name:60, variant:60, summary:500, consistency_prompt:1000 };

function input(key, value) {
  const multiline = ['summary','consistency_prompt'].includes(key);
  const hint = ['aliases','tags'].includes(key) ? ' placeholder="多项用顿号分隔"' : '';
  return `<label>${words[key] || '服饰形态名 *'}${multiline
    ? `<textarea name="${key}" rows="3">${esc(value)}</textarea>`
    : `<input name="${key}" value="${esc(value)}"${hint}>`}</label>`;
}

// 新建与存形态共用一个校对框。只提交改过的字段，未改时保留原始别名数组及长文本。
export function editCandidate({ desk, row, variant, save, repaint, signal }) {
  const f = itemsOf(row), draft = draftOf(row);
  const info = desk.review.get(row.id), box = info.box;
  const existing = box.read();
  const saved = existing?.variantMode === variant ? existing : null;
  const prompt = f.consistency || row.payload.appearance || '';
  const defaults = variant ? { variant: row.payload.variant_name || '', consistency_prompt: prompt, asset:'' }
    : { ...draft, aliases: draft.aliases.join('、'), tags:'' };
  const values = { ...defaults, ...saved?.values };
  const choices = desk.writable[row.kind];
  const exact = info.matches.length === 1 && info.matches[0].exact ? info.matches[0].asset.id : null;
  const title = variant ? '存为服饰形态' : '校对入库 · ' + label(row.kind);
  const dialog = referenceDialog(title, `<div class="xc-edit">
    <blockquote class="as-quote">${esc(f.quote)}</blockquote>
    ${variant ? `<p>${row.payload.identity_name ? '建议归到「' + esc(row.payload.identity_name) + '」。' : ''}在已有角色下新增服饰，保留主形态。</p>
      <label>所属角色 *<select name="asset">${targets(choices, saved ? Number(values.asset) : exact)}</select></label>
      ${input('variant', values.variant)}${input('consistency_prompt', values.consistency_prompt)}`
      : fields.map(k => input(k, values[k])).join('')}
    <div data-warning></div>
    <p class="hint">${saved ? '已恢复本页草稿。' : ''}修改暂存在当前标签页，入库后清除。</p>
    <p role="alert" data-error></p>
    <div class="xc-ops"><button type="button" class="btn primary" data-save-extracted${variant ? '-variant' : ''}>${variant ? '保存形态' : '确认入库'}</button>
    <button type="button" class="btn" data-reset>还原提取值</button></div>
  </div>`);
  dialog.classList.add('xc-dialog');
  const form = dialog.querySelector('form');
  const submit = form.querySelector('.primary');
  const warn = form.querySelector('[data-warning]');
  const alert = form.querySelector('[data-error]');
  const read = () => Object.fromEntries(new FormData(form));
  let conflicts = false, blocked = false, saving = false, success = false;
  function compare(v) {
    if (variant) {
      const target = choices.find(a => a.id === Number(v.asset));
      warn.textContent = target?.project_id === null ? '全局角色的形态对其他项目也可见。' : '';
      return;
    }
    const updated = { ...row, payload:{ ...row.payload, name:v.name,
      aliases: v.aliases === defaults.aliases ? draft.aliases : splitNames(v.aliases) } };
    const review = buildReview(desk.rows.map(r => r.id === row.id ? updated : r), [...desk.library.values()]).get(row.id);
    blocked = review.matches.some(({asset}) => asset.project_id === desk.batch.project_id && asset.name === v.name.trim());
    conflicts = review.duplicate;
    if (blocked) {
      warn.textContent = '本项目已存在同名资产，请修改名称或返回预览合并。';
      return;
    }
    const names = review.matches.map(m => m.asset.name + ' · ' + scopeName(m.asset))
      .concat(review.related.map(r => itemsOf(r).name + ' · 同批'));
    warn.innerHTML = conflicts ? `<p>可能重复 · ${esc(names.join('、'))}</p>
      <label class="xc-consent"><input type="checkbox" data-consent>已核对，仍作为独立资产入库</label>` : '';
  }
  function update() {
    const v = read();
    alert.textContent = '';
    const changed = Object.keys(defaults).some(k => v[k] !== defaults[k]);
    box.write(changed ? { variantMode:variant, values:v } : null);
    compare(v);
  }
  compare(read());
  form.addEventListener('input', e => { if (e.target.name && !saving) update(); });
  form.querySelector('[data-reset]').onclick = () => {
    for (const k of Object.keys(defaults)) form.elements[k].value = defaults[k];
    update();
  };
  const abort = () => dialog.close();
  signal.addEventListener('abort', abort, { once:true });
  dialog.addEventListener('close', () => {
    signal.removeEventListener('abort', abort);
    if (!success && !signal.aborted) repaint();
  }, { once:true });
  dialog.addEventListener('click', e => {
    if (saving && e.target === dialog) e.stopImmediatePropagation();
  }, {capture:true});
  dialog.addEventListener('cancel', e => { if (saving) e.preventDefault(); });
  form.onsubmit = e => { if (saving || !e.submitter || e.submitter.value !== 'cancel') e.preventDefault(); };
  submit.onclick = async () => {
    if (saving || signal.aborted) return;
    const v = read();
    const error = (key, text) => {
      alert.textContent = text;
      (key ? form.elements[key] : warn.querySelector('input'))?.focus();
    };
    const target = choices.find(a => a.id === Number(v.asset));
    if (variant && !target) return error('asset','请选择所属角色。');
    const name = variant ? 'variant' : 'name';
    if (!v[name].trim()) return error(name,'请填写名称。');
    for (const key of Object.keys(limits)) {
      if (key in v && (v[key] !== defaults[key] || key === name) && [...v[key]].length > limits[key])
        return error(key, `${words[key] || '形态名'}最多 ${limits[key]} 字。`);
    }
    if (blocked) return error('name','本项目同类资产不能重名。');
    if (conflicts && !warn.querySelector('input')?.checked) return error(null,'请先核对疑似重复项。');
    const body = variant ? { variant_asset_id:target.id, seen_version:target.version, variant_name:v.variant.trim() }
      : { skip_existing:!conflicts };
    for (const key of fields) {
      if (key in v && v[key] !== defaults[key]) body[key] = ['aliases','tags'].includes(key) ? splitNames(v[key]) : v[key].trim();
    }
    saving = true;
    form.inert = true;
    try {
      await save(body, submit);
      success = true;
      dialog.close();
    } catch (err) {
      alert.textContent = (err.message || '未确认成功') + '。请刷新核对结果，草稿已保留。';
    } finally {
      saving = false;
      form.inert = false;
    }
  };
}
