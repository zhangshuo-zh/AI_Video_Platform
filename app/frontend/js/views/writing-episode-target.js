/** 在原稿导入和共用稿件的镜头候选里复用目标分集选择，提交前不建空集。 */
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml } from '../util.js';

export function episodeTarget(episodes, title = '') {
  const current = episodes.find(e => e.id === store.currentEpisodeId) || episodes[0];
  return {
    project: store.currentId,
    episodes: [...episodes],
    value: current ? String(current.id) : 'new',
    title: title.slice(0, 60),
    created: null,
  };
}

export function episodeTargetHtml(scope, target, { shared = false } = {}) {
  const selectId = scope === 'ex' ? 'ex-shot-ep' : 'nd-target-episode';
  const option = (value, title) => `<option value="${value}" ${target.value === String(value) ? 'selected' : ''}>${escapeHtml(title)}</option>`;
  return `<div class="manuscript-target" data-ep-target="${scope}">
    <label for="${selectId}">目标分集
      <select id="${selectId}">
        ${target.episodes.map(ep => option(ep.id, `第 ${ep.seq} 集 · ${ep.title}`)).join('')}
        ${option('new', '＋ 新建一集')}
        ${shared ? option('', '全项目共用') : ''}
      </select></label>
    <label for="${scope}-episode-title" ${target.value === 'new' ? '' : 'hidden'}>新集名称
      <input id="${scope}-episode-title" class="ctl" maxlength="60" value="${escapeHtml(target.title)}"
        placeholder="默认使用文档标题"></label>
    <small role="status" class="t-dim">${target.created ? `已新建第 ${target.created.seq} 集，重试将使用所选分集。` : ''}</small>
  </div>`;
}

export function bindEpisodeTarget(host, target) {
  const select = host.querySelector('select');
  const input = host.querySelector('input');
  select.onchange = () => {
    target.value = select.value;
    input.closest('label').hidden = target.value !== 'new';
  };
  input.oninput = () => { target.title = input.value; };
}

/** 先把新建结果绑定到原表单，再执行后续写入。后者失败时重试不会重复创建分集。 */
export async function resolveEpisode(target, title, active, repaint) {
  if (!active() || target.project !== store.currentId) return null;
  if (target.value !== 'new') return Number(target.value) || null;
  const name = (target.title.trim() || title.trim()).slice(0, 60);
  if (!name) throw new Error('请填写新集名称');
  const created = await api.createEpisode(target.project, name);
  if (!active() || target.project !== store.currentId) return null;
  target.created = created;
  target.episodes.push(created);
  target.value = String(created.id);
  store.updateEpisodes(target.project, [...store.episodes.filter(ep => ep.id !== created.id), created]);
  window.dispatchEvent(new CustomEvent('app:context'));
  repaint();
  return created.id;
}
