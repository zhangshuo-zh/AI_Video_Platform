/**
 * 音频中心（W15）：台词、旁白、音乐、口型、音效的素材台账。
 *
 * 这里不建第二条队列：每条素材按「送进队列」后仍落一条 Job，
 * 由生成中心那一个 worker 跑；这一页只负责关联到集与镜头、把产物路径收回。
 * 真实 VoxCPM2 / ACE-Step 运行时不在本机时，提交会明确说缺什么，不假装出音频。
 */
import { fromAudio } from '../workspace/audio-links.js';
import { shelf } from '../studio/memory.js';
import { fieldError } from '../ui/form-feedback.js';
import { sectionTabs } from '../ui/section-tabs.js';
import { clipUrl, exclusiveAudio } from '../ui/audio-playback.js';
import { localPosition, preparation } from '../workspace/preparation.js';
import { audioWorkspace, bindAudioWorkspace, clipCard, deskModel } from '../workspace/audio-desk.js';
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { audioShotFor, currentSubTab, getParam } from '../navstate.js';
import { store } from '../store.js';
import { bindRetryButtons, bindSubChips, confirmDanger, escapeHtml, errorBox, run, subChipRow, withBusy } from '../util.js';
import { bindAudioEdit } from './audio-edit.js';
import { audioSelectors, bindAudioTarget, readAudioTarget } from './audio-target.js';
import { jobLabel } from '../validation.js';

const TABS = [
  { key: 'voice', label: '配音管理', kinds: ['dialogue', 'narration'],
    hint: '台词与旁白。台词挂到镜头，旁白可以只挂到集。' },
  { key: 'music', label: '音乐管理', kinds: ['music'],
    hint: '填写曲目说明后可直接导入音频，也可以先登记，稍后补传。' },
  { key: 'viseme', label: '口型对齐', kinds: ['dialogue'],
    hint: '使用已入混的台词和对应镜头画面。提交时由服务端核对实际取用的文件。' },
  { key: 'sfx', label: '音效管理', kinds: ['sfx'],
    hint: '可导入录音。整集环境音不挂镜头，动作音效选对应镜头。' },
];
const KIND_LABEL = { dialogue: '台词', narration: '旁白', music: '音乐', sfx: '音效' };
let audioNotice = '';   // 提交失败的原话留在页面上，不弹 alert 挡住下一次操作
let audioNoticeKey = '';
let renderedClips = [];
let workspace;
// 页签下标统一走 `currentSubTab`：地址里出现越界的 sub 时按第 0 个渲染，
// 提示条也落在同一个下标上，否则一边算 3、一边算 0，话刚写上去就被自己清掉。
const noticeKeyOf = () => [store.user?.id, store.currentId, store.currentEpisodeId, currentSubTab('audio', TABS)].join(':');
const layout = () => shelf('audio-layout', [store.user?.id, store.currentId, preparation()], { tab: true });
const STATUS = {
  draft: ['草稿', 'gray'], queued: ['排队中', 'blue'],
  ready: ['已就绪', 'green'], failed: ['失败', 'red'],
};

