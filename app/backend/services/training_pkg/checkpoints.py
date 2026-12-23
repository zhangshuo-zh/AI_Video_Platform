"""Intermediate SDXL weights and comparison lineage. Step 0 means the final file."""
from pathlib import Path


def intervals(steps: int, every: int) -> list[int]:
    if not every:
        return []
    if every >= steps or (steps - 1) // every > 5:
        raise ValueError('保存间隔必须小于总步数，最多保留 5 个中间检查点')
    return list(range(every, steps, every))


def filename(step: int) -> str:
    return f'adapter-step{step:08d}.safetensors' if step else 'adapter.safetensors'


def outputs(folder: Path, plan: dict, validate):
    """Only expose requested files. Ignore sd-scripts' duplicate at the final step."""
    steps = intervals(plan['steps'], plan.get('save_every', 0))
    files = [folder / filename(i) for i in [0, *steps]]
    if any(not f.is_file() or f.is_symlink() for f in files):
        raise ValueError('训练器未生成全部指定检查点，请核对保存间隔与日志')
    digests = [validate(f) for f in files]
    receipt = {'lora_sha256': digests[0]}
    if steps:
        receipt['checkpoints'] = {str(i): d for i, d in zip(steps, digests[1:])}
    return files, receipt


def source(jid, digest, step):
    return f'{jid}:{step}:{digest}' if step else f'{jid}:{digest}'
