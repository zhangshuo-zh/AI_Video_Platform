import { replacementPanel } from './studio/replacement.js';
import { api } from './api.js';
import { loadIssueWork } from './episode-work.js';
import { issueState } from './issue-work-view.js';
import { useOutputSettings } from './composition-settings.js';

/** 退回版不能当作已签工程复制。按当前工作版取片，继承原版输出和混音。 */
export function repeatEditor(modal, signal, leave) {
  const info = modal.querySelector('[data-cp-repeat]');
  const cancel = modal.querySelector('[data-cp-cancel]');
  const title = modal.querySelector('#cp-modal-title');
  let settings, rework, reader;
  const clear = () => reader?.abort();
  signal.addEventListener('abort',clear,{once:true});
  function configure(source, row = null) {
    settings = useOutputSettings(modal, source);
    rework = null;
    let intro = '将按当前工作版重新取片。';
    title.textContent = `从 v${source.version} 重新发起一版`;
    if (row) {
      cancel.textContent = '返回原问题';
      clear();
      reader = new AbortController();
      replacementPanel(modal, source, row, reader.signal, leave);
      rework = {
        issue_id: row.issue.id, revision: row.issue.revision, source_id: source.id,
        picks: row.targets.map(t => ({
          shot_id: t.shot_id, job_id: t.candidate.job_id, artifact_index: t.candidate.artifact_index,
        })),
      };
      title.textContent = `问题 #${row.issue.id} · 从 v${source.version} 返工`;
      intro = `按当前工作版取片，提交时核对第 ${row.targets.map(t => t.seq).join('、')} 镜的已签替换文件。`;
    }
    info.textContent = intro + '已带入分辨率、帧率、配乐压低和各轨音量。请核对当前音轨、字幕与拟音。';
    info.hidden = false;
  }
  return {
    configure,
    issueId: () => rework?.issue_id,
    apply(body) {
      if (!settings) return body;
      return settings.apply(rework ? { ...body, rework } : body);
    },
    close() {
      if (!settings) return;
      clear();
      const panel = modal.querySelector('[data-cp-replacements]');
      panel.hidden = true;
      panel.replaceChildren();
      settings.restore();
      settings = rework = null;
      info.hidden = true;
      info.textContent = '';
      cancel.textContent = '取消';
      title.textContent = '新建成片';
    },
  };
}

export async function loadReworkSource(context, signal) {
  const { projectId, episodeId, compositionId, jobId, issueId, revision } = context;
  const [source, rows] = await Promise.all([
    api.composition(compositionId, { signal }),
    loadIssueWork(projectId, episodeId, jobId, signal),
  ]);
  const row = rows.find(r => r.issue.id === issueId);
  if (source.id !== compositionId || source.job_id !== jobId || source.project_id !== projectId ||
      source.episode_id !== episodeId || row?.composition_id !== compositionId ||
      row.issue.revision !== revision || issueState(row) !== 'compose') {
    throw new Error('原版、替换镜头或问题进度已变化，请重新核对本集问题返工。');
  }
  return { source, row };
}
