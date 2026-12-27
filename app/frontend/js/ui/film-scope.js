/** 合成与交付共用的分集选择。不会自动落到其他集。 */
import { escapeHtml as esc } from '../util.js';

export function episodePicker(episodes, eid) {
  return `<select class="ctl" data-fluid-picks data-film-episode aria-label="工作分集">
      ${!episodes.some(e=>e.id===eid)?'<option value="">请选择分集</option>':''}
      ${episodes.map(e=>`<option value="${e.id}" ${e.id===eid?'selected':''}>第 ${e.seq} 集${e.title ? ' · ' + esc(e.title) : ''}</option>`).join('')}</select>`;
}
