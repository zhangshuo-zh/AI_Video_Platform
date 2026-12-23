"""跨模块复用的业务动作——**门面**，实体已按域拆到 `services/` 包。

原来这是一个 2392 行的单文件，93 个顶层定义。2026-11-08 按域拆成 12 个模块，
本文件只做 re-export，保证 `import services; services.xxx()` 与
`from services import Xxx` 这 13 个调用方一行都不用改。

## 拆分是纯搬迁

每个函数、类的**正文逐字未动**（连注释一起搬），只换了文件与 import。
已用 `inspect.getsource` 逐函数比对过，确认函数体一字未变。

## 主要模块（后续新增域继续在这里显式导出）

    errors          异常类、共享常量（ARTIFACT_ANCHOR 等）、MAX_TAGS
    cascade         删项目／删集的级联清理（动文件与 Git，不进事务）
    documents       文档正文这条链：读—写—Git 提交、编辑锁
    doc_ai          文档 AI 操作（选项、提交、预览、应用）
    extraction      文本抽取候选
    review          文档审核中心
    artifact_state  批量产物清单、可用媒体与当版签字
    artifact_review 产物审核（关键帧与镜头视频的人工验收）
    workbench       首页工作台跨模块待办聚合
    audio           音频中心
    dashboard       项目看板与导出
    providers       Provider 路由（resolve_provider）
    jobs            Job 提交兼容门面，实体按来源／准入／计费／监控迁至 jobs_pkg
    model_configuration 模型目录、场景、策略与引擎列表组装
    model_operations 登记写入、引擎控制与探测历史
    model_environment 运行时路径、密钥指纹与密文配置
    content_operations 分镜引用校验、表单字段与视频截帧
    content_units   创作单元、分镜与资产元数据、档案保存
    production_pkg  分集图板、补拍片段、待审整镜和制作成本
    frame_references 首尾帧路径及实际执行回执
    scene_references 分集场景参考搭配与按镜锁定
    asset_media     图片上传、摘除与文件清理
    asset_vision    参考图一致性提示词草案

## 分层（依赖方向，无环）

    errors → documents → providers → jobs → doc_ai → artifact_review
    → review → extraction → audio → workbench
    （cascade / dashboard 只依赖 errors 或什么都不依赖）

`errors` 必须是最底层：它装的是异常与共享常量，任何模块都可以依赖它，
但它不依赖任何同包模块。这一条有测试守着。

## 两处刻意的例外

1. `artifact_review` 与 `review` 曾经互相引用（前者用
   `review._review_signature_view`，后者用前者的 `WHOLE_DOC_ANCHOR`）。
   解法不是"允许环"，而是把两个 anchor 常量下沉到 `errors`——
   它们是纯字符串常量，放最底层天经地义。

2. `job_checklist()` 里保留了 `from repositories.review_checks import review_checks`
   这类函数内 import，原样搬过去了（原本就是函数内的）。

## 不要往这个文件里加新东西

新函数加到对应域的模块，再在 `services/__init__.py` 里 re-export。
否则这里会重新长成第二个 2392 行。
"""


from .ollama_models import OLLAMA_ROUTE, OllamaCatalog, enabled_endpoints, model_key
from .asset_models import OllamaOffline, select_model
from .artifact_state import (
    ArtifactState, artifact_version, artifact_version_of_manifest, current_signatures,
    load_artifact_states, load_manifests, matches_selection, media_index, resolve_artifact_state,
    _artifact_anchors, _job_id_of, _job_reviewable,
)
from .asset_matching import AssetIndex, asset_import_plan, resolve_asset_plan
from .review_issues import (
    create_review_issue, dispatch_source_issue, prepare_source_issue, review_issues, update_review_issue,
)
from .media_selection import input_media_path, matches_output, shot_input
from .issue_work import episode_issue_work, validate_issue_submission, validate_rework_cut
from .artifact_review import (
    job_review_state,
    job_review_queue, job_checklist, job_checklist_save, job_retry_batch,
    retry_failed_jobs,
    retry_unavailable_jobs,
    job_review_batch, job_review_sign
)

