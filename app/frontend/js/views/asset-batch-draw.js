/**
 * 资产中心 · 批量抽卡工作台弹窗。
 * 前端串行调用随机设定 + 落库建档（让后续角色自动触发视觉排重），
 * 随后立即提交服务端持久化生图批次（asset_generation_batch），关页也能继续在后台出图入槽。
 */
import { api } from '../api.js';
import { ASSET_KIND_LABELS } from '../enums.js';
import { escapeHtml } from '../util.js';
import { catalogQuote, imageEstimate, paramError, routeSpec, summarizeCharges } from '../model-submission.js';
import { attachEngineFilter } from '../engine-model-picker.js';
import {
  allComfyLoras,
  allComfyModels,
  loadComfyInstances,
  loadComfyCheckpoints,
  instanceOptionsMarkup,
  checkpointOptionsMarkup,
  loraOptionsMarkup,
  pickRecommendedComfyCheckpoint,
  resolveComfyAutoLora,
  rememberedInstanceId,
  rememberedCheckpoint,
  rememberedLora,
} from '../comfyui.js';

import {
  EXPRESSION_PRESETS,
  PROP_FOLLOWUP_PROMPTS,
  SCENE_FOLLOWUP_PROMPTS,
  buildCharacterBackPrompt,
  buildCharacterCloseupPrompt,
  buildCharacterSidePrompt,
  characterComfySize,
  stripMultiViewClauses,
} from '../asset-slots.js';


const GENRE_EN = {
  xianxia: 'Chinese xianxia cultivation world, delicate East Asian facial features, graceful ancient Taoist robes and jade ornaments',
  guofeng_wuxia: 'Chinese wuxia martial arts world, delicate East Asian facial features, traditional hanfu attire',
  anime_fantasy: 'Japanese anime fantasy world, detailed fantasy outfit',
  urban_romance: 'modern urban East Asian setting, contemporary fashion',
  cyberpunk: 'futuristic cyberpunk world, sleek techwear and subtle neon accents',
  apocalypse: 'post-apocalyptic wasteland world, weathered tactical survivor gear',
  western_fantasy: 'Western fantasy steampunk world, ornate medieval and Victorian attire',
  cute_comedy: 'charming stylized slice-of-life anime world, cozy casual outfit',
};

