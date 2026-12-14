import { newDocModal, editDocMetaModal, renameEpisodeModal, newEpisodeModal, aiModalHtml, extractModalHtml } from './writing-modals.js';
import { guardEdit, setEditSession } from '../edit-session.js';
import { store } from '../store.js';
import { api } from '../api.js';
import { bindRetryButtons, bindModalDismiss, bindSubChips, confirmDanger, escapeHtml, errorBox, errorLine, formatMoney, mergeShotSpecsToPrompt, run, subChipRow,
         pulseSaved } from '../util.js';
import { JOB_TERMINAL, jobLabel, jobTone, publicStatus } from '../validation.js';
import { ASSET_KIND_LABELS, unitLabel } from '../enums.js';
import { getParam, getSub, setJobPrefill, setParam, setSub } from '../navstate.js';
import { closeDetail, openDetail } from '../router.js';

/**
 * 创作中心 = 集（Episode）+ 三级文档（小说／剧本／分镜）。
 * 按设计稿 §3.2，Episode 和 Shot 的东家在这里：建集、删集、加镜、删镜都只在这一页做，
 * 项目中心只显示计数。
 *
 * W05 之后，小说与剧本两页不再是"正文仍在文件里"的占位：
 * 平台读的是工作区里那份 Markdown（正文的事实来源仍然是文件＋Git，库里只有元数据），
 * 保存会生成一次 Git 提交，版本与差异在这页能翻。三条硬约定：
 * 1. 前端只传文档 id，永远不传路径（路径穿越这一类问题在界面上没有入口）。
 * 2. 保存必须带 expected_version；后端 409 时不覆盖、给对照，423 时说明谁在编辑。
 * 3. 分镜那一页的数据是 shot 表，不是文档——所以 kind 只有 novel／script 两档可建。
 * 选中的集／文档记在模块级变量里，切页回来还在。
 */
let pickedEpisodeId = null;
let pickedDocId = null;
// 左侧目录是否收起（沉浸写作）。放模块级而不是每次 render 重置：
// 这是"我想怎么摆屏幕"的偏好，切项目、切文档都不该被掰回默认。
let docTreeCollapsed = false;
let selectedShotIds = new Set();
let refDrawer = { open: false, docId: null, docs: [], content: '', loading: false, error: '', projectId: null };
let refDrawerSeq = 0;

// 分镜页这一轮渲染拿到的三份数据。表格里的"引用资产"要能按 id 反查名字、
// 点 chip 要知道去资产中心的哪个分类；作业列要按 shot_id 归组。
// 放在模块级是给 mount（）用——render 与 mount 是两次调用，靠 DOM 传对象
// 会把数据塞进 dataset；每次 render 整体覆盖，不跨项目残留。
let shotCache = { episodeId: null, shots: [], assets: [], jobs: [] };
let shotViewMode = 'table';

/* 编辑器状态。放在模块级而不是每次 render 重取：人正在写的东西不能被一次刷新抹掉。
 *
 * 2026-11-08 补一张**状态清单**（只写说明，变量不动）。这一屏有 9 个模块级变量，
 * 分散在 30 多行代码里读写；出问题时要翻半天才知道"这个值是谁设的、什么时候该清"。
 * 清单钉住三件事：谁写、什么时候有效、什么时候必须清。
 *
 *   draft        正文文本        输入事件写         同一篇文档内有效   切文档/换项目时重取
 *   draftFor     这份草稿属于谁  render 时设       ——                换文档必须重取（见下）
 *   draftVersion 版本令牌        打开与保存后更新   下一次保存前有效   409 时保留、用来对照
 *   serverCopy   409 拉下来的盘上那份  409 分支写  只在对照面板用     保存成功后清空
 *   notice       上次保存结果一句话    保存回执写  只活到下次操作      下次保存前覆盖
 *   lockWarn     别人持锁的提示        423 分支写  ——                解锁或换文档时清
 *   dirty        有未保存改动          输入置 true  与 draft 同寿命   保存成功置 false
 *   locking      抢锁只发一次          首次输入置   ——                保存/换文档后复位
 *
 * draftFor 记着这份草稿属于哪一份文档——换文档（含换项目、深链跳走再回来）必须重取，
 * 否则会出现"打开的是新文档、编辑器里是旧文档那段话"，看着像数据串了。
 *
 * 为什么没把它们并成一个 state 对象：这 9 个在文件里 30 多处读写，
 * 机械改成 editor.draft 只是换个前缀，没有减少理解成本，却制造一次大 diff
 * （这类纯改名的 diff 最容易在冲突里丢改动）。真正缺的是"谁写/何时清"的说明，
 * 上面这张表补的就是那个。 */
let draft = null;
let draftFor = null;
let draftVersion = null;      // 打开/上次保存时拿到的版本令牌
let serverCopy = null;        // 409 之后拉下来的"盘上现在这份"，用来对照
let notice = '';              // 上一次保存的结果，一句话
let lockWarn = '';            // 别人持锁的提示
window.addEventListener('beforeunload', (event) => {
  if (!dirty) return;
  event.preventDefault();
  event.returnValue = '';
});
let dirty = false;            // 有未保存改动
let locking = false;          // 首次输入时抢锁只发一次

/**
 * AI 操作（W11）。一次操作只活在一个 `ai` 对象里：
 *
 * - 打开弹窗时就把选区抄下来（`start/end/text`）。弹窗盖住正文之后，
 *   人不能再改选区，偏移必须固定在这份快照上，否则预览与写回会错位。
 * - `jobId` 一旦拿到就只认它：轮询、预览、应用都带着同一个号，
 *   页面重绘不会把"正在跑的那一条"弄丢。
 * - 关弹窗一定清定时器。留着的话，人已经走了，后台还在每 1.5 秒打一次接口。
 */
let ai = null;
let aiOptionsSeq = 0;
const AI_POLL_MS = 1500;

// 文本抽取（W13）。和 AI 改写分开：抽取的产物是候选，不是一份新正文，
// 因此它有自己的弹窗、自己的轮询与自己的"确认入库"动作。
let ex = null;
let exOptionsSeq = 0;
const EX_POLL_MS = 2000;


// 前端的操作表只决定"弹窗怎么显示"：能不能做、怎么做，仍由后端
// docai.OPERATIONS 说了算。scope=document 的两条（起草/续写）在界面上
// 也不给"选中段落"这个选项，免得选了又被后端悄悄改回全文。
const AI_OPS = {
  draft: { label: '起草', scope: 'document', hint: '按标题与要求起一段新正文，应用后替换整篇。' },
  expand: { label: '扩写', scope: 'any', hint: '把选中的段落写得更充分；没选中就处理全文。' },
  continue: { label: '续写', scope: 'document', hint: '紧接正文最后一句往后写，应用时追加到文末。' },
  polish: { label: '润色', scope: 'any', hint: '只改表达与节奏，不改事实和人物口吻。' },
  scriptify: { label: '剧本化', scope: 'any', hint: '把小说段落改成场景／动作／对白的剧本格式。' },
  prompt: { label: '提示词', scope: 'any', hint: '从正文提炼镜头提示词，每镜一行。' },
};

const AI_PRESETS = {
  draft: [
    { short: '去AI味', text: '去AI味：避开沈砚/林薇/顾言等高频套路名与公式化氛围描写，用自然生活化细节与克制留白推进剧情' },
    { short: '单集动画结构', text: '按单集动画结构起草：开场钩子、冲突推进、高潮画面与悬念收尾' },
    { short: '突出视觉动作', text: '突出视觉动作与环境氛围，减少纯心理独白' },
    { short: '紧凑出场', text: '节奏紧凑，人物出场时交代核心服饰与随身道具' },
    { short: '强冲突开场', text: '前三段内直接抛出核心矛盾或危机事件，快速抓人' },
    { short: '日漫热血节奏', text: '节奏明快有张力，动作与情绪层层递进，适合少年向/奇幻分镜' },
    { short: '悬疑冷峻风', text: '克制叙事、细节埋伏笔，用环境反差营造紧张压迫感' },
    { short: '控制篇幅800字', text: '篇幅精炼控制在 800 字左右，方便快速试稿与迭代' },
  ],
  expand: [
    { short: '去AI味', text: '去AI味：只补具体可信的感官与动作细节，不用夸张排比和翻译腔，保持时间与道具逻辑前后严密' },
    { short: '强化光影动作', text: '补充光影、环境细节与肢体动作，增强画面镜头感' },
    { short: '微表情与互动', text: '扩写人物微表情与环境互动，严格保留原有事实与时间顺序' },
    { short: '增强冲突张力', text: '强化冲突张力与节奏层次，不要新增原定之外的角色' },
    { short: '补足声音氛围', text: '适当补充环境音、器物声响与空间回响，增强沉浸感' },
    { short: '放慢高潮细节', text: '在关键转折或打斗瞬间放慢节奏，拆细动作连贯过程' },
    { short: '不增新设定', text: '严格沿用现有角色、地点与道具，不擅自引入新设定' },
  ],
  continue: [
    { short: '去AI味', text: '去AI味：拒绝强行连续反转与NPC式巧合，给人物留出真实情绪停顿与自然对白' },
    { short: '顺接留钩子', text: '顺接上文情绪与悬念推进冲突，在结尾留出下一场钩子' },
    { short: '保持人称口吻', text: '保持原有人称、口吻与世界观设定，多写可拍成画面的动作' },
    { short: '引入关键道具', text: '自然引入关键道具或场景变化，推动剧情进入高潮' },
    { short: '推进对手戏', text: '聚焦当下在场人物的正面交锋与试探，用对白和肢体推进关系' },
    { short: '切换下一场景', text: '自然收束当前片段并转场至下一个关键地点' },
    { short: '控制篇幅600字', text: '续写篇幅控制在 600 字左右，保持节奏紧凑不拖沓' },
  ],
  polish: [
    { short: '去AI味', text: '去AI味：删掉模板化比喻与翻译腔，修正时间/道具等物理逻辑漏洞，用真实口语和克制白描替代刻意反转堆砌' },
    { short: '精简对白', text: '精简冗余对白，让人物台词更口语自然且有性格区分' },
    { short: '打磨画面感', text: '打磨动词与感官描写，提升画面感但不增删原有情节' },
    { short: '冷峻紧凑风', text: '统一叙事语气为冷峻紧凑风格，保留全部人名与道具名' },
    { short: '保留第一人称', text: '严格保留第一人称视角与内心叙事口吻' },
    { short: '删减说教心理', text: '删去直白心理总结与说教旁白，改成可观察的动作反应' },
    { short: '增强情绪张力', text: '强化句式节奏与停顿留白，放大关键台词的情绪冲击力' },
    { short: '不增删剧情', text: '仅优化文字表达与语序，不增删任何事实、人物与事件' },
  ],
  scriptify: [
    { short: '标准分场格式', text: '按场次拆出场景头（时间/地点）、动作描写与对白，便于后续抽取分镜' },
    { short: '保留服饰道具', text: '保留全部角色服饰、关键道具与标志性动作，少写抽象心理活动' },
    { short: '精炼上口对白', text: '对白精炼上口，每个关键动作独立成句，节奏明快' },
    { short: '拆出景别提示', text: '在关键动作前适度标注远景/中景/特写等画面提示，方便转分镜' },
    { short: '单句一动作', text: '动作描写短句化，每句话只写一个清晰可见的肢体或镜头动作' },
    { short: '不遗漏原情节', text: '完整保留原文所有事件与转折，不删减关键信息' },
  ],
  prompt: [
    { short: '只写可见画面', text: '每镜明确主体动作、景别、运镜与光影氛围，只写画面可见信息' },
    { short: '统一外观称呼', text: '保持角色外观、服饰与关键道具称呼完全一致' },
    { short: '一镜一焦点', text: '拆分节奏清晰，每镜 1 个核心视觉焦点，避免单镜塞过多动作' },
    { short: '强调运镜节奏', text: '明确推/拉/摇/移/跟拍等运镜方式与景别切换' },
    { short: '突出光影色调', text: '补充主光源方向、冷暖对比与景深虚化等电影感视觉元素' },
    { short: '短平快分镜', text: '控制单镜时长感，多用短镜切分动作连贯性' },
  ],
};

const EX_PRESETS = [
  { short: '强画面分镜', text: '每场至少拆出 3～5 个强画面感镜头草稿' },
  { short: '外貌服饰道具', text: '重点提取角色外貌特征、服饰变化与关键随身道具' },
  { short: '严格原文证据', text: '严格保留原文逐字证据，不脑补未出现的人名和物件' },
  { short: '主要场景地点', text: '优先识别主要场景地点与跨场次重要标志物' },
];

const PRESET_STORAGE_KEYS = {
  ai: 'writing_presets_ai_v1',
  extract: 'writing_presets_ex_v1',
};

function loadCustomPresets(scopeKey) {
  try {
    const raw = window.localStorage?.getItem(PRESET_STORAGE_KEYS[scopeKey]);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.map((x) => String(x || '').trim()).filter(Boolean).slice(0, 8) : [];
  } catch {
    return [];
  }
}

function saveCustomPresets(scopeKey, list) {
  try {
    window.localStorage?.setItem(PRESET_STORAGE_KEYS[scopeKey], JSON.stringify(list.slice(0, 8)));
  } catch { /* 隐私模式或禁用存储时静默降级 */ }
}

function toggleInstructionText(cur, target) {
  const base = String(cur || '').trim();
  const item = String(target || '').trim();
  if (!item) return base;
  if (!base.includes(item)) {
    const merged = base ? `${base.replace(/[；;]+$/, '')}；${item}` : item;
    return merged.slice(0, 2000);
  }
  const parts = base.split(/[；;]+/).map((s) => s.trim()).filter(Boolean);
  const filtered = parts.filter((p) => p !== item);
  if (filtered.length < parts.length) return filtered.join('；');
  // 兜底：若被手工改写过分隔符导致未按分号拆出，直接局部移除并清理多余分号
  return base
    .replace(item, '')
    .replace(/[；;]{2,}/g, '；')
    .replace(/^[；;\s]+|[；;\s]+$/g, '');
}

function renderPresetRowHtml(presets, customList, currentText = '') {
  const cur = String(currentText || '');
  const sysChips = presets.map((item) => {
    const txt = typeof item === 'string' ? item : item.text;
    const short = typeof item === 'string' ? (txt.length > 14 ? txt.slice(0, 14) + '…' : txt) : item.short;
    const active = cur.includes(txt);
    return `
      <button type="button" class="chip ${active ? 'blue' : 'plain'}" data-preset-text="${escapeHtml(txt)}"
              data-preset-short="${escapeHtml(short)}" aria-pressed="${active ? 'true' : 'false'}"
              title="${escapeHtml(txt)}">+ ${escapeHtml(short)}</button>`;
  }).join('');
  const customChips = customList.map((txt, idx) => {
    const short = txt.length > 16 ? txt.slice(0, 16) + '…' : txt;
    const active = cur.includes(txt);
    return `
      <span class="chip ${active ? 'blue' : 'plain'}" title="${escapeHtml(txt)}">
        <button type="button" class="btn-link" data-preset-text="${escapeHtml(txt)}"
                data-preset-short="${escapeHtml(short)}" aria-pressed="${active ? 'true' : 'false'}"
                style="border:0;background:transparent;color:inherit;font:inherit;padding:0;cursor:pointer">+ ${escapeHtml(short)}</button>
        <button type="button" class="ai-preset-del" data-preset-del="${idx}" aria-label="删除常用要求">×</button>
      </span>`;
  }).join('');
  return `
    <div class="ai-presets">
      <span class="t-dim">快捷要求：</span>
      ${sysChips}
      ${customChips}
      <button type="button" class="btn xs" data-preset-save="1">+ 存为常用</button>
      <button type="button" class="btn xs" data-preset-clear="1">清空</button>
    </div>`;
}

function bindPresetRow(container, textareaEl, { scopeKey, onUpdate, rerender }) {
  if (!container || !textareaEl) return;
  const syncActive = () => {
    const cur = String(textareaEl.value || '');
    container.querySelectorAll('[data-preset-text]').forEach((btn) => {
      const txt = btn.dataset.presetText || '';
      const active = Boolean(txt && cur.includes(txt));
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      const wrapChip = btn.classList.contains('chip') ? btn : btn.closest('.chip');
      if (wrapChip) {
        wrapChip.classList.toggle('blue', active);
        wrapChip.classList.toggle('plain', !active);
      }
    });
  };
  textareaEl._syncPresets = syncActive;
  if (!textareaEl._presetInputBound) {
    textareaEl.addEventListener('input', () => textareaEl._syncPresets?.());
    textareaEl._presetInputBound = true;
  }
  container.querySelectorAll('[data-preset-text]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = toggleInstructionText(textareaEl.value, btn.dataset.presetText);
      textareaEl.value = next;
      onUpdate(next);
      syncActive();
      textareaEl.focus();
    });
  });
  container.querySelector('[data-preset-save]')?.addEventListener('click', () => {
    const val = textareaEl.value.trim().slice(0, 200);
    if (!val) { textareaEl.focus(); return; }
    const cur = loadCustomPresets(scopeKey).filter((item) => item !== val);
    cur.unshift(val);
    saveCustomPresets(scopeKey, cur.slice(0, 8));
    rerender();
  });
  container.querySelectorAll('[data-preset-del]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.presetDel);
      const cur = loadCustomPresets(scopeKey);
      cur.splice(idx, 1);
      saveCustomPresets(scopeKey, cur);
      rerender();
    });
  });
  container.querySelector('[data-preset-clear]')?.addEventListener('click', () => {
    textareaEl.value = '';
    onUpdate('');
    syncActive();
    textareaEl.focus();
  });
}

function bindRenameEpisodeModal(root, triggerSelector, resolveEpisodeId, onRenamed) {
  const modal = root.querySelector('#ep-rename-modal');
  if (!modal) return;
  const erTitle = root.querySelector('#er-title');
  const erSave = root.querySelector('#er-save');
  let targetEpId = null;
  const close = () => { modal.hidden = true; if (erSave) erSave.disabled = false; targetEpId = null; };
  root.querySelectorAll(triggerSelector).forEach((trigger) => {
    trigger.addEventListener('click', (e) => {
      e.stopPropagation();
      targetEpId = resolveEpisodeId(e.currentTarget);
      if (targetEpId == null) return;
      if (erTitle) erTitle.value = e.currentTarget.dataset.epTitle || '';
      modal.hidden = false;
      erTitle?.focus();
    });
  });
  const saveRename = async () => {
    const title = erTitle?.value.trim() || '';
    if (!title) { erTitle?.focus(); return; }
    const eid = targetEpId;
    if (eid == null) return;
    const ok = await run('修改集名', async () => {
      await api.updateEpisode(eid, title);
      await store.loadEpisodes(store.currentId);
    }, { btn: erSave });
    if (!ok) return;
    close();
    onRenamed();
  };
  erSave?.addEventListener('click', saveRename);
  erTitle?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); saveRename(); } });
  root.querySelector('#er-cancel')?.addEventListener('click', close);
  modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
  bindModalDismiss(modal, close);
}

function formatTotalDuration(totalSec) {
  const sec = Math.max(0, Math.round(Number(totalSec || 0)));
  if (sec < 60) return `${sec} 秒`;
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return rem ? `${min} 分 ${rem} 秒` : `${min} 分钟`;
}

function shotUpdatePayload(s, patch = {}) {
  return {
    summary: s.summary,
    prompt: s.prompt || '',
    duration: Number(s.duration || 5),
    shot_size: s.shot_size || '',
    camera_move: s.camera_move || '',
    style: s.style || '',
    transition: s.transition || 'cut',
    trim_in_ms: Number(s.trim_in_ms || 0),
    trim_out_ms: Number(s.trim_out_ms || 0),
    asset_ids: [...(s.asset_ids || [])],
    variant_ids: [...(s.variant_ids || [])],
    reference_requirements: Array.isArray(s.reference_requirements) ? s.reference_requirements : [],
    ...patch,
  };
}

function refDrawerHtml(titleLabel) {
  return `<aside class="card ref-drawer" id="ref-drawer-panel" ${refDrawer.open ? '' : 'hidden'} aria-label="${escapeHtml(titleLabel)}">
    <div class="card-head">
      <h2>${escapeHtml(titleLabel)}</h2>
      <span class="sub" id="ref-drawer-chars"></span>
      <div class="right"><button type="button" class="btn xs" id="ref-drawer-close">收起</button></div>
    </div>
    <div class="card-body u-pad-sm" style="padding:10px 14px;border-bottom:1px solid var(--line)">
      <select id="ref-drawer-doc" class="ctl sm"></select>
    </div>
    <pre class="ref-drawer-body" id="ref-drawer-body">载入中…</pre>
  </aside>`;
}

function mountRefDrawer(root, { wrapSelector, toggleSelector, preferredKind, episodeId, excludeDocId = null }) {
  const wrap = root.querySelector(wrapSelector);
  const panel = root.querySelector('#ref-drawer-panel');
  const toggleBtn = root.querySelector(toggleSelector);
  const selectEl = root.querySelector('#ref-drawer-doc');
  const bodyEl = root.querySelector('#ref-drawer-body');
  const charsEl = root.querySelector('#ref-drawer-chars');
  if (!wrap || !panel || !toggleBtn || !selectEl || !bodyEl) return;

  if (refDrawer.projectId !== store.currentId) {
    refDrawer.docId = null;
    refDrawer.docs = [];
    refDrawer.content = '';
    refDrawer.error = '';
    refDrawer.projectId = store.currentId;
  }

  const syncVisibility = () => {
    panel.hidden = !refDrawer.open;
    wrap.classList.toggle('has-ref', refDrawer.open);
    toggleBtn.classList.toggle('primary', refDrawer.open);
  };

  const paintContent = () => {
    if (refDrawer.loading) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = '载入中…';
      return;
    }
    if (refDrawer.error) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = refDrawer.error;
      return;
    }
    if (!refDrawer.docs.length) {
      if (charsEl) charsEl.textContent = '';
      bodyEl.textContent = '当前项目还没有可对照的稿件。';
      return;
    }
    if (charsEl) charsEl.textContent = `${charCount(refDrawer.content)} 字`;
    bodyEl.textContent = refDrawer.content || '（这篇文档目前还是空的）';
  };

  const loadContent = async (docId) => {
    const seq = ++refDrawerSeq;
    refDrawer.docId = docId;
    refDrawer.loading = true;
    refDrawer.error = '';
    paintContent();
    try {
      const data = await api.docContent(docId);
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.content = data.content || '';
      refDrawer.loading = false;
      paintContent();
    } catch (err) {
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.loading = false;
      refDrawer.error = `读取失败：${err.message}`;
      paintContent();
    }
  };

  const loadDocsAndPaint = async () => {
    const seq = ++refDrawerSeq;
    refDrawer.loading = true;
    refDrawer.error = '';
    paintContent();
    try {
      const all = await api.documents(store.currentId);
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      const rank = (d) => {
        const sameEp = episodeId != null && d.episode_id === episodeId ? 0 : (d.episode_id == null ? 1 : 2);
        const sameKind = d.kind === preferredKind ? 0 : 1;
        return [sameEp, sameKind, d.episode_seq || 0, d.id];
      };
      refDrawer.docs = all
        .filter((d) => d.id !== excludeDocId)
        .sort((a, b) => {
          const ra = rank(a);
          const rb = rank(b);
          return ra[0] - rb[0] || ra[1] - rb[1] || ra[2] - rb[2] || ra[3] - rb[3];
        });
      selectEl.innerHTML = refDrawer.docs.length
        ? refDrawer.docs.map((d) => {
            const ep = d.episode_seq ? `第${d.episode_seq}集` : '共用';
            return `<option value="${d.id}">[${escapeHtml(ep)}·${escapeHtml(KIND_LABEL[d.kind] || d.kind)}] ${escapeHtml(d.title)}</option>`;
          }).join('')
        : '<option value="">暂无可选文档</option>';
      if (!refDrawer.docs.length) {
        refDrawer.docId = null;
        refDrawer.loading = false;
        paintContent();
        return;
      }
      if (!refDrawer.docs.some((d) => d.id === refDrawer.docId)) {
        refDrawer.docId = refDrawer.docs[0].id;
      }
      selectEl.value = String(refDrawer.docId);
      await loadContent(refDrawer.docId);
    } catch (err) {
      if (seq !== refDrawerSeq || !panel.isConnected) return;
      refDrawer.loading = false;
      refDrawer.error = `拉取文档列表失败：${err.message}`;
      paintContent();
    }
  };

  syncVisibility();
  if (refDrawer.open) void loadDocsAndPaint();

  toggleBtn.addEventListener('click', () => {
    refDrawer.open = !refDrawer.open;
    syncVisibility();
    if (refDrawer.open) void loadDocsAndPaint();
  });
  root.querySelector('#ref-drawer-close')?.addEventListener('click', () => {
    refDrawer.open = false;
    syncVisibility();
  });
  selectEl.addEventListener('change', (e) => {
    const id = Number(e.target.value);
    if (Number.isFinite(id) && id > 0) void loadContent(id);
  });
}
// 作业状态的取值与配色在 js/validation.js（这一页原来是第二份，且与生成中心那份
// 逐字相同）。分镜表「作业」那一列的口径不变：状态本身由 Job 表说了算，镜头行只是读。
// `shot.status` 那一个候选（0004 带来的 todo|queued|done|failed）没有写入方，
// 拿它显示等于让界面说谎——0023 已经把它从表里摘掉了，这里也就只有一个真相源。
const isAiTerminal = (status) => JOB_TERMINAL.includes(status);

