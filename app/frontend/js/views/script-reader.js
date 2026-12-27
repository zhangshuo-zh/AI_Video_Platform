import { selectRange } from '../ui/text-evidence.js';
import { scriptScenes, sceneAt } from './script-format.js';

// 预览只持有文本节点，编辑和撤销仍由同一个 textarea 负责。
function typeset(paper, text, scenes) {
  const headings = [];
  const body = document.createDocumentFragment();
  let offset = 0;
  for (const raw of text.split('\n')) {
    if (raw.trim()) {
      const scene = scenes[headings.length];
      const isHeading = scene?.start === offset;
      const line = document.createElement(isHeading ? 'h3' : 'p');
      line.dataset.offset = offset;
      const speaker = !isHeading && /^([ \t　]*[^△▲【\s：:，。]{1,22}[：:])/.exec(raw);
      if (speaker) {
        const label = document.createElement('strong');
        label.textContent = speaker[1];
        line.className = 'sp-dialogue';
        line.append(label, raw.slice(speaker[1].length));
      } else {
        if (isHeading) headings.push(line);
        line.textContent = raw;
      }
      body.append(line);
    }
    offset += raw.length + 1;
  }
  if (!body.childNodes.length) body.append('还没有正文，返回编辑后可以开始写第一场。');
  paper.replaceChildren(body);
  return headings;
}

// 预览折叠了空白行，不能用选文搜索回填。以首尾所在原行加行内偏移定位，
// 重复句、跨场空行和台词内的 strong 也能保留原始范围。
function paperSelection(paper) {
  const selection = window.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) return null;
  const range = selection.getRangeAt(0);
  const from = (node, offset) => {
    if (!paper.contains(node)) return null;
    if (node === paper) {
      if (node.children[offset]) return Number(node.children[offset].dataset.offset);
      const last = node.lastElementChild;
      return last ? Number(last.dataset.offset) + last.textContent.length : null;
    }
    const line = (node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement).closest('[data-offset]');
    if (!line) return null;
    const part = document.createRange();
    part.selectNodeContents(line);
    part.setEnd(node, offset);
    return Number(line.dataset.offset) + part.toString().length;
  };
  const start = from(range.startContainer, range.startOffset);
  const end = from(range.endContainer, range.endOffset);
  return start != null && end != null && end > start ? [start, end] : null;
}

