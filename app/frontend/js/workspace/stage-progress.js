/** 全项目进度单位和空状态共用服务端阶段口径，不对各集百分比求平均。 */
export const labels = {
  script:     ['集', '已有原稿', '暂无分集', '打开创作中心'],
  parse:      ['条', '已处置候选', '暂无候选', '查看提取'],
  assets:     ['项', '引用资产就绪', '暂无引用', '打开资产库'],
  storyboard: ['镜', '分镜资料齐全', '暂无分镜', '编辑分镜'],
  video:      ['镜', '当前视频可用', '暂无分镜', '去生成'],
  audio:      ['条', '音频就绪', '未登记音频', '制作音频'],
  review:     ['镜', '审核通过', '暂无可审镜头', '去审核'],
  compose:    ['集', '已合成', '暂无分集', '去合成'],
  deliver:    ['集', '目标版已签', '暂无分集', '进入交付中心'],
};

export function progressPercent({ done, total }) {
  return total > 0 ? Math.max(0, Math.min(100, 100 * done / total)) : 0;
}

export function progressTrack(progress) {
  return `<span class="pc-bar" aria-hidden="true"><i style="width:${progressPercent(progress)}%"></i></span>`;
}

export function fraction(stage, key) {
  const [unit, , empty] = labels[key];
  return stage?.total ? `${stage.done} / ${stage.total} ${unit}` : empty;
}

export function projectStages(data) {
  return Object.fromEntries((data?.project_stages || []).map(stage => [stage.key, stage]));
}
