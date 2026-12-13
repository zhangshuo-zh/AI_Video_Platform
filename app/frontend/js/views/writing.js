import { newDocModal, editDocMetaModal, renameEpisodeModal, aiModalHtml, extractModalHtml } from './writing-modals.js';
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
const AI_POLL_MS = 1500;

// 文本抽取（W13）。和 AI 改写分开：抽取的产物是候选，不是一份新正文，
// 因此它有自己的弹窗、自己的轮询与自己的"确认入库"动作。
let ex = null;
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

// 二级标签下标 → 文档类型。0 小说、1 剧本；2 是分镜（走 shot 表，不在这里）
const TAB_KIND = { 0: 'novel', 1: 'script' };
const KIND_LABEL = { novel: '小说', script: '剧本' };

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
    body = loadErr ? `<div class="card">${errorBox('这份正文', loadErr)}</div>` : editorHtml(current);
  } else {
    body = `<div class="card"><div class="empty">
      <div class="empty-t">${docs.length ? '选一份来写' : '还没有' + KIND_LABEL[kind] + '文档'}</div>
      <p>${docs.length ? '左边点一份，或者新建一份。'
                       : (canWrite ? '新建一份，正文会落到工作区里并生成第一次提交。'
                                   : '等项目里有人建第一份——只读角色看不到新建钮。')}</p>
    </div></div>`;
  }

  // 文档树按"全项目共用 / 第 N 集"分组。列表接口已经按 kind → 集序 → 标题
  // 排好，这里顺着顺序切组即可，不再自己排一遍（两处排序规则一分叉，
  // 界面上就会出现"树里顺序和接口顺序不一样"这种没人解释得清的事）。
  const groups = [];
  docs.forEach((d) => {
    const key = d.episode_id == null ? 'all' : String(d.episode_id);
    let group = groups.find((g) => g.key === key);
    if (!group) {
      group = {
        key,
        title: d.episode_title ? `第 ${d.episode_seq} 集 · ${d.episode_title}` : '全项目共用',
        rows: [],
      };
      groups.push(group);
    }
    group.rows.push(d);
  });

  const docRow = (d) => {
    const [label, tone] = DOC_STATUS[d.status] || [escapeHtml(d.status), 'gray'];
    return `
      <div class="t ${d.id === pickedDocId ? 'on' : ''}" data-doc="${d.id}">
        ${escapeHtml(d.title)}
        <span class="chip ${tone}">${label}</span>
        ${d.lock_holder_name && d.lock_holder_id !== store.user?.id
          ? `<span class="chip amber" title="锁到 ${escapeHtml(d.lock_expires_at)}，超时自己松开">
               ${escapeHtml(d.lock_holder_name)} 在改</span>` : ''}
        <span class="t-dim u-float-r">
          <button class="btn sm danger" data-del-doc="${d.id}" data-title="${escapeHtml(d.title)}"
                  ${canWrite ? '' : 'disabled'}>删</button>
        </span>
      </div>`;
  };

  const list = groups.map((g) => `
    <div class="grp doc-group"><span>${escapeHtml(g.title)}</span>
      <span class="t-dim">${g.rows.length} 份</span></div>
    ${g.rows.map(docRow).join('')}`).join('');

  return `
  <section class="view on">
    <div class="page-head">
      <h1>创作中心</h1>
      <p>${KIND_LABEL[kind]} · ${escapeHtml(project.name)}${current ? ' / ' + escapeHtml(current.title) : ''}</p>
      <div class="right">${subRow}</div>
    </div>

    <div class="as-split">
      <div class="card tree">
        <div class="grp u-grp-split">
          <span>${KIND_LABEL[kind]}文档 · ${docs.length} 份</span>
          ${canWrite ? '<button class="btn sm primary" id="doc-new">新建</button>' : ''}
        </div>
        ${docs.length ? list : '<p class="hint u-pad-hint">这一类还没有稿子。</p>'}
      </div>
      ${body}
    </div>

    ${newDocModal(project.id)}
    ${editDocMetaModal()}
    ${aiModalHtml()}
    ${extractModalHtml()}
  </section>`;
}

