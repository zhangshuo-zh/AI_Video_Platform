"""工作流在项目内保存，应用时按当前镜头解析素材。"""
from fastapi import APIRouter, Depends, HTTPException, Query

import access
from db import transaction
from deps import require_permission
from repositories import shot_workflows as repo
from schemas.shot_workflows import ShotWorkflowPreset, ShotWorkflowPreview, ShotWorkflowUpdate, shot_workflow_catalog
from services import shot_workflows
from schemas.flute import FluteAssemble, FluteBoardEdit, FluteStyle
from services.production_pkg import flute

router = APIRouter(prefix="/api", tags=["shot-workflows"])
READ = Depends(require_permission("job:read"))
WRITE = Depends(require_permission("job:submit"))


@router.get("/shots/{shot_id}/workflows")
def library(shot_id: int, user=READ):
    project_id = access.ensure_by("shot", shot_id, user, "read", "镜头")["id"]
    shot, images, _ = shot_workflows.bindings(project_id, shot_id)
    return dict(**shot_workflow_catalog(), presets=repo.list_presets(project_id), revision=shot["revision"], images=images)


@router.post("/shots/{shot_id}/workflows/preview")
def preview(shot_id: int, payload: ShotWorkflowPreview, user=WRITE):
    project_id = access.ensure_by("shot", shot_id, user, "write", "镜头")["id"]
    try:
        return shot_workflows.compile_stage(project_id, shot_id, payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _save(project_id, payload, user, preset_id=None):
    try:
        with transaction() as conn:
            access.ensure(user, project_id, "write")
            return repo.save(conn, project_id, payload.name, payload.definition.model_dump_json(exclude_none=True),
                             preset_id=preset_id, revision=getattr(payload, "revision", None))
    except repo.WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/projects/{project_id}/shot-workflows", status_code=201)
def create(project_id: int, payload: ShotWorkflowPreset, user=WRITE):
    return _save(project_id, payload, user)


@router.put("/projects/{project_id}/shot-workflows/{preset_id}")
def update(project_id: int, preset_id: int, payload: ShotWorkflowUpdate, user=WRITE):
    return _save(project_id, payload, user, preset_id)


@router.get("/shots/{shot_id}/workflows/flute")
def flute_board(shot_id: int, style: FluteStyle, user=READ):
    pid = access.ensure_by("shot", shot_id, user, "read", "镜头")["id"]
    shot, images, _ = shot_workflows.bindings(pid, shot_id)
    return flute.view(pid, shot, style, images)


@router.put("/shots/{shot_id}/workflows/flute")
def save_flute_board(shot_id: int, payload: FluteBoardEdit, user=WRITE):
    pid = access.ensure_by("shot", shot_id, user, "write", "镜头")["id"]
    shot, images, _ = shot_workflows.bindings(pid, shot_id)
    return flute.update(pid, shot, payload, images, user)


@router.post("/shots/{shot_id}/workflows/flute/assemble")
def assemble_flute(shot_id: int, payload: FluteAssemble, user=WRITE):
    from services.production_pkg.flute_assembly import assemble

    pid = access.ensure_by("shot", shot_id, user, "write", "镜头")["id"]
    return assemble(pid, shot_id, payload, user)


@router.delete("/projects/{project_id}/shot-workflows/{preset_id}", status_code=204)
def remove(project_id: int, preset_id: int, revision: int = Query(ge=1), user=WRITE):
    try:
        with transaction() as conn:
            access.ensure(user, project_id, "write")
            repo.delete(conn, project_id, preset_id, revision)
    except repo.WorkflowConflict as exc:
        raise HTTPException(409, str(exc)) from exc
