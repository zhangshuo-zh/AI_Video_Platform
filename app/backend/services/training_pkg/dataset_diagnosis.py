"""Read-only inspection of a proposed character split; no training task or filesystem export."""
from __future__ import annotations

from collections import Counter
from itertools import combinations
import json

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator

from repositories import training_storage as repo
from services.asset_vision_transport import _VisionError
from . import dataset_labels as labels, lora_training as train, training_images, sample_slots

UNKNOWN = '待核对'


class Item(train.TrainingSample):
    caption: str = Field(default='', max_length=512)
    holdout: bool = False
    proof: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    observed: list[dict[str, str]] = Field(default_factory=list, max_length=2)
    corrections: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode='after')
    def valid_tags(self):
        if self.observed and (len(self.observed) != 2 or any(set(d) != set(labels.OPTIONS) for d in self.observed)):
            raise ValueError('识别结果不完整')
        for tags in (*self.observed, self.corrections):
            if tags and (not self.proof or any(v not in labels.OPTIONS.get(k, ()) for k, v in tags.items())):
                raise ValueError('逐图标签缺少图片摘要或超出选项范围')
        if self.holdout and self.repeat != 1:
            raise ValueError('留出图不参与重复采样')
        return self


class Dataset(BaseModel):
    model_config = ConfigDict(extra='forbid')
    samples: list[Item] = Field(min_length=1, max_length=103)
    model: str | None = Field(default=None, pattern='^[0-9a-f]{64}$')
    require_prop: bool = True


def purpose_tags(purpose):
    result = {}
    if '表情' in purpose:
        for value in labels.FIELDS['expression'][:7]:
            if value in purpose:
                result['expression'] = value
                break
    if '侧面' in purpose:
        result['view'] = '侧面未定向'
    elif '背面' in purpose:
        result['view'] = '背面'
    elif '正面' in purpose:
        result['view'] = '正面'
    if '面部特写' in purpose:
        result['frame'] = '近景'
    return result


def combine(item, purpose, observed):
    marked = {} if item.crop else purpose_tags(purpose)
    tags = dict.fromkeys(labels.OPTIONS, UNKNOWN)
    issues = []
    if observed:
        detail, pose = observed
        for key in tags:
            first, second = detail[key], pose[key]
            if key in ('collar', 'pattern', 'belt') and first != UNKNOWN:
                tags[key] = first
            elif key == 'expression' and first == '不可见' and second != UNKNOWN:
                tags[key] = second
            elif UNKNOWN in (first, second) or first == second:
                tags[key] = first if first != UNKNOWN else second
            elif key == 'view' and '侧面未定向' in (first, second) and {first, second} & {'左侧', '右侧'}:
                tags[key] = second if first == '侧面未定向' else first
            else:
                issues.append(key)
                # Leave disagreements unconfirmed until the operator inspects the source.
    for key, value in marked.items():
        if value == '侧面未定向' and tags[key] in ('左侧', '右侧'):
            continue
        if tags[key] not in (value, UNKNOWN) and key not in issues:
            issues.append(key)
        tags[key] = value
    tags.update(item.corrections)
    return tags, [key for key in issues if key not in item.corrections]


def similarities(rows, thumbs):
    """Do not equate a similar layout with identical pixels or delete useful expression variants."""
    result = []
    for i, j in combinations(range(len(rows)), 2):
        a, b = rows[i], rows[j]
        if a['proof'] == b['proof']:
            kind = '像素重复'
        elif a['source'] == b['source']:
            kind = '同源裁切'
        else:
            if abs(a['ratio'] / b['ratio'] - 1) > .12:
                continue
            if training_images.distance(thumbs[i], thumbs[j]) > 18:
                continue
            kind = '构图相近'
        result.append(dict(a=i, b=j, kind=kind, split=a['holdout'] != b['holdout']))
    return result


