"""片段返工严格绑定到具体镜头内容、作业产物和半开帧区间。"""
from typing import Literal, Self

from fastapi import UploadFile
from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_ID = 2**53 - 1
MAX_FRAMES = 120 * 120
_VERSION = r"^[a-f0-9]{16}$"


class SegmentTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    job_id: int = Field(ge=1, le=MAX_ID)
    artifact_index: int = Field(ge=0, le=MAX_ID)
    expected_artifact_version: str = Field(pattern=_VERSION)
    expected_revision: int = Field(ge=1, le=MAX_ID)


class SegmentRange(SegmentTarget):
    model_config = ConfigDict(strict=True)
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    start_frame: int = Field(ge=0, lt=MAX_FRAMES)
    end_frame: int = Field(ge=1, le=MAX_FRAMES)

    @model_validator(mode="after")
    def check_bounds(self) -> Self:
        if self.end_frame <= self.start_frame:
            raise ValueError("出帧须大于入帧")
        return self


class SegmentSource(SegmentRange):
    shot_id: int = Field(ge=1, le=MAX_ID)


class SegmentPlan(SegmentRange):
    model_config = ConfigDict(strict=False)  # multipart 数值来自文本表单
    fit: Literal["strict", "trim_tail"] = "strict"
    replacement_job_id: int | None = Field(default=None, ge=1, le=MAX_ID)
    replacement_artifact_index: int | None = Field(default=None, ge=0, le=MAX_ID)
    replacement_artifact_version: str | None = Field(default=None, pattern=_VERSION)

    @model_validator(mode="after")
    def check_selection(self) -> Self:
        if len({v is None for v in (self.replacement_job_id, self.replacement_artifact_index,
                                    self.replacement_artifact_version)}) != 1:
            raise ValueError("片段作业需要完整的文件选件和版本")
        return self


class SegmentReplacement(SegmentPlan):
    request_key: str = Field(min_length=1, max_length=80, pattern=r"^[A-Za-z0-9._:-]+$")
    file: UploadFile | None = None

    @model_validator(mode="after")
    def check_replacement(self) -> Self:
        ids = self.replacement_job_id, self.replacement_artifact_index, self.replacement_artifact_version
        if (self.file is None and None in ids) or (self.file is not None and any(v is not None for v in ids)):
            raise ValueError("请上传替换视频，或选择一条有明确产物版本的片段作业，两者须选其一")
        return self
