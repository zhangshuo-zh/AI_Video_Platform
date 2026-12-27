import { api } from '../api.js';
import { store } from '../store.js';
import { normTags } from '../views/project-tags.js';
import { escapeHtml } from '../util.js';

export const accountMatches = (person, term) => !term ||
  [person.username, person.display_name].some(text => text?.toLowerCase().includes(term));

/** 协作人只在本次新建有效。筛选只改变可见性，已勾选的人仍在提交范围内。 */
export function bindProjectCreate(modal, signal) {
  const get = sel => modal.querySelector(sel);
  const list = get('#np-members');
  const filter = get('#np-find');
  const chosen = get('#np-chosen');
  const submit = get('#np-create');
  const name = get('#np-name');
  const tags = get('#np-tags');
  let candidates = [];
  let read;
  const cancel = () => { read?.abort(); read = null; };
  signal.addEventListener('abort', cancel, { once: true });

  function preview() {
    const duplicate = store.projects.find(p => p.name === name.value.trim());
    const hint = get('#np-duplicate');
    hint.hidden = !duplicate;
    hint.textContent = duplicate ? `已有同名项目 #${duplicate.id}，继续会另建一个。` : '';
    const clean = normTags(tags.value);
    get('#np-tag-hint').textContent = clean.cut
      ? `只保留前 10 个标签，每个最多 20 字。将保存 ${clean.tags.join('、')}`
      : `${clean.tags.length} / 10 个，每个最多 20 字，自动去重`;
  }
  function find() {
    const term = filter.value.trim().toLowerCase().replace(/^@/, '');
    let count = 0;
    list.querySelectorAll('label').forEach((row, i) => {
      row.hidden = !accountMatches(candidates[i], term);
      if (!row.hidden) count++;
    });
    const matched = list.querySelector('[data-none]');
    if (matched) matched.hidden = !!count;
  }

  // 以勾选框为唯一来源。搜索只隐藏候选项，不能隐藏实际要邀请的账号。
  function showChosen() {
    const selected = [...list.querySelectorAll('input:checked')];
    const count = selected.length;
    get('#np-count').textContent = `已选 ${count} 人`;
    submit.textContent = count ? `创建并邀请 ${count} 人` : '新建项目';
    chosen.hidden = !count;
    chosen.replaceChildren(...selected.map((input, index) => {
      const button = document.createElement('button');
      button.type = 'button';
      const label = input.closest('label').textContent.trim();
      button.textContent = label + ' ×';
      button.setAttribute('aria-label', '取消邀请 ' + label);
      button.onclick = () => {
        if (submit.disabled || !button.isConnected) return;
        input.checked = false;
        showChosen();
        (chosen.children[index] || chosen.lastElementChild || filter).focus();
      };
      return button;
    }));
  }
  async function load() {
    cancel();
    const request = read = new AbortController();
    candidates = [];
    filter.hidden = true;
    filter.value = '';
    list.innerHTML = '<span class="t-dim">读取中…</span>';
    showChosen();
    preview();
    try {
      const rows = await api.memberCandidates({ signal: request.signal });
      if (request.signal.aborted || !list.isConnected) return;
      candidates = rows;
      filter.hidden = !rows.length;
      list.innerHTML = rows.length ? rows.map(c => `<label class="chk">
          <input type="checkbox" data-np-member="${c.user_id}">
          <span>${escapeHtml(c.display_name || c.username)} <small>@${escapeHtml(c.username)}</small></span>
        </label>`).join('') + '<span data-none hidden>没有匹配的账号</span>'
        : '<span class="t-dim">没有可邀请的账号</span>';
    } catch (err) {
      if (request.signal.aborted || !list.isConnected) return;
      list.innerHTML = `<span class="t-bad">${escapeHtml(err.message)}</span>
        <button class="btn sm" type="button">重试读取</button>`;
      list.querySelector('button').onclick = load;
    }
  }
  filter.addEventListener('input', find);
  list.addEventListener('change', showChosen);
  for (const input of [name, tags]) input.addEventListener('input', preview);
  return { load, cancel, preview };
}
