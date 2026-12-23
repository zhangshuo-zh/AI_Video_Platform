/**
 * 音频中心（W15）：台词、旁白、音乐、口型、音效的素材台账。
 *
 * 这里不建第二条队列：每条素材按「送进队列」后仍落一条 Job，
 * 由生成中心那一个 worker 跑；这一页只负责关联到集与镜头、把产物路径收回。
 * 真实 VoxCPM2 / ACE-Step 运行时不在本机时，提交会明确说缺什么，不假装出音频。
 */
import { sectionTabs } from '../ui/section-tabs.js';
import { clipUrl } from '../ui/audio-playback.js';
import { preparation } from '../workspace/preparation.js';
import { audioWorkspace, bindAudioWorkspace, clipCard, deskModel } from '../workspace/audio-desk.js';
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { currentSubTab, getParam } from '../navstate.js';
import { store } from '../store.js';
import { bindRetryButtons, bindSubChips, confirmDanger, escapeHtml, errorBox, run, subChipRow, withBusy } from '../util.js';
import { bindAudioEdit } from './audio-edit.js';
import { audioSelectors, bindAudioTarget, readAudioTarget } from './audio-target.js';
import { jobLabel } from '../validation.js';

const TABS = [
  { key: 'voice', label: '配音管理', kinds: ['dialogue', 'narration'],
    hint: '台词与旁白。台词挂到镜头，旁白可以只挂到集。' },
  { key: 'music', label: '音乐管理', kinds: ['music'],
    hint: '一集可以有多条音乐；可送进本地队列，或直接上传 Google Lyria / 外部生成的 MP3/WAV。' },
  { key: 'viseme', label: '口型对齐', kinds: ['dialogue'],
    hint: '对口型将已就绪台词与镜头最新画面联动，支持 FFmpeg 音画合成与 Mock 全链校验，提交到统一队列。' },
  { key: 'sfx', label: '音效管理', kinds: ['sfx'],
    hint: '可导入录音。整集环境音不挂镜头，动作音效选对应镜头。' },
];
const KIND_LABEL = { dialogue: '台词', narration: '旁白', music: '音乐', sfx: '音效' };
let audioNotice = '';   // 提交失败的原话留在页面上，不弹 alert 挡住下一次操作
// 这句话是在"哪个项目 × 哪个页签"说的。它是模块级变量，视图重渲染不会自动清，
// 不带这个键就会出现：在 A 项目配音页签报的"缺运行时"，切到 B 项目音乐页签还挂着，
// 看上去像那边也失败了。键一对不上就丢掉——同一页签里再点一次别的行为也照旧能看见。
let audioNoticeKey = '';
let renderedClips = [];
let workspace;
// 页签下标统一走 `currentSubTab`：地址里出现越界的 sub 时按第 0 个渲染，
// 提示条也落在同一个下标上，否则一边算 3、一边算 0，话刚写上去就被自己清掉。
const noticeKeyOf = (pid, tab) => `${pid}:${tab}`;
const STATUS = {
  draft: ['草稿', 'gray'], queued: ['排队中', 'blue'],
  ready: ['已就绪', 'green'], failed: ['失败', 'red'],
};

