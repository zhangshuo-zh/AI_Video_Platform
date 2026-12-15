// 同屏的候选共享一个选择器。目标保存在各自按钮上，不把资产全集复制进每张卡。
export function bindMergePicker(list, assets, kind) {
  const choices = assets.filter((a) => a.kind === kind).map((a) => ({
    id: a.id,
    label: a.name + (a.project_id === null ? ' · 全局' : '') + ' #' + a.id,
    search: [a.name, ...(Array.isArray(a.aliases) ? a.aliases : [])].join('\n').toLowerCase(),
  }));
  let picker;
  list.addEventListener('click', (event) => {
    const button = event.target.closest('[data-ex-target]');
    if (!button) return;
    const toggle = picker?.previousElementSibling === button;
    picker?.remove();
    if (toggle) return;
    picker = document.createElement('div');
    picker.className = 'row u-wrap u-gap-6';
    picker.innerHTML = `
      <input type="search" class="ctl sm" placeholder="搜索名称或别名" aria-label="搜索合并目标">
      <select class="ctl sm" aria-label="同类资产"></select>
      <button type="button" class="btn xs">上一页</button>
      <span class="t-desc"></span>
      <button type="button" class="btn xs">下一页</button>`;
    button.after(picker);
    const [input, select, prev, count, next] = picker.children;
    let filtered = choices;
    let page = 0;
    const paint = () => {
      const start = page * 50;
      select.replaceChildren(new Option(filtered.length ? '选择合并目标' : '没有匹配的资产', ''));
      for (const a of filtered.slice(start, start + 50)) select.add(new Option(a.label, a.id));
      prev.disabled = page === 0;
      next.disabled = start + 50 >= filtered.length;
      count.textContent = (page + 1) + ' / ' + Math.max(1, Math.ceil(filtered.length / 50));
    };
    input.oninput = () => {
      const query = input.value.trim().toLowerCase();
      filtered = choices.filter((a) => a.search.includes(query));
      page = 0;
      paint();
    };
    prev.onclick = () => { page--; paint(); };
    next.onclick = () => { page++; paint(); };
    select.onchange = () => {
      if (!select.value) return;
      button.value = select.value;
      button.textContent = select.selectedOptions[0].text;
      picker.remove();
      button.focus();
    };
    paint();
    input.focus();
  });
}