from .audio import (
    AUDIO_KINDS, AUDIO_MIME_TYPES, AUDIO_STATUS, MAX_AUDIO_BYTES, audio_batch_tts, audio_clip_view,
    audio_lip_sync, audio_sync, audio_submit, audio_upload, cleanup_uploaded_audio
)

from .audio_desk import audio_audition, audio_overview
from .project_covers import project_cover_options, resolve_project_covers, set_project_cover
from .cascade import (
    clean_tags, delete_project_cascade, delete_episode_cascade
)

from .doc_ai import (
    CONTEXT_ASSETS_MAX_CHARS, CONTEXT_MAX_REF_DOCS, CONTEXT_REF_DOC_MAX_CHARS,
    CONTEXT_TOTAL_MAX_CHARS, build_doc_ai_context, list_text_ai_models,
    project_draft_options, project_draft_preview, project_summary_options,
    project_summary_preview, submit_project_draft_job, submit_project_summary_job,
    adapt_text_params, text_route_pricing, resolve_text_job_cost,
    text_ai_route, _ai_input, doc_ai_options, submit_doc_ai_job, _ai_ref,
    _ai_job_for_doc, _ai_result_text, doc_ai_job_view, doc_ai_preview, apply_doc_ai
)

from .documents import (
    version_token, read_content, _tend, create_document, save_content,
    preserve_unapplied
)

from .errors import (
    MAX_TAGS, MAX_TAG_LEN, Conflict, LockHeld, DocTooLarge, GitSaveFailed,
    DocAiJobMissing, ExtractMissing, ExtractConflict, ReviewMissing, ReviewStale,
    ReviewNotReviewable, ARTIFACT_ANCHOR, WHOLE_DOC_ANCHOR, AudioInvalid, NoRoute,
    JobInvalid
)

from .extract_candidates import (
    _extract_run_materialize, _extraction_content, extraction_submit, extraction_import_file, _STATUS_LABELS,
    _ITEM_LABELS, extraction_view, extraction_views, extraction_item_view, extraction_items,
    _load_extract_item, _candidate_fields, extraction_accept, extraction_merge,
    extraction_reject, extraction_import_shots
)

from .jobs import (
    job_kind, shot_source_version, shots_view, shot_asset_ids, shot_variant_ids,
    job_source_stale, _service_engine_gate, verify_job_links, submit_job, prepare_job, PreparedJob, _cost_of, JobMissing,
    JobStateConflict, _seconds_since, worker_status, job_detail_view, retry_preview,
    json_loads_dict, reconcile_job, mark_job_attention,
    set_concurrency, concurrency_now, job_cost_summary, job_page, JobFilters
)

from .story import StoryIndex, StoryError, save_story, remove_story, story_notebook
from .knowledge import (
    affix_view, issue_view, scan_consistency, resolve_consistency_issue,
    build_notebooklm_bundle
)

from .project_stats import (
    _DASH_STATUS, project_dashboard, _export_rows, shots_csv, shots_markdown,
    ensure_workspace
)

from .providers import (
    resolve_provider
)

from .review import (
    _REVIEW_STATUS, _DECISION_LABELS, _review_signature_view, review_gate, review_state,
    review_sign, review_queue
)

from .workbench import (
    WORKBENCH_ARTIFACT_WINDOW, _pending_documents_for, _pending_artifacts_for,
    _signed_ready_for, _throughput_for, _pending_documents, _pending_artifacts,
    workbench
)

from .content_operations import (
    ContentOperationError, MAX_ALIASES, MAX_ALIAS_LEN, MAX_SHOT_ASSETS,
    extract_shot_frame,
)
from .model_configuration import (
    ModelPolicyInvalid, catalog_payload, policies_payload, scenes_payload,
    engines_payload, save_policies,
)

