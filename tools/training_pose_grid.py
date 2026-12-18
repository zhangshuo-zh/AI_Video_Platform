"""Prepare reproducible ComfyUI API graphs. No network, model copies, or image uploads."""
import argparse
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/backend'))
from services.training_pkg import local_render, lora_training, pose_control, sample_slots  # noqa: E402


def cases(base, adapter, prompt, seeds, *, anchor=False):
    if (not seeds or len(set(seeds)) != len(seeds) or any(not 0 <= s < 2**63 for s in seeds)
            or prompt.count('{side}') + prompt.count('{target}') != 1):
        raise ValueError('须使用不重复的有效种子，提示词恰含一个 {side} 或 {target}')
    if adapter and not re.fullmatch(r'[\w.-]+\.safetensors', adapter):
        raise ValueError('仅接受本机已安装的 LoRA 文件名')
    for seed in seeds:
        for side, other in (('left', 'right'), ('right', 'left')):
            plan = SimpleNamespace(base=base, seed=seed, resolution=pose_control.SIZE[1],
                                   samples=[SimpleNamespace(caption=prompt.replace('{side}', side).replace(
                                       '{target}', sample_slots.target(side)['prompt']))])
            for mode, preset in pose_control.PRESETS.items():
                graph = local_render.graph(plan, adapter)
                graph['5']['inputs'].update(width=pose_control.SIZE[0])
                if anchor:
                    local_render.use_reference(graph, f'anchor-{other}.png', .82)
                    # The CLI expects 3:4 anchors. The platform fits them before upload.
                    graph['10'] = dict(class_type='ImageScale', inputs=dict(
                        image=['9', 0], upscale_method='lanczos', width=pose_control.SIZE[0],
                        height=pose_control.SIZE[1], crop='disabled'))
                    graph['5']['inputs']['pixels'] = ['10', 0]
                if preset:
                    pose_control.apply(graph, mode, {name: f'{name}-{side}.png' for name in preset})
                yield dict(key=f'{seed}-{side}-{mode}', side=side, seed=seed, mode=mode, workflow=graph)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('--prompt', required=True, help='One {side} (left/right) or {target} (training pose prompt)')
    parser.add_argument('--base', choices=list(lora_training.BASES), default='noobai-xl')
    parser.add_argument('--adapter')
    parser.add_argument('--anchor', action='store_true', help='Use the opposite 3:4 anchor-left/right.png as img2img input')
    parser.add_argument('--seeds', nargs='+', type=int, required=True)
    args = parser.parse_args()
    jobs = list(cases(args.base, args.adapter, args.prompt, args.seeds, anchor=args.anchor))
    args.dest.mkdir(parents=True, exist_ok=False)
    for side in pose_control.KEYPOINTS:
        pose_control.skeleton(side).save(args.dest / f'openpose-{side}.png')
    (args.dest/'cases.json').write_text(json.dumps(jobs, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{len(jobs)} workflows. Supply depth-left.png and depth-right.png in ComfyUI input.')


if __name__ == '__main__':
    main()
