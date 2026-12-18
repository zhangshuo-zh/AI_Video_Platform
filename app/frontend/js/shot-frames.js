/** 正式舞台与审核播放器使用相同的产物索引和交接规则。 */
import { api } from './api.js';
import { store } from './store.js';
import { confirmDanger, escapeHtml, run } from './util.js';
import { videoArtifactIndex } from './review-media.js';
export { videoArtifactIndex };

export function frameCaptureControls(d, player, job, suffix = '') {
  if (!store.can('doc:write') || videoArtifactIndex(job) < 0) return '';
  const out = d.setting.trim_out_ms;
  const tail = player === 'stage' ? `
    ${out > 0 ? `<select id="sw-tail-point" aria-label="截尾帧的位置" class="ctl sm">
      <option value="last">原片尾部</option>
      <option value="trim">已保存的剪辑出点 · ${out} ms</option>
    </select>` : ''}
    <button type="button" class="btn xs primary" id="sw-extract-tail"
      title="从正式作业 #${job.job_id} 的${out > 0 ? '所选位置' : '原片尾部'}截帧">
      ${d.next_shot_id ? '截尾帧给下一镜' : '截取本镜尾帧'}</button>` : '';
  return `${tail}<div class="row u-gap-6" data-frame-capture="${player}" data-frame-job="${job.job_id}"
      data-frame-index="${videoArtifactIndex(job)}">
    <select class="ctl sm" aria-label="当前帧保存位置">
      <option value="next" ${d.next_shot_id ? '' : 'disabled'}>写进下一镜首帧</option>
      <option value="self">存为本镜尾帧</option>
      <option value="save" selected>仅截取保存</option>
    </select>
    <button type="button" class="btn xs" id="sw-extract-current${suffix}">截取当前帧</button>
    <a class="btn xs" download hidden>下载已截帧</a>
  </div>`;
}

export function bindFrameCapture(root, d, players, refresh, toast) {
  let busy = false;
  root.querySelectorAll('[data-frame-capture]').forEach((controls) => {
    const player = controls.dataset.frameCapture;
    const video = players[player];
    const job = d.videos.jobs.find((item) => item.job_id === Number(controls.dataset.frameJob));
    // 同一作业在正式舞台和审核播放器可显示不同文件，随播放器冻结下标。
    const index = Number(controls.dataset.frameIndex);
    const capture = async (btn, tail) => {
      if (busy || !btn.isConnected) return;
      const target = tail ? (d.next_shot_id ? 'next' : 'self') : controls.querySelector('select').value;
      const next = target === 'next';
      if (!job?.artifact_version || !d.setting.revision || (next && !d.next_shot_revision)) {
        toast('截帧所需的版本信息不完整，请刷新后重试。');
        return;
      }
      if (!video || (!tail && (video.error || !Number.isFinite(video.currentTime)))) {
        toast('视频不可读，无法截取当前帧');
        return;
      }
      const trim = tail && root.querySelector('#sw-tail-point')?.value === 'trim';
      const ms = tail ? (trim ? d.setting.trim_out_ms : null) : Math.round(video.currentTime * 1000);
      const point = ms === null ? '原片尾部' : `${trim ? '剪辑出点' : '当前帧'} ${ms} ms`;
      const slot = next ? '下一镜首帧' : '本镜尾帧';
      const occupied = next ? d.next_shot_first_frame_image : target === 'self' && d.setting.last_frame_image;
      busy = true;
      try {
        if (occupied && !await confirmDanger({
          title: `替换${slot}？`, body: `将使用作业 #${job.job_id} 的${point}替换现有引用「${escapeHtml(occupied)}」。`,
          okText: '替换引用',
        })) return;
        if (!btn.isConnected) return;
        let result;
        const ok = await run(tail ? '截取尾帧' : '截取当前帧', async () => {
          result = await api.extractShotFrame(d.shot_id, {
            job_id: job.job_id,
            artifact_index: index,
            expected_artifact_version: job.artifact_version,
            expected_revision: d.setting.revision,
            ...(ms === null ? { position: 'last' } : { offset_ms: ms }),
            apply_to_next_shot: next,
            apply_to_self_last_frame: target === 'self',
            ...(next ? { expected_next_shot_id: d.next_shot_id, expected_next_revision: d.next_shot_revision } : {}),
          });
        }, { btn });
        if (!ok || !btn.isConnected) return;
        if (target === 'save') {
          const link = controls.querySelector('a[download]');
          link.href = result.frame_url;
          link.hidden = false;
          toast(`已保存作业 #${job.job_id} 的${point}，可下载 PNG`, 'ok');
        } else {
          toast(`已将作业 #${job.job_id} 的${point}写入${slot}`, 'ok');
          refresh();
        }
      } finally {
        busy = false;
      }
    };
    controls.querySelector('button').addEventListener('click', (e) => capture(e.currentTarget, false));
    if (player === 'stage') {
      root.querySelector('#sw-extract-tail')?.addEventListener('click', (e) => capture(e.currentTarget, true));
    }
  });
}
