/** 工作台的引用卡片与对外复制文案共用一份镜头上下文。只读取本镜已保存的绑定。 */
import { assetKindLabel } from './enums.js';

const PROJECT_STYLES = { '2d': '2D 赛璐璐', '25d': '2.5D 半写实厚涂', '3d': '3D 国漫 CG' };

export function shotContext({ setting, refs = {} }, project) {
  const explicit = setting.style?.trim();
  const style = explicit || PROJECT_STYLES[project?.art_style] || '';
  const assets = refs.assets || [];
  const names = new Map(assets.map((a) => [a.id, a.name]));
  const variants = (refs.variants || []).map((v) => ({
    ...v, parent_name: v.parent_name || names.get(v.asset_id) || '',
  }));
  return {
    setting, style, styleSource: explicit ? '镜头设定' : '项目默认',
    assets, variants,
    missing: [
      ...(refs.missing_assets || []).map((id) => `资产 #${id}`),
      ...(refs.missing_variants || []).map((id) => `形态 #${id}`),
    ],
  };
}

export function videoPrompt({ setting: s, style, assets, variants }) {
  const specs = [
    s.aspect && `画面比例 ${s.aspect}`,
    s.duration && `时长约 ${s.duration} 秒`,
    s.shot_size && `景别 ${s.shot_size}`,
    s.camera_move && `运镜 ${s.camera_move}`,
    style && `画风 ${style}`,
  ].filter(Boolean);
  const describe = (name, text) => [name, text?.trim()].filter(Boolean).join(' · ');
  const references = [
    ...assets.map((a) => describe(`${assetKindLabel(a.kind)}「${a.name}」`, a.consistency_prompt)),
    ...variants.map((v) => describe(`${v.parent_name}形态「${v.name}」`, v.prompt)),
  ];
  return [
    specs.length && `【镜头规格】${specs.join(' · ')}`,
    s.summary && `【剧情与动作】${s.summary}`,
    s.prompt && `【画面】${s.prompt}`,
    references.length && `【画面设定】\n${references.join('\n')}`,
    s.negative_prompt && `【避免出现】${s.negative_prompt}`,
  ].filter(Boolean).join('\n');
}
