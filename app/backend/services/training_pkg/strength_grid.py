"""Immutable CUDA comparison design. Integer percentages avoid rounded file keys."""
LEVELS = (50, 65, 80)
OFFSETS = (0, 1000)
VIEWS = 3


def steps(adaptive):
    return (200, 300) if adaptive else (100, 200, 300)


def seeds(seed, adaptive):
    return [seed + offset + i + 1 for offset in (OFFSETS if adaptive else (0,)) for i in range(VIEWS)]


def name(step, strength, index):
    suffix = f'-w{strength}' if step and strength != 80 else ''
    return f'{step or "base"}{suffix}-{index}.png'


def cases(adaptive):
    yield 0, 0
    for step in steps(adaptive):
        for strength in (LEVELS if adaptive else (80,)):
            yield step, strength


def manifest(seed, adaptive):
    return [(name(step, strength, i), value) for step, strength in cases(adaptive)
            for i, value in enumerate(seeds(seed, adaptive))]
