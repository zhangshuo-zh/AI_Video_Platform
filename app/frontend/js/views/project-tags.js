import { escapeHtml } from '../util.js';

const MAX_TAGS = 10;
const MAX_TAG_LEN = 20;

// 标签的归一化与 services.clean_tags 同一条口径：去空白、去重、每个 20 字、最多 10 个。
// 前端先做一遍不是为了替服务端把关，而是让弹窗里写的东西和存下去的东西一致——
// 服务端超出会静默截掉，界面若原样显示"12 个标签"，就是在骗人。
export function normTags(raw) {
  const seen = [];
  let cut = false;
  raw.split(/[,，]/).map((t) => t.trim()).filter(Boolean).forEach((t) => {
    const tag = t.slice(0, MAX_TAG_LEN);
    if (tag !== t) cut = true;
    if (!seen.includes(tag)) seen.push(tag);
  });
  if (seen.length > MAX_TAGS) cut = true;
  return { tags: seen.slice(0, MAX_TAGS), cut };
}

// 标签一格最多摆两个，其余折叠成 +N。项目中心那列本来就窄，
// 七八个标签横着铺会把"内容"挤成两行，整张表的高度就不齐了。
export function tagCell(tags) {
  if (!tags.length) return '<span class="t-dim">—</span>';
  const shown = tags.slice(0, 2)
    .map((t) => `<span class="chip plain">${escapeHtml(t)}</span>`).join(' ');
  const rest = tags.length - 2;
  const more = rest > 0
    ? `<span class="chip gray" title="${escapeHtml(tags.slice(2).join('、'))}">+${rest}</span>` : '';
  return shown + (more ? ' ' + more : '');
}


// 筛选 chip 用真 button：span 挂个手型光标 Tab 停不住、Enter 也没反应，
// 行框都能键盘操作了，chip 不能说不通。外观还是 .chip 那套胶囊（见 CSS）
export function tagChips(tags, active) {
  return tags.map((t) => `
    <button type="button" class="chip ${t === active ? 'blue' : 'plain'}"
            aria-pressed="${t === active}" data-tag="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('');
}
