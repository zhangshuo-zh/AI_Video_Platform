/** 设计只存文字和格号，本地预览通过后才上传整张原图。 */
import { api, get, send, request } from './api.js';

const guidePath = id => `/api/episodes/${id}/keyframe-guide`;

export const readGuide = (id, signal) => get(guidePath(id), { signal });
export const saveGuide = (id, plan, signal) => send('PUT', guidePath(id), plan, { signal });

export function writeBoard(id, plan, image, file, signal) {
  const body = new FormData();
  body.append('plan', JSON.stringify({ ...plan, width: image.naturalWidth, height: image.naturalHeight }));
  body.append('file', file, file.name || 'board');
  return request(`/api/episodes/${id}/keyframe-board`, { method: 'POST', body, signal }, { timeoutMs: 90000 });
}

export async function boardJobs(projectId, episodeId, signal) {
  const { items } = await api.jobs({ project_id: projectId, episode_id: episodeId, limit: 30,
    status: 'succeeded', capability: 'image' }, { signal });
  return items.filter(job => job.project_id === projectId && job.episode_id === episodeId
    && job.capability === 'image' && job.status === 'succeeded' && job.has_artifacts);
}

export async function boardFromJob(id, signal) {
  const result = await api.jobArtifacts(id, { signal });
  const items = Array.isArray(result) ? result : result?.items;
  const index = items?.findIndex(a => a.exists && /\.(png|jpe?g|webp)$/i.test(a.path));
  if (!(index >= 0)) throw new Error('该作业没有可用的图板，请选择其他作业或本地文件。');
  if (items[index].size > 20 * 1024 ** 2) throw new Error('首张图片超过 20 MB。');
  return request(api.jobArtifactUrl(id, index), { signal }, { blob: true });
}
