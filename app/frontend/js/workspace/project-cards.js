/** 项目中心与首页使用相同的目标版签字、阶段异常和作业恢复口径。 */
import { api } from '../api.js';

export const issues = {
  compose: '合成异常', deliver: '目标版退回', video: '视频异常',
  audio: '音频异常', parse: '解析异常', assets: '资产受阻',
};

// 单次接口最多 12 个在产项目。逐批返回，让首批可立即使用，漏项留给原位重试。
export async function readProjectCards(rows, signal, alive, receive) {
  for (let i = 0; i < rows.length && alive(); i += 12) {
    const batch = rows.slice(i, i + 12);
    const byId = new Map();
    try {
      const cards = await api.projectCards(batch.map(p => p.id), { signal });
      for (const card of cards) {
        if (batch.some(p => p.id === card.project_id)) byId.set(card.project_id, card);
      }
    } catch { /* 保留已完成批次。 */ }
    if (!alive()) return;
    receive(batch, byId, i + batch.length === rows.length);
  }
}
