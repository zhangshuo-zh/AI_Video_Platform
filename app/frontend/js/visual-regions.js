/** 单组局部编辑器和历史取景。历史框总是使用保存的坐标，编辑不会改变证据。 */
import { bindRegion, centerBox, drawRegion } from './frame-region.js';
import { fusionInfo, viewName } from './visual-fusion.js';
import { escapeHtml as esc } from './util.js';

const sides = ['left', 'right'];

// 回执允许 JSON 对象键重新排序。两侧帧号、边界顺序与对象必须完全一致。
export function sameRegion(received, sent) {
  return received?.asset_id === sent.asset_id && sides.every(side => {
    const a = received[side], b = sent[side];
    return a?.frame === b.frame && Array.isArray(a.box) && a.box.length === b.box.length
      && b.box.every((n, i) => n === a.box[i]);
  });
}

function pane(side, first) {
  return `<div class="vi-pane">
    <div class="dq-tools"><select class="ctl" data-vi-frame="${side}" aria-label="${first ? '左' : '右'}侧成片帧">
      ${(first ? [1,2] : [3,4]).map(n => `<option value="${n}">图 ${n}</option>`).join('')}</select>
      <button class="btn sm" type="button" data-vi-center>居中</button>
      <button class="btn sm" type="button" data-vi-full>全图</button>
    </div>
    <button type="button" class="vi-stage" aria-label="${first ? '左' : '右'}侧选框，方向键移动，Shift 加方向键调整右下边界">
      <img alt="" draggable="false"><span></span></button>
    <canvas aria-label="局部预览"></canvas>
  </div>`;
}

export function regionEditor(host, onChange) {
  let current, readyImages = [], busy = false;
  const tools = host.querySelector('.vi-editor');
  const editor = host.querySelector('[data-vi-mode]');
  const fields = {};
  function sync(running) {
    busy = running;
    const active = !!editor.value;
    tools.hidden = !active;
    for (const field of Object.values(fields)) field.stage.disabled = running || !field.roi.ready();
  }
  function setup(group) {
    current = group;
    readyImages = [];
    const subjects = group.subjects || [];
    host.hidden = !subjects.length;
    editor.innerHTML = '<option value="">四帧检查</option>' + subjects.map(t =>
      `<option value="${t.id}">局部 · ${t.kind === 'prop' ? '道具' : '角色与服装'} · ${esc(t.name)}（#${t.id}）</option>`
    ).join('');
    editor.value = '';
    tools.innerHTML = `<div class="hint">分别拖框，点击可移到该处。方向键移动，按住 Shift 调整大小。不判断动作。</div>
      <div data-vi-guide class="hint"></div>
      <div class="vi-grid">${pane('left',true)}${pane('right',false)}</div>
      <div class="dq-tools"><button type="button" class="btn sm" data-vi-copy>左框复制到右侧</button>
        <span class="hint">预览仅供选框，检查时直接从原片取图。</span></div>`;
    sides.forEach((side, i) => {
      const area = tools.querySelectorAll('.vi-pane')[i];
      const stage = area.querySelector('.vi-stage');
      const select = area.querySelector('select');
      const roi = bindRegion(stage, area.querySelector('canvas'), () => {
        if (current === group && area.isConnected && editor.value) onChange();
      });
      fields[side] = { stage, select, roi };
      select.value = i ? '3' : '2';
      select.onchange = () => { roi.source(readyImages[+select.value]); onChange(); };
      area.querySelector('[data-vi-center]').onclick = () => roi.set(centerBox());
      area.querySelector('[data-vi-full]').onclick = () => roi.set([0,0,1000,1000]);
    });
    tools.querySelector('[data-vi-copy]').onclick = () => fields.right.roi.set(fields.left.roi.get());
    sync(busy);
  }
  function open(saved) {
    if (busy) return;
    if (saved) editor.value = String(saved.asset_id);
    const subject = current.subjects?.find(t => t.id === Number(editor.value));
    tools.querySelector('[data-vi-guide]').textContent = !subject ? '' : subject.kind === 'prop'
      ? '保留物件轮廓和扣件外沿。特写没拍全时，回看原片确认是否缺件。'
      : '尽量保留头顶、下颌和衣领。角度变化会影响脸型判断，建议先对照四帧。';
    for (const side of sides) {
      const { select, roi } = fields[side];
      select.value = String(saved?.[side]?.frame ?? (side === 'left' ? 2 : 3));
      roi.set(saved?.[side]?.box || centerBox());
      roi.source(editor.value && readyImages[+select.value]);
    }
    onChange();
  }
  editor.onchange = () => open();
  return {
    setup, sync, open,
    ready: () => sides.every(side => fields[side].roi.ready()),
    id: () => Number(editor.value),
    value() {
      if (!editor.value) return null;
      const region = { asset_id: +editor.value };
      for (const [name, field] of Object.entries(fields)) {
        region[name] = { frame: +field.select.value, box: field.roi.get() };
      }
      return region;
    },
    load(frame, url) {
      readyImages[frame] = url;
      if (editor.value) for (const {select, roi} of Object.values(fields)) {
        if (+select.value === frame) roi.source(url);
      }
    },
    preview(root, saved) {
      if (!saved.length) return;
      const strip = host.closest('.vq-panel').querySelector('.vq-strip');
      saved.forEach((result, i) => {
        const panel = root.querySelectorAll('.vi-history')[i];
        for (const source of [result, result.other_view].filter(Boolean)) {
          const view = panel.querySelector(`[data-vf-view="${viewName(source.region)}"]`);
          for (const side of sides) {
            const { frame, box } = source.region[side];
            const img = strip.querySelector(`[data-vq-seek="${frame-1}"] img`);
            drawRegion(view.querySelector(`[data-vi-preview="${side}"]`), img, box);
          }
        }
      });
    },
  };
}

export function regionResults(saved, decisions, allow, showDetails, queue, writable) {
  function raw(result, other) {
    const { subject, region } = result;
    const name = viewName(region);
    return `<div data-vf-view="${name}"><div class="vi-title"><b>${name === 'full' ? '两帧全幅' : '两处局部'}</b>
      ${allow ? `<button type="button" class="btn sm" data-vi-reuse="${subject.id}" ${other ? 'data-vf-other' : ''}>复用选框</button>` : ''}</div>
      <div class="vi-samples">${sides.map(side => `<button type="button" data-vq-seek="${region[side].frame-1}">
        <canvas data-vi-preview="${side}"></canvas>图 ${region[side].frame} · 查看原片</button>`).join('')}</div>
      ${showDetails(result)}</div>`;
  }
  return saved.map(result => {
    const { subject, other_view: other } = result;
    const summary = decisions?.find(d => d.asset_id === subject.id && d.key === result.key);
    return `<section class="vi-history" data-vi-id="${subject.id}"><strong>${esc(subject.name)}</strong>
      ${fusionInfo(summary, queue, writable)}${raw(result, false)}
      ${other ? `<details class="vr-compare" data-vf-paired><summary>对照${viewName(other.region) === 'full' ? '两帧全幅' : '局部'}原始依据</summary>${raw(other, true)}</details>` : ''}
    </section>`;
  }).join('');
}
