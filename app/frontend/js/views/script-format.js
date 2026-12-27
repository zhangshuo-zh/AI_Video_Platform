// 仅索引明确的场标题。匹配偏移与 textarea 选区同为 UTF-16，不改动空白或换行。
const styles = [
  /#{1,6}[ \t]+/,
  /第[零〇一二三四五六七八九十百千万两\d]+场(?=[ \t　·:：、.。-]|$)/,
  /【场(?:景|次)?[^】\n]{1,80}】/,
  /场(?:景|次)?[ \t　]*[一二三四五六七八九十百零〇\d]+(?=[ \t　·:：、.。-]|$)/,
  /\d{1,4}[-－—]\d{1,4}[A-Za-z]?(?=[ \t　·:：、.。]|$)/,
  /(?:\d{1,4}[.．、][ \t　]*)?(?:外景|内景|内外景)(?=[ \t　·:：、.。-])/,
  /(?:\d{1,4}[.．、][ \t　]*)?(?:INT\.?\/EXT|INT|EXT)\.[ \t]+/,
];
const heading = new RegExp(String.raw`^[ \t　]*(?:${styles.map(pattern => pattern.source).join('|')})[^\n]{0,120}$`, 'gim');

export function scriptScenes(text) {
  const scenes = [];
  for (const match of text.matchAll(heading)) {
    if (scenes.length) scenes.at(-1).end = match.index;
    scenes.push({ start:match.index, end:text.length, title:match[0].trim(), index:scenes.length });
  }
  // 选中本场时保留和下一场之间的空行，避免 AI 回填后场头粘连。
  for (const scene of scenes) {
    scene.end = scene.start + text.slice(scene.start, scene.end).trimEnd().length;
  }
  return scenes;
}

export function sceneAt(scenes, offset) {
  let lo = 0, hi = scenes.length;
  while (lo < hi) {
    const mid = (lo + hi) >>> 1;
    if (scenes[mid].start <= offset) lo = mid + 1;
    else hi = mid;
  }
  return scenes[lo-1] || null;
}

export function currentScene(text, offset) {
  return sceneAt(scriptScenes(text), offset);
}
