/** 无合并表头的业务清单在窄屏按行阅读。表头是字段名的唯一来源，保留原按钮和表格语义。 */
export function mountRecordLists(root, signal) {
  const tables = [...root.querySelectorAll('table[data-records]')];
  if (!tables.length) return;
  const compact = matchMedia('(max-width: 860px)');
  let observer;
  const prepare = table => {
    const head = table.tHead?.rows[0];
    if (!head) return;
    const headers = () => [...head.cells].filter(c => !c.hidden).map(c => c.textContent.trim());
    let names = headers();
    table.setAttribute('role', 'table');
    table.tHead.setAttribute('role', 'rowgroup');
    head.setAttribute('role','row');
    for (const th of head.cells) th.setAttribute('role','columnheader');
    const fill = row => {
      if (!row.cells || row.cells.length !== names.length) return;
      row.setAttribute('role','row');
      for (const [i, cell] of [...row.cells].entries()) {
        const label = names[i];
        // 标题、操作和没有表头的选择列已有可见语义。
        if (i && label && label !== '操作') cell.dataset.recordLabel = label;
        else delete cell.dataset.recordLabel;
        cell.setAttribute('role','cell');
      }
    };
    for (const body of table.tBodies) {
      body.setAttribute('role','rowgroup');
      for (const row of body.rows) fill(row);
      // 翻页、局部轮询只看新增行，忽略格内的计时、进度和播放器变化。
      const rows = new MutationObserver(records => {
        // 队列进入、退出批选时会在同一轮绘制中增删第一列。
        names = headers();
        for (const change of records) for (const row of change.addedNodes) fill(row);
      });
      rows.observe(body,{childList:true});
      observer.push(rows);
    }
  };
  const stop = () => { observer?.forEach(watch => watch.disconnect()); observer = null; };
  const sync = () => {
    stop();
    if (!compact.matches) return;
    observer = [];
    for (const table of tables) prepare(table);
  };
  compact.addEventListener('change',sync,{signal});
  signal.addEventListener('abort',stop,{once:true});
  sync();
}
