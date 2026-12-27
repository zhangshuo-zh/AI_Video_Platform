import { tabDraft, textDraft } from '../studio/drafts.js';
import { api } from '../api.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { bindModalDismiss, confirmDanger, escapeHtml as esc, openModal } from '../util.js';
import { observeSearch } from '../ui/collection.js';
import { episodeLabel, shotLabel, sources, titles } from './story-data.js';

const options = (rows, name, selected) => rows.map(r =>
  `<option value="${r.id}" ${r.id === selected ? 'selected' : ''}>${esc(name(r))}</option>`).join('');

export function editStory(host, data, row, alive, done, trigger, signal) {
  const {kind, id, asset_ids:ids = []} = row;
  const relation = kind === 'relation';
  const event = kind === 'event';
  const endpoints = relation ? ids.slice(0,2) : [];
  const extras = ids.slice(relation ? 2 : 0);
  const listed = data.assets.slice().sort((a,b) => Number(extras.includes(b.id)) - Number(extras.includes(a.id)));
  const person = a => a.name + ' · ' + (a.project_id == null ? '全局' : '项目') + ' #' + a.id;
  host.innerHTML = `<form class="modal-box wide" role="dialog" aria-modal="true" aria-labelledby="story-editor-title">
    <div class="modal-head neutral" id="story-editor-title">${id ? '编辑' : '新增'}${titles[kind]}</div>
    <div class="modal-body">
      ${row.warnings?.length ? `<p class="bar warn">${esc(row.warnings.join(' · '))}。保存将采用当前来源，失效的关联会移除。</p>
        <label class="st-review"><input type="checkbox" required>我已核对更新或缺失的来源</label>` : ''}
      <div class="st-fields">
      ${relation ? ['关系起点','关系终点'].map((name,i) =>
        `<label>${name}<select class="ctl" name="person${i}" required><option value="">选择角色</option>${options(data.people,person,endpoints[i])}</select></label>`).join('') : ''}
      <label class="st-full">${relation ? '关系名称（从起点指向终点）' : '标题'}
        <input class="ctl" name="title" required maxlength="120" value="${esc(row.title || '')}" placeholder="${relation ? '例如 师父、盟友、保护者' : event ? '发生了什么' : '例如 潮汐法则'}"></label>
      ${event ? `<label>剧情顺序<input class="ctl" type="number" name="story_order" value="${row.story_order ?? 10}" required min="0" max="999999"></label>
        <label>时间标记<input class="ctl" name="time_label" value="${esc(row.time_label || '')}" maxlength="80" placeholder="例如 三年前 · 雨夜"></label>` : ''}
      <label class="st-full">设定内容<textarea class="ctl" rows="3" name="body" maxlength="6000" placeholder="记录规则、动机或前因后果">${esc(row.body || '')}</textarea></label>
      ${kind === 'world' ? '' : `<label class="st-full">关联世界观<select class="ctl" name="rule_id"><option value="">不关联</option>${options(data.rules, r => r.title, row.rule_id)}</select></label>`}
      <label>分集<select class="ctl" name="episode_id"><option value="">全项目</option>${options(data.episodes,episodeLabel,row.episode_id)}</select></label>
      <label>来源文稿<select class="ctl" name="document_id"></select></label>
      <label class="st-full">来源分镜<select class="ctl" name="shot_id"></select></label>
      <div class="st-full">
        <div class="prep-line"><b>${relation ? '其他关联资产' : '关联资产'}</b><span class="hint" data-count></span>
          <input type="search" class="ctl sm" data-search aria-label="筛选关联资产" placeholder="搜索角色、场景或道具"></div>
        <div class="st-choices">${listed.map(a => `<label><input type="checkbox" name="asset" value="${a.id}" ${extras.includes(a.id) ? 'checked' : ''}>
          ${esc(a.name)} · ${ASSET_KIND_LABELS[a.kind]}${a.project_id == null ? ' · 全局' : ''}</label>`).join('') || '<span class="hint">暂无可选资产</span>'}</div>
      </div>
      <label class="st-full">剧情疑点<input class="ctl" name="concern" maxlength="600" placeholder="填入疑点后会出现在矛盾审阅，解决后清空" value="${esc(row.concern || '')}"></label>
      </div>
    </div>
    <div class="modal-actions"><span class="modal-err" role="alert"></span>
      <button type="button" class="btn" data-cancel>取消</button>
      <button type="submit" class="btn primary">保存${titles[kind]}</button>
    </div></form>`;
  const f = host.querySelector('form');
  const find = s => f.querySelector(s);
  const field = key => f.elements.namedItem(key);
  const num = key => Number(field(key)?.value) || null;
  const error = find('[role=alert]');
  const filter = () => {
    const ep = num('episode_id');
    const doc = num('document_id') || row.document_id;
    const shot = num('shot_id') || row.shot_id;
    field('document_id').innerHTML = '<option value="">不关联</option>' + options(data.documents.filter(d => !d.episode_id || d.episode_id === ep),
      d => d.title + (d.episode_id ? '' : ' · 全项目'), doc);
    field('shot_id').innerHTML = '<option value="">' + (ep ? '不关联' : '先选分集') + '</option>' +
      options(data.shots.filter(s => s.episode_id === ep), shotLabel, shot);
    field('shot_id').disabled = !ep;
  };
  field('episode_id').onchange = filter;
  filter();
  const choices = [...f.querySelectorAll('[name=asset]')];
  function sync() {
    const term = find('[data-search]').value.trim().toLowerCase();
    const people = [num('person0'), num('person1')];
    for (const el of choices) {
      el.disabled = people.includes(Number(el.value));
      el.parentElement.hidden = el.disabled || !el.parentElement.textContent.toLowerCase().includes(term);
    }
    find('[data-count]').textContent = '已选 ' + choices.filter(a => a.checked && !a.disabled).length;
  }
  observeSearch(find('[data-search]'), sync);
  f.onchange = sync;
  sync();
  let saving = false, dirty = false;
  const draft = textDraft({
    box: tabDraft('story', data.pid, kind, id, row.revision, row.shot_id),
    fields: ['title','time_label','story_order','body'].map(field), host: find('.modal-body'), signal,
    restored: () => { dirty = true; },
  });
  f.oninput = e => { if (!e.target.matches('[data-search]')) dirty = true; };
  const close = async () => {
    if (saving || !alive()) return;
    if (dirty && !await confirmDanger({title:'放弃修改', body:'这次设定修改还没有保存。', okText:'放弃修改'})) return;
    if (dirty) draft.clear();
    else draft.dispose();
    host.hidden = true;
  };
  bindModalDismiss(host, close);
  find('[data-cancel]').onclick = close;
  f.onsubmit = async e => {
    e.preventDefault();
    if (saving || !alive()) return;
    sync();
    const values = new FormData(f);
    const people = relation ? [num('person0'), num('person1')] : [];
    const asset_ids = [...people, ...values.getAll('asset').map(Number)];
    const payload = { kind, title:field('title').value.trim(), body:field('body').value.trim(),
      concern:field('concern').value.trim(), asset_ids, rule_id:num('rule_id'),
      episode_id:num('episode_id'), shot_id:num('shot_id'), document_id:num('document_id'),
      ...(id && {expected_revision:row.revision}),
      ...(event && {story_order:num('story_order') || 0, time_label:field('time_label').value.trim()}) };
    if (!payload.title) { error.textContent = '请输入标题'; return; }
    if (relation && people[0] === people[1]) { error.textContent = '请选择两名不同的角色'; return; }
    if (asset_ids.length > 64) { error.textContent = '最多关联 64 项资产'; return; }
    payload.basis = sources(data, payload);
    error.textContent = '';
    saving = true;
    find('[type=submit]').disabled = true;
    find('.modal-body').inert = true;
    try {
      const saved = id ? await api.updateStory(data.pid,id,payload) : await api.createStory(data.pid,payload);
      draft.clear();
      if (alive()) { host.hidden = true; done(saved); }
    } catch (err) {
      if (alive()) error.textContent = err.message || '保存失败，请重试';
    } finally {
      saving = false;
      find('[type=submit]').disabled = false;
      find('.modal-body').inert = false;
    }
  };
  openModal(host, field('title'), trigger);
}
