import { escapeHtml } from '../util.js';

// 前端的操作表只决定"弹窗怎么显示"：能不能做、怎么做，仍由后端
// docai.OPERATIONS 说了算。起草（draft）已升级为分集右侧「+」的 AI 起草弹窗，
// 这里不再保留；scope=document 的续写在界面上不给"选中段落"这个选项。
const AI_OPS = {
  expand: { label: '扩写', scope: 'any', hint: '把选中的段落写得更充分；没选中就处理全文。' },
  continue: { label: '续写', scope: 'document', hint: '紧接正文最后一句往后写，应用时追加到文末。' },
  polish: { label: '润色', scope: 'any', hint: '只改表达与节奏，不改事实和人物口吻。' },
  scriptify: { label: '剧本化', scope: 'any', hint: '把小说段落改成场景／动作／对白的剧本格式。' },
  prompt: { label: '提示词', scope: 'any', hint: '从正文提炼镜头提示词，每镜一行。' },
};

const AI_PRESETS = {
  draft: [
    { short: '去AI味', text: '去AI味：避开沈砚/林薇/顾言等高频套路名与公式化氛围描写，用自然生活化细节与克制留白推进剧情' },
    { short: '单集动画结构', text: '按单集动画结构起草：开场钩子、冲突推进、高潮画面与悬念收尾' },
    { short: '突出视觉动作', text: '突出视觉动作与环境氛围，减少纯心理独白' },
    { short: '紧凑出场', text: '节奏紧凑，人物出场时交代核心服饰与随身道具' },
    { short: '强冲突开场', text: '前三段内直接抛出核心矛盾或危机事件，快速抓人' },
    { short: '日漫热血节奏', text: '节奏明快有张力，动作与情绪层层递进，适合少年向/奇幻分镜' },
    { short: '悬疑冷峻风', text: '克制叙事、细节埋伏笔，用环境反差营造紧张压迫感' },
    { short: '控制篇幅800字', text: '篇幅精炼控制在 800 字左右，方便快速试稿与迭代' },
  ],
  expand: [
    { short: '去AI味', text: '去AI味：只补具体可信的感官与动作细节，不用夸张排比和翻译腔，保持时间与道具逻辑前后严密' },
    { short: '强化光影动作', text: '补充光影、环境细节与肢体动作，增强画面镜头感' },
    { short: '微表情与互动', text: '扩写人物微表情与环境互动，严格保留原有事实与时间顺序' },
    { short: '增强冲突张力', text: '强化冲突张力与节奏层次，不要新增原定之外的角色' },
    { short: '补足声音氛围', text: '适当补充环境音、器物声响与空间回响，增强沉浸感' },
    { short: '放慢高潮细节', text: '在关键转折或打斗瞬间放慢节奏，拆细动作连贯过程' },
    { short: '不增新设定', text: '严格沿用现有角色、地点与道具，不擅自引入新设定' },
  ],
  continue: [
    { short: '去AI味', text: '去AI味：拒绝强行连续反转与NPC式巧合，给人物留出真实情绪停顿与自然对白' },
    { short: '顺接留钩子', text: '顺接上文情绪与悬念推进冲突，在结尾留出下一场钩子' },
    { short: '保持人称口吻', text: '保持原有人称、口吻与世界观设定，多写可拍成画面的动作' },
    { short: '引入关键道具', text: '自然引入关键道具或场景变化，推动剧情进入高潮' },
    { short: '推进对手戏', text: '聚焦当下在场人物的正面交锋与试探，用对白和肢体推进关系' },
    { short: '切换下一场景', text: '自然收束当前片段并转场至下一个关键地点' },
    { short: '控制篇幅600字', text: '续写篇幅控制在 600 字左右，保持节奏紧凑不拖沓' },
  ],
  polish: [
    { short: '去AI味', text: '去AI味：删掉模板化比喻与翻译腔，修正时间/道具等物理逻辑漏洞，用真实口语和克制白描替代刻意反转堆砌' },
    { short: '精简对白', text: '精简冗余对白，让人物台词更口语自然且有性格区分' },
    { short: '打磨画面感', text: '打磨动词与感官描写，提升画面感但不增删原有情节' },
    { short: '冷峻紧凑风', text: '统一叙事语气为冷峻紧凑风格，保留全部人名与道具名' },
    { short: '保留第一人称', text: '严格保留第一人称视角与内心叙事口吻' },
    { short: '删减说教心理', text: '删去直白心理总结与说教旁白，改成可观察的动作反应' },
    { short: '增强情绪张力', text: '强化句式节奏与停顿留白，放大关键台词的情绪冲击力' },
    { short: '不增删剧情', text: '仅优化文字表达与语序，不增删任何事实、人物与事件' },
  ],
  scriptify: [
    { short: '标准分场格式', text: '按场次拆出场景头（时间/地点）、动作描写与对白，便于后续抽取分镜' },
    { short: '保留服饰道具', text: '保留全部角色服饰、关键道具与标志性动作，少写抽象心理活动' },
    { short: '精炼上口对白', text: '对白精炼上口，每个关键动作独立成句，节奏明快' },
    { short: '拆出景别提示', text: '在关键动作前适度标注远景/中景/特写等画面提示，方便转分镜' },
    { short: '单句一动作', text: '动作描写短句化，每句话只写一个清晰可见的肢体或镜头动作' },
    { short: '不遗漏原情节', text: '完整保留原文所有事件与转折，不删减关键信息' },
  ],
  prompt: [
    { short: '只写可见画面', text: '每镜明确主体动作、景别、运镜与光影氛围，只写画面可见信息' },
    { short: '统一外观称呼', text: '保持角色外观、服饰与关键道具称呼完全一致' },
    { short: '一镜一焦点', text: '拆分节奏清晰，每镜 1 个核心视觉焦点，避免单镜塞过多动作' },
    { short: '强调运镜节奏', text: '明确推/拉/摇/移/跟拍等运镜方式与景别切换' },
    { short: '突出光影色调', text: '补充主光源方向、冷暖对比与景深虚化等电影感视觉元素' },
    { short: '短平快分镜', text: '控制单镜时长感，多用短镜切分动作连贯性' },
  ],
};

