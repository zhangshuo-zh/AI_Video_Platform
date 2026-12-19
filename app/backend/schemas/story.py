"""Author-maintained story facts. The first two assets of a relationship are ordered."""
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

StoryId = Annotated[int, Field(gt=0, le=9007199254740991, strict=True)]


class StoryEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    kind: Literal["world", "relation", "event"]
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(default="", max_length=6000)
    concern: str = Field(default="", max_length=600)
    time_label: str = Field(default="", max_length=80)
    story_order: int = Field(default=0, ge=0, le=999999)
    rule_id: StoryId | None = None
    episode_id: StoryId | None = None
    shot_id: StoryId | None = None
    document_id: StoryId | None = None
    asset_ids: list[StoryId] = Field(default_factory=list, max_length=64)
    basis: dict[Literal["shot", "document", "rule"], int | str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_links(self) -> Self:
        if len(set(self.asset_ids)) != len(self.asset_ids):
            raise ValueError("同一资产不能重复关联")
        if self.kind == "relation" and len(self.asset_ids) < 2:
            raise ValueError("请选择两名不同的角色")
        if self.kind == "world" and self.rule_id:
            raise ValueError("世界观条目不能嵌套引用")
        if self.shot_id and not self.episode_id:
            raise ValueError("关联镜头时需要指定分集")
        if self.kind != "event" and (self.time_label or self.story_order):
            raise ValueError("只有剧情事件能设置时间和排序")
        return self


class StoryUpdate(StoryEntry):
    expected_revision: StoryId