export default {
  async render({ signal } = {}) {
    workspace = null;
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
      readAudioTarget(project.id, canWrite, signal).catch(error => ({ episodes: [], error })),
      api.audioClips(project.id).then(clips => ({ clips }), error => ({ clips: [], error })),
    ]);
    if (signal?.aborted) return '';
    const capOf = (code) => audioCaps?.rows?.find(r => r.code === code);
    const { episodes, episode, shots } = selection;
    let deskError;
    const info = TABS[tab];
    if (preparation() && episode && !selection.error && !ledger.error) {
      try {
        const desk = await api.audioDesk(project.id,episode.id,signal);
        if (signal?.aborted) return '';
        workspace = deskModel({selection,ledger,desk,tab,info,canWrite,canSubmit});
        if (!workspace) deskError = new Error('素材刚刚发生变化，请刷新时间线。');
      } catch (error) { deskError=error; }
    }
    if (signal?.aborted) return '';
    const key = noticeKeyOf(project.id, tab);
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
    const renderRow = (c, card=false) => {
      const [label, tone] = STATUS[c.status] || [c.status, 'gray'];
      const where = [c.episode_title ? `第 ${c.episode_seq} 集` : '未挂集',
                     c.shot_id ? `第 ${c.shot_seq} 镜` : null].filter(Boolean).join(' · ');
      const audioSrc = clipUrl(c);
      const status = `<span class="chip ${tone}">${escapeHtml(label)}</span>
          ${c.job_id ? `<span class="t-desc">作业 #${c.job_id}${c.job_status ? ' · ' + escapeHtml(jobLabel(c.job_status)) : ''}</span>` : (c.path ? '<span class="t-desc">外部导入</span>' : '')}
          ${c.job_error ? `<span class="t-desc t-bad">${escapeHtml(c.job_error)}</span>` : ''}`;
      const actions = `${(() => {
            if (!canWrite || (c.status !== 'draft' && c.status !== 'failed')) return '';
            const cap = capOf(c.kind);
            const uploadBtn = `<label class="btn sm" title="上传外部生成的 MP3 / WAV / OGG / FLAC / M4A（如 Google Lyria BGM 或外部配音）">⬆ 导入音频<input type="file" data-audio-upload="${c.id}" accept=".mp3,.wav,.ogg,.flac,.m4a,audio/*" hidden></label>`;
            // 服务端说不能提交，按钮就只能是灰的并且写着为什么——
            // 让人点一次拿一次 422，等于把状态透明化又退回成猜谜
            const edit = `<button type="button" class="btn sm" data-audio-edit="${c.id}">编辑</button>`;
            if (!canSubmit) return `${edit} ${uploadBtn}`;
            return `${edit} ${uploadBtn} ` + (cap && !cap.can_submit
              ? `<button class="btn sm" disabled title="${escapeHtml(cap.why)}">送进队列（未接线）</button>`
              : `<button class="btn sm primary" data-audio-submit="${c.id}">送进队列</button>`);
          })()}
          ${(tab === 0 || tab === 2) && canSubmit && c.status === 'ready' && c.mix_enabled && c.kind==='dialogue'
            ? (c.shot_id
              ? `<button class="btn sm" data-audio-lipsync="${c.id}">${workspace?'生成音画合成':'生成对口型'}</button>`
              : (tab === 2 ? '<button class="btn sm" disabled title="需先关联到具体分镜才能生成对口型">生成对口型</button>' : ''))
            : ''}
          ${canWrite ? `<button class="btn sm danger" data-audio-del="${c.id}">删除</button>` : ''}`;
      if (card) return clipCard(c, workspace, status, actions);
      return `<tr>
        <td><b>${escapeHtml(c.speaker || KIND_LABEL[c.kind] || c.kind)}</b>
          <span class="t-desc">${escapeHtml(where)}</span></td>
        <td><div class="audio-text">${escapeHtml(c.text)}</div>
          ${c.notes ? `<span class="t-desc">${escapeHtml(c.notes)}</span>` : ''}</td>
        <td>${status}</td>
        <td>${tab === 2 ? (c.visemes.length ? `${c.visemes.length} 段` : '<span class="t-dim">未生成</span>')
          : (audioSrc ? `<audio controls preload="${loadMetadata.has(c.id) ? 'metadata' : 'none'}" aria-label="${escapeHtml(where + ' ' + (c.speaker || KIND_LABEL[c.kind]))}" style="height:30px;max-width:230px"
              src="${escapeHtml(audioSrc)}"></audio>`
            : '<span class="t-dim">—</span>')}</td>
        <td class="r">
          ${actions}
        </td>
      </tr>`;
    };

    const table = items => `<div class="table-wrap"><table>
          <thead><tr><th>素材</th><th>文本</th><th>状态</th>
            <th>${tab === 2 ? '口型' : '产物'}</th><th class="r"></th></tr></thead>
          <tbody>${items.map(c=>renderRow(c)).join('')}</tbody></table></div>`;
    const form = `${canWrite && episodes.length ? `
        <div class="card-body audio-new">
          <div class="row" style="gap:8px;flex-wrap:wrap">
            <select id="audio-kind" aria-label="素材类型" class="ctl sm" style="width:auto">
              ${info.kinds.map((k) => `<option value="${k}">${KIND_LABEL[k]}</option>`).join('')}
            </select>
            ${audioSelectors(selection)}
            <input id="audio-speaker" aria-label="说话人或素材名称" class="ctl sm" maxlength="80"
                   placeholder="${[1,3].includes(tab)?'素材名称':'说话人（旁白可空）'}" style="width:150px">
            <input id="audio-text" aria-label="台词或素材描述" class="ctl sm" maxlength="4000"
                   placeholder="${[1,3].includes(tab)?'音乐或音效描述':'输入台词或旁白'}" style="flex:1;min-width:220px">
            <button class="btn sm primary" id="audio-add" disabled>登记素材</button>
          </div>
          <p class="hint" ${workspace?'hidden':''} style="text-align:left;margin:8px 0 0">
            登记后可编辑草稿或导入音频。${canSubmit ? '送进队列才会调用生成服务。' : ''}
          </p>
          ${tab === 0 && canSubmit ? `<div class="audio-batch-bar">
            <button class="btn sm" id="audio-batch-tts" type="button" disabled ${ledger.error ? 'data-unavailable' : ''}>
              ${episode ? `为第 ${episode.seq} 集配音` : '按角色音色批量配音'}
            </button>
            <label class="cp-check-opt"><input type="checkbox" id="audio-batch-submit"> 建单后自动送进队列</label>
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
        <div class="right">${store.can('job:submit')
          ? '<button class="btn bridge sm" id="au-agent-audit" disabled title="带着当前集前往智能体中心巡检台词与配音缺口">智能体查配音缺口 <span class="bridge-arrow" aria-hidden="true">→</span></button>'
          : ''}
          ${episode && store.can('job:read') ? '<button class="btn sm primary" type="button" id="audio-compose" disabled>去本集成片 →</button>' : ''}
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
        </div></details>` : ''}
      ${workspace ? '' : `<div class="card">
        <div class="card-head"><h2>${info.label}</h2><span class="sub">${info.hint}</span></div>
        ${form}
        ${!episodes.length && !selection.error ? `<div class="empty"><div class="empty-t">还没有集</div>
          <p>导入原稿时可以一起新建分集。</p><button type="button" class="btn sm" id="audio-writing">去创作中心</button></div>`
        : mine.length ? table(mine)
        : ledger.error || selection.error ? '' : `<div class="empty"><div class="empty-t">这一类还没有素材</div>
          <p>${canWrite ? '用上面的表单登记第一条。' : '这一页只读；你需要 audio:write 才能登记。'}</p></div>`}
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

    const target = bindAudioTarget(root, signal, TABS);
    const desk = workspace;
    if (desk) bindAudioWorkspace(root,signal,desk,target,refresh);
    bindAudioEdit(root, signal, refresh, renderedClips);
    root.querySelector('#audio-compose')?.addEventListener('click', () => {
      const selected = target();
      if (selected) gotoEntry({ module: 'composition', sub: 0, project_id: selected.project, episode_id: selected.episode,
        reviewReturn: desk ? {origin:'audio-mix', projectId:selected.project, episodeId:selected.episode} : undefined });
    });
    root.querySelector('#audio-add')?.addEventListener('click', async (event) => {
      const selected = target();
      if (!selected) return;
      const input = root.querySelector('#audio-text');
      const text = input.value.trim();
      if (!text) { input.focus(); return; }
      const body = {
        episode_id: selected.episode,
        shot_id: selected.shot,
        kind: root.querySelector('#audio-kind').value,
        speaker: root.querySelector('#audio-speaker').value.trim(),
        text,
      };
      const ok = await run('登记音频', () => api.createAudioClip(selected.project, body), { btn: event.currentTarget });
      if (ok && !signal?.aborted) {
        if (input.value.trim() === text) input.value = '';
        refresh();
      }
    });

    root.querySelector('#audio-batch-tts')?.addEventListener('click', async (event) => {
      const selected = target();
      if (!selected || event.currentTarget.hasAttribute('data-unavailable')) return;
      const autoSubmit = root.querySelector('#audio-batch-submit').checked;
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
        audioNoticeKey = noticeKeyOf(selected.project, currentSubTab('audio', TABS));
        refresh();
        return;
      }
      if (target()?.episode !== selected.episode) return;
      const boundCount = Object.keys(out?.voice_bindings || {}).length;
      const warnText = (out?.warnings || []).length ? `（提示：${out.warnings.join('；')}）` : '';
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: {
          text: `批量配音完成：新建 ${out.created_clip_ids.length} 条 · 已提交 ${out.submitted_job_ids.length} 条 · 跳过 ${out.skipped_shot_ids.length} 镜 · 绑定音色 ${boundCount} 位${warnText}`,
          kind: (out?.warnings || []).length ? 'warn' : 'ok',
        },
      }));
      refresh();
    });

    root.querySelectorAll('[data-audio-upload]').forEach((inp) => {
      inp.addEventListener('change', async (e) => {
        const file = e.target.files?.[0];
        e.target.value = '';
        if (!file) return;
        const clipId = Number(inp.dataset.audioUpload);
        audioNotice = ''; audioNoticeKey = '';
        const ok = await run('导入外部音频', () => api.uploadAudioClip(clipId, file));
        if (ok && !signal?.aborted) {
          window.dispatchEvent(new CustomEvent('app:toast', {
            detail: { text: `已导入外部音频：${file.name}`, kind: 'ok' },
          }));
          refresh();
        }
      });
    });

    root.querySelectorAll('[data-audio-submit]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        audioNotice = ''; audioNoticeKey = '';
        try {
          await api.submitAudioClip(Number(btn.dataset.audioSubmit));
        } catch (e) {
          // 缺运行时是这一档的常见结果，用页内提示说明缺什么；
          // 弹 alert 会挡住下一次操作，也看不到别的素材状态
          audioNotice = `送进队列失败：${e.message}`;
          audioNoticeKey = noticeKeyOf(store.currentId, currentSubTab('audio', TABS));
          btn.disabled = false;
          refresh();
          return;
        }
        refresh();
      });
    });
    root.querySelectorAll('[data-audio-lipsync]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        btn.disabled = true;
        audioNotice = ''; audioNoticeKey = '';
        let out = null;
        try {
          out = await api.submitAudioLipSync(Number(btn.dataset.audioLipsync));
        } catch (e) {
          audioNotice = `生成对口型失败：${e.message || e}`;
          audioNoticeKey = noticeKeyOf(store.currentId, currentSubTab('audio', TABS));
          btn.disabled = false;
          refresh();
          return;
        }
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: `对口型作业已入队（#${out.job_id}）`, kind: 'ok' },
        }));
        refresh();
      });
    });
    root.querySelectorAll('[data-audio-del]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(await confirmDanger({ title: '删除音频素材',
                                    body: '只删这一条台账；已提交的作业与产物还在生成中心。',
                                    okText: '删除' }))) return;
        const ok = await run('删除', () =>
          api.deleteAudioClip(Number(btn.dataset.audioDel)));
        if (ok) refresh();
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
