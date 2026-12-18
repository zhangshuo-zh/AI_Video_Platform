/** 设计方案按镜头 ID 保留，格号始终是从左到右、从上到下的零基序号。 */
export function initialPlan(shots, saved, shotIds) {
  const previous = new Map(saved.targets.map(t => [t.shot_id, t]));
  const pick = shotIds.length ? new Set(shotIds) : previous;
  const selected = (pick.size ? shots.filter(s => pick.has(s.id)) : shots.slice(0, 4)).slice(0, 16);
  // 删掉其中一镜或只打开原设计的子集时，保留原来的空格，避免后续镜头错位。
  const resume = saved.version && selected.every(s => previous.has(s.id));
  const columns = resume ? saved.columns : Math.max(2, Math.ceil(Math.sqrt(selected.length)));
  const rows = resume ? saved.rows : Math.max(2, Math.ceil(selected.length / columns));
  const targets = selected.map((s, i) => ({
    shot_id: s.id, expected_revision: s.revision, seq: s.seq,
    cell: resume ? previous.get(s.id).cell : i, direction: previous.get(s.id)?.direction || '', replace: false,
  }));
  const stale = previous.size && (!resume || selected.length !== previous.size || targets.some(t => {
    const prior = previous.get(t.shot_id);
    return prior.seq !== t.seq || prior.expected_revision !== t.expected_revision;
  }));
  return { plan: { version: saved.version, guide: saved.guide || '', inset: saved.inset || 0,
    inset_y: saved.inset_y ?? saved.inset ?? 0, rows, columns, targets }, stale };
}

export function boardPrompt(plan, shots, assets) {
  const lines = [
    `绘制单张 ${plan.columns} 列 × ${plan.rows} 行的等大关键帧图板。逐格紧邻铺满，不要边框、格线、编号、文字或水印。`,
    '同一角色的五官、发型和服饰保持一致。核对道具形状、尺度、握持手、场景方位与光源。按镜号衔接动作，每格只画该镜头的起始瞬间。',
    plan.guide.trim(),
  ];
  const ordered = [...plan.targets].sort((a, b) => a.cell - b.cell);
  const linked = new Set(ordered.flatMap(t => shots.get(t.shot_id).asset_ids));
  for (const id of linked) {
    const asset = assets.get(id);
    if (asset) lines.push(`${asset.kind_label} · ${asset.name}　${(asset.consistency_prompt || asset.summary || '').trim()}`);
  }
  for (let i = 0; i < plan.rows * plan.columns; i++) {
    const target = ordered.find(t => t.cell === i);
    const pos = `第 ${Math.floor(i / plan.columns) + 1} 行第 ${i % plan.columns + 1} 列`;
    if (!target) {
      lines.push(`${pos}留空。`);
      continue;
    }
    const s = shots.get(target.shot_id);
    const refs = s.asset_ids.map(id => assets.get(id)?.name);
    const info = [s.shot_size, s.camera_move, s.aspect, s.style, ...refs, ...Object.values(s.variant_labels || {}),
      s.summary || s.prompt, target.direction.trim()].filter(Boolean);
    lines.push(`${pos} · 第 ${s.seq} 镜　${info.join('，')}`);
  }
  return lines.filter(Boolean).join('\n');
}

export function previewTile(canvas, image, { columns, rows, inset, inset_y }, cell) {
  const row = Math.floor(cell / columns), col = cell % columns;
  const w = Math.floor(image.naturalWidth / columns), h = Math.floor(image.naturalHeight / rows);
  const x = col * w + inset, y = row * h + inset_y;
  const width = w - 2 * inset, height = h - 2 * inset_y;
  if (width < 32 || height < 32) return null;
  const scale = Math.min(1, 640 / width, 480 / height);
  canvas.width = Math.max(1, Math.round(width * scale));
  canvas.height = Math.max(1, Math.round(height * scale));
  canvas.getContext('2d').drawImage(image, x, y, width, height, 0, 0, canvas.width, canvas.height);
  return `${width} × ${height}`;
}