// 集状态。这一列 0004 建表时就有，但一直没有写入口；项目中心的
// "已定稿 N/M 集"就是它的聚合，所以入口放在这里——集的东家是创作中心
const EP_STATUS = { draft: ['草稿', 'gray'], active: ['在产', 'blue'], done: ['定稿', 'green'] };

// 文档三档。定稿不给冻住内容：那是 Review 闸口的事（W14），这里只是流程状态
const DOC_STATUS = { draft: ['草稿', 'gray'], polishing: ['润色中', 'blue'], finalized: ['定稿', 'green'] };
const DOC_STATUS_ORDER = ['draft', 'polishing', 'finalized'];

// 二级标签下标 → 文档类型。0 小说、1 剧本；2 是分镜（走 shot 表，不在这里）
const TAB_KIND = { 0: 'novel', 1: 'script' };
const KIND_LABEL = { novel: '小说', script: '剧本' };
const SHARED_DOC_PRESETS = ['系列圣经', '人物小传', '主线大纲', '写作规范'];

/** 字数：去掉结尾换行再数。

    服务端存的文件末尾一定有一个 \n（POSIX 文本，也是 diff 不挂
    "No newline at end of file" 的前提），把它算进字数会让同一段文字
    在"刚打完"和"刷新之后"显示差一个字。
 */
/**
 * 「这个数字是估算」那句话，由**服务端下发**（`docai.estimate_meta`）。
 *
 * 为什么不让前端写死一句：它跟 `estimate_quantity` 的算法是一体的——
 * 那句话里的「输入字数 + 输出上限」正是算法本身。放前端就是第二份真相，
 * 算法改了（比如以后换成真实分词）文案不会跟着改，于是界面开始说假话。
 * 服务端没下发就不显示：宁可不解释，也不要编一个口径出来。
 */
function estimateNote(o) {
  const note = (o && o.estimate_note) || '';
  if (!note) return '';
  const tag = (o && o.estimate_kind) === 'exact' ? '' : '预估';
  return `<p class="ai-estimate-note t-dim">${
    tag ? `<span class="chip gray u-fs-10">${tag}</span> ` : ''
  }${escapeHtml(note)}</p>`;
}

function charCount(text) {
  return String(text || '').replace(/\n+$/, '').length;
}

// 侧栏二级导航里分镜排第三（小说、剧本在前），渲染后高亮它

export default {
  subIndex: 2,

  async render() {
    const tab = getSub('writing') ?? 2;
    // 页内也摆一排切换器：窄屏侧栏的二级标签会收起，只靠它等于把功能藏了
    const subRow = subChipRow(['小说原文', '剧本改编', '分镜脚本'], tab);
    if (tab === 2) return renderShots(tab, subRow);
    return await renderDocs(tab, subRow);
  },

  mount(root) {
    const tab = getSub('writing') ?? 2;
    if (tab === 2) return mountShots(root);
    return mountDocs(root, tab);
  },
};

/* =======================================================================
   小说 / 剧本：文档列表 + 编辑器 + 版本历史
   ======================================================================= */

async function renderDocs(tab, subRow) {
  const project = store.current;
  if (!project) {
    return `<section class="view on">
      <div class="page-head"><h1>创作中心</h1><p>${KIND_LABEL[TAB_KIND[tab]]}</p>
        <div class="right">${subRow}</div></div>
      <div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>文档挂在项目下面，去项目中心建一个再回来。</p>
      </div></div>
    </section>`;
  }

  const kind = TAB_KIND[tab];
  let docs = [];
  let err = null;
  try { docs = await api.documents(project.id, kind); } catch (e) { err = e; }
  if (err) {
    return `<section class="view on">
      <div class="page-head"><h1>创作中心</h1><p>${KIND_LABEL[kind]}</p>
        <div class="right">${subRow}</div></div>
      <div class="card">${errorBox('这一页的文档', err)}</div>
    </section>`;
  }

  // 深链带进来的文档 id（地址形如 #writing/0/a12）。列表里没有就说明那条已经删了，
  // 退回列表而不是把编辑器停在一份不存在的稿子上
  const focus = getParam('writing');
  if (focus !== undefined && !Number.isNaN(Number(focus))) {
    if (docs.some((d) => d.id === Number(focus))) pickedDocId = Number(focus);
    setParam('writing', undefined);
  }
  if (!docs.some((d) => d.id === pickedDocId)) pickedDocId = docs.length ? docs[0].id : null;

  const current = docs.find((d) => d.id === pickedDocId) || null;
  const canWrite = store.can('doc:write');

  let body = '';
  let loadErr = null;
  if (current) {
    // 只有"这份文档还没读过"才拉正文：draft 里可能装着人正在写的东西，不能覆盖
    if (draft === null || draftVersion === null || draftFor !== current.id) {
      try {
        const data = await api.docContent(current.id);
        draft = data.content;
        draftVersion = data.version;
        draftFor = current.id;
        serverCopy = null;
        dirty = false;
      } catch (e) { loadErr = e; }
    }
    body = loadErr ? `<div class="card">${errorBox('这份正文', loadErr)}</div>` : editorHtml(current, tab);
  } else {
    body = `<div class="card"><div class="empty">
      <div class="empty-t">${docs.length ? '选一份来写' : '还没有' + KIND_LABEL[kind] + '文档'}</div>
      <p>${docs.length ? '左边点一份，或者新建一份。'
                       : (canWrite ? '新建一份，正文会落到工作区里并生成第一次提交。'
                                   : '等项目里有人建第一份——只读角色看不到新建钮。')}</p>
    </div></div>`;
  }

  // 只有编辑器真的渲染出来时才收目录：空态与正文读取失败时卡片里没有
  // 「▶ 目录」这个展开入口，收了就再也打不开（偏好本身仍保留，下次有正文时生效）
  const treeCollapsedNow = Boolean(docTreeCollapsed && current && !loadErr);

  // 目录树要列出「全项目共用 + 全部分集」：即使某集下现在 0 份文档，
  // 也按 seq 顺序把那一行摆出来（空集还能点「+」往里新建）。集清单是项目维度
  // 的事实，不随 kind 变；这里顺手拉一次，失败就按空集清单画，不挡页面。
  await store.loadEpisodes(project.id).catch(() => {});

  // 分组 = 文档自带的分组 ∪ store.episodes 的全部分集。
  // 顺序自己定：全项目共用在最前，分集按 seq 升序。
  const groups = [];
  const groupByKey = new Map();
  const ensureGroup = (key) => {
    let group = groupByKey.get(key);
    if (!group) {
      group = { key, epId: null, epTitle: '', title: '全项目共用', seq: 0, rows: [] };
      groupByKey.set(key, group);
      groups.push(group);
    }
    return group;
  };
  // 固定常驻「全项目共用」分组（即便 0 份也摆在最前，点 + 直接新建总纲/人物小传）
  ensureGroup('all');
  docs.forEach((d) => {
    const key = d.episode_id == null ? 'all' : String(d.episode_id);
    const group = ensureGroup(key);
    group.epId = d.episode_id ?? null;
    group.epTitle = d.episode_title || '';
    group.title = d.episode_title ? `第 ${d.episode_seq} 集 · ${d.episode_title}` : '全项目共用';
    group.seq = d.episode_id == null ? 0 : (d.episode_seq || 0);
    group.rows.push(d);
  });
  store.episodes.forEach((ep) => {
    const group = ensureGroup(String(ep.id));
    group.epId = ep.id;
    group.epTitle = ep.title || '';
    group.title = `第 ${ep.seq} 集 · ${ep.title}`;
    group.seq = ep.seq || 0;
  });
  groups.sort((a, b) => (a.epId == null ? 0 : 1) - (b.epId == null ? 0 : 1) || (a.seq - b.seq));
  let epDisplaySeq = 0;
  groups.forEach((g) => {
    if (g.epId != null) {
      epDisplaySeq += 1;
      g.title = `第 ${epDisplaySeq} 集 · ${g.epTitle}`;
    }
  });

  const docRow = (d) => {
    const [label, tone] = DOC_STATUS[d.status] || [d.status, 'gray'];
    return `
      <div class="t doc-tree-row ${d.id === pickedDocId ? 'on' : ''}" data-doc="${d.id}"
           ${canWrite ? 'draggable="true"' : ''}
           data-doc-title="${escapeHtml(d.title)}" data-doc-ep="${d.episode_id ?? ''}">
        <span class="doc-status-dot tone-${tone}" title="状态：${escapeHtml(label)}" aria-label="状态：${escapeHtml(label)}"></span>
        <span class="doc-tree-title" title="${escapeHtml(d.title)}">${escapeHtml(d.title)}</span>
        <span class="doc-tree-actions">
          ${d.lock_holder_name && d.lock_holder_id !== store.user?.id
            ? `<span class="chip amber" title="锁到 ${escapeHtml(d.lock_expires_at)}，超时自己松开">
                 ${escapeHtml(d.lock_holder_name)} 在改</span>` : ''}
          ${canWrite ? `<button type="button" class="btn xs doc-row-rename"
                data-tree-doc-rename="${d.id}" data-doc-title="${escapeHtml(d.title)}" data-doc-ep="${d.episode_id ?? ''}"
                title="修改标题">改名</button>` : ''}
          <button type="button" class="btn xs danger" data-del-doc="${d.id}" data-title="${escapeHtml(d.title)}"
                  ${canWrite ? '' : 'disabled'}>删</button>
        </span>
      </div>`;
  };

  const sharedPresetsHtml = (rows) => {
    const taken = new Set(rows.map((r) => String(r.title || '').trim()));
    const rest = SHARED_DOC_PRESETS.filter((t) => !taken.has(t));
    if (!rest.length) return '';
    return `<div class="doc-shared-presets">${rest.map((t) => `
      <button type="button" class="btn xs doc-shared-preset-btn" data-quick-shared-doc="${escapeHtml(t)}"
              title="一键新建「${escapeHtml(t)}」并直接打开编辑">+ ${escapeHtml(t)}</button>`).join('')}</div>`;
  };

  const list = groups.map((g) => `
    <div class="doc-group-wrap" data-drop-ep="${g.epId ?? ''}">
      <div class="grp doc-group"${canWrite && g.epId != null ? ` draggable="true" data-drag-ep="${g.epId}"` : ''}>
        <span class="doc-group-title" title="${escapeHtml(g.title)}">${escapeHtml(g.title)}</span>
        <span class="doc-group-meta">
          ${canWrite && g.epId != null
            ? `<button type="button" class="btn xs danger doc-group-del" data-tree-ep-del="${g.epId}" data-ep-label="${escapeHtml(g.title)}" data-doc-count="${g.rows.length}" title="删除这一集">删</button>
               <button type="button" class="btn xs doc-group-rename" data-tree-ep-rename="${g.epId}" data-ep-title="${escapeHtml(g.epTitle)}" title="修改分集名称">改名</button>`
            : ''}
          ${canWrite ? `<button type="button" class="btn xs doc-group-add" data-tree-ep-add="${g.epId ?? ''}" data-ep-label="${escapeHtml(g.title)}" title="在此分组下新增文档" aria-label="新增文档">+</button>` : ''}
        </span>
      </div>
      ${g.rows.length === 0 && (g.epId != null || !canWrite) ? `<div class="doc-group-empty t-dim">${
        g.epId == null ? '暂无共用文档' : (canWrite ? '暂无文档，点 + 新增' : '暂无文档')
      }</div>` : ''}
      ${g.rows.map(docRow).join('')}
      ${g.epId == null && canWrite ? sharedPresetsHtml(g.rows) : ''}
    </div>`).join('');

  const treeEmpty = `<p class="hint u-pad-hint">这一类还没有稿子。${
    canWrite ? '<button type="button" class="btn xs" data-tree-ep-add="" title="新建一份文档" aria-label="新建文档">＋ 新建</button>' : ''
  }</p>`;
  const statusLegend = '<div class="doc-status-legend t-dim"><span><i class="doc-status-dot tone-gray"></i>草稿</span><span><i class="doc-status-dot tone-blue"></i>润色中</span><span><i class="doc-status-dot tone-green"></i>定稿</span></div>';

  return `
  <section class="view on writing-doc-view">
    <div class="page-head">
      <h1>创作中心</h1>
      <p>${KIND_LABEL[kind]} · ${escapeHtml(project.name)}${current ? ' / ' + escapeHtml(current.title) : ''}</p>
      <div class="right">${subRow}</div>
    </div>

    <div class="as-split doc-split${treeCollapsedNow ? ' is-tree-collapsed' : ''}" id="doc-split">
      <div class="card tree">
        <div class="grp u-grp-split doc-tree-head">
          <span>${KIND_LABEL[kind]}文档</span>
          <span class="doc-tree-head-actions">
            ${canWrite ? '<button type="button" class="btn sm primary doc-icon-btn" id="doc-ep-new" title="新建一集" aria-label="新建一集">+</button>' : ''}
          </span>
        </div>
        ${groups.length ? list : treeEmpty}
        ${current ? `<div class="doc-matched-assets" id="doc-matched-assets">
          <div class="grp doc-group" title="自动匹配正文中已建档的角色／场景／道具；可点右上角「抽取」识别入库"><span>命中资产</span><span class="t-dim" id="doc-matched-count">…</span></div>
          <div id="doc-matched-list" class="doc-matched-list" hidden></div>
          ${statusLegend}
        </div>` : statusLegend}
      </div>
      <div class="doc-tree-edge-rail">
        <button type="button" class="doc-tree-edge-toggle" id="doc-tree-toggle"
                aria-expanded="${treeCollapsedNow ? 'false' : 'true'}"
                title="${treeCollapsedNow ? '展开左侧目录' : '收起左侧目录'}"
                aria-label="${treeCollapsedNow ? '展开左侧目录' : '收起左侧目录'}">
          <span class="doc-tree-edge-arrow" aria-hidden="true">${treeCollapsedNow ? '›' : '‹'}</span>
        </button>
      </div>
      <div class="work-main-wrap${tab === 1 && refDrawer.open ? ' has-ref' : ''}" id="doc-work-wrap">
        ${body}
        ${tab === 1 ? refDrawerHtml('对照小说原文') : ''}
      </div>
    </div>

    ${newDocModal(project.id)}
    ${editDocMetaModal()}
    ${renameEpisodeModal()}
    ${newEpisodeModal()}
    ${aiModalHtml()}
    ${extractModalHtml()}
  </section>`;
}

function docStatusRollerInner(status) {
  const idx = Math.max(0, DOC_STATUS_ORDER.indexOf(status));
  const curKey = DOC_STATUS_ORDER[idx];
  const nextKey = DOC_STATUS_ORDER[(idx + 1) % DOC_STATUS_ORDER.length];
  const prevKey = DOC_STATUS_ORDER[(idx + DOC_STATUS_ORDER.length - 1) % DOC_STATUS_ORDER.length];
  const [curLabel, tone] = DOC_STATUS[curKey] || [escapeHtml(status), 'gray'];
  const [nextLabel] = DOC_STATUS[nextKey] || [nextKey];
  const [prevLabel] = DOC_STATUS[prevKey] || [prevKey];
  return {
    curKey, nextKey, curLabel, nextLabel, prevLabel, tone,
    html: `<span class="dsr-viewport">
      <span class="dsr-peek left" aria-hidden="true">${escapeHtml(nextLabel.slice(0, 1))}</span>
      <span class="dsr-incoming" aria-hidden="true">${escapeHtml(nextLabel)}</span>
      <span class="dsr-cur">${escapeHtml(curLabel)}</span>
      <span class="dsr-peek right" aria-hidden="true">${escapeHtml(prevLabel.slice(0, 1))}</span>
    </span>`,
  };
}

function editorHtml(doc, tab) {
  const canWrite = store.can('doc:write');
  const heldByOther = doc.lock_holder_name && doc.lock_holder_id !== store.user?.id;
  const st = docStatusRollerInner(doc.status);
  return `
  <div class="card">
    <div class="card-head">
      <h2 id="doc-editor-title" data-doc-ep="${doc.episode_id ?? ''}">${escapeHtml(doc.title)}</h2>
      <span class="sub">${escapeHtml(doc.rel_path)}</span>
      <div class="right">
        ${tab === 1 ? `<button type="button" class="btn sm${refDrawer.open ? ' primary' : ''}" id="doc-ref-toggle" title="右侧同屏只读对照同集或全项目小说原文">对照原稿</button>` : ''}
        ${canWrite ? `
          <button type="button" id="doc-status" class="doc-status-roller tone-${st.tone}"
                  data-status="${escapeHtml(st.curKey)}"
                  aria-label="当前状态：${escapeHtml(st.curLabel)}，点击切换为${escapeHtml(st.nextLabel)}"
                  title="点击滑动切换为「${escapeHtml(st.nextLabel)}」（左：下一状态「${escapeHtml(st.nextLabel)}」 · 右：上一状态「${escapeHtml(st.prevLabel)}」）">${st.html}</button>
          <button class="btn sm" id="doc-ai"
                  title="起草／扩写／续写／润色／剧本化／提示词；结果先看 diff，确认后才写回">AI 改写</button>
          <button class="btn sm" id="doc-extract"
                  title="从正文抽取角色／场景／道具／镜头候选；证据要逐字对得上，人确认后才入资产">抽取</button>
          <span class="doc-save-group"><span class="chip ${dirty ? 'amber' : 'green'}" id="doc-dirty" role="status">${dirty ? '未保存' : '与盘上一致'}</span>
          <button class="btn sm primary" id="doc-save" ${canWrite ? '' : 'disabled'}>保存</button></span>`
        : `<span class="chip gray" title="只读角色没有编辑文档的权限">${label}</span>`}
        <button class="btn sm" id="doc-hist">版本</button>
      </div>
    </div>

    ${lockWarn || (heldByOther && !lockWarn) ? `<div class="bar warn">
        ${escapeHtml(lockWarn || `${doc.lock_holder_name} 正在编辑这一份（锁到 ${doc.lock_expires_at} 自己松开）。
        现在写不会覆盖对方——保存会被后端拦住，直到对方保存或锁过期。`)}
      </div>` : ''}

    ${serverCopy !== null ? `<div class="bar bad">
        <p><b>版本冲突。</b>你手上的令牌对应的正文已经不是盘上这一份了（有人在你之后保存过，
        或者在编辑器外面改过）。下面左边是你正在写的，右边是现在盘上的。</p>
        <div class="cmp">
          <div><span class="grp">我这边的草稿（还没存）</span>
            <pre class="diff keep">${escapeHtml(draft ?? '')}</pre></div>
          <div><span class="grp">工作区里现在这份</span>
            <pre class="diff">${escapeHtml(serverCopy)}</pre></div>
        </div>
        <p class="row u-gap-8">
          <button class="btn sm" id="doc-conflict-use">用盘上这份，丢掉我的草稿</button>
          <button class="btn sm" id="doc-conflict-refresh">刷新版本令牌</button>
        </p>
        <p class="hint u-text-left">「刷新版本令牌」＝ 对照过了，确认要用我这边这份覆盖盘上那份。</p>
      </div>` : ''}

    ${notice ? `<div class="bar ok">${escapeHtml(notice)}</div>` : ''}

    <textarea id="doc-text" class="ctl doc-area" spellcheck="false"
              ${canWrite ? '' : 'readonly'} placeholder="在这里写正文……">${escapeHtml(draft ?? '')}</textarea>

    <div class="card-body u-card-foot u-foot-bar">
      <span class="sub" id="doc-count">${charCount(draft)} 字</span>
      <span class="sub" id="doc-commit">${doc.git_commit ? '当前提交 ' + doc.git_commit.slice(0, 8) : '还没有提交记录'}</span>
      <span class="sub u-ml-auto" id="doc-updated" data-created="${escapeHtml(doc.created_at)}">创建 ${escapeHtml(doc.created_at)}
        · 改动 ${escapeHtml(doc.updated_at)}</span>
    </div>

    <div id="doc-hist-panel" hidden class="card-body u-bt">
      <p class="hint u-text-left">版本历史来自工作区的 Git 仓库，最多列最近 30 次。</p>
      <div id="doc-hist-list"><span class="sub">载入中…</span></div>
      <pre id="doc-diff" class="diff" hidden></pre>
    </div>
  </div>`;
}

function resetEditor() {
  draft = null; draftFor = null; draftVersion = null; serverCopy = null;
  notice = ''; lockWarn = ''; dirty = false; locking = false;
  closeAi();
}

/**
 * AI 弹窗的外壳。里面的内容分两幕：先填要求与确认计价，提交后原地换成
 * 预览（diff + 应用）。为什么不另开一个弹窗：换窗会让人以为"刚才那一步
 * 已经写进去了"，而实际上正文此刻一个字都没动。
 */
