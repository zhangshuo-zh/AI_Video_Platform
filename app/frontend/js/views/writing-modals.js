import { store } from '../store.js';

function episodePickerHtml(prefix) {
  return `
    <div class="row u-gap-6 ep-mode-row" id="${prefix}-ep-box">
      <div class="sb-view-toggle" role="group" aria-label="创作单元选择模式">
        <button type="button" class="btn xs on" data-ep-mode="select">选已有</button>
        <button type="button" class="btn xs" data-ep-mode="create">新建一集</button>
      </div>
      <select id="${prefix}-ep" class="ctl u-flex-1">
        <option value="">全项目共用（总纲、人物小传这一类）</option>
      </select>
      <div class="row u-gap-6 u-flex-1" id="${prefix}-ep-create-row" hidden>
        <input id="${prefix}-ep-quick-title" class="ctl u-flex-1" maxlength="60"
               placeholder="输入新集标题">
        <button type="button" class="btn sm primary" id="${prefix}-ep-quick-add">创建</button>
      </div>
    </div>`;
}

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
              ${episodePickerHtml('nd')}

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

export function editDocMetaModal() {
  if (!store.can('doc:write')) return '';
  return `
      <div class="modal" id="dm-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">修改文档标题</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="dm-title">标题</label>
              <input id="dm-title" class="ctl" maxlength="80" autocomplete="off">
            </div>
            <p class="modal-meta pf-hint">只改标题，保留文件原路径与未保存正文草稿（如需换集可在左侧目录拖动）。</p>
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
      <div class="modal" id="ep-rename-modal" hidden>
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
      <div class="modal" id="ep-new-modal" hidden>
        <div class="modal-box">
          <div class="modal-head neutral">新建一集</div>
          <div class="modal-body">
            <div class="form-grid">
              <label for="en-title">集标题</label>
              <input id="en-title" class="ctl" maxlength="60" autocomplete="off"
                     placeholder="例如 第 1 集 · 雨夜来信">
            </div>
            <p class="modal-meta pf-hint">新建后会在左侧目录树里立刻多出一集空分集；再点分集行右侧的「+」往里面加文档。</p>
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
