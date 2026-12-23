"""Offline paired SDXL inpaint plans using the training center's exact masks and graph."""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/backend'))
from services.training_pkg import repair_core as core, training_images as images  # noqa: E402


def source(root, name, *, exact=False):
    if not re.fullmatch(r'[\w.-]+\.png', name) or (root / name).is_symlink():
        raise ValueError('输入必须是清单同目录中的独立 PNG 文件名')
    with (root / name).open('rb') as stream:
        return images.decode(stream, png_only=True, remaining=8_000_000 if exact else 16_000_000, pixel_exact=exact)


def prepare(manifest: Path, dest: Path, group='compare', *, adapter=None, base='noobai-xl'):
    return write_grid(_paired(manifest), dest, group, base, adapter, named_inputs=True)


def _paired(manifest):
    """Keep the original command's comparison arms and descriptive input names."""
    keys = set()
    for sample in json.loads(manifest.read_text(encoding='utf-8')):
        key = sample['key']
        if not re.fullmatch('[a-z0-9-]{1,50}', key) or key in keys:
            raise ValueError('样本编号重复或无效')
        keys.add(key)
        full = source(manifest.parent, sample['source'])
        proof = images.image_digest(full)
        spec = core.Edit.model_validate(dict(sample['edit'], proof=proof))
        if not spec.guide:
            raise ValueError('配对实验需要一张局部参考')
        guide = full if spec.guide.ref == core.CURRENT else source(manifest.parent, spec.guide.ref)
        arms = [('plain', .62), ('weak', .28), ('guided', .28)]
        if spec.guide.lock:
            arms = [('guided', .28), ('locked', .28)]
        for arm, strength in arms:
            target = spec.guide.model_copy(update=dict(lock=arm == 'locked')) if arm in ('guided', 'locked') else None
            edit = spec.model_copy(update=dict(
                denoise=strength, guide=target, perspective=spec.perspective if target else None,
                seam=bool(target) and spec.seam))
            yield key, arm, sample['source'], full, guide, edit


def write_grid(entries, dest: Path, group: str, base='noobai-xl', adapter=None, *, named_inputs=False):
    """Write verified RGB crops, noise masks and workflows for any set of fitted variants."""
    if adapter and not re.fullmatch(r'[\w.-]+\.safetensors', adapter):
        raise ValueError('请提供已安装的 LoRA 文件名')
    if not re.fullmatch('[A-Za-z0-9_-]+', group):
        raise ValueError('实验名无效')
    folder = dest/group
    inputs = dest/'input'
    folder.mkdir(exist_ok=False, parents=True)
    inputs.mkdir(exist_ok=True)
    rows = []
    files = []
    known = {}
    tasks = set()
    for key, arm, filename, original, guide, edit in entries:
        task = f'{key}-{arm}'
        if task in tasks or not re.fullmatch('[a-z0-9-]{1,64}', task):
            raise ValueError('样本或对照组名称重复或无效')
        tasks.add(task)
        if not re.fullmatch(r'[\w.-]+\.png', filename) or edit.proof != images.image_digest(original):
            raise ValueError('原图文件名或摘要与计划不符')
        crop, mask = core.prepare(original, edit, guide)
        names = []
        frame = 'ref' if edit.guide else 'raw'
        matte = 'seam' if edit.guide and edit.guide.lock else 'mask'
        for im, tag in ((crop, frame), (mask, matte)):
            digest = images.image_digest(im)
            stem = f'{key}-{tag}' if named_inputs else digest[:24]
            path = inputs/f'{group}-{stem}.png'
            if path not in known:
                with path.open('xb') as out:
                    im.save(out, 'PNG')
                known[path] = digest
                files.append(path)
            elif known[path] != digest:
                raise ValueError('输入重名且内容不一致')
            names.append(path.name)
        graph = core.graph(edit, base, adapter, source=names[0], mask=names[1])
        rows.append(dict(key=task, mode=arm, case=key, source=filename,
                         seed=edit.seed, edit=edit.model_dump(mode='json'), workflow=graph))
    plan = folder/'cases.json'
    plan.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder/'inputs.sha256').write_text(''.join(
        f'{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.relative_to(dest)}\n' for f in [*files, plan]))
    return rows


def replay(cases: Path, originals: Path, results: Path, dest: Path):
    """Replay an isolated grid without model access. Require a fresh output directory."""
    group = cases.parent.name
    if not re.fullmatch('[A-Za-z0-9_-]+', group):
        raise ValueError('计划目录名无效')
    inputs = cases.parent.parent/'input'
    rows = []
    dest.mkdir(exist_ok=False, parents=True)
    for case in json.loads(cases.read_text(encoding='utf-8')):
        key = case['key']
        if not re.fullmatch('[a-z0-9-]{1,64}', key):
            raise ValueError('任务编号无效')
        edit = core.Edit.model_validate(case['edit'])
        original = source(originals, case['source'])
        reference = None
        if edit.guide:
            reference = original if edit.guide.ref == core.CURRENT else source(originals, edit.guide.ref)
        crop, matte = core.prepare(original, edit, reference)
        workflow = case['workflow']
        latent = workflow[workflow['6']['inputs']['latent_image'][0]]
        mask = workflow[latent['inputs']['mask'][0]]
        if latent['class_type'] != 'SetLatentNoiseMask' or mask['class_type'] != 'ImageToMask':
            raise ValueError('缺少噪声蒙版')
        for actual, node in ((crop, workflow['9']), (matte, workflow[mask['inputs']['image'][0]])):
            if node['class_type'] != 'LoadImage':
                raise ValueError('缺少局部输入节点')
            planned = source(inputs, node['inputs']['image'])
            if actual.size != planned.size or actual.tobytes() != planned.tobytes():
                raise ValueError(f'{key} 的局部输入与重建结果不同')
        name = key + '.png'
        receipt = results/(key + '.json')
        if receipt.exists():
            saved = json.loads(receipt.read_text(encoding='utf-8'))
            if any(saved.get(k) != v for k, v in case.items()):
                raise ValueError(f'{key} 回执与工作流不一致')
        patch = source(results, name)
        digest = hashlib.sha256((results/name).read_bytes()).hexdigest()
        if receipt.exists() and digest != saved.get('sha256'):
            raise ValueError(f'{key} 局部结果摘要不匹配')
        fixed = core.merge(original, edit, patch, reference)
        stats = core.compare(original, fixed, edit, reference)
        with (dest/name).open('xb') as stream:
            fixed.save(stream, 'PNG')
        rows.append(dict(key=key, before=edit.proof, after=images.image_digest(fixed), patch=digest, **stats))
    (dest/'verification.json').write_text(json.dumps(rows, indent=2), encoding='utf-8')
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('dest', type=Path)
    parser.add_argument('--group', default='compare')
    parser.add_argument('--adapter')
    parser.add_argument('--base', choices=['noobai-xl', 'sdxl'], default='noobai-xl')
    parser.add_argument('--results', type=Path, help='Replay named PNG patches for a cases.json plan')
    parser.add_argument('--originals', type=Path, help='Directory of the original images and guides')
    args = parser.parse_args()
    if bool(args.results) != bool(args.originals):
        parser.error('--results and --originals must be used together')
    if args.results:
        print(len(replay(args.manifest, args.originals, args.results, args.dest)), 'verified frames')
    else:
        print(len(prepare(args.manifest, args.dest, args.group, adapter=args.adapter, base=args.base)), 'workflows')
