"""Versioned foley layouts shared by the project API, browser and offline renderer."""
from math import isfinite

COAST: dict = {
    "version": 1, "preset": "coast", "title": "海岸",
    "groups": {
        "surf": {"label": "海浪", "members": ["surf"], "duck": True},
        "wind": {"label": "风声", "members": ["wind"], "duck": True},
        "action": {"label": "动作拟音", "members": ["steps", "cloth", "disc"]},
        "ring": {"label": "阵纹共鸣", "members": ["ring"], "output": "resonance", "tail_key": "ring_tail"},
    },
}
RAIN: dict = {
    "version": 2, "preset": "rain-night", "title": "室内雨夜", "duration": 6,
    "tracks": {
        "rain": {"file": "rain.wav", "label": "窗外雨声", "level_db": -28, "width": [577, .24]},
        "room": {"file": "room.wav", "label": "室内底噪", "level_db": -38},
        "steps": {"file": "steps.wav", "label": "脚步", "level_db": -24},
        "cup": {"file": "cup.wav", "label": "杯盏", "level_db": -26},
        "thunder": {"file": "thunder.wav", "label": "雷声", "level_db": -29},
    },
    "groups": {
        "window": {"label": "窗边雨声", "members": ["rain", "room"], "duck": True},
        "action": {"label": "脚步与杯盏", "members": ["steps", "cup"]},
        "thunder": {"label": "远雷", "members": ["thunder"], "tail": [4, 1.5]},
    },
    "cues": [
        {"id": "脚步一", "track": "steps", "at": 1, "original_at": 1,
         "source": [1, 1.38], "duck": [2.5, .12]},
        {"id": "脚步二", "track": "steps", "at": 1.66, "original_at": 1.66,
         "source": [1.66, 2.04], "duck": [2.5, .12]},
        {"id": "放下茶杯", "track": "cup", "at": 2.7, "original_at": 2.7,
         "source": [2.7, 3.48], "duck": [4, .65, .03, .45]},
    ],
    "ambience_dip": [2.3, .8, 3.8, .35, .2],
}


def _numbers(values, *lengths: int) -> bool:
    return (isinstance(values, list) and len(values) in lengths and
            all(type(n) in (float, int) and isfinite(n) for n in values))


def _validate_v2(recipe: dict) -> None:
    # Only registered presets can supply filenames and group IDs. Envelope values
    # belong to the frozen recipe so changing the example won't change old mixes.
    groups = recipe["groups"]
    if (recipe["preset"] != RAIN["preset"] or not isinstance(groups, dict)
            or groups.keys() != RAIN["groups"].keys()):
        raise ValueError("unknown preset")
    duration = recipe["duration"]
    for name, expected in RAIN["groups"].items():
        group = groups[name]
        if (not isinstance(group, dict) or group.get("members") != expected["members"]
                or group.get("label") != expected["label"]
                or not isinstance(group.get("duck", False), bool)
                or not group.keys() <= {"label", "members", "duck", "tail"}):
            raise ValueError("invalid group")
        if "tail" in group:
            tail = group["tail"]
            if not _numbers(tail, 2) or not 0 <= tail[0] < duration or tail[1] <= 0:
                raise ValueError("invalid tail")
    dip = recipe["ambience_dip"]
    if (not _numbers(dip, 5) or min(dip[1], dip[3]) <= 0 or not 0 <= dip[4] <= 1
            or not _numbers([recipe.get("master_gain_db", 0), recipe.get("preview_gain", 1)], 2)
            or recipe.get("preview_gain", 1) <= 0):
        raise ValueError("invalid gain")
    for source_id, track in recipe["tracks"].items():
        if track.get("label") != RAIN["tracks"][source_id]["label"]:
            raise ValueError("invalid source label")
        width = track.get("width", [0, 0])
        if (not _numbers([track["level_db"]], 1) or not -180 <= track["level_db"] <= 36
                or not _numbers(width, 2) or type(width[0]) is not int
                or not 0 <= width[0] <= 48000 * duration):
            raise ValueError("invalid source")
    seen = set()
    for cue in recipe["cues"]:
        start, end = cue["source"]
        at, origin = cue["at"], cue["original_at"]
        if (not isinstance(cue["id"], str) or not cue["id"] or cue["id"] in seen
                or cue["track"] not in recipe["tracks"] or not _numbers(cue["source"], 2)
                or not _numbers([at, origin, cue.get("duck_offset", 0)], 3)
                or not 0 <= start < end <= duration or not 0 <= at <= duration
                or not 0 <= origin <= duration or round((start + at - origin)*48000) < 0
                or round((end + at - origin)*48000) > round(duration*48000)):
            raise ValueError("invalid cue")
        seen.add(cue["id"])
        if "duck" in cue:
            duck = cue["duck"]
            if not _numbers(duck, 2, 4) or duck[0] < 0 or min(duck[1:]) <= 0:
                raise ValueError("invalid duck")


def groups_for(recipe: dict) -> dict:
    """Read legacy unversioned manifests without rewriting their saved bytes."""
    version = recipe.get("version", 1)
    if (type(version) is not int or version not in (1, 2)
            or not _numbers([recipe["duration"]], 1) or not .025 <= recipe["duration"] <= 120
            or not isinstance(recipe["cues"], list) or len(recipe["cues"]) > 200
            or not isinstance(recipe["tracks"], dict)
            or not all(isinstance(track, dict) for track in recipe["tracks"].values())):
        raise ValueError("invalid manifest")
    if version == 1:
        if "groups" in recipe or recipe.get("preset", "coast") != "coast":
            raise ValueError("invalid legacy preset")
        groups = {}
        for name, group in COAST["groups"].items():
            key = group.get("tail_key")
            groups[name] = {**group, "tail": recipe[key]} if key in recipe else group
    else:
        _validate_v2(recipe)
        groups = recipe["groups"]
    if {key for group in groups.values() for key in group["members"]} != recipe["tracks"].keys():
        raise ValueError("incorrect source set")
    return groups
