/** 每个镜头 × 每种画风独立保存四张图。预设中仅存槽名。 */
import { api, get, send } from './api.js';
import { escapeHtml, confirmDanger } from './util.js';
import { frameUrl } from './ui/media-url.js';

const esc = value => escapeHtml(String(value ?? ''));
const option = (key, name, value) => `<option value="${esc(key)}" ${value === key ? 'selected' : ''}>${esc(name)}</option>`;
const btn = (code, name, disabled=false) =>
  `<button type="button" class="btn sm" data-flute="${code}" ${disabled ? 'disabled' : ''}>${name}</button>`;
const keys = ['hang','grip','free','hold'];
const guide = ['空手 · 仍悬挂','指腹遮挡 · 未脱扣','空扣可见 · 同手翻腕','双手分开 · 穗结在左'];
const refPath = (board, key) => board.images['flute_' + key]?.path;

function segmentOptions(board, jobs, index, film) {
  const first = refPath(board, keys[index]);
  const last = refPath(board, keys[index + 1]);
  if (!first || !last || board.dirty) return [];
  return jobs.filter(job => {
    if (job.status !== 'succeeded' || job.block_reason || !job.media_ok || job.provider !== 'comfyui') return false;
    const p = JSON.parse(job.params || '{}');
    return p.seed === 121104 && p.fps === (film ? 24 : 16) && p.frames === p.fps + 1 &&
      p.image === first && (p.last_frame_image || '') === (film ? '' : last);
  });
}

export function flutePanel(lib, state, data) {
  const b = lib.board;
  if (!b) return '';
  const film = state.definition.style === 'film';
  const count = Object.keys(b.images).length;
  const anchor = b.slots.hang === 'previous' ? b.images.flute_hang : lib.images[b.slots.hang];
  const anchorUrl = !b.invalid.includes('hang') && anchor && (anchor.job_id
    ? api.jobArtifactUrl(anchor.job_id, anchor.index) : frameUrl(anchor.path, true));
  const sources = Object.entries(lib.images).filter(([k]) => ['first','last'].includes(k) || k.startsWith('ref-'));
  const cards = keys.map((key, i) => {
    const value = b.slots[key];
    const invalid = b.invalid.includes(key);
    const img = value === 'previous' ? b.images.flute_hang : lib.images[value];
    const url = !invalid && img && (img.job_id ? api.jobArtifactUrl(img.job_id, img.index) : frameUrl(img.path, true));
    return `<label><strong>0${i+1}　${esc(b.names[key])}</strong>
      ${url ? `<div class="wf-contact"><img src="${esc(url)}" alt="${esc(b.names[key])}参考">
        ${i && anchorUrl && b.overlay ? `<img class="wf-guide" src="${esc(anchorUrl)}" alt="" aria-hidden="true">` : ''}</div>` :
        `<span class="${invalid ? 'wf-error' : ''}">${invalid ? '来源已变，请重新选择' : '待补图'}</span>`}
      <small>${guide[i]}</small>
      <select class="ctl" data-flute-ref="${key}" aria-label="${esc(b.names[key])}参考图">
        ${option('', '暂不绑定', value)}
        ${key === 'hang' && b.captured ? option('previous', '前镜剪辑出点', value) : ''}
        ${sources.map(([id, item]) => option(id, item.title, value)).join('')}
        ${value && !img && value !== 'previous' ? option(value, '已失效', value) : ''}
      </select></label>`;
  }).join('');
  const lists = [0,1,2].map(i => segmentOptions(b, data.videos.jobs, i, film));
  const previous = b.previous;
  const controls = lists.map((list,i) => `<label>${esc(b.stages[4+i].title)}
      <select class="ctl" data-leg="${i}">${option('', list.length ? '选择视频' : '待生成', '')}
       ${list.map(j => option(String(j.job_id), '#' + j.job_id + (j.review_id ? ' · 已通过' : ' · 待审'), b.picks[i])).join('')}
      </select></label>`).join('');
  return `<details class="wf-flute" ${b.open ? 'open' : ''}><summary>沈遥 · 玉笛四状态
    <span>${b.dirty ? '有未保存的状态图' : count+'/4 已绑定'}　·　种子 121104</span></summary>
    <p class="hint">先载入方案，按顺序生成并审核关键帧，回到这里逐张绑定。可以先保存一部分。图只属于本镜和当前画风，不会修改原首尾帧。</p>
    <div class="actions">
      <button type="button" class="btn sm" data-flute="overlay" aria-pressed="${!!b.overlay}" ${anchorUrl ? '' : 'disabled'}>叠看悬挂构图</button>
      <button type="button" class="btn sm" data-flute="zoom" aria-pressed="${!!b.zoom}">手部放大 2×</button>
      <small>${b.overlay ? '半透明叠加第一张，检查头顶、肩线与腰带是否重合。' : '对照同一位置的手、腰扣和笛端。'}</small>
    </div>
    <div class="wf-state-grid ${b.zoom ? 'wf-zoom' : ''}">${cards}</div>
    <div class="actions">${btn('load','载入四状态方案')}${btn('save','保存状态图',!b.dirty)}
      ${btn('capture','取前镜出点作悬挂',!previous)}
      <small>${previous ? '已签视频 #'+previous.job_id+' · '+(previous.out_ms ? previous.out_ms+' ms' : '原片尾部') : '需相邻前镜有有效的已签工作版'}</small></div>
    <p class="hint">每段约 1 秒。${film ? 'LTX 只用起始图，结束状态由提示词引导，保留原声。' : 'Wan 使用相邻状态作首尾帧。'} 整镜对照用于比较一次生成的结果。试拍前可先采用旧版，避免自动选片跟随短片。</p>
    <div class="wf-tools">${controls}${btn('join','拼成待审候选',lists.some(list => !list.length))}</div>
  </details>`;
}

