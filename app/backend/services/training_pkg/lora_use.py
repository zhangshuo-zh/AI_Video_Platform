"""Release gate for adapters managed by the local training center."""
import json
import unicodedata

from repositories import training_storage as repo
from services.errors import JobInvalid
from . import lora_training as train


def _selected(params):
    yield params.get('lora'), params.get('checkpoint') or ''
    raw = params.get('workflow_json')
    if not isinstance(raw, str) or not raw:
        return
    try:
        graph = json.loads(raw)
    except ValueError:
        return
    if isinstance(graph, dict):
        for node in graph.values():
            if isinstance(node, dict) and isinstance(node.get('inputs'), dict):
                yield node['inputs'].get('lora_name'), None


def check_release(params, project_id=None):
    for selected, base in _selected(params):
        if not isinstance(selected, str) or not selected.strip():
            continue
        selected = selected.strip()
        name = unicodedata.normalize('NFC', selected.replace(chr(92), '/').split('/')[-1])
        if name.lower().startswith('fv-preview-'):
            raise JobInvalid('临时 LoRA 仅限训练中心对照')
        row = repo.registered(name)
        if not row:
            continue
        if project_id is not None and row['project_id'] != project_id:
            raise JobInvalid('不能使用其他项目的训练权重')
        if row['tier'] != 'release':
            raise JobInvalid('该 LoRA 为试验版，请先在训练中心完成审核并发布正式版')
        if selected != row['name']:
            raise JobInvalid('请使用训练中心登记的正式版完整文件名')
        if base is not None and train.BASES.get(row['base']) != base:
            raise JobInvalid('请选择与正式版训练时一致的底模')
        try:
            digest = train.validate(train.runtime()[3] / selected)
        except (OSError, ValueError) as exc:
            raise JobInvalid('已发布 LoRA 文件不可用，请核验') from exc
        if digest != row['digest']:
            raise JobInvalid('已发布 LoRA 文件已变化，请核验')
