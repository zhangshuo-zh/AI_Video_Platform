"""单集多镜头关键帧设计与一次性图板导入许可。"""
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class FrameTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    shot_id: int = Field(gt=0, le=2**63 - 1)
    seq: int = Field(gt=0)
    expected_revision: int = Field(gt=0)
    cell: int = Field(default=0, ge=0, lt=16)
    direction: str = Field(default="", max_length=500)
    replace: bool = False


class KeyframeGuide(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int = Field(ge=0)
    guide: str = Field(default="", max_length=2000)
    columns: int = Field(default=2, ge=1, le=4)
    rows: int = Field(default=2, ge=1, le=4)
    inset: int = Field(default=0, ge=0, le=128)
    inset_y: int | None = Field(default=None, ge=0, le=128)
    targets: list[FrameTarget] = Field(min_length=1, max_length=16)

    @model_validator(mode="after")
    def unique_cells(self) -> Self:
        if len({t.shot_id for t in self.targets}) != len(self.targets):
            raise ValueError("同一镜头只能选一次")
        cells = {t.cell for t in self.targets}
        if len(cells) != len(self.targets) or max(cells) >= self.columns * self.rows:
            raise ValueError("请为每个镜头指定不同的有效格子")
        return self


class BoardImport(KeyframeGuide):
    width: int = Field(gt=0, le=16384)
    height: int = Field(gt=0, le=16384)
