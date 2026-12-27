/**
 * 设定中心。世界观、人物关系和时间线共用 story-center 与创作来源。
 * 1) 项目级全局画风词缀库（正/负向提示词模板，供生成中心作业弹窗一键勾选注入）
 * 2) 剧本/分镜/资产设定矛盾检查与审阅面板（支持全库扫描与逐条采纳/忽略/重开）
 */
import { tabDraft, textDraft } from '../studio/drafts.js';
import { fieldError } from '../ui/form-feedback.js';
import { issueContext, mountStory, reviewQueue, storyLayout } from '../workspace/story-center.js';
import { affixTools, bindAffixTools } from '../workspace/affix-library.js';
import { storyData } from '../workspace/story-data.js';
import { sectionTabs } from '../ui/section-tabs.js';
import { preparation, localPosition } from '../workspace/preparation.js';
import { bindEvidence, evidencePane } from '../workspace/evidence.js';
import { api } from '../api.js';
import { MODULES } from '../modules.js';
import { currentSubTab } from '../navstate.js';
import { gotoEntry } from '../goto.js';
import { refreshView } from '../router.js';
import { store } from '../store.js';
import { bindRetryButtons, bindSubChips, subChipRow, confirmDanger, emptyBox, errorBox, escapeHtml, run } from '../util.js';

const TABS = MODULES.find(m => m.id === 'knowledge').subs;
const AFFIX_CATS = {
  general: '全局画风',
  lighting: '光影氛围',
  camera: '镜头摄影',
  quality: '画质质感',
  character: '角色专属',
};

const ISSUE_CATS = {
  character_conflict: '角色设定冲突',
  asset_missing_ref: '资产缺少参考图',
  dialogue_speaker: '台词说话人校验',
  prop_mismatch: '道具/资产未绑定',
  continuity: '场次衔接与时长',
};

const SEV_LABEL = {
  error: '严重',
  warning: '警告',
  info: '提示',
};

const STATUS_LABEL = {
  open: ['待处理', 'yellow'],
  adopted: ['已采纳', 'green'],
  ignored: ['已忽略', 'gray'],
};

let statusFilter = 'open';
let editingAffix = null;
// 同一账号和项目内切换页签保留未提交的词缀，离开后不把原项目的内容带入新项目。
let affixDraft = null;
let owner = null;

function affixCard(a, canWrite) {
  const catText = AFFIX_CATS[a.category] || a.category;
  return `<div class="kn-affix-card" data-affix-card="${a.id}" data-category="${escapeHtml(a.category)}">
    <div class="kn-card-top">
      <div class="kn-card-title">
        <span>${escapeHtml(a.name)}</span>
        <span class="chip gray">${escapeHtml(catText)}</span>
        ${a.is_default ? '<span class="chip blue">项目默认</span>' : ''}
      </div>
      ${canWrite ? `<div class="actions">
        <button class="btn sm" type="button" data-affix-toggle-default="${a.id}">
          ${editingAffix === a.id ? '在编辑区设置默认' : a.is_default ? '取消默认' : '设为默认'}
        </button>
        <button class="btn sm" type="button" data-affix-edit="${a.id}">编辑</button>
        <button class="btn sm danger" type="button" data-affix-del="${a.id}">删除</button>
      </div>` : ''}
    </div>
    ${a.positive ? `<div class="kn-prompt-line"><b>+</b> ${escapeHtml(a.positive)}</div>` : ''}
    ${a.negative ? `<div class="kn-prompt-line"><b>-</b> ${escapeHtml(a.negative)}</div>` : ''}
  </div>`;
}

