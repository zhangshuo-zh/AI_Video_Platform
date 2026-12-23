"""Prepare comparable, offline 0.80 LoRA workflows for both profile directions."""
import argparse
import sys
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/backend'))
from services.training_pkg import character_constraints as constraints, profile_plan, sample_slots  # noqa: E402


def paired(base, adapter, attributes, seeds):
    if not seeds or len(set(seeds)) != len(seeds) or any(not 0 <= s <= 2147483647 for s in seeds):
        raise ValueError('请使用不重复的有效种子')
    for seed in seeds:
        for side in (['left', 'right'] if not attributes.focus else [attributes.hip]):
            prompt = (f"{attributes.trigger}, solo, {attributes.face}, {sample_slots.target(side)['prompt']}, "
                      f'{attributes.hair}, {attributes.garment}, {attributes.crown}, {attributes.sword}, plain gray background, 3d')
            for arm in (profile_plan.ARMS[2:] if attributes.focus else profile_plan.ARMS):
                graph = profile_plan.workflow(base, adapter, attributes, seed, side, arm, prompt)
                yield dict(key=f'{seed}-{side}-{arm}', side=side, seed=seed, mode=arm, workflow=graph)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dest', type=Path)
    parser.add_argument('--base', choices=['noobai-xl', 'sdxl'], default='noobai-xl')
    parser.add_argument('--adapter', required=True)
    parser.add_argument('--attributes', type=Path, required=True)
    parser.add_argument('--seeds', type=int, nargs='+', required=True)
    args = parser.parse_args()
    attrs = constraints.Attributes.model_validate_json(args.attributes.read_bytes())
    rows = list(paired(args.base, args.adapter, attrs, args.seeds))
    args.dest.mkdir(parents=True, exist_ok=False)
    (args.dest / 'cases.json').write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'{len(rows)} workflows. Supply portrait.png, waist.png, depth-left.png and depth-right.png.')


if __name__ == '__main__':
    main()