def stats(rows):
    def count(group):
        return dict(files=len(group), sources=len({r['source'] for r in group}),
                    draws=sum(r['repeat'] for r in group if not r['holdout']))
    return dict(**count(rows), coverage={
        k: {v: count([r for r in rows if r['tags'][k] == v]) for v in values
            if any(r['tags'][k] == v for r in rows)} for k, values in labels.OPTIONS.items()})


def advice(rows, pairs, require_prop):
    training = [r for r in rows if not r['holdout']]
    held = [r for r in rows if r['holdout']]
    tips = []
    if any(p['kind'] == '像素重复' or (p['split'] and p['kind'] == '同源裁切') for p in pairs):
        tips.append('先处理像素重复或跨组同源。留出原图与它的裁切不能分到训练和验证两边。')
    if not training:
        return tips + ['当前没有训练图，请先选择同一角色的独立原图。']

    def values(key):
        return {r['tags'][key] for r in training}

    if any(r['conflicts'] for r in rows):
        tips.append('先核对用途与识别冲突的图片，确认方向和表情后重新统计。')
    if any(r['tags']['view'] == UNKNOWN and r['tags']['frame'] != '局部' for r in training):
        tips.append('有图片朝向待核对。先看原图补标，未确认的方向不计入已有覆盖。')
    missing = [v for v in ('正面', '左侧', '右侧', '左斜侧', '右斜侧', '背面') if v not in values('view')]
    if missing:
        tips.append('未确认覆盖的视角有' + '、'.join(missing) + '。各补 1 张独立原图，正侧面拍全身，斜侧拍约 45° 半身。')
    only_held = [r['tags']['expression'] for r in held if r['tags']['expression'] not in
                 values('expression') | {UNKNOWN, '不可见', '其他'}]
    if only_held:
        tips.append('仅在留出组出现的' + '、'.join(dict.fromkeys(only_held)) +
                    '各另补 1 张不同机位的训练图，保留现有验证图。')
    if not values('expression') - {UNKNOWN, '不可见', '其他'}:
        tips.append('没有可确认的表情标签。核对近景，优先补平静、微笑和情绪变化各 1 张。')
    elif not any(r['tags']['view'] in ('左斜侧', '右斜侧', '左侧', '右侧')
                 and r['tags']['expression'] not in (UNKNOWN, '不可见') for r in training):
        tips.append('已标注表情缺少侧向变化。让两张斜侧半身图分别承担两种不同表情，避免只堆正脸。')
    for key, label in [('collar', '领口'), ('pattern', '衣纹'), ('belt', '腰带')]:
        sources = {r['source'] for r in training if r['tags'][key] == '可见'}
        if len(sources) < 2:
            tips.append(f'{label}只确认了 {len(sources)} 个原图来源。优先让新侧身或半身图看清{label}。')
    if len({r['source'] for r in training if r['tags']['frame'] == '全身'}) < 2:
        tips.append('服装全身图不足两个独立来源。补正背全身对照，确保衣摆、鞋履和腰带都在画内。')
    if require_prop:
        if '完整' not in values('prop'):
            tips.append('未确认完整道具。补 1 张带全貌和佩戴位置的全身图。')
        if '特写' not in values('prop'):
            tips.append('补 1 张独立道具特写，保留连接点和材质，别只裁原全身图。')
        if '手持' not in values('prop'):
            tips.append('补 1 张手握道具的动作图，清楚呈现手指、握点和受力方向。')
    if any(p['kind'] == '构图相近' for p in pairs):
        tips.append('逐对看相近构图。有表情差异可以保留，跨组相近时建议另加不同背景或机位的验证图。')
    return tips


def appearance_guide(raw, rows, require_prop):
    """Surface declared details alongside image evidence; never infer placement from a caption."""
    attrs = json.loads(raw or '{}')
    if not isinstance(attrs, dict):
        return {}
    keys = ('outfit', 'accessories') if require_prop else ('outfit',)
    guide = {k: attrs[k][:512] for k in keys if isinstance(attrs.get(k), str) and attrs[k].strip()}
    detail = guide.get('accessories', '')
    if '左' in detail or '右' in detail:
        guide['compare'] = [i for i, row in enumerate(rows)
                            if row['tags']['view'] in ('正面', '背面')
                            and row['tags']['frame'] in ('全身', '半身')]
    return guide