function mountDocs(root, tab) {
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));
  const canWrite = store.can('doc:write');
  bindSubChips(root, async (i) => {
    if (!(await guardEdit({ view: 'writing', project: store.currentId, sub: i }))) return;
    if (i !== tab) resetEditor();          // 换的是另一类文档，草稿不能跟着带过去
    setSub('writing', i);
    refresh();
  });
  // 复数：集/镜那一屏可能同时出现两张错误卡（:1346 与 :1506），
  // 只绑第一颗等于第二颗是死的（2026-11-10 自查）。
  bindRetryButtons(root, refresh);

  /* ---------- 左侧目录收起／展开（原地切类，绝不重绘） ----------
     只改 #doc-split 的类与边缘手柄 #doc-tree-toggle 的箭头方向。绝不派
     app:refresh：整页重绘会重建 textarea，未保存的草稿、光标位置和
     输入法组合态都会跟着没——而「收起目录」恰恰是打字途中用的。 */
  const splitEl = root.querySelector('#doc-split');
  const toggleBtn = root.querySelector('#doc-tree-toggle');
  const applyTreeCollapsed = () => {
    if (splitEl) splitEl.classList.toggle('is-tree-collapsed', docTreeCollapsed);
    if (toggleBtn) {
      const tip = docTreeCollapsed ? '展开左侧目录' : '收起左侧目录';
      toggleBtn.setAttribute('aria-expanded', docTreeCollapsed ? 'false' : 'true');
      toggleBtn.setAttribute('title', tip);
      toggleBtn.setAttribute('aria-label', tip);
      const arrow = toggleBtn.querySelector('.doc-tree-edge-arrow');
      if (arrow) arrow.textContent = docTreeCollapsed ? '›' : '‹';
    }
  };
  toggleBtn?.addEventListener('click', () => {
    docTreeCollapsed = !docTreeCollapsed;
    applyTreeCollapsed();
  });

  /* ---------- 列表：选一份、删一份 ---------- */
  root.querySelectorAll('[data-doc]').forEach((el) => {
    el.addEventListener('click', async (e) => {
      if (e.target.closest('button')) return;
      const id = Number(el.dataset.doc);
      if (id === pickedDocId) return;
      if (!(await guardEdit({ view: 'writing', project: store.currentId, sub: tab, document: id }))) return;
      resetEditor();
      pickedDocId = id;
      openDetail('writing', id);           // 地址带上文档 id，刷新/粘贴回得来
    });
  });

  /* ---------- 目录树拖拽：支持文档跨集移动 & 分集拖动调序 ---------- */
  if (canWrite) {
    let dragState = null;
    const rows = root.querySelectorAll('.doc-tree-row[draggable="true"]');
    const epHeaders = root.querySelectorAll('.doc-group[data-drag-ep]');
    const wraps = root.querySelectorAll('.doc-group-wrap');
    const clearDragState = () => {
      root.querySelectorAll('.doc-tree-row.is-dragging').forEach((row) => row.classList.remove('is-dragging'));
      wraps.forEach((wrap) => wrap.classList.remove('is-drop-target', 'is-drop-ep', 'is-dragging-ep'));
      dragState = null;
    };

    rows.forEach((row) => {
      row.addEventListener('dragstart', (e) => {
        if (e.target.closest('button')) {
          e.preventDefault();
          return;
        }
        e.stopPropagation();
        dragState = {
          kind: 'doc',
          id: Number(row.dataset.doc),
          title: row.dataset.docTitle || '',
          epId: row.dataset.docEp ? Number(row.dataset.docEp) : null,
        };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', `doc:${dragState.id}`);
        row.classList.add('is-dragging');
      });
      row.addEventListener('dragend', clearDragState);
    });

    epHeaders.forEach((hdr) => {
      hdr.addEventListener('dragstart', (e) => {
        if (e.target.closest('button, .doc-tree-row')) {
          e.preventDefault();
          return;
        }
        const epId = Number(hdr.dataset.dragEp);
        if (!Number.isFinite(epId)) return;
        dragState = { kind: 'ep', id: epId };
        e.dataTransfer.effectAllowed = 'move';
        e.dataTransfer.setData('text/plain', `ep:${epId}`);
        hdr.closest('.doc-group-wrap')?.classList.add('is-dragging-ep');
      });
      hdr.addEventListener('dragend', clearDragState);
    });

    wraps.forEach((wrap) => {
      const targetEpId = wrap.dataset.dropEp ? Number(wrap.dataset.dropEp) : null;
      wrap.addEventListener('dragover', (e) => {
        if (!dragState) return;
        if (dragState.kind === 'doc') {
          if (targetEpId === dragState.epId) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          wraps.forEach((other) => other.classList.toggle('is-drop-target', other === wrap));
        } else if (dragState.kind === 'ep') {
          if (targetEpId == null || targetEpId === dragState.id) return;
          e.preventDefault();
          e.dataTransfer.dropEffect = 'move';
          wraps.forEach((other) => other.classList.toggle('is-drop-ep', other === wrap));
        }
      });
      wrap.addEventListener('dragleave', (e) => {
        if (!wrap.contains(e.relatedTarget)) {
          wrap.classList.remove('is-drop-target', 'is-drop-ep');
        }
      });
      wrap.addEventListener('drop', async (e) => {
        e.preventDefault();
        wrap.classList.remove('is-drop-target', 'is-drop-ep');
        if (!dragState) return;
        if (dragState.kind === 'doc') {
          if (targetEpId === dragState.epId) return;
          const doc = dragState;
          const ok = await run('移动分集', () => api.updateDocument(doc.id, {
            title: doc.title,
            episode_id: targetEpId,
          }));
          if (ok) refresh();
        } else if (dragState.kind === 'ep') {
          if (targetEpId == null || targetEpId === dragState.id) return;
          const curOrder = [...wraps]
            .map((w) => (w.dataset.dropEp ? Number(w.dataset.dropEp) : null))
            .filter((id) => id != null);
          const fromIdx = curOrder.indexOf(dragState.id);
          const toIdx = curOrder.indexOf(targetEpId);
          if (fromIdx < 0 || toIdx < 0 || fromIdx === toIdx) return;
          const nextOrder = [...curOrder];
          const [moved] = nextOrder.splice(fromIdx, 1);
          nextOrder.splice(toIdx, 0, moved);
          const ok = await run('调整集序', async () => {
            await api.reorderEpisodes(store.currentId, nextOrder);
            await store.loadEpisodes(store.currentId);
          });
          if (ok) refresh();
        }
      });
    });
  }

  root.querySelectorAll('[data-del-doc]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const id = Number(btn.dataset.delDoc);
      if (!(await confirmDanger({
        title: '删除文档',
        body: `确定删除 <b>${escapeHtml(btn.dataset.title)}</b>？正文会从工作区里摘掉，`
            + '但那一稿还留在 Git 历史里，说一声就能找回。',
        okText: '删除',
      }))) return;
      const ok = await run('删除', () => api.deleteDocument(id));
      if (!ok) return;
      if (id === pickedDocId) { resetEditor(); pickedDocId = null; closeDetail('writing'); }
      refresh();
    });
  });

  /* ---------- 全项目共用：一键新建并直接进入编辑器 ---------- */
  root.querySelectorAll('[data-quick-shared-doc]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const title = btn.dataset.quickSharedDoc;
      let created = null;
      const ok = await run('新建', async () => {
        created = await api.createDocument(store.currentId, {
          kind: TAB_KIND[tab],
          title,
          episode_id: null,
          content: '',
        }, { btn });
      });
      if (!ok || !created) return;
      resetEditor();
      pickedDocId = created.id;
      refresh();
    });
  });

  /* ---------- 新建（弹窗）：低频动作不占主页面 ---------- */
  const modal = root.querySelector('#nd-modal');
  if (modal) {
    const headEl = root.querySelector('#nd-head');
    const titleEl = root.querySelector('#nd-title');
    const titlePresetsEl = root.querySelector('#nd-title-presets');
    const bodyEl = root.querySelector('#nd-body');
    const saveBtn = root.querySelector('#nd-save');
    let newDocTargetEpId = null;
    const close = () => { modal.hidden = true; saveBtn.disabled = false; };

    const renderTitlePresets = () => {
      titlePresetsEl.innerHTML = SHARED_DOC_PRESETS.map((t) => `
        <button type="button" class="btn xs nd-title-preset-btn"
                data-nd-title-preset="${escapeHtml(t)}">${escapeHtml(t)}</button>`).join('');
      titlePresetsEl.querySelectorAll('[data-nd-title-preset]').forEach((btn) => {
        btn.addEventListener('click', () => {
          titleEl.value = btn.dataset.ndTitlePreset || '';
          titleEl.focus();
        });
      });
    };

    const openNewDoc = (presetEpId, groupLabel) => {
      newDocTargetEpId = presetEpId;
      headEl.textContent = groupLabel ? `新建文档 · ${groupLabel}` : '新建文档';
      titleEl.value = ''; bodyEl.value = '';
      titlePresetsEl.hidden = newDocTargetEpId != null;
      if (newDocTargetEpId == null) renderTitlePresets();
      modal.hidden = false;
      titleEl.focus();
    };

    // 分组右侧的「+」与空态里的「＋ 新建」都走这里：记录目标分组后直接开新建文档弹窗
    root.querySelectorAll('[data-tree-ep-add]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const raw = btn.dataset.treeEpAdd;
        const epId = raw != null && raw !== '' && Number.isFinite(Number(raw)) ? Number(raw) : null;
        openNewDoc(epId, btn.dataset.epLabel);
      });
    });

    const create = async () => {
      const title = titleEl.value.trim();
      if (!title) { titleEl.focus(); return; }
      let created = null;
      const ok = await run('新建', async () => {
        created = await api.createDocument(store.currentId, {
          kind: TAB_KIND[tab],
          title,
          episode_id: newDocTargetEpId,
          content: bodyEl.value,
        }, { btn: saveBtn });
      });
      if (!ok || !created) return;           // 失败时弹窗留着，填的字还在
      close();
      resetEditor();
      pickedDocId = created.id;
      refresh();
    };
    saveBtn?.addEventListener('click', create);
    root.querySelector('#nd-cancel')?.addEventListener('click', close);
    modal.addEventListener('click', (e) => { if (e.target === modal) close(); });
    bindModalDismiss(modal, close);
  }

  /* ---------- 修改文档标题（不重置编辑器未保存草稿） ---------- */
  const metaModal = root.querySelector('#dm-modal');
  if (metaModal) {
    const titleEl = root.querySelector('#dm-title');
    const saveBtn = root.querySelector('#dm-save');
    // 目录树里的「改名」可以指向任意文档，显式记录目标与原分集，避免保存时换集。
    let metaTargetDocId = null;
    let metaTargetDocEp = null;
    const close = () => {
      metaModal.hidden = true;
      saveBtn.disabled = false;
      metaTargetDocId = null;
      metaTargetDocEp = null;
    };

    root.querySelectorAll('[data-tree-doc-rename]').forEach((btn) => {
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const docId = Number(btn.dataset.treeDocRename);
        if (!Number.isFinite(docId)) return;
        const epAttr = btn.dataset.docEp;
        metaTargetDocId = docId;
        metaTargetDocEp = epAttr ? Number(epAttr) : null;
        titleEl.value = btn.dataset.docTitle || '';
        metaModal.hidden = false;
        titleEl.focus();
      });
    });

    const saveMeta = async () => {
      if (metaTargetDocId == null) return;
      const title = titleEl.value.trim();
      if (!title) { titleEl.focus(); return; }
      const ok = await run('保存文档信息', () => api.updateDocument(metaTargetDocId, {
        title,
        episode_id: metaTargetDocEp,
      }), { btn: saveBtn });
      if (!ok) return;
      close();
      refresh();
    };
    saveBtn?.addEventListener('click', saveMeta);
    root.querySelector('#dm-cancel')?.addEventListener('click', close);
    metaModal.addEventListener('click', (e) => { if (e.target === metaModal) close(); });
    bindModalDismiss(metaModal, close);
  }

  /* ---------- 新建一集（弹窗）：目录树右上角「+」 ---------- */
  const epNewModal = root.querySelector('#ep-new-modal');
  if (epNewModal) {
    const enTitle = root.querySelector('#en-title');
    const enSave = root.querySelector('#en-save');
    const close = () => { epNewModal.hidden = true; if (enSave) enSave.disabled = false; if (enTitle) enTitle.value = ''; };

    root.querySelector('#doc-ep-new')?.addEventListener('click', () => {
      if (enTitle) enTitle.value = '';
      epNewModal.hidden = false;
      enTitle?.focus();
    });

    const saveNewEpisode = async () => {
      const title = enTitle?.value.trim() || '';
      if (!title) { enTitle?.focus(); return; }
      let created = null;
      const ok = await run('新建一集', async () => {
        created = await api.createEpisode(store.currentId, title);
        await store.loadEpisodes(store.currentId);
      }, { btn: enSave });
      if (!ok || !created) return;
      close();
      refresh();          // 新建的空分集立刻出现在左侧目录树里
    };
    enSave?.addEventListener('click', saveNewEpisode);
    enTitle?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); saveNewEpisode(); } });
    root.querySelector('#en-cancel')?.addEventListener('click', close);
    epNewModal.addEventListener('click', (e) => { if (e.target === epNewModal) close(); });
    bindModalDismiss(epNewModal, close);
  }

  bindRenameEpisodeModal(
    root,
    '[data-tree-ep-rename]',
    (el) => {
      const id = Number(el.dataset.treeEpRename);
      return Number.isFinite(id) ? id : null;
    },
    refresh,
  );

  root.querySelectorAll('[data-tree-ep-del]').forEach((btn) => {
    btn.addEventListener('click', async (e) => {
      e.stopPropagation();
      const delId = Number(btn.dataset.treeEpDel);
      if (!Number.isFinite(delId)) return;
      const docN = Number(btn.dataset.docCount || 0);
      const sure = await confirmDanger({
        title: '删除创作单元',
        body: `确定删除 <b>${escapeHtml(btn.dataset.epLabel || '这一集')}</b>？`
            + `${docN > 0 ? `它名下的 <b>${docN}</b> 份${KIND_LABEL[tab === 1 ? 'script' : 'novel']}稿件、` : '它名下的稿件、'}`
            + `镜头、合成与产线运行会一并移除，此操作不可撤销（稿件正文可在 Git 历史中找回）。`,
        okText: '删除',
      });
      if (!sure) return;
      const ok = await run('删除', async () => {
        await api.deleteEpisode(delId);
        await store.loadEpisodes(store.currentId);
      });
      if (!ok) return;
      const curEpAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
      if (curEpAttr && Number(curEpAttr) === delId) {
        resetEditor();
        pickedDocId = null;
      }
      refresh();
    });
  });

  if (tab === 1) {
    const epAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
    mountRefDrawer(root, {
      wrapSelector: '#doc-work-wrap',
      toggleSelector: '#doc-ref-toggle',
      preferredKind: 'novel',
      episodeId: epAttr ? Number(epAttr) : null,
      excludeDocId: pickedDocId,
    });
  }

  /* ---------- 编辑器 ---------- */
  const ta = root.querySelector('#doc-text');
  if (!ta) return;
  const docId = pickedDocId;
  const countEl = root.querySelector('#doc-count');
  const saveBtn = root.querySelector('#doc-save');

  /* ---------- 左侧下半区：本文命中资产速查 ----------
     资产清单只拉一次（资产变动后整页刷新会重来），打字时只在本地重扫
     ta.value。防抖回调只重画 #doc-matched-count / #doc-matched-list，
     绝不碰 textarea —— 光标、选区和输入法组合态都不受影响。 */
  const docsPanel = root.querySelector('#doc-split');
  let matchedAssets = [];
  let matchedReady = false;
  let matchedTimer = null;

  // 参与匹配的词：资产名与别名里长度 >= 2 的，大小写无关
  const keywordsOf = (a) => [a.name, ...(Array.isArray(a.aliases) ? a.aliases : [])]
    .map((k) => String(k || '').trim())
    .filter((k) => k.length >= 2);

  const matchedHits = () => {
    const hay = String(ta.value || '').toLowerCase();
    if (!hay) return [];
    return matchedAssets.filter((a) => keywordsOf(a).some((k) => hay.includes(k.toLowerCase())));
  };

  const matchedItemHtml = (a) => {
    const kindLabel = ASSET_KIND_LABELS[a.kind] || a.kind || '资产';
    const summary = String(a.summary || a.consistency_prompt || '').replace(/\s+/g, ' ').trim();
    return `
      <div class="doc-matched-item" data-matched-asset="${a.id}" role="button" tabindex="0"
           title="${escapeHtml(`${kindLabel} · ${a.name || ''}${summary ? ' · ' + summary : ''}`)}">
        <span class="doc-matched-head">
          <span class="chip gray doc-matched-kind">${escapeHtml(kindLabel)}</span>
          <span class="doc-matched-name">${escapeHtml(a.name || '')}</span>
        </span>
        <span class="doc-matched-summary">${escapeHtml(summary || '还没有简介')}</span>
      </div>`;
  };

  const paintMatched = () => {
    const countEl = root.querySelector('#doc-matched-count');
    const listEl = root.querySelector('#doc-matched-list');
    if (!countEl || !listEl) return;
    if (!matchedReady) {
      countEl.textContent = '…';
      listEl.hidden = true;
      listEl.innerHTML = '';
      return;
    }
    const hits = matchedHits();
    countEl.textContent = `${hits.length} 项`;
    if (!hits.length) {
      listEl.hidden = true;
      listEl.innerHTML = '';
      return;
    }
    listEl.hidden = false;
    listEl.innerHTML = hits.map(matchedItemHtml).join('');
    listEl.querySelectorAll('[data-matched-asset]').forEach((el) => {
      const jump = () => {
        const id = Number(el.dataset.matchedAsset);
        if (Number.isFinite(id)) openDetail('assets', id);
      };
      el.addEventListener('click', jump);
      el.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); jump(); }
      });
    });
  };

  const scheduleMatched = () => {
    if (matchedTimer) clearTimeout(matchedTimer);
    matchedTimer = setTimeout(() => {
      matchedTimer = null;
      if (!docsPanel?.isConnected) return;
      paintMatched();
    }, 250);
  };

  const loadMatchedAssets = async () => {
    try {
      const list = await api.assets(store.currentId);
      if (!docsPanel?.isConnected) return;
      matchedAssets = Array.isArray(list) ? list : [];
      matchedReady = true;
      paintMatched();
    } catch {
      // 静默兜底：资产清单读不到不该挡住写作，也不弹错误框
      if (!docsPanel?.isConnected) return;
      matchedAssets = [];
      matchedReady = true;
      const countEl = root.querySelector('#doc-matched-count');
      const listEl = root.querySelector('#doc-matched-list');
      if (countEl) countEl.textContent = '—';
      if (listEl) { listEl.hidden = true; listEl.innerHTML = ''; }
    }
  };
  void loadMatchedAssets();

  const setDirty = (v) => {
    dirty = v;
    const chip = root.querySelector('#doc-dirty');
    if (chip) {
      chip.className = 'chip ' + (v ? 'amber' : 'green');
      chip.textContent = v ? '未保存' : '与盘上一致';
    }
  };

  ta.addEventListener('input', () => {
    draft = ta.value;
    countEl.textContent = `${charCount(ta.value)} 字`;
    setDirty(true);
    // 只做局部重扫：250ms 防抖，落点在 #doc-matched-*，不重绘编辑器
    scheduleMatched();
    // 一开始打字就顺手拿锁：界面能在别人那边显示"谁在改"，
    // 而不是等到保存被 423 挡回来才发现有人在写同一份
    if (!locking && draftVersion !== null) {
      locking = true;
      api.lockDocument(docId)
        .then((r) => {
          if (r.state === 'held') {
            lockWarn = `${r.holder_name} 正在编辑这一份（锁到 ${r.expires_at} 自己松开）。`
                     + '现在保存会被后端拦住，不会被覆盖。';
            paintBars(root);
          }
        })
        .catch(() => { locking = false; });   // 拿锁失败不挡住打字：保存那一关还有后端把关
    }
  });

  let statusBusy = false;
  root.querySelector('#doc-status')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    if (statusBusy) return;
    statusBusy = true;
    const cur = btn.dataset.status || 'draft';
    const next = DOC_STATUS_ORDER[(DOC_STATUS_ORDER.indexOf(cur) + 1) % DOC_STATUS_ORDER.length];
    btn.classList.add('is-sliding');
    const animWait = new Promise((r) => setTimeout(r, 230));
    let ok = false;
    try {
      const [res] = await Promise.all([
        run('改状态', async () => {
          await api.setDocumentStatus(docId, next);
          await store.load();                 // 项目中心的"已定稿"计数跟着走
        }, { btn }),
        animWait,
      ]);
      ok = Boolean(res);
    } finally {
      statusBusy = false;
    }
    if (!btn.isConnected) return;
    btn.classList.remove('is-sliding');
    if (!ok) return;
    const st = docStatusRollerInner(next);
    btn.className = `doc-status-roller tone-${st.tone}`;
    btn.dataset.status = st.curKey;
    btn.setAttribute('aria-label', `当前状态：${st.curLabel}，点击切换为${st.nextLabel}`);
    btn.title = `点击滑动切换为「${st.nextLabel}」（左：下一状态「${st.nextLabel}」 · 右：上一状态「${st.prevLabel}」）`;
    btn.innerHTML = st.html;
    const treeDot = root.querySelector(`.tree [data-doc="${docId}"] .doc-status-dot`);
    if (treeDot) {
      treeDot.className = `doc-status-dot tone-${st.tone}`;
      treeDot.setAttribute('title', `状态：${st.curLabel}`);
      treeDot.setAttribute('aria-label', `状态：${st.curLabel}`);
    }
  });

  let saving = false;
  const save = async () => {
    if (saving) return false;
    saving = true;
    const submitted = ta.value;
    const version = draftVersion;
    if (saveBtn) {
      saveBtn.disabled = true;
      saveBtn.textContent = '保存中';
    }
    notice = '';
    try {
      const out = await api.saveDocContent(docId, submitted, version);
      if (draftFor !== docId || !ta.isConnected) return false;
      draft = ta.value;
      draftVersion = out.version;
      serverCopy = null;
      setDirty(ta.value !== submitted);
      // 底部那行"当前提交 / 改动"要当场换掉：不换的话刚存完还写着旧的提交号与旧时间，
      // 人对着它没法判断这次到底存没存上（提示条只活到下一次操作）
      const commitEl = root.querySelector('#doc-commit');
      if (commitEl) {
        commitEl.textContent = out.git_commit
          ? `当前提交 ${out.git_commit.slice(0, 8)}` : '还没有提交记录';
      }
      const updEl = root.querySelector('#doc-updated');
      if (updEl) {
        updEl.textContent = `创建 ${updEl.dataset.created} · 改动 ${out.updated_at}`;
      }
      notice = out.changed
        ? `已保存并提交（${(out.git_commit || '').slice(0, 8)}）`
        : '内容和上一版一样，没有产生新提交';
      if (dirty) notice += '；保存期间的新改动尚未保存';
      lockWarn = '';
      // 按钮自己亮一下：这一屏的保存是高频动作，每次弹 toast 会烦；
      // 而只靠「未保存」chip 从琥珀变绿，人未必往那儿看。
      pulseSaved(saveBtn);
      await store.load();
    } catch (err) {
      if (draftFor !== docId || !ta.isConnected) return false;
      if (err.status === 409) {
        // 不覆盖、也不自动合并：把人正在写的东西留着，另把盘上那份取下来对照
        notice = '';
        lockWarn = '';
        try { serverCopy = (await api.docContent(docId)).content; } catch { serverCopy = '（取不到）'; }
      } else if (err.status === 423) {
        lockWarn = err.message;
      } else {
        notice = '';
        lockWarn = `${err.message}`;
      }
    } finally {
      saving = false;
      if (saveBtn) {
        saveBtn.disabled = false;
        saveBtn.textContent = '保存';
      }
      if (ta.isConnected) paintBars(root);
    }
    return !dirty;
  };
  const editorProject = store.currentId;
  setEditSession({
    dirty: () => dirty || saving,
    matches: (target) => target.view === 'writing' && target.project === editorProject && target.sub === tab && (target.document == null || target.document === docId),
    save, discard: resetEditor, cancel: () => { setSub('writing', tab); setParam('writing', undefined); window.dispatchEvent(new CustomEvent('app:refresh')); },
  });
  saveBtn?.addEventListener('click', save);
  ta.addEventListener('keydown', (e) => {
    // Cmd/Ctrl+S：写稿的人一定会按它。浏览器自己的"保存网页"不能放出来
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      if (saveBtn && !saveBtn.disabled) save();
    }
  });

  root.querySelector('#doc-conflict-use')?.addEventListener('click', () => {
    // 这一步会丢自己的草稿，所以二次确认
    confirmDanger({
      title: '用盘上这份',
      body: '你这边<b>没保存的草稿会被丢掉</b>，编辑器换成工作区里现在这份。',
      okText: '丢掉我的草稿',
    }).then((sure) => {
      if (!sure) return;
      draft = serverCopy;
      api.docContent(docId)
        .then((d) => { if (pickedDocId === docId) draftVersion = d.version; })
        .catch(() => {});   // 令牌没换成：下次保存照样撞 409，那一屏会教人怎么补救
      serverCopy = null;
      setDirty(false);
      refresh();
    });
  });
  root.querySelector('#doc-conflict-refresh')?.addEventListener('click', async () => {
    // 只换令牌，不换文本：等于"我对照过了，确认用我这份覆盖"
    const d = await api.docContent(docId).catch(() => null);
    if (!d) return;
    if (pickedDocId !== docId) return;   // 等的期间切走了：别把旧文档的令牌写到新文档上
    draftVersion = d.version;
    serverCopy = null;
    notice = '版本令牌已更新。再点「保存」会用你这边这份覆盖盘上那份。';
    refresh();
  });

  /* ---------- 版本历史 ---------- */
  const histBtn = root.querySelector('#doc-hist');
  const panel = root.querySelector('#doc-hist-panel');
  histBtn?.addEventListener('click', async () => {
    panel.hidden = !panel.hidden;
    if (panel.hidden) return;
    const listEl = root.querySelector('#doc-hist-list');
    try {
      const vs = await api.docVersions(docId);
      listEl.innerHTML = vs.length ? vs.map((v) => `
        <div class="ver" data-ver="${escapeHtml(v.commit)}">
          <span class="mono v-sha">${escapeHtml(v.commit.slice(0, 8))}</span>
          <span class="v-subj" title="${escapeHtml(v.subject)}">${escapeHtml(v.subject)}</span>
          <span class="v-when">${escapeHtml(v.at)} · ${escapeHtml(v.author)}</span>
          <button class="btn sm" data-diff>看差异</button>
        </div>`).join('') : '<p class="hint u-text-left">还没有提交记录。</p>';
      listEl.querySelectorAll('[data-ver]').forEach((row) => {
        row.addEventListener('click', async () => {
          const pre = root.querySelector('#doc-diff');
          pre.hidden = false;
          pre.textContent = '载入中…';
          try {
            pre.textContent = (await api.docDiff(docId, row.dataset.ver)).diff;
          } catch (err) { pre.textContent = `读不到这一版：${err.message}`; }
        });
      });
    } catch (err) {
      listEl.innerHTML = `<p class="t-bad">${escapeHtml(err.message)}</p>`;
    }
  });

  /* ---------- AI 改写（W11） ---------- */
  const aiModal = root.querySelector('#ai-modal');
  if (aiModal) {
    const openAi = async () => {
      // 有没保存的改动先问一句：AI 以**盘上**正文为基准，
      // 直接提交再应用，编辑器里那些字会被覆盖，而后端从来没收到过它们。
      if (dirty && !(await confirmDanger({
        title: '先保存再做 AI',
        body: '这一份还有<b>没保存的改动</b>。AI 读的是工作区里那一份；'
            + '直接开始的话，应用结果时这些改动会被覆盖。',
        okText: '丢掉改动，继续',
      }))) return;
      const start = ta.selectionStart ?? 0;
      const end = ta.selectionEnd ?? 0;
      const selected = ta.value.slice(start, end);
      const docTitle = root.querySelector('.card-head h2')?.textContent?.trim() || '未命名';
      const epAttr = root.querySelector('#doc-editor-title')?.dataset.docEp;
      const currentEpId = epAttr ? Number(epAttr) : null;
      closeAi();
      const hasContent = charCount(ta.value) >= 20;
      ai = {
        docId,
        docTitle,
        scriptTitle: `${docTitle}（剧本）`.slice(0, 80),
        operation: hasContent ? 'polish' : 'draft',
        scope: selected.trim() ? 'selection' : 'document',
        start, end, text: selected,
        instruction: '',
        assetIds: [],
        availableAssets: [],
        assetsLoaded: false,
        assetsTouched: false,
        includeDefaultAffixes: true,
        provider: null,
        model: null,
        availableModels: [],
        loadingModel: false,
        refDocIds: [],
        refDocs: [],
        refDocsLoaded: false,
        refDocsTouched: false,
        currentEpId,
        options: null,
        error: '',
        jobId: null, preview: null, timer: null, busy: false,
      };
      aiModal.hidden = false;
      paintAiForm(root);
      loadAiRefDocs(root);
    };
    root.querySelector('#doc-ai')?.addEventListener('click', openAi);
    aiModal.addEventListener('click', (e) => {
      if (e.target === aiModal) closeAi();
    });
    bindModalDismiss(aiModal, closeAi);
  }

  /* ---------- 抽取候选（W13） ---------- */
  const exModal = root.querySelector('#ex-modal');
  if (exModal) {
    const openEx = async () => {
      // 抽取读的是盘上正文；没保存的改动没进文件，抽出来会缺这一截
      if (dirty && !(await confirmDanger({
        title: '先保存再抽取',
        body: '这一份还有<b>没保存的改动</b>。抽取读的是工作区里那一份，'
            + '现在开始的话，编辑器里这些字不会进候选。',
        okText: '丢掉改动，继续',
      }))) return;
      closeEx();
      ex = {
        docId, pid: store.currentId, options: null, run: null,
        items: [], assets: [], episodes: [], targetEpisodeId: null,
        kind: 'character', error: '', busy: false,
        instruction: '', confirm: false, force: false, timer: null,
        selectedProvider: '', selectedModel: '', availableModels: [], loadingModel: false,
      };
      exModal.hidden = false;
      paintEx(root);
      await loadExOptions(root);
    };
    root.querySelector('#doc-extract')?.addEventListener('click', openEx);
    exModal.addEventListener('click', (e) => { if (e.target === exModal) closeEx(); });
    bindModalDismiss(exModal, closeEx);
  }

  // 换页/换文档后防抖还没落地：定时器自己会看 isConnected，这里再兜一次
  return () => {
    if (matchedTimer) clearTimeout(matchedTimer);
  };
}

