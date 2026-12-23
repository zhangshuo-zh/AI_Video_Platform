"""Server-controlled SDXL training. Requests never contain commands or filesystem roots."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

import config
import jobfiles
import managed_storage as fs
from db import transaction
from repositories import training_storage as repo, training_supplements as supplements
from . import checkpoints
from .training_images import decode, image_digest as image_digest
from repositories.jobs import jobs

PROVIDER = 'sd-scripts'
BASES = {'noobai-xl': 'noobaiXLNAIXL_epsilonPred11Version.safetensors',
         'sdxl': 'sd_xl_base_1.0.safetensors'}


class Sample(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    asset: int = Field(gt=0, le=2**63-1)
    ref: str = Field(min_length=3, max_length=512)
    caption: str = Field(min_length=1, max_length=512, pattern=r'^[^\r\n\x00]+$')


class TrainingSample(Sample):
    repeat: int = Field(default=1, ge=1, le=10, strict=True)
    crop: tuple[int, int, int, int] | None = None


class Plan(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=48, pattern=r'^[\w-]+$')
    base: Literal['noobai-xl', 'sdxl'] = 'noobai-xl'
    steps: int = Field(default=500, ge=1, le=5000)
    save_every: int = Field(default=0, ge=0, le=4999, strict=True)
    rank: Literal[4, 8, 16, 32, 64] = 16
    resolution: Literal[512, 768, 1024] = 768
    lr: float = Field(default=0.0001, ge=1e-6, le=0.001)
    seed: int = Field(default=42, ge=0, le=2147483647)
    samples: list[TrainingSample] = Field(min_length=2, max_length=100)

    @model_validator(mode='after')
    def check_interval(self):
        checkpoints.intervals(self.steps, self.save_every)
        return self


def runtime():
    home = Path(os.environ.get('FASTVIDEO_AI_HOME', Path.home() / 'AI工作台'))
    scripts = Path(os.getenv('FASTVIDEO_SD_SCRIPTS') or home / '01程序/sd-scripts')
    models = home / '02模型/ComfyUI-Shared/models'
    return (scripts / 'sdxl_train_network.py',
            Path(os.getenv('FASTVIDEO_TRAIN_PYTHON') or scripts / '.venv/bin/python'),
            Path(os.getenv('FASTVIDEO_CHECKPOINTS') or models / 'checkpoints'),
            Path(os.getenv('FASTVIDEO_LORA_DIR') or models / 'loras'))


def _base(code):
    return runtime()[2] / BASES[code]


def environment(*, cloud=False):
    script, python, _, library = runtime()
    issues = []
    if not cloud and not script.is_file():
        issues.append('未配置 sd-scripts 的 sdxl_train_network.py')
    if not cloud and (not python.is_file() or not os.access(python, os.X_OK)):
        issues.append('缺少可执行的训练 Python')
    elif not cloud and script.is_file():
        try:
            check = subprocess.run([str(python), '-I', '-c',
                'import importlib.util as u,sys; sys.exit(not all(u.find_spec(x) for x in '
                '("torch","accelerate","diffusers","transformers","safetensors")))'],
                timeout=8, capture_output=True)
            if check.returncode:
                issues.append('训练 Python 缺少依赖')
        except (OSError, subprocess.TimeoutExpired):
            issues.append('训练 Python 检查超时或不可用')
    if library.is_symlink() or not library.is_dir() or not os.access(library, os.W_OK):
        issues.append('ComfyUI LoRA 目录不可写')
    if shutil.disk_usage(config.DB_PATH.parent).free < 2 * 1024**3:
        issues.append('可用空间不足 2 GiB')
    return {'issues': issues, 'bases': {code: _base(code).is_file() for code in BASES}}


def inventory(project):
    assets = repo.assets(project)
    approved = {}
    for row in supplements.rows(project, approved=True):
        aid = row['asset_id']
        spec = row['spec']
        if aid not in assets:
            continue
        refs = assets[aid][1]
        if spec['slot'] == 'correct' and spec['anchor'] in refs:
            refs.remove(spec['anchor'])
        refs.append(row['ref'])
        approved[row['ref']] = row
    return assets, approved


def dashboard(project):
    sources, approved = inventory(project)
    assets = [dict(asset=key, caption=approved[ref]['spec']['caption'] if ref in approved else name, ref=ref)
              for key, (name, refs) in sources.items() for ref in refs
              if isinstance(ref, str) and ref.startswith(f'{key}/')]
    tasks = repo.tasks(project, PROVIDER)
    return dict(**environment(), assets=assets, tasks=tasks)


def frames(project, plan, target=None, *, origins=None, observe=None, training=False):
    """Use the same verified pixels for diagnostics, preflight, worker export and review."""
    assets, approved = inventory(project)
    hashes: list[str] = []
    pixels = 0
    for i, item in enumerate(plan.samples):
        if item.ref not in assets.get(item.asset, ('', []))[1] or not item.ref.startswith(f'{item.asset}/'):
            raise ValueError('图片不属于当前项目资产或已移除')
        with fs.locked(config.FILES_DIR, item.ref, exclusive=False) as (_, src, verify):
            normalized = decode(src, remaining=300000000 - pixels)
            pixels += normalized.width * normalized.height
            origin = image_digest(normalized)
            if item.ref in approved:
                row = approved[item.ref]
                if origin != row['proof']:
                    raise ValueError('补图内容与审核结果不一致')
                if origins is not None:
                    origins.update(row['spec']['parents'])
            if origins is not None:
                origins.add(origin)
            crop = getattr(item, 'crop', None)
            if crop:
                x, y, right, bottom = crop
                if (min(x, y) < 0 or right > normalized.width or bottom > normalized.height
                        or min(right-x, bottom-y) < 256):
                    raise ValueError('裁切区域超出原图或短边不足 256 像素')
                normalized = normalized.crop(crop)
            digest = image_digest(normalized) if crop else origin
            if observe:
                observe(i, normalized, origin, digest)
            elif digest in hashes:
                raise ValueError(f'第 {i+1} 张与第 {hashes.index(digest)+1} 张重复，请取消其中一张')
            hashes.append(digest)
            if target:
                dest = target / f'{item.repeat}_subject' if training else target
                dest.mkdir(exist_ok=True)
                normalized.save(dest / f'{i:03}.png')
                (dest / f'{i:03}.txt').write_text(item.caption, encoding='utf-8')
            verify()
    return hashes


def prepare(project, plan, *, cloud=False):
    hashes = frames(project, plan)
    state = environment(cloud=True) if cloud else environment()
    problems = state['issues']
    if not state['bases'][plan.base]:
        problems.append('所选底模不存在')
    if problems:
        return None, problems
    # Preserve old idempotency keys when all images have default sampling.
    snapshot = plan.model_dump()
    if not plan.save_every:
        snapshot.pop('save_every')
    for sample in snapshot['samples']:
        if sample['repeat'] == 1:
            del sample['repeat']
        if sample['crop'] is None:
            del sample['crop']
    return dict(plan=snapshot, hashes=hashes, base=fs.identity(_base(plan.base).resolve())), []


def submit(project, user_id, plan):
    frozen, issues = prepare(project, plan)
    if not frozen:
        raise ValueError('，'.join(issues))
    signature = hashlib.sha256(json.dumps(frozen, sort_keys=True).encode()).hexdigest()
    with transaction() as c:
        previous = repo.active(c, project, PROVIDER, signature)
        if previous:
            return previous['id']
        return jobs.create(dict(project_id=project, execution_mode='local', capability='image', kind='image',
                                provider_code=PROVIDER, model_code=plan.base, params=frozen, created_by=user_id,
                                source_version=signature, prompt_snapshot=plan.name))['id']


def command(job, folder):
    frozen = json.loads(job['params_json'])
    plan = Plan.model_validate(frozen['plan'])
    base = _base(plan.base)
    if fs.identity(base.resolve()) != frozen['base'] or environment()['issues']:
        raise ValueError('底模或训练环境发生变化，请重新预检')
    dataset = folder / 'images'
    dataset.mkdir(parents=True)
    if frames(job['project_id'], plan, dataset, training=True) != frozen['hashes']:
        raise ValueError('训练图片发生变化，请重新提交')
    script, python, _, _ = runtime()
    return arguments(plan, python, script, base, dataset, folder)


def arguments(plan, python, script, base, dataset, folder):
    """Same training recipe on Apple Silicon and the managed CUDA runner."""
    return [str(python), str(script), '--pretrained_model_name_or_path', str(base),
            '--train_data_dir', str(dataset), '--caption_extension', '.txt',
            '--output_dir', str(folder), '--output_name', 'adapter', '--save_model_as', 'safetensors',
            '--network_module', 'networks.lora', '--network_dim', str(plan.rank),
            '--network_alpha', str(plan.rank), '--max_train_steps', str(plan.steps),
            '--resolution', str(plan.resolution), '--learning_rate', str(plan.lr),
            '--train_batch_size', '1', '--seed', str(plan.seed), '--optimizer_type', 'AdamW',
            '--network_train_unet_only', '--gradient_checkpointing', '--max_data_loader_n_workers', '0',
            *(['--save_every_n_steps', str(plan.save_every)] if plan.save_every else [])]


def adapter_name(plan, jid, digest, step=0):
    if step:
        return f'{plan.name}-{jid}-s{step}-{digest[:10]}.safetensors'
    return f'{plan.name}-{jid}-{digest[:10]}.safetensors'


def validate(path):
    """Check the tensor table and contiguous payload before making an adapter visible."""
    size = fs.identity(path)[2]
    with path.open('rb') as stream:
        n = int.from_bytes(stream.read(8), 'little')
        if not 2 <= n <= min(size - 9, 8 * 1024**2) or size > 2 * 1024**3:
            raise ValueError('权重头或文件长度无效')
        table = json.loads(stream.read(n))
        if not isinstance(table, dict):
            raise ValueError('权重头无效')
        table.pop('__metadata__', None)
        offsets = []
        pair: dict[str, dict[str, list[int]]] = {}
        for name, tensor in table.items():
            if not isinstance(tensor, dict) or not name.startswith('lora_'):
                raise ValueError('不是 LoRA 张量')
            width = {'F16': 2, 'BF16': 2, 'F32': 4}.get(str(tensor.get('dtype')))
            shape = tensor.get('shape')
            interval = tensor.get('data_offsets')
            if (not width or not isinstance(shape, list) or len(shape) > 5
                    or not all(type(i) is int and 0 < i <= 1000000 for i in shape)
                    or not isinstance(interval, list) or len(interval) != 2
                    or not all(type(i) is int for i in interval)
                    or interval[1] - interval[0] != math.prod(shape) * width):
                raise ValueError('权重张量范围不合法')
            offsets.append(interval)
            matched = re.fullmatch(r'(.+)\.lora_(up|down)\.weight', name)
            if matched and len(shape) >= 2:
                pair.setdefault(matched[1], {})[matched[2]] = shape
        cursor = 0
        for start, end in sorted(offsets):
            if start != cursor:
                raise ValueError('张量重叠或缺失')
            cursor = end
        if (cursor != size - n - 8 or not pair or any('up' not in t or 'down' not in t
                or t['up'][1] != t['down'][0] for t in pair.values())):
            raise ValueError('LoRA 上下矩阵缺失或维度不符')
        stream.seek(0)
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def candidate(project, jid, step=0):
    row = jobs.get(jid)
    if not row or row['project_id'] != project or row['provider_code'] != PROVIDER or row['status'] != 'succeeded':
        raise ValueError('仅可操作本项目训练成功的候选')
    meter = json.loads(row['resources_json'])
    if step:
        plan = Plan.model_validate(json.loads(row['params_json'])['plan'])
        if step not in checkpoints.intervals(plan.steps, plan.save_every):
            raise ValueError('该训练没有指定检查点')
        expected = meter.get('checkpoints', {}).get(str(step))
    else:
        expected = meter.get('lora_sha256')
    path = fs.checked(jobfiles.JOBS_DIR, f'{jid}/outputs/{checkpoints.filename(step)}')
    digest = validate(path)
    if expected != digest:
        raise ValueError('候选摘要变化，禁止使用')
    return row, path, digest