export default {
  async render({ signal } = {}) {
    const project = store.current;
    if (!project) {
      audioNotice = ''; audioNoticeKey = '';
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>音频素材按项目与集组织；去项目中心选一个再回来。</p>
        <p><button class="btn primary" id="audio-topick">去项目中心选</button></p>
      </div></div></section>`;
    }
    const tab = currentSubTab('audio', TABS);
    const canWrite = store.can('audio:write');
    const canSubmit = canWrite && store.can('job:submit');
    const [audioCaps, selection, ledger] = await Promise.all([
      api.audioCapabilities().catch(() => null),
      readAudioTarget(project.id, canWrite, signal, tab === 2 && store.can('job:read')).catch(error => ({ episodes: [], error })),
      api.audioClips(project.id).then(clips => ({ clips }), error => ({ clips: [], error })),
    ]);
    if (signal?.aborted) return '';
    const capOf = (code) => audioCaps?.rows?.find(r => r.code === code);
    const { episodes, episode, shots } = selection;
    let deskError;
    const info = TABS[tab];
    const canChoose = episode && store.can('doc:read');
    const preferDesk = layout().read() ?? preparation();
    let desk;
    if (canChoose && preferDesk && !selection.error && !ledger.error) {
      try {
        desk = await api.audioDesk(project.id,episode.id,signal);
      } catch (error) { deskError=error; }
    }
    if (signal?.aborted) return '';
    // 刷新拉取时间线期间，旧页仍然可以切镜。控件和草稿必须使用同一定位。
    selection.shot = audioShotFor(project.id,episode?.id);
    workspace = desk && deskModel({selection,ledger,desk,tab,info,canWrite,canSubmit});
    if (desk && !workspace) deskError = new Error('素材刚刚发生变化，请刷新时间线。');
    const key = noticeKeyOf();
    if (audioNoticeKey !== key) { audioNotice = ''; audioNoticeKey = ''; }
    const subRow = subChipRow(TABS.map((t) => t.label), tab);
    // 本集优先，台词按镜序和登记顺序排列。保留跨集素材的项目视图。
    const mine = ledger.clips.filter(c => info.kinds.includes(c.kind)).sort((a, b) =>
      Number(b.episode_id === episode?.id) - Number(a.episode_id === episode?.id)
      || a.episode_seq - b.episode_seq || a.shot_seq - b.shot_seq || a.id - b.id);
    const current = mine.filter(c => c.episode_id === episode?.id);
    const ready = current.filter(c => c.status === 'ready').length;
    renderedClips = mine;
    const pending = current.filter(c => ['draft', 'failed'].includes(c.status)).length;
    const counts = ledger.error ? '素材读取失败，请重试' : `${shots?.length || 0} 镜 · 已有待配音 ${pending} 条`;

    const loadMetadata = new Set(current.slice(0, 12).map(c => c.id));
    const byShot = new Map(shots?.map(s => [s.id, s]));
    // 作业摘要只能说明有可预览的素材，最终工作版、源变更与文件完整性均由后端核对。
    function alignment(c) {
      const shot = c.episode_id === episode?.id && byShot.get(c.shot_id);
      const preview = shot?.job_summary?.preview;
      const picture = !c.shot_id ? '待关联镜头' : !shot ? '待核对'
        : shot.source_stale ? '源已变，需核对'
        : preview?.capability === 'video' ? '有视频样片'
        : shot.first_frame_image ? '有首帧参考' : preview?.capability === 'image' ? '有图片样片'
        : shot.job_summary?.total === 0 ? '待补画面' : '待核对';
      return `<div class="finish-align">
        <span>音频 · ${!clipUrl(c) ? '待配音' : c.mix_enabled ? '已入混' : '备选，未入混'}</span>
        <span>画面 · ${picture}</span>
        ${c.visemes.length ? `口型 · ${c.visemes.length} 段` : '口型 · 未生成'}</div>`;
    }
    const renderRow = (c, card=false) => {
      const [label, tone] = STATUS[c.status] || [c.status, 'gray'];
      const where = [c.episode_title ? `第 ${c.episode_seq} 集` : '未挂集',
                     c.shot_id ? `第 ${c.shot_seq} 镜` : tab === 3 && c.episode_id ? '整集环境音' : null].filter(Boolean).join(' · ');
      const audioSrc = (!c.job_id || store.can('job:read')) && clipUrl(c);
      const status = `<span class="chip ${tone}">${escapeHtml(label)}</span>
          ${c.job_id ? `<span class="t-desc">作业 #${c.job_id}${c.job_status ? ' · ' + escapeHtml(jobLabel(c.job_status)) : ''}</span>` : (c.path ? '<span class="t-desc">外部导入</span>' : '')}
          ${c.job_error ? `<span class="t-desc t-bad">${escapeHtml(c.job_error)}</span>` : ''}`;
      const actions = `${(() => {
            if (!canWrite || (c.status !== 'draft' && c.status !== 'failed')) return '';
            const cap = capOf(c.kind);
            const uploadBtn = `<label class="btn sm" title="上传外部生成的 MP3 / WAV / OGG / FLAC / M4A（如 Google Lyria BGM 或外部配音）"><span>⬆ 导入音频</span><input type="file" data-audio-upload="${c.id}" accept=".mp3,.wav,.ogg,.flac,.m4a,audio/*" hidden></label>`;
            // 服务端说不能提交，按钮就只能是灰的并且写着为什么——
            // 让人点一次拿一次 422，等于把状态透明化又退回成猜谜
            const edit = `<button type="button" class="btn sm" data-audio-edit="${c.id}">编辑</button>`;
            if (!canSubmit) return `${edit} ${uploadBtn}`;
            return `${edit} ${uploadBtn} ` + (!cap?.can_submit
              ? `<button class="btn sm" disabled title="${escapeHtml(cap?.why || '生成能力读取失败，请重试')}">${cap?'送进队列（未接线）':'能力待确认'}</button>`
              : `<button class="btn sm primary" data-audio-submit="${c.id}">送进队列</button>`);
          })()}
          ${(tab === 0 || tab === 2) && canSubmit && c.status === 'ready' && c.mix_enabled && c.kind==='dialogue'
            ? (c.shot_id
              ? `<button class="btn sm" data-audio-lipsync="${c.id}">${workspace?'生成音画合成':'生成对口型'}</button>`
              : (tab === 2 ? '<button class="btn sm" disabled title="需先关联到具体分镜才能生成对口型">生成对口型</button>' : ''))
            : ''}
          ${!card && tab === 2 && c.shot_id && c.episode_id && store.can('project:read') ? `<button class="btn sm" type="button" data-lip-shot="${c.shot_id}" data-ep="${c.episode_id}">查看镜头 →</button>` : ''}
          ${canWrite ? `<button class="btn sm danger" data-audio-del="${c.id}">删除</button>` : ''}`;
      if (card) return clipCard(c, workspace, status, actions);
      return `<tr data-au-row="${c.id}">
        <td><b>${escapeHtml(c.speaker || KIND_LABEL[c.kind] || c.kind)}</b>
          <span class="t-desc">${escapeHtml(where)}</span></td>
        <td><div class="audio-text">${escapeHtml(c.text)}</div>
          ${c.notes ? `<span class="t-desc">${escapeHtml(c.notes)}</span>` : ''}</td>
        <td>${status}${c.job_id && store.can('job:read') ? `<button type="button" class="btn sm" data-au-job="${c.job_id}" data-au-record="${c.id}">查看作业</button>` : ''}</td>
        <td>${tab === 2 ? alignment(c)
          : (audioSrc ? `<audio controls preload="${loadMetadata.has(c.id) ? 'metadata' : 'none'}" aria-label="${escapeHtml(where + ' ' + (c.speaker || KIND_LABEL[c.kind]))}" style="height:30px;max-width:230px"
              src="${escapeHtml(audioSrc)}"></audio>`
            : '<span class="t-dim">—</span>')}</td>
        <td class="r">
          ${actions}
        </td>
      </tr>`;
    };

    const table = items => `<div class="table-wrap"><table data-records="audio">
          <thead><tr><th>素材</th><th>文本</th><th>状态</th>
            <th>${tab === 2 ? '对齐准备' : '产物'}</th><th class="r"></th></tr></thead>
          <tbody>${items.map(c=>renderRow(c)).join('')}</tbody></table></div>`;
    const add = '<button class="btn sm primary" id="audio-add" disabled>登记素材</button>';
    const form = `${canWrite && episodes.length ? `
        <div class="card-body audio-new">
          <div class="finish-caption"><b>${['单条登记','登记曲目','补录台词','登记音效'][tab]}</b>
            ${tab === 3 ? '<span class="chip plain" id="audio-scope" role="status"></span>' : ''}
            <span data-au-hint></span><span data-draft-state role="status">仅保存草稿</span></div>
          <div class="row" data-fluid-picks style="gap:8px;flex-wrap:wrap">
            <select id="audio-kind" aria-label="素材类型" class="ctl sm" style="width:auto">
              ${info.kinds.map((k) => `<option value="${k}">${KIND_LABEL[k]}</option>`).join('')}
            </select>
            ${audioSelectors(selection)}
            <input id="audio-speaker" aria-label="说话人或素材名称" class="ctl sm" maxlength="80"
                   placeholder="${[1,3].includes(tab)?'素材名称':'说话人（旁白可空）'}" style="width:150px">
            <textarea id="audio-text" rows="1" aria-required="true" aria-label="台词或素材描述" class="ctl sm" maxlength="4000"
                   placeholder="${[1,3].includes(tab)?'音乐或音效描述':'输入台词或旁白'}（必填）" style="flex:1;min-width:220px"></textarea>
            ${[1,3].includes(tab) ? `<div class="audio-add-actions">${add}
              <button type="button" class="btn sm" id="audio-add-file" disabled>登记并导入音频</button>
              <input id="audio-add-file-input" type="file" accept=".mp3,.wav,.ogg,.flac,.m4a" hidden>
            </div>` : add}
          </div>
          <p class="hint" ${workspace?'hidden':''} style="text-align:left;margin:8px 0 0">
            ${tab === 1 ? '导入音频支持 MP3、WAV、OGG、FLAC、M4A。' : '登记后可编辑草稿或导入音频。'}${canSubmit ? '送进队列才会调用生成服务。' : ''}
          </p>
          ${tab === 0 && canSubmit ? `<div class="audio-batch-bar">
            <b>整集配音</b>
            <button class="btn sm" id="audio-batch-tts" type="button" disabled ${ledger.error ? 'data-unavailable' : ''}>
              ${episode ? `为第 ${episode.seq} 集配音` : '按角色音色批量配音'}
            </button>
            <label class="cp-check-opt"><input type="checkbox" id="audio-batch-submit" ${audioCaps ? '' : 'data-unavailable'}> 建单后自动送进队列</label>
            <span class="hint" id="audio-batch-preview" role="status" data-counts="${counts}"></span>
          </div>` : ''}
        </div>` : ''}`;
    const others=mine.filter(c=>c.episode_id!==episode?.id);
    const deck=workspace ? audioWorkspace(workspace,form,workspace.selected.map(c=>renderRow(c,true)).join(''),
      others.length?`<details class="card au-other"><summary>其他分集与未挂集 · ${others.length} 条</summary>${table(others)}</details>`:'') : '';
    return `<section class="view on ${workspace?'au-desk':''}" data-audio-project="${project.id}" data-audio-episode="${episode?.id || ''}">
      <div class="page-head">
        <h1>音频中心</h1>
        ${workspace ? sectionTabs('音频分类',TABS.map(t=>t.label),tab) : `<p>${episode && !ledger.error ? `第 ${episode.seq} 集 · ${info.label} · ${ready} / ${current.length} 条已就绪`
          : '按分集和镜头管理声音素材'}</p>`}
        <div class="right">
          ${canChoose ? `<button class="btn sm" type="button" data-au-layout aria-label="${preferDesk?'切换到素材列表':'切换到音频工作区'}">${preferDesk?'素材列表':'音频工作区'}</button>` : ''}
          ${store.can('job:submit')
          ? '<button class="btn bridge sm" id="au-agent-audit" disabled title="带着当前集前往智能体中心巡检台词与配音缺口"><span class="au-audit-prefix">智能体</span>查配音缺口 <span class="bridge-arrow" aria-hidden="true">→</span></button>'
          : ''}
          ${episode && store.can('job:read') ? '<button class="btn sm" type="button" id="audio-compose" disabled>去本集成片 →</button>' : ''}
        </div>
      </div>
      ${workspace ? '' : `<nav aria-label="音频分类"  class="audio-tabs row u-wrap u-gap-8 u-mb-12">${subRow}</nav>`}
      ${deskError?`<div class="card">${errorBox('多轨时间线',deskError)}</div>`:''}
      ${selection.error ? `<div class="card">${errorBox(episodes.length ? '本集镜头' : '分集', selection.error)}</div>` : ''}
      ${ledger.error ? `<div class="card">${errorBox('音频素材', ledger.error)}</div>` : ''}
      ${audioNotice ? `<div class="card"><div class="bar bad">${escapeHtml(audioNotice)}</div></div>` : ''}
      ${deck}
      ${audioCaps ? `<details class="card audio-cap-panel">
        <summary>生成能力 · ${audioCaps.rows.filter(r => r.can_submit).length} / ${audioCaps.rows.length} 可提交
          <span class="hint">${canWrite ? '也可以直接导入本地录音或配乐' : '展开查看引擎状态'}</span></summary>
        <p class="hint">${escapeHtml(audioCaps.note || '')}</p>
        <!-- 能力一览用专用网格，不用通用 kv-grid。
             通用那条是 auto-fit + minmax(230px,1fr)：1184px 宽时算出 4 列，
             而这里有 **5 项**能力 ⇒ 第 5 项（口型同步）孤零零折到第二行左侧，
             看着像漏了一项；同时列宽被内容撑得四列不等、文字被截成「音…」。
             这里直接按"几项就几列"排，窄屏再退回两列/一列。 -->
        <div class="card-body"><div class="audio-caps">
          ${audioCaps.rows.map((r) => `<div class="audio-cap">
            <div class="audio-cap-h">
              <b>${escapeHtml(r.label)}</b>
              <span class="chip ${r.can_submit ? 'green' : r.runner_wired ? 'amber' : 'gray'}">
                ${r.can_submit ? '可提交' : '未接线'}</span>
            </div>
            <div class="t-desc mono">${escapeHtml(r.engine || '—')}${
              r.provider ? ` · ${escapeHtml(r.provider)}` : ''}</div>
            <p class="t-desc audio-cap-why">${escapeHtml(r.why || '')}</p>
          </div>`).join('')}
        </div>
        </div></details>` : `<div class="card">${errorBox('生成能力',new Error('仍可登记或导入本地音频。'))}</div>`}
      ${workspace ? '' : `<div class="card">
        <div class="card-head"><h2>${info.label}</h2><span class="sub">${info.hint}</span>
          ${tab === 2 && current.length && form ? '<button class="btn sm" type="button" data-add-dialogue>补录台词 ↓</button>' : ''}</div>
        ${tab === 2 && current.length ? '' : form}
        ${!episodes.length && !selection.error ? `<div class="empty"><div class="empty-t">还没有集</div>
          <p>导入原稿时可以一起新建分集。</p><button type="button" class="btn sm" id="audio-writing">去创作中心</button></div>`
        : mine.length ? table(mine)
        : ledger.error || selection.error ? '' : `<div class="empty"><div class="empty-t">这一类还没有素材</div>
          <p>${canWrite ? '用上面的表单登记第一条。' : '这一页只读；你需要 audio:write 才能登记。'}</p></div>`}
        ${tab === 2 && current.length ? form : ''}
      </div>`}
    </section>`;
  },

  mount(root, signal) {
    // 空状态里的「去项目中心选」：一条直达，别让人自己去找侧栏
    root.querySelector('#audio-topick')?.addEventListener('click', () => {
      gotoEntry({ module: 'projects' });
    });
    if (!store.current) return;
    root.querySelector('#audio-writing')?.addEventListener('click', () => gotoEntry({ module: 'writing', sub: 0 }));
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    bindSubChips(root, sub => gotoEntry({ module: 'audio', sub, shot_id: getParam('audio') }));

    // 读失败那张卡（:126）上的「重试」原来点了没反应：`util.errorBox()`
    // 默认画的是**可点**的 `[data-retry]`，而全站没有容器级委托接住它
    // （2026-11-10 逐文件普查确认），这里也没绑。与 `writing.js:411` 同一做法。
    bindRetryButtons(root, refresh);

    const key = noticeKeyOf();
    const live = () => !signal.aborted && !store.pendingEpisodeWrite && key === noticeKeyOf();
    const toggle = root.querySelector('[data-au-layout]');
    if (toggle) toggle.onclick = () => {
      if (!live()) return;
      layout().write(!(layout().read() ?? preparation()));
      refresh();
    };
    const {target,register} = bindAudioTarget(root, signal, TABS, (clip, uploaded) => {
      audioNoticeKey = key;
      audioNotice = uploaded ? '' : `已登记 #${clip.id}，尚未确认导入成功。请核对该条状态，若仍为草稿，请在原条目点「导入音频」补传，无需重新登记。`;
      if (!uploaded) localPosition('audio').reveal = clip.id;
    });
    root.querySelector('[data-add-dialogue]')?.addEventListener('click', () => root.querySelector('#audio-text')?.focus());
    root.querySelectorAll('[data-lip-shot]').forEach(button => button.addEventListener('click', () => {
      if (!signal?.aborted && !store.pendingEpisodeWrite) gotoEntry({ module: 'shot', shot_id: Number(button.dataset.lipShot), episode_id: Number(button.dataset.ep) });
    }));
    const draftText = root.querySelector('#audio-text');
    if (draftText) {
      const fit = () => {
        draftText.style.height = '';
        if (draftText.value && draftText.scrollHeight > draftText.clientHeight + 2) {
          draftText.style.height = Math.min(156, draftText.scrollHeight + 3) + 'px';
        }
      };
      draftText.addEventListener('input', fit);
      root.querySelector('#audio-shot').addEventListener('change',fit);
      const observer = new ResizeObserver(fit);
      observer.observe(draftText.parentElement);
      signal.addEventListener('abort', () => observer.disconnect(), {once:true});
      fit();
    }
    const desk = workspace;
    const audioPage = localPosition('audio');
    // 新的审片入口优先，避免旧工作版回跳覆盖审片上下文。
    if (audioPage.review) delete audioPage.film;
    const tab = currentSubTab('audio', TABS);
    for (const btn of root.querySelectorAll('[data-au-job]')) {
      btn.onclick = () => {
        if (live()) fromAudio({ module:'generate', sub:0, job_id:Number(btn.dataset.auJob) },
          {tab, shot:getParam('audio'), clip:Number(btn.dataset.auRecord)});
      };
    }
    const origin = audioPage.film;
    const compose = root.querySelector('#audio-compose');
    if (compose && origin?.pid === store.currentId && origin.eid === store.currentEpisodeId) {
      const back = document.createElement('button');
      back.type = 'button';
      back.className = 'btn sm';
      back.dataset.returnFilm = '';
      back.textContent = '返回工作版';
      back.title = '回到成片中心原镜头和播放位置';
      compose.before(back);
      back.onclick = () => {
        if (signal.aborted || store.pendingEpisodeWrite || origin.pid !== store.currentId ||
            origin.eid !== store.currentEpisodeId || !store.can('job:read')) return;
        gotoEntry({ module:'composition', project_id:origin.pid, episode_id:origin.eid, sub:0, param:null,
          onEnter:()=>{
            const state = localPosition('composition');
            state.shot = origin.shotId;
            state.audioReturn = origin;
            delete audioPage.film;
          }});
      };
    }
    if (desk) bindAudioWorkspace(root,signal,desk,target,refresh);
    else exclusiveAudio(root, signal);
    bindAudioEdit(root, signal, refresh, renderedClips);
    const reveal = audioPage.reveal;
    delete audioPage.reveal;
    if (reveal) requestAnimationFrame(() => {
      if (!live()) return;
      const row = root.querySelector(`[data-record="${reveal}"], [data-au-row="${reveal}"]`);
      if (!row || row.hidden) return;
      const details = row.closest('details');
      if (details) details.open = true;
      row.tabIndex = -1;
      row.focus({preventScroll:true});
      row.scrollIntoView({block:'center'});
    });
    root.querySelector('#audio-compose')?.addEventListener('click', () => {
      const selected = target();
      if (selected) fromAudio({ module: 'composition', sub: 0, project_id: selected.project, episode_id: selected.episode,
        reviewReturn: desk ? {origin:'audio-mix', projectId:selected.project, episodeId:selected.episode} : undefined }, {tab, shot:desk?.focus || selected.shot});
    });
    root.querySelector('#audio-add')?.addEventListener('click', async (event) => {
      const selected = target();
      if (!selected) return;
      const input = root.querySelector('#audio-text');
      const text = input.value.trim();
      if (!text) return fieldError(input, '请填写台词、旁白或素材描述。');
      await register(event.currentTarget, selected);
    });

    root.querySelector('#audio-batch-tts')?.addEventListener('click', async (event) => {
      const selected = target();
      if (!selected || event.currentTarget.hasAttribute('data-unavailable')) return;
      const submit = root.querySelector('#audio-batch-submit');
      if (submit.disabled && submit.checked) return;
      const autoSubmit = submit.checked;
      audioNotice = ''; audioNoticeKey = '';
      let out;
      try {
        out = await withBusy(event.currentTarget, '批量配音中…', () =>
          api.batchEpisodeTts(selected.project, selected.episode, {
            overwrite_existing: false,
            auto_submit: autoSubmit,
          }));
      } catch (e) {
        if (target()?.episode !== selected.episode) return;
        audioNotice = `批量配音失败：${e.message || e}`;
        audioNoticeKey = key;
        refresh();
        return;
      }
      if (target()?.episode !== selected.episode) return;
      const boundCount = Object.keys(out?.voice_bindings || {}).length;
      const warnText = (out?.warnings || []).length ? `（提示：${out.warnings.join('；')}）` : '';
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: {
          text: `批量配音完成：新建 ${out.created_clip_ids.length} 条 · 已提交 ${out.submitted_job_ids.length} 条 · 跳过 ${out.skipped_shot_ids.length} 镜 · 声线名称 ${boundCount} 个${warnText}`,
          kind: (out?.warnings || []).length ? 'warn' : 'ok',
        },
      }));
      refresh();
    });

    root.querySelectorAll('[data-audio-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (!file || !live() || inp.disabled) return;
        const clipId = Number(inp.dataset.audioUpload);
        audioNotice = ''; audioNoticeKey = '';
        const ok = await run('导入外部音频', () => withBusy(inp, '导入中…',
          () => api.uploadAudioClip(clipId, file)), {btn:inp.previousElementSibling, doing:'导入中…'});
        if (ok && live()) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `已导入外部音频：${file.name}`, kind: 'ok' },
          }));
          refresh();
        }
      });
    });

    root.querySelectorAll('[data-audio-submit]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!live() || btn.disabled) return;
        audioNotice = ''; audioNoticeKey = '';
        try {
          await withBusy(btn,'提交中…',()=>api.submitAudioClip(Number(btn.dataset.audioSubmit)));
        } catch (e) {
          // 缺运行时是这一档的常见结果，用页内提示说明缺什么；
          // 弹 alert 会挡住下一次操作，也看不到别的素材状态
          if (!live()) return;
          audioNotice = `送进队列失败：${e.message}`;
          audioNoticeKey = key;
          refresh();
          return;
        }
        if (live()) refresh();
      });
    });
    root.querySelectorAll('[data-audio-lipsync]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!live() || btn.disabled) return;
        audioNotice = ''; audioNoticeKey = '';
        let out = null;
        try {
          out = await withBusy(btn,'提交中…',()=>api.submitAudioLipSync(Number(btn.dataset.audioLipsync)));
        } catch (e) {
          if (!live()) return;
          audioNotice = `生成对口型失败：${e.message || e}`;
          audioNoticeKey = key;
          refresh();
          return;
        }
        if (!live()) return;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `对口型作业已入队（#${out.job_id}）`, kind: 'ok' },
        }));
        if (live()) refresh();
      });
    });
    root.querySelectorAll('[data-audio-del]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(await confirmDanger({ title: '删除音频素材',
                                    body: '只删这一条台账；已提交的作业与产物还在生成中心。',
                                    okText: '删除' }))) return;
        if (!live()) return;
        const ok = await run('删除', () =>
          api.deleteAudioClip(Number(btn.dataset.audioDel)), {btn});
        if (ok && live()) refresh();
      });
    });
    root.querySelector('#au-agent-audit')?.addEventListener('click', () => {
      const selected = target();
      if (!selected) return;
      const agentPrefill = {
        goal: '巡检当前集所有带台词的分镜，列出尚未建立或生成配音的对白缺口与音频状态统计。',
        episode_id: selected.episode,
      };
      gotoEntry({ module: 'agents', sub: 0, agentPrefill });
    });
  },
};
