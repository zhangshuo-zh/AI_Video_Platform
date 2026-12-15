// 每个编辑器实例只索引一次。按 UTF-16 码元分桶，与原来的 includes 保持一致。
export function createMatcher(assets) {
  const buckets = new Map();
  let overlap = 0;
  assets.forEach((asset, i) => {
    const words = [asset.name, ...(Array.isArray(asset.aliases) ? asset.aliases : [])]
      .map((v) => String(v || '').trim()).filter((v) => v.length >= 2).map((v) => v.toLowerCase());
    for (const word of new Set(words)) {
      const prefix = word.slice(0, 2);
      if (!buckets.has(prefix)) buckets.set(prefix, []);
      buckets.get(prefix).push({ word, i });
      overlap = Math.max(overlap, word.length - 1);
    }
  });
  let cache = new Map();
  return (value) => {
    const text = value.toLowerCase();
    const hits = new Set();
    const next = new Map();
    // 按段落边界复用，跨段名称由尾部重叠区覆盖。一次只保留上一稿。
    const step = Math.max(4096, overlap);
    for (let start = 0; start < text.length;) {
      let end = Math.min(text.length, start + step);
      const newline = start + text.slice(start, end).lastIndexOf('\n');
      if (end < text.length && newline >= start + step / 2) end = newline + 1;
      const block = text.slice(start, end + overlap);
      let local = cache.get(block) || next.get(block);
      if (!local) {
        local = new Set();
        for (let pos = 0; pos + 1 < block.length; pos++) {
          const group = buckets.get(block.slice(pos, pos + 2));
          if (!group) continue;
          for (const { word, i } of group) {
            if (!local.has(i) && block.startsWith(word, pos)) local.add(i);
          }
        }
      }
      next.set(block, local);
      for (const i of local) hits.add(i);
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
          worker.postMessage({ assets: assets.map(({ name, aliases }) => ({ name, aliases })) });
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
