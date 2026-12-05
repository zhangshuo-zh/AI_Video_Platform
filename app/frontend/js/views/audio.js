/**
 * 音频中心（W15）：台词、旁白、音乐、口型、音效的素材台账。
 *
 * 这里不建第二条队列：每条素材按「送进队列」后仍落一条 Job，
 * 由生成中心那一个 worker 跑；这一页只负责关联到集与镜头、把产物路径收回。
 * 真实 VoxCPM2 / ACE-Step 运行时不在本机时，提交会明确说缺什么，不假装出音频。
 */
import { api } from '../api.js';
import { gotoEntry } from '../goto.js';
import { currentSubTab, getSub, setAgentPrefill, setSub } from '../navstate.js';
import { store } from '../store.js';
import { bindSubChips, confirmDanger, escapeHtml, errorBox, run, subChipRow } from '../util.js';
import { jobLabel } from '../validation.js';

const TABS = [
  { key: 'voice', label: '配音管理', kinds: ['dialogue', 'narration'],
    hint: '台词与旁白。台词挂到镜头，旁白可以只挂到集。' },
  { key: 'music', label: '音乐管理', kinds: ['music'],
    hint: '一集可以有多条音乐；可送进本地队列，或直接上传 Google Lyria / 外部生成的 MP3/WAV。' },
  { key: 'viseme', label: '口型对齐', kinds: ['dialogue'],
    hint: '对口型将已就绪台词与镜头最新画面联动，支持 FFmpeg 音画合成与 Mock 全链校验，提交到统一队列。' },
  { key: 'sfx', label: '音效管理', kinds: ['sfx'],
    hint: '环境音与音效还没有可核对的自托管适配器，这一档标为实验态：能登记，不能提交。' },
];
const KIND_LABEL = { dialogue: '台词', narration: '旁白', music: '音乐', sfx: '音效' };
let audioNotice = '';   // 提交失败的原话留在页面上，不弹 alert 挡住下一次操作
// 这句话是在"哪个项目 × 哪个页签"说的。它是模块级变量，视图重渲染不会自动清，
// 不带这个键就会出现：在 A 项目配音页签报的"缺运行时"，切到 B 项目音乐页签还挂着，
// 看上去像那边也失败了。键一对不上就丢掉——同一页签里再点一次别的行为也照旧能看见。
let audioNoticeKey = '';
// 换集时的镜头候选请求序号。下拉里显示哪一集的镜头，必须跟着**最后一次**点击走：
// 连点两集时先发的那条往往后到，旧版本的列表就会盖掉新那一条——用户看到的是
// 「第 2 集」的下拉里装着第 1 集的镜头，提交上去就挂错镜头。
let shotReqId = 0;
// 能力表来自服务端（`GET /api/audio/capabilities`）。为什么不在这里写死四行：
// 「能不能提交」的真相分散在三处——清单里有没有这个 capability、默认轨配没配、
// `runners.build()` 有没有这一条分支。前端写死一份，三处任何一处变了这话就是假的。
let audioCaps = null;
const capOf = (code) => (audioCaps?.rows || []).find((r) => r.code === code) || null;
// 页签下标统一走 `currentSubTab`：地址里出现越界的 sub 时按第 0 个渲染，
// 提示条也落在同一个下标上，否则一边算 3、一边算 0，话刚写上去就被自己清掉。
const noticeKeyOf = (pid, tab) => `${pid}:${tab}`;
const STATUS = {
  draft: ['草稿', 'gray'], queued: ['排队中', 'blue'],
  ready: ['已就绪', 'green'], failed: ['失败', 'red'],
};