function closeEx() {
  if (ex?.timer) clearTimeout(ex.timer);
  ex = null;
  const modal = document.getElementById('ex-modal');
  if (modal) modal.hidden = true;
}

const EX_FIELDS = {
  character: [['role', '定位'], ['appearance', '外形'], ['personality', '性格'],
              ['suggested_prompt', '建议提示词']],
  scene: [['time_of_day', '时间'], ['weather', '天气'], ['description', '描述'],
          ['suggested_prompt', '建议提示词']],
  prop: [['description', '描述'], ['suggested_prompt', '建议提示词']],
  shot: [['scene', '场景'], ['summary', '内容'], ['shot_size', '景别'],
         ['camera_move', '运镜'], ['duration_hint', '秒'], ['asset_refs', '引用']],
};

async function loadExOptions(root) {
  if (!ex) return;
  const target = ex;                 // 抓住这一次的对象，别在 await 之后再读全局
  try {
    const [options, assets, eps] = await Promise.all([
      api.extractOptions(target.pid, target.docId),
      api.assets(target.pid),
      api.episodes(target.pid).catch(() => []),
    ]);
    target.options = options;
    target.selectedProvider = options.provider || '';
    target.selectedModel = options.model || '';
    target.availableModels = Array.isArray(options.available_models) ? options.available_models : [];
    target.loadingModel = false;
    target.assets = assets;
    target.episodes = eps;
    const docEp = options?.episode_id ?? null;
    if (docEp != null && eps.some((e) => e.id === docEp)) {
      target.targetEpisodeId = docEp;
    } else if (store.currentEpisodeId && eps.some((e) => e.id === store.currentEpisodeId)) {
      target.targetEpisodeId = store.currentEpisodeId;
    } else {
      target.targetEpisodeId = eps[0]?.id ?? null;
    }
  } catch (err) {
    target.error = err.message;
  }
  // 关弹窗会把 ex 置 null；这时候这一轮的结果已经没有归宿了，paint 也就不用再画
  if (ex !== target) return;
  paintEx(root);
}

function exModelGridHtml() {
  const o = ex?.options;
  if (!o) return '';
  const listed = Array.isArray(ex.availableModels) ? ex.availableModels : [];
  // 老服务端或异常响应没有仓库列表时，至少保留当前模型这张可说明状态的卡。
  const models = listed.length ? listed : [o];
  return models.map((m) => {
    // 选中态与 options 同步；切换请求进行中则先高亮目标卡，不整窗重绘。
    const on = ex.loadingModel
      ? m.provider === ex.selectedProvider && m.model === ex.selectedModel
      : m.provider === o.provider && m.model === o.model;
    const healthy = m.health_state === 'ok';
    const priceText = m.execution_mode === 'local'
      ? '本地免费'
      : `${formatMoney(m.unit_price_micros, m.currency)} / ${unitLabel(m.unit)}`;
    const healthText = m.health_detail || m.health_state || '未返回健康详情';
    const title = `健康：${healthText}\n定价来源：${m.source || '未提供'}`;
    return `
      <button type="button" class="ex-model-card${on ? ' on' : ''}${healthy ? '' : ' is-unhealthy'}"
              data-ex-model-card="1" data-ex-provider="${escapeHtml(m.provider)}"
              data-ex-model="${escapeHtml(m.model)}" aria-pressed="${on ? 'true' : 'false'}"
              title="${escapeHtml(title)}">
        <span class="ex-model-head">
          <i class="ex-model-dot ${healthy ? 'ok' : 'warn'}" aria-hidden="true"></i>
          <span class="ex-model-name">${escapeHtml(m.model_label || m.model)}</span>
          ${m.is_default ? '<span class="ex-model-default">默认</span>' : ''}
        </span>
        <span class="ex-model-meta">${escapeHtml(m.provider_label || m.provider)} · ${escapeHtml(priceText)}</span>
      </button>`;
  }).join('');
}

function exPriceHtml(o, detailsOpen = false) {
  const current = (ex?.availableModels || []).find(
    (m) => m.provider === o.provider && m.model === o.model,
  ) || o;
  const modelName = current.model_label || o.model;
  const health = o.health_state === 'ok'
    ? '<span class="chip green">可用</span>'
    : `<span class="chip amber">${escapeHtml(o.health_state)}</span>`;
  const unit = escapeHtml(unitLabel(o.unit));
  if (o.execution_mode === 'local') {
    return `
      <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
        <summary class="ai-price-summary">
          <span class="ai-price-main"><b>${escapeHtml(modelName)}</b>${health}</span>
          <span class="ai-price-cost"><b>本地免费</b><span class="ai-price-toggle">明细 ▾</span></span>
        </summary>
        <div class="ai-price">
          <div><span class="grp">健康详情</span>${escapeHtml(o.health_detail || '运行正常')}</div>
          <div><span class="grp">本次输入</span><b>${o.chars}</b> 字</div>
          <div class="ai-source"><span class="grp">来源</span>
            <span class="t-dim">${escapeHtml(o.source || '未提供')}</span></div>
        </div>
      </details>`;
  }
  const priceText = formatMoney(o.unit_price_micros, o.currency);
  const quantity = Number(o.estimated_quantity || 0);
  const costText = formatMoney(Math.round(quantity * Number(o.unit_price_micros || 0)), o.currency);
  return `
    <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
      <summary class="ai-price-summary">
        <span class="ai-price-main"><b>${escapeHtml(modelName)}</b>${health}</span>
        <span class="ai-price-cost"><span class="t-dim">预计 ${o.estimated_quantity} ${unit}</span>
          <b>${costText}</b><span class="ai-price-toggle">明细 ▾</span></span>
      </summary>
      <div class="ai-price">
        <div><span class="grp">单价（清单价）</span><b>${priceText}</b> / ${unit}</div>
        <div><span class="grp">预计用量</span><b>${o.estimated_quantity}</b> ${unit}</div>
        <div><span class="grp">预计费用</span><b>${costText}</b></div>
        <div><span class="grp">健康详情</span>${escapeHtml(o.health_detail || '运行正常')}</div>
        ${estimateNote(o)}
        <div class="ai-source"><span class="grp">价格来源</span>
          <span class="t-dim">${escapeHtml(o.source || '未提供')}</span></div>
      </div>
    </details>`;
}

/** 模型切换只动网格、报价与操作栏，保留指令、勾选状态及明细展开状态。 */
function syncExModelView(root, { repaintModels = false } = {}) {
  if (!ex?.options || ex.run) return;
  const o = ex.options;
  const grid = root.querySelector('#ex-model-grid');
  if (grid) {
    if (repaintModels) grid.innerHTML = exModelGridHtml();
    grid.classList.toggle('is-loading', ex.loadingModel);
    grid.setAttribute('aria-busy', ex.loadingModel ? 'true' : 'false');
    grid.querySelectorAll('[data-ex-model-card]').forEach((btn) => {
      const on = ex.loadingModel
        ? btn.dataset.exProvider === ex.selectedProvider && btn.dataset.exModel === ex.selectedModel
        : btn.dataset.exProvider === o.provider && btn.dataset.exModel === o.model;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  const loading = root.querySelector('#ex-model-loading');
  if (loading) loading.textContent = ex.loadingModel ? '正在获取模型报价…' : '';
  const priceBox = root.querySelector('#ex-price');
  if (priceBox) {
    const wasOpen = Boolean(priceBox.querySelector('details.ai-price-details')?.open);
    priceBox.classList.toggle('is-loading', ex.loadingModel);
    priceBox.innerHTML = exPriceHtml(o, wasOpen);
  }
  const confirmWrap = root.querySelector('#ex-confirm-wrap');
  if (confirmWrap) confirmWrap.hidden = o.execution_mode === 'local';
  const start = root.querySelector('#ex-start');
  if (start) start.disabled = ex.loadingModel || o.health_state !== 'ok';
  const errEl = root.querySelector('#ex-error');
  if (errEl) errEl.textContent = ex.error || '';
}

async function selectExModel(root, provider, model) {
  if (!ex?.options || ex.loadingModel) return;
  const target = ex;
  if (provider === target.options.provider && model === target.options.model) return;
  const previous = { provider: target.options.provider, model: target.options.model };
  target.selectedProvider = provider;
  target.selectedModel = model;
  target.loadingModel = true;
  target.error = '';
  syncExModelView(root);
  const seq = ++exOptionsSeq;
  try {
    const options = await api.extractOptions(store.currentId, target.docId, { provider, model });
    if (ex !== target || exOptionsSeq !== seq) return;
    // 只替换报价与模型清单；instruction / force 仍留在原表单和 ex 状态中。
    target.options = options;
    target.selectedProvider = options.provider || provider;
    target.selectedModel = options.model || model;
    const incoming = Array.isArray(options.available_models) ? options.available_models : [];
    target.availableModels = incoming.length ? incoming : target.availableModels;
    target.loadingModel = false;
    syncExModelView(root, { repaintModels: true });
  } catch (err) {
    if (ex !== target || exOptionsSeq !== seq) return;
    target.selectedProvider = previous.provider;
    target.selectedModel = previous.model;
    target.loadingModel = false;
    target.error = `模型报价没取到：${err.message}`;
    syncExModelView(root);
  }
}

function paintEx(root) {
  const body = root.querySelector('#ex-body');
  const actions = root.querySelector('#ex-actions');
  if (!body || !actions || !ex) return;
  const err = ex.error ? `<p class="modal-err">${escapeHtml(ex.error)}</p>` : '';
  if (!ex.options) {
    // **取不到报价时让人自己填，但明说是预估**（2026-11-10 裁定，F11）。
    //
    // 原来这里只有一句"正在取计价与健康…"（取失败就永远停在这句），
    // 于是服务端一抖，这个弹窗就彻底没法提交了——哪怕用户其实知道大概花多少。
    // 现在的口径：服务端算不出来，就把"数量 × 单价"交给填的人，
    // 但**必须打成预估**，进库时也按预估记账，不能混进官方价那本账。
    //
    // 关键约束：人工填的预估**不写 unit_price_micros 冒充官方价**。
    // `services/extract_candidates.py` 会用清单里的官方价逐项校验，
    // 填错就 422「单价与清单里的官方价不一致」——所以人工预估在这里
    // 只用于"让人心里有数"，真要提交仍得等报价回来。这样不会出现
    // "界面答应了、服务端拒了"的落差。
    body.innerHTML = ex.error
      ? `<p class="modal-meta">报价没取到：${escapeHtml(ex.error)}</p>
         <p class="ai-estimate-note t-dim">
           <span class="chip amber u-fs-10">预估</span>
           这一笔的真实费用要以供应商账单为准；报价恢复后才能提交（数量与单价必须由服务端核）。</p>
         ${err}`
      : `<p class="modal-meta">正在取计价与健康…</p>${err}`;
    actions.innerHTML = `<button class="btn" id="ex-retry">重试取价</button>
      <button class="btn" id="ex-close">关闭</button>`;
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-retry')?.addEventListener('click',
      () => { ex.error = ''; paintEx(root); loadExOptions(root); });
    return;
  }
  const o = ex.options;
  if (!ex.run) {
    const isLocal = o.execution_mode === 'local';
    body.innerHTML = `
      <p class="modal-meta ex-form-intro">
        <span>抽取角色／场景／道具／镜头，候选确认后才入库。</span>
        <span class="ex-doc-compact">《${escapeHtml(o.doc_title)}》 · ${o.chars} 字</span>
      </p>
      <div class="ai-price-head ex-model-heading">
        <span class="modal-label">选择本次抽取模型</span>
        <span class="t-dim ex-model-loading" id="ex-model-loading"></span>
      </div>
      <div class="ex-model-grid" id="ex-model-grid" aria-label="本次抽取模型"
           aria-busy="false">${exModelGridHtml()}</div>
      <div id="ex-price" class="ai-price-compact ex-price-compact">${exPriceHtml(o)}</div>
      <label class="modal-label" for="ex-instruction">额外要求（可不填，最多 2000 字）</label>
      <div id="ex-presets-wrap">${renderPresetRowHtml(EX_PRESETS, loadCustomPresets('extract'), ex.instruction)}</div>
      <textarea id="ex-instruction" class="ctl" rows="2" maxlength="2000"
                placeholder="例如：只抽这一章出场的人物；镜头按段落切">${escapeHtml(ex.instruction)}</textarea>
      ${ex.force ? `<label class="ai-confirm">
        <input type="checkbox" id="ex-force" checked>
        <span>忽略 24 小时缓存，强制重新抽取</span>
      </label>` : ''}
      <p class="modal-err" id="ex-error">${escapeHtml(ex.error)}</p>`;
    actions.innerHTML = `
      <div class="ai-actions-bar">
        <label class="ai-confirm-inline" id="ex-confirm-wrap" ${isLocal ? 'hidden' : ''}>
          <input type="checkbox" id="ex-confirm" ${ex.confirm ? 'checked' : ''}>
          <span>我确认这次按供应商计费（同正文与要求 24 小时内不重复扣费）</span>
        </label>
        <div class="ai-actions-btns">
          <button class="btn" id="ex-close">取消</button>
          <button class="btn primary" id="ex-start"
                  ${ex.loadingModel || o.health_state !== 'ok' ? 'disabled' : ''}>开始抽取</button>
        </div>
      </div>`;
    const exTa = body.querySelector('#ex-instruction');
    const syncExPresets = () => {
      const wrap = body.querySelector('#ex-presets-wrap');
      if (!wrap || !exTa) return;
      wrap.innerHTML = renderPresetRowHtml(EX_PRESETS, loadCustomPresets('extract'), ex.instruction);
      bindPresetRow(wrap, exTa, {
        scopeKey: 'extract',
        onUpdate: (v) => { if (ex) ex.instruction = v; },
        rerender: syncExPresets,
      });
    };
    syncExPresets();
    body.querySelector('#ex-model-grid')?.addEventListener('click', (e) => {
      const btn = e.target.closest('[data-ex-model-card]');
      if (!btn) return;
      selectExModel(root, btn.dataset.exProvider, btn.dataset.exModel);
    });
    exTa?.addEventListener('input', (e) => {
      ex.instruction = e.target.value;
    });
    actions.querySelector('#ex-confirm')?.addEventListener('change', (e) => {
      ex.confirm = e.target.checked;
    });
    body.querySelector('#ex-force')?.addEventListener('change', (e) => {
      ex.force = e.target.checked;
    });
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-start')?.addEventListener('click', () => submitEx(root));
    return;
  }

  const run = ex.run;
  if (run.status === 'pending') {
    body.innerHTML = `
      <p class="modal-meta">作业 <b>#${run.job_id}</b> 已入队；模型跑完后候选才会出现。</p>
      <div class="ai-status"><span class="chip blue">${escapeHtml(run.status_label)}</span>
        <span class="t-dim">每 2 秒看一次状态</span></div>
      ${err}`;
    actions.innerHTML = '<button class="btn" id="ex-close">收起</button>';
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    return;
  }
  if (run.status === 'failed' || run.status === 'parse_failed') {
    body.innerHTML = `
      <div class="bar bad">${escapeHtml(run.note || run.error_message || '这次抽取没有成功')}</div>
      <p class="modal-meta">原文与资产都没有被改。可以调整要求后重跑一次。</p>${err}`;
    actions.innerHTML = `
      <button class="btn" id="ex-close">关闭</button>
      <button class="btn primary" id="ex-again">重新抽取</button>`;
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    actions.querySelector('#ex-again')?.addEventListener('click', () => {
      ex.run = null; ex.items = []; ex.error = ''; paintEx(root);
    });
    return;
  }

  if (run.stale) {
    // 原文在抽取之后改过：证据偏移对的是旧版，不能拿它入库
    body.innerHTML = `<div class="bar bad">文档在抽取之后被改过，这批候选的证据已失配；
      只能看，不能入库。需要就重新抽一次。</div>`;
    actions.innerHTML = '<button class="btn" id="ex-close">关闭</button>';
    actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
    return;
  }

  const kinds = ['character', 'scene', 'prop', 'shot'];
  // 资产类型译名从 enums.js 取；`shot` 不是资产类型（只是这一屏的分组维度），留本地。
  const labels = { ...ASSET_KIND_LABELS, shot: '镜头' };
  const list = ex.items.filter((i) => i.kind === ex.kind);
  const tabs = kinds.map((k) => {
    const n = ex.items.filter((i) => i.kind === k).length;
    return `<button type="button" class="chip ${k === ex.kind ? 'blue' : 'plain'}"
              data-ex-kind="${k}">${labels[k]} ${n}</button>`;
  }).join('');
  const pendingShots = ex.kind === 'shot' ? list.filter((i) => i.status === 'pending') : [];
  const pendingAssetCount = ex.items.filter((i) => i.kind !== 'shot' && i.status === 'pending').length;
  const fixedEpId = o.episode_id ?? null;
  const fixedEp = fixedEpId != null ? ex.episodes.find((e) => e.id === fixedEpId) : null;
  const pendingAssetBanner = ex.kind === 'shot' && pendingShots.length && pendingAssetCount > 0
    ? `<div class="bar warn">还有 ${pendingAssetCount} 条角色／场景／道具候选未入库。建议先入库或合并资产再导入镜头，导入时会自动按名称绑定引用。</div>` : '';
  const targetEpisodeBar = ex.kind === 'shot' && pendingShots.length
    ? (fixedEpId != null
        ? `<p class="modal-meta">目标创作单元：<b>${escapeHtml(fixedEp ? `第 ${fixedEp.seq} 集 · ${fixedEp.title}` : `分集 #${fixedEpId}`)}</b>（继承当前文档所属分集）</p>`
        : (ex.episodes.length
            ? `<div class="row u-gap-8 u-mt-6"><label for="ex-shot-ep">目标创作单元</label>
                <select id="ex-shot-ep" class="ctl sm u-w-auto">
                  ${ex.episodes.map((ep) => `<option value="${ep.id}"${ep.id === ex.targetEpisodeId ? ' selected' : ''}>第 ${ep.seq} 集 · ${escapeHtml(ep.title)}</option>`).join('')}
                </select></div>`
            : `<div class="bar warn">当前项目还没有创作单元，请先新建一集后再导入镜头。</div>`))
    : '';
  const shotBar = ex.kind === 'shot' && pendingShots.length
    ? `<div class="row u-between u-wrap u-gap-8 u-mt-8" id="ex-shot-bar">
        <div class="row u-gap-8">
          <button type="button" class="btn xs" id="ex-shot-all">全选待入库 (${pendingShots.length})</button>
          <button type="button" class="btn xs" id="ex-shot-none">全不选</button>
        </div>
        <span class="t-desc" id="ex-shot-count">已选 ${pendingShots.length} / ${pendingShots.length} 镜</span>
      </div>` : '';
  const cards = list.map((item) => exCard(item, root)).join('')
    || '<p class="hint u-text-left">这一类没有候选。</p>';
  const exportBtn = ex.kind === 'shot' && list.length
    ? `<a class="btn sm" target="_blank" rel="noopener"
          href="/api/extract/runs/${run.id}/shots.md">导出 Markdown</a>` : '';
  const canImportShots = fixedEpId != null || ex.targetEpisodeId != null;
  const importShotsBtn = ex.kind === 'shot' && pendingShots.length
    ? `<button type="button" class="btn primary sm" id="ex-import-shots" ${canImportShots ? '' : 'disabled'}>🎬 导入选中镜头 (${pendingShots.length})</button>` : '';
  const dedupedBanner = run.deduped
    ? `<div class="bar ok row u-between u-wrap u-gap-8">
        <span>已命中 24 小时内同正文、同模型、同额外要求的抽取缓存（未重复计费）。</span>
        <button type="button" class="btn xs" id="ex-force-rerun">忽略缓存重新抽取</button>
      </div>` : '';
  body.innerHTML = `
    ${dedupedBanner}
    <div class="row u-between u-wrap u-gap-8">
      <div class="ai-ops" id="ex-kinds">${tabs}</div>
      <span class="t-desc">共 ${ex.items.length} 条 · 待处理 ${run.counts.pending} ·
        已入库 ${run.counts.accepted} · 已合并 ${run.counts.merged} · 已驳回 ${run.counts.rejected}</span>
    </div>
    <p class="modal-meta">${escapeHtml(run.note || '')}</p>
    ${pendingAssetBanner}
    ${targetEpisodeBar}
    ${shotBar}
    <div class="ex-list">${cards}</div>
    ${err}`;
  actions.innerHTML = `
    <button class="btn" id="ex-close">关闭</button>${exportBtn}${importShotsBtn}
    <a class="btn" href="#assets/0" id="ex-goto-assets">去资产中心看结果</a>`;
  body.querySelector('#ex-shot-ep')?.addEventListener('change', (e) => {
    ex.targetEpisodeId = Number(e.target.value) || null;
  });
  body.querySelector('#ex-force-rerun')?.addEventListener('click', () => {
    ex.run = null;
    ex.items = [];
    ex.force = true;
    ex.error = '';
    paintEx(root);
  });
  body.querySelectorAll('[data-ex-kind]').forEach((btn) => {
    btn.addEventListener('click', () => { ex.kind = btn.dataset.exKind; paintEx(root); });
  });
  actions.querySelector('#ex-close')?.addEventListener('click', closeEx);
  actions.querySelector('#ex-goto-assets')?.addEventListener('click', () => {
    closeEx();
    window.dispatchEvent(new CustomEvent('app:go', { detail: 'assets' }));
  });
  const syncShotCount = () => {
    const chks = [...body.querySelectorAll('.ex-shot-chk')];
    const picked = chks.filter((c) => c.checked).length;
    const cntEl = body.querySelector('#ex-shot-count');
    if (cntEl) cntEl.textContent = `已选 ${picked} / ${chks.length} 镜`;
    const impBtn = actions.querySelector('#ex-import-shots');
    if (impBtn) {
      impBtn.disabled = picked === 0 || !canImportShots;
      impBtn.textContent = `🎬 导入选中镜头 (${picked})`;
    }
  };
  body.querySelectorAll('.ex-shot-chk').forEach((c) => c.addEventListener('change', syncShotCount));
  body.querySelector('#ex-shot-all')?.addEventListener('click', () => {
    body.querySelectorAll('.ex-shot-chk').forEach((c) => { c.checked = true; });
    syncShotCount();
  });
  body.querySelector('#ex-shot-none')?.addEventListener('click', () => {
    body.querySelectorAll('.ex-shot-chk').forEach((c) => { c.checked = false; });
    syncShotCount();
  });
  actions.querySelector('#ex-import-shots')?.addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    const itemIds = [...body.querySelectorAll('.ex-shot-chk:checked')].map((c) => Number(c.value));
    if (!itemIds.length) return;
    try {
      btn.disabled = true;
      const payload = { item_ids: itemIds };
      const targetEp = fixedEpId ?? ex.targetEpisodeId;
      if (targetEp) payload.episode_id = Number(targetEp);
      const res = await api.extractImportShots(run.id, payload);
      if (res?.episode_id) {
        pickedEpisodeId = Number(res.episode_id);
        store.currentEpisodeId = pickedEpisodeId;
        api.setContext(store.currentId, pickedEpisodeId).catch(() => {});
      }
      ex.run = await api.extractRun(run.id);
      ex.items = await api.extractItems(run.id);
      ex.error = '';
      paintEx(root);
      const created = Array.isArray(res?.created_shot_ids) ? res.created_shot_ids.length : 0;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: `已导入 ${created} 条分镜，可到「分镜表 / 镜头工作台」继续生成关键帧`, kind: 'ok' },
      }));
    } catch (err) {
      ex.error = err.message || '导入镜头失败';
      paintEx(root);
    }
  });
  bindExCards(root);
}