from .model_operations import (
    create_model, patch_model, remove_model, check_model,
    list_config_changes, resolve, create_engine, patch_engine,
    remove_engine, list_engine_probes, probe_engine, launch_engine,
    stop_engine,
)
from .model_environment import (
    list_runtime_paths, save_runtime_path, list_secrets, test_secret,
    list_secret_values, save_secret_value, delete_secret_value,
)
from .model_configuration import ModelOperationError

from .content_units import (
    duplicate_shot, rename_episode, reorder_episodes,
    reorder_shots,
    list_episodes, create_episode, set_episode_status, delete_episode,
    check_preset_slot, episode_asset_presets, save_episode_asset_preset, delete_episode_asset_preset,
    list_shots, asset_preparation, prepare_assets_by_episode, create_shot, update_shot, delete_shot,
    list_assets, create_asset, get_asset, update_asset,
    set_asset_cover, asset_shots, get_character_profile, put_character_profile,
    list_variants, asset_row, asset_reference_rows,
)
from .frame_references import asset_frame_path, reference_uses
from .scene_references import scene_reference_catalog, apply_scene_references
from .asset_media import (
    INBOX_DIR, delete_asset, import_inbox_images, upload_asset_image, delete_asset_image,
    upload_variant_image, delete_variant_image, set_image_purpose,
    asset_reference_usage, replace_asset_references, character_appearances,
)
from .variant_usage import delete_variant, variant_deletion_impact

from .asset_candidates import asset_candidate_review, update_asset_candidate_review, import_asset_candidates

from .asset_vision import reverse_prompt
from .vision_ollama import (VISION_CREDENTIAL, checked_local_vision, local_vision_models,
                            ollama_vision_chat, vision_message_text, vision_slot)
from .asset_random import (
    APPEARANCE_ATTR_SPECS, ATTR_SPECS_BY_KIND, PROP_ATTR_SPECS, SCENE_ATTR_SPECS,
    compose_consistency_prompt, random_character, refine_asset_prompt, reroll_character_attribute,
    translate_asset_prompt,
)
from .asset_upscale import upscale_asset_image
from .cloud_models import (
    RETIRED_CLOUD_MODELS, CloudModelSyncError, GeminiCloudModel, cached_gemini_cloud_models,
    is_retired_cloud_model, sync_all_cloud_models, sync_gemini_cloud_models, with_gemini_cloud_models,
)

from .production_pkg import (shot_workflows, keyframe_board, production_cost, production_receipts,
                             segment_media, segment_rework, segment_source, segment_submission)

from .hardware_fit import GIB, memory_risk
from .model_workspace import model_workspace_snapshot

