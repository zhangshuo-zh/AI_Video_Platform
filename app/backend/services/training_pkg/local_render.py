"""Local ComfyUI transport for training references and A/B evaluation."""
import json
import os
import re
import sys
from pathlib import Path

from PIL import Image

import engine_launch
from repositories.engine_instances import engine_instances
import managed_storage as fs
from . import lora_training as train


def local_nodes():
    return [n for n in engine_instances.instances()
            if n['engine_code'] == 'comfyui' and n['enabled'] and engine_launch.local_instance(n)
            and re.fullmatch(r'http://(127\.0\.0\.1|localhost):[0-9]{1,5}', n['endpoint'].rstrip('/'))]


def endpoint():
    nodes = local_nodes()
    if not nodes:
        raise ValueError('请先启用本机 ComfyUI 实例，训练对照不会发给云主机')
    return nodes[0]['endpoint'].rstrip('/')


def weight_id(group, name, purpose):
    override = os.getenv(f'FASTVIDEO_{group.upper()}_DIR')
    folder = Path(override) if override else train.runtime()[2].parent / group
    try:
        return fs.identity((folder / name).resolve(strict=True))
    except (OSError, RuntimeError) as exc:
        raise ValueError(f'本机缺少{purpose}权重，请在 ComfyUI 的 {group} 目录配置 {name}') from exc


def add_node(workflow, kind, **inputs):
    """Append a node and return the first output link in ComfyUI API format."""
    key = str(max(map(int, workflow), default=0) + 1)
    workflow[key] = dict(class_type=kind, inputs=inputs)
    return [key, 0]


def graph(plan, adapter=None):
    def node(kind, **inputs):
        return {'class_type': kind, 'inputs': inputs}
    result = {'1': node('CheckpointLoaderSimple', ckpt_name=train.BASES[plan.base])}
    model = '1'
    if adapter:
        model = '2'
        result['2'] = node('LoraLoader', model=['1', 0], clip=['1', 1], lora_name=adapter,
                           strength_model=0.8, strength_clip=0.8)
    result.update({
        '3': node('CLIPTextEncode', clip=[model, 1], text=plan.samples[0].caption),
        '4': node('CLIPTextEncode', clip=[model, 1], text='blurry, low quality'),
        '5': node('EmptyLatentImage', width=plan.resolution, height=plan.resolution, batch_size=1),
        '6': node('KSampler', model=[model, 0], positive=['3', 0], negative=['4', 0],
                  latent_image=['5', 0], seed=plan.seed, steps=20, cfg=6.0,
                  sampler_name='euler', scheduler='normal', denoise=1.0),
        '7': node('VAEDecode', samples=['6', 0], vae=['1', 2]),
        '8': node('PreviewImage', images=['7', 0])})
    return result


def use_reference(workflow, name, denoise):
    workflow['9'] = dict(class_type='LoadImage', inputs=dict(image=name))
    workflow['5'] = dict(class_type='VAEEncode', inputs=dict(pixels=['9', 0], vae=['1', 2]))
    workflow['6']['inputs']['denoise'] = denoise


def render(run, folder, name, address, workflow, *, init=None, controls=None):
    output = folder / f'{name}.png'
    request = folder / f'{name}.json'
    data = dict(engine='comfyui', endpoint=address, output=str(output),
                receipt=str(folder / f'{name}.receipt.json'), workflow=workflow)
    if init:
        data['init_image'] = str(init)
    if controls:
        data['control_images'] = {key: str(path) for key, path in controls.items()}
    request.write_text(json.dumps(data))
    run([sys.executable, str(Path(__file__).resolve().parents[2] / 'engine_http_run.py'), str(request)])
    with Image.open(output) as image:
        image.verify()
    return output