const EX_PRESETS = [
  { short: '强画面分镜', text: '每场至少拆出 3～5 个强画面感镜头草稿' },
  { short: '外貌服饰道具', text: '重点提取角色外貌特征、服饰变化与关键随身道具' },
  { short: '严格原文证据', text: '严格保留原文逐字证据，不脑补未出现的人名和物件' },
  { short: '主要场景地点', text: '优先识别主要场景地点与跨场次重要标志物' },
];

const PRESET_STORAGE_KEYS = {
  ai: 'writing_presets_ai_v1',
  extract: 'writing_presets_ex_v1',
};

function loadCustomPresets(scopeKey) {
  try {
    const raw = window.localStorage?.getItem(PRESET_STORAGE_KEYS[scopeKey]);
    const list = raw ? JSON.parse(raw) : [];
    return Array.isArray(list) ? list.map((x) => String(x || '').trim()).filter(Boolean).slice(0, 8) : [];
  } catch {
    return [];
  }
}

function saveCustomPresets(scopeKey, list) {
  try {
    window.localStorage?.setItem(PRESET_STORAGE_KEYS[scopeKey], JSON.stringify(list.slice(0, 8)));
  } catch { /* 隐私模式或禁用存储时静默降级 */ }
}

function toggleInstructionText(cur, target) {
  const base = String(cur || '').trim();
  const item = String(target || '').trim();
  if (!item) return base;
  if (!base.includes(item)) {
    const merged = base ? `${base.replace(/[；;]+$/, '')}；${item}` : item;
    return merged.slice(0, 2000);
  }
  const parts = base.split(/[；;]+/).map((s) => s.trim()).filter(Boolean);
  const filtered = parts.filter((p) => p !== item);
  if (filtered.length < parts.length) return filtered.join('；');
  // 兜底：若被手工改写过分隔符导致未按分号拆出，直接局部移除并清理多余分号
  return base
    .replace(item, '')
    .replace(/[；;]{2,}/g, '；')
    .replace(/^[；;\s]+|[；;\s]+$/g, '');
}

