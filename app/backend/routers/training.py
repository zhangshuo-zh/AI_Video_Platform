"""LoRA and storage operations are restricted to platform configuration managers."""
from typing import Annotated, Literal
import subprocess

from fastapi import APIRouter, Depends, Form, HTTPException, Path, Query, UploadFile
from pydantic import BaseModel, ConfigDict, Field

import access
import image_previews
import sysres
from services.training_pkg import storage_inventory
from repositories import training_storage
from services import vision_ollama
from services.training_pkg import prop_atlas, character_constraints, cloud_training, pose_locate, profile_plan, profile_review, repair_evidence, studio
import model_parts
from deps import require_permission
from services.training_pkg import artifact_lifecycle, dataset_diagnosis, identity_refs, lora_compare, lora_training, pose_control, prop_parts, prop_fit, prop_motion_preview, repair_core, sample_fill, sample_repair, sample_review

admin = require_permission('system:config')
router = APIRouter(prefix='/api/workbench', tags=['training-storage'], dependencies=[Depends(admin)])
Step = Annotated[int, Query(ge=0, le=4999)]
ID = Annotated[int, Path(gt=0, le=2**63-1)]


def checked(fn, *args):
    try:
        return fn(*args)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        message = str(exc) if isinstance(exc, ValueError) else '文件不可用、被占用或无法验证，请刷新后重试'
        raise HTTPException(409, message) from exc


