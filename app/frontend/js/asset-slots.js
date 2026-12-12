/**
 * 资产标准槽位、提示词模板与表情预设的唯一真源。
 * 供 `views/asset-batch-draw.js` 与 `views/asset-detail.js` 共用，避免两处入口分叉。
 */

export const EXPRESSION_PRESETS = [
  { key: 'smile', label: '自然微笑', zh: '嘴角明显上扬、眼角微弯的温柔闭口微笑（抿唇不露齿）', en: 'warm closed-mouth smile with clearly upturned mouth corners, gently raised cheeks, soft crinkling smiling eyes, relaxed cheerful gaze (lips softly closed, no teeth showing)', defaultOn: false },
  { key: 'calm', label: '平静', zh: '日常放松的平静神态，眉眼舒展、双唇自然微合', en: 'calm, peaceful relaxed expression with softly resting neutral lips, relaxed eyebrows, and steady serene gaze', defaultOn: false },
  { key: 'surprised', label: '惊讶', zh: '挑眉瞪眼、双唇明显微张的惊讶神态', en: 'wide-eyed shocked and surprised expression with raised eyebrows and clearly parted open lips', defaultOn: false },
  { key: 'shy', label: '害羞', zh: '脸颊与耳尖明显泛红、眼神害羞侧避的含蓄神态', en: 'noticeably shy blushing expression with rosy cheeks and red ear tips, eyes glancing bashfully aside, softly pressed lips', defaultOn: false },
  { key: 'serious', label: '认真', zh: '双眉紧蹙、目光锐利坚定的战斗/认真神态', en: 'intense focused combat expression with deeply furrowed angry brows, sharp narrowed determined eyes, and firm clenched jaw', defaultOn: false },
  { key: 'aggrieved', label: '委屈', zh: '眉梢下垂、眼眶湿润且明显嘟嘴的委屈神态', en: 'sad aggrieved expression with upturned inner eyebrows, glistening teary eyes, and noticeably pouting downturned lips', defaultOn: false },
];

export function stripMultiViewClauses(text) {
  // 一致性提示词结尾常带「正侧背面比例一致」「consistent … front side and back views」。
  // 单人全身图里这类子句会把模型引向「正面＋背面并排」；Z-Image 等低 CFG 模型还会忽略负面词，只能在正向提示词里剔除。
  const clauses = String(text || '').split(/([,，;；。])/);
  const kept = [];
  for (let i = 0; i < clauses.length; i += 2) {
    const body = clauses[i] || '';
    const sep = clauses[i + 1] || '';
    const enMulti = /\b(?:front|side)\b/i.test(body) && /\b(?:back|rear)\b/i.test(body)
      && /consistent|views?|proportion|across/i.test(body);
    const zhMulti = /正侧背|正[、/]侧[、/]背|前后|三视图|多视角|各视角|背面|侧面/.test(body);
    if (enMulti || zhMulti) continue;
    kept.push(body + sep);
  }
  return kept.join('').replace(/[,，;；、\s]+$/, '').trim();
}

export const SCENE_FOLLOWUP_PROMPTS = {
  '全景定调': 'Keep the exact same environment, architecture, focal landmarks, and atmosphere from the reference image; generate a wide establishing shot showing full spatial layout and architectural perspective, quiet uninhabited architectural environment',
  '机位结构': 'Dramatically relocate the camera far above and diagonally to the side (do NOT keep the ground-level eye-level frontal framing or centered symmetry of the reference image): render an elevated 45-degree high-angle bird\'s-eye aerial shot looking diagonally down over the exact same environment, architecture, structures, pathways, and focal landmarks from the reference image, clearly showing top-down spatial layout and relative positions, quiet uninhabited architectural environment',
  '光影时段': 'Relight the exact same architecture and environment from the reference image into a balanced golden twilight dusk atmosphere: warm low-angle sunlight breaking diagonally through mist, cool blue-slate shadow fill across the stone surfaces, gentle warm lanterns with volumetric light, and natural filmic color balance (avoid oversaturated orange or red cast), quiet uninhabited architectural environment',
  '材质细节': 'Zoom in tightly for a macro close-up still-life detail shot focusing strictly on the architectural surface textures, stone, wood, metal craftsmanship, floor materials, and signature environmental props from the reference image; shallow depth of field, tight framing, quiet uninhabited environment',
};

export const PROP_FOLLOWUP_PROMPTS = {
  '比例对照': 'Change layout from the single angled view in the reference image into a 3-view orthographic prop turnaround sheet (still life product render): arrange [1] LEFT straight-on front view, [2] CENTER strict side profile view, and [3] RIGHT straight-on back view side by side with a clean minimal scale reference bar on a pure solid white background, preserving the exact prop materials and markings',
  '材质细节': 'Extreme 10x macro close-up detail shot zooming tightly onto ONLY the surface engravings, clasp/hinge craftsmanship, patina, and material grain from the reference image (crop tightly so the full prop is NOT visible; shallow depth of field, still life macro photography on a clean neutral background)',
};

// 只覆盖已验证的独立角色槽位，不改变三视拼图、场景、道具及其他模型的尺寸。
export function characterComfySize(kind, checkpoint, purpose) {
  if (kind === 'character' && purpose === '封面定妆' && /krea[-_]?2[-_]turbo/i.test(checkpoint || '')) {
    return { width: 1152, height: 1536 };
  }
  if (kind !== 'character' || !/(?:^|[/\\])(?:z[-_]image[-_]bf16|flux[-_.]?2[-_.]?klein[-_.]?4b)\.safetensors$/i.test(checkpoint || '')) return {};
  if (purpose === '面部特写') return { width: 1024, height: 1024 };
  if (['封面定妆', '侧面90°', '背面180°', '背面细节'].includes(purpose)) return { width: 1152, height: 1536 };
  return {};
}

export function buildCharacterSidePrompt(genderWord = '', extraLower = '') {
  return `Keep the exact same East Asian ${genderWord}character, outfit, hair, hairpin, and accessories from the reference image${extraLower}; generate ONLY ONE single full-body figure (strictly 1 person, NOT multiple views, NOT a grid) in a strict 90-degree side profile view facing right (body, nose, chest, and toes pointing strictly right, only one eye and one ear visible), arms naturally at sides, clean solid white background`;
}

export function buildCharacterBackPrompt(genderWord = '', extraLower = '') {
  return `Keep the exact same ${genderWord}character, hair color, outfit, and accessories from the reference image${extraLower}; generate ONLY ONE single full-body figure (strictly 1 person, NOT multiple copies, NOT a grid) strictly from behind, facing away from viewer, back of head visible, no face visible, arms naturally at sides with back of hands facing viewer and thumbs pointing inward toward thighs, heels and back of robe visible, clean solid white background`;
}

export function buildCharacterCloseupPrompt(genderWord = '', tightCrop = true) {
  const frameRule = tightCrop
    ? 'framed tightly from upper chest/collarbone up with generous white headroom above top of hair and hairpin so the crown is never cropped; do NOT show waist, belt, skirt, censer, or hands; strictly 1 person, NOT multiple views'
    : 'generous white headroom above top of hair and hairpin so the crown is never cropped; strictly 1 person, NOT multiple views';
  return `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (${frameRule}) facing viewer on a clean solid white background`;
}
