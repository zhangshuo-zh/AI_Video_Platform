"""沈遥取笛的四张状态图、相邻过渡及整镜对照。预设只存来源名称。"""
from typing import Literal

from pydantic import Field, model_validator

from .shot_workflows import SHOT_WORKFLOW_STYLES, _Strict, default_shot_stage

FluteStyle = Literal["cg", "film", "cel", "ink"]
FluteSlot = Literal["hang", "grip", "free", "hold"]
FLUTE_STATES = {"hang": "悬挂", "grip": "握住", "free": "离扣", "hold": "横持"}
_POSES = [
    "玉笛斜挂在人物右腰（画面左侧），腰扣闭合，右手张开与笛身留一指空隙，左手自然垂下。",
    "右手拇指在笛后，食指与中指弯曲扣住笛身中段，指腹遮挡笛面，笛仍挂在扣内，左手不动。",
    "右手保持原握点，手腕带动衣袖向外抬起，笛身完全离开空腰扣，留清晰空隙，仍斜向左下，左手准备承接。",
    "右腕平转后左手从下方托住另一端，双手分开，笛在胸腹之间水平静止，腰扣为空，红穗自然垂下。",
]
_BEATS = [
    "Only the right hand approaches and curls around the tube. Stop at contact. Keep the strap closed.",
    "Keep the same grip. Draw the tube clear of the belt with the right wrist. The left hand waits.",
    "Turn the wrist in one gentle arc, then bring the left hand underneath. Settle horizontally below the chest.",
]
_LOCK = ("沈遥，青衣银扣、高马尾红发带，雪松山道右侧暖灯。以输入图为准，锁定脸型、人物占比、头顶留白、"
        "靴底与地面接触点、腰带高度、树与灯的位置。固定机位，双脚站定。只有一支浅青玉横笛，笛长与孔距固定，"
        "一条红穗始终系在画面左侧笛端。手指贴合笛面，手腕带动袖口，红穗略滞后下垂。")
_AVOID = ("extra fingers, fused hands, clipping, sliding grip, duplicate flute, shrinking tube, detached tassel, "
         "second tassel, shifting holes, walking, sliding feet, zoom, dolly, reframing, jump cut, flicker")


class FluteBoardEdit(_Strict):
    style: FluteStyle
    revision: int = Field(ge=1)
    version: int = Field(ge=0)
    slots: dict[FluteSlot, str] = Field(max_length=4)
    capture: bool = False
    previous: dict[str, int | str | None] | None = Field(default=None, max_length=7)


class FluteSegment(_Strict):
    job_id: int = Field(gt=0, le=2**63 - 1)
    artifact_version: str = Field(min_length=1, max_length=128)


class FluteAssemble(_Strict):
    style: FluteStyle
    revision: int = Field(ge=1)
    version: int = Field(ge=1)
    segments: list[FluteSegment] = Field(min_length=3, max_length=3)

    @model_validator(mode="after")
    def distinct(self):
        if len({s.job_id for s in self.segments}) != 3:
            raise ValueError("请选择三个不同的过渡作业")
        return self


def flute_stages(style):
    image, video = SHOT_WORKFLOW_STYLES[style][-2:]
    keys = list(FLUTE_STATES)
    stages = []

    def add(model, name, refs, instruction, brief=False):
        stage = default_shot_stage(model)
        stage.update(title=name, width=640 if model == "wan" else 1024,
                     height=480 if model == "wan" else 768, seed=121104, inherit_negative=False,
                     blocks=[dict(kind="text", value=instruction), dict(kind="text", value=_LOCK),
                             dict(kind="style")])
        if model in ("wan", "qwen"):
            stage["negative"] = _AVOID
        if brief:
            stage["frames"] = stage["fps"] + 1
        stage["refs"] = (refs + ["none"] * 3)[:len(stage["refs"])]
        stages.append(stage)

    for i, key in enumerate(keys):
        add(image, FLUTE_STATES[key], ["first" if not i else "flute_" + keys[i-1]], _POSES[i])
    for i, beat in enumerate(_BEATS):
        add(video, FLUTE_STATES[keys[i]] + " → " + FLUTE_STATES[keys[i+1]],
            ["flute_" + keys[i], "flute_" + keys[i+1]],
            beat + "\n起始画面 " + _POSES[i] + "\n结束画面 " + _POSES[i+1], True)
    add(video, "整镜对照", ["flute_hang", "flute_hold"], " ".join(_BEATS) + "\n" + "".join(_POSES))
    return stages
