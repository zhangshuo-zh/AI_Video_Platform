"""Adapt shared, model-free observations to a single frame review."""

from math import dist

from prop_motion.blade import visible


def parts(image, pose, hints):
    result: dict = {}
    hit = visible(image, hints)
    if not hit:
        return result
    center, tip = hit["guard"], hit["end"]
    result.update(
        axis=[center, tip],
        blade_width=hit["width"],
        guard=dict(
            point=center,
            state="found",
            note="两点校正，刃线已核对" if hints else "刃线、握持与横向剑格相交",
        ),
    )
    if pose in ("swing", "hold") and dist(center, tip) > 7 * hit["width"]:
        # A foreshortened naked blade can be narrower than the ferrule of a long shot.
        result["guard"]["width"] = round(hit["width"] * 3.35, 2)
    if pose == "draw" and hit["grip"] >= 0.1:
        result["sheath"] = dict(
            point=tip, state="found", note="刃端材质过渡与另一只手相邻，仅定位鞘口"
        )
    return result
