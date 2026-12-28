import { api } from '../api.js';
import { store } from '../store.js';
import { verifySource, mountScriptSource } from './script-source.js';
import { scriptScenes, sceneAt } from './script-format.js';
import { selectRange } from '../ui/text-evidence.js';

// 新镜头仍走现有 API。只在选段建镜保存时复查，手工新建和已有镜头不依赖对照稿。
export async function verifyShotSource(source, signal) {
  if (!source) return;
  const valid = () => !signal?.aborted && store.can('doc:write') &&
    store.currentId === source.project_id && store.currentEpisodeId === source.targetEpisode &&
    (source.episode_id == null || source.episode_id === source.targetEpisode);
  const changed = '对照稿或目标集已变化。请复制需要保留的修改，重新对照后再建镜。';
  if (!valid()) throw new Error(changed);
  const [saved] = await Promise.all([
    api.docContent(source.id, { signal }),
    verifySource(source, signal),
  ]);
  if (!valid() || saved.id !== source.id || saved.title !== source.title ||
      !source.version || saved.version !== source.version) throw new Error(changed);
}

export function mountStoryboardSource(panel, options) {
  const base = mountScriptSource(panel, { ...options, forShots:true });
  panel.classList.add('storyboard-source');
  const area = panel.querySelector('#ref-drawer-body');
  const position = options.state;
  area.insertAdjacentHTML('beforebegin', `<div class="board-source-nav" data-fluid-picks hidden>
    <select class="ctl sm" aria-label="跳到剧本场次" data-source-scene></select>
    <button type="button" class="btn sm" data-source-line>选中本行</button>
  </div>`);
  const menu = panel.querySelector('[data-source-scene]');
  const line = panel.querySelector('[data-source-line]');
  const bar = menu.parentElement;
  let doc, version, scenes = [];
  function sync() {
    if (!base.current() || !doc || bar.hidden) return;
    const start = area.selectionStart;
    const scene = sceneAt(scenes, start);
    // 当前场仍能再选一次。单场剧本也能从光标所在行切换到整场。
    if (scenes.length) {
      const label = scene ? `${scene.index+1}/${scenes.length} · ${scene.title}` : `选场 · ${scenes.length} 场`;
      if (menu.options[0].text !== label) menu.options[0].text = label;
    }
    position.place = { id:doc.id, version, start, end:area.selectionEnd, top:area.scrollTop };
  }
  panel.addEventListener('script-source-change', () => { if (!base.current()) bar.hidden = true; });
  area.addEventListener('selectionchange', sync);
  area.addEventListener('scroll', sync);
  // 转屏或分栏宽度变化后，保留正在校对的选段。焦点离开时不移动页面。
  if (window.ResizeObserver && options.signal) {
    const resize = new ResizeObserver(() => {
      if (base.current() && area === document.activeElement && area.selectionEnd > area.selectionStart) {
        selectRange(area, area.selectionStart, area.selectionEnd);
      }
    });
    resize.observe(area);
    options.signal.addEventListener('abort', () => resize.disconnect(), { once:true });
  }
  menu.onchange = () => {
    const scene = scenes[menu.selectedIndex - 1];
    menu.selectedIndex = 0;
    if (!base.current() || !scene) return;
    selectRange(area, scene.start, scene.end);
    area.onselect?.();
  };
  line.onclick = () => {
    if (!base.current()) return;
    const text = area.value;
    const start = area.selectionStart;
    const from = start > 0 ? text.lastIndexOf('\n', start-1) + 1 : 0;
    const to = text.indexOf('\n', start);
    selectRange(area, from, to < 0 ? text.length : to);
    area.onselect?.();
  };
  function set(source, data, active, signal) {
    base.set(source, data, active, signal);
    doc = source;
    version = data?.version;
    bar.hidden = !doc || !data.content.trim();
    menu.replaceChildren();
    if (bar.hidden) return;
    scenes = doc.kind === 'script' ? scriptScenes(area.value) : [];
    menu.add(new Option(scenes.length ? `跳到场次 · ${scenes.length} 场` : '按行或选段校对', ''));
    menu.disabled = !scenes.length;
    menu.options[0].disabled = true;
    for (const scene of scenes) menu.add(new Option(`${scene.index + 1} · ${scene.title}`, String(scene.index)));
    // 保存一镜后只恢复相同 ID、相同版本的阅读位置，不在页面状态中复制原稿。
    const place = position.place;
    if (place?.id === doc.id && place.version === version) {
      area.setSelectionRange(place.start, place.end);
      area.scrollTop = place.top;
    }
    sync();
  }
  function snapshot() {
    if (!base.eligible() || !doc || !store.can('doc:write') || bar.hidden) return null;
    sync();
    const { id, project_id, episode_id, episode_seq, title, kind } = doc;
    return { id, project_id, episode_id, episode_seq, title, kind, version,
      start:area.selectionStart, end:area.selectionEnd, targetEpisode:options.episodeId };
  }
  return { set, eligible:base.eligible, snapshot };
}
