// node tools/image_workflows_check.mjs。直接读零构建模块，在无模型的环境验证模板拓扑。
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import test from 'node:test';

const file = new URL('../app/frontend/js/image-workflows.js', import.meta.url);
const source = readFileSync(file);
const { outpaintWorkflow, localEditWorkflow } = await import('data:text/javascript;base64,' + source.toString('base64'));
const base = { width: 1024, height: 1024, x: 416, y: 536, size: 256 };
function inspect(graph) {
  const nodes = Object.values(graph);
  const one = type => {
    const found = nodes.filter(n => n.class_type === type);
    assert.equal(found.length, 1, type);
    return found[0].inputs;
  };
  function follow(link, type, slot = 0) {
    const [key, index] = link;
    assert.equal(index, slot);
    assert.equal(graph[key].class_type, type);
    return graph[key].inputs;
  }
  assert.equal(one('LoadImage').image, '{{image}}');
  assert.equal(one('CheckpointLoaderSimple').ckpt_name, '{{checkpoint}}');
  const sample = one('KSampler');
  for (const key of ['seed', 'steps', 'denoise', 'cfg']) assert.equal(sample[key], '{{' + key + '}}');
  assert.equal(follow(sample.positive, 'CLIPTextEncode').text, '{{prompt}}');
  assert.equal(follow(sample.negative, 'CLIPTextEncode').text, '{{negative_prompt}}');
  const dest = follow(one('SaveImage').images, 'ImageCompositeMasked');
  assert.equal(dest.resize_source, false);
  assert.equal(follow(one('VAEDecode').samples, 'KSampler'), sample);
  return { follow, sample, dest, one };
}

for (const { width, height, pad } of [
  { width: 768, height: 768, pad: 128 }, { width: 768, height: 432, pad: 64 },
  { width: 256, height: 512, pad: 8 },
]) {
  test('四边引导与原图合成 ' + [width, height, pad], () => {
    const { follow, sample, dest } = inspect(outpaintWorkflow({ width, height, pad }));
    const canvas = follow(dest.destination, 'ImagePadForOutpaint');
    const scale = follow(canvas.image, 'ImageScale');
    follow(scale.image, 'LoadImage');
    assert.deepEqual([scale.width, scale.height], [width, height]);
    assert.deepEqual([canvas.left, canvas.right, canvas.top, canvas.bottom], Array(4).fill(pad));
    assert.equal(follow(dest.mask, 'ImagePadForOutpaint', 1), canvas);
    follow(dest.source, 'VAEDecode');
    const noise = follow(sample.latent_image, 'SetLatentNoiseMask');
    assert.deepEqual(noise.mask, dest.mask);
    let current = follow(noise.samples, 'VAEEncode').pixels;
    const wide = width + pad * 2;
    const bottom = Math.min(pad, 64, Math.floor(height / 8));
    const bottomPaste = follow(current, 'ImageCompositeMasked');
    const foreground = follow(bottomPaste.source, 'ImageScale');
    const texture = follow(foreground.image, 'ImageCrop');
    assert.deepEqual([bottomPaste.x, bottomPaste.y, foreground.width, foreground.height],
      [0, pad + height, wide, pad]);
    assert.deepEqual([texture.x, texture.y, texture.width, texture.height],
      [0, pad + height - bottom, wide, bottom]);
    const fade = follow(bottomPaste.mask, 'FeatherMask');
    const solid = follow(fade.mask, 'SolidMask');
    assert.deepEqual([solid.width, solid.height, solid.value], [wide, pad, 1]);
    assert.deepEqual([fade.top, fade.left, fade.bottom, fade.right], [Math.round(pad / 3), 0, 0, 0]);
    current = bottomPaste.destination;
    for (const [x, y, w, h, sx, sy, sw, sh] of [
      [0, pad + height, wide, pad, 0, pad + height - 2, wide, 2],
      [0, 0, wide, pad, 0, pad, wide, 2],
      [pad + width, pad, pad, height, pad + width - 2, pad, 2, height],
      [0, pad, pad, height, pad, pad, 2, height],
    ]) {
      const paste = follow(current, 'ImageCompositeMasked');
      const fill = follow(paste.source, 'ImageScale');
      const flip = follow(fill.image, 'ImageFlip');
      const strip = follow(flip.image, 'ImageCrop');
      assert.deepEqual([paste.x, paste.y, fill.width, fill.height], [x, y, w, h]);
      assert.deepEqual([strip.x, strip.y, strip.width, strip.height], [sx, sy, sw, sh]);
      assert.equal(flip.flip_method, w === wide ? 'x-axis: vertically' : 'y-axis: horizontally');
      if (w === wide) {
        assert.equal(follow(strip.image, 'ImageCompositeMasked').x, pad + width);
        assert.deepEqual(texture.image, strip.image);
      }
      else assert.equal(follow(strip.image, 'ImagePadForOutpaint'), canvas);
      current = paste.destination;
    }
    assert.deepEqual(current, dest.destination);
  });
}
for (const opts of [base, { ...base, x: 992, y: 992, size: 32 }, { ...base, x: 0, y: 0, size: 511 }]) {
  test('选区外只能来自原图 ' + [opts.x, opts.y, opts.size], () => {
    const { x, y, size } = opts;
    const { follow, sample, dest } = inspect(localEditWorkflow(opts));
    follow(dest.destination, 'LoadImage');
    const patch = follow(follow(follow(sample.latent_image, 'VAEEncode').pixels, 'ImageScale').image, 'ImageCrop');
    assert.deepEqual(patch.image, dest.destination);
    assert.deepEqual([patch.x, patch.y, patch.width, patch.height], [x, y, size, size]);
    const image = follow(dest.source, 'ImageScale');
    follow(image.image, 'VAEDecode');
    const feather = follow(dest.mask, 'FeatherMask');
    const mask = follow(feather.mask, 'SolidMask');
    assert.deepEqual([mask.width, mask.height], [size, size]);
    assert.deepEqual([dest.x, dest.y, image.width, image.height], [x, y, size, size]);
  });
}
test('拒绝越界、非整数、面积过大、过窄底图和非法画幅', () => {
  for (const bad of [{ width: 255 }, { width: 4112 }, { height: 513 }, { size: 31 }, { size: 513, x: 0, y: 0 },
    { x: -1 }, { y: 769 }, { x: NaN }, { y: 0.5 }, { size: '64' }]) {
    assert.throws(() => localEditWorkflow({ ...base, ...bad }));
  }
  for (const bad of [{ pad: 0 }, { pad: 7 }, { pad: 10 }, { pad: Infinity }, { width: 127 }, { width: 257 },
    { height: 4096 }, { width: 128, height: 128, pad: 8 }]) {
    assert.throws(() => outpaintWorkflow({ width: 768, height: 768, pad: 128, ...bad }));
  }
});
