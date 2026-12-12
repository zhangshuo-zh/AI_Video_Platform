import { store } from '../store.js';

export function newDocModal(projectId) {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal" id="nd-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">新建文档</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="nd-title">标题</label>
              <input id="nd-title" class="ctl" maxlength="80" autocomplete="off"
                     placeholder="例如 第一章 取火">

              <label for="nd-ep">挂在哪个创作单元下</label>
              <select id="nd-ep" class="ctl">
                <option value="">全项目共用（总纲、人物小传这一类）</option>
              </select>

              <label for="nd-body" class="top">首版正文</label>
              <textarea id="nd-body" class="ctl" rows="5" placeholder="可以先空着，建好再写"></textarea>
            </div>
            <p class="modal-meta pf-hint">正文会写进工作区的 Markdown 文件并提交一次 Git；
              标题只影响给人看的名字，不改文件路径的规则。</p>
          </div>
          <div class="modal-actions">
            <button class="btn" id="nd-cancel">取消</button>
            <button class="btn primary" id="nd-save">建这份文档</button>
          </div>
        </div>
      </div>`;
}

export function aiModalHtml() {
  if (!store.can('doc:write')) return '';
  return `
    <div class="modal" id="ai-modal" hidden>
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
    <div class="modal" id="ex-modal" hidden>
      <div class="modal-box wide">
        <div class="modal-head neutral">抽取候选</div>
        <div class="modal-body" id="ex-body"></div>
        <div class="modal-actions" id="ex-actions"></div>
      </div>
    </div>`;
}
