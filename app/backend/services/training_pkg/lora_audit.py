"""Local-only, reference-based LoRA review shared by experiments and workers."""
from __future__ import annotations

import time

from pydantic import BaseModel, ConfigDict, Field

from .training_images import distance, jpeg, recognize, resolve, thumbnail
from services.asset_vision_transport import _VisionError
from . import lora_training as train

VIEWS = ('正面', '侧身', '表情')
IDENTITY = ('face', 'hair', 'ornament', 'costume')
FIELDS = (*IDENTITY, 'pose', 'expression', 'prop')
OPTIONS = ['match', 'mismatch', 'uncertain']
INSTRUCTION = """图一是角色设定参考图，图二是待审生成图。独立逐项核对脸型五官 face、发色发型 hair、
头饰及额饰 ornament、衣服颜色领型纹样 costume、身体朝向与景别 pose、表情 expression、
手持或腰间道具 prop。只有可见且相符才给 match，明显不同或缺失给 mismatch，遮挡、看不清、
两张都无道具给 uncertain。不要仅凭画风或性别相同判相符。仅返回 JSON。"""


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    model: str = Field(pattern='^[0-9a-f]{64}$')
    samples: list[train.Sample] = Field(min_length=3, max_length=3)
    require_prop: bool = True


def freeze(project, frozen, review, folder=None):
    plan = train.Plan.model_validate(frozen['plan'])
    if len({x.asset for x in plan.samples + review.samples}) != 1:
        raise ValueError('训练和留出图必须属于同一角色')
    if len({' '.join(x.caption.casefold().split()) for x in review.samples}) != len(VIEWS):
        raise ValueError('请为正面、侧身和表情分别填写不同提示词')
    origins: set[str] = set()
    if train.frames(project, plan, folder, origins=origins) != frozen['hashes']:
        raise ValueError('训练集已变化，请重新训练')
    refs = folder / 'heldout' if folder else None
    if refs:
        refs.mkdir(exist_ok=True)
    approved = train.inventory(project)[1]
    if any(x.ref in approved for x in review.samples):
        raise ValueError('补图仅供训练，不能作为独立留出图')
    hashes = train.frames(project, review, refs)
    if set(hashes).intersection(origins.union(frozen['hashes'])):
        raise ValueError('留出图与训练集重复，请选择未参加训练的图片')
    return dict(spec=review.model_dump(), hashes=hashes)


def inspect_pair(address: tuple[str, str], reference, output, deadline):
    return recognize(address, [jpeg(reference), jpeg(output)], INSTRUCTION, dict.fromkeys(FIELDS, OPTIONS), deadline)


def scorecard(report, require_prop=True):
    """Count only visible matches. Keep uncertainty and the actual release gate separate."""
    if not report or not isinstance(report.get('rows'), list) or len(report['rows']) != 3:
        return None
    rows = report['rows']

    def counts(values):
        return dict(total=len(values), **{key: values.count(key) for key in OPTIONS})

    try:
        dims = [row['dimensions'] for row in rows]
        score = counts([d[key] for d in dims for key in IDENTITY])
        required = counts([d[k] for i, d in enumerate(dims) for k in required_fields(i, require_prop)])
        return dict(identity=score, required=required, by_dimension={key: counts([d[key] for d in dims])
                    for key in FIELDS}, nearest=min(row['train_mae'] for row in rows),
                    separation=min(row['other_mae'] for row in rows),
                    effect=min(row['pair_mae'] for row in rows))
    except (KeyError, TypeError):
        return None


def required_fields(i, require_prop):
    fields = ['face', 'hair', 'costume', 'pose']
    if i == 0:
        fields.append('ornament')
    if i == 1 and require_prop:
        fields.append('prop')
    if i == 2:
        fields.append('expression')
    return fields


def flags(rows, require_prop):
    reasons = []
    for i, row in enumerate(rows):
        if row['train_mae'] <= 4:
            reasons.append('疑似复刻训练图')
        if row['pair_mae'] <= 1:
            reasons.append('叠加效果不明显')
        if row['other_mae'] <= 4:
            reasons.append('跨提示词画面雷同')
        required = required_fields(i, require_prop)
        if any(row['dimensions'][key] != 'match' for key in required):
            reasons.append(VIEWS[i] + '关键项不符或证据不足')
    return list(dict.fromkeys(reasons))


def evaluate(address, train_paths, refs, pairs, require_prop, check=lambda: None):
    if len(refs) != 3 or len(pairs) != 3 or not train_paths:
        raise ValueError('需要训练集和三组独立留出对照')
    source = [thumbnail(path, 64) for path in train_paths]
    outputs = [thumbnail(after, 64) for _, after in pairs]
    rows = []
    for i, (before, after) in enumerate(pairs):
        check()
        try:
            dimensions = inspect_pair(address, refs[i], after, time.monotonic() + 110)
        except (_VisionError, ValueError, OSError):
            dimensions = dict.fromkeys(FIELDS, 'uncertain')
        rows.append(dict(view=VIEWS[i], dimensions=dimensions,
                         train_mae=min(distance(outputs[i], x) for x in source),
                         pair_mae=distance(outputs[i], thumbnail(before, 64)),
                         other_mae=min(distance(outputs[i], x) for j, x in enumerate(outputs) if j != i)))
    return dict(version=1, model=address[1], rows=rows, flags=flags(rows, require_prop))


def eligible(report, review):
    try:
        rows = report['rows']
        return (report['version'] == 1 and not report['flags']
                and [row['view'] for row in rows] == list(VIEWS)
                and all(set(row['dimensions']) == set(FIELDS)
                        and all(v in OPTIONS for v in row['dimensions'].values())
                        and all(0 <= row[k] <= 255 for k in ('train_mae', 'other_mae', 'pair_mae')) for row in rows)
                and not flags(rows, review.require_prop))
    except (KeyError, TypeError, ValueError):
        return False


def review_outputs(spec, folder, files, check):
    """Run vision only after the temporary ComfyUI preview has been retired."""
    review = Review.model_validate(spec['spec'])
    check()
    return evaluate(resolve(review.model), sorted(folder.glob('[0-9][0-9][0-9].png')),
                    [folder / 'heldout' / f'{i:03}.png' for i in range(len(VIEWS))],
                    list(zip(files[::2], files[1::2], strict=True)), review.require_prop, check)
