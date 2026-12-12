import { store } from '../store.js';
import { allComfyLoras, resolveComfyAutoLora } from '../comfyui.js';
import { PROP_USE_STATE_SLOT } from './asset-reference-slots.js';
import {
  PROP_FOLLOWUP_PROMPTS, SCENE_FOLLOWUP_PROMPTS, buildCharacterCloseupPrompt,
  buildCharacterSidePrompt, buildCharacterBackPrompt, characterComfySize, stripMultiViewClauses,
} from '../asset-slots.js';

export function englishPromptState({ consistency_prompt, consistency_prompt_en, consistency_prompt_en_source }) {
  if (!consistency_prompt_en) return 'empty';
  if (consistency_prompt_en_source === '') return 'manual';
  return consistency_prompt_en_source === consistency_prompt ? 'current' : 'stale';
}

export function buildPropUseStatePrompt(asset, variant = null) {
  return [
    'Show one isolated prop on a clean neutral background. Apply only the visual use-state change explicitly defined below. Preserve the existing silhouette, materials, ornamentation, and all parts unaffected by that change. Do not invent components or internal structures. If the design defines no visible use-state change, retain the existing appearance.',
    variant ? `Current form: ${variant.name}. ${variant.prompt || ''}`.trim() : '',
    asset.summary ? `Prop function: ${asset.summary}` : '',
    asset.consistency_prompt ? `Prop design: ${asset.consistency_prompt}` : '',
  ].filter(Boolean).join('\n');
}