function issueCard(item, canDocWrite) {
  const binding = /^shot_missing_asset:(\d+):(\d+)$/.exec(item.issue_key);
  const bindsShot = binding && item.source_type === 'shot' && Number(binding[1]) === item.source_id;
  const sevClass = ['error', 'warning', 'info'].includes(item.severity) ? item.severity : 'info';
  const sevText = SEV_LABEL[item.severity] || item.severity;
  const catText = ISSUE_CATS[item.category] || item.category;
  const [stLabel, stTone] = STATUS_LABEL[item.status] || [item.status, 'gray'];
  const typeLabel = { document: '文稿', shot: '镜头', asset: '资产' }[item.source_type];
  const srcText = item.source_type
    ? `${preparation() && typeLabel || item.source_type}${item.source_id ? ` #${item.source_id}` : ''}`
    : '';
  return `<div class="kn-issue-card" data-issue-id="${item.id}">
    <div class="kn-card-top">
      <div class="kn-card-title">
        <span class="kn-sev ${sevClass}">${escapeHtml(sevText)}</span>
        <span class="chip plain">${escapeHtml(catText)}</span>
        <span class="chip ${stTone}">${escapeHtml(stLabel)}</span>
        <span>${escapeHtml(item.title)}</span>
      </div>
      ${srcText ? `<span class="t-dim mono">${escapeHtml(srcText)}</span>` : ''}
    </div>
    <p class="t-desc">${escapeHtml(item.description)}</p>
    ${item.suggestion ? `<p class="hint">建议：${escapeHtml(item.suggestion)}</p>` : ''}
    ${item.resolved_at ? `<p class="hint">审阅记录：${escapeHtml(item.resolved_by_name || '系统成员')} · ${escapeHtml(item.resolved_at)}</p>` : ''}
    ${preparation() ? `<button type="button" class="btn sm" data-proof-for="${item.id}">核对来源</button>` : ''}
    ${item.historical ? '<span class="hint">旧版记录，仅供回看</span>' : ''}
    ${canDocWrite && !item.historical ? `<div class="actions">
      ${item.status === 'open'
        ? `<button class="btn sm primary" type="button" data-issue-resolve="${item.id}:adopt">${bindsShot ? '采纳并绑定资产 #' + binding[2] : '采纳'}</button>
           <button class="btn sm" type="button" data-issue-resolve="${item.id}:ignore">忽略</button>`
        : `${bindsShot && item.status === 'adopted' ? '<span class="hint">重新打开只恢复待处理状态，已绑定的资产会保留。</span>' : ''}
           <button class="btn sm" type="button" data-issue-resolve="${item.id}:reopen">重新打开</button>`}
    </div>` : ''}
  </div>`;
}

