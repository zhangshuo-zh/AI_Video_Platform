import { api } from '../api.js';
import { escapeHtml as esc } from '../util.js';
import { currentScene } from './script-format.js';
import { currentScriptSource } from './script-source.js';

// 仍走既有五个操作。只有作者点选的文字要求会进入 instruction。
export const scriptPresets = {
  polish: [
    { short: '对白去解释', text: '删去对白里复述画面的解释，保留人物各自的措辞、语气和信息差' },
    { short: '心理转动作', text: '用眼神、停顿和手部动作表达情绪，保留原有情节和动机' },
    { short: '保留场次', text: '保留场次编号、场景标题和说话人标记，只改正文表达' },
    { short: '收紧节奏', text: '合并重复反应，保留关键停顿和转折前的线索' },
  ],
  expand: [
    { short: '补动作衔接', text: '补足人物在场内的走位和视线衔接，保持出入方向、道具位置连续' },
    { short: '补对手反应', text: '在对白间补入对手的细小反应，用动作交代关系变化' },
    { short: '丰富声场', text: '以场内环境声、脚步或器物声提示空间和情绪，避免解释性旁白' },
    { short: '守住原情节', text: '沿用已有场次、人物和道具，不新增事件与背景设定' },
  ],
  continue: [
    { short: '接住上一场', text: '承接末场的时间、人物位置与道具状态，从未完的动作或对话继续' },
    { short: '转入下一场', text: '用上一场结尾的声音或动作转场，下一场先写地点和时间，再写动作与对白' },
    { short: '留悬念', text: '以一个可见的线索收尾，保留悬念，不急于交代谜底' },
  ],
};

// 切换整场、手选片段或续写时始终复用开窗时的两个范围，不改编辑器选区。
export function scriptContext(root, source, offset, selection) {
  const here = currentScene(source, offset);
  let scene = null;
  if (here) {
    const text = source.slice(here.start, here.end);
    const start = Array.from(source.slice(0, here.start)).length;
    if (text) scene = { text, start, end: start + Array.from(text).length, title: here.title };
  }
  return { scene, selection, reference: currentScriptSource(root), useScene: false };
}

export function rewriteScope(state) {
  return state.scope === 'selection' && state.script?.useScene ? 'scene' : state.scope;
}

export function chooseScope(state, scope) {
  if (state.script) {
    const ctx = state.script;
    ctx.useScene = scope === 'scene';
    const { text, start, end } = ctx.useScene ? ctx.scene : ctx.selection;
    Object.assign(state, { text, start, end });
  }
  state.scope = state.preferredScope = scope === 'scene' ? 'selection' : scope;
}

export function writeMode(state) {
  if (state.operation === 'continue') return 'append';
  return state.scope === 'selection' ? 'replace_selection' : 'replace_document';
}

export function writeLabel(state) {
  if (state.operation === 'continue') return '追加到文末';
  return { selection: '替换选段', scene: '替换本场', document: '替换全文' }[rewriteScope(state)];
}

const versionLabel = (value) => String(value || '').replace(/^sha256:/, '').slice(0, 8);
const hints = {
  polish: '调整对白与节奏，保留事实和人物口吻。',
  expand: '补足动作和环境细节，保留事件顺序。',
  continue: '从剧本结尾接着写，回稿只包含新增段落。',
  scriptify: '把所选剧本内容整理成场景、动作和对白。也可将回稿单独另存为新剧本。',
  prompt: '每镜一行。建议复制回稿，写入会覆盖剧本相应内容。',
};

export function showScriptScope(root, state) {
  const scene = rewriteScope(state) === 'scene' ? state.script.scene : null;
  const range = state.scope === 'selection' ? `第 ${state.start + 1}–${state.end} 字` : '整篇剧本';
  const take = scene ? scene.title + ' · ' : '';
  const source = state.scope === 'selection' ? state.text : state.source;
  root.querySelector('#ai-source-label').textContent = `${take}${range}（${Array.from(source).length} 字）`;
  root.querySelector('#ai-scope-note').textContent = hints[state.operation];
  root.querySelector('#script-ai-write').textContent = '确认写入时 · ' + writeLabel(state);
}

// 对照不等于授权。复用参考勾选、两篇限额和重新计价，不把原文夹进用户指令。
export function markScriptReference(root, state) {
  const source = state.script.reference;
  const list = root.querySelector('#ai-ref-docs');
  const note = list.querySelector('p.modal-meta');
  if (!note || !list.querySelector('.ai-ref-list')) return;
  note.textContent = '仅作设定和前情参考。每篇最多 6000 字，前集取结尾，其余取开头。含资产共限 15000 字。';
  if (!source) return;
  const item = list.querySelector(`[data-ai-ref-doc="${source.id}"]`);
  if (!item) return;
  const label = item.closest('label');
  label.classList.add('script-ai-ref');
  label.querySelector('span').textContent = `正在对照 · ${source.title} · ${versionLabel(source.version)}`;
  item.setAttribute('aria-describedby', 'script-ai-note');
  const info = document.createElement('p');
  info.id = 'script-ai-note';
  info.textContent = item.checked ? '已勾选对照原章' : '勾选后才引用对照原章';
  if (source.end > source.start) {
    const covered = Array.from(source.content.slice(0, source.end).trimStart()).length <= 6000;
    info.textContent += covered ? '，按文档开头取材，不单独发送划选片段。' : '，划选内容超出开头 6000 字，无法完整带入。';
  } else {
    info.textContent += '，从开头最多取 6000 字。';
  }
  note.before(info);
}

function includedSource(state) {
  const source = state.script?.reference;
  return source && state.refDocIds.includes(source.id) ? source : null;
}

export function scriptReceipt(state) {
  const source = includedSource(state);
  const range = rewriteScope(state) === 'scene' ? state.script.scene.title : '';
  return `<div class="script-ai-receipt">
    <strong>${esc(writeLabel(state))}</strong>
    <span>${esc(range ? range + ' · ' : '')}剧本版本 ${esc(versionLabel(state.version))}</span>
    ${source ? `<span>参考原章《${esc(source.title)}》 · ${esc(versionLabel(source.version))}</span>` : ''}
  </div>`;
}

// ref_doc_ids 只携带编号。发起调用和写入前，分别核对这次实际勾选的对照原章。
export async function checkScriptReference(state) {
  const source = includedSource(state);
  if (!source) return;
  const [meta, content] = await Promise.all([
    api.document(source.id, { signal: state.signal }),
    api.docContent(source.id, { signal: state.signal }),
  ]);
  if (meta.id !== source.id || meta.project_id !== state.project || meta.kind !== 'novel'
      || meta.episode_id !== source.episode_id || meta.title !== source.title
      || content.id !== source.id || !source.version || content.version !== source.version) {
    throw new Error('对照原章已变化，请重新打开原章，核对后再改编。');
  }
}
