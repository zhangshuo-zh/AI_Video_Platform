import { loadIssueWork } from '../episode-work.js';
import { issueState } from '../issue-work-view.js';
import { api } from '../api.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { gotoEntry } from '../goto.js';
import { fileChoice } from '../review-media.js';

export function replacementStatus(target, working) {
  const c = target.candidate;
  if (!target.available || !c?.approved) return '没有已签候选';
  if (target.capability !== 'video') return '非视频，须单独核对';
  if (!working?.binding) return '工作版缺少可确认的绑定';
  const b = working.binding;
  if (b.job_id !== c.job_id) return '工作版仍用其他作业';
  if (b.index !== c.artifact_index) return '同作业，文件不同';
  if (!c.base_version || b.version !== c.base_version) return '文件版本已变化';
  if (!working.review_id) return '当前签字待核';
  return '';
}

function label(id,index) {
  if (!id) return '—';
  return '#'+Number(id)+(Number.isInteger(index) ? ' · 第 '+(index+1)+' 件' : ' · 下标未知');
}

export function replacementPanel(modal, source, row, signal, leave) {
  const container = modal.querySelector('[data-cp-replacements]');
  const uid = store.user?.id;
  const {project_id:pid,episode_id:eid} = source;
  const valid = () => !signal.aborted && container.isConnected && store.user?.id === uid &&
    store.currentId === pid && store.currentEpisodeId === eid;
  const check = store.can('audio:read') && store.can('doc:read') && store.can('job:read');
  container.hidden = false;
  container.innerHTML = `<div class="r4-controls"><b>换片核对 · 原版 V${source.version}</b>
    <button type="button" class="btn xs" data-check-files>重新读取</button><span role="status"></span></div>
    <div class="r4-scroll"></div><p class="hint" data-impact></p>`;
  const status = container.querySelector('[role=status]'), button = container.querySelector('button');
  const out = container.querySelector('.r4-scroll');
  function matches(current) {
    if (current?.composition_id !== source.id || current.issue.revision !== row.issue.revision ||
        issueState(current) !== 'compose' || current.targets.length !== row.targets.length) return false;
    return row.targets.every((t,i) => {
      const next = current.targets[i];
      return ['shot_id','seq','job_id','artifact_index','capability','available'].every(k => t[k] === next[k]) &&
        ['job_id','artifact_index','base_version','approved'].every(k => t.candidate[k] === next.candidate?.[k]);
    });
  }
  function show(shots, diff) {
    const byId = new Map((shots||[]).map(s => [s.shot_id,s]));
    const flags = [];
    out.innerHTML = `<table><thead><tr><th>镜头</th><th>原版</th><th>工作版</th><th>已签候选</th><th>需核对</th></tr></thead>
      <tbody>${row.targets.map((t,i) => {
        const w = byId.get(t.shot_id);
        const reason = !shots ? '未取得工作版' : replacementStatus(t,w);
        if (reason) flags.push(t.seq);
        return `<tr><td>第 ${t.seq} 镜</td><td>${label(t.job_id,t.artifact_index)}</td>
          <td>${label(w?.binding?.job_id,w?.binding?.index)}</td>
          <td>${label(t.candidate.job_id,t.candidate.artifact_index)}</td>
          <td>${reason ? '<strong>'+esc(reason)+'</strong>' : '文件一致'}
            ${t.capability === 'video' ? '<button type="button" class="btn xs" data-fix-shot="'+i+'">去对比</button>' : ''}</td></tr>`;
      }).join('')}</tbody></table>`;
    status.textContent = !shots ? '未能读取工作版，合成前须核对' :
      flags.length ? '请先检查第 '+flags.join('、')+' 镜' : '本次读取文件一致，提交时仍会复核';
    const fields = diff && [diff.audio_changed && '音轨或起点',diff.mix_changed && '混音',
      diff.subtitles_changed && '字幕',diff.output_changed && '输出参数'].filter(Boolean);
    const info = !diff ? '没有完整的工作版对照。' : diff.blocking?.length ?
      '工作版检查提示 '+diff.blocking.join('、') : fields.length ? '工作版默认设置与原版有差异 · '+fields.join('、') : '工作版默认音轨、字幕、混音和输出设置未见差异。';
    container.querySelector('[data-impact]').textContent = info+' 此处按普通工作版默认设置对照，最终以本次配置和预检为准。';
  }
  out.onclick = e => {
    const b = e.target.closest('[data-fix-shot]');
    if (!b || !valid()) return;
    const t = row.targets[Number(b.dataset.fixShot)];
    if (!t || !t.candidate?.approved || !store.can('project:read')) return;
    const choice = fileChoice(t.candidate);
    if (!choice) { status.textContent = '候选版本不完整，请返回原问题。'; return; }
    const entry = {module:'shot',project_id:pid,episode_id:eid,shot_id:t.shot_id,job_id:t.candidate.job_id,
      focus:'cut', strictChoice:true, reviewReturn:{origin:'issue',projectId:pid,episodeId:eid,
        issueId:row.issue.id,jobId:row.issue.job_id,artifactChoice:choice}};
    if (gotoEntry(entry)) leave();
  };
  button.onclick = async () => {
    if (!valid() || button.disabled) return;
    status.textContent = '读取工作版绑定与默认设置…';
    button.disabled = true;
    out.replaceChildren();
    container.querySelector('[data-impact]').textContent = '';
    const [work,desk,diff] = await Promise.allSettled([
      loadIssueWork(pid,eid,source.job_id,signal),
      check ? api.audioDesk(pid,eid,signal) : Promise.resolve(null),
      api.compareComposition(source.id,{}, {signal}),
    ]);
    if (!valid()) return;
    button.disabled = false;
    if (work.status === 'rejected') {
      status.textContent = '未能核实当前问题，请重新读取或返回原问题。';
      return;
    }
    if (!matches(work.value.find(r => r.issue.id === row.issue.id))) {
      status.textContent = '问题或替换清单已变化，请返回原问题重新核对。';
      return;
    }
    show(desk.value?.shots,diff.value?.version === source.version ? diff.value : null);
  };
  button.onclick();
}