export default {
  async render() {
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
    // 读不到能力表不挡这一页：照常列台账，只是按钮退回旧行为（按 canWrite 画）
    try { audioCaps = await api.audioCapabilities(); } catch (e) { audioCaps = null; }
    const key = noticeKeyOf(project.id, tab);
    if (audioNoticeKey !== key) { audioNotice = ''; audioNoticeKey = ''; }
    const info = TABS[tab];
    const subRow = subChipRow(TABS.map((t) => t.label), tab);
    let episodes = [];
    let shotsByEp = {};
    let clips = [];
    let err = null;
    try {
      episodes = await api.episodes(project.id);
      const lists = await Promise.all(episodes.map((e) => api.shots(e.id)));
      episodes.forEach((e, i) => { shotsByEp[e.id] = lists[i]; });
      clips = await api.audioClips(project.id);
    } catch (e) { err = e; }
    const mine = clips.filter((c) => info.kinds.includes(c.kind));
    const canWrite = store.can('audio:write') && store.can('job:submit');

    const rows = mine.map((c) => {
      const [label, tone] = STATUS[c.status] || [c.status, 'gray'];
      const where = [c.episode_title ? `第 ${c.episode_seq} 集` : '未挂集',
                     c.shot_id ? `第 ${c.shot_seq} 镜` : null].filter(Boolean).join(' · ');
      const audioSrc = c.path
        ? (c.job_id ? `/api/jobs/${c.job_id}/artifacts/0` : `/files/${c.path}`)
        : '';
      return `<tr>
        <td><b>${escapeHtml(c.speaker || KIND_LABEL[c.kind] || c.kind)}</b>
          <span class="t-desc">${escapeHtml(where)}</span></td>
        <td><div class="audio-text">${escapeHtml(c.text)}</div>
          ${c.notes ? `<span class="t-desc">${escapeHtml(c.notes)}</span>` : ''}</td>
        <td><span class="chip ${tone}">${escapeHtml(label)}</span>
          ${c.job_id ? `<span class="t-desc">作业 #${c.job_id}${c.job_status ? ' · ' + escapeHtml(jobLabel(c.job_status)) : ''}</span>` : (c.path ? '<span class="t-desc">外部导入</span>' : '')}
          ${c.job_error ? `<span class="t-desc t-bad">${escapeHtml(c.job_error)}</span>` : ''}</td>
        <td>${tab === 2 ? (c.visemes.length ? `${c.visemes.length} 段` : '<span class="t-dim">未生成</span>')
          : (audioSrc ? `<audio controls preload="none" style="height:30px;max-width:230px"
              src="${escapeHtml(audioSrc)}"></audio>`
            : '<span class="t-dim">—</span>')}</td>
        <td class="r">
          ${(() => {
            if (!canWrite || (c.status !== 'draft' && c.status !== 'failed')) return '';
            const cap = capOf(c.kind);
            const uploadBtn = `<label class="btn sm" title="上传外部生成的 MP3 / WAV / OGG / FLAC / M4A（如 Google Lyria BGM 或外部配音）">⬆ 导入音频<input type="file" data-audio-upload="${c.id}" accept=".mp3,.wav,.ogg,.flac,.m4a,audio/*" hidden></label>`;
            // 服务端说不能提交，按钮就只能是灰的并且写着为什么——
            // 让人点一次拿一次 422，等于把状态透明化又退回成猜谜
            return `${uploadBtn} ` + (cap && !cap.can_submit
              ? `<button class="btn sm" disabled title="${escapeHtml(cap.why)}">送进队列（未接线）</button>`
              : `<button class="btn sm primary" data-audio-submit="${c.id}">送进队列</button>`);
          })()}
          ${(tab === 0 || tab === 2) && canWrite && c.status === 'ready'
            ? (c.shot_id
              ? `<button class="btn sm" data-audio-lipsync="${c.id}">生成对口型</button>`
              : (tab === 2 ? '<button class="btn sm" disabled title="需先关联到具体分镜才能生成对口型">生成对口型</button>' : ''))
            : ''}
          ${canWrite ? `<button class="btn sm danger" data-audio-del="${c.id}">删除</button>` : ''}
        </td>
      </tr>`;
    }).join('');

    const epOptions = episodes.map((e) =>
      `<option value="${e.id}">第 ${e.seq} 集 · ${escapeHtml(e.title)}</option>`).join('');
    const firstEp = episodes[0]?.id;
    const shotOptions = (id) => (shotsByEp[id] || []).map((s) =>
      `<option value="${s.id}">第 ${s.seq} 镜 · ${escapeHtml(s.summary.slice(0, 24))}</option>`).join('');

    return `<section class="view on">
      <div class="page-head">
        <h1>音频中心</h1>
        <p>${escapeHtml(audioCaps?.note
          || '配音 VoxCPM2 · 音乐 ACE-Step · 口型与音效按能力表逐条判')}</p>
        <div class="right">${subRow}${store.can('job:submit')
          ? '<button class="btn bridge sm" id="au-agent-audit" title="带着当前集前往智能体中心巡检台词与配音缺口">智能体查配音缺口 <span class="bridge-arrow" aria-hidden="true">→</span></button>'
          : ''}</div>
      </div>
      ${err ? `<div class="card">${errorBox('音频素材', err)}</div>` : ''}
      ${audioNotice ? `<div class="card"><div class="bar bad">${escapeHtml(audioNotice)}</div></div>` : ''}
      ${audioCaps ? `<div class="card"><div class="card-head"><h2>这一页现在能干什么</h2>
          <span class="sub">四类能力逐条判，判据来自清单、默认轨与执行接线三处</span></div>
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
        <p class="hint" style="text-align:left;margin:8px 0 0">
          登记台词与归属是纯台账动作，任何时候都可以做；「送进队列」要执行引擎真接上才点得动。
        </p></div></div>` : ''}
      <div class="card">
        <div class="card-head"><h2>${info.label}</h2><span class="sub">${info.hint}</span></div>
        ${canWrite && episodes.length ? `
        <div class="card-body audio-new">
          <div class="row" style="gap:8px;flex-wrap:wrap">
            <select id="audio-kind" class="ctl sm" style="width:auto">
              ${info.kinds.map((k) => `<option value="${k}">${KIND_LABEL[k]}</option>`).join('')}
            </select>
            <select id="audio-ep" class="ctl sm" style="width:auto">${epOptions}</select>
            <select id="audio-shot" class="ctl sm" style="width:auto">
              <option value="">不挂镜头</option>${shotOptions(firstEp)}
            </select>
            <input id="audio-speaker" class="ctl sm" maxlength="80"
                   placeholder="说话人（旁白可空）" style="width:150px">
            <input id="audio-text" class="ctl sm" maxlength="4000"
                   placeholder="台词／音乐描述" style="flex:1;min-width:220px">
            <button class="btn sm primary" id="audio-add">登记素材</button>
          </div>
          <p class="hint" style="text-align:left;margin:8px 0 0">
            登记只写素材台账；点「送进队列」才落 Job，成本只从 Job 记。
          </p>
          ${tab === 0 ? `<div class="audio-batch-bar">
            <button class="btn sm" id="audio-batch-tts" type="button">🎙️ 按角色音色批量配音（当前集）</button>
            <label class="cp-check-opt"><input type="checkbox" id="audio-batch-submit"> 建单后自动送进队列</label>
            <span class="hint">自动识别当前集台词与说话人，注入角色档案配置的声线、语速与造声描述。</span>
          </div>` : ''}
        </div>` : ''}
        ${!episodes.length ? `<div class="empty"><div class="empty-t">还没有集</div>
          <p>先去创作中心建一集，音频才有地方挂。</p></div>`
        : mine.length ? `<div class="table-wrap"><table>
          <thead><tr><th>素材</th><th>文本</th><th>状态</th>
            <th>${tab === 2 ? '口型' : '产物'}</th><th class="r"></th></tr></thead>
          <tbody>${rows}</tbody></table></div>`
        : `<div class="empty"><div class="empty-t">这一类还没有素材</div>
          <p>${canWrite ? '用上面的表单登记第一条。' : '这一页只读；你需要 audio:write 才能登记。'}</p></div>`}
      </div>
    </section>`;
  },

  mount(root) {
    // 空状态里的「去项目中心选」：一条直达，别让人自己去找侧栏
    root.querySelector('#audio-topick')?.addEventListener('click', () => {
      window.dispatchEvent(new CustomEvent('app:go', { detail: 'projects' }));
    });
    if (!store.current) return;
    const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
    bindSubChips(root, (i) => { setSub('audio', i); refresh(); });

    // 读失败那张卡（:126）上的「重试」原来点了没反应：`util.errorBox()`
    // 默认画的是**可点**的 `[data-retry]`，而全站没有容器级委托接住它
    // （2026-11-10 逐文件普查确认），这里也没绑。与 `writing.js:411` 同一做法。
    root.querySelectorAll('[data-retry]').forEach((btn) =>
      btn.addEventListener('click', refresh));

    // 换集时只换镜头候选；不整页重绘，刚写的文本还在输入框里
    const projectIdAtMount = store.currentId;
    const shotSelect = root.querySelector('#audio-shot');
    root.querySelector('#audio-ep')?.addEventListener('change', async (e) => {
      const epEl = e.currentTarget;
      const wanted = Number(epEl.value);
      const req = ++shotReqId;
      let shots = [];
      try {
        shots = await api.shots(wanted);
      } catch (err) {
        // 读失败不演成"这一集没有镜头"：那会让人以为候选是空的
        if (!shotSelect || !shotSelect.isConnected || !epEl.isConnected || req !== shotReqId || store.currentId !== projectIdAtMount) return;
        shotSelect.innerHTML = '<option value="">不挂镜头</option>';
        audioNotice = `这一集的镜头读不出来：${err.message || err}`;
        // 与提交失败同一把 key：换页签/换项目就该收走，留在本页才看得见
        audioNoticeKey = noticeKeyOf(projectIdAtMount, currentSubTab('audio', TABS));
        return;
      }
      // 页签/项目已经切走，或这条不是最后一次点击的响应 —— 丢掉，别盖掉新页面
      if (!shotSelect || !shotSelect.isConnected || !epEl.isConnected || req !== shotReqId || store.currentId !== projectIdAtMount) return;
      shotSelect.innerHTML = '<option value="">不挂镜头</option>' + shots.map((s) =>
        `<option value="${s.id}">第 ${s.seq} 镜 · ${escapeHtml(s.summary.slice(0, 24))}</option>`).join('');
    });

    root.querySelector('#audio-add')?.addEventListener('click', async () => {
      const text = root.querySelector('#audio-text')?.value.trim();
      if (!text) { root.querySelector('#audio-text')?.focus(); return; }
      const body = {
        episode_id: Number(root.querySelector('#audio-ep')?.value) || null,
        shot_id: Number(root.querySelector('#audio-shot')?.value) || null,
        kind: root.querySelector('#audio-kind')?.value || 'dialogue',
        speaker: root.querySelector('#audio-speaker')?.value.trim() || '',
        text,
      };
      const ok = await run('登记音频', () => api.createAudioClip(store.currentId, body));
      if (ok) refresh();
    });

    root.querySelector('#audio-batch-tts')?.addEventListener('click', async () => {
      const episodeId = Number(root.querySelector('#audio-ep')?.value);
      if (!episodeId) return;
      const autoSubmit = Boolean(root.querySelector('#audio-batch-submit')?.checked);
      audioNotice = ''; audioNoticeKey = '';
      let out = null;
      try {
        out = await api.batchEpisodeTts(store.currentId, episodeId, {
          overwrite_existing: false,
          auto_submit: autoSubmit,
        });
      } catch (e) {
        audioNotice = `批量配音失败：${e.message || e}`;
        audioNoticeKey = noticeKeyOf(store.currentId, currentSubTab('audio', TABS));
        refresh();
        return;
      }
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
        if (ok) {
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
      setAgentPrefill({
        goal: '巡检当前集所有带台词的分镜，列出尚未建立或生成配音的对白缺口与音频状态统计。',
        episode_id: store.currentEpisodeId || null,
      });
      gotoEntry({ module: 'agents', sub: 0 });
    });
  },
};
