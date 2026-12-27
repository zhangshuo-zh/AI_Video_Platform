// 视图重绘保留选择与编辑会话。切稿时重置草稿，保留目录折叠偏好。
const selection = { pickedDocId: null, docTreeCollapsed: false };

/* 编辑器状态。放在模块级而不是每次 render 重取：人正在写的东西不能被一次刷新抹掉。
 *
 * 草稿由编辑器、冲突对照和 AI 写回共享。
 *   draft        正文文本        输入事件写         同一篇文档内有效   切文档/换项目时重取
 *   draftFor     这份草稿属于谁  render 时设       ——                换文档必须重取（见下）
 *   draftVersion 版本令牌        打开与保存后更新   下一次保存前有效   409 时保留、用来对照
 *   serverCopy   409 拉下来的盘上那份  409 分支写  只在对照面板用     保存成功后清空
 *   notice       上次保存结果一句话    保存回执写  只活到下次操作      下次保存前覆盖
 *   lockWarn     别人持锁的提示        423 分支写  ——                解锁或换文档时清
 *   dirty        有未保存改动          输入置 true  与 draft 同寿命   保存成功置 false
 *   locking      抢锁只发一次          首次输入置   ——                保存/换文档后复位
 *
 * draftFor 记着这份草稿属于哪一份文档——换文档（含换项目、深链跳走再回来）必须重取，
 * 否则会出现"打开的是新文档、编辑器里是旧文档那段话"，看着像数据串了。
 */

function emptyEditor() {
  return { owner: null, briefDraft: null, cleanText: null, draft: null, draftFor: null, draftVersion: null, serverCopy: null,
    notice: '', lockWarn: '', dirty: false, locking: false };
}
const editor = emptyEditor();

function clearEditor() {
  Object.assign(editor, emptyEditor());
}

export { editor, selection, clearEditor };
