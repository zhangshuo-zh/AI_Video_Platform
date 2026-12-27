/** 词缀按连续的整组短语切换。比较时兼容两种逗号，写回时不重新排版用户原文。 */
import { escapeHtml as esc } from '../util.js';

function phrases(text) {
  return [...text.matchAll(/[^,，]+/g)].filter(m => m[0].trim())
    .map(m => ({ word: m[0].trim(), start: m.index, end: m.index + m[0].length }));
}

function locate(parts, words) {
  if (!words.length) return -1;
  return parts.findIndex((part, i) => part.word === words[0].word &&
    words.every((term, j) => parts[i + j]?.word === term.word));
}

function change(raw, text, words, add) {
  if (!words.length) return raw;
  const parts = phrases(raw);
  const at = locate(parts, words);
  if (at < 0) return add ? (raw ? raw + ', ' : '') + text : raw;
  if (add) return raw;
  const end = parts[at + words.length - 1].end;
  if (at > 0) return raw.slice(0, parts[at].start - 1) + raw.slice(end);
  return raw.slice(end + 1).trimStart();
}

export function bindAffixes(root, changed) {
  const bar = root.querySelector('#jm-affix-bar');
  const prompt = root.querySelector('#jm-prompt');
  const negative = () => root.querySelector('#jm-params [data-param="negative_prompt"]');
  let items = [];
  function sync() {
    if (!items.length) return;
    const neg = negative();
    const posParts = phrases(prompt.value);
    const negParts = phrases(neg?.value || '');
    let canDefault = false, skipped = false;
    for (const item of items) {
      const { pos, minus, button, affix } = item;
      const available = Boolean(pos.length || (minus.length && neg));
      const active = available && (!pos.length || locate(posParts, pos) >= 0)
        && (!minus.length || !neg || locate(negParts, minus) >= 0);
      button.disabled = !available;
      button.classList.toggle('on', active);
      button.setAttribute('aria-pressed', String(active));
      item.active = active;
      canDefault ||= available && affix.is_default;
      skipped ||= !!minus.length && !neg;
    }
    const apply = bar.querySelector('#jm-affix-apply-default');
    if (apply) apply.disabled = !canDefault;
    bar.querySelector('[data-affix-note]').textContent = skipped
      ? '当前模型没有负向提示框，只能加入正向内容。' : '';
  }

  function render(list) {
    bar.hidden = !list.length;
    bar.replaceChildren();
    items = [];
    if (!list.length) return;
    bar.innerHTML = '<span class="t-dim">画风词缀</span>'
      + list.map(a => `<button type="button" class="gen-affix-pill" data-affix-id="${Number(a.id)}"
          title="${esc([a.positive && '+ ' + a.positive, a.negative && '- ' + a.negative].filter(Boolean).join(' | '))}">
          ${a.is_default ? '★ ' : ''}${esc(a.name)}</button>`).join('')
      + (list.some(a => a.is_default)
        ? '<button type="button" class="btn xs" id="jm-affix-apply-default">注入默认词缀</button>' : '')
      + '<span class="hint" role="status" data-affix-note></span>';
    items = [...bar.querySelectorAll('[data-affix-id]')].map((button, i) => ({
      button, affix: list[i], pos: phrases(list[i].positive || ''), minus: phrases(list[i].negative || ''),
    }));
    sync();
  }

  bar.addEventListener('click', event => {
    const one = items.find(item => item.button.contains(event.target));
    if (!one && !event.target.closest('#jm-affix-apply-default')) return;
    sync();
    const neg = negative();
    let positive = prompt.value, negativeText = neg?.value || '';
    const add = !one?.active;
    for (const { affix, pos, minus } of one ? [one] : items.filter(item => item.affix.is_default)) {
      positive = change(positive, affix.positive?.trim(), pos, add);
      if (neg) negativeText = change(negativeText, affix.negative?.trim(), minus, add);
    }
    if (positive === prompt.value && negativeText === (neg?.value || '')) return;
    if ((prompt.maxLength >= 0 && positive.length > prompt.maxLength)
      || (neg && neg.maxLength >= 0 && negativeText.length > neg.maxLength)) {
      bar.querySelector('[data-affix-note]').textContent = '加入后将超过字数上限，已保留原文，请先精简提示词。';
      return;
    }
    prompt.value = positive;
    if (neg) neg.value = negativeText;
    sync();
    changed();
  });
  return { render, sync };
}
