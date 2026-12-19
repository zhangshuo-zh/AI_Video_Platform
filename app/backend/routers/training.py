"""LoRA and storage operations are restricted to platform configuration managers."""
from typing import Annotated, Literal
import subprocess

from fastapi import APIRouter, Depends, Form, HTTPException, Path, UploadFile
from pydantic import BaseModel, ConfigDict, Field

import access
from services import vision_ollama
import model_parts
from deps import require_permission
from services.training_pkg import artifact_lifecycle, dataset_diagnosis, identity_refs, lora_compare, lora_training, pose_control, prop_parts, prop_fit, prop_motion_preview, repair_core, sample_fill, sample_repair, sample_review

admin = require_permission('system:config')
router = APIRouter(prefix='/api/workbench', tags=['training-storage'], dependencies=[Depends(admin)])
ID = Annotated[int, Path(gt=0, le=2**63-1)]


def checked(fn, *args):
    try:
        return fn(*args)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '文件不可用、被占用或无法验证，请刷新后重试'
        raise HTTPException(409, message) from exc


@router.get('/{project}/training')
def training(project: ID, vision: bool = False, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    if vision:
        return {'models': {k: name for k, (_, name) in vision_ollama.local_vision_models().items()}}
    return dict(checked(lora_compare.overview, project), supplements=checked(sample_review.overview, project))


@router.post('/{project}/training/diagnose')
def diagnose(project: ID, dataset: dataset_diagnosis.Dataset, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    if dataset.model:
        access.recheck_permission(user['id'], 'job:submit')
    report = checked(dataset_diagnosis.diagnose, project, dataset)
    return dict(report, pose_control=pose_control.availability(),
                identity_control=identity_refs.availability(project, dataset.samples[0].asset))


@router.post('/{project}/training/supplements', status_code=202)
def supplement(project: ID, batch: sample_fill.Batch, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_fill.enqueue, project, user['id'], batch)


@router.post('/{project}/training/supplements/depth', status_code=202)
def supplement_depth(project: ID, file: UploadFile, spec: Annotated[str, Form(max_length=200000)],
                     user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_fill.enqueue_depth, project, user['id'], spec, file.file)


@router.post('/{project}/training/supplements/import', status_code=201)
def upload(project: ID, file: UploadFile, spec: Annotated[str, Form(max_length=200000)], user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_fill.accept_upload, project, user['id'], spec, file.file)


@router.post('/{project}/training/supplements/{key}/repair/template')
def repair_template(project: ID, key: ID, body: prop_parts.Change, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.change_template, project, key, user['id'], body)


@router.post('/{project}/training/supplements/{key}/repair/track')
def track_parts(project: ID, key: ID, file: UploadFile, spec: Annotated[str, Form(max_length=24000)],
                user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(prop_motion_preview.preview, project, key, user['id'], spec, file)


@router.post('/{project}/training/supplements/{key}/repair/locate')
def repair_locate(project: ID, key: ID, body: prop_fit.Locate, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.locate, project, key, body)


@router.post('/{project}/training/supplements/{key}/repair/preview')
def repair_preview(project: ID, key: ID, body: repair_core.Edit, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.preview, project, key, body)


@router.post('/{project}/training/supplements/{key}/repair', status_code=202)
def repair_submit(project: ID, key: ID, body: repair_core.Edit, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.enqueue, project, key, user['id'], body)


@router.post('/{project}/training/supplements/{key}/repair/import', status_code=201)
def repair_import(project: ID, key: ID, file: UploadFile, spec: Annotated[str, Form(max_length=20000)],
                  user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.import_result, project, key, user['id'], spec, file.file)


@router.post('/{project}/training/supplements/{key}/repair/review')
def repair_review(project: ID, key: ID, body: sample_repair.Decision, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_repair.decide, project, key, user['id'], body)


@router.post('/{project}/training/supplements/{key}/inspect')
def inspect(project: ID, key: ID, body: sample_review.Inspect, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_review.inspect, project, key, user['id'], body)


@router.post('/{project}/training/supplements/{key}/review')
def review(project: ID, key: ID, body: sample_review.Decision, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(sample_review.decide, project, key, user['id'], body)


@router.post('/{project}/training/check')
def preflight(project: ID, plan: lora_training.Plan, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    _, issues = checked(lora_training.prepare, project, plan)
    return dict(count=len(plan.samples), issues=issues)


@router.post('/{project}/training', status_code=202)
def enqueue_training(project: ID, plan: lora_training.Plan, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return dict(id=checked(lora_training.submit, project, user['id'], plan))


@router.post('/{project}/training/{jid}/compare', status_code=202)
def compare(project: ID, jid: ID, review: lora_compare.audit.Review | None = None, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return dict(id=checked(lora_compare.enqueue, project, jid, user['id'], review))


@router.post('/{project}/training/{jid}/approve/{comparison}')
def approve(project: ID, jid: ID, comparison: ID, tier: Literal['trial', 'release'] = 'trial', user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return dict(name=checked(lora_compare.approve, project, jid, user['id'], comparison, tier))


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job: int = Field(gt=0, le=2**63-1)
    name: str = Field(min_length=1, max_length=255)
    action: Literal['isolate', 'restore', 'pin', 'unpin']
    proof: list[int] = Field(max_length=5)


@router.get('/{project}/storage')
def storage(project: ID, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    return checked(artifact_lifecycle.preview, project)


@router.post('/{project}/storage')
def change(project: ID, body: Change, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(artifact_lifecycle.change, project, user['id'], body)


class Receipt(BaseModel):
    proof: str = Field(pattern='^[0-9a-f]{64}$')


@router.get('/downloads/parts')
def parts() -> dict:
    return checked(model_parts.preview)


@router.post('/downloads/parts/{token}')
def clean(token: str, body: Receipt) -> dict:
    return model_parts.inspect(token, execute=True, expected=body.proof)
