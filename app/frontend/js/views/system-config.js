import { mountParameterLocator } from '../ui/parameter-locator.js';
import { gotoEntry } from '../goto.js';
import usersPanel from './system-users.js';
import rolesPanel from './system-roles.js';
import runtimePanel from './system-runtime.js';
import { getSub } from '../navstate.js';
import { bindSubChips, subChipRow } from '../util.js';

import { backupPanel, operationsPanel } from './system-maintenance.js';
import { settingsLinks, bindSettingsLinks } from '../workspace/settings-links.js';

// 前三个下标由历史书签和跨页定位使用，新增入口只在末尾追加。
const SUBS = ['用户管理', '角色管理', '参数管理', '备份恢复', '操作日志'];
const panels = [usersPanel, rolesPanel, runtimePanel, backupPanel, operationsPanel];

export default {
  async render({ signal } = {}) {
    const sub = getSub('system-config') ?? 0;
    const panel = panels[sub];
    const body = await panel.render({ signal });
    return `<section class="view on ops-settings ss-page" data-section="${sub}">
      <div class="page-head">
        <h1>系统设置</h1>
        <button type="button" class="btn sm ss-jump" aria-expanded="false" aria-controls="ss-links">关联工作区</button>
        ${settingsLinks()}
        <div class="right">${subChipRow(SUBS, sub)}</div>
      </div>
      ${body}
    </section>`;
  },

  mount(root, signal) {
    bindSubChips(root, sub => gotoEntry({ module: 'system-config', sub }));
    const sub = getSub('system-config') ?? 0;
    bindSettingsLinks(root, signal, sub);
    const jump = root.querySelector('.ss-jump');
    jump.onclick = () => jump.setAttribute('aria-expanded', String(jump.getAttribute('aria-expanded') !== 'true'));
    root.querySelectorAll('.page-head .sub-chip').forEach((el, i) => {
      el.setAttribute('aria-label', SUBS[i]);
      el.dataset.shortLabel = ['用户', '角色', '参数', '备份', '日志'][i];
    });
    const panel = panels[sub];
    if (sub === 2) mountParameterLocator(root, signal);
    return panel.mount?.(root, signal);
  },
};