def diagnose(project, dataset):
    items = dataset.samples
    if len({x.asset for x in items}) != 1:
        raise ValueError('请一次诊断同一角色的图片')
    if sum(not x.holdout for x in items) > 100 or sum(x.holdout for x in items) > 3:
        raise ValueError('最多 100 张训练图和 3 张留出图')
    if dataset.model and len(items) != 1:
        raise ValueError('本机识别请逐张执行')
    asset = repo.character(project, items[0].asset)
    if not asset:
        raise ValueError('请选择当前项目中的角色资产')
    approved = train.inventory(project)[1]
    purposes = json.loads(asset['image_purposes'] or '{}')
    rows = []
    thumbs = []
    vision_input = []

    def collect(index, image, source, proof):
        item = items[index]
        if item.proof and item.proof != proof:
            raise ValueError('图片内容已变化，请清除旧标签后重新诊断')
        if dataset.model:
            vision_input.append(image)
        thumbs.append(image.resize((32, 32), Image.Resampling.LANCZOS))
        rows.append(dict(proof=proof, source=source, holdout=item.holdout, repeat=item.repeat,
                         ratio=image.width/image.height, purpose=purposes.get(item.ref, '')))

    train.frames(project, dataset, observe=collect)
    held = {r['source'] for r in rows if r['holdout']}
    for item, row in zip(items, rows):
        if item.ref in approved:
            if item.holdout:
                raise ValueError('补图仅供训练，不能作为独立留出图')
            spec = approved[item.ref]['spec']
            if held.intersection(spec['parents']):
                raise ValueError('补图参考来源不能作为独立留出图')
            row['purpose'] = spec['label']
    for item, row in zip(items, rows):
        observed = item.observed
        if dataset.model:
            try:
                observed = labels.inspect(training_images.resolve(dataset.model), vision_input[0])
            except _VisionError as exc:
                raise ValueError('本机视觉模型无法完成识别，已完成的图片可以继续使用') from exc
        tags, conflicts = combine(item, row['purpose'], observed)
        if item.ref in approved and not item.crop:
            for key, value in approved[item.ref]['spec']['tags'].items():
                if key not in item.corrections:
                    if tags[key] not in (UNKNOWN, value) and key not in conflicts:
                        conflicts.append(key)
                    tags[key] = value
        row.update(tags=tags, observed=observed, conflicts=conflicts, corrections=item.corrections)
    pairs = similarities(rows, thumbs)
    train_rows = [row for row in rows if not row['holdout']]
    training = stats(train_rows)
    holdout = stats([row for row in rows if row['holdout']])
    counts: Counter[str] = Counter()
    for row in train_rows:
        counts[row['source']] += row['repeat']
    shares = [dict(index=next(i for i, r in enumerate(rows) if r['source'] == source and not r['holdout']),
                   draws=n, share=round(n*100/training['draws'], 1)) for source, n in counts.most_common()]
    tips = advice(rows, pairs, dataset.require_prop)
    if len(shares) >= 3 and shares[0]['draws'] * 3 > training['draws']:
        tips.insert(0, f"第 {shares[0]['index']+1} 张及同源图占 {shares[0]['share']}%。"
                    '先降低重复次数，补齐其他方向后再比较。')
    if any(r['tags']['view'] in ('左侧', '右侧', '侧面未定向') for r in rows if r['holdout']) and not (
            {'左侧', '右侧', '侧面未定向'} & set(training['coverage']['view'])):
        tips.insert(0, '侧面只在留出组确认，不能移回训练。请补左右各一张独立侧身全身图。')
    return dict(rows=rows, training=training, holdout=holdout, shares=shares, pairs=pairs, tips=tips,
                slots=sample_slots.suggest(rows, dataset.require_prop),
                options=labels.OPTIONS,
                guide=appearance_guide(asset['appearance_attrs'], rows, dataset.require_prop))
