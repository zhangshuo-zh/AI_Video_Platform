/** 列表、详情和上传共用的参考图槽位定义与匹配规则。 */
export const MIN_SHORT_SIDE = 512;
export const PROP_USE_STATE_SLOT = {
  key: '展开状态', // 兼容原有图片与作业的用途码。
  label: '使用状态（可选）',
  spec: '1:1 · ≥768px',
  ratio: 1,
  minPx: 768,
  hint: '展示设定中明确存在的外观变化',
  optional: true,
};

export const SLOT_DEFS = {
  character: [
    { key: '面部特写', label: '面部特写（封面）', spec: '1:1 · ≥1024px', ratio: 1, minPx: 1024, hint: '默认头像封面，保五官、发饰与眼神不崩', isCover: true },
    { key: '封面定妆', label: '正面定妆照', spec: '3:4 · ≥1024px', ratio: 3 / 4, minPx: 1024, hint: '角色全身正面造型与镜头首帧基准' },
    { key: '侧面90°', label: '侧面 90°', spec: '3:4 · ≥768px', ratio: 3 / 4, minPx: 768, hint: '严格 90° 纯侧面全身照，补全人物侧面轮廓' },
    { key: '背面180°', aliases: ['背面细节'], label: '背面 180°', spec: '3:4 · ≥768px', ratio: 3 / 4, minPx: 768, hint: '严格 180° 背面全身照，补全人物背部服饰与发型' },
  ],
  scene: [
    { key: '全景定调', label: '全景定调（封面）', spec: '16:9 · ≥1280px', ratio: 16 / 9, minPx: 1280, hint: '场景构图与氛围总基准', isCover: true },
    { key: '机位结构', label: '机位 / 结构视角', spec: '16:9 · ≥1024px', ratio: 16 / 9, minPx: 1024, hint: '多角度空间关系参考' },
    { key: '光影时段', label: '光影 / 时段变体', spec: '16:9 · ≥1024px', ratio: 16 / 9, minPx: 1024, hint: '日夜或关键灯光状态' },
    { key: '材质细节', label: '局部材质 / 陈设', spec: '1:1 · ≥768px', ratio: 1, minPx: 768, hint: '建筑材质与陈设特写' },
  ],
  prop: [
    { key: '正面全貌', label: '正面全貌（封面）', spec: '1:1 · ≥1024px', ratio: 1, minPx: 1024, hint: '道具完整造型与配色', isCover: true },
    { key: '材质细节', label: '材质 / 纹理特写', spec: '1:1 · ≥768px', ratio: 1, minPx: 768, hint: '铭文、材质反光细节' },
    { key: '比例对照', label: '持握 / 比例对照', spec: '4:3 · ≥768px', ratio: 4 / 3, minPx: 768, hint: '与手部或常规物体比例对照' },
    PROP_USE_STATE_SLOT,
  ],
};

export function slotsForKind(kind) {
  return SLOT_DEFS[kind] || SLOT_DEFS.prop;
}

/**
 * 对已加载参考图按槽位规范做自动检核：
 * - bad（红）：短边 < 512px，清晰度不足；
 * - warn（黄）：未达槽位推荐长边分辨率，或宽高比偏离槽位推荐比例超过 ±15%；
 * - ok（绿）：满足规格要求。
 */
export function evaluateReferenceImage(width, height, slot = null) {
  const shortSide = Math.min(width, height);
  const longSide = Math.max(width, height);
  if (shortSide < MIN_SHORT_SIDE) {
    return {
      level: 'bad',
      lowRes: true,
      ratioMismatch: false,
      reasons: [`短边 ${shortSide}px < ${MIN_SHORT_SIDE}px，清晰度不足，建议重传高清图或 AI 超分提清`],
    };
  }
  const reasons = [];
  let lowRes = false;
  let ratioMismatch = false;
  if (slot?.minPx && longSide < slot.minPx) {
    lowRes = true;
    reasons.push(`长边 ${longSide}px < 推荐 ${slot.minPx}px`);
  }
  if (slot?.ratio && height > 0) {
    const curRatio = width / height;
    const diff = Math.abs(curRatio / slot.ratio - 1);
    if (diff > 0.15) {
      ratioMismatch = true;
      const ratioLabel = (slot.spec || '').split('·')[0].trim() || '推荐比例';
      reasons.push(`比例偏离推荐 ${ratioLabel}`);
    }
  }
  if (reasons.length) {
    return { level: 'warn', lowRes, ratioMismatch, reasons };
  }
  return { level: 'ok', lowRes: false, ratioMismatch: false, reasons: [] };
}

/**
 * 按固定主槽位分配现有 ref_images，老图未匹配槽位时：
 * 若封面槽为空且首图无冲突用途，优先占位封面槽，其余收入 extra。
 */
export function assignReferenceSlots(kind, refImages = [], imagePurposes = {}) {
  const slots = slotsForKind(kind);
  const byKey = new Map(slots.map((s) => [s.key, null]));
  const usedPaths = new Set();

  const aliasMap = new Map();
  for (const s of slots) {
    for (const alias of (s.aliases || [])) {
      aliasMap.set(alias, s.key);
    }
  }

  for (const p of refImages) {
    const purpose = (imagePurposes?.[p] || '').trim();
    const targetKey = byKey.has(purpose) ? purpose : aliasMap.get(purpose);
    if (targetKey && !byKey.get(targetKey)) {
      byKey.set(targetKey, p);
      usedPaths.add(p);
    }
  }

  const coverSlot = slots[0];
  if (coverSlot && !byKey.get(coverSlot.key) && refImages.length) {
    const firstFree = refImages.find((p) => !usedPaths.has(p) && !(imagePurposes?.[p] || '').trim());
    if (firstFree) {
      byKey.set(coverSlot.key, firstFree);
      usedPaths.add(firstFree);
    }
  }

  const extra = refImages.filter((p) => !usedPaths.has(p));
  return {
    slots: slots.map((s) => ({ ...s, path: byKey.get(s.key) || null })),
    extra,
  };
}