function exCard(item, root) {
  const p = item.payload || {};
  const title = p.name || p.summary || `候选 #${item.id}`;
  const fields = (EX_FIELDS[item.kind] || []).filter(([key]) => p[key]).map(([key, label]) => {
    const value = Array.isArray(p[key]) ? p[key].join('、') : p[key];
    return `<div><span class="grp">${label}</span>${escapeHtml(String(value))}</div>`;
  }).join('');
  const evidence = item.evidence || {};
  const targets = ex.kind === 'shot' ? '' : `
      <select class="ctl sm" data-ex-target="${item.id}">
        <option value="">并到已有资产…</option>
        ${ex.assets.filter((a) => a.kind === item.kind).map((a) =>
          `<option value="${a.id}">${escapeHtml(a.name)}${a.project_id === null ? ' · 全局' : ''}</option>`).join('')}
      </select>
      <button class="btn sm" data-ex-merge="${item.id}">合并</button>
      <button class="btn sm" data-ex-accept="${item.id}">入库</button>`;
  return `
    <div class="ex-card">
      <div class="row u-between u-gap-8">
        <div>${item.kind === 'shot' && item.status === 'pending'
          ? `<input type="checkbox" class="ex-shot-chk" value="${item.id}" checked aria-label="选中此镜头入库"> `
          : ''}<span class="chip ${item.kind === 'shot' ? 'amber' : 'blue'}">${escapeHtml(item.kind_label)}</span>
          <b>${escapeHtml(title)}</b>
          ${item.confidence != null ? `<span class="t-desc">把握 ${item.confidence}</span>` : ''}</div>
        <span class="chip ${item.status === 'pending' ? 'gray' : 'green'}">${escapeHtml(item.status_label)}</span>
      </div>
      <div class="ex-fields">${fields}</div>
      ${evidence.quote ? `<blockquote class="ex-quote">${escapeHtml(evidence.quote)}
        <span class="t-desc">原文 ${evidence.start}–${evidence.end}</span></blockquote>` : ''}
      <div class="row u-gap-6 u-wrap u-mt-8">
        ${item.status === 'pending' ? targets : ''}
        ${item.status === 'pending' && item.kind !== 'shot'
          ? `<button class="btn sm danger" data-ex-reject="${item.id}">驳回</button>` : ''}
      </div>
    </div>`;
}

function bindExCards(root) {
  const refresh = async () => {
    if (!ex) return;
    try {
      ex.run = await api.extractRun(ex.run.id);
      ex.items = await api.extractItems(ex.run.id);
      ex.error = '';
    } catch (err) { ex.error = err.message; }
    paintEx(root);
  };
  root.querySelectorAll('[data-ex-accept]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api.extractAccept(Number(btn.dataset.exAccept));
      } catch (err) { ex.error = err.message; btn.disabled = false; paintEx(root); return; }
      await refresh();
    });
  });
  root.querySelectorAll('[data-ex-merge]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = Number(btn.dataset.exMerge);
      const select = root.querySelector(`[data-ex-target="${id}"]`);
      const target = Number(select?.value || 0);
      if (!target) { ex.error = '先在右边选一个已有资产再合并'; paintEx(root); return; }
      btn.disabled = true;
      try {
        await api.extractMerge(id, target);
      } catch (err) { ex.error = err.message; btn.disabled = false; paintEx(root); return; }
      await refresh();
    });
  });
  root.querySelectorAll('[data-ex-reject]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      btn.disabled = true;
      try {
        await api.extractReject(Number(btn.dataset.exReject), '人工驳回');
      } catch (err) { ex.error = err.message; btn.disabled = false; paintEx(root); return; }
      await refresh();
    });
  });
}

async function submitEx(root) {
  if (!ex || ex.busy || ex.loadingModel) return;
  if (!ex.options || ex.options.health_state !== 'ok') {
    ex.error = '文本 provider 现在不可用'; paintEx(root); return;
  }
  const o = ex.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !ex.confirm) {
    ex.error = '先勾选“我确认这次按供应商计费”'; paintEx(root); return;
  }
  ex.busy = true;
  ex.error = '';
  try {
    const run = await api.extractSubmit(ex.pid, {
      project_id: ex.pid, doc_id: ex.docId, instruction: ex.instruction,
      provider: o.provider, model: o.model,
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity, unit: o.unit,
        unit_price_micros: o.unit_price_micros,
        currency: o.currency, source: o.source,
      },
      user_confirmed_cloud: !isLocal,
      force: Boolean(ex.force),
    });
    ex.run = run;
    ex.items = [];
    ex.force = false;
    if (run.status === 'pending') {
      paintEx(root);
      pollEx(root);
    } else {
      ex.items = await api.extractItems(run.id);
      paintEx(root);
    }
  } catch (err) {
    ex.error = err.message;
    paintEx(root);
  } finally {
    ex.busy = false;
  }
}

function pollEx(root) {
  if (!ex) return;
  ex.timer = setTimeout(async () => {
    // 弹窗还活着吗？离开创作中心（换页会重画 #view-root）或点了关闭之后，
    // #ex-body 就不在页面里了——这时候必须自己停：原来只有 closeEx 会 clearTimeout，
    // 而它只在人按"关闭"时才跑，于是抽取跑到一半去别的页看一眼再回来，
    // 后台那条链还每隔几秒打一次 /api/extract/runs/{id}，谁也看不见它在打。
    if (!ex || !ex.run || !root.querySelector('#ex-body')) { ex = null; return; }
    try {
      ex.run = await api.extractRun(ex.run.id);
      if (!root.querySelector('#ex-body')) { ex = null; return; }   // 等的时候被切走了
      if (ex.run.status === 'pending') { paintEx(root); pollEx(root); return; }
      ex.items = await api.extractItems(ex.run.id);
    } catch (err) { ex.error = err.message; }
    if (!root.querySelector('#ex-body')) { ex = null; return; }
    paintEx(root);
  }, EX_POLL_MS);
}

function closeAi() {
  if (ai?.timer) clearTimeout(ai.timer);
  ai = null;
  const modal = document.getElementById('ai-modal');
  if (modal) modal.hidden = true;
}

function aiModelGridHtml() {
  if (!ai) return '';
  const listed = Array.isArray(ai.availableModels) ? ai.availableModels : [];
  const models = listed.length ? listed : (ai.options ? [ai.options] : []);
  return models.map((m) => {
    const on = m.provider === ai.provider && m.model === ai.model;
    const healthy = m.health_state === 'ok';
    const priceText = m.execution_mode === 'local'
      ? '本地免费'
      : `${formatMoney(m.unit_price_micros, m.currency)} / ${unitLabel(m.unit)}`;
    const healthText = m.health_detail || m.health_state || '未返回健康详情';
    const title = `健康：${healthText}\n定价来源：${m.source || '未提供'}`;
    return `
      <button type="button" class="ex-model-card${on ? ' on' : ''}${healthy ? '' : ' is-unhealthy'}"
              data-ai-model-card="1" data-ai-provider="${escapeHtml(m.provider)}"
              data-ai-model="${escapeHtml(m.model)}" aria-pressed="${on ? 'true' : 'false'}"
              title="${escapeHtml(title)}">
        <span class="ex-model-head">
          <i class="ex-model-dot ${healthy ? 'ok' : 'warn'}" aria-hidden="true"></i>
          <span class="ex-model-name">${escapeHtml(m.model_label || m.model)}</span>
          ${m.is_default ? '<span class="ex-model-default">默认</span>' : ''}
        </span>
        <span class="ex-model-meta">${escapeHtml(m.provider_label || m.provider)} · ${escapeHtml(priceText)}</span>
      </button>`;
  }).join('');
}

/** 选型只更新卡片、报价状态和操作栏，不重画指令与上下文表单。 */
function syncAiModelView(root, { repaintModels = false } = {}) {
  if (!ai) return;
  const grid = root.querySelector('#ai-model-grid');
  if (grid) {
    if (repaintModels) grid.innerHTML = aiModelGridHtml();
    grid.classList.toggle('is-loading', ai.loadingModel);
    grid.setAttribute('aria-busy', ai.loadingModel ? 'true' : 'false');
    grid.querySelectorAll('[data-ai-model-card]').forEach((btn) => {
      const on = btn.dataset.aiProvider === ai.provider && btn.dataset.aiModel === ai.model;
      btn.classList.toggle('on', on);
      btn.setAttribute('aria-pressed', on ? 'true' : 'false');
    });
  }
  const loading = root.querySelector('#ai-model-loading');
  if (loading) loading.textContent = ai.loadingModel ? '正在更新模型与报价…' : '';
  const priceBox = root.querySelector('#ai-price');
  if (priceBox) priceBox.classList.toggle('is-loading', ai.loadingModel);
  const priceLabel = root.querySelector('#ai-price-label');
  if (priceLabel) priceLabel.textContent = ai.options?.execution_mode === 'local' ? '运行方式与健康' : '费用预估';
  const confirmWrap = root.querySelector('#ai-confirm-wrap');
  if (confirmWrap) confirmWrap.hidden = ai.options?.execution_mode === 'local';
  const btn = root.querySelector('#ai-submit');
  if (btn) btn.disabled = ai.loadingModel || !ai.options || ai.options.health_state !== 'ok';
}

function selectAiModel(root, provider, model) {
  if (!ai || ai.loadingModel) return;
  if (ai.options && provider === ai.provider && model === ai.model) return;
  ai.provider = provider;
  ai.model = model;
  ai.loadingModel = true;
  ai.error = '';
  syncAiModelView(root);
  loadAiOptions(root);
}

/** 弹窗第一幕：操作、范围、附加要求、计价与确认。 */
function paintAiForm(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  if (!body || !actions || !ai) return;
  body.innerHTML = `
    <p class="modal-meta u-m-0">提交后先预览 diff，<b>确认前正文不变</b>；应用后写入工作区并生成 Git 提交。</p>

    <div class="ai-form-row">
      <span class="modal-label">操作</span>
      <div class="ai-ops" id="ai-ops">
        ${Object.entries(AI_OPS).map(([key, info]) => `
          <button type="button" class="chip ${key === ai.operation ? 'blue' : 'plain'}"
                  data-ai-op="${key}">${info.label}</button>`).join('')}
      </div>
    </div>

    <div class="ai-form-row">
      <span class="modal-label">处理范围</span>
      <div class="ai-ops" id="ai-scopes">
        <button type="button" class="chip plain" data-ai-scope="document">整篇</button>
        <button type="button" class="chip plain" data-ai-scope="selection"
                ${ai.text.trim() ? '' : 'disabled title="先在正文里选中一段"'}>选中段落</button>
      </div>
    </div>
    <p class="modal-meta ai-scope-note" id="ai-scope-note"></p>

    <label class="modal-label" for="ai-instruction">附加要求（可选，最多 2000 字）</label>
    <div id="ai-presets-wrap"></div>
    <textarea id="ai-instruction" class="ctl" rows="2" maxlength="2000"
              placeholder="例如：保留第一人称；对白更口语；不要新增人物">${escapeHtml(ai.instruction)}</textarea>

    <div class="ai-ctx-box" id="ai-ctx-box">
      <div class="ai-ctx-head">
        <span>上下文注入</span>
        <span class="t-dim" id="ai-ctx-summary">未附加</span>
      </div>
      <div class="ai-ctx-row">
        <div class="ai-ctx-row-head">
          <span class="ai-ctx-sublabel">资产设定</span>
          <div class="ai-ctx-head-right" id="ai-asset-head-right"></div>
        </div>
        <div id="ai-ctx-assets"></div>
        <label class="ai-ctx-affix-toggle" id="ai-ctx-affix-wrap" hidden>
          <input type="checkbox" id="ai-inc-default-affixes">
          <span id="ai-ctx-affix-label"></span>
        </label>
      </div>
      <div class="ai-ctx-row">
        <div class="ai-ctx-row-head">
          <span class="ai-ctx-sublabel">参考文档（最多 2 篇）</span>
        </div>
        <div id="ai-ref-docs"></div>
      </div>
    </div>

    <div class="ai-price-head ex-model-heading">
      <span class="modal-label">模型选型</span>
      <span class="t-dim ex-model-loading" id="ai-model-loading"></span>
    </div>
    <div class="ex-model-grid ai-model-grid" id="ai-model-grid" aria-label="AI 改写模型"
         aria-busy="false">${aiModelGridHtml()}</div>
    <div class="ai-price-head">
      <span class="modal-label" id="ai-price-label">费用预估</span>
    </div>
    <div id="ai-price" class="ai-price-compact"><span class="t-dim">正在取计价…</span></div>
    <p class="modal-err" id="ai-error">${escapeHtml(ai.error)}</p>`;
  actions.innerHTML = `
    <div class="ai-actions-bar">
      <label class="ai-confirm-inline" id="ai-confirm-wrap">
        <input type="checkbox" id="ai-confirm">
        <span>我确认这次按供应商计费（云端调用）</span>
      </label>
      <div class="ai-actions-btns">
        <button class="btn" id="ai-cancel">取消</button>
        <button class="btn primary" id="ai-submit" disabled>提交并预览</button>
      </div>
    </div>`;

  body.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.addEventListener('click', () => {
      ai.operation = btn.dataset.aiOp;
      if (AI_OPS[ai.operation].scope === 'document') ai.scope = 'document';
      ai.options = null;
      syncAiForm(root);
      paintAiAssets(root);
      loadAiOptions(root);
    });
  });
  body.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.disabled) return;
      ai.scope = btn.dataset.aiScope;
      ai.options = null;
      syncAiForm(root);
      loadAiOptions(root);
    });
  });
  body.querySelector('#ai-model-grid')?.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-ai-model-card]');
    if (!btn) return;
    selectAiModel(root, btn.dataset.aiProvider, btn.dataset.aiModel);
  });
  body.querySelector('#ai-instruction')?.addEventListener('input', (e) => {
    ai.instruction = e.target.value;
  });
  body.querySelector('#ai-inc-default-affixes')?.addEventListener('change', (e) => {
    if (!ai) return;
    ai.includeDefaultAffixes = e.target.checked;
    updateAiCtxSummary(root);
    loadAiOptions(root);
  });
  actions.querySelector('#ai-cancel')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-submit')?.addEventListener('click', () => submitAi(root));
  syncAiForm(root);
  paintAiAssets(root);
  paintAiRefDocs(root);
  updateAiCtxSummary(root);
  loadAiOptions(root);
}

async function loadAiRefDocs(root) {
  if (!ai || !store.currentId) return;
  const activeDocId = ai.docId;
  try {
    const docs = await api.documents(store.currentId);
    if (!ai || ai.docId !== activeDocId) return;
    const curDoc = docs.find((d) => d.id === activeDocId);
    const curEpSeq = curDoc?.episode_seq ?? null;
    const rankDoc = (d) => {
      if (d.episode_id == null) return [0, 0, d.id];
      if (curEpSeq != null && d.episode_seq != null && d.episode_seq < curEpSeq) {
        return [1, -(d.episode_seq || 0), d.id];
      }
      return [2, d.episode_seq || 0, d.id];
    };
    ai.refDocs = docs
      .filter((d) => d.id !== activeDocId)
      .sort((a, b) => {
        const ra = rankDoc(a);
        const rb = rankDoc(b);
        return ra[0] - rb[0] || ra[1] - rb[1] || ra[2] - rb[2];
      });
    ai.refDocsLoaded = true;
    const shouldAutoPick = !ai.refDocsTouched
      && (!ai.refDocIds || ai.refDocIds.length === 0)
      && (ai.operation === 'draft' || ai.operation === 'continue' || charCount(draft ?? '') === 0);
    const sharedDoc = shouldAutoPick ? ai.refDocs.find((d) => d.episode_id == null) : null;
    if (sharedDoc) {
      // 空白稿、起草与续写先带一份全项目总纲；人一旦手动改过，就不再替人选择。
      ai.refDocIds = [sharedDoc.id];
      ai.options = null;
      paintAiRefDocs(root);
      updateAiCtxSummary(root);
      loadAiOptions(root);
      return;
    }
    paintAiRefDocs(root);
  } catch {
    if (!ai || ai.docId !== activeDocId) return;
    ai.refDocs = [];
    ai.refDocsLoaded = true;
    paintAiRefDocs(root);
  }
}

function paintAiAssets(root) {
  const wrap = root.querySelector('#ai-ctx-assets');
  const headRight = root.querySelector('#ai-asset-head-right');
  if (!wrap || !ai) return;

  const defaultAffixCount = Number(ai.options?.default_affix_count || 0);
  const showAffixes = ai.operation === 'prompt' && defaultAffixCount > 0;
  const affixWrap = root.querySelector('#ai-ctx-affix-wrap');
  if (affixWrap) {
    affixWrap.hidden = !showAffixes;
    const checkbox = affixWrap.querySelector('#ai-inc-default-affixes');
    if (checkbox) checkbox.checked = Boolean(ai.includeDefaultAffixes);
    const label = affixWrap.querySelector('#ai-ctx-affix-label');
    if (label) label.textContent = `带入项目默认画风词缀（${defaultAffixCount} 项）`;
  }

  if (!ai.assetsLoaded) {
    if (headRight) headRight.innerHTML = '';
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">正在加载项目资产…</p>';
    return;
  }
  const assets = Array.isArray(ai.availableAssets) ? ai.availableAssets : [];
  if (!assets.length) {
    if (headRight) headRight.innerHTML = '';
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">暂无已入库资产（可先用右上角「抽取」识别入库）</p>';
    return;
  }

  const pickedSet = new Set(ai.assetIds || []);
  if (headRight) {
    headRight.innerHTML = `
      <span class="ai-ctx-count">已选 ${pickedSet.size} / ${assets.length} 项</span>
      <button type="button" class="ai-ctx-link-btn" data-ai-assets-all>全选</button>
      <button type="button" class="ai-ctx-link-btn" data-ai-assets-clear>清空</button>`;
  }
  wrap.innerHTML = `<div class="ai-ref-list ai-asset-list">${assets.map((a) => {
    const on = pickedSet.has(a.id);
    const kindLabel = a.kind_label || a.kind || '资产';
    return `
      <label class="ai-ref-item${on ? ' on' : ''}">
        <input type="checkbox" data-ai-asset="${a.id}" ${on ? 'checked' : ''}>
        <span>[${escapeHtml(kindLabel)}] ${escapeHtml(a.name || '')}</span>
      </label>`;
  }).join('')}</div>`;

  const applySelection = (ids) => {
    if (!ai) return;
    ai.assetsTouched = true;
    ai.assetIds = [...ids];
    paintAiAssets(root);
    updateAiCtxSummary(root);
    loadAiOptions(root);
  };
  headRight?.querySelector('[data-ai-assets-all]')?.addEventListener('click', () => {
    applySelection(assets.map((a) => a.id));
  });
  headRight?.querySelector('[data-ai-assets-clear]')?.addEventListener('click', () => {
    applySelection([]);
  });
  wrap.querySelectorAll('[data-ai-asset]').forEach((checkbox) => {
    checkbox.addEventListener('change', (e) => {
      if (!ai) return;
      const aid = Number(e.target.dataset.aiAsset);
      const next = new Set(ai.assetIds || []);
      if (e.target.checked) next.add(aid);
      else next.delete(aid);
      applySelection(next);
    });
  });
}

function paintAiRefDocs(root) {
  const wrap = root.querySelector('#ai-ref-docs');
  if (!wrap || !ai) return;
  if (!ai.refDocsLoaded) {
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">正在加载同项目参考文档…</p>';
    return;
  }
  if (!ai.refDocs.length) {
    wrap.innerHTML = '<p class="modal-meta u-mt-6 u-m-0">暂无其他同项目文档可参考（可先新建「全项目共用」总纲或上一集稿件）。</p>';
    return;
  }
  const pickedSet = new Set(ai.refDocIds || []);
  const atLimit = pickedSet.size >= 2;
  const items = ai.refDocs.map((d) => {
    const on = pickedSet.has(d.id);
    const disabled = !on && atLimit;
    const scopeTag = d.episode_seq ? `第${d.episode_seq}集` : '共用';
    const kindTag = KIND_LABEL[d.kind] || d.kind;
    return `
      <label class="ai-ref-item${on ? ' on' : ''}${disabled ? ' disabled' : ''}">
        <input type="checkbox" data-ai-ref-doc="${d.id}" ${on ? 'checked' : ''} ${disabled ? 'disabled' : ''}>
        <span>[${escapeHtml(scopeTag)}·${escapeHtml(kindTag)}] ${escapeHtml(d.title)}</span>
      </label>`;
  }).join('');
  wrap.innerHTML = `
    <div class="ai-ref-list">${items}</div>
    <p class="modal-meta u-mt-6 u-m-0">最多选 2 篇参考文档（前集取末尾 3000 字，共用文档取开头）。</p>`;
  wrap.querySelectorAll('[data-ai-ref-doc]').forEach((chk) => {
    chk.addEventListener('change', (e) => {
      if (!ai) return;
      ai.refDocsTouched = true;
      const rid = Number(e.target.dataset.aiRefDoc);
      const next = new Set(ai.refDocIds || []);
      if (e.target.checked) {
        if (next.size >= 2) { e.target.checked = false; return; }
        next.add(rid);
      } else {
        next.delete(rid);
      }
      ai.refDocIds = [...next];
      ai.options = null;
      paintAiRefDocs(root);
      updateAiCtxSummary(root);
      loadAiOptions(root);
    });
  });
}

