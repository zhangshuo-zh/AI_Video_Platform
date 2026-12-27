/** 镜头工作流视图。素材选择仅用于当前镜头，保存时只提交来源规则。 */
import { flutePanel } from './flute-board.js';
import { api } from './api.js';
import { escapeHtml } from './util.js';
import { frameUrl } from './ui/media-url.js';

const esc = value => escapeHtml(String(value ?? ''));
const options = (entries, selected) => entries.map(([key, label]) =>
  `<option value="${esc(key)}" ${String(key) === String(selected) ? 'selected' : ''}>${esc(label)}</option>`).join('');
const btn = (action, text, disabled = false, cls = '') =>
  `<button type="button" class="btn sm ${cls}" data-wf="${action}" ${disabled ? 'disabled' : ''}>${text}</button>`;

export const workflowCard = () => `<details class="card wf-card u-mb-12" id="sw-workflows" data-fluid-picks>
  <summary>组合工作流 <span>关键帧与视频 · 画风预设 · 单镜返工</span></summary>
  <div class="card-body"><div data-wf-editor></div><p role="status" class="hint" data-wf-status></p></div>
</details>`;

function references(lib, stage, overrides) {
  const model = lib.models[stage.model];
  return stage.refs.map((source, i) => {
    const rules = Object.entries(lib.sources).filter(([key]) => {
      if (key === 'optional_last') return i === 1 && stage.model === 'wan';
      return key !== 'none' || i > 0 || model.capability === 'image';
    });
    const images = Object.entries(lib.images).filter(([k]) => k.startsWith('ref-') || ['first', 'last', 'formal'].includes(k));
    for (const [token, img] of images) {
      if (token.startsWith('ref-')) rules.push([token, '固定 · ' + img.title]);
    }
    if (!rules.some(([token]) => token === source)) rules.push([source, '固定图未关联，请重选']);
    const key = overrides[i] || (source === 'optional_last' ? 'last' : source);
    const item = lib.images[key] || lib.board?.images[key];
    const src = item?.job_id ? api.jobArtifactUrl(item.job_id, item.index) : frameUrl(item?.path, true);
    const optional = source === 'optional_last' || source === 'none';
    return `<div class="wf-ref">
      ${src ? `<img src="${esc(src)}" alt="${esc(item.title)}">` : `<small>${optional ? '未启用' : '待补图'}</small>`}
      <label>${esc(model.slots[i])} · 预设来源
        <select class="ctl" data-source="${i}">${options(rules, source)}</select>
      </label>
      <label>仅替换本镜
        <select class="ctl" data-image="${i}">${options([['', '沿用来源'], ...images.map(([k, v]) => [k, v.title])], overrides[i] || '')}</select>
      </label></div>`;
  }).join('');
}

function blockList(lib, stage) {
  return stage.blocks.map((block, i) => {
    const control = block.kind === 'motion'
      ? `<select class="ctl" aria-label="动作" data-value="${i}">${options([['auto', '按镜头自动选择'], ...Object.entries(lib.motions)], block.value)}</select>`
      : block.kind === 'text'
        ? `<textarea class="ctl" rows="2" maxlength="1200" data-value="${i}" aria-label="自定义提示" placeholder="例如　握紧后再翻转手腕">${esc(block.value)}</textarea>` : '';
    return `<li data-block="${i}"><span>${i + 1} · ${esc(lib.blocks[block.kind])}</span>${control}
      <div class="actions">${btn('up', '上移', !i)}${btn('down', '下移', i === stage.blocks.length - 1)}
        ${btn('remove', '移除', stage.blocks.length === 1)}</div></li>`;
  }).join('');
}

const labels = { width: '宽度', height: '高度', seed: '种子', cfg: '引导强度', steps: '步数', fps: '帧率', frames: '帧数' };
function parameters(stage, model) {
  const grid = model.grid;
  const stride = stage.model === 'ltx' ? 8 : 4;
  const ranges = { width: [256, 4096, grid], height: [256, 4096, grid], seed: [0, 2147483647, 1],
    frames: [stride + 1, 513, stride], fps: [1, 60, 1], steps: [2, 150, 1],
    cfg: [model.capability === 'video' ? 0 : 0.5, 30, 'any'] };
  return ['seed', ...Object.keys(model.defaults)].map(key => {
    const [min, max, step] = ranges[key];
    return `<label>${labels[key]}<input class="ctl" type="number" required min="${min}" max="${max}" step="${step}"
      data-number="${key}" value="${esc(stage[key])}"></label>`;
  }).join('');
}

