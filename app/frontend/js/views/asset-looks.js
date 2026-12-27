/** 按基础设定或单一形态核对已登记图片。预览选择不改变提交目标。 */
import { gotoEntry } from '../goto.js';
import { lazyModule } from '../lazy-module.js';
import { store } from '../store.js';
import { escapeHtml as esc } from '../util.js';
import { frameUrl } from '../ui/media-url.js';
import { localPosition } from '../workspace/preparation.js';
import { setAssetDetailSection, setAssetGapTarget, setAssetFormTarget, setAssetViewPlan } from './asset-entry.js';
import { canChangeAsset, referenceSet } from './asset-readiness.js';
import { evaluateReferenceImage } from './asset-reference-spec.js';
import { openAssetGallery } from './asset-reference-actions.js';

const characterQa = lazyModule(new URL('./asset-character-qa.js', import.meta.url));

export function openStudioJob(d, jobId) {
  if (!jobId || !store.can('job:read') || store.switchingProject) return;
  const scope = localPosition('library');
  gotoEntry({module:'generate', job_id:jobId, onEnter:() => {
    if (scope === localPosition('library')) {
      scope.origin = {id:jobId, asset:d.targetId, studio:true, tab:d.returnTab};
    }
  }});
}

export function mountLooks(root, d, signal, switchTab) {
  const wall = root.querySelector('[data-look-wall]');
  if (!wall) return;
  const projectId = store.currentId;
  const current = () => !signal.aborted && wall.isConnected && !store.switchingProject && projectId === store.currentId;
  const role = d.kind === 'character';
  function group() {
    return d.variants.find(v => v.id === d.lookForm) || null;
  }
  function show() {
    const a = d.baseReference;
    if (!a) {
      wall.innerHTML = '<div class="card empty"><h2>先建立资产档案</h2><p>保存设定后，可以在这里核对参考图、添加形态和准备多视角。</p><button class="btn primary" data-look-tab="text">填写设定</button></div>';
      return;
    }
    if (d.lookForm && d.variantsUnavailable) {
      wall.innerHTML = `<div class="card empty" role="status"><h2>暂时读不到当前形态</h2>
        <p>已保留你的选择，稍后可重新读取形态与参考图。</p>
        <button class="btn primary" data-look-retry>重新读取</button></div>`;
      wall.querySelector('[data-look-retry]').onclick = e => {
        if (!current()) return;
        e.currentTarget.disabled = true;
        window.dispatchEvent(new CustomEvent('app:refresh'));
      };
      return;
    }
    const v = group();
    if (d.lookForm && !v) {
      wall.innerHTML = `<div class="card empty" role="status"><h2>这个形态已不可用</h2>
        <p>请重新选择要查看的参考图组。</p>
        <button class="btn primary" data-look-base>查看基础设定</button></div>`;
      wall.querySelector('[data-look-base]').onclick = () => {
        if (!current()) return;
        d.lookForm = 0;
        d.lookPath = null;
        show();
        wall.querySelector('[data-look-group]')?.focus();
      };
      return;
    }
    const form = referenceSet(a,v);
    const owner = v || a;
    const primary = role ? '封面定妆' : form.slots[0].key;
    const images = form.images.filter(i => frameUrl(i.path));
    const main = images.find(i => i.path === d.lookPath)
      || images.find(i => i.key === primary) || images[0];
    const entries = [...form.slots, ...form.extras];
    const core = form.slots.filter(s => !s.optional);
    const assigned = item => Boolean(owner.image_purposes?.[item.path]?.trim());
    const filled = core.filter(s => frameUrl(s.path) && assigned(s)).length;
    const edit = canChangeAsset(a);
    const generate = edit && projectId && store.can('job:submit');
    const first = entries.find(s => s.key === primary);
    const hasBase = a.ref_images.some(p => frameUrl(p));
    const views = v ? !!images.length : !!frameUrl(first.path);
    const plan = generate && hasBase && (views || (v && !v.ref_images.length));
    const label = v ? v.name : '基础设定';
    const title = role ? '角色定妆' : d.kind === 'scene' ? '场景视角' : '道具形态';
    const prompt = d.consistency.trim();
    const slots = entries.map((item,i) => {
      const url = frameUrl(item.path,true);
      let status = item.optional ? '可选' : edit ? '去补图' : '待补';
      if (item.path) status = !url ? '路径无效' : assigned(item) ? '已登记' : '用途待核对';
      return `<button type="button" data-look-slot="${i}" aria-pressed="${!!url && item.path === main?.path}"
        ${!url && (!edit || item.path) ? 'disabled' : ''} title="${esc([item.hint || item.label,item.spec].filter(Boolean).join(' · '))}">
        ${url ? `<img src="${esc(url)}" loading="lazy" alt="">` : '<span class="look-empty" aria-hidden="true">＋</span>'}
        <span>${esc(item.label)}<small>${status}</small></span></button>`;
    }).join('');
    wall.innerHTML = `<div class="look-top">
      <h2>${title}</h2>
      <select class="ctl sm" aria-label="查看哪个参考组" data-look-group>
        <option value="0">基础设定 · ${a.ref_images.length} 图</option>
        ${d.variants.map(x => `<option value="${x.id}" ${v?.id === x.id ? 'selected' : ''}>${esc(x.name)} · ${x.ref_images.length} 图</option>`).join('')}
      </select>
      <button class="btn sm" data-look-library>返回资产库</button>
      <button class="btn sm" data-look-detail>管理参考图</button>
      </div>
      <div class="look-grid">
      <div class="look-stage">
        ${main && frameUrl(main.path) ? `<button type="button" data-look-main aria-label="打开${esc(main.label)}原图">
          <img src="${esc(frameUrl(main.path))}" alt="${esc(a.name+' · '+main.label)}"></button>` :
          '<div class="look-blank">此组还没有参考图</div>'}
        <div class="look-caption"><b>${esc(label)}</b><span>${esc(main?.label || '未登记')}</span><span data-look-dims></span></div>
      </div>
      <div class="look-side">
        <div class="look-head"><h3>视角清单</h3><span>必备图 ${filled} / ${core.length}</span></div>
        <div class="look-slots">${slots}</div>
        <div class="look-actions">
        ${plan ? `<button type="button" data-look-plan class="btn primary">${v ? views ? '补全此形态视角' : '配置形态生图' : '配置多视角生成'}</button>` : ''}
        ${edit && (v ? !hasBase : !views) ? `<button class="btn primary" data-look-upload>${v ? '先补基础图' : '补'+esc(first.label)}</button>` : ''}
        ${generate && !d.variantsUnavailable ? `<button class="btn" data-look-use>${v ? '为此形态生图' : '基础设定生图'}</button>` : ''}</div>
        <p class="look-hint">${v ? '形态图片单独归档。' : ''}${generate ? '查看图片不会切换生图条件，提交前请核对参考图和费用。' : '请选择视角查看原图。'}</p>
        <div class="look-check">
          <div class="look-head"><h3>一致性检查</h3>${role && a.project_id === projectId && hasBase && store.can('asset:read') ?
            '<button class="btn xs" data-look-qa>检查角色基础图</button>' : ''}</div>
          <p data-look-quality role="status">${main ? '正在核对图片尺寸…' : '暂无可核对的图片'}</p>
          <button class="look-note" data-look-tab="text">${prompt ? '一致性提示词 · '+esc(prompt) : '缺少一致性提示词，去填写'}</button>
          ${v ? `<button class="look-note" data-look-edit ${edit ? '' : 'disabled'}>${v.prompt ? '形态差异 · '+esc(v.prompt) : edit ? '未写形态差异，去编辑' : '未写形态差异'}</button>` : ''}
          <small>图数按登记用途统计。请对照原图核对${role ? '五官、发饰与服装' : '造型、色彩与材质'}。</small>
        </div>
      </div></div>`;
    const image = wall.querySelector('[data-look-main] img');
    if (image) {
      const describe = () => {
        if (!current() || !image.isConnected) return;
        const quality = wall.querySelector('[data-look-quality]');
        if (!image.naturalWidth) {
          quality.textContent = '原图暂时读不到，请到「管理参考图」核对文件。';
          return;
        }
        const slot = entries.find(i => i.path === main.path);
        const spec = assigned(slot) && slot.spec ? slot : null;
        const result = evaluateReferenceImage(image.naturalWidth,image.naturalHeight,spec);
        wall.querySelector('[data-look-dims]').textContent = image.naturalWidth + ' × ' + image.naturalHeight;
        quality.textContent = result.reasons.length ? result.reasons.join(' · ')
          : spec ? '所选图符合推荐尺寸 · ' + spec.spec : '短边符合最低要求，未校验用途比例';
        quality.dataset.level = result.level;
      };
      image.onload = image.onerror = describe;
      if (image.complete) describe();
    }
    wall.querySelector('[data-look-group]').onchange = e => {
      d.lookForm = Number(e.target.value);
      d.lookPath = null;
      show();
      wall.querySelector('[data-look-group]').focus({preventScroll:true});
    };
    wall.querySelectorAll('[data-look-slot]').forEach(btn => {
      const i = Number(btn.dataset.lookSlot);
      const slot = entries[i];
      btn.onclick = () => {
        if (!current() || !btn.isConnected) return;
        if (!slot.path) return detail(() => setAssetGapTarget(a.id,slot.key,v?.id));
        d.lookPath = slot.path;
        show();
        wall.querySelector(`[data-look-slot="${i}"]`).focus({preventScroll:true});
      };
    });
    const detail = onEnter => gotoEntry({module:'assets',asset_id:a.id,onEnter});
    const bind = (sel,fn) => {
      const btn = wall.querySelector(sel);
      if (btn) btn.onclick = () => { if (current() && btn.isConnected) fn(btn); };
    };
    bind('[data-look-main]', () => openAssetGallery(a,d.variants,form.id,'/files/'+main.path,signal));
    bind('[data-look-library]', () => gotoEntry({module:'assets',sub:0,onEnter:() => {localPosition('library').restore=a.id;}}));
    bind('[data-look-upload]', () => detail(() => setAssetGapTarget(a.id,primary,null)));
    bind('[data-look-detail]', () => detail(() => v ? setAssetFormTarget(a.id,v.id) : setAssetDetailSection('refs')));
    bind('[data-look-plan]', () => detail(() => setAssetViewPlan(a,v,projectId)));
    bind('[data-look-qa]', async btn => {
      if (btn.hasAttribute('aria-busy')) return;
      btn.setAttribute('aria-busy','true');
      const active = () => current() && btn.isConnected && !btn.closest('[hidden],[inert]');
      try {
        const qa = await characterQa.load();
        if (active() && !document.querySelector('#qa-summary')) {
          await qa.openCharacterQaDialog({projectId, signal, asset:a});
        }
      } catch {
        if (active()) window.dispatchEvent(new CustomEvent('app:toast', {
          detail:{kind:'err',text:'质检面板加载失败，请检查连接后重试。'},
        }));
      } finally {
        btn.removeAttribute('aria-busy');
      }
    });
    bind('[data-look-edit]', () => {
      switchTab('variants');
      if (!root.querySelector(`[data-save-variant="${v.id}"]`)) {
        root.querySelector(`[data-edit-variant="${v.id}"]`)?.click();
      }
      root.querySelector(`#as-vp-${v.id}`)?.focus();
    });
    bind('[data-look-use]', () => {
      switchTab('image');
      const target = root.querySelector('#as-img-variant');
      if (target && !target.disabled && (d.imageVariantId !== form.id || Number(target.value) !== form.id)
          && target.querySelector(`option[value="${form.id}"]`)) {
        target.value = String(form.id);
        target.dispatchEvent(new Event('change',{bubbles:true}));
      }
    });
  }
  wall.addEventListener('click', e => {
    const tab = e.target.closest('[data-look-tab]');
    if (tab) switchTab(tab.dataset.lookTab);
  });
  wall.show = show;
  if (!wall.parentElement.hidden) show();
}
