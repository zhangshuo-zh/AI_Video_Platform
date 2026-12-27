import { store } from '../store.js';

export function newDocModal(projectId) {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal" id="nd-modal" hidden>
        <div class="modal-box" id="nd-box">
          <div class="modal-head neutral" id="nd-head">新建文档</div>
          <div id="nd-mode-tabs" role="tablist" aria-label="新建模式">
            <button type="button" class="nd-mode-tab on" id="nd-tab-ai" data-nd-mode="ai"
                    role="tab" aria-selected="true">AI 起草</button>
            <button type="button" class="nd-mode-tab" id="nd-tab-manual" data-nd-mode="manual"
                    role="tab" aria-selected="false">导入外部稿件</button>
          </div>
          <div id="nd-pane-manual">
            <div class="modal-body">
              <div class="form-grid">
                <div id="nd-target" hidden></div>
                <label for="nd-title" class="field-required">标题</label>
                <input id="nd-title" aria-required="true" class="ctl" maxlength="80" autocomplete="off"
                       placeholder="例如 第一章 取火">
                <div id="nd-title-presets" class="nd-title-presets" hidden></div>

                <div id="nd-summary-row" class="nd-summary-row" hidden>
                  <div class="nd-summary-head">
                    <label for="nd-summary">故事简介（选填）</label>
                    <button type="button" class="nd-file-btn" id="nd-summary-ai-btn">AI 提炼</button>
                  </div>
                  <textarea id="nd-summary" class="ctl" rows="2" maxlength="1000"
                            placeholder="一句话概括这一份稿件的故事（可留空）"></textarea>
                </div>

                <div class="nd-body-field">
                  <div class="nd-body-head">
                    <label for="nd-body" class="top">正文内容</label>
                    <div class="nd-body-tools">
                      <span class="nd-body-count" id="nd-body-count">0 字</span>
                      <button type="button" class="nd-file-btn" id="nd-file-btn">导入 .txt / .md</button>
                    </div>
                  </div>
                  <textarea id="nd-body" class="ctl" rows="5" placeholder="可以先空着，建好再写"></textarea>
                  <input type="file" id="nd-file-input" accept=".txt,.md,text/plain,text/markdown" hidden>
                </div>
              </div>
              <p class="modal-err" id="nd-manual-error" role="status"></p>
            </div>
            <div class="modal-actions">
              <button class="btn" id="nd-cancel">取消</button>
              <button class="btn primary" id="nd-save">建这份文档</button>
            </div>
          </div>
          <div id="nd-pane-ai" hidden></div>
        </div>
      </div>`;
}

export function editDocMetaModal(novel = false) {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal ui-dialog" id="dm-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">${novel ? '编辑章节信息' : '修改文档标题'}</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="dm-title" class="field-required">标题</label>
              <input id="dm-title" aria-required="true" class="ctl" maxlength="80" autocomplete="off">
              ${novel ? '<label for="dm-episode">所属分集</label><select id="dm-episode" class="ctl"></select>' : ''}
            </div>
            <p class="modal-meta pf-hint">${novel ? '更改所属分集会移动这份原文。文件路径、版本和正文不变。' : '只改标题，保留文件原路径与未保存正文草稿（如需换集可在文稿目录拖动）。'}</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="dm-cancel">取消</button>
            <button class="btn primary" id="dm-save">保存信息</button>
          </div>
        </div>
      </div>`;
}

export function renameEpisodeModal() {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal ui-dialog" id="ep-rename-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">修改创作单元标题</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="er-title">集标题</label>
              <input id="er-title" class="ctl" maxlength="60" autocomplete="off"
                     placeholder="例如 第 1 集 · 雨夜来信">
            </div>
          </div>
          <div class="modal-actions">
            <button class="btn" id="er-cancel">取消</button>
            <button class="btn primary" id="er-save">保存标题</button>
          </div>
        </div>
      </div>`;
}

export function newEpisodeModal() {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal ui-dialog" id="ep-new-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">新建一集</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="en-title" class="field-required">集标题</label>
              <input id="en-title" aria-required="true" class="ctl" maxlength="60" autocomplete="off"
                     placeholder="例如 第 1 集 · 雨夜来信">
            </div>
            <p class="modal-meta pf-hint">新建后会在文稿目录里立刻多出一集空分集；再点分集行右侧的「+」往里面加文档。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="en-cancel">取消</button>
            <button class="btn primary" id="en-save">建这一集</button>
          </div>
        </div>
      </div>`;
}

export function aiModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal ui-panel" id="ai-modal" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral" id="ai-head">AI 改写</div>
        <div class="modal-body" id="ai-body"></div>
        <div class="modal-actions" id="ai-actions"></div>
      </div>
    </div>`;
}

export function extractModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal ui-panel" id="ex-modal" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral">抽取候选</div>
        <div class="modal-body">
          <div id="ex-existing" hidden></div>
          <div id="ex-body"></div>
        </div>
        <div class="modal-actions" id="ex-actions"></div>
      </div>
    </div>`;
}