export function editorHtml(lib, state, data) {
  const { definition, index, saved, overrides, name, sourceId } = state;
  const { stages, style } = definition;
  const stage = stages[index];
  const model = lib.models[stage.model];
  const video = model.capability === 'video';
  const jobs = (video ? data.videos : data.keyframes).jobs.filter(j => j.status === 'succeeded');
  const presetItems = lib.presets.map(p => [p.id, p.name + ' · v' + p.revision]);
  const styles = lib.builtins.map(p => [p.definition.style, p.name]);
  const models = Object.entries(lib.models).filter(([, m]) => m.capability === model.capability);
  const presetKey = saved?.id || state.builtin;
  return `<div class="wf-tools">
    <label>载入工作流<select class="ctl" id="wf-preset">
      ${state.builtin === "flute" && !saved ? '<option value="flute" selected>沈遥 · 取笛</option>' : ''}
      <optgroup label="内置">${options(styles, presetKey)}</optgroup>
      ${presetItems.length ? `<optgroup label="当前项目">${options(presetItems, presetKey)}</optgroup>` : ''}
    </select></label>
    <label>画风<select class="ctl" id="wf-style">${options(styles, style)}</select></label>
    <label>项目预设名<input class="ctl" id="wf-name" maxlength="60" value="${esc(name)}" placeholder="例如　雪夜 · 笛声"></label>
    <div class="actions">${btn('save', '另存预设')}${saved ? btn('update', '更新预设') + btn('delete', '删除') : ''}</div>
  </div>
  <p class="hint">${esc(lib.builtins.find(p => p.definition.style === style).description)}</p>
  ${flutePanel(lib, state, data)}
  <div class="wf-steps" role="group" aria-label="生成模块">
    ${stages.map((s, i) => `<button type="button" data-stage="${i}" aria-pressed="${i === index}"><strong>${i+1} · ${esc(s.title)}</strong><small>${esc(lib.models[s.model].title)}</small></button>`).join('')}
    ${btn('addImage', '+ 关键帧', stages.length >= 10)}${btn('addVideo', '+ 视频', stages.length >= 10)}
  </div>
  <p class="hint">逐个模块确认送单。视频首帧可选「本镜已通过的关键帧」衔接上一环节。「固定」会记住对应资产图，跨镜缺图时需重选。临时替换和返工来源只用于本镜。</p>
  <div class="wf-columns"><div>
    <div class="wf-tools">
      <label>模块名<input class="ctl" id="wf-title" required maxlength="40" value="${esc(stage.title)}"></label>
      <label>模型<select class="ctl" id="wf-model">${options(models.map(([k, m]) => [k, m.title]), stage.model)}</select></label>
    </div>
    <div class="actions">${btn('left', '前移', !index)}${btn('right', '后移', index === stages.length - 1)}
      ${btn('copy', '复制模块', stages.length >= 10)}${btn('drop', '移除模块', stages.length === 1)}</div>
    <h4>参考图</h4>${references(lib, stage, overrides[index])}
    <h4>生成参数</h4><div class="wf-fields">${parameters(stage, model)}</div>
    <p class="hint">宽高须为 ${model.grid} 的倍数。${video ? (stage.model === 'ltx'
      ? '单首帧音画，帧数为 8n+1。模板内置采样设置。' : '支持首尾帧，帧数为 4n+1。视频不含原声。') : '不使用参考图时按文字生成。'}</p>
  </div><div>
    <h4>按顺序组合提示词</h4>
    <ol class="wf-blocks">${blockList(lib, stage)}</ol>
    <div class="wf-tools"><select class="ctl" id="wf-block" aria-label="提示词模块">${options(Object.entries(lib.blocks), 'text')}</select>
      ${btn('add', '添加提示模块', stage.blocks.length >= 20)}</div>
    ${model.negative ? `<label><input id="wf-inherit" type="checkbox" ${stage.inherit_negative ? 'checked' : ''}> 合并本镜原有负面词</label>
      <label>补充负面词<textarea class="ctl" id="wf-negative" rows="2" maxlength="1200">${esc(stage.negative)}</textarea></label>`
      : '<p class="hint">当前模型不读取负面提示词，请在自定义提示中描述期望效果。</p>'}
  </div></div>
  <div class="wf-tools wf-end">
    <label>本镜${video ? '视频' : '关键帧'}作业<select class="ctl" id="wf-rework">${options([['', '新建版本'], ...jobs.map(j => [j.job_id, '单镜返工 · #' + j.job_id])], sourceId)}</select></label>
    ${btn('preview', '预览组合')}${btn('apply', '带入生成中心', false, 'primary')}
  </div>
  <div class="wf-preview" hidden></div>`;
}

export function previewText({ params: p, prompt }, lib, stage) {
  const model = lib.models[stage.model];
  const slots = stage.model === 'wan' ? ['image', 'last_frame_image'] : ['image', 'image2', 'image3'];
  return [`${model.title} · ${p.width} × ${p.height} · 种子 ${p.seed}` +
    (p.frames ? ` · ${p.frames} 帧 / ${p.fps} fps · ${(p.frames / p.fps).toFixed(2)} 秒` : ''),
    ...slots.map((k, i) => p[k] && `${model.slots[i]}　${p[k]}`), prompt,
    p.negative_prompt && '负面词　' + p.negative_prompt].filter(Boolean).join('\n\n');
}