export async function loadBoard(url, style, signal) {
  const result = await get(url+'/flute?style='+encodeURIComponent(style), { signal });
  return init(result);
}

function init(result) {
  return { ...result, captured: result.slots.hang === 'previous', dirty: false, picks: [] };
}

export async function fluteAction(action, context) {
  const { lib, state, data, url, editor, signal, render, notice, active } = context;
  const board = lib.board;
  const style = state.definition.style;
  const base = { style, revision: data.setting.revision, version: board.version };
  board.open = true;
  if (['zoom','overlay'].includes(action)) {
    board[action] = !board[action];
    render();
    editor.querySelector('[data-flute="'+action+'"]')?.focus({preventScroll:true});
    return;
  }
  if (action === 'load') {
    if ((state.dirty || state.overrides.some(o => Object.keys(o).length)) &&
        !await confirmDanger({ title:'载入沈遥取笛方案？', body:'替换当前编辑的模块与临时换图，保留已保存的预设和四张状态图。',okText:'载入',scope:editor })) return;
    if (!active()) return;
    const stages = structuredClone(board.stages);
    const missing = keys.findIndex(k=>!refPath(board,k));
    Object.assign(state, { definition:{style,stages}, saved:null, builtin:'flute', dirty:false, sourceId:'',
      index: missing < 0 ? 4 : missing,
      name:'沈遥 · 取笛 · '+lib.builtins.find(p=>p.definition.style===style).name, overrides:stages.map(()=>({})) });
    render();
    notice('四张状态图、三段过渡和整镜对照已载入。模块逐一送单。');
    return;
  }
  if (action === 'join') {
    if (board.dirty) throw new Error('请先保存状态图');
    const segments = Array.from(editor.querySelectorAll('[data-leg]'), el => {
      const job = data.videos.jobs.find(j=>j.job_id===Number(el.value));
      if (!job) throw new Error('请按顺序选择三段视频');
      return {job_id:job.job_id, artifact_version:job.artifact_version};
    });
    const result = await send('POST',url+'/flute/assemble',{...base,segments},{signal,timeoutMs:120000});
    if (active()) notice('已登记候选 #'+result.job_id+' · '+result.frames+' 帧。刷新工作台后可对比、审核和采用。');
    return;
  }
  const capture = action === 'capture';
  if (capture && board.slots.hang && !await confirmDanger({ title:'重新截取前镜出点？',
      body:'将替换悬挂状态并保存当前状态图，原始素材保留。请核对后续姿势。',okText:'截取并保存',scope:editor })) return;
  if (!active()) return;
  const result = await send('PUT',url+'/flute',{...base, slots:board.slots, capture,
    previous:capture ? board.previous : null},{signal,timeoutMs:60000});
  if (!active()) return;
  lib.board = {...init(result), open:true};
  render();
  notice('已保存状态图 v'+result.version+'，请核对相邻状态的站位、笛长与穗结。');
}
