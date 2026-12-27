import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { shelf } from './memory.js';
import { room } from './room.js';

const presets = {
  standard:['默认',[]],
  write:['编剧',['writing','knowledge','assets']],
  shoot:['制作',['production','generate','pipeline','assets']],
  review:['审片',['review','production','composition']],
  edit:['后期',['composition','audio','delivery']],
};
const density = { auto:'跟随页面', compact:'紧凑', comfort:'舒展' };
const width = { auto:'跟随页面', reading:'集中阅读', wide:'宽幅' };
const settings = () => shelf('preferences',[store.user?.id],{days:365});
const recent = () => shelf('recent',[store.user?.id,store.currentId],{days:30});
const safeList = x => Array.isArray(x) ? x.filter(s => typeof s === 'string').slice(0,8) : [];
const option = (set,key,fallback) => typeof key === 'string' && Object.hasOwn(set,key) ? key : fallback;
function read() {
  const p = settings().read();
  return {preset:option(presets,p?.preset,'standard'), density:option(density,p?.density,'auto'),
    width:option(width,p?.width,'auto'), favorites:safeList(p?.favorites)};
}

export function applyPreferences() {
  const p = read();
  const root = document.documentElement;
  root.dataset.roomDensity = p.density;
  root.dataset.roomWidth = p.width;
  root.dataset.roomPreset = p.preset;
}

export function rememberAction(id) {
  const box = recent();
  const list = safeList(box.read());
  if (list[0] !== id) box.write([id,...list.filter(key => key !== id)].slice(0,8));
}

export function moduleOrder(items,key) {
  const p = read();
  const keys = key === '最近' ? safeList(recent().read()) : [...new Set([...p.favorites,...presets[p.preset][1]])];
  const head = keys.map(id => items.find(m => m.id === id)).filter(Boolean);
  const list = ['最近','常用'].includes(key) ? head : [...head,...items.filter(m => !head.includes(m))]
    .filter(m => [m.label,...(m.aliases || [])].some(label => label.toLowerCase().includes(key)));
  return list.map(m => ({
    ...m,label:(p.favorites.includes(m.id) ? '★ ' : '') + m.label,
  }));
}

export function preferences(modules) {
  const ui = room(document.body,'个人工作区',null,'r4-prefs');
  if (!ui) return;
  const {body,close} = ui, p = read(), box = settings();
  body.dataset.fluidPicks = '';
  const field = (label,name,items) => `<label>${label} <select class="ctl sm" name="${name}">${Object.entries(items).map(([k,v]) =>
    `<option value="${k}" ${p[name] === k ? 'selected' : ''}>${Array.isArray(v) ? v[0] : v}</option>`).join('')}</select></label>`;
  body.innerHTML = `<div class="r4-controls">${field('工作模式','preset',presets)}${field('间距','density',density)}${field('桌面宽度','width',width)}</div>
    <p>工作模式调整快速跳转的优先顺序。宽度用于桌面工作台和选片，间距用于制作清单。触控设备保留原有点击区域。</p>
    <fieldset><legend>固定到快速跳转顶部 · 最多八项</legend>
      ${modules.map(m => `<label><input type="checkbox" value="${m.id}" ${p.favorites.includes(m.id) ? 'checked' : ''}> ${esc(m.label)}</label>`).join('')}
    </fieldset><p>⌘ / Ctrl K 搜索镜号、标题、角色、#作业号或返工。输入「最近」查看本项目最近访问的模块。偏好仅保存在本机。</p>
    <div class="r4-controls"><button class="btn" data-reset>恢复默认</button>
      <button class="btn primary" data-save>应用偏好</button><span role="status"></span></div>`;
  const status = body.querySelector('[role=status]');
  body.addEventListener('change', () => { status.textContent = ''; });
  body.querySelector('[data-reset]').onclick = () => {
    status.textContent = '';
    body.querySelectorAll('select').forEach(s => s.selectedIndex = 0);
    body.querySelectorAll('input').forEach(c => c.checked = false);
  };
  body.querySelector('[data-save]').onclick = () => {
    const favorites = [...body.querySelectorAll('input:checked')].map(c => c.value);
    if (favorites.length > 8) { status.textContent = '最多固定八项。'; return; }
    const saved = box.write({...Object.fromEntries([...body.querySelectorAll('select')].map(s => [s.name,s.value])),favorites});
    applyPreferences();
    if (saved) close();
    else status.textContent = '浏览器限制了存储，仅本次页面生效。';
  };
}
