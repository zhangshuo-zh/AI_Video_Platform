/** 同一账号在同一标签页重试未知结果。只保留请求摘要和随机键，不存原始工作流或计费字段。 */
import { store } from '../store.js';
import { submissionIdentity } from '../submission.js';
import { tabDraft } from './drafts.js';

const operations = new Map();

export async function attemptFor(body, kind = 'job') {
  const uid = store.user?.id;
  if (!operations.has(kind)) operations.set(kind, submissionIdentity());
  const identity = operations.get(kind);
  const key = identity.key([uid, body]);
  const local = { key, clear: () => identity.clear() };
  if (!crypto.subtle || !uid) return local;
  const bytes = new TextEncoder().encode(JSON.stringify(body));
  const digest = await crypto.subtle.digest('SHA-256', bytes);
  if (uid !== store.user?.id) throw new Error('账号已切换，请重新核对。');
  const signature = Array.from(new Uint8Array(digest), b => b.toString(16).padStart(2, '0')).join('');
  const box = tabDraft(kind + '-attempt', body.project_id, signature);
  const previous = box.read();
  const attempt = typeof previous === 'string' && /^[0-9a-f]{32}$/.test(previous) ? previous : key;
  box.write(attempt);
  return {
    key: attempt,
    clear() {
      identity.clear();
      if (box.read() === attempt) box.write(null);
    },
  };
}