function editorHtml(doc) {
  const canWrite = store.can('doc:write');
  const heldByOther = doc.lock_holder_name && doc.lock_holder_id !== store.user?.id;
  const [label] = DOC_STATUS[doc.status] || [escapeHtml(doc.status)];
  return `
  <div class="card">
    <div class="card-head">
      <h2>${escapeHtml(doc.title)}</h2>
      <span class="sub">${escapeHtml(doc.rel_path)}</span>
      <div class="right">
        ${canWrite ? `
          <select id="doc-status" class="ctl sm u-w-auto"
                  title="草稿 → 润色 → 定稿；定稿只改状态，不冻结内容">
            ${Object.entries(DOC_STATUS).map(([key, [text]]) => `
              <option value="${key}"${key === doc.status ? ' selected' : ''}>${text}</option>`).join('')}
          </select>
          <button class="btn sm" id="doc-meta-edit"
                  data-doc-title="${escapeHtml(doc.title)}"
                  data-doc-ep="${doc.episode_id ?? ''}"
                  title="修改文档标题或所属创作单元，不丢失未保存正文">改标题/分集</button>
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
  bindSubChips(root, async (i) => {
    if (!(await guardEdit({ view: 'writing', project: store.currentId, sub: i }))) return;
    if (i !== tab) resetEditor();          // 换的是另一类文档，草稿不能跟着带过去
    setSub('writing', i);
    refresh();
  });
  // 复数：集/镜那一屏可能同时出现两张错误卡（:1346 与 :1506），
  // 只绑第一颗等于第二颗是死的（2026-11-10 自查）。
  bindRetryButtons(root, refresh);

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

  /* ---------- 新建与修改元信息共用的分集下拉 ＋ 快捷建集 ---------- */
  const populateEpisodeSelect = async (selectEl, selectedId) => {
    if (!selectEl) return;
    selectEl.innerHTML = '<option value="">全项目共用（总纲、人物小传这一类）</option>';
    try {
      const eps = await api.episodes(store.currentId);
      eps.forEach((ep) => {
        const opt = document.createElement('option');
        opt.value = String(ep.id);
        opt.textContent = `第 ${ep.seq} 集 · ${ep.title}`;
        selectEl.appendChild(opt);
      });
      if (selectedId != null && selectedId !== '') {
        selectEl.value = String(selectedId);
      }
    } catch { /* 拉不到就只给"全项目共用"，不挡弹窗 */ }
  };

  const bindQuickEpisode = (modalEl, prefix) => {
    const box = modalEl?.querySelector(`#${prefix}-ep-box`);
    const selectEl = modalEl?.querySelector(`#${prefix}-ep`);
    const createRow = modalEl?.querySelector(`#${prefix}-ep-create-row`);
    const inputEl = modalEl?.querySelector(`#${prefix}-ep-quick-title`);
    const btnEl = modalEl?.querySelector(`#${prefix}-ep-quick-add`);
    if (!box || !selectEl || !createRow || !inputEl || !btnEl) {
      return { resetMode: () => {}, resolveEpisodeId: async () => (selectEl?.value ? Number(selectEl.value) : null) };
    }
    let mode = 'select';
    const setMode = (next) => {
      mode = next === 'create' ? 'create' : 'select';
      box.querySelectorAll('[data-ep-mode]').forEach((b) => b.classList.toggle('on', b.dataset.epMode === mode));
      selectEl.hidden = mode === 'create';
      createRow.hidden = mode !== 'create';
      if (mode === 'create') inputEl.focus();
    };
    box.querySelectorAll('[data-ep-mode]').forEach((b) => {
      b.addEventListener('click', () => setMode(b.dataset.epMode));
    });
    const quickCreate = async () => {
      const title = inputEl.value.trim();
      if (!title) { inputEl.focus(); return undefined; }
      let created = null;
      const ok = await run('新建一集', async () => {
        created = await api.createEpisode(store.currentId, title);
        await store.loadEpisodes(store.currentId);
      }, { btn: btnEl });
      if (!ok || !created) return undefined;
      const opt = document.createElement('option');
      opt.value = String(created.id);
      opt.textContent = `第 ${created.seq} 集 · ${created.title}`;
      selectEl.appendChild(opt);
      selectEl.value = String(created.id);
      inputEl.value = '';
      setMode('select');
      return created.id;
    };
    btnEl.addEventListener('click', quickCreate);
    inputEl.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') { e.preventDefault(); quickCreate(); }
    });
    return {
      resetMode: () => { inputEl.value = ''; setMode('select'); },
      resolveEpisodeId: async () => {
        if (mode === 'create') return await quickCreate();
        return selectEl.value ? Number(selectEl.value) : null;
      },
    };
  };

  /* ---------- 新建（弹窗）：低频动作不占主页面 ---------- */
  const modal = root.querySelector('#nd-modal');
  if (modal) {
    const titleEl = root.querySelector('#nd-title');
    const bodyEl = root.querySelector('#nd-body');
    const epEl = root.querySelector('#nd-ep');
    const saveBtn = root.querySelector('#nd-save');
    const close = () => { modal.hidden = true; saveBtn.disabled = false; };
    const epPicker = bindQuickEpisode(modal, 'nd');

    root.querySelector('#doc-new')?.addEventListener('click', async () => {
      titleEl.value = ''; bodyEl.value = '';
      epPicker.resetMode();
      await populateEpisodeSelect(epEl, store.currentEpisodeId ?? '');
      modal.hidden = false;
      titleEl.focus();
    });

    const create = async () => {
      const title = titleEl.value.trim();
      if (!title) { titleEl.focus(); return; }
      const episodeId = await epPicker.resolveEpisodeId();
      if (episodeId === undefined) return;
      let created = null;
      const ok = await run('新建', async () => {
        created = await api.createDocument(store.currentId, {
          kind: TAB_KIND[tab],
          title,
          episode_id: episodeId,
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

  /* ---------- 修改文档标题与挂靠分集（不重置编辑器未保存草稿） ---------- */
  const metaModal = root.querySelector('#dm-modal');
  if (metaModal) {
    const titleEl = root.querySelector('#dm-title');
    const epEl = root.querySelector('#dm-ep');
    const saveBtn = root.querySelector('#dm-save');
    const close = () => { metaModal.hidden = true; saveBtn.disabled = false; };
    const epPicker = bindQuickEpisode(metaModal, 'dm');

    root.querySelector('#doc-meta-edit')?.addEventListener('click', async (e) => {
      const btn = e.currentTarget;
      titleEl.value = btn.dataset.docTitle || '';
      epPicker.resetMode();
      await populateEpisodeSelect(epEl, btn.dataset.docEp || '');
      metaModal.hidden = false;
      titleEl.focus();
    });

    const saveMeta = async () => {
      const title = titleEl.value.trim();
      if (!title) { titleEl.focus(); return; }
      const episodeId = await epPicker.resolveEpisodeId();
      if (episodeId === undefined) return;
      const ok = await run('保存文档信息', () => api.updateDocument(pickedDocId, {
        title,
        episode_id: episodeId,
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

  /* ---------- 编辑器 ---------- */
  const ta = root.querySelector('#doc-text');
  if (!ta) return;
  const docId = pickedDocId;
  const countEl = root.querySelector('#doc-count');
  const saveBtn = root.querySelector('#doc-save');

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

  root.querySelector('#doc-status')?.addEventListener('change', async (e) => {
    const ok = await run('改状态', async () => {
      await api.setDocumentStatus(docId, e.target.value);
      await store.load();                 // 项目中心的"已定稿"计数跟着走
    });
    if (ok) refresh();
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
      closeAi();
      ai = {
        docId,
        docTitle,
        scriptTitle: `${docTitle}（剧本）`.slice(0, 80),
        operation: 'polish',
        scope: selected.trim() ? 'selection' : 'document',
        start, end, text: selected,
        instruction: '',
        options: null,
        error: '',
        jobId: null, preview: null, timer: null, busy: false,
      };
      aiModal.hidden = false;
      paintAiForm(root);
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
      };
      exModal.hidden = false;
      paintEx(root);
      await loadExOptions(root);
    };
    root.querySelector('#doc-extract')?.addEventListener('click', openEx);
    exModal.addEventListener('click', (e) => { if (e.target === exModal) closeEx(); });
    bindModalDismiss(exModal, closeEx);
  }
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
  // 金额只走 `util.js` 的 `formatMoney()`（`generate.js:48` 也这么转）：
  // 币种从 `o.currency` 来——后端 `services/doc_ai.py:71` 一直在下发它，
  // 这里先前把 `¥` 写死，清单换币种时界面会照发人民币符号。
  const isLocal = o.execution_mode === 'local';
  const price = formatMoney(o.unit_price_micros, o.currency);
  const unitText = unitLabel(o.unit);
  if (!ex.run) {
    body.innerHTML = `
      <p class="modal-meta">从《${escapeHtml(o.doc_title)}》里抽角色／场景／道具／镜头。
        每条候选都必须带回原文逐字证据；<b>人点入库之前，资产库一行都不写</b>。</p>
      <div class="ai-price">
        <div><span class="grp">文档</span><b>${escapeHtml(o.doc_title)}</b></div>
        <div><span class="grp">正文</span><b>${o.chars} 字</b></div>
        <div><span class="grp">模型</span><b>${escapeHtml(o.provider)} / ${escapeHtml(o.model)}</b></div>
        ${isLocal
          ? '<div><span class="grp">运行方式</span><b>本地模型（不产生云端费用）</b></div>'
          : `<div><span class="grp">单价</span><b>${price} / ${escapeHtml(unitText)}</b></div>
             <div><span class="grp">预计用量（估算）</span><b>${o.estimated_quantity} ${escapeHtml(unitText)}</b></div>`}
        <div><span class="grp">健康</span><b>${escapeHtml(o.health_detail)}</b></div>
      </div>
      ${isLocal ? '' : estimateNote(o)}
      <label class="modal-label" for="ex-instruction">额外要求（可不填，最多 2000 字）</label>
      <textarea id="ex-instruction" class="ctl" rows="2" maxlength="2000"
                placeholder="例如：只抽这一章出场的人物；镜头按段落切">${escapeHtml(ex.instruction)}</textarea>
      ${isLocal ? '' : `<label class="ai-confirm">
        <input type="checkbox" id="ex-confirm" ${ex.confirm ? 'checked' : ''}>
        <span>我确认这次按供应商计费；同一份正文与要求 24 小时内重复提交不会再花钱</span>
      </label>`}
      ${ex.force ? `<label class="ai-confirm">
        <input type="checkbox" id="ex-force" checked>
        <span>忽略 24 小时缓存，强制重新抽取</span>
      </label>` : ''}
      ${err}`;
    actions.innerHTML = `
      <button class="btn" id="ex-close">取消</button>
      <button class="btn primary" id="ex-start"
              ${o.health_state === 'ok' ? '' : 'disabled'}>开始抽取</button>`;
    body.querySelector('#ex-instruction')?.addEventListener('input', (e) => {
      ex.instruction = e.target.value;
    });
    body.querySelector('#ex-confirm')?.addEventListener('change', (e) => {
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
  if (!ex || ex.busy) return;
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

/** 弹窗第一幕：操作、范围、附加要求、计价与确认。 */
function paintAiForm(root) {
  const body = root.querySelector('#ai-body');
  const actions = root.querySelector('#ai-actions');
  if (!body || !actions || !ai) return;
  const locked = AI_OPS[ai.operation]?.scope === 'document';
  body.innerHTML = `
    <p class="modal-meta">选一种操作，必要时写两句附加要求。提交后先看 diff，
      <b>确认之前正文不会变</b>；应用时写回工作区并生成一次 Git 提交。</p>

    <span class="modal-label">操作</span>
    <div class="ai-ops" id="ai-ops">
      ${Object.entries(AI_OPS).map(([key, info]) => `
        <button type="button" class="chip ${key === ai.operation ? 'blue' : 'plain'}"
                data-ai-op="${key}">${info.label}</button>`).join('')}
    </div>

    <span class="modal-label">处理范围</span>
    <div class="ai-ops" id="ai-scopes">
      <button type="button" class="chip plain" data-ai-scope="document">整篇</button>
      <button type="button" class="chip plain" data-ai-scope="selection"
              ${ai.text.trim() ? '' : 'disabled title="先在正文里选中一段"'}>选中段落</button>
    </div>
    <p class="modal-meta" id="ai-scope-note"></p>

    <label class="modal-label" for="ai-instruction">附加要求（可不填，最多 2000 字）</label>
    <textarea id="ai-instruction" class="ctl" rows="3" maxlength="2000"
              placeholder="例如：保留第一人称；对白更口语；不要新增人物">${escapeHtml(ai.instruction)}</textarea>

    <span class="modal-label" id="ai-price-label">这次要花多少钱</span>
    <div id="ai-price" class="ai-price"><span class="t-dim">正在取计价…</span></div>

    <label class="ai-confirm" id="ai-confirm-wrap">
      <input type="checkbox" id="ai-confirm">
      <span>我确认这次按供应商计费（文本同样是云端调用，价格以清单为准）</span>
    </label>
    <p class="modal-err" id="ai-error">${escapeHtml(ai.error)}</p>`;
  actions.innerHTML = `
    <button class="btn" id="ai-cancel">取消</button>
    <button class="btn primary" id="ai-submit">提交并预览</button>`;

  body.querySelectorAll('[data-ai-op]').forEach((btn) => {
    btn.addEventListener('click', () => {
      ai.operation = btn.dataset.aiOp;
      if (AI_OPS[ai.operation].scope === 'document') ai.scope = 'document';
      ai.options = null;
      syncAiForm(root);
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
  body.querySelector('#ai-instruction')?.addEventListener('input', (e) => {
    ai.instruction = e.target.value;
  });
  actions.querySelector('#ai-cancel')?.addEventListener('click', closeAi);
  actions.querySelector('#ai-submit')?.addEventListener('click', () => submitAi(root));
  syncAiForm(root);
  loadAiOptions(root);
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
    if (locked && btn.dataset.aiScope === 'selection') btn.disabled = true;
  });
  const note = root.querySelector('#ai-scope-note');
  if (note) {
    note.textContent = locked
      ? `${info.label}固定处理整篇：${info.hint}`
      : (ai.scope === 'selection'
          ? `只处理选中的 ${charCount(ai.text)} 字：${info.hint}`
          : `处理整篇 ${charCount(draft ?? '')} 字：${info.hint}`);
  }
}

async function loadAiOptions(root) {
  if (!ai) return;
  const box = root.querySelector('#ai-price');
  if (!box) return;
  const wanted = `${ai.operation}/${ai.scope}/${ai.start}/${ai.end}`;
  box.innerHTML = '<span class="t-dim">正在取计价…</span>';
  try {
    const data = await api.docAiOptions(ai.docId, {
      operation: ai.operation, scope: ai.scope,
      start: ai.start, end: ai.end, selection_text: ai.text,
    });
    // 期间人又换了操作：这次回来的旧报价不能盖掉新的
    if (!ai || `${ai.operation}/${ai.scope}/${ai.start}/${ai.end}` !== wanted) return;
    ai.options = data;
    box.innerHTML = aiPriceHtml(data);
    const isLocal = data.execution_mode === 'local';
    const priceLabel = root.querySelector('#ai-price-label');
    if (priceLabel) priceLabel.textContent = isLocal ? '运行方式与健康' : '这次要花多少钱';
    const confirmWrap = root.querySelector('#ai-confirm-wrap');
    if (confirmWrap) confirmWrap.hidden = isLocal;
    const btn = root.querySelector('#ai-submit');
    if (btn) btn.disabled = data.health_state !== 'ok';
  } catch (err) {
    if (!ai) return;
    ai.options = null;
    box.innerHTML = `<span class="t-bad">${escapeHtml('取不到计价：' + err.message)}</span>`;
    const btn = root.querySelector('#ai-submit');
    if (btn) btn.disabled = true;
  }
}

function aiPriceHtml(o) {
  const health = o.health_state === 'ok'
    ? '<span class="chip green">可用</span>'
    : `<span class="chip amber">${escapeHtml(o.health_state)}</span>
       <span class="t-dim">${escapeHtml(o.health_detail)}</span>`;
  if (o.execution_mode === 'local') {
    return `
      <div><span class="grp">供应商 / 模型</span><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b></div>
      <div><span class="grp">运行方式</span><span class="chip green">本地模型</span>
        <span class="t-dim">不产生云端费用</span></div>
      <div><span class="grp">健康</span>${health}</div>
      <div><span class="grp">本次输入</span><b>${o.chars}</b> 字，输出上限 ${o.max_tokens} token</div>
      <div class="ai-source"><span class="grp">来源</span>
        <span class="t-dim">${escapeHtml(o.source)}</span></div>`;
  }
  const unit = escapeHtml(unitLabel(o.unit));
  const priceText = formatMoney(o.unit_price_micros, o.currency);
  const costMicros = Math.round(o.estimated_quantity * o.unit_price_micros);
  // 金额一律走 `formatMoney()`——它按金额自适应小数位（< 0.01 给 4 位），
  // 正是为了"一笔 ¥0.0036 不被显示成 ¥0.00"。先前这里是
  // `toFixed(3)` 再手工 trim 尾零，等于第二份口径。
  const costText = formatMoney(costMicros, o.currency);
  const tokens = Math.round(o.estimated_quantity * 1_000_000);
  return `
    <div><span class="grp">供应商 / 模型</span><b>${escapeHtml(o.provider)} · ${escapeHtml(o.model)}</b></div>
    <div><span class="grp">健康</span>${health}</div>
    <div><span class="grp">单价</span><b>${priceText}</b> / ${escapeHtml(unit)}
      <span class="t-dim">（清单价）</span></div>
    <div><span class="grp">本次输入</span><b>${o.chars}</b> 字，输出上限 ${o.max_tokens} token</div>
    <div><span class="grp">预计用量（估算）</span><b>${o.estimated_quantity}</b> ${escapeHtml(unit)}
      <span class="t-dim">≈ ${tokens.toLocaleString()} token</span></div>
    <div><span class="grp">预计费用（估算）</span><b>${costText}</b>
      <span class="t-dim">（向上取整到 0.001）</span></div>
    ${estimateNote(o)}
    <div class="ai-source"><span class="grp">价格来源</span>
      <span class="t-dim">${escapeHtml(o.source)}</span></div>`;
}

async function submitAi(root) {
  if (!ai || ai.busy) return;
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
  const canCopy = done && Boolean(p.content);
  if (head) head.textContent = `AI ${p.operation_label || AI_OPS[ai.operation]?.label || '改写'} · 作业 #${ai.jobId}`;

  const tone = p.status === 'succeeded' ? 'green'
    : p.status === 'failed' || p.status === 'cancelled' ? 'red' : 'blue';
  body.innerHTML = `
    <p class="modal-meta">结果先放在这里对照，<b>还没有写进正文</b>。
      ${canSaveScript
        ? '剧本化推荐点击「另存为新剧本」，保留小说原稿不覆盖。'
        : '应用后写工作区并生成一次 Git 提交；失败时原文保持不动。'}</p>
    <div class="ai-status">
      <span class="chip ${tone}" title="${escapeHtml(p.status_label || p.status || '')}">${escapeHtml(publicStatus(p.status || 'queued'))}</span>
      ${p.base_version ? `<span class="t-dim">基线 ${escapeHtml(String(p.base_version).slice(0, 18))}…</span>` : ''}
      ${!terminal ? '<span class="t-dim">worker 正在跑，界面每 1.5 秒问一次</span>' : ''}
    </div>
    ${p.note ? `<p class="modal-meta">${escapeHtml(p.note)}</p>` : ''}
    ${p.error_message ? `<p class="modal-err">${escapeHtml(p.error_message)}</p>` : ''}
    ${ai.error ? `<p class="modal-err">${escapeHtml(ai.error)}</p>` : ''}
    ${p.diff ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.diff)}</pre>`
      : (canSaveScript ? `<pre class="diff ai" id="ai-diff">${escapeHtml(p.content)}</pre>` : '')}
    ${done && p.can_apply ? `<p class="modal-meta">应用后约 ${p.applied_chars} 字
      （AI 结果 ${p.result_chars} 字，盘上原文 ${p.base_chars} 字）。</p>` : ''}
    ${canSaveScript ? `
      <label class="modal-label" for="ai-script-title">新剧本标题（自动继承当前分集）</label>
      <input id="ai-script-title" class="ctl" maxlength="80" value="${escapeHtml(ai.scriptTitle || '')}"
             placeholder="例如 第一章（剧本）">` : ''}`;

  actions.innerHTML = `
    <button class="btn" id="ai-close">关闭</button>
    ${canCopy ? '<button class="btn" id="ai-copy-result">复制结果</button>' : ''}
    ${canSaveScript ? '<button class="btn primary" id="ai-save-script">另存为新剧本</button>' : ''}
    ${done && p.can_apply ? `<button class="btn ${canSaveScript ? '' : 'primary'}" id="ai-apply">${canSaveScript ? '覆盖原文档' : '应用并提交'}</button>` : ''}
    ${terminal && !p.can_apply && !canSaveScript ? '<button class="btn" id="ai-again">改一下再试</button>' : ''}`;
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

    const shotRows = shots.map((s, idx) => `
      <tr data-sid="${s.id}">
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
        <div class="right"><span class="chip plain">${shots.length} 镜</span>${subRow}</div>
      </div>

      <div id="shots-split" class="as-split">
        <div class="card tree">
          <div class="grp">创作单元 · 建与删都在这一栏</div>
          ${epList}
          ${createEp}
        </div>

        <div class="card">
          <div class="card-head">
            <h2>分镜</h2><span class="sub">一镜一行；提交作业去生成中心</span>
            <div class="right">
              <div class="sb-view-toggle" role="group" aria-label="分镜视图切换">
                <button type="button" class="btn xs${shotViewMode === 'table' ? ' on' : ''}" data-shot-view="table">紧凑表格</button>
                <button type="button" class="btn xs${shotViewMode === 'grid' ? ' on' : ''}" data-shot-view="grid">故事板画廊</button>
              </div>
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
          ${assetErr ? errorLine('资产名单', assetErr) : ''}
          ${jobErr ? errorLine('作业状态', jobErr) : ''}
          ${shotErr ? errorBox('这一集的镜头', shotErr) : shots.length ? (shotViewMode === 'grid' ? `
          <div class="sb-grid">${shotCards}</div>` : `
          <div class="table-wrap">
            <table>
            <thead><tr><th>镜号</th><th>内容 / 提示词</th><th>引用资产</th>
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

    const epRenameModal = root.querySelector('#ep-rename-modal');
    if (epRenameModal) {
      const erTitle = root.querySelector('#er-title');
      const erSave = root.querySelector('#er-save');
      const closeRename = () => { epRenameModal.hidden = true; erSave.disabled = false; };
      root.querySelector('#ep-rename')?.addEventListener('click', (e) => {
        erTitle.value = e.currentTarget.dataset.epTitle || '';
        epRenameModal.hidden = false;
        erTitle.focus();
      });
      const saveRename = async () => {
        const title = erTitle.value.trim();
        if (!title) { erTitle.focus(); return; }
        const ok = await run('修改集名', async () => {
          await api.updateEpisode(pickedEpisodeId, title);
          await store.loadEpisodes(store.currentId);
        }, { btn: erSave });
        if (!ok) return;
        closeRename();
        refresh();
      };
      erSave?.addEventListener('click', saveRename);
      erTitle?.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); saveRename(); } });
      root.querySelector('#er-cancel')?.addEventListener('click', closeRename);
      epRenameModal.addEventListener('click', (e) => { if (e.target === epRenameModal) closeRename(); });
      bindModalDismiss(epRenameModal, closeRename);
    }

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
