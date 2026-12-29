import { api } from './api.js';
import { escapeHtml } from './util.js';

const extensions = { video: /\.(mp4|webm|mov|m4v|mkv)$/i, image: /\.(png|jpg|jpeg|webp|gif|avif)$/i };
const decisions = { approved: '通过', returned: '退回', rejected: '驳回' };

// 下标始终指向原清单。缺件仍在菜单中占位，不能让第二个文件变成第一个。
export function mediaFiles(job) {
  const pattern = extensions[job?.capability];
  if (!pattern) return [];
  return (job.artifacts || []).flatMap((file, index) => pattern.test(file.path)
    ? [{ index, name: file.path.split('/').pop(), available: file.exists && file.size > 0 }] : []);
}

export function reviewMediaIndex(job) {
  if (!job || (job.status && job.status !== 'succeeded')) return -1;
  const files = mediaFiles(job);
  // 新响应中的 null 表示没有唯一选件。只有旧响应且仅有一个媒体时才能推断。
  const index = 'media_index' in job ? job.media_index : files.length === 1 ? files[0].index : null;
  return files.some(f => f.index === index && f.available) ? index : -1;
}

export function videoArtifactIndex(job) {
  return job?.capability === 'video' ? reviewMediaIndex(job) : -1;
}

// 只定位快照使用的文件。历史快照缺少版本或件号时，用原路径和字节数
// 唯一匹配，不能拿今天的签字决定旧成片当时用了哪一件。
export function snapshotChoice(job, media) {
  if (!job?.artifact_version || job.job_id !== media.job_id ||
      (media.media_kind && media.media_kind !== job.capability) ||
      (media.artifact_version != null && media.artifact_version !== job.artifact_version)) return null;
  const index = media.artifact_index;
  if (index != null && (!Number.isInteger(index) || index < 0)) return null;
  if ((!media.artifact_version || index == null) && (!media.path || !(media.bytes > 0))) return null;
  const files = mediaFiles(job).filter(f => {
    const file = job.artifacts[f.index];
    return f.available && (index == null || f.index === index) &&
      (media.path == null || file.path === media.path) && (media.bytes == null || file.size === media.bytes);
  });
  return files.length === 1 ? { jobId:job.job_id, version:job.artifact_version, index:files[0].index } : null;
}

// 审核、工作台和只读交接均校验同一份清单，不接受自动回退到其他件。
export function matchesVideoChoice(target, choice) {
  return target?.capability === 'video' && matchesMediaChoice(target, choice);
}

export function matchesMediaChoice(target, choice) {
  return !!choice?.version && choice.jobId === target?.job_id
    && choice.version === (target.base_version || target.artifact_version)
    && choice.index >= 0 && reviewMediaIndex(target) === choice.index;
}

export function mediaLabel(job) {
  const index = reviewMediaIndex(job);
  return index >= 0 && job.artifacts.length > 1 ? ` · 第 ${index + 1} 件` : '';
}

// 只传递返回审核所需的标识。目标页会重新请求作业并核对版本。
export function fileChoice(source) {
  const version = source?.base_version || source?.expected_artifact_version;
  if (!version || !Number.isInteger(source.artifact_index)) return null;
  return { jobId: source.job_id, version, index: source.artifact_index };
}

// 只覆盖审核播放器的副本，正式舞台和合成永远使用后端给出的下标。
export function reviewSelection(job, selection, signs = job?.signatures) {
  if (!job) return job;
  const files = mediaFiles(job);
  const version = job.artifact_version || job.base_version;
  const selected = selection?.jobId === job.job_id && selection.version === version;
  const original = reviewMediaIndex(job);
  const index = selected ? selection.index : original;
  const multi = files.length > 1 || (original < 0 && files.some(f => f.available));
  const itemIndex = multi && files.some(f => f.index === index && f.available) ? index : null;
  const anchor = multi ? (itemIndex == null ? null : `artifact:${itemIndex}`) : job.sign?.anchor || 'artifact';
  const current = (signs || []).filter(s => s.current !== false && (s.job_id == null || s.job_id === job.job_id));
  return {
    ...job, files, multi, itemIndex, anchor, original, current,
    media_index: multi ? itemIndex : original < 0 ? null : original,
    sign: multi ? current.find(s => s.anchor === anchor) : job.sign,
  };
}

