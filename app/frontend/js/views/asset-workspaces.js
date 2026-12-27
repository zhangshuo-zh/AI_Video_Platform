import { escapeHtml } from '../util.js';
import { store, watchWorker } from '../store.js';
import { gotoEntry } from '../goto.js';
import { getSub } from '../navstate.js';

/**
 * 资产中心三个工作区的公共件。
 *
 * 单独一个模块是因为三个页面都要知道"自己是第几个工作区"，而
 * `assets.js` 是它们的调度者——让 studio 反向 import assets.js 会形成
 * 循环依赖（ES Module 的环里顶层取值可能还是 undefined）。
 *
 * 顺序必须与 `modules.js` 里 assets.subs 一字不差：侧栏高亮与页内切换器
 * 读的是同一个下标，反着写的结果是"高亮资产库、页面摆的是候选"。
 */
export const WORKSPACES = [
  { key: 'library', label: '资产总览' },
  { key: 'studio', label: '资产创作' },
  { key: 'triage', label: '文本提取' },
];

export const WS_LABELS = WORKSPACES.map((w) => w.label);

/** 当前工作区下标。二级导航越界由 router 在渲染前钳回，这里只兜 undefined。 */
export const wsIndex = () => Math.min(WORKSPACES.length - 1, Math.max(0, getSub('assets') ?? 0));

export const wsKey = () => WORKSPACES[wsIndex()].key;

export function setWsIndex(sub) { gotoEntry({ module: 'assets', sub }); }

export { takeStudioTarget } from '../navstate.js';

// 只更新执行器及队列说明，不刷新整页，避免打断资产编辑。
function workerInfo() {
  const w = store.confirmedWorker;
  if (!w) return ['gray', '状态待更新', ''];
  if (!w.online) return ['red', 'Worker 离线', '作业会排着等它，不会自己开跑'];
  const { queued, running } = w.queue || {};
  const counted = Number.isFinite(queued) && Number.isFinite(running);
  return ['green', 'Worker 在线', counted && (queued || running) ? `排队 ${queued} · 运行 ${running}` : ''];
}

export function workerChip() {
  const [tone, label, note] = workerInfo();
  return `<span class="chip ${tone}" data-asset-worker>${label}</span>`
    + `<span class="t-dim" data-asset-queue ${note ? '' : 'hidden'}>${escapeHtml(note)}</span>`;
}

export function bindWorkerChip(root, signal) {
  const chip = root.querySelector('[data-asset-worker]');
  const queue = root.querySelector('[data-asset-queue]');
  if (!chip || !queue) return;
  const sync = () => {
    const [tone, label, note] = workerInfo();
    chip.className = 'chip ' + tone;
    chip.textContent = label;
    queue.textContent = note;
    queue.hidden = !note;
  };
  watchWorker(signal, sync);
  sync();
}

/**
 * 「这条资产还缺什么」的清单。详情页与分诊页用它。
 *
 * 和资产库卡片上那颗「缺参考图／缺提示词」徽章**不是同一个口径**，也不是重复实现：
 * 列表接口不返回人物档案与形态，那里只能算到图与提示词两项；这一份多出来的
 * 档案／简介／形态三项是详情页本来就已经读回来的数据。
 * 两处都用"缺就是缺"这同一个判据，只是可算的集合不同——把列表也拉去读档案
 * 就是每个资产多两趟回库（v0.97 刚为这类 N+1 收过一轮）。
 */
export function missingOf(asset, profile, variants) {
  if (!asset) return [];
  const out = [];
  if (!(asset.ref_images || []).length) out.push('参考图（第一张就是封面）');
  if (!(asset.consistency_prompt || '').trim()) out.push('一致性提示词');
  if (!(asset.summary || '').trim()) out.push('简介');
  if (asset.kind === 'character') {
    const written = profile && (profile.biography || profile.personality
      || profile.growth_arc || profile.text_prompt);
    if (!written) out.push('人物档案（履历／性格／成长过程）');
    if (!(variants || []).length) out.push('至少一个服饰形态');
  } else if (!(variants || []).length) {
    out.push(asset.kind === 'scene' ? '至少一个视角形态' : '至少一个状态形态');
  }
  return out;
}
