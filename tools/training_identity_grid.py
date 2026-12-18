"""Build a paired SDXL identity grid using the platform's graph builders. No uploads."""
import argparse
from copy import deepcopy
import json
import re
from pathlib import Path

from training_pose_grid import cases
from services.training_pkg import identity_control

ARMS = ('baseline', 'global', 'portrait', 'dual', 'face')


def paired(base, adapter, prompt, seeds, portrait, detail, *, include_soft=False):
    if not all(re.fullmatch(r'[\w.-]+\.png', name) for name in (portrait, detail)):
        raise ValueError('请选择两张不同的 PNG 输入文件名')
    if len({portrait.casefold(), detail.casefold(), 'depth-left.png', 'depth-right.png'}) != 4:
        raise ValueError('请选择两张不同的 PNG 输入文件名')
    for row in cases(base, adapter, prompt, seeds):
        if row['mode'] != 'depth':
            continue
        for arm in (*ARMS, 'soft') if include_soft else ARMS:
            graph = deepcopy(row['workflow'])
            if arm != 'baseline':
                images = {'portrait': portrait}
                if arm == 'dual':
                    images['detail'] = detail
                identity_control.apply(graph, 'portrait' if arm == 'dual' else arm, images)
            yield dict(row, mode=arm, key=f"{row['seed']}-{row['side']}-{arm}", workflow=graph)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('--base', choices=['noobai-xl', 'sdxl'], default='noobai-xl')
    parser.add_argument('--adapter', required=True)
    parser.add_argument('--prompt', required=True)
    parser.add_argument('--seeds', type=int, nargs='+', required=True)
    parser.add_argument('--portrait', required=True)
    parser.add_argument('--detail', required=True)
    parser.add_argument('--include-soft', action='store_true', help='also compare regional Plus at 0.25')
    args = parser.parse_args()
    rows = list(paired(args.base, args.adapter, args.prompt, args.seeds, args.portrait, args.detail, include_soft=args.include_soft))
    args.dest.mkdir(parents=True, exist_ok=False)
    (args.dest/'cases.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{len(rows)} workflows. Supply the references, depth-left.png and depth-right.png in ComfyUI input.')


if __name__ == '__main__':
    main()