export function mediaPicker(target) {
  if (!target?.multi) return '';
  const choices = target.files.map(({ index, name, available }) => {
    const decision = target.current.find(s => s.anchor === `artifact:${index}`)?.decision;
    const status = available ? decisions[decision] || '未签' : '不可用';
    return `<option value="${index}" ${index === target.itemIndex ? 'selected' : ''} ${available ? '' : 'disabled'}>
      第 ${index + 1} 件 · ${escapeHtml(name)} · ${status}</option>`;
  });
  return `<label class="review-file-picker"><span class="review-field-label">审核文件</span>
    <select class="ctl" data-review-file aria-label="审核文件">
      <option value="" disabled ${target.itemIndex == null ? 'selected' : ''}>请选择要核对的文件</option>
      ${choices.join('')}
    </select></label>`;
}

export function mediaNotice(job) {
  if (!job) return '';
  const reason = job.block_reason || (job.stale && !job.signatures?.length ? '产物或签字版本已变，请重新核对并签字。' : '');
  const selected = job.multi && job.original >= 0 && !reason
    ? `当前通过的是第 ${job.original + 1} 件。` : '';
  return reason || selected
    ? `<p class="${reason ? 'bar warn' : 'hint'}" data-review-reason>${escapeHtml(reason || selected)}</p>` : '';
}

// 只核对回执是否自洽。通过资格仍由服务端给出，不用前端的进度代替。
function validChecklist(cl, check, state) {
  const { human, auto, counts, missing, can_approve: allowed } = cl;
  if (typeof allowed !== 'boolean' || !Array.isArray(human) || !Array.isArray(auto)
      || !Array.isArray(missing) || !counts || !auto.every(a => typeof a?.level === 'string')) return false;
  const seen = new Set();
  const pending = new Set();
  let required = 0;
  for (const item of human) {
    if (typeof item?.code !== 'string' || !item.code || seen.has(item.code)
        || typeof item.required !== 'boolean' || ![null, 'pass', 'issue', 'na'].includes(item.state)) return false;
    seen.add(item.code);
    if (item.required) {
      required++;
      if (item.state === null) pending.add(item.code);
    }
  }
  if (['image', 'video'].includes(cl.capability) && !required) return false;
  // 同一版也可能被另一位审核人更新。回执里没有本次结论时，让用户重读确认。
  if (check && !human.some(item => item.code === check && item.state === state)) return false;
  const blocked = auto.filter(a => a.level === 'block').length;
  return counts.human_required === required && counts.human_done === required - pending.size
    && counts.human_missing === pending.size && counts.auto_total === auto.length && counts.auto_blocking === blocked
    && missing.length === pending.size && missing.every(code => pending.delete(code))
    && (!allowed || (!blocked && !missing.length));
}

export async function reviewChecklist(target, signal, check, state) {
  const version = target.artifact_version || target.base_version;
  const checklist = await (check
    ? api.saveJobChecklist(target.job_id, { base_version: version, items: [{ code: check, state, note: '' }] }, target.itemIndex)
    : api.jobChecklist(target.job_id, { signal, artifactIndex: target.itemIndex }));
  // 读取和保存共用回执。整条审核的件号是 null，不能拿某一件的结果代替。
  if (!version || checklist?.version !== version || checklist.job_id !== target.job_id
      || checklist.artifact_index !== (target.itemIndex ?? null) || checklist.capability !== target.capability) {
    throw new Error('清单与当前作业或文件不符，请重新打开该作业后核对。');
  }
  if (!validChecklist(checklist, check, state)) throw new Error('清单状态未确认，请重新读取后核对。');
  return checklist;
}

export function artifactPreview(job, active = false) {
  if (!job || !job.artifacts || !job.artifacts.length) return '<span class="hint">产物不可读或已清理</span>';
  const index = reviewMediaIndex(job);
  if (index < 0) return mediaFiles(job).length > 1
    ? '<span class="hint">请选择要核对的文件</span>' : '<span class="hint">产物不可预览或已清理</span>';
  const name = job.artifacts[index].path.split('/').pop() || '';
  const src = api.jobArtifactUrl(job.job_id, index);
  if (job.capability === 'video') {
    return `<video controls playsinline preload="${active ? 'metadata' : 'none'}" class="sw-preview-video" src="${src}"></video>`;
  }
  if (job.capability === 'image') {
    return `<img loading="lazy" src="${src}" alt="${escapeHtml(name)}" class="sw-preview-img">`;
  }
  return `<span class="hint mono">${escapeHtml(name)}</span>`;
}
