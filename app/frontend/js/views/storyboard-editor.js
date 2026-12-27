import { fieldError } from '../ui/form-feedback.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { mergeShotSpecsToPrompt } from '../util.js';
import { store } from '../store.js';

// 服务端按 Unicode 码点校验。原生 maxlength 按 UTF-16 截断，会无提示丢掉合法的粘贴内容。
export const shotLimits = { summary: 500, prompt: 2000, size: 40, move: 40, style: 60, preset: 60 };

export function shotModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal ui-panel" id="shot-modal" aria-labelledby="shot-modal-title" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral">
          <strong id="shot-modal-title">编辑镜头</strong>
          <span id="sm-context"></span>
        </div>
        <div class="sm-shortcuts" role="group" aria-label="定位到编辑区域">
          <button type="button" class="btn sm" data-sm-to="sm-composition">镜头</button>
          <button type="button" class="btn sm" data-sm-to="sm-wording">提示词</button>
          <button type="button" class="btn sm" data-sm-to="sm-links">资产 <span id="sm-count"></span></button>
        </div>
        <div class="modal-body">
          <div class="sm-layout ui-panel-body">
            <div class="sm-left">
              <section id="sm-composition" aria-labelledby="sm-subject" tabindex="-1">
                <div class="sm-heading">
                  <label for="sm-summary" id="sm-subject" class="field-required">镜头内容</label>
                  <span id="sm-summary-count"></span>
                </div>
                <textarea id="sm-summary" class="ctl" aria-required="true" rows="3" aria-describedby="sm-summary-count"
                          placeholder="谁在什么场景，发生了什么？"></textarea>
                <div class="sm-specs">
                  <div><label for="sm-duration" class="field-required">时长（秒）</label>
                    <input id="sm-duration" aria-required="true" class="ctl" type="number" min="0" max="60"
                           step="any" inputmode="decimal" value="5" aria-describedby="sm-duration-hint"></div>
                  <div><label for="sm-size">景别</label>
                    <input id="sm-size" class="ctl" list="wr-shot-sizes" placeholder="如中景">
                    <datalist id="wr-shot-sizes">
                      <option value="远景"><option value="全景"><option value="中景">
                      <option value="近景"><option value="特写"><option value="大特写">
                    </datalist>
                  </div>
                  <div><label for="sm-move">运镜</label>
                    <input id="sm-move" class="ctl" list="wr-camera-moves" placeholder="如推镜">
                    <datalist id="wr-camera-moves">
                      <option value="固定"><option value="推镜"><option value="拉镜"><option value="摇镜">
                      <option value="移镜"><option value="环绕"><option value="跟随"><option value="升降">
                    </datalist>
                  </div>
                </div>
                <small class="field-guidance" id="sm-duration-hint">时长大于 0，最多 60 秒，可填小数。新镜头默认 5 秒。</small>
                <label for="sm-style">镜头风格</label>
                <input id="sm-style" class="ctl" placeholder="如冷色调雨夜、赛璐璐平涂">
              </section>
              <section id="sm-wording" aria-labelledby="sm-prompt-label" tabindex="-1">
                <div class="sm-heading">
                  <label for="sm-prompt" id="sm-prompt-label">生成提示词</label>
                  <span id="sm-prompt-count"></span>
                </div>
                <textarea id="sm-prompt" class="ctl" rows="4" aria-describedby="sm-prompt-count"
                          placeholder="留空时，生成使用镜头内容。"></textarea>
                <div class="sm-tools">
                  <button type="button" class="btn xs" id="sm-add-summary">加入镜头内容</button>
                  <button type="button" class="btn xs" id="sm-merge-spec"
                          title="将已填写的景别、运镜和风格追加到提示词，可继续编辑">加入景别、运镜和风格</button>
                </div>
                <div class="hint" id="sm-prompt-note" role="status"></div>
              </section>
            </div>
            <section id="sm-links" class="shot-pick" aria-labelledby="sm-assets-label" tabindex="-1">
              <div class="sm-heading">
                <strong id="sm-assets-label">本镜引用</strong>
                <span id="sm-selected"></span>
              </div>
              <div id="sm-assets-warning" class="hint" hidden></div>
              <div id="sm-picker">
                <input id="sm-asset-q" type="search" aria-label="搜索分镜资产" class="ctl"
                       placeholder="搜索名称、别名、形态、标签或编号">
                <div class="sm-filters" role="group" aria-label="筛选可用资产">
                  ${Object.entries({ all:'全部', ...ASSET_KIND_LABELS }).map(([kind, text]) =>
                    `<button type="button" class="btn xs" data-sm-filter="${kind}">${text}</button>`).join('')}
                </div>
                <div id="sm-assets" class="asset-pick"></div>
                <div id="sm-variants" class="variant-pick"></div>
                <details id="sm-reference-needs" hidden>
                  <summary>参考图用途要求</summary>
                  <p class="hint">每行一个用途，如「侧脸」「反打」，每项最多 30 字。留空只检查有无参考图。</p>
                  <div id="sm-reference-fields" class="shot-reference-fields"></div>
                </details>
                ${store.can('asset:read') ? `<details class="wr-shot-library">
                  <summary>参考图库 <span class="hint">只读 · 不改变本镜引用</span></summary>
                  <div data-shot-library hidden></div>
                </details>` : ''}
                <details class="shot-asset-presets">
                  <summary>本集资产搭配</summary>
                  <label>已存搭配 <select id="sm-preset" class="ctl"></select></label>
                  <div class="sm-tools">
                    <button type="button" class="btn xs" id="sm-apply-preset">套用到当前镜头</button>
                    <button type="button" class="btn xs" id="sm-delete-preset">删除搭配</button>
                  </div>
                  <label>搭配名称 <input id="sm-preset-name" class="ctl" placeholder="如雨夜车站"></label>
                  <button type="button" class="btn xs" id="sm-save-preset">保存当前搭配</button>
                  <p class="hint" id="sm-preset-note" role="status"></p>
                </details>
              </div>
            </section>
          </div>
        </div>
        <p class="modal-err" id="sm-error" role="alert"></p>
        <div class="modal-actions">
          <span class="hint">仅修改本镜，资产原件不变。</span>
          <button class="btn" id="sm-cancel">取消</button>
          <button class="btn primary" id="sm-save">保存镜头</button>
        </div>
      </div>
    </div>`;
}

export function bindPrompt(modal) {
  const q = id => modal.querySelector('#sm-' + id);
  const summary = q('summary');
  const prompt = q('prompt');
  const note = q('prompt-note');
  function update() {
    for (const key of ['summary', 'prompt']) {
      const length = [...q(key).value.trim()].length;
      const counter = q(key + '-count');
      counter.textContent = `${length} / ${shotLimits[key]}`;
      counter.classList.toggle('sm-over', length > shotLimits[key]);
    }
    note.textContent = prompt.value.trim()
      ? '生成将使用上方提示词。修改镜头参数或形态后，可手动补充。'
      : '提示词留空，生成将使用镜头内容。';
  }
  function commit(value, unchanged) {
    if (value === prompt.value.trim()) {
      note.textContent = unchanged;
      prompt.focus();
      return;
    }
    const length = [...value].length;
    if (length > shotLimits.prompt) {
      return fieldError(prompt, `合并后超出 ${length - shotLimits.prompt} 个字符，请精简后再试。原提示词已保留。`, q('error'));
    }
    prompt.value = value;
    // 程序赋值同样需要触发当前标签页草稿与错误清理。
    prompt.dispatchEvent(new Event('input', { bubbles: true }));
    prompt.setSelectionRange(value.length, value.length); // DOM 光标位置仍使用 UTF-16 偏移。
    note.textContent = '已追加到提示词末尾，可继续编辑。';
    prompt.focus();
    prompt.scrollTop = prompt.scrollHeight;
  }
  function append(lines, empty) {
    const current = prompt.value.trim();
    const extra = [...new Set(lines)].filter(s => s && !current.includes(s));
    commit([current, ...extra].filter(Boolean).join('；'), lines.length ? '这些内容已在提示词中。' : empty);
  }
  for (const input of [summary, prompt]) input.addEventListener('input', update);
  q('add-summary').addEventListener('click', () => {
    const text = summary.value.trim();
    append(text ? [text] : [], '请先填写镜头内容。');
  });
  q('merge-spec').addEventListener('click', () => {
    const current = prompt.value.trim();
    const merged = mergeShotSpecsToPrompt(current, {
      shot_size: q('size').value, camera_move: q('move').value, style: q('style').value,
    });
    const filled = ['size', 'move', 'style'].some(key => q(key).value.trim());
    commit(merged, filled ? '这些参数已在提示词中。' : '请先填写景别、运镜或风格。');
  });
  modal.querySelectorAll('[data-sm-to]').forEach(btn => {
    btn.addEventListener('click', () => {
      const target = modal.querySelector('#' + btn.dataset.smTo);
      target.focus({ preventScroll: true });
      target.scrollIntoView({ block: 'start' });
    });
  });
  return { update, append };
}