export function mountScriptReader(root, area, index, returnToText) {
  const paper = root.querySelector('#sp-paper');
  const toggle = root.querySelector('[data-sp-read]');
  const select = root.querySelector('[data-sp-select]');
  const total = root.querySelector('[data-sp-total]');
  let scenes, indexed, headings = [], current, timer, frame, jump, initialTop;
  function mark(scene) {
    if (current === scene) return;
    if (current) index.children[current.index]?.removeAttribute('aria-current');
    current = scene;
    select.disabled = !scene;
    select.title = scene ? '选中「' + scene.title + '」及其正文' : '请先定位一场';
    if (!scene) return;
    const button = index.children[scene.index];
    button.setAttribute('aria-current', 'location');
    if (!index.clientHeight) return;
    const top = button.getBoundingClientRect().top - index.getBoundingClientRect().top;
    if (top < 0 || top + button.offsetHeight > index.clientHeight) index.scrollTop += top;
  }
  function sync() {
    if (area.value !== indexed) return;
    if (!paper.hidden) {
      if (jump && Math.abs(jump.top - paper.scrollTop) < 1) return mark(jump.scene);
      jump = null;
      const y = paper.getBoundingClientRect().top + 48;
      let lo = 0, hi = headings.length;
      while (lo < hi) {
        const mid = (lo + hi) >>> 1;
        if (headings[mid].getBoundingClientRect().top <= y) lo = mid + 1;
        else hi = mid;
      }
      mark(scenes[lo-1] || null);
    } else mark(sceneAt(scenes, area.selectionStart));
  }
  function build() {
    clearTimeout(timer);
    indexed = area.value;
    scenes = scriptScenes(indexed);
    current = undefined;
    total.textContent = String(scenes.length);
    const list = document.createDocumentFragment();
    for (const scene of scenes) {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.spScene = scene.index;
      button.textContent = scene.title;
      list.append(button);
    }
    if (!scenes.length) list.append('用「1-1 港口 日 外」「第一场 灯塔」或「## 」开头，便可在此跳转。');
    index.replaceChildren(list);
    sync();
  }
  function reveal(line) {
    paper.scrollTop += line.getBoundingClientRect().top - paper.getBoundingClientRect().top - 18;
  }
  function resume(forRewrite = false) {
    if (paper.hidden) return;
    sync();
    const selection = paperSelection(paper);
    const position = current?.start ?? 0;
    const moved = jump || Math.abs(paper.scrollTop - initialTop) > 1;
    editing();
    if (indexed !== area.value) return;
    if (selection) selectRange(area, ...selection);
    else if (forRewrite || moved) selectRange(area, position, position);
  }
  function editing() {
    if (paper.hidden) return;
    paper.hidden = true;
    area.hidden = false;
    headings = [];
    paper.replaceChildren();
    toggle.setAttribute('aria-pressed', 'false');
    toggle.querySelector('span').textContent = '排版阅读';
    sync();
  }
  toggle.onclick = () => {
    if (!paper.hidden) {
      resume();
      area.focus({preventScroll:true});
      return;
    }
    if (indexed !== area.value) build();
    headings = typeset(paper, indexed, scenes);
    const at = sceneAt(scenes, area.selectionStart);
    area.hidden = true;
    paper.hidden = false;
    toggle.setAttribute('aria-pressed', 'true');
    toggle.querySelector('span').textContent = '返回编辑';
    paper.scrollTop = 0;
    if (at) reveal(headings[at.index]);
    jump = null;
    initialTop = paper.scrollTop;
    paper.focus({preventScroll:true});
    sync();
  };
  index.onclick = e => {
    const button = e.target.closest('[data-sp-scene]');
    if (!button) return;
    if (indexed !== area.value) return build();
    const scene = scenes[Number(button.dataset.spScene)];
    returnToText();
    if (paper.hidden) {
      selectRange(area, scene.start, scene.start);
      mark(scene);
    } else {
      reveal(headings[scene.index]);
      jump = { scene, top:paper.scrollTop };
      paper.scrollIntoView({block:'nearest'});
      mark(scene);
    }
  };
  select.onclick = () => {
    if (indexed !== area.value) return build();
    const scene = paper.hidden ? sceneAt(scenes, area.selectionStart) : current;
    if (!scene) return;
    returnToText();
    editing();
    selectRange(area, scene.start, scene.end);
  };
  paper.onclick = e => {
    if (!window.getSelection()?.isCollapsed) return;
    const line = e.target.closest('[data-offset]');
    if (!line) return;
    const from = Number(line.dataset.offset);
    editing();
    selectRange(area, from, from + line.textContent.length);
  };
  paper.title = '点按一行返回编辑，也可拖选正文后点 AI 改编';
  paper.addEventListener('scroll', () => {
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(sync);
  });
  for (const type of ['select','selectionchange','keyup','pointerup']) area.addEventListener(type, sync);
  area.addEventListener('input', () => {
    editing();
    clearTimeout(timer);
    timer = setTimeout(build, 200);
  });
  root.querySelector('#doc-ai')?.addEventListener('click', () => resume(true), { capture:true });
  for (const button of root.querySelectorAll('[data-use-excerpt], [data-np-find], [data-read-diff]')) {
    button.addEventListener('click', editing, { capture:true });
  }
  area.addEventListener('reveal-range', editing);
  build();
  return () => { clearTimeout(timer); cancelAnimationFrame(frame); };
}