const GENRE_SCENE_EN = {
  xianxia: 'Chinese xianxia cultivation world, traditional ancient wooden architecture, misty mountains and stone courtyards',
  guofeng_wuxia: 'Chinese wuxia ancient setting, traditional timber buildings, stone alleys and atmospheric landscape',
  anime_fantasy: 'Japanese anime fantasy world, rich architectural scenery and atmospheric landscape',
  urban_romance: 'modern East Asian urban environment, contemporary architecture and street details',
  cyberpunk: 'futuristic cyberpunk metropolis, layered neon signage, wet asphalt and dense sci-fi architecture',
  apocalypse: 'post-apocalyptic wasteland landscape, weathered ruins and dramatic sky',
  western_fantasy: 'Western fantasy steampunk environment, stone castles, cobbled plazas and brass structures',
  cute_comedy: 'bright cozy everyday neighborhood setting, warm sunlight and charming details',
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

function parseModelVal(val) {
  const parts = String(val || '').split('|');
  if (parts.length !== 3) return null;
  return { execution_mode: parts[0], provider_code: parts[1], model_code: parts[2] };
}

function isRefCapableProvider(providerCode, ckptName) {
  if (providerCode === 'volcengine' || providerCode === 'openai' || providerCode === 'gemini') return true;
  if (providerCode !== 'comfyui') return false;
  return /kontext|flux[-_.]?[23][-_.]?(?:image[-_.]?)?klein|qwen[-_]?image[-_.]?2[._]?1/i.test(ckptName || '');
}

function applyComfyParams(base, providerCode, checkpoint, lora, loraStrength) {
  const next = { ...base };
  if (providerCode === 'comfyui') {
    if (checkpoint) next.checkpoint = checkpoint;
    if (lora) {
      next.lora = lora;
      next.lora_strength = loraStrength;
    } else {
      delete next.lora;
      delete next.lora_strength;
    }
  }
  return next;
}

function buildStepsForAsset({
  kind,
  draft,
  project,
  mode,
  imageOptions,
  mainModel,
  mainInstanceId,
  mainCheckpoint,
  mainRawLora,
  mainComfyData,
  leadModel,
  leadInstanceId,
  leadCheckpoint,
  leadRawLora,
  leadComfyData,
  exprs,
}) {
  const artStyle = project?.art_style || '2d';
  const genreKey = project?.genre_style || 'anime_fantasy';
  const isNon2D = artStyle === '25d' || artStyle === '3d';
  const rawEn = (draft.image_prompt_en || draft.consistency_prompt || '').trim();
  const rawZh = (draft.consistency_prompt || '').trim();
  const enCore = kind === 'character' ? (stripMultiViewClauses(rawEn) || rawEn) : rawEn;
  const zhCore = kind === 'character' ? (stripMultiViewClauses(rawZh) || rawZh) : rawZh;
  const isScene = kind === 'scene';
  const isProp = kind === 'prop';
  const isFull = mode === 'full';
  const isHybrid = Boolean(leadModel);

  const genderText = `${zhCore} ${enCore} ${draft.summary || ''}`;
  const isFemale = /(女性|女子|女修|少女|1girl|\bfemale\b|\bwoman\b|\bgirl\b)/i.test(genderText)
    && !/(男性|男子|男修|青年男|成年男|1boy|\bmale\b)/i.test(genderText);
  const isMale = !isFemale && /(男性|男子|男修|少年|青年男|成年男|男|1boy|\bmale\b|\bman\b|\bboy\b)/i.test(genderText);
  const genderWord = isMale ? 'male ' : (isFemale ? 'female ' : '');
  const genderAnchorEn = isMale ? '1boy, male focus, flat chest, ' : (isFemale ? '1girl, female focus, ' : '');

  const mainEffCkpt = mainModel.provider_code === 'comfyui' ? mainCheckpoint : '';
  const leadEffCkpt = isHybrid && leadModel.provider_code === 'comfyui' ? leadCheckpoint : mainEffCkpt;
  const mainLora = mainModel.provider_code === 'comfyui'
    ? resolveComfyAutoLora(mainRawLora, {
      checkpoint: mainEffCkpt, artStyle, kind, installedLoras: allComfyLoras(mainComfyData),
      lorasProbed: Boolean(mainComfyData?.ok && mainComfyData?.loras_probed),
    })
    : '';
  const leadLora = isHybrid && leadModel.provider_code === 'comfyui'
    ? resolveComfyAutoLora(leadRawLora, {
      checkpoint: leadEffCkpt, artStyle, kind, installedLoras: allComfyLoras(leadComfyData),
      lorasProbed: Boolean(leadComfyData?.ok && leadComfyData?.loras_probed),
    })
    : mainLora;

  const genreEn = (isScene ? GENRE_SCENE_EN : (isProp ? GENRE_PROP_EN : GENRE_EN))[genreKey]
    || (isScene ? GENRE_SCENE_EN.anime_fantasy : (isProp ? GENRE_PROP_EN.anime_fantasy : GENRE_EN.anime_fantasy));

  const styleEn = isScene
    ? (artStyle === '3d'
      ? `masterpiece, 3D donghua CG environment render, ${genreEn}, Unreal Engine 5, volumetric lighting, realistic textures, no lineart, quiet uninhabited empty environment`
      : (artStyle === '25d'
        ? `masterpiece, 2.5D semi-realistic painted environment concept art, ${genreEn}, rich dimensional lighting, no crisp lineart, quiet uninhabited empty environment`
        : `masterpiece, best quality, 2D anime cel-shaded background art, ${genreEn}, clean environmental layout, quiet uninhabited empty environment`))
    : (isProp
      ? (artStyle === '3d'
        ? `masterpiece, 3D donghua CG prop render, ${genreEn}, Unreal Engine 5, studio lighting, clean PBR materials, no lineart, isolated still life object`
        : (artStyle === '25d'
          ? `masterpiece, 2.5D semi-realistic painted prop concept art, ${genreEn}, studio lighting, no crisp lineart, isolated still life object`
          : `masterpiece, best quality, 2D anime cel-shaded prop design sheet, ${genreEn}, clean lineart, isolated still life object`))
      : (artStyle === '3d'
        ? `${genderAnchorEn}masterpiece, 3D donghua CG render, ${genreEn}, Unreal Engine 5, subsurface scattering, volumetric rim lighting, eye-level camera, no lineart`
        : (artStyle === '25d'
          ? `${genderAnchorEn}masterpiece, 2.5D semi-realistic thick-paint illustration, ${genreEn}, soft dimensional shading, eye-level camera, no crisp lineart`
          : `${genderAnchorEn}masterpiece, best quality, 2D anime cel-shaded illustration, ${genreEn}, consistent anime character design`)));

  const negAnti2D = isNon2D ? ', 2d, cel-shaded, lineart, anime sketch' : '';
  const negGender = isMale ? ', female, woman, girl, breasts, cleavage, makeup, lipstick' : '';
  const negCommon = isScene
    ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, human, crowd, portrait${negAnti2D}`
    : (isProp
      ? `lowres, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text, characters, people, person, hands, holding${negAnti2D}`
      : `lowres, bad anatomy, bad hands, worst quality, low quality, normal quality, jpeg artifacts, signature, watermark, blurry, text${negAnti2D}${negGender}`);
  const negFullBody = `${negCommon}, multiple views, character sheet, grid, collage, cropped, half-body, waist-up, cut off feet, two people, duplicate`;
  const negThreeView = `${negCommon}, (four views, 4 views, four figures, duplicate view:1.4), 5 views, 4koma, overlapping, floating heads, high angle, top-down view`;

  const leadCfg = isHybrid ? leadModel : mainModel;
  const leadInst = isHybrid ? (leadInstanceId || mainInstanceId) : mainInstanceId;
  const useTwoStage = (isFull || (kind === 'character' && exprs.length > 0))
    && (isRefCapableProvider(mainModel.provider_code, mainEffCkpt) || isHybrid);

  const isLocalLead = leadCfg.execution_mode === 'local';
  const buildLeadPrompt = (enPrefix, zhPrefix) => (
    isLocalLead ? `${enPrefix}, ${enCore}` : `${zhPrefix}${zhCore}`
  ).slice(0, 3800);

  const rawSteps = [];

  if (isScene) {
    rawSteps.push({
      purpose: '全景定调',
      label: '全景定调',
      prompt: buildLeadPrompt(
        `${styleEn}, wide establishing shot, architectural perspective, full spatial layout and focal landmarks clearly visible, cinematic composition`,
        '【纯环境空镜全景定调】宽画幅远景建立镜头，清晰交代空间层次、建筑风格、核心地标与整体光照氛围：',
      ),
      width: 1280,
      height: 720,
      neg: negCommon,
      isLead: true,
    });
    if (isFull) {
      rawSteps.push(
        {
          purpose: '机位结构',
          label: '机位结构',
          prompt: useTwoStage
            ? SCENE_FOLLOWUP_PROMPTS['机位结构']
            : buildLeadPrompt(`${styleEn}, high-angle 45-degree bird's-eye aerial overview looking down across the environment`, '高位 45 度俯瞰航拍机位结构：'),
          width: 1280,
          height: 720,
          neg: `${negCommon}, eye-level view, ground-level straight-on view, identical framing`,
          isLead: false,
        },
        {
          purpose: '光影时段',
          label: '光影时段',
          prompt: useTwoStage
            ? SCENE_FOLLOWUP_PROMPTS['光影时段']
            : buildLeadPrompt(`${styleEn}, golden twilight dusk atmospheric lighting study across the same environment`, '黄昏时段光影氛围图：'),
          width: 1280,
          height: 720,
          neg: negCommon,
          isLead: false,
        },
        {
          purpose: '材质细节',
          label: '材质细节',
          prompt: useTwoStage
            ? SCENE_FOLLOWUP_PROMPTS['材质细节']
            : buildLeadPrompt(`${styleEn}, macro close-up architectural and material surface detail shot`, '建筑与地面材质细节近景：'),
          width: 1024,
          height: 1024,
          neg: negCommon,
          isLead: false,
        },
      );
    }
  } else if (isProp) {
    rawSteps.push({
      purpose: '正面全貌',
      label: '正面全貌',
      prompt: buildLeadPrompt(
        `${styleEn}, single isolated prop object, centered three-quarter product view, pure solid white background`,
        '【单个独立道具正面全貌，干净纯白背景】道具居中四分之三视角展示完整轮廓、比例与主材质：',
      ),
      width: 1024,
      height: 1024,
      neg: negCommon,
      isLead: true,
    });
    if (isFull) {
      rawSteps.push(
        {
          purpose: '比例对照',
          label: '比例对照',
          prompt: useTwoStage
            ? PROP_FOLLOWUP_PROMPTS['比例对照']
            : buildLeadPrompt(`${styleEn}, prop turnaround sheet, front side and back orthographic views on pure white background`, '道具正面、侧面、背面三视图比例对照：'),
          width: 1024,
          height: 768,
          neg: negCommon,
          isLead: false,
        },
        {
          purpose: '材质细节',
          label: '材质细节',
          prompt: useTwoStage
            ? PROP_FOLLOWUP_PROMPTS['材质细节']
            : buildLeadPrompt(`${styleEn}, extreme 10x macro close-up of prop surface textures, engravings and patina`, '道具表面材质与工艺微距特写：'),
          width: 1024,
          height: 1024,
          neg: negCommon,
          isLead: false,
        },
      );
    }
  } else {
    rawSteps.push({
      purpose: '封面定妆',
      label: '封面定妆',
      prompt: buildLeadPrompt(
        `${styleEn}, solo, strictly 1 person only, single full-length figure centered, head-to-toe full body from crown to footwear, standing feet and footwear clearly visible, front view, straight-on, standing pose, looking at viewer, pure solid white background, do not crop at waist or thighs`,
        '【严格单人全身照，从头顶发饰到双脚鞋履完整入镜】角色正面全身立绘，单人居中站立面向镜头，纯白背景：',
      ),
      width: 768,
      height: 1024,
      neg: negFullBody,
      isLead: true,
    });
    if (isFull) {
      rawSteps.push(
        {
          purpose: '侧面90°',
          label: '侧面90°（单人纯侧）',
          prompt: useTwoStage
            ? buildCharacterSidePrompt(genderWord)
            : buildLeadPrompt(`${styleEn}, single full-body figure in strict 90-degree side profile facing right, pure solid white background`, '角色严格90°单人纯侧面全身图，纯白背景：'),
          width: 768,
          height: 1024,
          neg: negFullBody,
          isLead: false,
        },
        {
          purpose: '背面180°',
          label: '背面180°（单人背面）',
          prompt: useTwoStage
            ? buildCharacterBackPrompt(genderWord)
            : buildLeadPrompt(`${styleEn}, full body strictly from behind, back view facing away, pure solid white background`, '角色背面全身图，纯白背景：'),
          width: 768,
          height: 1024,
          neg: `${negFullBody}, face, eyes, front view`,
          isLead: false,
        },
        {
          purpose: '面部特写',
          label: '面部特写',
          prompt: useTwoStage
            ? buildCharacterCloseupPrompt(genderWord, false)
            : buildLeadPrompt(`${styleEn}, tight head-and-shoulders close-up portrait facing viewer, generous white headroom above top of hair and hairpin, pure solid white background`, '角色面部特写，顶部留白，纯白背景：'),
          width: 1024,
          height: 1024,
          neg: negCommon,
          isLead: false,
        },
      );
    }
    if (exprs.length) {
      for (const expr of exprs) {
        rawSteps.push({
          purpose: `表情·${expr.label}`,
          label: `表情·${expr.label}`,
          prompt: useTwoStage
            ? `Keep the exact same ${genderWord}character, face, eyes, hair, hairpin, and collar details from the reference image; generate ONLY ONE tight head-and-shoulders close-up portrait (1:1 square frame, generous white headroom above top of hair and hairpin so the crown is never cropped, clean solid white background, NO text or grid) showing expression: ${expr.en}`
            : buildLeadPrompt(
              `${styleEn}, solo, tight head-and-shoulders close-up portrait facing viewer, generous white headroom above top of hair and hairpin, pure solid white background, no text, showing expression: ${expr.en}`,
              `【严格单人近景特写，头顶留白，纯白背景】像正面定妆照一样保持五官发型服饰不变，表情：${expr.zh}。角色设定：`,
            ),
          width: 1024,
          height: 1024,
          neg: negCommon,
          isLead: false,
        });
      }
    }
  }

  return rawSteps.map((s) => {
    const runModel = s.isLead ? leadCfg : mainModel;
    const runInst = runModel.provider_code === 'comfyui' ? (s.isLead ? leadInst : mainInstanceId) : null;
    const runCkpt = s.isLead ? leadEffCkpt : mainEffCkpt;
    const runLora = s.isLead ? leadLora : mainLora;
    const baseParams = {
      width: s.width,
      height: s.height,
      ...characterComfySize(kind, runModel.provider_code === 'comfyui' ? runCkpt : '', s.purpose),
      ...(runModel.provider_code === 'comfyui' && s.neg ? { negative_prompt: s.neg } : {}),
    };
    const params = applyComfyParams(baseParams, runModel.provider_code, runCkpt, runLora, s.isLead ? 0.75 : 0.55);
    return {
      purpose: s.purpose,
      label: s.label,
      image_prompt: s.prompt,
      execution_mode: runModel.execution_mode,
      provider_code: runModel.provider_code,
      model_code: runModel.model_code,
      ...(runInst ? { engine_instance_id: runInst } : {}),
      params,
      estimate: imageEstimate(imageOptions, runModel.execution_mode, runModel.provider_code, runModel.model_code, params),
      user_confirmed_cloud: false,
      depends_on_first: !s.isLead && useTwoStage,
    };
  });
}