export default {
  async render({ signal } = {}) {
    const tab = currentSubTab('knowledge', TABS);
    const project = store.current;
    const nextOwner = `${store.user?.id}:${project?.id}`;
    if (nextOwner !== owner) {
      owner = nextOwner;
      statusFilter = 'open';
      editingAffix = affixDraft = null;
    }
    if (!project) {
      editingAffix = null;
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>世界观、角色关系、剧情事件、设定矛盾和画风词缀按项目独立保存。</p>
        <p><button class="btn primary" id="kn-topick" type="button">去项目中心选</button></p>
      </div></div></section>`;
    }

    const canAssetWrite = store.can('asset:write');
    const canDocWrite = store.can('doc:write');
    this._story = null;
    this._tab = tab;
    let story = null;
    let affixes = [];
    let issues = [];
    let err = null;
    try {
      if (tab === 0) affixes = await api.knowledgeAffixes(project.id, { signal });
      else {
        const status = tab !== 1 ? 'open' : statusFilter === 'all' ? '' : statusFilter;
        const links = tab > 1 || (preparation() && store.can('doc:read'));
        [issues, story] = await Promise.all([
          api.knowledgeConsistency(project.id, status, { signal }),
          links ? storyData(project.id,signal) : null,
        ]);
      }
    } catch (e) {
      err = e;
    }
    if (signal?.aborted || store.currentId !== project.id) return '';
    this._story = story;
    this._affixes = affixes;
    this._issues = issues;

    const editing = editingAffix
      ? affixes.find((a) => a.id === editingAffix) || null
      : null;
    if (tab === 0 && editingAffix && !editing && !err) editingAffix = affixDraft = null;
    const openCount = issues.filter((i) => i.status === 'open').length;

    return `<section class="view on${preparation() ? '' : ' lib-knowledge'}">
      <div class="page-head">
        <h1>设定中心</h1>
        ${preparation() ? sectionTabs('设定分类',TABS,tab,[2,3,4,1,0])
          : `<div class="row u-gap-6">${subChipRow(TABS, tab)}</div>`}
        <div class="right">
          ${err || tab > 1 ? '' : tab === 0 ? (affixes.length
            ? `<button class="btn sm" type="button" data-affix-jump>查找词缀 · ${affixes.length}</button>` : '')
            : `<span class="chip ${openCount ? 'yellow' : 'green'}">扫描记录 ${issues.length} 条</span>`}
          <a class="btn sm" href="${api.knowledgeNotebooklmBundleUrl(project.id)}" download title="导出项目全部角色、档案、画风词缀、分集分镜与剧本文档为单个 Markdown，直接拖入 NotebookLM Pro 做防吃书检索">导出设定包</a>
          ${tab === 1 && store.can('job:submit') ? '<button class="btn bridge sm" id="kn-agent-audit" title="前往智能体中心发起全项目设定与资产矛盾扫描">前往智能体扫描 <span class="bridge-arrow" aria-hidden="true">→</span></button>' : ''}
        </div>
      </div>
      ${err ? `<div class="card">${errorBox(TABS[tab], err)}</div>` : tab > 1 ? storyLayout(story,tab) : tab === 0 ? `<section class="kn-panel">
          <div class="kn-panel-head">
            <h2>全局画风词缀库</h2>
            <span class="hint">生成时点击「注入默认词缀」加入项目默认项，筛选仅影响本页。</span>
          </div>
          ${canAssetWrite ? `<form class="kn-form" id="kn-affix-form">
            <b>${editing ? '编辑词缀 · ' + escapeHtml(editing.name) : '新增画风词缀'}</b>
            <div class="kn-form-row">
              <input type="text" id="kn-affix-name" aria-label="词缀名称" maxlength="60" required
                     placeholder="名称，如海岸逆光"
                     value="${escapeHtml(editing?.name || '')}">
              <select id="kn-affix-cat" aria-label="词缀分类">
                ${Object.entries(AFFIX_CATS).map(([k, lbl]) => `
                  <option value="${k}" ${(editing?.category || 'general') === k ? 'selected' : ''}>${escapeHtml(lbl)}</option>
                `).join('')}
              </select>
            </div>
            <label class="kn-prompt-label" for="kn-affix-pos">正向提示词（正向、负向至少填写一项）</label>
            <textarea id="kn-affix-pos" aria-label="正向提示词" rows="2" maxlength="1500"
                      placeholder="例如 cel shading, vibrant sky, crisp lineart">${escapeHtml(editing?.positive || '')}</textarea>
            <label class="kn-prompt-label" for="kn-affix-neg">负向提示词</label>
            <textarea id="kn-affix-neg" aria-label="负向提示词（可选）" rows="2" maxlength="1500"
                      placeholder="例如 3d render, photorealistic, blurry">${escapeHtml(editing?.negative || '')}</textarea>
            <div class="kn-card-top">
              <label class="hint kn-check">
                <input type="checkbox" id="kn-affix-default" ${editing?.is_default ? 'checked' : ''}>
                设为项目默认，生成时可一键加入
              </label>
              <div class="actions">
                ${editing ? '<button class="btn sm" type="button" id="kn-affix-cancel">取消编辑</button>' : ''}
                <button class="btn sm primary" type="submit" id="kn-affix-save">
                  ${editing ? '保存修改' : '新增词缀'}
                </button>
              </div>
            </div>
          </form>` : '<p class="hint">只读视图：需 <code>asset:write</code> 权限才能增改词缀模板。</p>'}
          <div class="kn-collection">
            ${affixTools(affixes, AFFIX_CATS)}
            <div class="kn-affix-list">
              ${affixes.length
                ? affixes.map((a) => affixCard(a, canAssetWrite)).join('')
                : emptyBox('还没有画风词缀', '新增一条正向/负向画风模板后，可在生成中心弹窗一键注入。')}
            </div>
          </div>
        </section>` : `<section class="kn-panel">
          <div class="kn-panel-head">
            <h2>设定矛盾检查与审阅</h2>
            ${canDocWrite
              ? '<button class="btn sm primary" type="button" id="kn-scan-btn">在本页扫描矛盾</button>'
              : ''}
          </div>
          ${reviewQueue(story)}
          <div class="kn-filter-row">
            ${[
              ['open', '待处理'],
              ['adopted', '已采纳'],
              ['ignored', '已忽略'],
              ['all', '全部'],
            ].map(([key, label]) => `
              <button class="btn sm ${statusFilter === key ? 'primary' : ''}"
                      type="button" data-kn-filter="${key}" aria-pressed="${statusFilter === key}">${label}</button>
            `).join('')}
          </div>
          ${preparation() && issues.length ? '<div class="prep-pair">' : ''}
          <div class="kn-issue-list">
            ${issues.length
              ? issues.map((item) => issueCard(item, canDocWrite)).join('')
              : emptyBox(
                statusFilter === 'open' ? '当前没有待处理的扫描记录' : '该筛选下暂无记录',
                canDocWrite ? '点击上方「在本页扫描矛盾」，检查剧本说话人、分镜资产绑定与参考图缺口。'
                  : '具备文档编辑权限的成员可发起扫描。',
              )}
          </div>
          ${preparation() && issues.length ? evidencePane + '</div>' : ''}
        </section>`}
    </section>`;
  },

  mount(root, signal) {
    root.querySelector('#kn-topick')?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;
    const pid = store.current.id;
    const alive = () => !signal?.aborted && pid === store.currentId;
    const affixes = this._affixes;
    const issues = this._issues || [];
    bindEvidence(root, signal, issues, null, issueContext(root,this._tab === 1 && this._story,signal));
    bindAffixTools(root, affixes);
    bindSubChips(root, sub => gotoEntry({ module: 'knowledge', sub, project_id: pid }));
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    const toast = (text, kind = 'ok') => window.dispatchEvent(
      new CustomEvent('app:toast', { detail: { text, kind } }),
    );

    bindRetryButtons(root, refresh);
    mountStory(root,signal,this._story,this._tab,issues,id => {
      statusFilter = 'open';
      Object.assign(localPosition('issues'), {id,focus:true});
      gotoEntry({module:'knowledge',sub:1,project_id:pid});
    },refresh);

    const form = root.querySelector('#kn-affix-form');
    let text, submitting = false;
    // 卡片和表单均会写入整条词缀并重绘同一清单。重读完成前，旧卡片不能再提交。
    async function changeAffix(action) {
      if (submitting || !form || !alive() || !store.can('asset:write')) return;
      const controls = [...root.querySelectorAll(
        '#kn-affix-save, #kn-affix-cancel, [data-affix-card] button',
      )].filter(el => !el.disabled);
      submitting = true;
      try {
        controls.forEach(el => { el.disabled = true; });
        if (!await action() || !alive()) return;
        form.inert = true;
        await refreshView();
      } finally {
        submitting = false;
        form.inert = false;
        controls.forEach(el => { el.disabled = false; });
      }
    }
    function focusDefault() {
      const box = form.querySelector('#kn-affix-default');
      box.scrollIntoView({ block: 'center' });
      box.focus({ preventScroll: true });
    }
    if (form) {
      const fields = [...form.querySelectorAll('input,select,textarea')];
      const key = field => field.type === 'checkbox' ? 'checked' : 'value';
      for (const field of fields) {
        if (affixDraft && field.id in affixDraft) field[key(field)] = affixDraft[field.id];
      }
      const remember = () => {
        if (alive()) affixDraft = Object.fromEntries(fields.map(field => [field.id, field[key(field)]]));
      };
      const original = affixes.find(item => item.id === editingAffix);
      text = textDraft({
        box: tabDraft('affix', pid, editingAffix, original?.updated_at),
        fields: fields.filter(field => ['kn-affix-name','kn-affix-pos','kn-affix-neg'].includes(field.id)),
        host: form, signal, restored: remember,
      });
      form.addEventListener('input', remember);
      form.addEventListener('change', remember);
      const position = localPosition('affixes');
      if (position.edit && position.edit === editingAffix) {
        delete position.edit;
        form.scrollIntoView({ block: 'nearest' });
      }
    }
    root.querySelector('#kn-affix-cancel')?.addEventListener('click', () => changeAffix(() => {
      text?.close();
      editingAffix = affixDraft = null;
      return true;
    }));

    form?.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (submitting || !alive()) return;
      const name = root.querySelector('#kn-affix-name')?.value.trim() || '';
      const category = root.querySelector('#kn-affix-cat')?.value || 'general';
      const positive = root.querySelector('#kn-affix-pos')?.value.trim() || '';
      const negative = root.querySelector('#kn-affix-neg')?.value.trim() || '';
      const isDefault = Boolean(root.querySelector('#kn-affix-default')?.checked);
      if (!name) return fieldError(root.querySelector('#kn-affix-name'), '请填写词缀名称。');
      if (!positive && !negative) {
        return fieldError(root.querySelector('#kn-affix-pos'), '正向词缀与负向词缀至少填写一项。',
          null, [root.querySelector('#kn-affix-neg')]);
      }
      const payload = {
        name,
        category,
        positive,
        negative,
        is_default: isDefault,
        sort_order: affixes.find(a => a.id === editingAffix)?.sort_order ?? 0,
      };
      const editingId = editingAffix;
      const submitted = affixDraft;
      await changeAffix(async () => {
        const ok = await run(editingId ? '保存词缀' : '新增词缀', async () => {
          if (editingId) await api.updateKnowledgeAffix(pid, editingId, payload);
          else await api.createKnowledgeAffix(pid, payload);
        }, { btn: root.querySelector('#kn-affix-save') });
        if (!ok || !alive()) return false;
        if (submitted === affixDraft) {
          text?.clear();
          editingAffix = affixDraft = null;
        }
        toast(editingId ? '词缀已更新' : '词缀已创建');
        return true;
      });
    });

    root.querySelectorAll('[data-affix-edit]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (submitting || !alive()) return;
        const id = Number(btn.dataset.affixEdit);
        if (id === editingAffix) return form.querySelector('#kn-affix-name').focus();
        void changeAffix(() => {
          affixDraft = null;
          editingAffix = id;
          localPosition('affixes').edit = id;
          return true;
        });
      });
    });

    root.querySelectorAll('[data-affix-toggle-default]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.affixToggleDefault);
        const target = affixes.find((a) => a.id === id);
        if (!target || submitting || !alive()) return;
        if (id === editingAffix) return focusDefault();
        await changeAffix(() => run('切换默认词缀', () => api.updateKnowledgeAffix(pid, id, {
          name: target.name,
          category: target.category,
          positive: target.positive,
          negative: target.negative,
          is_default: !target.is_default,
          sort_order: target.sort_order || 0,
        }), { btn }));
      });
    });

    root.querySelectorAll('[data-affix-del]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.affixDel);
        if (!(await confirmDanger({
          title: '删除画风词缀',
          body: '删除后生成中心弹窗将不再展示该快捷词缀模板。',
          okText: '删除',
        })) || !alive()) return;
        await changeAffix(async () => {
          const ok = await run('删除词缀', () => api.deleteKnowledgeAffix(pid, id), { btn });
          if (!ok || !alive()) return false;
          if (editingAffix === id) editingAffix = affixDraft = null;
          toast('词缀已删除');
          return true;
        });
      });
    });

    root.querySelectorAll('[data-kn-filter]').forEach((btn) => {
      btn.addEventListener('click', () => {
        statusFilter = btn.dataset.knFilter || 'open';
        refresh();
      });
    });

    root.querySelector('#kn-scan-btn')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      let res = null;
      const ok = await run('在本页扫描矛盾', async () => {
        res = await api.scanKnowledgeConsistency(pid);
      }, { btn });
      if (!ok || !alive() || !res) return;
      toast(`扫描完成：新增 ${res.new_count} 条 · 重开 ${res.reopened_count} 条 · 待处理共 ${res.open_count} 条`);
      refresh();
    });

    root.querySelectorAll('[data-issue-resolve]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const [rawId, action] = String(btn.dataset.issueResolve || '').split(':');
        const id = Number(rawId);
        const item = issues.find(it => it.id === id);
        if (!item || !action || !alive() || !store.can('doc:write') || btn.disabled) return;
        const siblings = [...btn.parentElement.querySelectorAll('[data-issue-resolve]')].filter(el => el !== btn && !el.disabled);
        siblings.forEach(el => { el.disabled = true; });
        const ok = await run('更新审阅状态', () => api.resolveKnowledgeIssue(pid, id, action, item.evidence?.token), { btn });
        if (!ok) siblings.forEach(el => { el.disabled = false; });
        if (ok && alive()) {
          btn.disabled = true;
          toast(action === 'adopt' ? '已采纳' : action === 'ignore' ? '已忽略该提示' : '已重新打开');
          refresh();
        }
      });
    });
    root.querySelector('#kn-agent-audit')?.addEventListener('click', () => {
      const agentPrefill = {
        goal: '对当前项目执行设定与资产一致性矛盾扫描，并将新发现的矛盾项写入设定中心审阅列表。',
        episode_id: null,
      };
      gotoEntry({ module: 'agents', sub: 0, agentPrefill });
    });
  },
};