@router.get('/{project}/training')
def training(project: ID, vision: bool = False, library: bool = False, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    if library:
        return dict(items=training_storage.library(project))
    if vision:
        return {'models': {k: name for k, (_, name) in vision_ollama.local_vision_models().items()}}
    return dict(checked(lora_compare.overview, project), supplements=checked(sample_review.overview, project),
                datasets=training_storage.datasets(project, user['id']))


@router.get('/{project}/training/atlases')
def list_atlases(project: ID, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    return dict(items=checked(prop_atlas.repo.list_for, project))


@router.post('/{project}/training/atlases')
def import_atlas(project: ID, asset: Annotated[int, Form(gt=0, le=2**63-1)], file: UploadFile,
                 user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(prop_atlas.register, project, asset, user['id'], file)


@router.get('/{project}/training/atlases/{key}')
def get_atlas(project: ID, key: ID, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    return checked(prop_atlas.detail, project, key)


@router.post('/{project}/training/atlases/{key}/review')
def sign_atlas(project: ID, key: ID, body: prop_atlas.Decision, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(prop_atlas.sign, project, key, user['id'], body)


@router.post('/{project}/training/atlases/{key}/repair/track')
def track_atlas(project: ID, key: ID, file: UploadFile, spec: Annotated[str, Form(max_length=24000)],
                user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(prop_motion_preview.preview, project, key, user['id'], spec, file, prop_atlas.plan)


@router.post('/{project}/training/datasets', status_code=201)
def save_dataset(project: ID, recipe: studio.Dataset, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return dict(id=checked(studio.save, project, user['id'], recipe))


@router.delete('/{project}/training/datasets/{key}')
def remove_dataset(project: ID, key: ID, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    checked(training_storage.remove_dataset, project, user['id'], key)
    return dict(removed=True)


@router.post('/{project}/training/diagnose')
def diagnose(project: ID, dataset: dataset_diagnosis.Dataset, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    if dataset.model:
        access.recheck_permission(user['id'], 'job:submit')
    report = checked(dataset_diagnosis.diagnose, project, dataset)
    return dict(report, pose_control=pose_control.availability(),
                identity_control=identity_refs.availability(project, dataset.samples[0].asset))


@router.post('/{project}/training/{jid}/profile-workflow')
def profile_workflow(project: ID, jid: ID, recipe: profile_plan.Recipe, step: Step = 0, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return checked(profile_plan.export, project, jid, step, recipe)


@router.post('/{project}/training/profile-review')
def inspect_profile(project: ID, file: UploadFile, model: Annotated[str, Form(pattern='^[a-f0-9]{64}$')],
                    side: Annotated[character_constraints.Side, Form()], hip: Annotated[character_constraints.Side, Form()],
                    depth: UploadFile | None = None, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(profile_review.review, file.file, model, side, hip, depth.file if depth else None)


@router.post('/{project}/training/prop-locate')
def inspect_prop(project: ID, file: UploadFile, pose: Annotated[pose_locate.Pose, Form()],
                 side: Annotated[character_constraints.Side, Form()], hip: Annotated[character_constraints.Side, Form()],
                 hints: Annotated[str | None, Form(max_length=100)] = None,
                 user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(pose_locate.inspect, file.file, pose, side, hip, hints)


@router.post('/{project}/training/repair-evidence')
def inspect_repair(project: ID, before: UploadFile, after: UploadFile, mask: UploadFile,
                   user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return checked(repair_evidence.review, before.file, after.file, mask.file)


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
def preflight(project: ID, plan: lora_training.Plan | cloud_training.Sweep, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    if isinstance(plan, cloud_training.Sweep):
        return checked(cloud_training.prepare, project, plan)[1]
    _, issues = checked(lora_training.prepare, project, plan)
    return dict(count=len(plan.samples), issues=issues)


@router.post('/{project}/training', status_code=202)
def enqueue_training(project: ID, plan: lora_training.Plan | cloud_training.Sweep, user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    if isinstance(plan, cloud_training.Sweep):
        return dict(id=checked(cloud_training.submit, project, user['id'], plan))
    return dict(id=checked(lora_training.submit, project, user['id'], plan))


@router.post('/{project}/training/{jid}/compare', status_code=202)
def compare(project: ID, jid: ID, review: lora_compare.audit.Review | None = None, step: Step = 0,
            user=Depends(require_permission('job:submit'))) -> dict:
    access.ensure(user, project, 'write')
    return dict(id=checked(lora_compare.enqueue, project, jid, user['id'], review, step))


@router.post('/{project}/training/{jid}/approve/{comparison}')
def approve(project: ID, jid: ID, comparison: ID, tier: Literal['trial', 'release'] = 'trial',
            step: Step = 0, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    return dict(name=checked(lora_compare.approve, project, jid, user['id'], comparison, tier, step))


class Change(BaseModel):
    model_config = ConfigDict(extra='forbid')
    job: int = Field(gt=0, le=2**63-1)
    name: str = Field(min_length=1, max_length=255)
    action: Literal['isolate', 'restore', 'pin', 'unpin']
    proof: list[int] = Field(max_length=5)


@router.get('/{project}/storage')
def storage(project: ID, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'read')
    return dict(checked(artifact_lifecycle.preview, project), assets=checked(storage_inventory.references, project))


@router.post('/{project}/storage')
def change(project: ID, body: Change, user=Depends(admin)) -> dict:
    access.ensure(user, project, 'write')
    result = checked(artifact_lifecycle.change, project, user['id'], body)
    sysres.invalidate_cache()
    return result


@router.get('/storage/inventory')
def inventory(weights: bool = False, project_id: int | None = Query(default=None, gt=0), user=Depends(admin)):
    if project_id is not None:
        access.ensure(user, project_id, 'read')
    if weights:
        return checked(storage_inventory.weights, project_id)
    return checked(storage_inventory.space)


@router.post('/storage/clear-previews')
def clear_previews(confirm: Literal['thumbnails'] = Query(...)) -> dict:
    return image_previews.preview_cache(clear=True)


class Receipt(BaseModel):
    proof: str = Field(pattern='^[0-9a-f]{64}$')


@router.get('/downloads/parts')
def parts() -> dict:
    return checked(model_parts.preview)


@router.post('/downloads/parts/{token}')
def clean(token: str, body: Receipt) -> dict:
    return model_parts.inspect(token, execute=True, expected=body.proof)
