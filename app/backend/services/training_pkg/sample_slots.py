"""Pose and detail targets shared by diagnosis, prompting and review."""
from .dataset_labels import FIELDS, CODES

SLOTS = {
    'correct': ('修正正面', 'full body, front view, correct belt attachments, preserve hairpin orientation',
                '正面', '全身'),
    'front': ('正面全身', 'full body, front view, standing', '正面', '全身'),
    'back': ('背面全身', 'full body, from behind, standing', '背面', '全身'),
    'left': ('朝左侧身', 'full body, standing, in profile, facing left, one eye visible', '左侧', '全身'),
    'right': ('朝右侧身', 'full body, walking, in profile, facing right, one eye visible', '右侧', '全身'),
    'oblique_left': ('左斜侧半身', 'upper body, three-quarter view, facing left', '左斜侧', '半身'),
    'oblique_right': ('右斜侧半身', 'upper body, three-quarter view, facing right', '右斜侧', '半身'),
    'smile': ('自然微笑特写', 'portrait, gentle smile, closed mouth, natural expression', None, '近景'),
    'waist': ('道具特写', 'close-up of accessory, attachment point, costume detail, cropped torso', None, '局部'),
    'grip': ('握持动作', 'upper body, holding prop, fingers wrapped around grip, visible hand contact', None, '半身'),
}
EXPRESSIONS = dict(zip(FIELDS['expression'][:7], CODES['expression'].split()[:7]))
PROP = {'waist': '特写', 'grip': '手持'}


def target(key, expression=None):
    label, prompt, view, frame = SLOTS[key]
    tags = {'frame': frame}
    if view:
        tags['view'] = view
    if key == 'smile':
        tags['expression'] = '微笑'
    if key in PROP:
        tags['prop'] = PROP[key]
    if expression:
        label += ' · ' + expression
        prompt += ', ' + EXPRESSIONS[expression]
        tags['expression'] = expression
    return dict(slot=key, label=label, prompt=prompt, tags=tags)


def suggest(rows, require_prop):
    training = [r['tags'] for r in rows if not r['holdout']]
    if not training:
        return []
    known = {t['expression'] for t in training}
    emotions = list(dict.fromkeys(r['tags']['expression'] for r in rows
                    if r['holdout'] and r['tags']['expression'] in EXPRESSIONS
                    and r['tags']['expression'] not in known))
    need_smile = any(r['holdout'] and r['tags']['expression'] == '微笑' for r in rows)
    result = []
    for key in SLOTS:
        if key == 'correct' or (key in PROP and not require_prop):
            continue
        if key == 'smile' and not need_smile:
            continue
        tags = target(key)['tags']
        if key in PROP and any(t['prop'] == PROP[key] for t in training):
            continue
        if any(all(t[k] == v for k, v in tags.items()) for t in training):
            continue
        expression = emotions.pop(0) if key.startswith('oblique_') and emotions else None
        result.append(target(key, expression))
    return result