// 预览和提交都从当次表单与最新探测数据构造计划。
export function planAssetViews(payload, {
  root, a, tvModelSel, tvModeSel, tvCkptSel, tvLoraSel, tvInstSel, tvTplSel,
  leadSel, leadGroup, leadCkptSel, leadLoraSel, leadInstanceId, leadCheckpointData,
  checkpointData, cachedImgProfiles, resolveSmartComfyCheckpoint, estimateForImage,
}) {
  const picked = tvModelSel?.value.split('|');
  if (picked?.length !== 3) return null;
  const [execMode, providerCode, modelCode] = picked;
  const generationMode = tvModeSel?.value || 'quad';
  const isSet = generationMode !== 'single';
  const leadPicked = (isSet && leadSel && !leadGroup?.hidden && leadSel.value) ? leadSel.value.split('|') : null;
  const [leadExecMode, leadProviderCode, leadModelCode] = leadPicked?.length === 3 ? leadPicked : [execMode, providerCode, modelCode];
  const leadCkpt = (leadCkptSel && !leadCkptSel.disabled) ? leadCkptSel.value.trim() : '';
  const rawLeadLora = (leadProviderCode === 'comfyui' && leadLoraSel && !leadLoraSel.disabled) ? leadLoraSel.value : '';
  const planKind = payload.kind || a.kind || 'character';
  const tvStyle = store.current?.art_style || '2d';
  const chosenCheckpoint = (providerCode === 'comfyui' && tvCkptSel && !tvCkptSel.disabled)
    ? resolveSmartComfyCheckpoint(tvCkptSel.value) : '';
  const autoCkptLabel = (!chosenCheckpoint && tvCkptSel && !tvCkptSel.disabled)
    ? (tvCkptSel.selectedOptions[0]?.textContent || '')
    : '';
  const effCkptName = chosenCheckpoint || autoCkptLabel;
  const isKontext = providerCode === 'comfyui'
    && ((/flux/i.test(chosenCheckpoint) && /kontext/i.test(chosenCheckpoint))
      || (/flux/i.test(autoCkptLabel) && /kontext/i.test(autoCkptLabel)));
  const canUseLora = providerCode === 'comfyui' && (isKontext || /flux[-_.]?2[-_.]?klein/i.test(effCkptName));
  const rawLora = (canUseLora && tvLoraSel && !tvLoraSel.disabled) ? tvLoraSel.value : '';
  const chosenLora = resolveComfyAutoLora(rawLora, {
    kind: planKind,
    artStyle: tvStyle,
    checkpoint: effCkptName,
    installedLoras: allComfyLoras(checkpointData),
    lorasProbed: Boolean(checkpointData?.ok && checkpointData?.loras_probed),
  });
  const leadLora = leadProviderCode === 'comfyui'
    ? resolveComfyAutoLora(rawLeadLora, {
      kind: planKind,
      artStyle: tvStyle,
      checkpoint: leadCkpt || effCkptName,
      installedLoras: allComfyLoras(leadCheckpointData),
      lorasProbed: Boolean(leadCheckpointData?.ok && leadCheckpointData?.loras_probed),
    })
    : '';
  const isHybrid = Boolean(leadPicked?.length === 3 && (leadSel.value !== tvModelSel.value
    || (leadProviderCode === 'comfyui' && (leadCkpt !== chosenCheckpoint || leadLora !== chosenLora))));
  const coreDesc = payload.consistency_prompt || payload.summary || payload.name;
  const isLocalImg = (isHybrid ? leadExecMode : execMode) === 'local';
  const englishState = englishPromptState(payload);
  const hasFreshEn = englishState === 'current' || englishState === 'manual';
  const enCore = hasFreshEn ? payload.consistency_prompt_en : coreDesc;
  const isMflux = providerCode === 'mflux';

  const buildSlotPrompt = (enPrefix, zhPrefix, sourceText = null) => {
    const enText = sourceText ?? enCore;
    const rawText = sourceText ?? coreDesc;
    if (isLocalImg && hasFreshEn) return `${enPrefix}, ${enText}`.slice(0, 3800);
    if (isLocalImg) return `${enPrefix}, ${rawText}`.slice(0, 3800);
    return `${zhPrefix}${rawText}`.slice(0, 3800);
  };
  const stripFacialTraits = (text) => String(text || '')
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter((s) => s && !/\b(face|eyes?|brows?|eyebrows?|nose|mouth|smile|smiling|expression|looking at viewer|gaze|pupils?|lips)\b/i.test(s)
      && !/(五官|眼神|微笑|表情|面向镜头|眉毛|眼睛|鼻|嘴)/.test(s))
    .join(', ');
  const backEnCore = stripFacialTraits(enCore) || enCore;
  const backCoreDesc = stripFacialTraits(coreDesc) || coreDesc;
  const genreKey = store.current?.genre_style || 'anime_fantasy';
  const styleNotes = (store.current?.style_notes || '').trim();
  const isNon2D = tvStyle === '25d' || tvStyle === '3d';
  const wantsYouth = genreKey === 'cute_comedy'
    || /(幼年|童年|萝莉|正太|Q版|二头身|chibi|loli|shota|child|toddler|kid)/i.test(`${coreDesc} ${enCore}`);
  const genderText = `${coreDesc} ${enCore} ${payload.summary || ''}`;
  const isFemale = /(女性|女子|女修|少女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderText)
    && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderText);
  const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderText);
  const genderAnchorEn = isMale ? '1boy, male focus, masculine jawline, flat chest, ' : (isFemale ? '1girl, female focus, ' : '');
  const genderPronoun = isMale ? 'his' : (isFemale ? 'her' : 'their');
  const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
  const negGender = isMale
    ? ', 1girl, female, woman, girl, feminine face, breasts, cleavage, skirt, lipstick, heavy eyelashes'
    : (isFemale ? ', 1boy, male, man, beard, mustache' : '');
  const isScenePlan = planKind === 'scene';
  const isPropPlan = planKind === 'prop';
  const negAntiChibi = isNon2D && !wantsYouth && planKind === 'character'
    ? ', chibi, loli, shota, child, toddler, kid, baby face, big head, oversized eyes, super deformed, Q-version, cute cartoon, doll, nendoroid, 2-head-tall, 2d, cel-shaded, lineart'
    : (isNon2D && planKind !== 'character' ? ', 2d, cel-shaded, lineart, anime sketch' : '');
  const negCommon = isScenePlan
    ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, human, crowd, portrait${negAntiChibi}`
    : (isPropPlan
      ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, hands, holding${negAntiChibi}`
      : `lowres, bad anatomy, bad hands, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text${negAntiChibi}${negGender}`);
  const negSingle = `${negCommon}, multiple views, character sheet, grid, collage, comic, small portraits, insets, border, split screen, high angle, top-down view, two people, two figures, 2girls, 2boys, multiple people, duplicate, clone, back view, side view`;
  const negThreeView = `${negCommon}, (four views, 4 views, four figures, 4 figures, duplicate view, 2 front views:1.4), 5 views, 6 views, 4koma, comic, crowded, overlapping, floating heads, insets, close-up bubble, high angle, top-down view, bird's eye view`;
  const negBackOnly = `${negSingle}, face, eyes, nose, mouth, smile, looking at viewer, looking back, over shoulder, profile, side view, portrait, palms facing viewer, front-facing hands, front torso, front collar`;

  const GENRE_EN = {
    xianxia: 'Chinese xianxia cultivation world, delicate East Asian facial features, graceful ancient Taoist robes and jade ornaments',
    guofeng_wuxia: 'Chinese wuxia martial arts world, delicate East Asian facial features, traditional hanfu attire',
    anime_fantasy: 'anime fantasy world, refined anime character aesthetics',
    urban_romance: 'modern East Asian urban setting, refined contemporary fashion',
    cyberpunk: 'futuristic cyberpunk sci-fi world, techwear and subtle cybernetic accents',
    apocalypse: 'post-apocalyptic survival world, weathered tactical gear',
    western_fantasy: 'Western high fantasy and steampunk world, sculpted European features, ornate leather armor',
    cute_comedy: 'charming lighthearted slice-of-life comedy aesthetic, expressive eyes',
  };
  const GENRE_SCENE_EN = {
    xianxia: 'Chinese xianxia cultivation world, traditional ancient wooden architecture, misty mountains and stone courtyards',
    guofeng_wuxia: 'Chinese wuxia world, classical ink-and-timber architecture, atmospheric waterways and stone streets',
    anime_fantasy: 'anime fantasy world, richly detailed environmental concept art',
    urban_romance: 'modern East Asian urban architecture, realistic streetscape and interior lighting',
    cyberpunk: 'futuristic cyberpunk sci-fi cityscape, neon reflections and industrial architecture',
    apocalypse: 'post-apocalyptic ruined world, weathered concrete and overgrown structures',
    western_fantasy: 'Western high fantasy and steampunk architecture, stone castles and brass mechanisms',
    cute_comedy: 'warm cozy slice-of-life background art, clean sunlit neighborhood',
  };
  const GENRE_PROP_EN = {
    xianxia: 'Chinese xianxia cultivation artifact, ornate bronze jade and carved wood craftsmanship',
    guofeng_wuxia: 'Chinese wuxia traditional craftsmanship, lacquered wood forged iron and bamboo',
    anime_fantasy: 'anime fantasy prop design, clean silhouette and fine material details',
    urban_romance: 'modern everyday object design, clean industrial materials',
    cyberpunk: 'futuristic cyberpunk gadget design, matte alloy and glowing holographic accents',
    apocalypse: 'post-apocalyptic improvised gear, worn metal leather and scratches',
    western_fantasy: 'Western fantasy and steampunk artifact, brass gears etched leather and crystal',
    cute_comedy: 'charming stylized everyday prop, rounded shapes and clean pastel materials',
  };
  const GENRE_ZH = {
    xianxia: '东方仙侠修真画风（东亚清雅美型骨相、道袍玉饰），',
    guofeng_wuxia: '国风武侠古韵（东亚骨相、汉服劲装），',
    anime_fantasy: '日系奇幻画风，',
    urban_romance: '现代都市画风，',
    cyberpunk: '赛博朋克科幻画风，',
    apocalypse: '末世废土画风，',
    western_fantasy: '欧美奇幻蒸汽朋克画风，',
    cute_comedy: '萌系治愈日常画风，',
  };
  const GENRE_CONCEPT_ZH = {
    xianxia: '东方仙侠修真画风，',
    guofeng_wuxia: '国风武侠古韵画风，',
    anime_fantasy: '日系奇幻画风，',
    urban_romance: '现代都市画风，',
    cyberpunk: '赛博朋克科幻画风，',
    apocalypse: '末世废土画风，',
    western_fantasy: '欧美奇幻蒸汽朋克画风，',
    cute_comedy: '萌系治愈日常画风，',
  };
  const genreEn = (isScenePlan ? GENRE_SCENE_EN : (isPropPlan ? GENRE_PROP_EN : GENRE_EN))[genreKey]
    || (isScenePlan ? GENRE_SCENE_EN.anime_fantasy : (isPropPlan ? GENRE_PROP_EN.anime_fantasy : GENRE_EN.anime_fantasy));
  const genreZh = (planKind === 'character' ? GENRE_ZH : GENRE_CONCEPT_ZH)[genreKey] || '';
  const strip2DStyle = (text) => String(text || '')
    .split(/[,，]/)
    .map((s) => s.trim())
    .filter((s) => s && !/\b(cel[- ]?shad(?:ed|ing)|flat colors?|lineart|clean crisp lineart|2d|anime style)\b/i.test(s)
      && !/(赛璐璐|平涂|线稿)/.test(s))
    .join(', ');
  const chosenInstanceId = (providerCode === 'comfyui' && tvInstSel?.value)
    ? Number(tvInstSel.value)
    : null;
  const isRefCapableComfy = providerCode === 'comfyui'
    && (isKontext || /flux[-_.]?[23][-_.]?(?:image[-_.]?)?klein|qwen[-_]?image[-_.]?2[._]?1/i.test(effCkptName));
  const matureEn = wantsYouth ? '' : 'adult, slender 1:7.5 head-to-body ratio, ';
  const styleEn = isScenePlan
    ? (tvStyle === '3d'
      ? `masterpiece, 3D donghua CG environment render, ${genreEn}, Unreal Engine 5, volumetric lighting, realistic textures, no lineart, quiet uninhabited empty environment`
      : (tvStyle === '25d'
        ? `masterpiece, 2.5D semi-realistic painted environment concept art, ${genreEn}, rich dimensional lighting, no crisp lineart, quiet uninhabited empty environment`
        : `masterpiece, best quality, 2D anime cel-shaded background art, ${genreEn}, clean environmental layout, quiet uninhabited empty environment`))
    : (isPropPlan
      ? (tvStyle === '3d'
        ? `masterpiece, 3D donghua CG prop render, ${genreEn}, Unreal Engine 5, studio lighting, clean PBR materials, no lineart, isolated still life object`
        : (tvStyle === '25d'
          ? `masterpiece, 2.5D semi-realistic painted prop concept art, ${genreEn}, studio lighting, no crisp lineart, isolated still life object`
          : `masterpiece, best quality, 2D anime cel-shaded prop design sheet, ${genreEn}, clean lineart, isolated still life object`))
      : (isKontext && isNon2D
        ? `${genderAnchorEn}masterpiece, modern 3D digital character art, ${genreEn}, ${matureEn}subsurface scattering, soft rim lighting, eye-level camera, no lineart`
        : (tvStyle === '3d'
          ? `${genderAnchorEn}masterpiece, 3D donghua CG render, ${genreEn}, ${matureEn}Unreal Engine 5, subsurface scattering, volumetric rim lighting, eye-level camera, no lineart`
          : (tvStyle === '25d'
            ? `${genderAnchorEn}masterpiece, 2.5D semi-realistic thick-paint illustration, ${genreEn}, ${matureEn}soft dimensional shading, eye-level camera, no crisp lineart`
            : `${genderAnchorEn}masterpiece, best quality, 2D anime cel-shaded illustration, ${genreEn}, consistent anime character design`))));
  const styleZh = planKind === 'character'
    ? `${tvStyle === '3d'
      ? `高端3D电影级CG渲染，${wantsYouth ? '' : '成年7.5头身写实比例，'}无线稿，次表面散射与体积光影，`
      : (tvStyle === '25d' ? `2.5D半写实厚涂立绘，${wantsYouth ? '' : '成年写实比例与立体明暗，'}` : '二次元日漫赛璐璐风格，')}${genreZh}${styleNotes ? `${styleNotes}，` : ''}`
    : `${tvStyle === '3d'
      ? '高端3D电影级CG渲染，无线稿，细腻表面材质与体积光影，'
      : (tvStyle === '25d' ? '2.5D半写实厚涂概念设定，立体光影与丰富材质笔触，' : '二次元日漫赛璐璐风格，清晰线稿，')}${genreZh}${styleNotes ? `${styleNotes}，` : ''}`;
  const anchorEnCore = isNon2D ? (strip2DStyle(enCore) || enCore) : enCore;
  const anchorCoreDesc = isNon2D ? (strip2DStyle(coreDesc) || coreDesc) : coreDesc;
  const anchorSource = isLocalImg && hasFreshEn ? anchorEnCore : anchorCoreDesc;
  const stripMultiViewHint = (text) => String(text || '')
    .replace(/[；;，,]?\s*(?:正面[、,，]?侧面[、,，]?背面|三视图)[^。；;]*[。；;]?/g, '')
    .trim();
  // 背面图要保留背部细节，只去掉「正侧背」整句；正面/特写图则连同单侧描述一并剔除，避免画出多视角并排。
  const singleAnchorSource = stripMultiViewClauses(stripMultiViewHint(anchorSource)) || stripMultiViewHint(anchorSource) || anchorSource;
  const negFullBody = `${negSingle}, cropped, half-body, upper body, waist-up, thigh-up, cowboy shot, cut off feet, cut off shoes, out of frame`;
  const sceneWideParams = isMflux
    ? { width: 1024, height: 576 }
    : { width: 1280, height: 720, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
  const sceneSqParams = isMflux
    ? { width: 768, height: 768 }
    : { width: 1024, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
  const propSqParams = isMflux
    ? { width: 768, height: 768 }
    : { width: 1024, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) };
  const specs = isScenePlan
    ? (isSet ? [
      {
        purpose: '全景定调',
        label: '全景定调',
        prompt: buildSlotPrompt(
          `${styleEn}, wide establishing shot, architectural perspective, full spatial layout and focal landmarks clearly visible, cinematic composition`,
          `${styleZh}【纯环境空镜全景定调，画面中严禁出现任何人物或分格拼图】宽画幅远景建立镜头，清晰交代空间层次、建筑风格、核心地标与整体光照氛围：`,
          singleAnchorSource,
        ),
        params: sceneWideParams,
      },
      {
        purpose: '机位结构',
        label: '机位结构',
        prompt: buildSlotPrompt(
          `${styleEn}, high-angle 45-degree diagonal bird's-eye aerial overview looking down across the courtyard, layered roofs, pathways and relative landmark positions consistent, NOT eye-level frontal framing`,
          `${styleZh}【纯环境空镜机位结构，无人物】高位 45 度斜向俯瞰航拍视角，清晰展示院落屋顶层次、石阶动线与前后景建筑相对位置，核心地标与材质完全保持一致：`,
          singleAnchorSource,
        ),
        params: providerCode === 'comfyui'
          ? { ...sceneWideParams, negative_prompt: `${negCommon}, eye-level view, ground-level straight-on view, identical framing, same camera angle, centered frontal gate` }
          : sceneWideParams,
      },
      {
        purpose: '光影时段',
        label: '光影时段',
        prompt: buildSlotPrompt(
          `${styleEn}, atmospheric lighting study, dramatic light direction, shadows and weather mood across the exact same architecture`,
          `${styleZh}【纯环境光影时段氛围图，无人物】同一场景结构下的光影方向、天气水汽、冷暖对比与空气透视表现：`,
          singleAnchorSource,
        ),
        params: sceneWideParams,
      },
      {
        purpose: '材质细节',
        label: '材质细节',
        prompt: buildSlotPrompt(
          `${styleEn}, close-up architectural and material detail shot, stone wood metal textures and signature props of the landmark`,
          `${styleZh}【纯环境材质与地标细节近景，无人物】聚焦核心地标、建筑构件、地面材质与常驻陈设的质感细节：`,
          singleAnchorSource,
        ),
        params: sceneSqParams,
      },
    ] : [
      {
        purpose: '全景定调',
        label: '全景定调',
        prompt: buildSlotPrompt(
          `${styleEn}, wide establishing shot, architectural perspective, full spatial layout and focal landmarks clearly visible, cinematic composition`,
          `${styleZh}【纯环境空镜全景定调，画面中严禁出现任何人物或分格拼图】宽画幅远景建立镜头，清晰交代空间层次、建筑风格、核心地标与整体光照氛围：`,
          singleAnchorSource,
        ),
        params: sceneWideParams,
      },
    ])
    : (isPropPlan
      ? (isSet ? [
        {
          purpose: '正面全貌',
          label: '正面全貌',
          prompt: buildSlotPrompt(
            `${styleEn}, single isolated prop object, centered three-quarter product view, pure solid white background`,
            `${styleZh}【单个独立道具正面全貌，无人物与手部，干净纯白背景】道具居中四分之三视角展示完整轮廓、比例与主材质：`,
            singleAnchorSource,
          ),
          params: propSqParams,
        },
        {
          purpose: '比例对照',
          label: '比例对照',
          prompt: buildSlotPrompt(
            `${styleEn}, prop turnaround sheet, front side and back orthographic views of the exact same single prop on clean white background`,
            `${styleZh}【同一道具多角度比例对照视图，无人物，纯白背景】展示该道具正面、侧面、背面比例与部件连接关系：`,
            singleAnchorSource,
          ),
          params: isMflux ? { width: 768, height: 576 } : { width: 1024, height: 768, ...(providerCode === 'comfyui' ? { negative_prompt: negCommon } : {}) },
        },
        {
          purpose: '材质细节',
          label: '材质细节',
          prompt: buildSlotPrompt(
            `${styleEn}, extreme 10x macro close-up of the existing prop surface, material grain and craftsmanship, tight crop, shallow depth of field, clean neutral background`,
            `${styleZh}【道具材质与工艺微距特写】聚焦已有表面质感、纹样与工艺，干净中性背景：`,
            singleAnchorSource,
          ),
          params: propSqParams,
        },
        ...(generationMode === 'with-state' ? [{
          purpose: PROP_USE_STATE_SLOT.key,
          label: '使用状态',
          prompt: `${buildPropUseStatePrompt(payload)}\n${styleEn}`,
          params: propSqParams,
        }] : []),
      ] : [
        {
          purpose: '正面全貌',
          label: '正面全貌',
          prompt: buildSlotPrompt(
            `${styleEn}, single isolated prop object, centered three-quarter product view, pure solid white background`,
            `${styleZh}【单个独立道具正面全貌，无人物与手部，干净纯白背景】道具居中四分之三视角展示完整轮廓、比例与主材质：`,
            singleAnchorSource,
          ),
          params: propSqParams,
        },
      ])
      : (isSet ? [
        {
          purpose: '封面定妆',
          label: '封面定妆',
          prompt: buildSlotPrompt(
            `${styleEn}, solo, strictly 1 person only, single full-length figure centered, head-to-toe full body from crown to footwear, standing feet and traditional boots/shoes clearly visible, front view, straight-on, standing pose, looking at viewer, pure solid white background, do not crop at waist or thighs, not two figures, no back view, no side view`,
            `${styleZh}【严格单人全身照，画面中只能出现1个人物，严禁多视角拼图或分格】角色正面全身立绘（从头顶发饰到双脚鞋履必须100%完整入镜，完整露出脚部与古风靴履/绣鞋，严禁半身或到大腿裁切），单人居中，站姿清晰，面向镜头，干净纯白无杂色背景，保持五官发型服装配色完全一致：`,
            singleAnchorSource,
          ),
          params: isMflux
            ? { width: 576, height: 768 }
            : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negFullBody } : {}) },
        },
        {
          purpose: '侧面90°',
          label: '侧面90°',
          prompt: buildSlotPrompt(
            `${styleEn}, solo, strictly 1 person only, single full-body figure in strict 90-degree side profile facing right, pure solid white background`,
            `${styleZh}【严格单人纯侧面全身图，画面中绝对只能出现1个人物】角色严格 90° 纯侧面全身站姿，朝向右侧，清晰展现侧颜轮廓与服饰侧面剪裁，干净纯白背景：`,
            singleAnchorSource,
          ),
          params: isMflux
            ? { width: 576, height: 768 }
            : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negSingle } : {}) },
        },
        {
          purpose: '面部特写',
          label: '面部特写',
          prompt: buildSlotPrompt(
            `${styleEn}, solo, close-up portrait, upper body, facing viewer, detailed face and eyes, simple white background, clean background`,
            `${styleZh}【严格单人近景特写，画面中绝对只能出现1个人物，严禁出现多角度并排或分格拼图】仅画胸部以上面部与半身特写，单人居中面向镜头，清晰展现五官、眼神、发饰与表情细节，干净纯白背景：`,
            singleAnchorSource,
          ),
          params: isMflux
            ? { width: 512, height: 512 }
            : { width: 768, height: 768, ...(providerCode === 'comfyui' ? { negative_prompt: `${negSingle}, full body` } : {}) },
        },
        {
          purpose: '背面180°',
          label: '背面180°',
          prompt: buildSlotPrompt(
            `${styleEn}, (from behind:1.4), (back view:1.4), solo, full body, facing away from viewer, looking away, back of head, showing back of hair and outfit, standing pose, simple white background, clean background`,
            `${styleZh}【严格单人纯背面全身图，画面中绝对只能出现1个人物，严禁出现多个人物、多张并排或九宫格】完全背对镜头不露脸，仅此1个全身背影居中站立，清晰展现后脑勺发型、背部服装剪裁与随身配饰细节，干净纯白背景：`,
            stripMultiViewHint(isLocalImg && hasFreshEn ? backEnCore : backCoreDesc) || (isLocalImg && hasFreshEn ? backEnCore : backCoreDesc),
          ),
          params: isMflux
            ? { width: 576, height: 768 }
            : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negBackOnly } : {}) },
        },
      ] : [
        {
          purpose: '封面定妆',
          label: '封面定妆',
          prompt: buildSlotPrompt(
            `${styleEn}, solo, strictly 1 person only, single full-length figure centered, head-to-toe full body from crown to footwear, standing feet and traditional boots/shoes clearly visible, front view, straight-on, standing pose, looking at viewer, pure solid white background, do not crop at waist or thighs`,
            `${styleZh}【严格单人全身照，画面中只能出现1个人物】角色正面全身立绘（从头顶发饰到双脚鞋履必须100%完整入镜），单人居中站立面向镜头，干净纯白背景：`,
            singleAnchorSource,
          ),
          params: isMflux
            ? { width: 576, height: 768 }
            : { width: 768, height: 1024, ...(providerCode === 'comfyui' ? { negative_prompt: negFullBody } : {}) },
        },
      ]));

  const useQwenLeadPrompt = planKind === 'character' && isHybrid
    && leadProviderCode === 'comfyui' && /qwen[-_]?image/i.test(leadCkpt);
  if (useQwenLeadPrompt) {
    specs[0].prompt = `${styleZh}角色正面全身立绘，远景完整构图，从头顶发饰到双脚鞋履必须100%完整入镜，脚踏纯白地面、严禁半身或到大腿裁切，单人居中站立面向镜头，清晰展示东亚面容、指定发色发型、服装、古风靴履与配饰，纯白无杂色背景，无文字水印。角色设定：${anchorCoreDesc}`.slice(0, 3800);
  }

  const estimate = estimateForImage(execMode, providerCode, modelCode);
  const leadEstimate = isHybrid ? estimateForImage(leadExecMode, leadProviderCode, leadModelCode) : estimate;

  const chosenTpl = tvTplSel?.value
    ? cachedImgProfiles.find((p) => String(p.id) === tvTplSel.value)
    : null;
  const tplParams = (chosenTpl?.params && typeof chosenTpl.params === 'object') ? chosenTpl.params : {};
  const applyComfyLoraChoice = (params, runProv, activeLora, strength) => {
    if (runProv !== 'comfyui') return params;
    const next = { ...params };
    if (activeLora) {
      next.lora = activeLora;
      next.lora_strength = strength;
    } else {
      delete next.lora;
      delete next.lora_strength;
    }
    return next;
  };
  const buildFollowupList = (extraSpecs) => extraSpecs.map((sp) => ({
    purpose: sp.purpose,
    label: sp.label,
    prompt: isScenePlan
      ? (SCENE_FOLLOWUP_PROMPTS[sp.purpose] || SCENE_FOLLOWUP_PROMPTS['机位结构'])
      : (isPropPlan
        ? (PROP_FOLLOWUP_PROMPTS[sp.purpose] || sp.prompt)
        : (sp.purpose === '面部特写'
          ? buildCharacterCloseupPrompt(genderWord, true)
          : (sp.purpose === '侧面90°'
            ? buildCharacterSidePrompt(genderWord)
            : ((sp.purpose === '背面180°' || sp.purpose === '背面细节')
              ? buildCharacterBackPrompt(genderWord)
              : `Keep the exact same East Asian ${genderWord}character, outfit, hair, and accessories from the reference image; generate a wide 16:9 horizontal eye-level orthographic 3-view turnaround sheet with STRICTLY THREE (3) full-body figures ONLY (exact count = 3 figures side by side with generous wide empty white space separating each silhouette so sleeves and robes never touch or overlap, NEVER draw 4 figures, NEVER draw both left and right side profiles): [1] LEFT: straight-on front view facing camera; [2] CENTER: one single strict 90-degree side profile view facing right (body, nose, chest, and toes pointing strictly right, only one eye and one ear visible); [3] RIGHT: straight-on back view facing away with back of head visible; clean solid white background, do not use high-angle view`)))),
    params: applyComfyLoraChoice(
      {
        ...tplParams,
        ...sp.params,
        ...characterComfySize(planKind, chosenCheckpoint, sp.purpose),
        ...(chosenCheckpoint ? { checkpoint: chosenCheckpoint } : {}),
      },
      providerCode,
      chosenLora,
      0.55,
    ),
    execution_mode: execMode,
    provider_code: providerCode,
    model_code: modelCode,
    ...(chosenInstanceId ? { engine_instance_id: chosenInstanceId } : {}),
    estimate,
  }));
  const supportsRefFollowup = isRefCapableComfy || providerCode === 'volcengine' || providerCode === 'openai' || providerCode === 'gemini';
  const useTwoStage = isSet && (supportsRefFollowup || isHybrid);
  const followupSpecs = useTwoStage ? buildFollowupList(specs.slice(1)) : [];
  const submitSpecs = (useTwoStage ? specs.slice(0, 1) : specs).map((spec, idx) => {
    const useLead = isHybrid && idx === 0;
    const runMode = useLead ? leadExecMode : execMode;
    const runProv = useLead ? leadProviderCode : providerCode;
    const runMod = useLead ? leadModelCode : modelCode;
    const runEst = useLead ? leadEstimate : estimate;
    const runInst = runProv === 'comfyui' ? (useLead ? (leadInstanceId || chosenInstanceId) : chosenInstanceId) : null;
    const submitParams = useLead && runProv !== 'comfyui'
      ? (() => {
        const { negative_prompt: _dropNeg, ...rest } = spec.params || {};
        return runProv === 'draw_things' ? { ...spec.params } : rest;
      })()
      : applyComfyLoraChoice(
        {
          ...(useLead && leadCkpt && leadCkpt !== chosenCheckpoint ? {} : tplParams),
          ...spec.params,
          ...characterComfySize(planKind, useLead ? leadCkpt : chosenCheckpoint, spec.purpose),
          ...(runProv === 'comfyui' && (useLead ? leadCkpt : chosenCheckpoint) ? { checkpoint: useLead ? leadCkpt : chosenCheckpoint } : {}),
        },
        runProv,
        useLead ? leadLora : chosenLora,
        0.75,
      );
    return {
      ...spec,
      params: submitParams,
      execution_mode: runMode,
      provider_code: runProv,
      model_code: runMod,
      ...(runInst ? { engine_instance_id: runInst } : {}),
      estimate: runEst,
    };
  });
  return { isSet, isHybrid, submitSpecs, followupSpecs, templateName: chosenTpl?.name,
    promptSource: isLocalImg && hasFreshEn && !useQwenLeadPrompt
      ? (englishState === 'manual' ? '独立英文稿' : '当前中文的英文译稿') : '当前中文设定' };
}