function renderPresetRowHtml(presets, customList, currentText = '', morePresets = []) {
  const cur = String(currentText || '');
  const chips = (items) => items.map((item) => {
    const txt = typeof item === 'string' ? item : item.text;
    const short = typeof item === 'string' ? (txt.length > 14 ? txt.slice(0, 14) + '…' : txt) : item.short;
    const active = cur.includes(txt);
    return `
      <button type="button" class="chip ${active ? 'blue' : 'plain'}" data-preset-text="${escapeHtml(txt)}"
              data-preset-short="${escapeHtml(short)}" aria-pressed="${active ? 'true' : 'false'}"
              title="${escapeHtml(txt)}">+ ${escapeHtml(short)}</button>`;
  }).join('');
  const customChips = customList.map((txt, idx) => {
    const short = txt.length > 16 ? txt.slice(0, 16) + '…' : txt;
    const active = cur.includes(txt);
    return `
      <span class="chip ${active ? 'blue' : 'plain'}" title="${escapeHtml(txt)}">
        <button type="button" class="btn-link" data-preset-text="${escapeHtml(txt)}"
                data-preset-short="${escapeHtml(short)}" aria-pressed="${active ? 'true' : 'false'}"
                style="border:0;background:transparent;color:inherit;font:inherit;padding:0;cursor:pointer">+ ${escapeHtml(short)}</button>
        <button type="button" class="ai-preset-del" data-preset-del="${idx}" aria-label="删除常用要求">×</button>
      </span>`;
  }).join('');
  return `
    <div class="ai-presets">
      <span class="t-dim">快捷要求：</span>
      ${chips(presets)}
      ${customChips}
      <button type="button" class="btn xs" data-preset-save="1">+ 存为常用</button>
      <button type="button" class="btn xs" data-preset-clear="1">清空</button>
    </div>
    ${morePresets.length ? `<details class="script-ai-more">
      <summary>更多通用要求</summary><div class="ai-presets">${chips(morePresets)}</div>
    </details>` : ''}`;
}

function bindPresetRow(container, textareaEl, { scopeKey, onUpdate, rerender }) {
  if (!container || !textareaEl) return;
  const syncActive = () => {
    const cur = String(textareaEl.value || '');
    container.querySelectorAll('[data-preset-text]').forEach((btn) => {
      const txt = btn.dataset.presetText || '';
      const active = Boolean(txt && cur.includes(txt));
      btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      const wrapChip = btn.classList.contains('chip') ? btn : btn.closest('.chip');
      if (wrapChip) {
        wrapChip.classList.toggle('blue', active);
        wrapChip.classList.toggle('plain', !active);
      }
    });
  };
  textareaEl._syncPresets = syncActive;
  if (!textareaEl._presetInputBound) {
    textareaEl.addEventListener('input', () => textareaEl._syncPresets?.());
    textareaEl._presetInputBound = true;
  }
  container.querySelectorAll('[data-preset-text]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const next = toggleInstructionText(textareaEl.value, btn.dataset.presetText);
      textareaEl.value = next;
      onUpdate(next);
      syncActive();
      textareaEl.focus();
    });
  });
  container.querySelector('[data-preset-save]')?.addEventListener('click', () => {
    const val = textareaEl.value.trim().slice(0, 200);
    if (!val) { textareaEl.focus(); return; }
    const cur = loadCustomPresets(scopeKey).filter((item) => item !== val);
    cur.unshift(val);
    saveCustomPresets(scopeKey, cur.slice(0, 8));
    rerender();
  });
  container.querySelectorAll('[data-preset-del]').forEach((btn) => {
    btn.addEventListener('click', (e) => {
      e.stopPropagation();
      const idx = Number(btn.dataset.presetDel);
      const cur = loadCustomPresets(scopeKey);
      cur.splice(idx, 1);
      saveCustomPresets(scopeKey, cur);
      rerender();
    });
  });
  container.querySelector('[data-preset-clear]')?.addEventListener('click', () => {
    textareaEl.value = '';
    onUpdate('');
    syncActive();
    textareaEl.focus();
  });
}

export { renderPresetRowHtml, EX_PRESETS, loadCustomPresets, bindPresetRow, AI_OPS, AI_PRESETS };
