"""Verify the selected, non-holdout reference at use time for stills and video."""

from types import SimpleNamespace

from . import lora_training as train


def read(project, row, ref, parents=None):
    spec = row["spec"]
    expected = spec.get("repair_refs", spec["sources"]).get(ref)
    if not expected:
        raise ValueError("只能选本批未裁切且非留出的训练原图")
    selected = []
    sample = train.Sample(asset=row["asset_id"], ref=ref, caption="accessory")
    proofs = train.frames(
        project,
        SimpleNamespace(samples=[sample]),
        origins=parents,
        observe=lambda i, image, source, proof: selected.append(image),
    )
    if proofs != [expected]:
        raise ValueError("道具参考已变化，请重新诊断")
    return selected[0]
