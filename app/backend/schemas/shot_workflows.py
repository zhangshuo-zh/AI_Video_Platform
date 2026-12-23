"""13A 镜头工作流的声明式合同。一个模块对应生成中心的一次独立提交。"""
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

import motion_library

SHOT_WORKFLOW_STYLES = {
    "cg": ("国漫 CG", "国漫半写实三维，温润肤色与细碎发丝高光，织锦暗纹随褶皱起伏，柔和侧光，保持自然轮廓。",
           "plastic skin, toy figure, waxy highlights", "klein", "wan"),
    "film": ("真人影视", "真人电影摄影，自然肤质与细微表演，真实衣料重量，柔和高光过渡，保留环境反射与接触阴影。",
             "doll face, CGI, airbrushed skin", "qwen", "ltx"),
    "cel": ("日系赛璐璐", "日系手绘赛璐璐动画，稳定的细轮廓线和清晰色块，两级硬边阴影，发束与衣褶简洁连贯。",
            "photorealistic, live action, unstable linework", "klein", "wan"),
    "ink": ("国风水墨", "国风水墨动画，宣纸留白，墨色浓淡干湿分明，淡彩点染人物，保持面部线条和道具轮廓稳定。",
            "photorealism, glossy plastic, neon colors", "qwen", "wan"),
}
_BLOCKS = {"shot": "镜头描述", "style": "画风", "character": "人物与服装", "scene": "场景",
          "prop": "道具", "camera": "景别与运镜", "motion": "动作", "text": "自定义提示"}
SHOT_WORKFLOW_SOURCES = {"none": "不使用", "first": "本镜首帧", "last": "本镜尾帧", "optional_last": "有尾帧就使用",
           "formal": "本镜已通过的关键帧", "character": "角色首图", "scene": "场景首图", "prop": "道具首图",
           "flute_hang": "取笛 · 悬挂", "flute_grip": "取笛 · 握住", "flute_free": "取笛 · 离扣", "flute_hold": "取笛 · 横持"}
SHOT_WORKFLOW_MODELS: dict[str, dict] = {
    "klein": dict(title="FLUX.2 Klein 4B", capability="image", slots=["参考图"], grid=16,
                  checkpoint="flux-2-klein-4b.safetensors", negative=False,
                  defaults=dict(width=1280, height=720, steps=4, cfg=1.0)),
    "qwen": dict(title="Qwen-Image 2.1", capability="image", slots=["参考图 1", "参考图 2", "参考图 3"],
                 grid=32, checkpoint="qwen_image_2.1_int8_convrot.safetensors", negative=True,
                 defaults=dict(width=1280, height=736, steps=28, cfg=4.0)),
    "wan": dict(title="Wan 2.2", capability="video", slots=["首帧", "尾帧"], grid=16, negative=True,
                defaults=dict(width=832, height=480, steps=20, cfg=3.5, fps=16, frames=49)),
    "ltx": dict(title="LTX-2.5 音画", capability="video", slots=["首帧"], grid=64, negative=False,
                defaults=dict(width=1536, height=896, fps=24, frames=73)),
}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, allow_inf_nan=False)


class ShotWorkflowBlock(_Strict):
    kind: Literal["shot", "style", "character", "scene", "prop", "camera", "motion", "text"]
    value: str = Field(default="", max_length=1200)

    @model_validator(mode="after")
    def check_value(self):
        if self.kind == "motion":
            if self.value != "auto" and self.value not in motion_library.BY_CODE:
                raise ValueError("请选择动作库中已有的动作")
        elif self.kind == "text":
            if not self.value:
                raise ValueError("自定义提示不能为空")
        elif self.value:
            raise ValueError("该模块无需额外内容")
        return self


