/** 成片与产物审核共用作业号定位及整条签字。相同集的多个版本不可互换。 */
import { bindDeliveryQuality } from './delivery-quality.js';
import { bindContinuity, continuityButton } from './continuity.js';
import { api } from './api.js';
import { exportPosition, positionMatches } from './film-library.js';
import { localPosition } from './workspace/preparation.js';
import { seekMedia } from './media-playback.js';
import { gotoEntry } from './goto.js';
import { store } from './store.js';
import { escapeHtml } from './util.js';

export function sameVersion(comp, review) {
  return comp.project_id === review.project_id && comp.episode_id === review.episode_id
    && comp.job_id === review.job_id;
}

export function isCompositionReview(review) {
  return !review.shot_id && review.provider_code === 'ffmpeg';
}

export async function compositionOf(review, signal) {
  if (!isCompositionReview(review) || !store.can('job:read')) return null;
  const list = await api.compositions(review.project_id, {}, { signal });
  return list.find(comp => sameVersion(comp, review)) || null;
}

export function wholeSignature(review) {
  return review?.signatures.find(sign => sign.anchor === 'artifact');
}

export function signatureBadge(review) {
  if (!review) return '<span class="chip gray">签字状态未知</span>';
  const whole = wholeSignature(review);
  if (whole?.decision === 'approved' && review.whole_approved === false) {
    return `<span class="chip amber" title="${escapeHtml(review.block_reason || '')}">签字需复核</span>`;
  }
  if (whole?.decision === 'approved') return '<span class="chip green">整条已通过</span>';
  if (whole?.decision === 'returned') return '<span class="chip amber">已退回</span>';
  if (whole?.decision === 'rejected') return '<span class="chip red">已驳回</span>';
  if (review.stale) return '<span class="chip amber">旧签字已失效</span>';
  return `<span class="chip gray">${review.signatures.length ? '整条待签' : '待审核'}</span>`;
}

export function compositionActions(comp, review, { reviewing = false, badgeInHeader = false } = {}) {
  if (review && !sameVersion(comp, review)) return '';
  const approved = review?.whole_approved ?? (wholeSignature(review)?.decision === 'approved');
  const done = comp.status === 'succeeded';
  const locked = comp.timeline?.foley && !approved;
  const link = reviewing
    ? `<button class="btn sm" data-return-composition="${comp.id}">返回成片 v${comp.version}</button>`
    : done && comp.job_id && store.can('review:read')
      ? `<button class="btn sm ${approved ? '' : 'primary'}" data-review-composition="${comp.job_id}"
            ${comp.timeline?.foley ? `data-go-foley-review="${comp.job_id}"` : ''}>
           ${approved ? '查看审核' : '去审核成片'}</button>` : '';
  // 普通剪辑工程可独立导出。拟音工程含正式 MP4，必须已有当版整条签字。
  const downloads = !reviewing || approved ? `
    ${done && comp.artifact_url && !locked ? `<a class="btn sm" href="${escapeHtml(comp.artifact_url)}"
      download="第${comp.episode_seq}集-v${comp.version}.mp4" data-download-composition>下载 MP4</a>` : ''}
    ${locked ? '<span class="hint">整条通过后可导出拟音工程包</span>'
      : `<a class="btn sm ${approved ? 'primary' : ''}" href="${escapeHtml(api.compositionExportBundleUrl(comp.id))}"
          data-export-composition="${comp.id}" download>导出工程包 (.zip)</a>`}` : '';
  return `<div class="cr-actions" data-composition-actions="${comp.id}">
      ${done && !reviewing && !badgeInHeader && store.can('review:read') ? signatureBadge(review) : ''}
      ${done && store.can('job:read') ? '<button class="btn sm" data-quality-open aria-haspopup="dialog">交付质检</button>' : ''}
      ${done && comp.shot_count > 1 && store.can('job:read') ? continuityButton : ''}
      ${link}${downloads}
      ${done && store.can('job:read') ? `<button class="btn sm" data-go-delivery="${comp.id}">交付中心 →</button>` : ''}
    </div>`;
}

export function bindCompositionActions(host, comp, options = {}) {
  bindDeliveryQuality(host, comp, options);
  bindContinuity(host, { projectId: comp.project_id, episodeId: comp.episode_id, episodeSeq: comp.episode_seq,
    comp, ...options });
  const scope = { project_id: comp.project_id, episode_id: comp.episode_id };
  // 成片中心与审核页都播放该版导出文件，只在版本凭据完全一致时交接播放头。
  const { player, review, signal, resume } = options;
  const verified = review?.base_version && sameVersion(comp, review);
  if (player && verified && positionMatches(comp,resume)) {
    seekMedia(player,resume.time,signal);
    const back=host.querySelector('[data-go-delivery]');
    if (back) back.textContent='返回交付中心 →';
  }
  if (resume?.origin === 'cut-handoff' && player) {
    if (verified && resume.compositionId === comp.id && resume.projectId === comp.project_id &&
        resume.jobId === comp.job_id && resume.episode === comp.episode_id && resume.version === review.base_version) {
      seekMedia(player, resume.time, signal);
    } else {
      host.querySelector('[data-composition-actions]')?.insertAdjacentHTML('afterend',
        '<p class="bar warn" role="status">无法核对原成片版本，未恢复播放位置。</p>');
    }
  }
  const handoff = () => {
    if (!verified || !player || !player.readyState) return undefined;
    return { origin:'cut-handoff', projectId:comp.project_id, episode:comp.episode_id,
      compositionId:comp.id, jobId:comp.job_id, version:review.base_version, time:player.currentTime };
  };
  host.querySelector('[data-go-delivery]')?.addEventListener('click', () =>
    gotoEntry({ ...scope, module:'delivery', param:comp.id,
      onEnter:()=>{ localPosition('film-transfer').from=exportPosition(comp,player); } }));
  host.querySelector('[data-review-composition]')?.addEventListener('click', () =>
    gotoEntry({ ...scope, module: 'review', sub: 1, job_id: comp.job_id, reviewReturn: handoff() }));
  host.querySelector('[data-return-composition]')?.addEventListener('click', () =>
    gotoEntry({ ...scope, module: 'composition', sub: 0, param: comp.id, reviewReturn: handoff() }));
}
