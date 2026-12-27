/** 个人工作区的小记录。浏览器拒绝读写时继续编辑，不把暂存当成服务端保存。 */
const fallback = new Map();
const prefix = 'fv:room4:';
const day = 86400000;
const lastPrune = new Map();

export function shelf(kind, ids, { tab = false, days = 7, limit = 100 } = {}) {
  const area = tab ? 'sessionStorage' : 'localStorage';
  const family = prefix + kind + ':';
  const key = family + JSON.stringify(ids);
  const valid = Number.isSafeInteger(ids[0]) && ids[0] > 0;
  const cached = () => fallback.get(key);
  const keep = record => {
    fallback.delete(key);
    fallback.set(key, record);
    if (fallback.size > 240) fallback.delete(fallback.keys().next().value);
  };
  function prune(storage, now) {
    const recent = [];
    for (let i = 0; i < storage.length; i++) {
      const name = storage.key(i);
      if (name?.startsWith(family)) recent.push(name);
    }
    if (recent.length < limit && now - (lastPrune.get(family) || 0) < 3600000) return;
    lastPrune.set(family, now);
    const records = [];
    for (const name of recent) {
      let expires;
      try { expires = JSON.parse(storage.getItem(name))?.expires; } catch { /* 无效记录 */ }
      if (Number.isFinite(expires) && expires > now) records.push({ name, expires });
      else storage.removeItem(name);
    }
    records.sort((a,b) => b.expires - a.expires);
    for (const item of records.slice(limit - 1)) storage.removeItem(item.name);
  }
  return {
    read() {
      if (!valid) return null;
      let row = cached();
      try {
        if (!fallback.has(key)) row = JSON.parse(window[area].getItem(key));
      } catch { return null; }
      return Number.isFinite(row?.expires) && row.expires > Date.now() ? row.value : null;
    },
    write(value) {
      if (!valid) return false;
      const now = Date.now();
      const row = value == null ? null : { expires: now + days * day, value };
      try {
        const storage = window[area];
        if (!row) storage.removeItem(key);
        else {
          if (!storage.getItem(key)) prune(storage, now);
          storage.setItem(key, JSON.stringify(row));
        }
        fallback.delete(key);
        return true;
      } catch {
        keep(row);
        try { window[area].removeItem(key); } catch { /* 当前页面仍保留最新输入 */ }
        return false;
      }
    },
  };
}

export function shotDraft(uid, d, job = null) {
  const source = d.preview?.formal_video || d.preview?.formal_keyframe;
  const identity = job
    ? ['review', job.job_id, job.artifact_version, job.media_index, job.anchor]
    : ['trim', d.setting.revision, source?.job_id, source?.artifact_version, source?.media_index];
  const box = shelf('shot', [uid, d.project_id, d.episode_id, d.shot_id, ...identity], { tab:true });
  const number = v => typeof v === 'string' && v.length <= 32 && Number.isFinite(Number(v));
  return {
    read() {
      const v = box.read();
      if (job) return typeof v === 'string' && v.length <= 500 ? v : null;
      return Array.isArray(v) && v.length === 3 && number(v[0]) && number(v[1])
        && ['cut','crossfade','fade_black'].includes(v[2]) ? v : null;
    },
    write: value => box.write(value || null),
  };
}

export function hasTemporaryDrafts(uid) {
  if (!uid) return false;
  const isDraft = key => {
    if (!key?.startsWith(prefix + 'draft-') && !key?.startsWith(prefix + 'shot:')) return false;
    try { return JSON.parse(key.slice(key.indexOf(':',prefix.length)+1))?.[0] === uid; }
    catch { return false; }
  };
  for (const [key, record] of fallback) if (record && isDraft(key)) return true;
  try {
    for (let i=0; i<sessionStorage.length; i++) if (isDraft(sessionStorage.key(i))) return true;
  } catch { /* 存储不可用时仍检查上面的内存草稿 */ }
  return false;
}

// 仅显式退出账号时清除该账号本标签页的私人输入。页面挂起或过期保留恢复机会。
export function clearTemporary(uid) {
  const belongs = key => {
    if (!key?.startsWith(prefix)) return false;
    const ids = key.slice(key.indexOf(':',prefix.length) + 1);
    try { return JSON.parse(ids)?.[0] === uid; } catch { return false; }
  };
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const key = sessionStorage.key(i);
      if (belongs(key)) sessionStorage.removeItem(key);
    }
  } catch { /* 浏览器禁用存储 */ }
  for (const key of fallback.keys()) if (belongs(key)) fallback.delete(key);
}

export const lastSeat = (uid, pid, eid) => shelf('seat', [uid, pid, eid]);
export const episodeClock = (uid, pid, eid) => shelf('time', [uid, pid, eid], { days:90 });
