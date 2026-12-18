/** 当前可选的资产图与已保存的检查凭据分开显示。原图变更后不冒用新图解释旧结论。 */
import { api } from './api.js';
import { escapeHtml as esc } from './util.js';

const caption = ref => [ref.name, ref.variant, ref.purpose].filter(Boolean).join(' · ');
const letter = i => i === 0 ? '参A' : '参B';
const refs = result => result?.references || [];

export function referenceReceipt(result) {
  if (!refs(result).length) return '仅四帧';
  return refs(result).map((ref, i) =>
    `<span title="SHA-256 ${esc(ref.sha256)}">${letter(i)} ${esc(caption(ref))} · ${esc(ref.sha256.slice(0, 8))}</span>`
  ).join('　');
}

export function referencePicker(root, id, canSelect, onChange) {
  let images = [], selected = [], limit = 2, busy = false, available = false;
  let subjectId = 0;
  function sync(running, result, subject = 0) {
    busy = running;
    if (subject !== subjectId) {
      subjectId = subject;
      selected = subject ? selected.filter(key => images.some(i => i.key === key && i.asset_id === subject)).slice(0,1) : [];
    }
    if (!available) return;
    const matching = images.filter(i => !subject || i.asset_id === subject);
    root.querySelector('[data-vr-info]').textContent = matching.length
      ? subject ? '当前对象 · 最多选 1 张' : `当前资产 · 最多选 ${limit} 张`
      : subject ? '当前对象没有参考图，可只查两处局部' : '没有匹配的参考图，可继续四帧检查';
    const zoom = root.querySelector('[data-vr-zoom]');
    if (zoom) zoom.hidden = !matching.length;
    const used = refs(result).concat(refs(result?.comparison));
    const changed = used.some(r => !images.some(i => i.key === r.key));
    const note = root.querySelector('[data-vr-note]');
    const neutral = !!subject && matching[0]?.kind === 'prop' && selected.length > 0;
    note.textContent = changed ? '历史参考图已变更或不可用。下列为当前可用图，请核对后重新选择。'
      : neutral ? '带图检查时隐藏道具名和用途，让模型先辨认画面。已有四帧疑点会保留。'
        : subject ? matching.length ? '仅显示此对象的参考图。局部结果单独保存，不会清除四帧疑点。' : ''
        : selected.length ? `已选 ${selected.length} 张，仅用于本组。取消选择可恢复四帧检查。`
        : images.length && canSelect ? '选图后仅检查本组。未选图时只检查成片四帧。' : '';
    for (const input of root.querySelectorAll('[data-vr-key]')) {
      const key = input.dataset.vrKey;
      const index = selected.indexOf(key);
      const card = input.closest('label');
      const usedBy = used.findIndex(r => r.key === key);
      input.checked = index >= 0;
      card.hidden = !matching.some(i => i.key === key);
      input.disabled = card.hidden || busy || !canSelect || (!input.checked && (selected.length >= (subject ? 1 : limit) ||
        selected.some(k => images.find(i => i.key === k)?.sha256 === images.find(i => i.key === key)?.sha256)));
      card.classList.toggle('chosen', input.checked);
      card.querySelector('b').textContent = index >= 0 ? letter(index) : usedBy >= 0 ? '上次 ' + letter(usedBy) : '';
    }
  }
  root.onclick = event => {
    const button = event.target.closest('[data-vr-zoom]');
    if (!button || busy) return;
    const large = root.querySelector('.vr-list').classList.toggle('vr-large');
    button.setAttribute('aria-pressed', String(large));
    button.textContent = large ? '缩小参考图' : '放大参考图';
  };
  root.onchange = event => {
    const key = event.target.dataset.vrKey;
    if (!key || event.target.disabled || busy || !canSelect || !available) return;
    selected = event.target.checked ? [...selected, key] : selected.filter(k => k !== key);
    onChange();
  };
  async function load(group, token, signal) {
    images = [];
    selected = [];
    available = false;
    root.hidden = !group.people.length && !group.props.length;
    root.replaceChildren();
    if (root.hidden) return;
    root.textContent = '核对资产参考图…';
    try {
      const reply = await api.visualReferences(id, group.key, signal);
      if (signal.aborted || !root.isConnected) return;
      if (reply.key !== group.key || reply.token !== token) throw new Error('报告已更新，请返回重开。');
      images = reply.images;
      limit = reply.maximum;
      root.innerHTML = `<div class="vr-heading"><strong>资产参考图</strong>
        <span class="hint"><span data-vr-info></span>${reply.unavailable ? ` · ${reply.unavailable} 张不可读` : ''}</span>
        ${images.length ? '<button type="button" class="btn sm" data-vr-zoom aria-pressed="false">放大参考图</button>' : ''}</div>
        <div class="hint" data-vr-note></div><div class="vr-list">${images.map(ref =>
          `<label class="vr-card"><input type="checkbox" data-vr-key="${esc(ref.key)}" aria-label="${esc(caption(ref))}">
          <img alt="" src="data:image/jpeg;base64,${esc(ref.image)}">
          <span><b></b> ${esc(ref.name)}${ref.variant ? ' · ' + esc(ref.variant) : ''}
            <small>${esc(ref.purpose)}</small></span></label>`).join('')}</div>`;
      available = true;
      onChange();
    } catch (error) {
      if (!signal.aborted && root.isConnected) root.textContent = '参考图读取失败。' + error.message;
    }
  }
  return { sync, load, keys: () => [...selected] };
}
