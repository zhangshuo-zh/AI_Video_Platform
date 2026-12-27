import { shelf } from './memory.js';

// 只保存版本标识、剪点与绑定编号。分镜与成片绝不互认，不保留图像和描述。
function source(s) {
  return JSON.stringify([s.seq, s.jobId, s.artifactVersion, s.mediaIndex, s.startMs, s.endMs,
    s.transition, !!s.stale, !!s.still, !!s.image, !!s.missing, s.revision, s.duration,
    s.assets?.map(a => [a.id, a.variants?.map(v => v.id)])]);
}

export function continuityMemory(uid, pid, eid, film, shots, plan) {
  const box = shelf('continuity', [uid, pid, eid, film?.id, film?.job_id, film?.version], { limit:24 });
  const token = film ? film.sha256 : 'board';
  const saved = token ? box.read() : null;
  const old = saved?.token === token ? saved : null;
  const groups = new Map([['cuts',plan.cuts], ['attention',plan.attention],
    ...plan.recurring.map(t => [String(t.asset.id), t.pairs])]);
  const sources = Object.fromEntries(shots.map(s => [s.id, source(s)]));
  const same = s => !s.missing && (film || s.artifactVersion) && old?.sources?.[s.id] === sources[s.id];
  const checked = new Set();
  const previous = new Set(Array.isArray(old?.checked) ? old.checked : []);
  // 窗口打开就会写入新镜头快照，尚未重看的切点必须单独记到下一次打开。
  const unfinished = new Set(Array.isArray(old?.pending) ? old.pending : []);
  const pending = new Set();
  for (const [id, pairs] of groups) {
    for (const p of pairs) {
      const key = id + '/' + p.key;
      if (!previous.has(key) && !unfinished.has(key)) continue;
      if (!unfinished.has(key) && same(p.left) && same(p.right)) checked.add(key);
      else pending.add(key);
    }
  }
  const group = groups.get(old?.group)?.length ? old.group : 'cuts';
  const list = groups.get(group);
  const changed = list.find(p => pending.has(group + '/' + p.key));
  const prior = list.find(p => p.key === old?.key);
  const next = prior && !checked.has(group + '/' + prior.key) ? prior :
    list.find(p => !checked.has(group + '/' + p.key)) || prior;
  return {
    checked, pending, group, key: changed?.key || next?.key,
    restored: !!old && (checked.size > 0 || !!prior),
    save(id, pair) {
      if (!token || !pair) return false;
      return box.write({ token, sources, checked: [...checked], pending: [...pending], group:id, key:pair.key });
    },
  };
}