class ShotWorkflowStage(_Strict):
    model: Literal["wan", "ltx", "klein", "qwen"]
    title: str = Field(min_length=1, max_length=40)
    refs: list[str] = Field(max_length=3)
    blocks: list[ShotWorkflowBlock] = Field(min_length=1, max_length=20)
    seed: int = Field(default=121104, ge=0, le=2147483647)
    width: int = Field(ge=256, le=4096)
    height: int = Field(ge=256, le=4096)
    steps: int | None = Field(default=None, ge=2, le=150)
    cfg: float | None = Field(default=None, ge=0, le=30)
    fps: int | None = Field(default=None, ge=1, le=60)
    frames: int | None = Field(default=None, ge=5, le=513)
    negative: str = Field(default="", max_length=1200)
    inherit_negative: bool = True

    @model_validator(mode="after")
    def compatible(self):
        spec = SHOT_WORKFLOW_MODELS[self.model]
        if self.width % spec["grid"] or self.height % spec["grid"]:
            raise ValueError(f"宽高都须为 {spec['grid']} 的倍数")
        for key in ("steps", "cfg", "fps", "frames"):
            if (getattr(self, key) is not None) != (key in spec["defaults"]):
                raise ValueError(f"{spec['title']} 参数不匹配，请检查 {key}")
        if self.frames is not None:
            n = 8 if self.model == "ltx" else 4
            if (self.frames - 1) % n:
                raise ValueError(f"帧数须为 {n}n+1")
        elif self.cfg is not None and self.cfg < 0.5:
            raise ValueError("图片引导强度至少为 0.5")
        if not spec["negative"] and self.negative:
            raise ValueError("该模型不接收负面提示词")
        if len(self.refs) != len(spec["slots"]):
            raise ValueError("参考图数量与模型不匹配")
        for i, ref in enumerate(self.refs):
            if ref not in SHOT_WORKFLOW_SOURCES and not re.fullmatch(r"ref-[0-9a-f]{24}", ref):
                raise ValueError("参考图来源无效")
            if ref == "optional_last" and (self.model != "wan" or i != 1):
                raise ValueError("请重新选择参考图来源")
            if ref != "none" and "none" in self.refs[:i]:
                raise ValueError("参考图必须从第一张开始连续选择")
        if spec["capability"] == "video" and self.refs[0] == "none":
            raise ValueError("视频需要首帧")
        return self


class ShotWorkflowDefinition(_Strict):
    style: Literal["cg", "film", "cel", "ink"]
    stages: list[ShotWorkflowStage] = Field(min_length=1, max_length=10)


class ShotWorkflowPreset(_Strict):
    name: str = Field(min_length=1, max_length=60)
    definition: ShotWorkflowDefinition


class ShotWorkflowUpdate(ShotWorkflowPreset):
    revision: int = Field(ge=1)


class ShotWorkflowPreview(_Strict):
    style: Literal["cg", "film", "cel", "ink"]
    stage: ShotWorkflowStage
    revision: int = Field(ge=0)
    board_version: int | None = Field(default=None, ge=0)
    overrides: dict[Literal["0", "1", "2"], str] = Field(default_factory=dict, max_length=3)


def default_shot_stage(model):
    video = SHOT_WORKFLOW_MODELS[model]["capability"] == "video"
    blocks = [dict(kind=key) for key in ("shot", "style", "character", "scene", "prop", "camera")]
    if video:
        blocks.append(dict(kind="motion", value="auto"))
    refs = {"wan": ["first", "optional_last"], "ltx": ["first"],
            "klein": ["character"], "qwen": ["character", "none", "none"]}
    return ShotWorkflowStage.model_validate(dict(title="镜头视频" if video else "关键帧", model=model, refs=refs[model], blocks=blocks,
                 **SHOT_WORKFLOW_MODELS[model]["defaults"])).model_dump(exclude_none=True)


def shot_workflow_catalog():
    stages = {key: default_shot_stage(key) for key in SHOT_WORKFLOW_MODELS}
    return dict(models=SHOT_WORKFLOW_MODELS, defaults=stages, sources=SHOT_WORKFLOW_SOURCES, blocks=_BLOCKS,
                motions={cue.code: cue.title for cue in motion_library.CATALOG},
                builtins=[dict(name=name, description=prompt, definition=dict(style=key,
                               stages=[stages[image], stages[video]]))
                          for key, (name, prompt, _, image, video) in SHOT_WORKFLOW_STYLES.items()])