__all__ = [
    "GIB",
    "memory_risk",
    "model_workspace_snapshot",
    "shot_workflows",
    "StoryIndex", "StoryError", "save_story", "remove_story", "story_notebook",
    "keyframe_board", "production_cost", "production_receipts",
    "segment_media", "segment_rework", "segment_source", "segment_submission",
    "duplicate_shot",
    "rename_episode",
    "reorder_episodes",
    "reorder_shots",
    "CONTEXT_ASSETS_MAX_CHARS",
    "CONTEXT_MAX_REF_DOCS",
    "CONTEXT_REF_DOC_MAX_CHARS",
    "CONTEXT_TOTAL_MAX_CHARS",
    "build_doc_ai_context",
    "list_text_ai_models",
    "project_draft_options",
    "project_draft_preview",
    "project_summary_options",
    "project_summary_preview",
    "submit_project_draft_job",
    "submit_project_summary_job",
    'create_model',
    'patch_model',
    'remove_model',
    'check_model',
    'list_config_changes',
    'resolve',
    'create_engine',
    'patch_engine',
    'remove_engine',
    'list_engine_probes',
    'probe_engine',
    'launch_engine',
    'stop_engine',
    'list_runtime_paths',
    'save_runtime_path',
    'list_secrets',
    'test_secret',
    'list_secret_values',
    'save_secret_value',
    'delete_secret_value',
    'ModelOperationError',
    'list_episodes',
    'create_episode',
    'set_episode_status',
    'delete_episode',
    'list_shots',
    'asset_preparation', 'prepare_assets_by_episode',
    'asset_frame_path', 'reference_uses',
    'scene_reference_catalog', 'apply_scene_references', 'check_preset_slot',
    'episode_asset_presets',
    'save_episode_asset_preset',
    'delete_episode_asset_preset',
    'asset_reference_usage',
    'character_appearances',
    'asset_candidate_review',
    'update_asset_candidate_review',
    'import_asset_candidates',
    'replace_asset_references',
    'create_shot',
    'update_shot',
    'delete_shot',
    'list_assets',
    'create_asset',
    'get_asset',
    'update_asset',
    'set_asset_cover',
    'asset_shots',
    'get_character_profile',
    'put_character_profile',
    'list_variants',
    'asset_row',
    'asset_reference_rows',
    'delete_asset',
    'INBOX_DIR',
    'import_inbox_images',
    'upload_asset_image',
    'delete_asset_image',
    'upload_variant_image',
    'delete_variant_image',
    'delete_variant',
    'variant_deletion_impact',
    'set_image_purpose',
    'reverse_prompt',
    'VISION_CREDENTIAL', 'checked_local_vision', 'local_vision_models',
    'ollama_vision_chat', 'vision_message_text', 'vision_slot',
    'random_character',
    'refine_asset_prompt',
    'translate_asset_prompt',
    'APPEARANCE_ATTR_SPECS',
    'ATTR_SPECS_BY_KIND',
    'PROP_ATTR_SPECS',
    'SCENE_ATTR_SPECS',
    'compose_consistency_prompt',
    'reroll_character_attribute',
    'RETIRED_CLOUD_MODELS',
    'CloudModelSyncError',
    'GeminiCloudModel',
    'cached_gemini_cloud_models',
    'is_retired_cloud_model',
    'sync_all_cloud_models',
    'sync_gemini_cloud_models',
    'with_gemini_cloud_models',
    "prepare_job", "PreparedJob",
    "ContentOperationError", "MAX_ALIASES", "MAX_ALIAS_LEN", "MAX_SHOT_ASSETS",
    "extract_shot_frame", "ModelPolicyInvalid", "catalog_payload", "policies_payload",
    "scenes_payload", "engines_payload", "save_policies",
    "ARTIFACT_ANCHOR",
    "AUDIO_KINDS",
    "AUDIO_STATUS",
    "AudioInvalid",
    "Conflict",
    "DocAiJobMissing",
    "DocTooLarge",
    "ExtractConflict",
    "ExtractMissing",
    "GitSaveFailed",
    "JobInvalid",
    "JobMissing",
    "JobStateConflict",
    "LockHeld",
    "MAX_TAGS",
    "MAX_TAG_LEN",
    "NoRoute",
    "ReviewMissing",
    "ReviewNotReviewable",
    "ReviewStale",
    "WHOLE_DOC_ANCHOR",
    "WORKBENCH_ARTIFACT_WINDOW",
    "_DASH_STATUS",
    "_DECISION_LABELS",
    "_ITEM_LABELS",
    "_REVIEW_STATUS",
    "_STATUS_LABELS",
    "_ai_input",
    "_ai_job_for_doc",
    "_ai_ref",
    "_ai_result_text",
    "_artifact_anchors",
    "_candidate_fields",
    "_cost_of",
    "_export_rows",
    "_extract_run_materialize",
    "_extraction_content",
    "_job_id_of",
    "_job_reviewable",
    "_load_extract_item",
    "_pending_artifacts",
    "_pending_artifacts_for",
    "_pending_documents",
    "_pending_documents_for",
    "_review_signature_view",
    "_seconds_since",
    "_service_engine_gate",
    "_signed_ready_for",
    "_tend",
    "_throughput_for",
    "affix_view",
    "adapt_text_params",
    "apply_doc_ai",
    "OLLAMA_ROUTE", "OllamaCatalog", "OllamaOffline", "enabled_endpoints", "model_key", "select_model",
    "ArtifactState", "current_signatures", "load_artifact_states",
    "input_media_path", "matches_output", "shot_input",
    "load_manifests", "matches_selection", "media_index", "resolve_artifact_state",
    "artifact_version",
    "artifact_version_of_manifest",
    "audio_audition",
    "audio_overview",
    "audio_batch_tts",
    "audio_clip_view",
    "audio_lip_sync",
    "audio_submit",
    "audio_sync",
    "clean_tags",
    "create_document",
    "delete_episode_cascade",
    "project_cover_options",
    "resolve_project_covers",
    "set_project_cover",
    "delete_project_cascade",
    "doc_ai_job_view",
    "doc_ai_options",
    "doc_ai_preview",
    "ensure_workspace",
    "extraction_accept",
    "extraction_import_shots",
    "extraction_item_view",
    "extraction_items",
    "extraction_merge",
    "extraction_reject",
    "extraction_import_file", "extraction_submit",
    "extraction_view",
    "extraction_views",
    "issue_view",
    "job_checklist",
    "job_checklist_save",
    "job_detail_view",
    "job_cost_summary", "job_page", "JobFilters",
    "job_kind",
    "retry_failed_jobs",
    "retry_unavailable_jobs",
    "job_retry_batch",
    "AssetIndex", "asset_import_plan", "resolve_asset_plan",
    "dispatch_source_issue", "prepare_source_issue",
    "create_review_issue", "review_issues", "update_review_issue",
    "episode_issue_work", "validate_issue_submission", "validate_rework_cut",
    "job_review_batch",
    "job_review_queue",
    "job_review_sign",
    "job_review_state",
    "job_source_stale",
    "json_loads_dict",
    "mark_job_attention",
    "preserve_unapplied",
    "project_dashboard",
    "read_content",
    "reconcile_job",
    "resolve_consistency_issue",
    "resolve_provider",
    "resolve_text_job_cost",
    "retry_preview",
    "review_gate",
    "review_queue",
    "review_sign",
    "review_state",
    "save_content",
    "scan_consistency",
    "shot_asset_ids",
    "shot_source_version",
    "shot_variant_ids",
    "shots_csv",
    "shots_markdown",
    "shots_view",
    "submit_doc_ai_job",
    "submit_job",
    "verify_job_links",
    "text_ai_route",
    "text_route_pricing",
    "version_token",
    "workbench",
    "worker_status",
    "set_concurrency",
    "concurrency_now",
    "AUDIO_MIME_TYPES",
    "MAX_AUDIO_BYTES",
    "audio_upload",
    "build_notebooklm_bundle",
    "cleanup_uploaded_audio",
    "upscale_asset_image",
]

# ---------- 兼容：原单文件暴露的间接引用 ----------
#
# 拆分前 `services.py` 里 `import adapters` / `import extraction_runs` 这些
# 模块级 import 会让它们成为 `services.adapters` 这类属性。有 4 个测试
# 用这个形式做 monkeypatch（`monkeypatch.setattr(services.adapters, "health", ...)`），
# 拆包后这些属性就不再存在了。
#
# 这里把它们补回来，**只为兼容这些用法**。新代码请直接
# `import adapters`，不要写 `services.adapters`——那会让"services 依赖谁"
# 变得看不出来。
import adapters as adapters                    # noqa: E402,F401
from config import ALLOW_MOCK                  # noqa: E402,F401  —— 测试用 monkeypatch.setattr("services.ALLOW_MOCK", ...)
from models import JOB_STATUSES                # noqa: E402,F401  —— `reviewkit.py` 通过 services 取它（既有的间接依赖）
from repositories.extraction import runs as extraction_runs   # noqa: E402,F401
from repositories.jobs import jobs as job_repo                # noqa: E402,F401
from repositories.model_center import model_center as registration_repo  # noqa: E402,F401
