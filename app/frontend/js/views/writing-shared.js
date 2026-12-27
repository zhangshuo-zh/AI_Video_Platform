import { JOB_TERMINAL } from '../validation.js';
import { run, bindModalDismiss } from '../util.js';
import { api } from '../api.js';
import { store } from '../store.js';

// 作业状态的取值与配色在 js/validation.js（这一页原来是第二份，且与生成中心那份
// 逐字相同）。分镜表「作业」那一列的口径不变：状态本身由 Job 表说了算，镜头行只是读。
// `shot.status` 那一个候选（0004 带来的 todo|queued|done|failed）没有写入方，
// 拿它显示等于让界面说谎——0023 已经把它从表里摘掉了，这里也就只有一个真相源。
const isAiTerminal = (status) => JOB_TERMINAL.includes(status);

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

function charCount(text) {
  const value = String(text || '');
  let end = value.length;
  while (end && value[end - 1] === '\n') end--;
  let count = end;
  // 仅遇到代理对才校正，避免长稿每次输入都创建字符数组。
  const pair = /[\uD800-\uDBFF][\uDC00-\uDFFF]/g;
  while (pair.exec(value)) count--;
  return count;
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

export { charCount, KIND_LABEL, isAiTerminal, TAB_KIND, DOC_STATUS, SHARED_DOC_PRESETS, bindRenameEpisodeModal, DOC_STATUS_ORDER };
