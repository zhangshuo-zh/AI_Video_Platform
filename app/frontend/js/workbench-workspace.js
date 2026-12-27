import { clipSeconds } from './cut-player.js';
import { openImageGallery } from './ui/image-gallery.js';
/** 单镜的浏览界面只读已保存的快照。编辑和对比都复用原来的入口。 */
import { store } from './store.js';
import { escapeHtml as esc } from './util.js';
import { frameUrl } from './ui/media-url.js';

function thumb(value, label) {
  const url = frameUrl(value, true);
  return `<span class="swi-art"><span>${value ? '查看路径' : '未设置'}</span>${url
    ? `<img src="${esc(url)}" alt="${label}" loading="lazy" decoding="async">` : ''}</span>`;
}

export function picker(shots, error) {
  const link = '<button class="btn sm" id="sw-back">去分镜脚本</button>';
  if (error || !shots.length) return `<div class="card empty">
    ${error ? `<div role="alert"><h2>镜头列表读取失败</h2><p>${esc(error)}</p></div>
      <button class="btn primary" id="sw-retry">重新读取</button>` : '<h2>本集还没有镜头</h2><p>从剧本提取或在分镜脚本中添加第一镜。</p>'}
    ${link}</div>`;
  return `<div class="swi-picker">
    <div class="swi-row"><h2>本集分镜</h2><span role="status">共 ${shots.length} 镜</span>${link}</div>
    <div class="swi-row"><input id="sw-search" type="search" class="ctl" aria-label="查找镜头" placeholder="镜号、画面或提示词">
      <label><input type="checkbox" id="sw-no-first"> 缺首帧</label><button class="btn sm" id="sw-clear">重置</button></div>
    <div class="swi-grid">${shots.map(s => `<button type="button" data-open-shot="${s.id}">
      <span class="swi-cover">${thumb(s.first_frame_image || s.last_frame_image, s.first_frame_image ? '首帧' : '尾帧')}
        <b>${String(s.seq).padStart(2,'0')}</b><small>${s.first_frame_image ? '首帧' : s.last_frame_image ? '尾帧' : '待配帧'}</small></span>
      <strong>${esc(s.summary || '暂无描述')}</strong>
      <span>${[s.shot_size, s.camera_move, s.aspect, s.duration && clipSeconds(s.duration * 1000)].filter(Boolean).map(esc).join(' · ')}</span></button>`).join('')}
    </div><p class="empty" hidden>没有符合条件的镜头。试试重置筛选。</p></div>`;
}

function watchImages(page) {
  const failed = img => {
    if (!img.matches?.('.swi-art img')) return;
    img.previousElementSibling.textContent = '缩略图不可用';
    img.remove();
  };
  page.addEventListener('error', e => failed(e.target), true);
  page.querySelectorAll('.swi-art img').forEach(img => {
    if (img.complete && !img.naturalWidth) failed(img);
  });
}

