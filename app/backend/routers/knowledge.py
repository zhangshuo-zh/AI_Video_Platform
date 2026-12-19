"""设定中心路由（M4）：项目画风词缀库与设定矛盾审阅面板。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status as http_status
from fastapi.responses import PlainTextResponse

import access
import services
from deps import require_permission
from models import (
    ConsistencyIssueOut,
    ConsistencyResolveIn,
    ConsistencyScanOut,
    StyleAffixIn,
    StyleAffixOut,
    StyleAffixUpdateIn,
)
from repositories.knowledge import knowledge
from schemas.story import StoryEntry, StoryUpdate
from services import story

router = APIRouter(prefix="/api", tags=["knowledge"])


@router.get("/projects/{project_id}/knowledge/story")
def story_catalog(project_id: int, user=Depends(require_permission("doc:read"))):
    access.ensure(user, project_id, "read")
    return story.StoryIndex(project_id).data()


def _save_story(project_id: int, payload: StoryEntry, entry_id: int | None = None):
    try:
        return story.save_story(project_id, payload, entry_id)
    except story.StoryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


@router.post("/projects/{project_id}/knowledge/story", status_code=201)
def create_story(project_id: int, payload: StoryEntry, user=Depends(require_permission("doc:write"))):
    access.ensure(user, project_id, "write")
    return _save_story(project_id, payload)


@router.put("/projects/{project_id}/knowledge/story/{entry_id}")
def change_story(project_id: int, entry_id: int, payload: StoryUpdate,
                 user=Depends(require_permission("doc:write"))):
    access.ensure(user, project_id, "write")
    return _save_story(project_id, payload, entry_id)


@router.delete("/projects/{project_id}/knowledge/story/{entry_id}", status_code=204)
def delete_story(project_id: int, entry_id: int, expected_revision: int = Query(..., gt=0),
                 user=Depends(require_permission("doc:write"))):
    access.ensure(user, project_id, "write")
    try:
        story.remove_story(project_id, entry_id, expected_revision)
    except story.StoryError as exc:
        raise HTTPException(exc.status, str(exc)) from exc


def _affix_or_404(project_id: int, affix_id: int):
    row = knowledge.get_affix(affix_id)
    if row is None or int(row["project_id"]) != project_id:
        raise HTTPException(status_code=404, detail="画风词缀不存在")
    return row


def _issue_or_404(project_id: int, issue_id: int):
    row = knowledge.get_issue(issue_id)
    if row is None or int(row["project_id"]) != project_id:
        raise HTTPException(status_code=404, detail="设定矛盾条目不存在")
    return row


@router.get(
    "/projects/{project_id}/knowledge/affixes",
    response_model=list[StyleAffixOut],
)
def list_affixes(
    project_id: int,
    user=Depends(require_permission("project:read")),
) -> list[StyleAffixOut]:
    access.ensure(user, project_id, "read")
    return [StyleAffixOut(**services.affix_view(row)) for row in knowledge.list_affixes(project_id)]


@router.post(
    "/projects/{project_id}/knowledge/affixes",
    response_model=StyleAffixOut,
    status_code=http_status.HTTP_201_CREATED,
)
def create_affix(
    project_id: int,
    payload: StyleAffixIn,
    user=Depends(require_permission("asset:write")),
) -> StyleAffixOut:
    access.ensure(user, project_id, "write")
    row = knowledge.create_affix(
        project_id=project_id,
        name=payload.name,
        category=payload.category,
        positive=payload.positive,
        negative=payload.negative,
        is_default=payload.is_default,
        sort_order=payload.sort_order,
        created_by=user["id"],
    )
    return StyleAffixOut(**services.affix_view(row))


@router.put(
    "/projects/{project_id}/knowledge/affixes/{affix_id}",
    response_model=StyleAffixOut,
)
def update_affix(
    project_id: int,
    affix_id: int,
    payload: StyleAffixUpdateIn,
    user=Depends(require_permission("asset:write")),
) -> StyleAffixOut:
    access.ensure(user, project_id, "write")
    _affix_or_404(project_id, affix_id)
    row = knowledge.update_affix(
        affix_id,
        name=payload.name,
        category=payload.category,
        positive=payload.positive,
        negative=payload.negative,
        is_default=payload.is_default,
        sort_order=payload.sort_order,
    )
    if row is None:
        raise HTTPException(status_code=404, detail="画风词缀不存在")
    return StyleAffixOut(**services.affix_view(row))


@router.delete(
    "/projects/{project_id}/knowledge/affixes/{affix_id}",
    status_code=http_status.HTTP_204_NO_CONTENT,
)
def delete_affix(
    project_id: int,
    affix_id: int,
    user=Depends(require_permission("asset:write")),
) -> None:
    access.ensure(user, project_id, "write")
    _affix_or_404(project_id, affix_id)
    knowledge.delete_affix(affix_id)


@router.get(
    "/projects/{project_id}/knowledge/consistency",
    response_model=list[ConsistencyIssueOut],
)
def list_consistency_issues(
    project_id: int,
    status: str | None = Query(default=None),
    user=Depends(require_permission("project:read")),
) -> list[ConsistencyIssueOut]:
    access.ensure(user, project_id, "read")
    if status is not None and status not in ("open", "adopted", "ignored"):
        raise HTTPException(status_code=422, detail="不支持的审阅状态筛选")
    rows = knowledge.list_issues(project_id, status=status)
    return [ConsistencyIssueOut(**services.issue_view(row)) for row in rows]


@router.post(
    "/projects/{project_id}/knowledge/consistency/scan",
    response_model=ConsistencyScanOut,
)
def scan_consistency(
    project_id: int,
    user=Depends(require_permission("doc:write")),
) -> ConsistencyScanOut:
    access.ensure(user, project_id, "write")
    result = services.scan_consistency(project_id)
    return ConsistencyScanOut(**result)


@router.post(
    "/projects/{project_id}/knowledge/consistency/{issue_id}/resolve",
    response_model=ConsistencyIssueOut,
)
def resolve_consistency_issue(
    project_id: int,
    issue_id: int,
    payload: ConsistencyResolveIn,
    user=Depends(require_permission("doc:write")),
) -> ConsistencyIssueOut:
    access.ensure(user, project_id, "write")
    issue = _issue_or_404(project_id, issue_id)
    try:
        result = services.resolve_consistency_issue(
            project_id, issue, action=payload.action, user_id=user["id"],
            expected_token=payload.expected_token,
        )
    except services.Conflict as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    return ConsistencyIssueOut(**result)


@router.get("/projects/{project_id}/knowledge/notebooklm-bundle")
def export_notebooklm_bundle(
    project_id: int,
    user=Depends(require_permission("project:read")),
) -> PlainTextResponse:
    """导出项目设定、人物档案、画风词缀、分集分镜与剧本文档为单份 Markdown。"""
    access.ensure(user, project_id, "read")
    filename, content = services.build_notebooklm_bundle(project_id)
    return PlainTextResponse(
        content=content,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