export async function openBatchDrawDialog({ projectId, project, onComplete, signal, isCurrent } = {}) {
  const stale = () => signal?.aborted || (isCurrent && !isCurrent());
  if (!projectId || stale()) return;
  let allOptions = [];
  let comfyInstances = [];
  try {
    [allOptions, comfyInstances] = await Promise.all([
      api.providerOptions({ includeUnregistered: true, signal }),
      loadComfyInstances().catch(() => []),
    ]);
  } catch (err) {
    if (stale()) return;
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: `读取模型配置失败，请再次点击重试：${err.message || err}`, kind: 'err' },
    }));
    return;
  }
  if (stale()) return;
  const textOptions = (allOptions || []).filter((o) => o.capability === 'text');
  const imageOptions = (allOptions || []).filter((o) => o.capability === 'image');
  if (!textOptions.length || !imageOptions.length) {
    window.dispatchEvent(new CustomEvent('app:toast', {
      detail: { text: '请先在模型中心配置至少一个文本模型和一个生图模型。', kind: 'err' },
    }));
    return;
  }

  const artStyle = project?.art_style || '2d';
  const dialog = document.createElement('dialog');
  dialog.className = 'bd-dialog ui-panel';
  dialog.setAttribute('aria-labelledby', 'bd-title');

  const exprChecksHtml = EXPRESSION_PRESETS.map((e) => `
    <label style="display:inline-flex;align-items:center;gap:4px;font-size:var(--ui-size-aux);cursor:pointer">
      <input type="checkbox" data-bd-expr="${escapeHtml(e.key)}"${e.defaultOn ? ' checked' : ''}>
      ${escapeHtml(e.label)}
    </label>
  `).join('');

  dialog.innerHTML = `
    <form method="dialog" class="bd-form">
      <div class="ui-panel-head">
        <h3 id="bd-title">批量抽卡工作台</h3>
        <button type="button" class="btn xs" id="bd-close-x">关闭</button>
      </div>

      <div class="ui-panel-body">
      <p class="t-dim">随机生成设定并建档。系统会检查角色形象是否重复，图片在后台队列生成。</p>
      <p class="hint" id="bd-counts">每项填 0 或正整数，合计至少 1 个。不需要的类别填 0。</p>
      <div class="bd-top-grid">
        <label class="bd-field">
          <span class="field-required">角色数量</span>
          <input type="number" aria-required="true" inputmode="numeric" aria-describedby="bd-counts" id="bd-cnt-char" class="ctl sm" min="0" value="2">
        </label>
        <label class="bd-field">
          <span class="field-required">场景数量</span>
          <input type="number" aria-required="true" inputmode="numeric" aria-describedby="bd-counts" id="bd-cnt-scene" class="ctl sm" min="0" value="1">
        </label>
        <label class="bd-field">
          <span class="field-required">道具数量</span>
          <input type="number" aria-required="true" inputmode="numeric" aria-describedby="bd-counts" id="bd-cnt-prop" class="ctl sm" min="0" value="1">
        </label>
        <label class="bd-field bd-span-3">
          <span>统一主题 / 灵感词 <small class="t-dim">选填，留空则全随机抽卡</small></span>
          <input type="text" id="bd-theme" class="ctl sm" maxlength="120" placeholder="例如：雨夜仙门、荒漠商队、红衣剑客…">
        </label>
      </div>

      <div class="bd-engines">
        <div class="bd-box">
          <div class="bd-title">文本设定模型</div>
          <select id="bd-text-model" aria-label="文本设定模型" class="ctl sm"></select>
        </div>
        <div class="bd-box">
          <label for="bd-mode" class="bd-title">出图范围</label>
          <select id="bd-mode" class="ctl sm" aria-describedby="bd-mode-hint">
            <option value="single" selected>仅首图快速试卡</option>
            <option value="full">完整设定集</option>
          </select>
          <small class="t-dim" id="bd-mode-hint">试卡时每个资产生成 1 张。完整设定集为角色和场景各 4 张，道具 3 张。</small>
        </div>
      </div>

      <div class="bd-engines">
        <div class="bd-box">
          <div class="bd-title">主力生图模型 <small class="t-dim">负责单图或接力其余视角</small></div>
          <select id="bd-main-model" aria-label="主力生图模型" class="ctl sm"></select>
          <div id="bd-main-comfy" class="bd-comfy-grid">
            <label class="bd-field bd-field-wide">
              <span>ComfyUI 实例 <small class="t-dim" id="bd-main-comfy-hint"></small></span>
              <select id="bd-main-inst" class="ctl sm"></select>
            </label>
            <label class="bd-field">
              <span>主力权重</span>
              <select id="bd-main-ckpt" class="ctl sm"></select>
            </label>
            <label class="bd-field">
              <span>主力 LoRA</span>
              <select id="bd-main-lora" class="ctl sm"></select>
            </label>
          </div>
        </div>

        <div class="bd-box">
          <div class="bd-title">首卡生图模型 <small class="t-dim">可选 · 留空则与主力一致</small></div>
          <select id="bd-lead-model" aria-label="首卡生图模型（可选）" class="ctl sm"></select>
          <div id="bd-lead-comfy" class="bd-comfy-grid">
            <label class="bd-field bd-field-wide">
              <span>首卡实例 <small class="t-dim" id="bd-lead-comfy-hint"></small></span>
              <select id="bd-lead-inst" class="ctl sm"></select>
            </label>
            <label class="bd-field">
              <span>首卡权重</span>
              <select id="bd-lead-ckpt" class="ctl sm"></select>
            </label>
            <label class="bd-field">
              <span>首卡 LoRA</span>
              <select id="bd-lead-lora" class="ctl sm"></select>
            </label>
          </div>
        </div>
      </div>

      <div class="bd-box">
        <label style="display:inline-flex;align-items:center;gap:6px;font-size:var(--ui-size-aux);font-weight:600;cursor:pointer">
          <input type="checkbox" id="bd-with-exprs">
          为每个抽出的角色顺带生成表情差分（自动接力挂在角色首图后）
        </label>
        <div id="bd-expr-list" style="display:none;flex-wrap:wrap;gap:10px;padding-left:20px">
          ${exprChecksHtml}
        </div>
      </div>

      <div class="bar info" id="bd-summary" role="status"></div>
      <div class="bar warn" id="bd-cloud-confirm" role="group" aria-labelledby="bd-cloud-confirm-text" style="display:none">
        <span id="bd-cloud-confirm-text" style="white-space:pre-line;overflow-wrap:anywhere"></span>
        <span style="display:inline-flex;gap:6px;flex:none">
          <button type="button" class="btn xs" id="bd-cloud-no">取消</button>
          <button type="button" class="btn xs primary" id="bd-cloud-yes">确认开始</button>
        </span>
      </div>
      <div id="bd-log" style="display:none;max-height:180px;overflow:auto;border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:var(--ui-size-aux);line-height:1.6"></div>

      </div>
      <div class="ui-panel-actions">
        <button type="button" class="btn" id="bd-cancel">取消</button>
        <button type="button" class="btn primary" id="bd-start">开始批量抽卡</button>
      </div>
    </form>
  `;

  document.body.appendChild(dialog);
  dialog.showModal();

  const textSel = dialog.querySelector('#bd-text-model');
  const mainSel = dialog.querySelector('#bd-main-model');
  const leadSel = dialog.querySelector('#bd-lead-model');
  const modeSel = dialog.querySelector('#bd-mode');
  const cntChar = dialog.querySelector('#bd-cnt-char');
  const cntScene = dialog.querySelector('#bd-cnt-scene');
  const cntProp = dialog.querySelector('#bd-cnt-prop');
  const themeInput = dialog.querySelector('#bd-theme');
  const withExprsChk = dialog.querySelector('#bd-with-exprs');
  const exprListEl = dialog.querySelector('#bd-expr-list');
  const summaryEl = dialog.querySelector('#bd-summary');
  const cloudConfirmEl = dialog.querySelector('#bd-cloud-confirm');
  const cloudConfirmText = dialog.querySelector('#bd-cloud-confirm-text');
  const cloudYesBtn = dialog.querySelector('#bd-cloud-yes');
  const cloudNoBtn = dialog.querySelector('#bd-cloud-no');
  const logEl = dialog.querySelector('#bd-log');
  const startBtn = dialog.querySelector('#bd-start');
  const cancelBtn = dialog.querySelector('#bd-cancel');
  const closeX = dialog.querySelector('#bd-close-x');

  attachEngineFilter(textSel, textOptions, {
    storageKey: 'asset_batch_text',
    engineAriaLabel: '批量抽卡文本引擎',
  });
  attachEngineFilter(mainSel, imageOptions, {
    storageKey: 'asset_batch_main_img',
    engineAriaLabel: '批量抽卡主力生图引擎',
  });
  attachEngineFilter(leadSel, imageOptions, {
    emptyOptionLabel: '同主力模型（不混排）',
    emptyModelLabel: '同主力模型',
    engineAriaLabel: '批量抽卡首卡生图引擎',
  });

  const instMarkup = instanceOptionsMarkup(comfyInstances, rememberedInstanceId());
  let running = false;
  let pendingKey = null;

  // 主力和首卡各自拥有当前请求。即使实例切回原值，旧请求也不能修改新一轮选择。
  function bindComfyControls(side, modelSel) {
    const isLead = side === 'lead';
    const label = isLead ? '首卡' : '主力';
    const field = (key) => dialog.querySelector(`#bd-${side}-${key}`);
    const box = field('comfy');
    const hint = field('comfy-hint');
    const inst = field('inst');
    const ckpt = field('ckpt');
    const lora = field('lora');
    inst.innerHTML = instMarkup;
    const retry = document.createElement('button');
    retry.className = 'btn xs bd-field-wide';
    retry.type = 'button';
    retry.textContent = `重新读取${label}权重`;
    retry.hidden = true;
    box.appendChild(retry);
    let current = null;

    function syncDisabled() {
      inst.disabled = running || !current;
      ckpt.disabled = lora.disabled = running || !current?.data;
      retry.disabled = running;
    }

    function issue() {
      if (parseModelVal(modelSel.value)?.provider_code !== 'comfyui') return '';
      if (!current || current.instance !== inst.value || current.model !== modelSel.value) {
        return `请重新选择${label}实例。`;
      }
      if (current.failed) return `无法读取${label}实例权重，请重试或更换实例。`;
      return current.data ? '' : `正在读取${label}实例权重，请稍候…`;
    }

    async function refresh(force = false) {
      if (running || !dialog.open || stale()) return;
      invalidateQuote();
      const model = modelSel.value;
      const enabled = parseModelVal(model)?.provider_code === 'comfyui';
      const previous = current?.data && current.instance === inst.value
        ? [ckpt.value, lora.value] : null;
      const request = enabled ? { model, instance: inst.value } : null;
      current = request;
      box.classList.toggle('is-disabled', !enabled);
      retry.hidden = true;
      hint.textContent = enabled ? '（读取中…）' : '（仅选 ComfyUI 时可用）';
      const placeholder = enabled ? '读取中…' : '仅 ComfyUI 可选';
      ckpt.replaceChildren(new Option(placeholder, ''));
      lora.replaceChildren(new Option(placeholder, ''));
      syncDisabled();
      updateSummary();
      if (!enabled) return;

      const instanceId = Number(request.instance) || null;
      const data = await loadComfyCheckpoints({ instanceId, force }).catch(() => ({ ok: false }));
      if (current !== request || inst.value !== request.instance || modelSel.value !== model
          || !dialog.open || stale()) return;
      // 未指定实例时仍允许节点按原有默认值调度。显式实例失败必须重试，不能复用旧权重。
      if (instanceId && !data.ok) {
        request.failed = true;
        hint.textContent = '（读取失败）';
        retry.hidden = false;
        ckpt.replaceChildren(new Option('无法读取权重', ''));
        lora.replaceChildren(new Option('无法读取 LoRA', ''));
      } else {
        request.data = data;
        hint.textContent = '';
        const base = isLead && allComfyModels(data).find((name) => /z[-_]image[-_]bf16\.safetensors$/i.test(name));
        const rec = base || pickRecommendedComfyCheckpoint(data, { artStyle }) || (!instanceId ? rememberedCheckpoint() : '');
        const saved = rememberedLora();
        const useSaved = saved && (!instanceId || allComfyLoras(data).includes(saved));
        ckpt.innerHTML = checkpointOptionsMarkup(data, rec, { artStyle });
        lora.innerHTML = loraOptionsMarkup(data, isLead ? '' : (useSaved ? saved : 'auto'), { allowAuto: !isLead });
        // 同一实例换模型可保留手选值，前提是新清单仍提供该选项。
        if (previous) [ckpt, lora].forEach((select, i) => {
          if ([...select.options].some((o) => o.value === previous[i])) select.value = previous[i];
        });
      }
      syncDisabled();
      if (!running && (isLead || usesMainModel())) updateSummary();
    }

    modelSel.addEventListener('change', () => refresh());
    inst.addEventListener('change', () => refresh());
    retry.addEventListener('click', () => refresh(true));
    ckpt.addEventListener('change', updateSummary);
    lora.addEventListener('change', updateSummary);
    return { inst, ckpt, lora, issue, refresh, syncDisabled, get data() { return current?.data; } };
  }

  const selectedExprs = () => (withExprsChk.checked
    ? EXPRESSION_PRESETS.filter((e) => dialog.querySelector(`[data-bd-expr="${e.key}"]`)?.checked)
    : []);

  // 单独试抽首卡时主力不参与，角色表情差分除外。
  const usesMainModel = () => !leadSel.value || modeSel.value === 'full'
    || (cntChar.valueAsNumber > 0 && selectedExprs().length > 0);

  // 同一种资产只规划一次，每张图的模型、参数和报价与提交共用。随机设定只提供提示词。
  function readPlan() {
    const counts = { character: cntChar.valueAsNumber, scene: cntScene.valueAsNumber, prop: cntProp.valueAsNumber };
    if (Object.values(counts).some(n => !Number.isSafeInteger(n) || n < 0)) {
      return { error: '资产数量请填写非负整数。' };
    }
    const totalAssets = counts.character + counts.scene + counts.prop;
    const textModel = parseModelVal(textSel.value);
    const mainModel = parseModelVal(mainSel.value);
    if (!textModel || !mainModel) return { error: '请先选择文字和图像模型。' };
    const leadModel = parseModelVal(leadSel.value);
    const exprs = selectedExprs();
    const instanceIssue = leadComfy.issue() || (usesMainModel() && mainComfy.issue());
    if (totalAssets && instanceIssue) return { error: instanceIssue };
    const config = {
      project, imageOptions, mode: modeSel.value, mainModel, leadModel,
      mainInstanceId: Number(mainComfy.inst.value) || null, leadInstanceId: Number(leadComfy.inst.value) || null,
      mainCheckpoint: mainComfy.ckpt.value, leadCheckpoint: leadComfy.ckpt.value,
      mainRawLora: mainComfy.lora.value, leadRawLora: leadComfy.lora.value,
      mainComfyData: mainComfy.data, leadComfyData: leadComfy.data,
    };
    const build = (kind, draft) => buildStepsForAsset({
      ...config, kind, draft, exprs: kind === 'character' ? exprs : [],
    });
    const charges = [];
    if (textModel.execution_mode === 'cloud') {
      const estimate = catalogQuote(routeSpec(textOptions, textModel))?.estimate;
      charges.push({ kind: '文字设定', route: textModel, count: totalAssets, estimate });
    }
    let totalImages = 0;
    let error = '';
    const planned = {};
    for (const [kind, count] of Object.entries(counts)) {
      if (!count) continue;
      const steps = build(kind, {});
      planned[kind] = steps;
      totalImages += steps.length * count;
      for (const step of steps) {
        const params = step.depends_on_first ? { ...step.params, image: '首图' } : step.params;
        const issue = paramError(routeSpec(imageOptions, step), params);
        if (issue) error ||= `${step.model_code} · ${step.label}：${issue}`;
        if (step.execution_mode !== 'cloud') continue;
        if (step.estimate?.quantity !== 1) error ||= `${step.model_code} · ${step.label} 没有匹配的单张清单价，请更换模型。`;
        charges.push({ kind: '生图', route: step, count, estimate: step.estimate });
      }
    }
    const theme = themeInput.value.trim();
    const key = JSON.stringify([counts, theme, textModel, planned, charges]);
    const stepsFor = (kind, draft, confirmed) => {
      const filled = build(kind, draft);
      return planned[kind].map((step, i) => ({
        ...step, image_prompt: filled[i].image_prompt,
        user_confirmed_cloud: confirmed && step.execution_mode === 'cloud',
      }));
    };
    return { key, error, counts, totalAssets, totalImages, textModel, theme, stepsFor, charges };
  }

  const updateSummary = () => {
    for (const el of [cntChar, cntScene, cntProp]) {
      const invalid = !Number.isSafeInteger(el.valueAsNumber) || el.valueAsNumber < 0;
      if (invalid) el.setAttribute('aria-invalid', 'true');
      else el.removeAttribute('aria-invalid');
    }
    const { error, counts, totalAssets, totalImages, charges } = readPlan();
    if (error) {
      summaryEl.textContent = error;
      startBtn.disabled = true;
      return;
    }
    const hasCloud = charges.length > 0;
    if (totalAssets === 0) {
      summaryEl.textContent = '请至少选择 1 个要抽取的资产数量。';
      startBtn.disabled = true;
      return;
    }
    startBtn.disabled = false;
    const largeHint = totalAssets > 20 || totalImages > 80 ? ' · 数量较多，后台将按队列依次跑完，可随时中止' : '';
    summaryEl.textContent = `预计创建 ${totalAssets} 个资产（角色 ${counts.character} · 场景 ${counts.scene} · 道具 ${counts.prop}），提交约 ${totalImages} 条生图任务${hasCloud ? '（含云端模型，开始前会二次确认费用）' : '（全本地运行）'}${largeHint}。`;
  };

  withExprsChk.addEventListener('change', () => {
    exprListEl.style.display = withExprsChk.checked ? 'flex' : 'none';
    updateSummary();
  });
  exprListEl.addEventListener('change', updateSummary);
  [cntChar, cntScene, cntProp, modeSel, textSel].forEach((el) => el.addEventListener('change', updateSummary));
  [cntChar, cntScene, cntProp].forEach((el) => el.addEventListener('input', updateSummary));
  const mainComfy = bindComfyControls('main', mainSel);
  const leadComfy = bindComfyControls('lead', leadSel);

  let abortCtl = null;
  let createdCount = 0;

  const closeDialog = () => {
    if (!dialog.isConnected) return;
    signal?.removeEventListener('abort', closeDialog);
    if (abortCtl) abortCtl.abort();
    dialog.close();
    dialog.remove();
    if (!stale() && createdCount > 0 && typeof onComplete === 'function') onComplete();
  };

  signal?.addEventListener('abort', closeDialog, { once: true });
  dialog.addEventListener('close', closeDialog, { once: true });
  cancelBtn.addEventListener('click', closeDialog);
  closeX.addEventListener('click', closeDialog);
  dialog.addEventListener('cancel', (e) => {
    e.preventDefault();
    if (pendingKey) cancelQuote();
    else closeDialog();
  });

  const appendLog = (html) => {
    logEl.style.display = 'block';
    const row = document.createElement('div');
    row.innerHTML = html;
    logEl.appendChild(row);
    logEl.scrollTop = logEl.scrollHeight;
  };

  function cancelQuote() {
    invalidateQuote();
    startBtn.focus({ preventScroll: true });
  }
  function invalidateQuote() {
    pendingKey = null;
    cloudConfirmEl.style.display = 'none';
  }
  dialog.addEventListener('input', invalidateQuote);
  dialog.addEventListener('change', invalidateQuote);

  const executeBatch = async (plan, confirmed = false) => {
    if (running || !dialog.open || stale() || plan.error || !plan.totalAssets || (plan.charges.length && !confirmed)) return;
    invalidateQuote();
    const { counts, textModel, theme, stepsFor, totalAssets } = plan;
    running = true;
    abortCtl = new AbortController();
    const controls = dialog.querySelectorAll('input:enabled, select:enabled, .bd-comfy-grid button:enabled');
    controls.forEach((el) => { el.disabled = true; });
    startBtn.textContent = '中止剩余抽卡';
    startBtn.classList.remove('primary');
    startBtn.classList.add('danger');
    cancelBtn.disabled = true;
    logEl.innerHTML = '';

    let submittedJobs = 0;
    let failedCount = 0;

    for (let i = 0; i < totalAssets; i += 1) {
      if (abortCtl.signal.aborted || !dialog.isConnected) {
        appendLog('<span class="t-dim">⏹ 已手动中止剩余抽卡任务。</span>');
        break;
      }
      const kind = i < counts.character ? 'character' : i < counts.character + counts.scene ? 'scene' : 'prop';
      const kLabel = ASSET_KIND_LABELS[kind];
      summaryEl.textContent = `正在抽取第 ${i + 1} / ${totalAssets} 个（${kLabel}）…`;
      try {
        let draft;
        for (let retry = 0; retry < 2; retry += 1) {
          try {
            draft = await api.assetRandomCharacter(projectId, {
              kind,
              theme,
              execution_mode: textModel.execution_mode,
              provider_code: textModel.provider_code,
              model_code: textModel.model_code,
            }, { signal: abortCtl.signal });
            break;
          } catch (reqErr) {
            const transient = reqErr?.status === 503 || reqErr?.status === 504 || reqErr?.status === 429;
            // 云端超时无法确认是否已计费，禁止替用户重新提交同一条。
            if (textModel.execution_mode !== 'local' || !transient || retry === 1
                || reqErr?.name === 'AbortError' || abortCtl.signal.aborted) {
              throw reqErr;
            }
            summaryEl.textContent = `第 ${i + 1} / ${totalAssets} 个（${kLabel}）连接波动，正在自动重试…`;
            await new Promise((r) => setTimeout(r, 1200));
            if (abortCtl.signal.aborted || !dialog.isConnected) break;
          }
        }
        if (abortCtl.signal.aborted || !dialog.isConnected || !draft) break;

        const created = await api.createAsset(projectId, {
          kind,
          name: (draft.name || `随机${kLabel}${Date.now().toString().slice(-4)}`).trim(),
          summary: (draft.summary || '').trim(),
          tags: Array.isArray(draft.tags) ? draft.tags : [],
          aliases: Array.isArray(draft.aliases) ? draft.aliases : [],
          appearance_attrs: draft.appearance_attrs || {},
          consistency_prompt: (draft.consistency_prompt || '').trim(),
          consistency_prompt_en: (draft.image_prompt_en || '').trim(),
          global_scope: false,
        });
        createdCount += 1;
        // 已发出的建档写入可能成功，关闭或中止后不得再为它发起生图。
        if (abortCtl.signal.aborted || !dialog.open || stale()) {
          if (dialog.open) appendLog('资产已创建，已中止后续生图。');
          break;
        }

        const steps = stepsFor(kind, draft, confirmed);
        const requestKey = globalThis.crypto?.randomUUID?.() || `batch-draw-${created.id}-${Date.now()}`;
        await api.enqueueAssetGeneration(projectId, created.id, {
          request_key: requestKey,
          variant_id: null,
          steps,
        });
        submittedJobs += steps.length;
        appendLog(`✅ [${i + 1}/${totalAssets}] ${escapeHtml(kLabel)}「<b>${escapeHtml(created.name)}</b>」已建档，提交 ${steps.length} 条后台生图任务`);
      } catch (err) {
        if (err?.name === 'AbortError' || abortCtl.signal.aborted) {
          appendLog('<span class="t-dim">⏹ 已中止当前抽卡。</span>');
          break;
        }
        failedCount += 1;
        appendLog(`❌ [${i + 1}/${totalAssets}] ${escapeHtml(kLabel)}抽卡失败：${escapeHtml(err?.message || String(err))}`);
      }
    }

    running = false;
    abortCtl = null;
    if (!dialog.open || stale()) return;
    controls.forEach((el) => { el.disabled = false; });
    mainComfy.syncDisabled();
    leadComfy.syncDisabled();
    cancelBtn.disabled = false;
    cancelBtn.textContent = '完成并关闭';
    startBtn.textContent = '再抽一批';
    startBtn.classList.remove('danger');
    startBtn.classList.add('primary');
    summaryEl.textContent = `本轮结束：成功建档 ${createdCount} 个资产，提交 ${submittedJobs} 条后台生图任务${failedCount ? `（失败 ${failedCount} 个）` : ''}。`
      + (submittedJobs ? '生图已在后台排队，关闭弹窗即可在列表查看进度。' : '');
  };

  cloudNoBtn.addEventListener('click', cancelQuote);
  cloudYesBtn.addEventListener('click', () => {
    if (!pendingKey || running) return;
    const plan = readPlan();
    if (plan.key !== pendingKey || plan.error) {
      invalidateQuote();
      updateSummary();
      if (!plan.error) summaryEl.textContent = '抽卡设置已变化，请重新核对费用。';
      return;
    }
    void executeBatch(plan, true);
  });
  startBtn.addEventListener('click', () => {
    if (running) {
      abortCtl?.abort();
      return;
    }
    const plan = readPlan();
    if (plan.error || !plan.totalAssets) {
      invalidateQuote();
      updateSummary();
      return;
    }
    if (plan.charges.length) {
      pendingKey = plan.key;
      cloudConfirmText.textContent = summarizeCharges(plan.charges) + '\n确认按以上设置开始批量抽卡吗？';
      cloudConfirmEl.style.display = 'flex';
      cloudNoBtn.focus({ preventScroll: true });
      cloudConfirmEl.scrollIntoView({ block: 'nearest' });
      return;
    }
    void executeBatch(plan);
  });
  void mainComfy.refresh();
  void leadComfy.refresh();
  return dialog;
}