function updateAiCtxSummary(root, optionsData = null) {
  const el = root.querySelector('#ai-ctx-summary');
  if (!el || !ai) return;
  const parts = [];
  const assetCount = (ai.assetIds || []).length;
  if (assetCount > 0) parts.push(`资产 ${assetCount} 项`);
  const defaultAffixCount = Number(
    optionsData?.default_affix_count ?? ai.options?.default_affix_count ?? 0,
  );
  if (ai.operation === 'prompt' && ai.includeDefaultAffixes && defaultAffixCount > 0) {
    parts.push('默认画风');
  }
  const refN = (ai.refDocIds || []).length;
  if (refN > 0) parts.push(`${refN} 篇参考`);
  const ctxChars = Number(optionsData?.context_chars ?? ai.options?.context_chars ?? 0);
  const suffix = ctxChars > 0 ? `（约 +${ctxChars.toLocaleString()} 字）` : '';
  el.textContent = `${parts.length ? parts.join(' + ') : '未附加'}${suffix}`;
}

/** 只改选中态与提示，不重画输入框——重画会把刚写的附加要求洗掉。 */
function syncAiForm(root) {
  if (!ai) return;
  const info = AI_OPS[ai.operation];
  const locked = info.scope === 'document';
  root.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.className = `chip ${btn.dataset.aiOp === ai.operation ? 'blue' : 'plain'}`;
  });
  root.querySelectorAll('[data-ai-scope]').forEach((btn) => {
    const on = btn.dataset.aiScope === ai.scope;
    btn.className = `chip ${on ? 'blue' : 'plain'}`;
    if (btn.dataset.aiScope === 'selection') btn.disabled = locked || !ai.text.trim();
  });
  const note = root.querySelector('#ai-scope-note');
  if (note) {
    const docChars = charCount(draft ?? '');
    const draftWarn = ai.operation === 'draft' && docChars > 0;
    note.classList.toggle('is-warn', draftWarn);
    note.textContent = draftWarn
      ? `注意：当前已有 ${docChars} 字，应用「起草」后将整体替换正文（建议改用「润色」或「扩写」）。`
      : (locked
          ? `${info.label}固定处理整篇：${info.hint}`
          : (ai.scope === 'selection'
              ? `只处理选中的 ${charCount(ai.text)} 字：${info.hint}`
              : `处理整篇 ${docChars} 字：${info.hint}`));
  }
  const presetWrap = root.querySelector('#ai-presets-wrap');
  const instTa = root.querySelector('#ai-instruction');
  if (presetWrap && instTa) {
    const presets = AI_PRESETS[ai.operation] || [];
    presetWrap.innerHTML = renderPresetRowHtml(presets, loadCustomPresets('ai'), instTa.value);
    bindPresetRow(presetWrap, instTa, {
      scopeKey: 'ai',
      onUpdate: (v) => { if (ai) ai.instruction = v; },
      rerender: () => syncAiForm(root),
    });
  }
}

async function loadAiOptions(root) {
  if (!ai) return;
  const box = root.querySelector('#ai-price');
  if (!box) return;
  const targetAi = ai;
  const seq = ++aiOptionsSeq;
  targetAi.loadingModel = true;
  syncAiModelView(root);
  // 已有报价时原地保持占位，避免清空成一行「正在取计价…」导致弹窗先塌陷再撑开闪烁
  if (!box.querySelector('.ai-price-summary')) {
    box.innerHTML = '<span class="t-dim">正在取计价…</span>';
  }
  try {
    const data = await api.docAiOptions(targetAi.docId, {
      operation: targetAi.operation, scope: targetAi.scope,
      start: targetAi.start, end: targetAi.end, selection_text: targetAi.text,
      asset_filter: true,
      asset_ids: [...(targetAi.assetIds || [])],
      include_assets: targetAi.operation === 'prompt' && Boolean(targetAi.includeDefaultAffixes),
      ref_doc_ids: targetAi.refDocIds || [],
      provider: targetAi.provider,
      model: targetAi.model,
    });
    // 期间切了文档或换了操作/上下文：旧请求的成功响应不能污染新弹窗或新报价
    if (ai !== targetAi || aiOptionsSeq !== seq || !box.isConnected) return;
    targetAi.options = data;
    targetAi.provider = data.provider;
    targetAi.model = data.model;
    targetAi.availableModels = Array.isArray(data.available_models) ? data.available_models : [];
    targetAi.loadingModel = false;
    let shouldReloadForAssets = false;
    if (!targetAi.assetsLoaded && Array.isArray(data.available_assets)) {
      targetAi.availableAssets = data.available_assets || [];
      targetAi.assetsLoaded = true;
      if (!targetAi.assetsTouched && targetAi.availableAssets.length > 0) {
        const matched = targetAi.availableAssets.filter(
          (a) => a.is_linked || (a.name && (draft || '').includes(a.name)),
        );
        if (matched.length >= 1) {
          targetAi.assetIds = matched.slice(0, 50).map((a) => a.id);
        } else if (targetAi.availableAssets.length <= 8
                   && ['draft', 'continue', 'script'].includes(targetAi.operation)) {
          targetAi.assetIds = targetAi.availableAssets.map((a) => a.id);
        }
        shouldReloadForAssets = targetAi.assetIds.length > 0;
      }
    }
    paintAiAssets(root);
    const wasOpen = Boolean(box.querySelector('details.ai-price-details')?.open);
    box.innerHTML = aiPriceHtml(data, wasOpen);
    updateAiCtxSummary(root, data);
    syncAiModelView(root, { repaintModels: true });
    if (shouldReloadForAssets) loadAiOptions(root);
  } catch (err) {
    if (ai !== targetAi || aiOptionsSeq !== seq || !box.isConnected) return;
    targetAi.options = null;
    targetAi.loadingModel = false;
    box.innerHTML = `<span class="t-bad">${escapeHtml('取不到计价：' + err.message)}</span>`;
    updateAiCtxSummary(root);
    syncAiModelView(root);
  }
}

function aiPriceHtml(o, detailsOpen = false) {
  const health = o.health_state === 'ok'
    ? '<span class="chip green">可用</span>'
    : `<span class="chip amber">${escapeHtml(o.health_state)}</span>`;
  const ctxChars = Number(o.context_chars || 0);
  const inputText = ctxChars > 0
    ? `<b>${o.chars}</b> 字 + 上下文 <b>${ctxChars}</b> 字，输出上限 ${o.max_tokens} token`
    : `<b>${o.chars}</b> 字，输出上限 ${o.max_tokens} token`;
  const ctxRow = o.context_summary
    ? `<div class="ai-source"><span class="grp">已注入参考上下文</span>
         <span class="t-dim">${escapeHtml(o.context_summary)}</span></div>`
    : '';
  if (o.execution_mode === 'local') {
    return `
      <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
        <summary class="ai-price-summary">
          <span class="ai-price-main"><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b>${health}</span>
          <span class="ai-price-cost"><b>本地模型 · 免费</b><span class="ai-price-toggle">详情 ▾</span></span>
        </summary>
        <div class="ai-price">
          <div><span class="grp">健康详情</span>${o.health_state === 'ok' ? '<span class="t-dim">运行正常</span>' : escapeHtml(o.health_detail)}</div>
          <div><span class="grp">本次输入</span>${inputText}</div>
          ${ctxRow}
          <div class="ai-source"><span class="grp">来源</span>
            <span class="t-dim">${escapeHtml(o.source)}</span></div>
        </div>
      </details>`;
  }
  const unit = escapeHtml(unitLabel(o.unit));
  const priceText = formatMoney(o.unit_price_micros, o.currency);
  const costMicros = Math.round(o.estimated_quantity * o.unit_price_micros);
  // 金额一律走 `formatMoney()`——它按金额自适应小数位（< 0.01 给 4 位），
  // 正是为了"一笔 ¥0.0036 不被显示成 ¥0.00"。
  const costText = formatMoney(costMicros, o.currency);
  const tokens = Math.round(o.estimated_quantity * 1_000_000);
  return `
    <details class="ai-price-details"${detailsOpen ? ' open' : ''}>
      <summary class="ai-price-summary">
        <span class="ai-price-main"><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b>${health}</span>
        <span class="ai-price-cost">预计 <b>${costText}</b> <span class="t-dim">（≈ ${tokens.toLocaleString()} token）</span><span class="ai-price-toggle">明细 ▾</span></span>
      </summary>
      <div class="ai-price">
        <div><span class="grp">单价（清单价）</span><b>${priceText}</b> / ${unit}</div>
        <div><span class="grp">本次输入</span>${inputText}</div>
        ${ctxRow}
        <div><span class="grp">预计用量</span><b>${o.estimated_quantity}</b> ${unit}</div>
        <div><span class="grp">预计费用</span><b>${costText}</b> <span class="t-dim">（向上取整到 0.001）</span></div>
        ${estimateNote(o)}
        <div class="ai-source"><span class="grp">价格来源</span>
          <span class="t-dim">${escapeHtml(o.source)}</span></div>
      </div>
    </details>`;
}

async function submitAi(root) {
  if (!ai || ai.busy || ai.loadingModel) return;
  const errEl = root.querySelector('#ai-error');
  const setErr = (text) => { if (errEl) errEl.textContent = text; };
  if (!ai.options) { setErr('计价还没取到，稍等一下再提交'); return; }
  if (ai.options.health_state !== 'ok') {
    setErr(`文本 provider 现在不可用：${ai.options.health_detail}`);
    return;
  }
  const o = ai.options;
  const isLocal = o.execution_mode === 'local';
  if (!isLocal && !root.querySelector('#ai-confirm')?.checked) {
    setErr('先勾选"确认按供应商计费"，再提交');
    return;
  }
  ai.busy = true;
  const btn = root.querySelector('#ai-submit');
  if (btn) btn.disabled = true;
  setErr('');
  try {
    const job = await api.docAiSubmit(ai.docId, {
      operation: ai.operation,
      instruction: ai.instruction,
      scope: ai.scope,
      start: ai.start,
      end: ai.end,
      selection_text: ai.text,
      asset_ids: [...(ai.assetIds || [])],
      include_assets: ai.operation === 'prompt' && Boolean(ai.includeDefaultAffixes)
        && (ai.options?.default_affix_count || 0) > 0,
      ref_doc_ids: [...(ai.refDocIds || [])],
      ...(ai.provider && ai.model ? { provider: ai.provider, model: ai.model } : {}),
      // 云端：数量与单价来自服务端刚才那份报价；本地：不计费
      estimate: isLocal ? null : {
        quantity: o.estimated_quantity, unit: o.unit,
        unit_price_micros: o.unit_price_micros, currency: o.currency,
        source: o.source,
      },
      user_confirmed_cloud: !isLocal,
    });
    ai.jobId = job.job_id;
    ai.preview = { ...job, can_apply: false, conflict: false, diff: '', content: '',
                   note: '作业已排队，原文现在一个字都没变。' };
    paintAiPreview(root);
    pollAi(root, ai.docId, job.job_id);
  } catch (err) {
    setErr(err.message);
  } finally {
    if (ai) ai.busy = false;
    const again = root.querySelector('#ai-submit');
    if (again) again.disabled = false;
  }
}

/** 第二幕：作业状态与 diff。轮询期间每一拍都重画这一块。 */
function paintAiPreview(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  const head = root.querySelector('#ai-head');
  if (!body || !actions || !ai) return;
  const p = ai.preview || {};
  const done = p.status === 'succeeded';
  const terminal = isAiTerminal(p.status);
  const op = p.operation || ai.operation;
  const canSaveScript = done && op === 'scriptify' && Boolean(p.content);
  const isPromptOp = done && op === 'prompt' && Boolean(p.content);
  const canCopy = done && Boolean(p.content);
  const preferCopy = canSaveScript || isPromptOp;
  if (head) head.textContent = `AI ${p.operation_label || AI_OPS[ai.operation]?.label || '改写'} · 作业 #${ai.jobId}`;

  const tone = p.status === 'succeeded' ? 'green'
    : p.status === 'failed' || p.status === 'cancelled' ? 'red' : 'blue';
  body.innerHTML = `
    <p class="modal-meta">结果先放在这里对照，<b>还没有写进正文</b>。
      ${canSaveScript
        ? '剧本化推荐点击「另存为新剧本」，保留小说原稿不覆盖。'
        : (isPromptOp
            ? '提炼出的镜头提示词建议点击「复制结果」使用，避免误覆盖原文。'
            : '应用后写工作区并生成一次 Git 提交；失败时原文保持不动。')}</p>
    <div class="ai-status">
      <span class="chip ${tone}" title="${escapeHtml(p.status_label || p.status || '')}">${escapeHtml(publicStatus(p.status || 'queued'))}</span>
      ${p.base_version ? `<span class="t-dim">基线 ${escapeHtml(String(p.base_version).slice(0, 18))}…</span>` : ''}
      ${!terminal ? '<span class="t-dim">worker 正在跑，界面每 1.5 秒问一次</span>' : ''}
    </div>
    ${p.note ? `<p class="modal-meta">${escapeHtml(p.note)}</p>` : ''}
    ${p.error_message ? `<p class="modal-err">${escapeHtml(p.error_message)}</p>` : ''}
    ${ai.error ? `<p class="modal-err">${escapeHtml(ai.error)}</p>` : ''}
    ${p.diff ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.diff)}</pre>`
      : (canSaveScript || isPromptOp ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.content)}</pre>` : '')}
    ${done && p.can_apply ? `<p class="modal-meta">应用后约 ${p.applied_chars} 字
      （AI 结果 ${p.result_chars} 字，盘上原文 ${p.base_chars} 字）。</p>` : ''}
    ${canSaveScript ? `
      <label class="modal-label" for="ai-script-title">新剧本标题（自动继承当前分集）</label>
      <input id="ai-script-title" class="ctl" maxlength="80" value="${escapeHtml(ai.scriptTitle || '')}"
             placeholder="例如 第一章（剧本）">` : ''}`;

  actions.innerHTML = `
    <button class="btn" id="ai-close">关闭</button>
    ${terminal ? '<button class="btn" id="ai-again">改一下再试</button>' : ''}
    ${canCopy ? `<button class="btn ${isPromptOp ? 'primary' : ''}" id="ai-copy-result">复制结果</button>` : ''}
    ${canSaveScript ? '<button class="btn primary" id="ai-save-script">另存为新剧本</button>' : ''}
    ${done && p.can_apply ? `<button class="btn ${preferCopy ? '' : 'primary'}" id="ai-apply">${preferCopy ? '覆盖原文档' : '应用并提交'}</button>` : ''}`;
  body.querySelector('#ai-script-title')?.addEventListener('input', (e) => {
    if (ai) ai.scriptTitle = e.target.value;
  });
  actions.querySelector('#ai-close')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-copy-result')?.addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(p.content);
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: '已将 AI 结果复制到剪贴板', kind: 'ok' },
      }));
    } catch {
      ai.error = '浏览器禁止访问剪贴板，请手动在预览区复制';
      paintAiPreview(root);
    }
  });
  actions.querySelector('#ai-again')?.addEventListener('click', () => {
    if (!ai) return;
    ai.jobId = null; ai.preview = null; ai.error = '';
    if (root.querySelector('#ai-head')) root.querySelector('#ai-head').textContent = 'AI 改写';
    paintAiForm(root);
  });
  actions.querySelector('#ai-save-script')?.addEventListener('click', () => saveAiAsScript(root));
  actions.querySelector('#ai-apply')?.addEventListener('click', () => applyAi(root));
}

async function pollAi(root, docId, jobId) {
  if (!ai || ai.jobId !== jobId) return;
  // 人已经切到别的页：这一块 DOM 不在页面上了，继续轮询只会白打接口。
  // 判活要问弹窗自己还挂不挂着——`root` 是共用的 `#view-root`，换页时它一直
  // 待在 `document.body` 里，原来那句 `contains(root)` 永远为真，等于没判。
  const modal = root.querySelector('#ai-modal');
  if (!modal || !modal.isConnected) { closeAi(); return; }
  try {
    const data = await api.docAiJob(docId, jobId);
    if (!ai || ai.jobId !== jobId) return;
    ai.preview = data;
    paintAiPreview(root);
    if (!isAiTerminal(data.status)) {
      ai.timer = setTimeout(() => pollAi(root, docId, jobId), AI_POLL_MS);
    }
  } catch (err) {
    if (!ai || ai.jobId !== jobId) return;
    ai.error = `查不到作业状态：${err.message}`;
    paintAiPreview(root);
  }
}

async function saveAiAsScript(root) {
  if (!ai || ai.busy || !ai.jobId) return;
  ai.busy = true;
  ai.error = '';
  const btn = root.querySelector('#ai-save-script');
  if (btn) { btn.disabled = true; btn.textContent = '正在创建剧本…'; }
  try {
    const out = await api.docAiApply(ai.docId, ai.jobId, {
      mode: 'save_as_script',
      title: (ai.scriptTitle || '').trim(),
    });
    draft = null; draftFor = null; draftVersion = null;
    serverCopy = null; dirty = false; lockWarn = '';
    const newId = out.created_doc_id || out.id;
    const newTitle = out.created_doc_title || ai.scriptTitle || '新剧本';
    pickedDocId = newId;
    notice = `AI 剧本化已另存为新剧本《${newTitle}》，原文档保持不变`;
    closeAi();
    setSub('writing', 1);
    openDetail('writing', newId);
  } catch (err) {
    ai.busy = false;
    ai.error = err.message;
    paintAiPreview(root);
  }
}

async function applyAi(root) {
  if (!ai || ai.busy || !ai.jobId) return;
  ai.busy = true;
  ai.error = '';
  const btn = root.querySelector('#ai-apply');
  if (btn) { btn.disabled = true; btn.textContent = '正在写回…'; }
  try {
    const out = await api.docAiApply(ai.docId, ai.jobId);
    const label = out.operation_label || '改写';
    // 不自己拼"应用后的正文"：让下一次 render 重新读盘。
    // 把三件缓存清空就够了——服务端那份才是唯一的真相。
    draft = null; draftFor = null; draftVersion = null;
    serverCopy = null; dirty = false; lockWarn = '';
    const short = (out.git_commit || '').slice(0, 8);
    notice = `AI ${label}已应用并提交${short ? `（${short}）` : ''}`;
    closeAi();
    window.dispatchEvent(new CustomEvent('app:refresh'));
  } catch (err) {
    ai.busy = false;
    ai.error = err.status === 423
      ? `${err.message}。等对方保存或锁过期，再点一次应用。`
      : err.status === 409
        ? `${err.message}。原文没有动，重新跑一次更稳。`
        : err.message;
    paintAiPreview(root);
  }
}

/**
 * 编辑器上方那三条提示（保存结果 / 别人持锁 / 版本冲突）的唯一画法。
 *
 * 为什么不用整页 refresh()：打字途中重绘会把光标位置和输入法未上屏的合成串一起弄丢，
 * 写稿的人对这两件事极其敏感。所以只动这一小块 DOM。
 * 唯一的例外是冲突对照（serverCopy）——那要摆两个 <pre>，结构变了，只能重绘整块；
 * 那时候人刚点了保存、不在输入状态，丢不了东西。
 */
function paintBars(root) {
  root.querySelectorAll('.bar').forEach((b) => b.remove());
  if (lockWarn) upsertBar(root, 'warn', lockWarn);
  if (notice && serverCopy === null) upsertBar(root, 'ok', notice);
  if (serverCopy !== null) {
    window.dispatchEvent(new CustomEvent('app:refresh'));
  }
}

function upsertBar(root, kind, text) {
  const bar = document.createElement('div');
  bar.className = `bar ${kind}`;
  bar.textContent = text;
  const ta = root.querySelector('#doc-text');
  (ta ? ta.parentElement : root.querySelector('.card')).insertBefore(
    bar, ta || root.querySelector('.card > *'));
  return bar;
}

/* =======================================================================
   分镜：一集一套（原有那页，一字不动地搬在下面）
   ======================================================================= */

