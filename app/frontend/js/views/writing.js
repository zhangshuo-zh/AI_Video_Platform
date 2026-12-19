import { mountWritingPath } from '../workspace/writing-path.js';
import { editor } from './writing-state.js';
import { getSub } from '../navstate.js';
import { subChipRow } from '../util.js';
import { renderShots, mountShots } from './writing-shots.js';
import { renderDocs, mountDocs } from './writing-documents.js';

/**
 * 创作中心 = 集（Episode）+ 三级文档（小说／剧本／分镜）。
 * 按设计稿 §3.2，Episode 和 Shot 的东家在这里：建集、删集、加镜、删镜都只在这一页做，
 * 项目中心只显示计数。
 *
 * W05 之后，小说与剧本两页不再是"正文仍在文件里"的占位：
 * 平台读的是工作区里那份 Markdown（正文的事实来源仍然是文件＋Git，库里只有元数据），
 * 保存会生成一次 Git 提交，版本与差异在这页能翻。三条硬约定：
 * 1. 前端只传文档 id，永远不传路径（路径穿越这一类问题在界面上没有入口）。
 * 2. 保存必须带 expected_version；后端 409 时不覆盖、给对照，423 时说明谁在编辑。
 * 3. 分镜那一页的数据是 shot 表，不是文档——所以 kind 只有 novel／script 两档可建。
 * 选中的集／文档记在模块级变量里，切页回来还在。
 */

window.addEventListener('beforeunload', (event) => {
  if (!editor.dirty && !editor.briefDraft) return;
  event.preventDefault();
  event.returnValue = '';
});

// 侧栏二级导航里分镜排第三（小说、剧本在前），渲染后高亮它

export default {
  subIndex: 2,

  async render(options = {}) {
    const tab = getSub('writing') ?? 2;
    // 页内也摆一排切换器：窄屏侧栏的二级标签会收起，只靠它等于把功能藏了
    const subRow = subChipRow(['小说原文', '剧本改编', '分镜脚本'], tab);
    if (tab === 2) return renderShots(tab, subRow, options);
    return await renderDocs(tab, subRow, options);
  },

  mount(root, signal) {
    mountWritingPath(root);
    const tab = getSub('writing') ?? 2;
    if (tab === 2) return mountShots(root, signal);
    return mountDocs(root, tab, signal);
  },
};
