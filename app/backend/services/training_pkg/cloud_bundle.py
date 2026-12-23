"""Only normalized training pixels, captions and fixed probe prompts may leave the machine."""
import hashlib
import json
import zipfile
from pathlib import Path

from . import lora_audit, lora_training as train, checkpoints, strength_grid as grid
from .local_render import graph


def sha(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def pack(project, frozen, folder: Path):
    plan = train.Plan.model_validate(frozen['plan'])
    config = frozen['cloud']
    audit = config['audit']
    review = lora_audit.Review.model_validate(audit['spec'])
    if lora_audit.freeze(project, frozen, review) != audit:
        raise ValueError('留出图或训练集发生变化')
    images = folder / 'images'
    images.mkdir()
    if train.frames(project, plan, images, training=True) != frozen['hashes']:
        raise ValueError('训练图片已修改')
    files = sorted(p for p in images.rglob('*') if p.is_file())
    if sum(p.stat().st_size for p in files) >= 255 * 1024**2:
        raise ValueError('云端训练包过大，请缩小图片或减少选图')
    # Local paths, review model, holdouts, database identifiers and file references are not serialized.
    args = train.arguments(plan, 'python', 'train', 'base', 'images', 'weights')
    adaptive = config.get('adaptive', False)
    probes = [graph(plan.model_copy(update={'samples': [review.samples[i % grid.VIEWS]], 'seed': seed}))
              for i, seed in enumerate(grid.seeds(plan.seed, adaptive))]
    payload = dict(version=2 if adaptive else 1, base=config['base_sha'], steps=plan.steps,
                   marks=[*checkpoints.intervals(plan.steps, plan.save_every), plan.steps],
                   options=args[4:], probes=probes,
                   hashes={p.relative_to(folder).as_posix(): sha(p) for p in files})
    if adaptive:
        payload['strengths'] = list(grid.LEVELS)
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()
    bundle = folder / 'input.zip'
    with zipfile.ZipFile(bundle, 'x', compression=zipfile.ZIP_DEFLATED) as out:
        out.writestr('request.json', canonical)
        for p in files:
            out.write(p, p.relative_to(folder))
    return bundle, hashlib.sha256(canonical).hexdigest()


def view_names(adaptive=False):
    return [name for name, _ in grid.manifest(0, adaptive)]


def verify_receipt(receipt, signature, cloud, seed):
    train_info, render = receipt['train'], receipt['render']
    adaptive = cloud.get('adaptive', False)
    steps = grid.steps(adaptive)
    marks = train_info['rows']
    device = train_info['device']
    if (receipt['signature'] != signature or train_info['signature'] != signature
            or device['base'] != cloud['base_sha'] or not 0 < train_info['peak_mib'] <= device['total']
            or not 0 < render['allocated_mib'] <= render['reserved_mib'] <= device['total']
            or [r['step'] for r in marks] != list(steps)
            or len(set(r['sha256'] for r in marks)) != len(steps)
            or [(r['name'], r['seed']) for r in render['rows']] != grid.manifest(seed, adaptive)):
        raise ValueError('底模、检查点或出图条件不一致')
    for part in (train_info, render):
        if not (0 < part['seconds'] <= 86400 and abs(part['ended']-part['started']-part['seconds']) < .002):
            raise ValueError('云端计时无效')
    previous = 0
    for row in marks:
        name = checkpoints.filename(row['step'] % 300)
        if (receipt['hashes'][name] != row['sha256'] or not previous < row['seconds'] <= train_info['seconds']
                or not 0 < row['peak_mib'] <= train_info['peak_mib']):
            raise ValueError('权重摘要或耗时不符')
        previous = row['seconds']
    gap = round(render['started'] - train_info['ended'], 3)
    if not 0 <= gap < 86400:
        raise ValueError('等待计时无效')
    duration = round(train_info['seconds'] + gap + render['seconds'], 3)
    return dict(receipt, adaptive=adaptive, profile=cloud['profile'], hourly_micros=cloud['hourly_micros'], gap_seconds=gap,
                seconds=duration, cost_micros=round(duration * cloud['hourly_micros'] / 3600))


def unpack(archive, checksum, signature, frozen, folder):
    from PIL import Image

    if archive.stat().st_size > 256 * 1024**2 or sha(archive) != checksum:
        raise ValueError('云端结果包大小或摘要异常')
    adaptive = frozen['cloud'].get('adaptive', False)
    expected = [*view_names(adaptive), *(checkpoints.filename(i % 300) for i in grid.steps(adaptive))]
    try:
        with zipfile.ZipFile(archive) as source:
            if (sorted(source.namelist()) != sorted(['receipt.json', *expected])
                    or source.getinfo('receipt.json').file_size > 65536
                    or sum(x.file_size for x in source.infolist()) > 256 * 1024**2):
                raise ValueError('云端回传清单异常')
            receipt = json.loads(source.read('receipt.json'))
            if sorted(receipt['hashes']) != sorted(expected):
                raise ValueError('回传摘要不全')
            data = verify_receipt(receipt, signature, frozen['cloud'], frozen['plan']['seed'])
            for name in expected:
                target = folder / name
                content = source.read(name)
                if hashlib.sha256(content).hexdigest() != receipt['hashes'][name]:
                    raise ValueError('回传文件摘要不一致')
                with target.open('xb') as fp:
                    fp.write(content)
                if name.endswith('.png'):
                    with Image.open(target, formats=['PNG']) as image:
                        if image.size != (512, 512):
                            raise ValueError('对照图尺寸错误')
                        image.load()
            return data
    except (zipfile.BadZipFile, TypeError, KeyError, OverflowError, RuntimeError) as exc:
        raise ValueError('云端回执格式错误') from exc