async function renderShots(tab, subRow) {
  const project = store.current;
    if (!project) {
      return `<section class="view on"><div class="card"><div class="empty">
        <div class="empty-t">先选一个项目</div>
        <p>集挂在项目下面，去项目中心建一个再回来。</p>
      </div></div></section>`;
    }

    // 集列表与资产列表**同时发**（2026-11-10 优化）：两个请求彼此不依赖，
    // 都只用到 `project.id`。原来串行等待，等于把两次往返叠成两次。
    //
    // **不能用 `Promise.all`**：它一损俱损——资产读不到本不该拦整页
    // （下面注释写明镜头照常列、名字退化成 #id），而 `Promise.all` 会让
    // 资产 403 把集列表也一起抛掉。所以各自 `.catch` 成 `[值, 错误]`，
    // 谁失败只影响谁，与原来哪一处 try 包哪一处**逐字对应**。
    let episodes = [];
    let epErr = null;
    let assets = [];
    let assetErr = null;
    {
      const [epPair, assetPair] = await Promise.all([
        api.episodes(project.id).then((v) => [v, null], (e) => [[], e]),
        api.assets(project.id).then((v) => [v, null], (e) => [[], e]),
      ]);
      [episodes, epErr] = epPair;
      [assets, assetErr] = assetPair;
    }
    if (epErr) {
      // 原来这里 `catch { episodes = [] }`，于是 403/500 会显示成"还没有集"——
      // 人以为数据没了，其实只是这一页没读到
      return `<section class="view on">
        <div class="page-head"><h1>创作中心</h1><p>分镜表</p></div>
        <div class="card">${errorBox('这一页的集', epErr)}</div>
      </section>`;
    }
    // 资产列表只为把镜头里的 asset_ids 翻成名字；资产内容不在这一页改。
    // 读不到不拦整页：镜头照常列，名字退化成 #id，并在上方说一句为什么退化。
    // （取值已在上面的 `Promise.all` 里与集列表一起拿到，见那里的注释。）

    // 建一集要 doc:write（POST /projects/{id}/episodes 声明的就是这一条）。
    // 只有 doc:read 的人原来也会拿到这一行输入框和按钮，点下去吃 403——
    // 这一页其余的写动作都已经按同一口径收过一遍了，这一行是最开始漏的。
    const createEp = store.can('doc:write') ? `
      <div class="card-body u-bt u-pad-8">
        <div class="row u-gap-6">
          <input id="ep-title" class="ctl sm u-flex-1" placeholder="新集标题">
          <button class="btn sm primary" id="ep-create">建一集</button>
        </div>
      </div>` : '';

    if (!episodes.length) {
      return `<section class="view on">
        <div class="page-head"><h1>创作中心</h1><p>分镜表</p></div>
        <div class="card">
          <div class="empty">
            <div class="empty-t">还没有集</div>
            <p>分镜挂在集下面，一集一套剧本与分镜。先建第一集。</p>
          </div>
          ${createEp}
        </div>
      </section>`;
    }

    // 从资产详情点「去创作中心」跳过来时带着要定位的那一集；其余情况与顶栏 store.currentEpisodeId 双向对齐。
    const focus = getParam('writing');
    if (focus) {
      pickedEpisodeId = Number(focus);
      setParam('writing', undefined);
    } else if (store.currentEpisodeId && episodes.some((e) => e.id === store.currentEpisodeId)) {
      pickedEpisodeId = store.currentEpisodeId;
    }

    if (!episodes.some((e) => e.id === pickedEpisodeId)) {
      pickedEpisodeId = episodes[0].id;
    }
    if (store.currentEpisodeId !== pickedEpisodeId) {
      store.currentEpisodeId = pickedEpisodeId;
      api.setContext(project.id, pickedEpisodeId).catch(() => {});
    }
    const current = episodes.find((e) => e.id === pickedEpisodeId);
    const canWrite = store.can('doc:write');
    const canSubmit = store.can('job:submit');

    // 分镜与作业**同时发**（2026-11-10 优化）：两者都只依赖 `current.id`，
    // 互不引用。同样不用 `Promise.all`——`shotErr` 要拦这一块、`jobErr` 不必，
    // 一损俱损会把语义改掉。各自的 `.catch` 就是原来那两处 `try` 的边界。
    let shots = [];
    let shotErr = null;
    // 一集的作业一次取回，前端按 shot_id 分组。不按行各发一条：
    // 20 镜的集就会变成 20 个请求，而作业列只需要"几条 + 最新状态"。
    let jobRows = [];
    let jobErr = null;
    {
      // api.jobs 现在回 { items, total }（队列要翻页，总数在响应头里）。
      // 这里只管一集的作业、不翻页，取 items 就好。
      const [shotPair, jobPair] = await Promise.all([
        api.shots(current.id).then((v) => [v, null], (e) => [[], e]),
        api.jobs({ episode_id: current.id, limit: 200 })
          .then((v) => [v.items, null], (e) => [[], e]),
      ]);
      [shots, shotErr] = shotPair;
      [jobRows, jobErr] = jobPair;
    }
    const jobsByShot = new Map();
    jobRows.forEach((job) => {
      if (job.shot_id == null) return;
      if (!jobsByShot.has(job.shot_id)) jobsByShot.set(job.shot_id, []);
      jobsByShot.get(job.shot_id).push(job);
    });

    shotCache = { episodeId: current.id, shots, assets, jobs: jobRows };

    const epList = episodes.map((e) => {
      const [label, tone] = EP_STATUS[e.status] || [escapeHtml(e.status), 'gray'];
      return `
      <div class="t ${e.id === pickedEpisodeId ? 'on' : ''}" data-pick="${e.id}">
        第 ${e.seq} 集 · ${escapeHtml(e.title)}
        <span class="chip ${tone}" title="本集状态，改它用右侧的下拉">${label}</span>
        <span class="t-dim u-float-r">${e.shot_count} 镜
          <button class="btn sm danger" data-del-ep="${e.id}"
                  data-label="第 ${e.seq} 集「${escapeHtml(e.title)}」"
                  data-shots="${e.shot_count}">删</button>
        </span>
      </div>`;
    }).join('');

    const assetChip = (id) => {
      const asset = assets.find((a) => a.id === id);
      const name = asset ? asset.name : `#${id}`;
      const kind = asset ? asset.kind_label : '资产';
      const scope = asset && asset.project_id === null ? ' · 全局' : '';
      return `<span class="chip plain shot-asset" data-goto-asset="${id}"
                    title="${escapeHtml(kind + scope + '：到资产中心查看，不在这一页改')}">
                ${escapeHtml(name)}</span>`;
    };

    // 作业列只说事实：几条、最新那条什么状态。没有按钮——
    // 改作业状态不在这一页，重试/取消都在生成中心。
    const jobCell = (list, sourceStale) => {
      if (!list.length) return '<span class="chip gray">未提交</span>';
      const latest = list[0];
      // 认不出来的状态原样念 code，但**必须转义**：这一列的 status 是库里的字符串，
      // 未转义插进 innerHTML 等于给脏值开一条进 DOM 的路（同库正确写法见 generate.js）
      // 对外这一格给五档（§12.3），逐条原词与作业号都留在 title 里
      const detail = list.map((j) => `#${j.id} ${j.status_label}`).join('；');
      return `<span class="chip ${jobTone(latest.status)}" title="${escapeHtml(detail)}">`
             + `${escapeHtml(publicStatus(latest.status))}</span>`
             + `${sourceStale ? '<span class="chip amber" title="分镜或引用资产改过，这条产物已过期；要重新生成并重新签字">源已变</span>' : ''}`
             + `<span class="t-desc" title="${escapeHtml(detail)}">${list.length} 条 · #${latest.id}</span>`;
    };

    const validIds = new Set(shots.map((s) => s.id));
    selectedShotIds = new Set([...selectedShotIds].filter((id) => validIds.has(id)));
    const totalSec = shots.reduce((acc, s) => acc + Number(s.duration || 0), 0);

    const shotRows = shots.map((s, idx) => `
      <tr data-sid="${s.id}">
        ${canWrite ? `<td><input type="checkbox" class="shot-pick" data-pick-shot="${s.id}" ${selectedShotIds.has(s.id) ? 'checked' : ''} aria-label="选择第 ${s.seq} 镜"></td>` : ''}
        <td class="mono t-dim">${String(s.seq).padStart(3, '0')}</td>
        <td>
          <div class="shot-summary">${escapeHtml(s.summary)}</div>
          ${s.prompt ? `<div class="t-desc shot-prompt" title="${escapeHtml(s.prompt)}">
            ${escapeHtml(s.prompt)}</div>` : ''}
        </td>
        <td>${s.asset_ids.length
          ? s.asset_ids.map(assetChip).join(' ')
            + (s.variant_ids && s.variant_ids.length
              ? `<div class="t-dim">${escapeHtml(s.variant_ids
                .map((vid) => (s.variant_labels || {})[vid] || `#${vid}`).join(' · '))}</div>`
              : '')
          : '<span class="t-dim">—</span>'}</td>
        <td class="num">${s.duration}s</td>
        <td class="shot-jobs">${jobCell(jobsByShot.get(s.id) || [], s.source_stale)}</td>
        <td class="r">
          ${canWrite ? `<button class="btn sm" data-move-shot="${s.id}" data-dir="up" ${idx === 0 ? 'disabled' : ''} title="上移一镜">↑</button>
          <button class="btn sm" data-move-shot="${s.id}" data-dir="down" ${idx === shots.length - 1 ? 'disabled' : ''} title="下移一镜">↓</button>
          <button class="btn sm" data-dup-shot="${s.id}" title="复制这一镜到下一行">复制</button>
          <button class="btn sm" data-edit-shot="${s.id}">编辑</button>` : ''}
          <button class="btn sm" data-shot-wb="${s.id}" title="这一镜的生产档案：设定、引用、关键帧、视频、审核、能不能进合成">工作台</button>
          ${canSubmit ? `<button class="btn sm" data-gen-shot="${s.id}">生成</button>` : ''}
          ${canWrite ? `<button class="btn sm danger" data-del-shot="${s.id}">删除</button>` : ''}
        </td>
      </tr>`).join('');

    const shotCards = shots.map((s, idx) => {
      const list = jobsByShot.get(s.id) || [];
      const latest = list[0] || null;
      const thumbVideo = list.find((j) => j.status === 'succeeded' && j.capability === 'video');
      const thumbImage = list.find((j) => j.status === 'succeeded' && j.capability === 'image');
      const boundAssets = (s.asset_ids || []).map((id) => assets.find((a) => a.id === id)).filter(Boolean);
      const fallbackRef = boundAssets.find((a) => a.ref_images && a.ref_images.length)?.ref_images[0] || '';
      const thumbHtml = thumbVideo
        ? `<video preload="metadata" src="${api.jobArtifactUrl(thumbVideo.id, 0)}"></video>`
        : thumbImage
          ? `<img src="${api.jobArtifactUrl(thumbImage.id, 0)}" loading="lazy" alt="第 ${s.seq} 镜">`
          : fallbackRef
            ? `<img src="/files/${encodeURI(fallbackRef)}" loading="lazy" alt="第 ${s.seq} 镜参考图">`
            : `<div class="sb-card-empty">第 ${s.seq} 镜 · 暂未生成画面</div>`;
      const avatars = (s.asset_ids || []).map((id) => {
        const a = assets.find((x) => x.id === id);
        const img = a && a.ref_images && a.ref_images.length
          ? `<img class="sb-avatar" src="/files/${encodeURI(a.ref_images[0])}" alt="">` : '';
        return `<span class="sb-avatar-pill" data-goto-asset="${id}">${img}<span>${escapeHtml(a ? a.name : `#${id}`)}</span></span>`;
      }).join('');
      const transText = s.transition === 'crossfade' ? '叠化' : (s.transition === 'fade_black' ? '黑场' : '');
      const hasTrim = Number(s.trim_in_ms || 0) > 0 || Number(s.trim_out_ms || 0) > 0;
      const statusHtml = latest
        ? `<span class="chip ${jobTone(latest.status)}">${escapeHtml(publicStatus(latest.status))}</span>`
        : '<span class="chip gray">未提交</span>';
      return `<article class="sb-card" data-sid="${s.id}">
        <div class="sb-card-thumb">
          ${thumbHtml}
          <span class="sb-card-seq">#${String(s.seq).padStart(3, '0')}</span>
          <span class="sb-card-dur">${s.duration}s${hasTrim ? ' · ✂' : ''}</span>
        </div>
        <div class="sb-card-body">
          <div class="sb-card-title" title="${escapeHtml(s.summary)}">${escapeHtml(s.summary)}</div>
          <div class="sb-card-badges">
            ${statusHtml}
            ${s.source_stale ? '<span class="chip amber">源已变</span>' : ''}
            ${s.shot_size ? `<span class="chip plain">${escapeHtml(s.shot_size)}</span>` : ''}
            ${s.camera_move ? `<span class="chip plain">${escapeHtml(s.camera_move)}</span>` : ''}
            ${transText ? `<span class="chip blue">${transText}</span>` : ''}
          </div>
          ${avatars ? `<div class="sb-avatar-stack">${avatars}</div>` : '<span class="t-dim">未绑定角色／场景资产</span>'}
        </div>
        <div class="sb-card-actions">
          <div class="row">
            ${canWrite ? `<button class="btn xs" data-move-shot="${s.id}" data-dir="up" ${idx === 0 ? 'disabled' : ''} title="上移">↑</button>
            <button class="btn xs" data-move-shot="${s.id}" data-dir="down" ${idx === shots.length - 1 ? 'disabled' : ''} title="下移">↓</button>
            <button class="btn xs" data-dup-shot="${s.id}" title="复制">复制</button>
            <button class="btn xs" data-edit-shot="${s.id}">编辑</button>` : ''}
            <button class="btn xs" data-shot-wb="${s.id}">工作台</button>
            ${canSubmit ? `<button class="btn xs primary" data-gen-shot="${s.id}">生成</button>` : ''}
          </div>
          ${canWrite ? `<button class="btn xs danger" data-del-shot="${s.id}">删除</button>` : ''}
        </div>
      </article>`;
    }).join('');

    return `
    <section class="view on">
      <div class="page-head">
        <h1>创作中心</h1>
        <p>分镜表 · ${escapeHtml(project.name)} / ${escapeHtml(current.title)}</p>
        <div class="right"><span class="chip plain">${shots.length} 镜 · 共 ${formatTotalDuration(totalSec)}</span>${subRow}</div>
      </div>

      <div id="shots-split" class="as-split">
        <div class="card tree">
          <div class="grp">创作单元 · 建与删都在这一栏</div>
          ${epList}
          ${createEp}
        </div>

        <div class="work-main-wrap${refDrawer.open ? ' has-ref' : ''}" id="shot-work-wrap">
        <div class="card">
          <div class="card-head">
            <h2>分镜</h2><span class="sub">一镜一行；提交作业去生成中心</span>
            <div class="right">
              <div class="sb-view-toggle" role="group" aria-label="分镜视图切换">
                <button type="button" class="btn xs${shotViewMode === 'table' ? ' on' : ''}" data-shot-view="table">紧凑表格</button>
                <button type="button" class="btn xs${shotViewMode === 'grid' ? ' on' : ''}" data-shot-view="grid">故事板画廊</button>
              </div>
              <button type="button" class="btn sm${refDrawer.open ? ' primary' : ''}" id="shot-ref-toggle" title="右侧同屏对照本集剧本或小说原稿">对照剧本</button>
              ${canWrite ? '<button class="btn sm primary" id="shot-new">新建镜头</button>' : ''}
              ${canWrite ? `<button class="btn sm" id="ep-rename" data-ep-title="${escapeHtml(current.title)}">改集名</button>` : ''}
              <span class="sub">本集状态</span>
              <select id="ep-status" class="ctl sm u-w-auto"
                      title="改成「定稿」后，项目中心那一页的进度会跟着走">
                ${Object.entries(EP_STATUS).map(([key, [text]]) => `
                  <option value="${key}"${key === current.status ? ' selected' : ''}>${text}</option>`).join('')}
              </select>
            </div>
          </div>
          ${canWrite && shots.length && shotViewMode === 'table' ? `
          <div class="shot-batch-bar" id="shot-batch-bar" ${selectedShotIds.size ? '' : 'hidden'}>
            <span class="chip blue" id="shot-batch-count">已选 ${selectedShotIds.size} 镜</span>
            <button type="button" class="btn xs" id="shot-batch-clear">取消</button>
            <input class="ctl sm" id="shot-batch-style" list="shot-style-list" placeholder="批量设风格（如 日漫赛璐璐）">
            <datalist id="shot-style-list"><option value="日漫赛璐璐"><option value="新海诚光影"><option value="水墨国风"><option value="赛博朋克"><option value="电影写实"></datalist>
            <button type="button" class="btn sm" id="shot-batch-apply-style">应用风格</button>
            <select class="ctl sm" id="shot-batch-asset">
              <option value="">追加绑定资产…</option>
              ${assets.map((a) => `<option value="${a.id}">${escapeHtml(ASSET_KIND_LABELS[a.kind] || a.kind)} · ${escapeHtml(a.name)}</option>`).join('')}
            </select>
            <button type="button" class="btn sm" id="shot-batch-add-asset">追加绑定</button>
            <button type="button" class="btn sm" id="shot-batch-merge-spec" title="把已选镜头的景别／运镜／风格并进各自提示词">并入提示词</button>
          </div>` : ''}
          ${assetErr ? errorLine('资产名单', assetErr) : ''}
          ${jobErr ? errorLine('作业状态', jobErr) : ''}
          ${shotErr ? errorBox('这一集的镜头', shotErr) : shots.length ? (shotViewMode === 'grid' ? `
          <div class="sb-grid">${shotCards}</div>` : `
          <div class="table-wrap">
            <table>
            <thead><tr>${canWrite ? '<th><input type="checkbox" id="shot-pick-all" aria-label="全选镜头"></th>' : ''}<th>镜号</th><th>内容 / 提示词</th><th>引用资产</th>
              <th class="r">时长</th><th>作业</th><th class="r"></th></tr></thead>
            <tbody>${shotRows}</tbody>
            </table>
            </div>`) : `
            <div class="empty">
            <div class="empty-t">这一集还没有镜头</div>
            <p>一镜一行，内容与提示词可以在同一张表里编辑；资产只选引用。</p>
            ${canWrite ? '<p><button class="btn primary" id="shot-new-empty">新建第一镜</button></p>' : ''}
            </div>`}

          <div class="card-body u-card-foot">
            <p class="hint u-text-left u-m-0">
            提示词留空时，生成用内容那一栏；引用资产只读，点名字到资产中心。
            </p>
          </div>
        </div>
        ${refDrawerHtml('对照剧本')}
        </div>
      </div>
            作业状态由队列说了算，这一页只显示、不修改。
            </p>
          </div>
        </div>
      </div>

      ${shotModalHtml()}
      ${renameEpisodeModal()}
    </section>`;
}

function shotModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal" id="shot-modal" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral" id="shot-modal-title">编辑镜头</div>
        <div class="modal-body">
          <div class="form-grid">
            <label for="sm-summary">内容</label>
            <textarea id="sm-summary" class="ctl" rows="3" maxlength="500"
                      placeholder="这一镜发生什么"></textarea>

            <label for="sm-prompt">提示词</label>
            <div>
              <textarea id="sm-prompt" class="ctl" rows="4" maxlength="2000"
                        placeholder="可留空；生成时用内容那一栏"></textarea>
              <div class="row u-gap-6 u-mt-6">
                <button type="button" class="btn xs" id="sm-merge-spec"
                        title="把下方填写的景别、运镜与镜头风格拼入提示词，拼后可继续修改">把景别/运镜/风格并进提示词</button>
              </div>
            </div>

            <label for="sm-duration">时长（秒）</label>
            <input id="sm-duration" class="ctl u-w-120" type="number" min="1" max="60"
                   step="1" value="5">

            <label for="sm-size">景别</label>
            <input id="sm-size" class="ctl u-w-120" list="wr-shot-sizes" maxlength="40"
                   placeholder="如：中景 / 特写">
            <datalist id="wr-shot-sizes">
              <option value="远景"><option value="全景"><option value="中景">
              <option value="近景"><option value="特写"><option value="大特写">
            </datalist>

            <label for="sm-move">运镜</label>
            <input id="sm-move" class="ctl u-w-120" list="wr-camera-moves" maxlength="40"
                   placeholder="如：推镜 / 环绕">
            <datalist id="wr-camera-moves">
              <option value="固定"><option value="推镜"><option value="拉镜"><option value="摇镜">
              <option value="移镜"><option value="环绕"><option value="跟随"><option value="升降">
            </datalist>

            <label for="sm-style">镜头风格</label>
            <input id="sm-style" class="ctl" maxlength="60" placeholder="如：冷色调雨夜 / 赛璐璐平涂">

            <label class="top">引用资产</label>
            <div class="shot-pick">
              <details class="shot-asset-presets">
                <summary>本集资产搭配</summary>
                <label>已存搭配 <select id="sm-preset" class="ctl"></select></label>
                <button type="button" class="btn xs" id="sm-apply-preset">套用到当前镜头</button>
                <button type="button" class="btn xs" id="sm-delete-preset">删除搭配</button>
                <label>搭配名称 <input id="sm-preset-name" class="ctl" maxlength="60" placeholder="如雨夜车站"></label>
                <button type="button" class="btn xs" id="sm-save-preset">保存当前搭配</button>
                <p class="hint" id="sm-preset-note" role="status">套用会替换弹窗中勾选的资产与形态，保存镜头后生效。</p>
              </details>
              <input id="sm-asset-q" class="ctl" placeholder="搜名字、标签或别名">
              <div id="sm-assets" class="asset-pick"></div>
              <div id="sm-variants" class="variant-pick"></div>
              <details id="sm-reference-needs" hidden>
                <summary>参考图用途要求</summary>
                <p class="hint">填写此镜需要的用途，例如「侧脸」或「反打」。每行填写一个用途，留空只检查有无参考图。</p>
                <div id="sm-reference-fields" class="shot-reference-fields"></div>
              </details>
              <p class="hint u-text-left"
                 title="角色／场景／道具的内容到资产中心改。选中的是哪一套形态会记在这一镜上；旧素材会不会因此过期，看分镜表那格「源已变」。">
                只选引用。换衣服不用另建人物，形态记在这一镜上。</p>
            </div>
          </div>
          <p class="modal-err" id="sm-error"></p>
        </div>
        <div class="modal-actions">
          <button class="btn" id="sm-cancel">取消</button>
          <button class="btn primary" id="sm-save">保存镜头</button>
        </div>
      </div>
    </div>`;
}

function mountShots(root) {
  const refresh = () => window.dispatchEvent(new CustomEvent('app:refresh'));

    // 页内切换器与侧栏二级标签写同一个下标，两处永远同步
    bindSubChips(root, (i) => { setSub('writing', i); refresh(); });

    root.querySelectorAll('[data-pick]').forEach((el) => {
      el.addEventListener('click', (e) => {
        if (e.target.closest('button')) return;
        const id = Number(el.dataset.pick);
        if (id === pickedEpisodeId && store.currentEpisodeId === id) return;
        pickedEpisodeId = id;
        void store.selectEpisode(id);
      });
    });

    /* ---------- 集：建、改名与删（Episode 的东家就是这一页） ---------- */
    const epTitle = root.querySelector('#ep-title');
    const epBtn = root.querySelector('#ep-create');
    if (epBtn) {
      const createEpisode = async () => {
        const title = epTitle.value.trim();
        if (!title) { epTitle.focus(); return; }
        let created = null;
        const ok = await run('新建', async () => {
          created = await api.createEpisode(store.currentId, title);
          await store.loadEpisodes(store.currentId);
        }, { btn: epBtn });
        if (!ok) return;
        if (created) {
          pickedEpisodeId = created.id;
          await store.selectEpisode(created.id);
        } else {
          refresh();
        }
      };
      epBtn.addEventListener('click', createEpisode);
      epTitle.addEventListener('keydown', (e) => { if (e.key === 'Enter') createEpisode(); });
    }

    bindRenameEpisodeModal(
      root,
      '#ep-rename',
      () => pickedEpisodeId,
      refresh,
    );

    root.querySelectorAll('[data-del-ep]').forEach((btn) => {
      btn.addEventListener('click', async (e) => {
        e.stopPropagation();
        const delId = Number(btn.dataset.delEp);
        const n = Number(btn.dataset.shots);
        // 原来用原生 confirm()：样式跟两套主题脱节，而且"删一集"和"知道了"
        // 长得一模一样。危险操作统一走自绘弹窗（util.confirmDanger）
        const sure = await confirmDanger({
          title: '删除创作单元',
          // 这一集带走的不止镜头：挂在它名下的稿件（正文会从工作区摘掉，
          // 但**留在 Git 历史里**）、合成记录与产线运行一起没。
          // 作业与产物不跟着删（job.episode_id 是 SET NULL），别集看得见的片子还在。
          body: `确定删除 <b>${escapeHtml(btn.dataset.label)}</b>？`
              + `它下面 <b>${n}</b> 条镜头、这一集的稿件、合成与产线运行会一起没，`
              + `此操作不可撤销。稿件正文会从工作区摘掉，历史里还找得回；`
              + `已跑的作业与产物留在项目里。`,
          okText: '删除',
        });
        if (!sure) return;
        const ok = await run('删除', async () => {
          await api.deleteEpisode(delId);
          await store.loadEpisodes(store.currentId);
        });
        if (!ok) return;
        // 删的正是当前选中那集时，同步切到剩余第一集（或 null）
        if (delId === pickedEpisodeId) {
          pickedEpisodeId = store.episodes[0]?.id ?? null;
          await store.selectEpisode(pickedEpisodeId);
        } else {
          refresh();
        }
      });
    });

    // 本集状态：改完要顺手重拉项目列表，否则项目中心那一格的"已定稿 N/M 集"
    // 会停在旧数字上——它是 /api/projects 聚合出来的，不是本地能推出来的
    const epStatus = root.querySelector('#ep-status');

    mountRefDrawer(root, {
      wrapSelector: '#shot-work-wrap',
      toggleSelector: '#shot-ref-toggle',
      preferredKind: 'script',
      episodeId: pickedEpisodeId,
    });

    const batchBar = root.querySelector('#shot-batch-bar');
    const batchCount = root.querySelector('#shot-batch-count');
    const pickAll = root.querySelector('#shot-pick-all');
    const rowPicks = [...root.querySelectorAll('.shot-pick')];
    const syncBatchBar = () => {
      if (batchCount) batchCount.textContent = `已选 ${selectedShotIds.size} 镜`;
      if (batchBar) batchBar.hidden = selectedShotIds.size === 0;
      if (pickAll) {
        pickAll.checked = rowPicks.length > 0 && rowPicks.every((c) => c.checked);
        pickAll.indeterminate = selectedShotIds.size > 0 && !pickAll.checked;
      }
    };
    syncBatchBar();
    pickAll?.addEventListener('change', (e) => {
      const on = e.target.checked;
      rowPicks.forEach((chk) => {
        chk.checked = on;
        const sid = Number(chk.dataset.pickShot);
        if (on) selectedShotIds.add(sid);
        else selectedShotIds.delete(sid);
      });
      syncBatchBar();
    });
    rowPicks.forEach((chk) => {
      chk.addEventListener('change', (e) => {
        const sid = Number(e.target.dataset.pickShot);
        if (e.target.checked) selectedShotIds.add(sid);
        else selectedShotIds.delete(sid);
        syncBatchBar();
      });
    });
    root.querySelector('#shot-batch-clear')?.addEventListener('click', () => {
      selectedShotIds.clear();
      rowPicks.forEach((chk) => { chk.checked = false; });
      syncBatchBar();
    });
    const runBatchUpdate = async (label, btn, buildPatch) => {
      const targets = shotCache.shots.filter((s) => selectedShotIds.has(s.id));
      if (!targets.length) return;
      let changed = 0;
      const ok = await run(label, async () => {
        for (const s of targets) {
          const patch = buildPatch(s);
          if (!patch) continue;
          await api.updateShot(s.id, shotUpdatePayload(s, patch));
          changed += 1;
        }
      }, { btn });
      if (!ok) return;
      window.dispatchEvent(new CustomEvent('app:toast', {
        detail: { text: changed ? `${label}完成：已更新 ${changed} 镜` : '所选镜头无需更新', kind: 'ok' },
      }));
      if (changed) refresh();
    };
    root.querySelector('#shot-batch-apply-style')?.addEventListener('click', (e) => {
      const styleEl = root.querySelector('#shot-batch-style');
      const style = styleEl?.value.trim() || '';
      if (!style) { styleEl?.focus(); return; }
      void runBatchUpdate('批量设风格', e.currentTarget, () => ({ style }));
    });
    root.querySelector('#shot-batch-add-asset')?.addEventListener('click', (e) => {
      const assetEl = root.querySelector('#shot-batch-asset');
      const aid = Number(assetEl?.value || 0);
      if (!aid) { assetEl?.focus(); return; }
      void runBatchUpdate('批量追加资产', e.currentTarget, (s) => {
        if ((s.asset_ids || []).includes(aid)) return null;
        return { asset_ids: [...(s.asset_ids || []), aid] };
      });
    });
    root.querySelector('#shot-batch-merge-spec')?.addEventListener('click', (e) => {
      void runBatchUpdate('批量并入提示词', e.currentTarget, (s) => {
        const merged = mergeShotSpecsToPrompt(s.prompt, s);
        return merged === (s.prompt || '').trim() ? null : { prompt: merged };
      });
    });
    epStatus?.addEventListener('change', async () => {
      const ok = await run('改状态', async () => {
        await api.setEpisodeStatus(pickedEpisodeId, epStatus.value);
        await store.load();
      });
      if (ok) refresh();
    });

    /* ---------- 镜头：新建与编辑共用一张弹窗 ---------- */
    const shotModal = root.querySelector('#shot-modal');
    let shotEdit = null;      // { id: number|null, selected: Set, query: string }

    function removeShotAsset(id) {
      shotEdit.selected.delete(id);
      for (const [variantId, owner] of shotEdit.variantOwners) {
        if (owner === id) shotEdit.sel.delete(variantId);
      }
    }

    const paintPicker = () => {
      const box = root.querySelector('#sm-assets');
      if (!box || !shotEdit) return;
      const q = shotEdit.query.trim().toLowerCase();
      const match = (a) => !q || [a.name, a.kind_label, a.summary,
        ...(a.aliases || []), ...(a.tags || [])]
        .join(' ').toLowerCase().includes(q);
      const groups = Object.entries(ASSET_KIND_LABELS);
      const blocks = [];
      groups.forEach(([kind, label]) => {
        const list = (shotCache.assets || []).filter((a) => a.kind === kind && match(a));
        if (!list.length) return;
        const chips = list.map((a) => {
          const on = shotEdit.selected.has(a.id);
          const scope = a.project_id === null ? ' · 全局' : '';
          return `<button type="button" class="chip ${on ? 'blue' : 'plain'}"
            data-pick-asset="${a.id}" title="${escapeHtml(a.kind_label + scope)}">
            ${escapeHtml(a.name)}</button>`;
        }).join('');
        // 组名独占一行：三类混在一行里读起来像一串没有层次的标签云
        blocks.push(`<div class="pick-block">
          <div class="pick-grp">${label}</div><div class="pick-row">${chips}</div></div>`);
      });
      if (!blocks.length) {
        blocks.push('<span class="t-dim">没有匹配的资产。</span>');
      }
      const picked = [...shotEdit.selected].map((id) => {
        const a = (shotCache.assets || []).find((x) => x.id === id);
        return `<button type="button" class="chip green" data-unpick="${id}"
                  title="点一下取消引用">${escapeHtml(a ? a.name : `#${id}`)} ×</button>`;
      });
      box.innerHTML = `
        ${picked.length ? `<div class="pick-picked"><span class="grp">已选 ${picked.length}</span>
          ${picked.join(' ')}</div>` : ''}
        <div class="pick-list">${blocks.join('')}</div>`;
      box.querySelectorAll('[data-pick-asset]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = Number(btn.dataset.pickAsset);
          if (shotEdit.selected.has(id)) removeShotAsset(id);
          else shotEdit.selected.add(id);
          paintPicker();
          paintVariants();     // 刚点的那个人有没有形态，要立刻在这一格里回答
        });
      });
      box.querySelectorAll('[data-unpick]').forEach((btn) => {
        btn.addEventListener('click', () => {
          removeShotAsset(Number(btn.dataset.unpick));
          paintPicker();
          paintVariants();
        });
      });
    };

    function paintReferenceRequirements(edit, selectedAssets, loadedVariants) {
      const panel = root.querySelector('#sm-reference-needs');
      panel.hidden = !selectedAssets.length;
      const variants = new Map(loadedVariants.map((variant) => [variant.id, variant]));
      for (const entry of edit.referenceRequirements.values()) {
        if (entry.variant_id && !variants.has(entry.variant_id) && edit.variantError[entry.asset_id]) {
          variants.set(entry.variant_id, {
            id: entry.variant_id, asset_id: entry.asset_id,
            name: edit.variantLabels[entry.variant_id] || `形态 #${entry.variant_id}`,
          });
        }
      }
      const usedVariants = [...variants.values()].filter((variant) => edit.sel.has(variant.id));
      const rows = selectedAssets.flatMap((asset) => [
        { assetId: asset.id, variantId: null, name: `${asset.name} · 基础图` },
        ...usedVariants.filter((variant) => variant.asset_id === asset.id)
          .map((variant) => ({ assetId: asset.id, variantId: variant.id, name: `${asset.name} · ${variant.name}` })),
      ]);
      const host = panel.querySelector('#sm-reference-fields');
      host.innerHTML = rows.map(({ assetId, variantId, name }) => {
        const key = `${assetId}/${variantId ?? ''}`;
        const value = edit.referenceRequirements.get(key)?.value || '';
        return `<label><span>${escapeHtml(name)}</span><textarea class="ctl" rows="2"
          data-reference-asset="${assetId}" data-reference-variant="${variantId ?? ''}"
          maxlength="3720">${escapeHtml(value)}</textarea></label>`;
      }).join('');
    }

    root.querySelector('#sm-reference-fields')?.addEventListener('input', (event) => {
      const input = event.target.closest('[data-reference-asset]');
      if (!input || !shotEdit) return;
      const assetId = Number(input.dataset.referenceAsset);
      const variantId = Number(input.dataset.referenceVariant) || null;
      shotEdit.referenceRequirements.set(`${assetId}/${variantId ?? ''}`, {
        asset_id: assetId, variant_id: variantId, value: input.value,
      });
    });

    /**
     * 形态选择（0034）。只有**已选中的资产**才有形态可挑，
     * 所以形态清单是点开后按需拉的：一镜通常两三个引用，那就是两三个请求，
     * 而不是把项目里每条资产的形态都读回来。
     * 缓存挂在 shotEdit 上（弹窗一次生命周期），不模块级常驻——
     * 形态在资产中心随时会被改名或删掉，跨次打开还拿旧缓存就会显示过期的名字。
     */
    const paintVariants = async () => {
      const box = root.querySelector('#sm-variants');
      if (!box || !shotEdit) return;
      const edit = shotEdit;
      const request = (edit.variantRequest || 0) + 1;
      edit.variantRequest = request;
      const selectedAssets = [...edit.selected]
        .map((id) => (shotCache.assets || []).find((a) => a.id === id))
        .filter(Boolean);
      if (!selectedAssets.length) {
        edit.variantsLoading = false;
        if (!edit.selected.size) edit.sel.clear();
        box.innerHTML = '';
        paintReferenceRequirements(edit, [], []);
        return;
      }
      edit.variantsLoading = true;
      for (const a of selectedAssets) {
        if (!edit.variants[a.id]) {
          try {
            edit.variants[a.id] = await api.assetVariants(a.id);
          } catch (e) {
            edit.variants[a.id] = null;      // 读失败要在界面上说出来，不能当"没有形态"
            edit.variantError = edit.variantError || {};
            edit.variantError[a.id] = e.message || String(e);
          }
        }
      }
      if (shotEdit !== edit || edit.variantRequest !== request) return;
      edit.variantsLoading = false;
      const all = selectedAssets.flatMap((a) => edit.variants[a.id] || []);
      const loadedIds = new Set(all.map((variant) => variant.id));
      const allLoaded = selectedAssets.length === edit.selected.size
        && selectedAssets.every((asset) => Array.isArray(edit.variants[asset.id]));
      for (const id of edit.sel) {
        const owner = edit.variantOwners.get(id);
        if ((owner && !edit.selected.has(owner)) || (allLoaded && !loadedIds.has(id))) edit.sel.delete(id);
      }
      for (const variant of all) edit.variantOwners.set(variant.id, variant.asset_id);
      paintReferenceRequirements(edit, selectedAssets, all);
      box.innerHTML = selectedAssets.map((a) => {
        const list = shotEdit.variants[a.id];
        if (list === null) {
          return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
            <span class="t-desc">读不到：${escapeHtml(shotEdit.variantError?.[a.id] || '未知错误')}</span></div>`;
        }
        if (!list.length) {
          return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
            <span class="t-desc">这条资产还没有形态。可到「资产创作」添加。</span></div>`;
        }
        const chips = list.map((v) => `<button type="button" class="chip ${shotEdit.sel.has(v.id) ? 'blue' : 'plain'}"
            data-pick-variant="${v.id}" title="${escapeHtml(v.prompt || '')}">
            ${escapeHtml(v.name)}</button>`).join('');
        return `<div class="pick-block"><div class="pick-grp">${escapeHtml(a.name)} 的形态</div>
          <div class="pick-row">${chips}</div></div>`;
      }).join('') + (shotEdit.sel.size ? `
        <div class="as-actions u-mt-6">
          <button type="button" class="btn xs" data-merge-variant-prompt
            title="把选中形态的提示词并进这一镜的提示词；并进的是文本，你还能改">
            把形态描述并进提示词</button>
          <span class="t-dim">已选 ${shotEdit.sel.size} 个形态</span>
        </div>` : '');
      box.querySelectorAll('[data-pick-variant]').forEach((btn) => {
        btn.addEventListener('click', () => {
          const id = Number(btn.dataset.pickVariant);
          if (shotEdit.sel.has(id)) shotEdit.sel.delete(id);
          else shotEdit.sel.add(id);
          paintVariants();
        });
      });
      box.querySelector('[data-merge-variant-prompt]')?.addEventListener('click', () => {
        const el = root.querySelector('#sm-prompt');
        const lines = all.filter((v) => shotEdit.sel.has(v.id) && v.prompt)
          .map((v) => `${v.name}：${v.prompt}`);
        if (!lines.length) { el.focus(); return; }
        const cur = el.value.trim();
        el.value = [cur, ...lines].filter(Boolean).join('；');
      });
    };

    const closeShot = () => {
      shotEdit = null;
      if (shotModal) shotModal.hidden = true;
    };

    const openShot = (shot) => {
      if (!shotModal) return;
      shotEdit = {
        id: shot ? shot.id : null,
        selected: new Set(shot ? shot.asset_ids : []),
        sel: new Set(shot ? shot.variant_ids : []),
        extra: shot ? {
          shot_size: shot.shot_size || '',
          camera_move: shot.camera_move || '',
          aspect: shot.aspect || '',
          style: shot.style || '',
          negative_prompt: shot.negative_prompt || '',
          trim_in_ms: Number(shot.trim_in_ms || 0),
          trim_out_ms: Number(shot.trim_out_ms || 0),
          transition: shot.transition || 'cut',
          first_frame_image: shot.first_frame_image || '',
          last_frame_image: shot.last_frame_image || '',
        } : {},
        variants: {}, variantError: {}, variantOwners: new Map(), presets: [],
        referenceRequirements: new Map(), variantLabels: shot?.variant_labels || {},
        query: '',
      };
      for (const { asset_id, variant_id, purpose } of shot?.reference_requirements || []) {
        const key = `${asset_id}/${variant_id ?? ''}`;
        const prev = shotEdit.referenceRequirements.get(key)?.value;
        shotEdit.referenceRequirements.set(key, { asset_id, variant_id, value: prev ? `${prev}\n${purpose}` : purpose });
        if (variant_id) shotEdit.variantOwners.set(variant_id, asset_id);
      }
      const referencePanel = root.querySelector('#sm-reference-needs');
      referencePanel.hidden = true;
      referencePanel.open = Boolean(shotEdit.referenceRequirements.size);
      root.querySelector('#sm-reference-fields').replaceChildren();
      root.querySelector('#shot-modal-title').textContent = shot
        ? `编辑第 ${shot.seq} 镜` : '新建镜头';
      root.querySelector('#sm-summary').value = shot ? shot.summary : '';
      root.querySelector('#sm-prompt').value = shot ? shot.prompt : '';
      root.querySelector('#sm-duration').value = shot ? shot.duration : 5;
      const sizeEl = root.querySelector('#sm-size');
      if (sizeEl) sizeEl.value = shot ? (shot.shot_size || '') : '';
      const moveEl = root.querySelector('#sm-move');
      if (moveEl) moveEl.value = shot ? (shot.camera_move || '') : '';
      const styleEl = root.querySelector('#sm-style');
      if (styleEl) styleEl.value = shot ? (shot.style || '') : '';
      const qEl = root.querySelector('#sm-asset-q');
      qEl.value = '';
      qEl.oninput = () => { if (shotEdit) { shotEdit.query = qEl.value; paintPicker(); } };
      root.querySelector('#sm-error').textContent = '';
      paintPicker();
      paintVariants();
      shotModal.hidden = false;
      root.querySelector('#sm-preset-name').value = '';
      root.querySelector('#sm-preset-note').textContent = '套用只修改当前弹窗，保存镜头后生效。';
      paintPresetList();
      void loadPresets(shotEdit);
      root.querySelector('#sm-summary').focus();
    };

    function paintPresetList() {
      const select = root.querySelector('#sm-preset');
      select.innerHTML = '<option value="">选择搭配</option>' + shotEdit.presets.map((preset, i) =>
        `<option value="${i}">${escapeHtml(preset.name)}${preset.missing ? ' · 有失效引用' : ''}</option>`).join('');
    }

    async function loadPresets(edit) {
      const request = (edit.presetRequest || 0) + 1;
      edit.presetRequest = request;
      try {
        const presets = await api.episodeAssetPresets(pickedEpisodeId);
        if (shotEdit !== edit || edit.presetRequest !== request) return;
        edit.presets = presets;
        paintPresetList();
      } catch (error) {
        if (shotEdit === edit) root.querySelector('#sm-preset-note').textContent = error.message;
      }
    }

    function selectedPreset() {
      const value = root.querySelector('#sm-preset').value;
      return shotEdit && value !== '' ? shotEdit.presets[Number(value)] : null;
    }

    root.querySelector('#sm-apply-preset')?.addEventListener('click', () => {
      const preset = selectedPreset();
      if (!preset) return;
      if (!preset.asset_ids.length) {
        root.querySelector('#sm-preset-note').textContent = '这套搭配已无可用资产，请重新选择。';
        return;
      }
      shotEdit.selected = new Set(preset.asset_ids);
      shotEdit.sel = new Set(preset.variant_ids);
      paintPicker();
      paintVariants();
      root.querySelector('#sm-preset-note').textContent = preset.missing
        ? `已套用可用引用，跳过 ${preset.missing} 项失效引用。确认后保存镜头。`
        : '已套用，可以继续调整并保存镜头。';
    });

    root.querySelector('#sm-save-preset')?.addEventListener('click', async (event) => {
      const edit = shotEdit;
      if (!edit) return;
      const input = root.querySelector('#sm-preset-name');
      const name = input.value.trim();
      const note = root.querySelector('#sm-preset-note');
      if (edit.variantsLoading) { note.textContent = '请等形态读取完成。'; return; }
      if (!name || !edit.selected.size) {
        note.textContent = '请填写名称并选择至少一条资产。';
        return;
      }
      const ok = await run('保存搭配', () => api.saveEpisodeAssetPreset(pickedEpisodeId, {
        name, asset_ids: [...edit.selected], variant_ids: [...edit.sel],
      }), { btn: event.currentTarget });
      if (ok && shotEdit === edit) {
        note.textContent = `已保存「${name}」。`;
        input.value = '';
        await loadPresets(edit);
      }
    });

    root.querySelector('#sm-delete-preset')?.addEventListener('click', async (event) => {
      const edit = shotEdit;
      const preset = selectedPreset();
      const button = event.currentTarget;
      if (!preset || !(await confirmDanger({ title: '删除资产搭配',
        body: `删除「${escapeHtml(preset.name)}」这套搭配？`, okText: '删除' })) || shotEdit !== edit) return;
      const ok = await run('删除搭配', () => api.deleteEpisodeAssetPreset(pickedEpisodeId, preset.name), { btn: button });
      if (ok && shotEdit === edit) await loadPresets(edit);
    });

    const saveShot = async () => {
      if (!shotEdit) return;
      const summary = root.querySelector('#sm-summary').value.trim();
      const errEl = root.querySelector('#sm-error');
      if (shotEdit.variantsLoading) { errEl.textContent = '请等形态读取完成。'; return; }
      if (!summary) { errEl.textContent = '内容不能为空'; return; }
      const duration = Number(root.querySelector('#sm-duration').value);
      if (!(duration > 0 && duration <= 60)) {
        errEl.textContent = '时长要在 1—60 秒之间';
        return;
      }
      const requirements = [...shotEdit.referenceRequirements.values()]
        .filter(({ asset_id, variant_id }) => shotEdit.selected.has(asset_id)
          && (variant_id === null || shotEdit.sel.has(variant_id)))
        .flatMap(({ asset_id, variant_id, value }) => value.split(/\r?\n/).map((purpose) => purpose.trim())
          .filter(Boolean).map((purpose) => ({ asset_id, variant_id, purpose })));
      if (requirements.length > 120 || requirements.some((item) => Array.from(item.purpose).length > 30)) {
        errEl.textContent = '每镜最多填写 120 项用途，每项不超过 30 个字符。';
        return;
      }
      const body = {
        ...(shotEdit.extra || {}),
        summary,
        prompt: root.querySelector('#sm-prompt').value.trim(),
        duration,
        shot_size: root.querySelector('#sm-size')?.value.trim() || '',
        camera_move: root.querySelector('#sm-move')?.value.trim() || '',
        style: root.querySelector('#sm-style')?.value.trim() || '',
        asset_ids: [...shotEdit.selected],
        // 服务端会保证父资产也在 asset_ids 里（只勾形态没勾人的那种手滑由它补上）
        variant_ids: [...shotEdit.sel],
        reference_requirements: requirements,
      };
      const saveBtn = root.querySelector('#sm-save');
      errEl.textContent = '';
      const edit = shotEdit;
      const ok = edit.id
        ? await run('保存镜头', () => api.updateShot(edit.id, body), { btn: saveBtn })
        : await run('新建镜头', () => api.createShot(pickedEpisodeId, body), { btn: saveBtn });
      if (!ok || shotEdit !== edit) return;
      closeShot();
      refresh();
    };

    root.querySelectorAll('[data-shot-view]').forEach((btn) => {
      btn.addEventListener('click', () => {
        shotViewMode = btn.dataset.shotView === 'grid' ? 'grid' : 'table';
        refresh();
      });
    });
    root.querySelector('#shot-new')?.addEventListener('click', () => openShot(null));
    root.querySelector('#shot-new-empty')?.addEventListener('click', () => openShot(null));
    root.querySelectorAll('[data-edit-shot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const shot = shotCache.shots.find((s) => s.id === Number(btn.dataset.editShot));
        if (shot) openShot(shot);
      });
    });
    if (shotModal) {
      root.querySelector('#sm-merge-spec')?.addEventListener('click', () => {
        const promptEl = root.querySelector('#sm-prompt');
        if (!promptEl) return;
        promptEl.value = mergeShotSpecsToPrompt(promptEl.value, {
          shot_size: root.querySelector('#sm-size')?.value || '',
          camera_move: root.querySelector('#sm-move')?.value || '',
          style: root.querySelector('#sm-style')?.value || '',
        });
        promptEl.focus();
      });
      root.querySelector('#sm-cancel')?.addEventListener('click', closeShot);
      root.querySelector('#sm-save')?.addEventListener('click', saveShot);
      shotModal.addEventListener('click', (e) => { if (e.target === shotModal) closeShot(); });
      bindModalDismiss(shotModal, closeShot);
    }

    root.querySelectorAll('[data-move-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.moveShot);
        const dir = btn.dataset.dir;
        const ids = (shotCache.shots || []).map((s) => s.id);
        const idx = ids.indexOf(id);
        const targetIdx = dir === 'up' ? idx - 1 : idx + 1;
        if (idx < 0 || targetIdx < 0 || targetIdx >= ids.length) return;
        [ids[idx], ids[targetIdx]] = [ids[targetIdx], ids[idx]];
        const ok = await run('调整镜序', () => api.reorderShots(pickedEpisodeId, ids), { btn });
        if (ok) refresh();
      });
    });

    root.querySelectorAll('[data-dup-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const id = Number(btn.dataset.dupShot);
        const ok = await run('复制镜头', () => api.duplicateShot(id), { btn });
        if (!ok) return;
        window.dispatchEvent(new CustomEvent('app:toast', {
          detail: { text: '已复制到下一镜', kind: 'ok' },
        }));
        refresh();
      });
    });

    // 分镜 → 生成中心：把项目/集/镜/提示词一次交棒，不在这一页开第二个提交框。
    // 走 navstate 的一次性草稿而不是地址栏参数：刷新后不应该再弹一次。
    // 0037：一镜的生产档案。走 openDetail 而不是自己拼地址——
    // 它负责把 `#shot/a123` 写进地址栏，刷新与粘贴都回得到同一镜。
    root.querySelectorAll('[data-shot-wb]').forEach((btn) => {
      btn.addEventListener('click', () => openDetail('shot', Number(btn.dataset.shotWb)));
    });
    root.querySelectorAll('[data-gen-shot]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const shot = shotCache.shots.find((s) => s.id === Number(btn.dataset.genShot));
        setJobPrefill({
          projectId: store.currentId,
          episodeId: pickedEpisodeId,
          shotId: Number(btn.dataset.genShot),
          capability: 'video',
          // 镜头视频就是 `shot_video` 这个场景（键定死在 0035 的种子里）。
          // 带上它，提交框才会把"这个场景谁可能行、别的为什么不行"摆出来。
          sceneKey: 'shot_video',
          prompt: shot ? ((shot.prompt || '').trim() || shot.summary) : '',
          params: shot ? {
            image: shot.first_frame_image || '',
            last_frame_image: shot.last_frame_image || '',
          } : undefined,
          requireReferenceImage: Boolean(shot?.first_frame_image || shot?.last_frame_image),
          requireLastFrame: Boolean(shot?.last_frame_image),
        });
        window.dispatchEvent(new CustomEvent('app:go', { detail: 'generate' }));
      });
    });

    root.querySelectorAll('[data-del-shot]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        if (!(await confirmDanger({ title: '删除镜头',
                                   body: '这一镜的内容、提示词与引用都会一起删掉。',
                                   okText: '删除' }))) return;
        // 同 assets.js：不包 run() 的话后端拒绝=静默，页面还照样刷新成"已删除"
        const ok = await run('删镜头', () => api.deleteShot(Number(btn.dataset.delShot)));
        if (!ok) return;
        refresh();
      });
    });

    /* ---------- 资产引用：只读 chip，点它去资产详情 ---------- */
    root.querySelectorAll('[data-goto-asset]').forEach((chip) => {
      chip.addEventListener('click', () => {
        // 这里曾经写的是 `setSub('assets', {character:1, scene:2, prop:3})`——
        // 那是 v0.97 之前"二级导航＝类型"的写法。v0.98 起这一层是**工作区**
        // （0 资产库／1 资产创作／2 文本提取），同一份下标两种含义的结果是：
        // 点角色跳到资产创作、点道具被钳到文本提取，而人只想看这条资产是谁。
        const id = Number(chip.dataset.gotoAsset);
        setSub('assets', 0);
        setParam('assets', id);
        window.dispatchEvent(new CustomEvent('app:go', { detail: 'assets' }));
      });
    });
}
