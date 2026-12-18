// 与服务端 AssetIndex 共享样例。这里只做本地高亮，未消歧的并列候选全部显示。
export function createMatcher(assets) {
  const words = new Map(), buckets = new Map();
  let overlap = 0;
  assets.forEach((asset, i) => {
    const names = [asset.name, ...(Array.isArray(asset.aliases) ? asset.aliases : [])]
      .map(v => String(v || '').trim().toLowerCase());
    for (const word of new Set(names)) {
      if ([...word].length < 2) continue;
      if (!words.has(word)) {
        words.set(word, new Map());
        const prefix = word.slice(0, 2);
        if (!buckets.has(prefix)) buckets.set(prefix, []);
        buckets.get(prefix).push(word);
        overlap = Math.max(overlap, word.length - 1);
      }
      const kinds = words.get(word);
      const rank = (word === names[0] ? 0 : 2) + (asset.project_id === null ? 1 : 0);
      if (!kinds.has(asset.kind) || rank < kinds.get(asset.kind).rank)
        kinds.set(asset.kind, { rank, indexes: [] });
      const entry = kinds.get(asset.kind);
      if (rank === entry.rank) entry.indexes.push(i);
    }
  });
  for (const list of buckets.values()) list.sort((a, b) => b.length - a.length);
  let cache = new Map();
  return value => {
    const text = value.toLowerCase();
    const hits = new Set(), next = new Map();
    let carry = 0;
    const step = Math.max(4096, overlap);
    for (let start = 0; start < text.length;) {
      let end = Math.min(text.length, start + step);
      const newline = start + text.slice(start, end).lastIndexOf('\n');
      if (end < text.length && newline >= start + step / 2) end = newline + 1;
      const block = text.slice(start, end + overlap);
      const size = end - start;
      const key = `${carry}:${size}:${block}`;
      let local = cache.get(key) || next.get(key);
      if (!local) {
        const indexes = new Set();
        let pos = carry;
        while (pos < size) {
          const word = buckets.get(block.slice(pos, pos + 2))?.find(w => block.startsWith(w, pos));
          if (!word) { pos++; continue; }
          for (const v of words.get(word).values()) for (const i of v.indexes) indexes.add(i);
          pos += word.length;
        }
        local = { indexes, carry: pos - size };
      }
      carry = local.carry;
      next.set(key, local);
      for (const i of local.indexes) hits.add(i);
      start = end;
    }
    cache = next;
    return [...hits].sort((a, b) => a - b);
  };
}

export function editorMatcher(assets, deliver) {
  let worker;
  let local;
  let unavailable = false;
  let version = 0;
  let latest = null;
  let pending = false;
  const sendLatest = () => {
    if (latest === null) return;
    pending = true;
    worker.postMessage({ version, text: latest });
  };
  const fallback = () => {
    worker?.terminate();
    worker = null;
    unavailable = true;
    if (latest === null) return;
    local ||= createMatcher(assets);
    deliver(local(latest));
  };
  return {
    invalidate() { version++; latest = null; },
    scan(text) {
      latest = text;
      version++;
      if (!worker && !unavailable && (assets.length >= 200 || text.length >= 20000)) {
        try {
          worker = new Worker(new URL('./writing-match-worker.js', import.meta.url), { type: 'module' });
          worker.onerror = (e) => { e.preventDefault(); fallback(); };
          worker.onmessage = ({ data }) => {
            pending = false;
            if (data.version === version) deliver(data.hits);
            else sendLatest(); // 计算期间的连续输入只派发最后一稿
          };
          worker.postMessage({ assets: assets.map(({ name, aliases, kind, project_id }) => ({ name, aliases, kind, project_id })) });
        } catch { fallback(); return; }
      }
      if (worker) {
        if (!pending) sendLatest();
      } else {
        local ||= createMatcher(assets);
        deliver(local(text));
      }
    },
    close() { version++; latest = null; worker?.terminate(); },
  };
}
