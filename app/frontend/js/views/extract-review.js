/** 原文提取的候选、查重和保存预览。只给出建议，不直接选择或修改目标。 */
const text = value => typeof value === 'string' ? value : '';
const list = values => Array.isArray(values) ? values.filter(text) : [];
const assetKinds = new Set(['character', 'scene', 'prop']);

// 创作中心和资产校对共用候选状态，抽取任务自身的 pending 表示运行中。
const tones = { pending: 'amber', accepted: 'green', merged: 'green', rejected: 'red' };
export const candidateTone = status => Object.hasOwn(tones, status) ? tones[status] : 'gray';

// 与 extract_candidates._candidate_fields / extraction_merge 对齐。合并已有资产时
// 角色不追加戏份，场景不追加时间和天气。早期候选可能只有 summary 和 consistency_prompt。
function description(kind, p, merging) {
  let parts;
  if (kind === 'character') parts = [!merging && p.role, p.appearance, p.personality];
  else if (kind === 'scene' && !merging) parts = [p.time_of_day, p.weather, p.description];
  else parts = [p.description];
  return parts.filter(text).join('；') || text(p.summary);
}

/** 服务器用原候选新建时的默认值。仅人工修改的字段受覆盖参数的长度约束。 */
export function draftOf(item) {
  const p = item.payload || {};
  return {
    name: text(p.name).trim(),
    summary: description(item.kind, p, false),
    consistency_prompt: text(p.suggested_prompt) || text(p.consistency_prompt),
    aliases: list(p.aliases),
    tags: [],
  };
}

export function itemsOf(row) {
  const p = row.payload || {};
  const draft = draftOf(row);
  const shotLabel = Number.isInteger(p.index) && p.index > 0 ? '镜头 ' + p.index : '镜头';
  return {
    name: draft.name || (row.kind === 'shot' ? shotLabel : '(没名字)'),
    summary: draft.summary,
    consistency: draft.consistency_prompt,
    aliases: draft.aliases,
    tags: list(p.tags),
    quote: text(row.evidence?.quote),
    start: row.evidence?.start,
    end: row.evidence?.end,
  };
}

/** 写入仍按原字符串去重。规范化只用于下方查重，不改变原名与别名。 */
export function mergePlan(item, target) {
  const p = item.payload || {};
  const fills = [], keeps = [], aliases = [], warnings = [];
  function fill(label, current, incoming) {
    if (current) keeps.push(label + '（已有，不会覆盖）');
    else if (incoming) fills.push(label);
    else keeps.push(label + '（候选也没给内容）');
    return current || incoming;
  }
  const summary = fill('简介', target.summary, description(item.kind, p, true));
  const consistency = fill('一致性提示词', target.consistency_prompt,
    text(p.suggested_prompt) || text(p.consistency_prompt));
  const seen = new Set([target.name, ...list(target.aliases)]);
  for (const name of [text(p.name), ...list(p.aliases)]) {
    if (name && !seen.has(name)) {
      aliases.push(name);
      seen.add(name);
    }
  }
  if (!fills.length && !aliases.length) warnings.push('没有新增内容，确认后只标记候选为已合并。');
  if (target.project_id === null) warnings.push('这是全局资产，其他项目也能看到本次变更。');
  // 这里只展示新增项。合并保留原标签，不会追加候选的标签。
  return { fills, keeps, aliases, tags: [], summary, consistency, warnings };
}

// 服务端使用 NFKC、去空白和 casefold。先转小写再转大写可归并 ẞ/ß/ss、
// ς/σ 等写法。无点的 ı 必须与 i 区分开。最终防重由写入事务重新核对。
function key(kind, value) {
  const token = value.normalize('NFKC').replace(/[\p{White_Space}\u001c-\u001f]/gu, '')
    .toLowerCase().replace(/[^ı]+/gu, letters => letters.toUpperCase());
  return token && kind + ':' + token;
}

function assetIndex(assets) {
  const index = new Map();
  for (const asset of assets) {
    if (!assetKinds.has(asset.kind)) continue;
    [text(asset.name), ...list(asset.aliases)].forEach((name, i) => {
      const id = key(asset.kind, name);
      if (!id) return;
      if (!index.has(id)) index.set(id, []);
      index.get(id).push({ asset, name: name.trim(), alias: i > 0 });
    });
  }
  return index;
}

function candidateNames(row) {
  const p = row.payload || {};
  return [
    { name: text(p.name), source: 'name' },
    ...list(p.aliases).map(name => ({ name, source: 'alias' })),
    { name: row.kind === 'character' ? text(p.identity_name) : '', source: 'identity' },
  ].map(entry => ({ ...entry, key: key(row.kind, entry.name) })).filter(entry => entry.key);
}

// 同一个资产可能同时命中多条线索，只展示最明确的一条。仅正名直接匹配
// 资产名或其别名为 exact，上层仍需检查命中资产是否唯一且可写。
function matchAssets(names, index) {
  const best = new Map();
  for (const { name, source, key } of names) {
    for (const hit of index.get(key) || []) {
      const exact = source === 'name' && name.trim() === hit.name;
      const priority = source === 'identity' ? 6 : source === 'alias' ? 4 : exact ? 0 : 2;
      const rank = priority + Number(hit.alias);
      if (best.get(hit.asset.id)?.rank <= rank) continue;
      let reason;
      if (source === 'identity') reason = hit.alias ? '建议身份匹配别名' : '建议身份匹配';
      else if (source === 'alias') reason = hit.alias ? '共有别名' : '候选别名匹配';
      else if (exact) reason = hit.alias ? '别名命中' : '同名';
      else reason = hit.alias ? '别名写法相近' : '名称写法相近';
      best.set(hit.asset.id, { asset: hit.asset, reason, exact, rank });
    }
  }
  return [...best.values()].sort((a, b) => a.rank - b.rank || a.asset.id - b.asset.id);
}

/** 对整个批次计算，不受当前搜索条件影响。关联组保留原始顺序，允许别名跨行串联。 */
export function buildReview(rows, assets) {
  const index = assetIndex(assets);
  const result = new Map(), groups = new Map();
  for (const row of rows) {
    const pending = row.status === 'pending' && assetKinds.has(row.kind);
    const names = pending ? candidateNames(row) : [];
    const matches = matchAssets(names, index);
    const name = text(row.payload?.name).trim();
    const evidence = Boolean(text(row.evidence?.quote).trim());
    const valid = pending && evidence && !!name && [...name].length <= 60;
    result.set(row.id, { matches, related: [], duplicate: !!matches.length, valid });
    if (!pending || !evidence || !names.length) continue;
    const keys = names.map(entry => row.run_id + '/' + entry.key);
    const hits = new Set(keys.map(k => groups.get(k)).filter(Boolean));
    const group = hits.values().next().value || { keys: new Set(), members: new Set() };
    group.members.add(row);
    for (const k of keys) {
      group.keys.add(k);
      groups.set(k, group);
    }
    for (const existing of hits) {
      if (existing === group) continue;
      for (const k of existing.keys) {
        group.keys.add(k);
        groups.set(k, group);
      }
      for (const member of existing.members) group.members.add(member);
    }
  }
  for (const { members } of new Set(groups.values())) {
    if (members.size < 2) continue;
    const ordered = rows.filter(row => members.has(row));
    for (const row of ordered) {
      const review = result.get(row.id);
      review.related = ordered.filter(member => member !== row);
      review.duplicate = true;
    }
  }
  return result;
}
