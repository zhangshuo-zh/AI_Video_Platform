/** 只用持久 ID 联接，镜头同框只提供线索，不写入作者关系。 */
import { api } from '../api.js';
import { store } from '../store.js';

export const kinds = { 2:'world', 3:'relation', 4:'event' };
export const titles = {world:'世界观', relation:'角色关系', event:'剧情事件'};
export const tabFor = kind => Number(Object.keys(kinds).find(n => kinds[n] === kind));
export const episodeLabel = ep => ep ? '第 ' + ep.seq + ' 集 · ' + ep.title : '全项目';
export const shotLabel = s => '第 ' + s.seq + ' 镜 · ' + s.summary;
const index = rows => new Map(rows.map(r => [r.id, r]));

export async function storyData(pid, signal) {
  const [data, assets] = await Promise.all([
    api.story(pid, {signal}),
    store.can('asset:read') ? api.assets(pid, undefined, 'all', {signal, includeForms:true}) : [],
  ]);
  const {entries, episodes, documents, shots} = data;
  return {...data, pid, assets, asset:index(assets), entry:index(entries), episode:index(episodes),
    document:index(documents), shot:index(shots), rules:entries.filter(r => r.kind === 'world'),
    people:assets.filter(a => a.kind === 'character')};
}

export function issueAssets(item) {
  return [...new Set([...(item.source_type === 'asset' ? [item.source_id] : []), ...(item.evidence?.asset_ids || [])])];
}

export function matchesIssue(row, issue) {
  return (issue.source_type === 'document' && row.document_id === issue.source_id && !!row.document_id)
    || (issue.source_type === 'shot' && row.shot_id === issue.source_id && !!row.shot_id)
    || issueAssets(issue).some(id => row.asset_ids.includes(id));
}

export function concerns(row) {
  return [row.concern, ...(row.warnings || [])].filter(Boolean);
}

export function sources(data, item) {
  const doc = data.document.get(item.document_id);
  const shot = data.shot.get(item.shot_id);
  const rule = data.entry.get(item.rule_id);
  return {
    ...(doc && {document:doc.git_commit}),
    ...(shot && {shot:shot.revision}),
    ...(rule && {rule:rule.revision}),
  };
}

export function storyRows(data, kind, mode) {
  if (mode === 'shots') {
    return data.shots.map(s => ({key:'s' + s.id, kind:'event', title:s.summary, episode_id:s.episode_id,
      shot_id:s.id, asset_ids:s.asset_ids, note:'第 ' + data.episode.get(s.episode_id).seq + ' 集 · 第 ' + s.seq + ' 镜'}));
  }
  if (mode === 'pairs') {
    const groups = new Map();
    for (const shot of data.shots) {
      const ids = shot.asset_ids.filter(id => data.asset.get(id)?.kind === 'character');
      for (let i = 0; i < ids.length; i++) for (const other of ids.slice(i + 1)) {
        const pair = [ids[i], other];
        const key = 'p' + pair.join('-');
        if (!groups.has(key)) groups.set(key, {key, kind, title:'同框线索', asset_ids:pair, shots:[]});
        groups.get(key).shots.push(shot);
      }
    }
    return [...groups.values()].sort((a,b) => b.shots.length - a.shots.length);
  }
  return data.entries.filter(r => r.kind === kind).map(r => ({...r, key:String(r.id)}));
}

export function linkedRows(data, row) {
  return data.entries.filter(r => r.id !== row.id && (
    (row.id && r.rule_id === row.id) || r.id === row.rule_id ||
    (row.shot_id && row.shot_id === r.shot_id) ||
    (row.document_id && row.document_id === r.document_id) ||
    row.asset_ids.some(id => r.asset_ids.includes(id))));
}
