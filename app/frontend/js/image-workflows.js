// ComfyUI API 格式。只保存最终合成结果，避免 Worker 取到中间图。
function checkCanvas(width, height) {
  if (![width, height].every(v => Number.isInteger(v) && v >= 256 && v <= 4096 && v % 8 === 0)) {
    throw new Error('成图宽高须在 256 到 4096 之间，且均为 8 的倍数。');
  }
}

function workflow() {
  const graph = {};
  let id = 0;
  const add = (class_type, inputs) => {
    const key = String(++id);
    graph[key] = { class_type, inputs };
    return [key, 0];
  };
  const image = add('LoadImage', { image: '{{image}}' });
  const scale = (source, width, height, method = 'lanczos') =>
    add('ImageScale', { image: source, width, height, upscale_method: method, crop: 'disabled' });
  const crop = (source, x, y, width, height) => add('ImageCrop', { image: source, x, y, width, height });
  const paste = (destination, source, x, y, mask) => add('ImageCompositeMasked',
    { destination, source, x, y, resize_source: false, ...(mask ? { mask } : {}) });

  function diffuse(source, mask) {
    const [ckpt] = add('CheckpointLoaderSimple', { ckpt_name: '{{checkpoint}}' });
    const encode = text => add('CLIPTextEncode', { text, clip: [ckpt, 1] });
    const vae = [ckpt, 2];
    const latent = add('VAEEncode', { pixels: source, vae });
    const samples = add('KSampler', {
      model: [ckpt, 0], positive: encode('{{prompt}}'), negative: encode('{{negative_prompt}}'),
      latent_image: mask ? add('SetLatentNoiseMask', { samples: latent, mask }) : latent,
      seed: '{{seed}}', steps: '{{steps}}', cfg: '{{cfg}}', denoise: '{{denoise}}',
      sampler_name: 'euler_ancestral', scheduler: 'normal',
    });
    return add('VAEDecode', { samples, vae });
  }
  function save(images) {
    add('SaveImage', { filename_prefix: 'platform_edit', images });
    return graph;
  }
  return { image, add, scale, crop, paste, diffuse, save };
}

export function outpaintWorkflow({ width, height, pad }) {
  if (!Number.isInteger(pad) || pad < 8 || pad % 8 || ![width, height].every(v => Number.isInteger(v) && v >= 128)) {
    throw new Error('底图短边至少 128 像素。扩边宽度须为 8 的正整数倍。');
  }
  const full = width + pad * 2;
  checkCanvas(full, height + pad * 2);
  const { image, add, scale, crop, paste, diffuse, save } = workflow();
  const base = scale(image, width, height);
  const canvas = add('ImagePadForOutpaint', {
    image: base, left: pad, top: pad, right: pad, bottom: pad, feathering: 40,
  });
  const mask = [canvas[0], 1];
  // 先续左右，再从加宽后的整行续上下，四角也有引导。窄条避免把细线拉成大块阴影。
  function extend(source, horizontal) {
    const out = horizontal ? width : height;
    let result = source;
    for (const second of [false, true]) {
      const stripWidth = 2;
      const edge = pad + (second ? out - stripWidth : 0);
      const strip = horizontal ? crop(source, edge, pad, stripWidth, height)
        : crop(source, 0, edge, full, stripWidth);
      const flipped = add('ImageFlip', {
        image: strip, flip_method: horizontal ? 'y-axis: horizontally' : 'x-axis: vertically',
      });
      const fill = scale(flipped, horizontal ? pad : full, horizontal ? height : pad, 'bilinear');
      const start = second ? pad + out : 0;
      result = paste(result, fill, horizontal ? start : 0, horizontal ? pad : start);
    }
    return result;
  }
  const sides = extend(canvas, true);
  const outline = extend(sides, false);
  // 前景常有木纹、地面透视线。沿原方向引入较宽的纹理带，接缝处平滑过渡，避免折返。
  const depth = Math.min(pad, 64, Math.floor(height / 8));
  const foreground = crop(sides, 0, pad + height - depth, full, depth);
  const fade = add('FeatherMask', {
    mask: add('SolidMask', { value: 1, width: full, height: pad }),
    top: Math.round(pad / 3), left: 0, bottom: 0, right: 0,
  });
  const guide = paste(outline, scale(foreground, full, pad, 'bilinear'), 0, pad + height, fade);
  return save(paste(canvas, diffuse(guide, mask), 0, 0, mask));
}

export function localEditWorkflow({ width, height, x, y, size }) {
  checkCanvas(width, height);
  if (![x, y, size].every(Number.isInteger) || x < 0 || y < 0 || size < 32 ||
      x + size > width || y + size > height || size * size > width * height / 4) {
    throw new Error('选区需在图内，边长至少 32 像素且面积不超过原图的 25%。');
  }
  const { image, add, scale, crop, paste, diffuse, save } = workflow();
  const patch = scale(crop(image, x, y, size, size), 512, 512);
  const mask = add('SolidMask', { value: 1, width: size, height: size });
  const f = Math.round(size / 5);
  const feather = add('FeatherMask', { mask, left: f, top: f, right: f, bottom: f });
  const edit = scale(diffuse(patch), size, size);
  return save(paste(image, edit, x, y, feather));
}