export function bindPicker(page, shots, openShot) {
  const picker = page.querySelector('.swi-picker');
  if (!picker) return;
  watchImages(page);
  const field = picker.querySelector('#sw-search');
  const missing = picker.querySelector('#sw-no-first');
  const cards = [...picker.querySelectorAll('[data-open-shot]')];
  const terms = shots.map(s => [s.summary,s.prompt,s.shot_size,s.camera_move].join(' ').toLowerCase());
  function filter() {
    const query = field.value.trim().toLowerCase();
    const seq = /^(?:第\s*|#)?(\d+)\s*镜?$/u.exec(query);
    let shown = 0;
    cards.forEach((card,i) => {
      const match = seq ? Number(seq[1]) === shots[i].seq : terms[i].includes(query);
      card.hidden = !match || (missing.checked && !!shots[i].first_frame_image);
      if (!card.hidden) shown++;
    });
    picker.querySelector('[role=status]').textContent = `显示 ${shown} / ${cards.length} 镜`;
    picker.querySelector('.empty').hidden = shown > 0;
  }
  field.addEventListener('input', filter);
  missing.addEventListener('change', filter);
  picker.querySelector('#sw-clear').onclick = () => {
    field.value = '';
    missing.checked = false;
    filter();
    field.focus();
  };
  cards.forEach(card => card.onclick = () => openShot(Number(card.dataset.openShot)));
}

export function inspector(d, context, tools, videos, stills) {
  const s = d.setting;
  const edit = store.can('doc:write');
  const slot = (key, label, path) => `<button type="button" ${edit ? `data-add-frame="${key}"` : 'data-sw-focus="settings"'}
    class="swi-frame" aria-label="${edit ? path ? '更换' : '添加' : '查看'}${label}">
    ${thumb(path,label)}<b>${label}</b><small>${edit ? path ? '更换' : '添加' : '查看'}</small></button>`;
  const jobs = d.videos.jobs.length + d.keyframes.jobs.length;
  const assets = store.can('asset:read') ? context.assets : [];
  return `<section class="swi-box" aria-label="本镜配置">
    <div class="swi-row"><h2>本镜配置</h2>
      <span>${esc(context.style || '未指定画风')}</span>
      ${frameUrl(s.first_frame_image) || frameUrl(s.last_frame_image)
        ? '<button class="btn xs" data-view-frames>查看原帧</button>' : ''}
      <button class="btn xs" data-sw-focus="settings">设定详情</button>
    </div>
    <div class="swi-frames">${slot('first','首帧',s.first_frame_image)}${slot('last','尾帧',s.last_frame_image)}</div>
    ${store.can('asset:read') ? `<div class="swi-row"><strong>参考资产</strong>
      ${assets.slice(0,3).map(a => `<button class="btn xs" ${store.can('asset:read') ? `data-asset="${a.id}"` : 'data-sw-focus="assets"'} title="${esc(a.name)}">${esc(a.name)}</button>`).join('')}
      ${!assets.length ? '<span>未关联</span>' : ''}
      <button class="btn xs" data-sw-focus="assets">图册${assets.length>3 ? ' · '+assets.length : ''}</button>
      ${edit && store.can('asset:read') ? '<button class="btn xs" data-open-refs>配置引用</button>' : ''}
    </div>` : ''}
    ${store.can('asset:read') && context.missing.length ? `<p class="hint">${context.missing.length} 项引用失效，请核对</p>` : ''}
    <div class="swi-row"><strong>生成提示词</strong>
      <button class="btn xs ghost" ${edit ? 'data-sw-prompt' : 'data-sw-focus="settings"'}>${edit ? '编辑提示词' : '查看全文'}</button></div>
    <p class="swi-prompt">${esc(s.prompt || '未填写，可从镜头摘要开始。')}</p>
    <div class="swi-links">
      ${tools && d.video_plan ? '<button class="btn sm" data-sw-focus="params">生成参数</button>' : ''}
      ${tools && store.can('job:submit') && store.can('job:read') ? '<button class="btn sm" data-sw-focus="workflow">组合工作流</button>' : ''}
      <button class="btn sm" data-sw-focus="history">历史记录 · ${jobs}</button>
      ${videos>1 ? '<button class="btn sm" data-open-cut>视频对比</button>' : ''}
      ${stills>1 ? '<button class="btn sm" data-open-stills>关键帧对比</button>' : ''}
    </div>
    ${d.videos.source_stale ? '<span class="hint">生成后分镜或资产有修改，请复核画面。</span>' : ''}
  </section>`;
}

export function bindInspector(page, d, signal) {
  watchImages(page);
  const q = s => page.querySelector(s);
  q('[data-view-frames]')?.addEventListener('click', () => {
    const name = `第 ${d.setting.seq} 镜`;
    openImageGallery(name, [
      { name, label:'首帧', path:d.setting.first_frame_image },
      { name, label:'尾帧', path:d.setting.last_frame_image },
    ], null, signal);
  });
  const target = {
    history:q('#sw-history'), settings:q('.wb-frame-bridge')?.closest('.card'),
    assets:q('#sw-asset-record'), params:q('#sw-video-plan'), workflow:q('#sw-workflows'),
  };
  for (const b of page.querySelectorAll('[data-sw-focus]')) {
    b.onclick = () => {
      const el = target[b.dataset.swFocus];
      if (!el) return;
      const details = el.closest('details');
      if (details) details.open = true;
      el.tabIndex = -1;
      el.focus({ preventScroll:true });
      el.scrollIntoView({ block:'start' });
    };
  }
  q('[data-sw-prompt]')?.addEventListener('click', () => {
    q('#sw-edit')?.click();
    requestAnimationFrame(() => q('#sw-prompt')?.focus());
  });
  for (const b of page.querySelectorAll('[data-sw-top]')) b.onclick = () => {
    q('.sd-mode [aria-pressed=true]')?.focus({ preventScroll:true });
    page.scrollIntoView({ block:'start' });
  };
}
