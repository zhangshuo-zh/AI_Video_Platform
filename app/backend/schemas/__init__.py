"""请求/响应的数据结构（按域拆包后的门面）。

原来这里是一个 2513 行的 `models.py`，把 172 个定义挤在一个文件里：项目、作业、
成本、资产、文档、审核、产线、音频、成片、模型中心……改一处要滚很远，
两个人同时改不同域必冲突。

现在按域拆到 `schemas/` 下的 21 个模块，**本文件只做 re-export**，
保证 `from models import XxxIn` 这 25 个调用方一行都不用改。

## 拆分是纯搬迁

每个类、函数、常量的**正文逐字未动**（连注释一起搬），只是换了文件。
唯一的改动是 import：原来靠"同一文件内随便引"，现在显式写成 `from .xxx import`。

## 分层顺序（照依赖图拓扑排的，不要随便改）

    enums → jobs → costs → content → review → audio → composition → model_center
    → users → members → system → diagnosis → workbench → dashboard → production
    → assets → documents → extraction → pipeline → tokens → projects

这条链是无环的（用 `graphlib.TopologicalSorter` 验过）。加新模块时先想清楚它依赖谁。
`enums` 是最底层：纯常量（`CAPABILITIES`／`UNITS`／`ASSET_KINDS`／各种 `Literal`
别名）与 `job_state` 的状态组，`repositories/ordering.py` 也直接依赖它。

## 两处遗留（有意保留）

1. `schemas/jobs.py` 的 `JobOut.from_row()` 里有一句
   `from repositories.jobs import retry_reason` 的函数内延迟导入（避开
   models ↔ repositories 环）。它跟着搬过去了，**没删**——删除需要改成
   "由调用方传入 retry_hint"，那会动所有调用 `JobOut.from_row` 的地方。

2. `models.py` 现在只是个 `from schemas import *` 的门面。**不要往里加新东西**：
   新模型加到 `schemas/<域>.py`，再在 `schemas/__init__.py` 里 re-export 一次。
   否则这里会重新长成第二个大文件。
"""


from .assets import (
    AssetProfileIn, AssetProfileOut, VariantIn, VariantUpdateIn, VariantOut, AssetGenIn,
    VariantSwapIn, VariantTextSnapshot,
    AssetGenOut, AssetGenPreviewOut, AssetImageImportIn, AssetImageImportOut, AssetImagePurposeIn,
    AssetGenerationBatchIn, AssetGenerationStepIn, AssetGenerationStepOut, AssetStepTemplateIn, AssetStepPreviewOut,
    AssetImageBatchIn, AssetCandidateReviewIn, AssetReversePromptIn, AssetReversePromptOut,
    AssetRandomCharacterIn, AssetRandomCharacterOut, AssetImageUpscaleIn, AssetImageUpscaleOut,
    AssetRefinePromptIn, AssetRefinePromptOut,
    AssetTranslatePromptIn, AssetTranslatePromptOut,
    AssetRerollAttrIn, AssetRerollAttrOut, AssetInboxSlot, AssetInboxImageOut, AssetInboxSkippedOut, AssetInboxImportOut,
    AssetBatchDeleteIn, AssetBatchDeleteFailedItem, AssetBatchDeleteOut,
)

from .audio import (
    AudioDeskOut, AudioLevelIn, AudioMixIn, AudioAuditionIn,
    AudioClipIn, AudioClipUpdateIn, AudioClipOut, AudioCapabilitiesOut,
    AudioBatchTtsIn, AudioBatchTtsOut, AudioLipSyncIn, AudioLipSyncOut
)

from .composition import (
    CompositionAudioGains,
    CutCompareIn, CutCopyIn, CompositionIn, CompositionOut, CompositionRework, ReworkPick, SubtitleFileOut, SeasonIn, SeasonCancelIn, SeasonOut
)

from .content import (
    EpisodeReorderIn,
    SceneImageIn, SceneTargetIn, SceneReferencesIn,
    EpisodeAssetPresetIn, ShotReferenceChangeIn, AssetReferenceReplacementIn, ShotReferenceRequirement,
    EpisodeIn, EpisodeStatusIn, EpisodeOut, ShotIn, ShotUpdateIn, ShotPatchIn, ShotCutIn, AdoptedVideoIn, ShotReorderIn, ContextIn, ShotOut, AssetIn,
    ShotJobLatest, ShotJobPreview, ShotCapabilitySummary, ShotJobSummary, ContinuityAsset, ContinuityVariant,
    AssetFormSummary, AssetImageSource, AssetOut, AssetCoverIn, AssetShotOut, AssetImpactOut,
    ShotExtractFrameIn, ShotExtractFrameOut, APPEARANCE_ATTR_KEYS, AppearanceAttrKey,
    ATTR_KEYS_BY_KIND, AssetAttrKey, PropAttrKey, SceneAttrKey, clean_appearance_attrs
)

from .costs import (
    CostBucket, CostCurrencyOut, LocalCostOut, CostSummaryOut, GenerationProfileIn,
    GenerationProfileUpdateIn, GenerationProfileOut, ValidationIn, ValidationOut
)

from .dashboard import (
    DashboardBucket, DashboardSignBucket, DashboardCostRow, ProjectDashboardOut
)

from .diagnosis import (
    JobDiagnosisBody, JobDiagnosisOut
)

from .documents import (
    ProjectDraftOptionsOut, ProjectDraftPreviewOut, ProjectDraftSubmitIn,
    ProjectSummaryOptionsOut, ProjectSummaryPreviewOut, ProjectSummarySubmitIn,
    DocumentIn, DocumentUpdateIn, DocumentBriefIn, DocStatusIn, DocContentIn, DocumentOut, DocContentOut,
    DocAiOptionsOut, DocAiSubmitIn, DocAiJobOut, DocAiPreviewOut, DocSaveOut,
    DocAiApplyIn, DocAiApplyOut, DocVersionOut, DocDiffOut, DocLockOut
)

from .enums import (
    CAPABILITIES, BACKENDS, BACKEND_ORDER, UNITS, BILLABLE_LABELS, VALIDATION_KINDS,
    ERROR_LABELS, ProjectStatus, EpisodeStatus, JOB_STATUSES, JOB_RUNNING, JOB_FINISHED,
    ASSET_KINDS, AssetKind, VARIANT_KINDS, VariantType, ASSET_GEN_OPERATIONS,
    AssetGenOperation, DOC_KINDS, DocKind, DocStatus, DocAiOperation, ExtractItemKind,
    AudioKind, SHOT_TRANSITIONS, ShotTransition, CAMERA_MOVES,
    BillingUnit, Capability, DispatchMode, HostingSource, PolicyPreference, ConnectionType,
    SupportedConnectionType, ValidationKind, ValidationState, ProbeState
)

from .extraction import (
    ExtractFileIn, ExtractSubmitIn, ExtractRunOut, ExtractItemOut, ExtractAcceptIn, ExtractMergeIn,
    ExtractRejectIn, ExtractionOptionsOut, ExtractionDecisionOut,
    MatchBinding, ExtractShotImportIn, ExtractShotImportOut
)

from .jobs import (
    JobEstimateIn, JobSubmitIn, JobOut, JobDetailOut, RetryStep, JobComfyWorkflowOut, JobLogOut, JobArtifactOut,
    WorkerStatusOut, WorkerLimitIn, WorkerLimitOut,
    WorkerProcessOut, WorkerStartIn, WorkerStopIn,
    WorkerDaemonIn, WorkerDaemonOut,
    NotificationOut, NotificationInboxOut, NotificationReadIn, NotificationReadOut,
    JobReconcileIn, JobAttentionIn, JobRetryBatchIn, JobRetryPreviewOut, JobRetryBatchOut
)

from .story import StoryId, StoryEntry, StoryUpdate
from .knowledge import (
    AFFIX_CATEGORIES, AffixCategory, ISSUE_CATEGORIES, IssueCategory,
    ISSUE_SEVERITIES, IssueSeverity, ISSUE_STATUSES, IssueStatus,
    StyleAffixIn, StyleAffixUpdateIn, StyleAffixOut,
    ConsistencyEvidence, ConsistencyIssueOut, ConsistencyScanOut, ConsistencyResolveIn
)

from .members import (
    ProjectMemberOut, ProjectMemberIn, ProjectTransferIn, ProjectMembersOut,
    UserDeleteIn
)

from .model_center import (
    ModelPolicyRowOut, ModelSceneRowOut, ModelCandidateOut, EngineRowOut,
    REG_SOURCES, POLICY_PREFERENCES, LicenseType, LicenseReviewStatus, ModelLicenseFields,
    ModelRegistrationIn, ModelRegistrationPatch,
    EngineGPUConfig, EngineInstanceIn, EngineInstancePatch, EngineInstanceOut, ModelPolicyIn, AgentRunIn,
    RuntimePathIn, RuntimePathItem, RuntimePathsOut,
    SecretItem, SecretProbeOut, SecretsOut,
    SecretValueIn, SecretValueOut, SecretValuesOut,
    ModelCatalogOut, ModelStatsOut, ModelProbeOut, ModelMutationOut, CloudModelSyncOut, GeminiCloudModelOut,
    ModelPoliciesOut, ModelPoliciesSaveOut, ConfigChangesOut, ModelScenesOut, ModelResolveOut,
    ComfyUICheckpointsOut, ComfyUIInstanceOut, ComfyUIPreflightIn, ComfyUIPreflightOut,
    EngineListOut, EngineMutationOut, EngineProbesOut, EngineProbeOut, EngineActionOut,
    AgentOverviewOut, AgentConfigsOut, AgentToolsOut, AgentPlanOptionsOut,
    AgentRunCreateOut, AgentRunListOut, AgentRunDetailOut, AgentPendingOut,
    ChatGPTConnectionOut, ChatGPTModelsOut, ChatGPTDraftOut, ChatGPTAcceptOut, ChatGPTUsageOut
)

from .pipeline import (
    PipelinePlan, PipelineRunIn, PipelineCancelIn, PipelineNodeOut, PipelineEventOut,
    PipelineProgressOut, PipelineRunOut, PipelineRunSummaryOut, PipelineTemplateNodeOut,
    PipelineTemplateOut, JobReviewOut, JobReviewQueueItem, PipelinePreflightOut
)

from .keyframe_board import BoardImport, FrameTarget, KeyframeGuide
from .segment_rework import (MAX_FRAMES, MAX_ID, SegmentRange, SegmentPlan, SegmentReplacement,
                             SegmentSource, SegmentTarget, TrackingBox, ContinuityTarget, MotionClipIn)
from .production import (
    ProductionEntry, ProductionEpisodeBrief, ProductionAssets, ProductionOverview,
    StageNumbers, EpisodeStageNumbers, ProjectStage,
    ProductionStage, ProductionNextTask, ProductionCounts, ProductionBoard, ProductionShotTask, ProductionHandoff,
    ProductionMemory, ProductionDisk, ProductionTeam, ProductionMoney, ProductionRecovery,
    VideoSample, ScheduleGroup, ForecastGroup, VideoBudgetIn, VideoForecast,
    ProductionEstimate, ProductionStats, ProjectProductionOut,
    ContextOut, PrecheckOut, ShotIndexItem, ShotWorkbenchOut,
    WorkbenchAsset, WorkbenchVariant, WorkbenchRefs, WorkbenchReadiness,
)

from .projects import (
    ArtStyle, GenreStyle, ProjectIn, ProjectStatusIn, ProjectBatchIn, ProjectBatchDeleteIn, ProjectSkip,
    ProjectNote, ProjectBatchOut, ProjectTagsIn, ProjectUpdateIn, ProjectPatch, ProjectCostOut,
    ProjectCard, ProjectCover, ProjectCoverIn, ProjectCoverOption,
    ProjectOut, ProjectSummary, ProviderOut, ProviderUpdate, ProviderOptionOut,
    CurrentProviderOut
)

from .review import (
    ReviewIssueIn, ReviewIssueUpdate, ReviewIssueOut, ReviewIssuesOut,
    ReviewWorkMedia, ReviewWorkCandidate, ReviewWorkTarget, ReviewWorkVerification, ReviewWorkItem, ReviewWorkOut,
    ReviewSignIn, ReviewCheckItemIn, ReviewCheckIn, ReviewBatchItemIn, ReviewBatchIn,
    ReviewGateOut, ReviewQueueItem,
    JobChecklistOut, JobReviewBatchOut, AgentActionQueueOut, AgentStepReviewOut
)

from .system import (
    CacheInfoOut, CpuInfoOut, DiskInfoOut, GcExecuteIn, GcExecuteOut,
    GcItemOut, GcPreviewOut, HealthOut, MemInfoOut, ProviderManifestOut,
    SystemResourcesOut,
)

from .tokens import (
    provider_slot_version, _digest, asset_version, profile_version
)

from .users import (
    UserOut, UserCreateIn, UserUpdateIn, PasswordResetIn, UserRolesIn, RoleOut,
    PermissionOut, RolePermIn, AuthProfileOut, OkOut, PasswordChangeOut
)

from .workbench import (
    WorkbenchCounts, WorkbenchProject, WorkbenchThroughput, WorkbenchOut
)

from .flute import FLUTE_STATES, FluteAssemble, FluteBoardEdit, FluteSegment, FluteSlot, FluteStyle, flute_stages
from .shot_workflows import (
    ShotWorkflowBlock,
    ShotWorkflowStage,
    ShotWorkflowDefinition,
    ShotWorkflowPreset,
    ShotWorkflowUpdate,
    ShotWorkflowPreview,
    default_shot_stage,
    shot_workflow_catalog,
    SHOT_WORKFLOW_MODELS,
    SHOT_WORKFLOW_SOURCES,
    SHOT_WORKFLOW_STYLES,
)

__all__ = [
    "FLUTE_STATES", "FluteAssemble", "FluteBoardEdit", "FluteSegment", "FluteSlot", "FluteStyle", "flute_stages",
    "ShotWorkflowBlock",
    "ShotWorkflowStage",
    "ShotWorkflowDefinition",
    "ShotWorkflowPreset",
    "ShotWorkflowUpdate",
    "ShotWorkflowPreview",
    "default_shot_stage",
    "shot_workflow_catalog",
    "SHOT_WORKFLOW_MODELS",
    "SHOT_WORKFLOW_SOURCES",
    "SHOT_WORKFLOW_STYLES",
    "StoryId", "StoryEntry", "StoryUpdate",
    "BoardImport", "FrameTarget", "KeyframeGuide",
    "MAX_FRAMES", "MAX_ID", "SegmentRange", "SegmentPlan", "SegmentReplacement", "SegmentSource", "SegmentTarget",
    "TrackingBox", "ContinuityTarget", "MotionClipIn",
    "ProjectDraftOptionsOut",
    "ProjectDraftPreviewOut",
    "ProjectDraftSubmitIn",
    "ProjectSummaryOptionsOut",
    "ProjectSummaryPreviewOut",
    "ProjectSummarySubmitIn",
    "EpisodeReorderIn",
    "CompositionAudioGains",
    "ModelPolicyRowOut", "ModelSceneRowOut", "ModelCandidateOut", "EngineRowOut",
    "BillingUnit",
    "AFFIX_CATEGORIES",
    "ASSET_GEN_OPERATIONS",
    "ASSET_KINDS",
    "AffixCategory",
    "AgentRunIn",
    "SceneImageIn", "SceneTargetIn", "SceneReferencesIn",
    "EpisodeAssetPresetIn",
    "ShotReferenceChangeIn",
    "ShotReferenceRequirement",
    "AssetReferenceReplacementIn",
    "AssetCoverIn",
    "AssetGenIn",
    "AssetGenOperation",
    "AssetGenOut",
    "AssetGenPreviewOut",
    "AssetGenerationBatchIn",
    "AssetGenerationStepIn",
    "AssetGenerationStepOut",
    "AssetStepTemplateIn",
    "AssetStepPreviewOut",
    "AssetImageUpscaleIn",
    "AssetImageUpscaleOut",
    "AssetImageImportIn",
    "AssetImageImportOut",
    "AssetImageBatchIn",
    "AssetCandidateReviewIn",
    "AssetImagePurposeIn",
    "AssetIn",
    "AssetKind",
    "AssetFormSummary",
    "AssetImageSource",
    "AssetOut",
    "AssetProfileIn",
    "AssetProfileOut",
    "AssetShotOut",
    "AudioBatchTtsIn",
    "AudioBatchTtsOut",
    "AudioCapabilitiesOut",
    "AudioDeskOut", "AudioLevelIn", "AudioMixIn", "AudioAuditionIn",
    "AudioClipIn",
    "AudioClipOut",
    "AudioClipUpdateIn",
    "AudioKind",
    "AudioLipSyncIn",
    "AudioLipSyncOut",
    "BACKENDS",
    "BACKEND_ORDER",
    "ConsistencyEvidence",
    "ConsistencyIssueOut",
    "ConsistencyResolveIn",
    "ConsistencyScanOut",
    "ISSUE_CATEGORIES",
    "ISSUE_SEVERITIES",
    "ISSUE_STATUSES",
    "IssueCategory",
    "IssueSeverity",
    "IssueStatus",
    "StyleAffixIn",
    "StyleAffixOut",
    "StyleAffixUpdateIn",
    "BILLABLE_LABELS",
    "CAPABILITIES",
    "Capability",
    "CutCompareIn", "CutCopyIn",
    "CompositionIn",
    "CompositionOut",
    "CompositionRework",
    "ReworkPick",
    "ConnectionType",
    "ContextIn",
    "CostBucket",
    "CostCurrencyOut",
    "CostSummaryOut",
    "CurrentProviderOut",
    "DOC_KINDS",
    "DashboardBucket",
    "DashboardCostRow",
    "DashboardSignBucket",
    "DispatchMode",
    "DocAiApplyIn",
    "DocAiApplyOut",
    "DocAiJobOut",
    "DocAiOperation",
    "DocAiOptionsOut",
    "DocAiPreviewOut",
    "DocAiSubmitIn",
    "DocContentIn",
    "DocContentOut",
    "DocDiffOut",
    "DocKind",
    "DocLockOut",
    "DocSaveOut",
    "DocStatus",
    "DocStatusIn",
    "DocVersionOut",
    "DocumentIn",
    "DocumentOut",
    "DocumentUpdateIn",
    "DocumentBriefIn",
    "ERROR_LABELS",
    "EngineGPUConfig",
    "EngineInstanceIn",
    "EngineInstanceOut",
    "EngineInstancePatch",
    "EpisodeIn",
    "EpisodeOut",
    "EpisodeStatus",
    "EpisodeStatusIn",
    "ExtractAcceptIn",
    "ExtractItemKind",
    "ExtractItemOut",
    "ExtractMergeIn",
    "ExtractRejectIn",
    "ExtractRunOut",
    "MatchBinding",
    "ExtractShotImportIn",
    "ExtractShotImportOut",
    "ExtractFileIn", "ExtractSubmitIn",
    "GcExecuteIn",
    "GcExecuteOut",
    "GcItemOut",
    "GcPreviewOut",
    "GenerationProfileIn",
    "GenerationProfileOut",
    "GenerationProfileUpdateIn",
    "HealthOut",
    "HostingSource",
    "JOB_FINISHED",
    "JOB_RUNNING",
    "JOB_STATUSES",
    "JobArtifactOut",
    "JobAttentionIn",
    "JobDetailOut",
    "RetryStep",
    "JobDiagnosisBody",
    "JobDiagnosisOut",
    "JobEstimateIn",
    "JobLogOut",
    "JobOut",
    "JobReconcileIn",
    "JobRetryBatchIn",
    "JobRetryPreviewOut",
    "JobReviewOut",
    "JobReviewQueueItem",
    "JobSubmitIn",
    "LocalCostOut",
    "ModelPolicyIn",
    "ModelRegistrationIn",
    "ModelRegistrationPatch",
    "POLICY_PREFERENCES",
    "PasswordResetIn",
    "PermissionOut",
    "PipelineCancelIn",
    "PipelineEventOut",
    "PipelineNodeOut",
    "PipelineProgressOut",
    "PipelinePlan",
    "PipelineRunIn",
    "PipelineRunOut",
    "PipelineRunSummaryOut",
    "PipelineTemplateNodeOut",
    "PipelineTemplateOut",
    "PolicyPreference",
    "ProbeState",
    "ProductionAssets",
    "ProductionBoard",
    "ProductionShotTask",
    "ProductionHandoff",
    "ProductionCounts",
    "ProductionDisk",
    "ProductionEntry",
    "ProductionEpisodeBrief",
    "VideoSample", "ScheduleGroup", "ForecastGroup", "VideoBudgetIn", "VideoForecast",
    "ProductionEstimate",
    "ProductionMemory",
    "ProductionMoney",
    "ProductionRecovery",
    "ProductionNextTask",
    "ProductionOverview",
    "StageNumbers", "EpisodeStageNumbers", "ProjectStage",
    "ProductionStage",
    "ProductionStats",
    "ProductionTeam",
    "ProjectBatchDeleteIn",
    "ProjectBatchIn",
    "ProjectBatchOut",
    "ProjectCostOut",
    "ProjectDashboardOut",
    "ProjectIn",
    "ProjectMemberIn",
    "ProjectMemberOut",
    "ProjectMembersOut",
    "ProjectNote",
    "ArtStyle",
    "GenreStyle",
    "ProjectCard",
    "ProjectCover",
    "ProjectCoverIn",
    "ProjectCoverOption",
    "ProjectOut",
    "ProjectPatch",
    "ProjectProductionOut",
    "ProjectSkip",
    "ProjectStatus",
    "ProjectStatusIn",
    "ProjectSummary",
    "ProjectTagsIn",
    "ProjectTransferIn",
    "ProjectUpdateIn",
    "ProviderOptionOut",
    "ProviderOut",
    "ProviderUpdate",
    "REG_SOURCES",
    "ReviewBatchIn",
    "ReviewBatchItemIn",
    "ReviewIssueIn", "ReviewIssueOut", "ReviewIssueUpdate", "ReviewIssuesOut",
    "ReviewWorkMedia", "ReviewWorkCandidate", "ReviewWorkTarget", "ReviewWorkVerification", "ReviewWorkItem", "ReviewWorkOut",
    "ReviewCheckIn",
    "ReviewCheckItemIn",
    "ReviewGateOut",
    "ReviewQueueItem",
    "ReviewSignIn",
    "RoleOut",
    "RolePermIn",
    "RuntimePathIn",
    "RuntimePathItem",
    "RuntimePathsOut",
    "SecretItem",
    "SecretProbeOut",
    "SecretsOut",
    "SecretValueIn",
    "SecretValueOut",
    "SecretValuesOut",
    "SeasonCancelIn",
    "SeasonIn",
    "SeasonOut",
    "CAMERA_MOVES",
    "SHOT_TRANSITIONS",
    "ShotIn",
    "ShotUpdateIn",
    "AdoptedVideoIn", "ShotCutIn",
    "ShotPatchIn",
    "ShotOut",
    "ShotJobLatest", "ShotJobPreview", "ShotCapabilitySummary", "ShotJobSummary",
    "ContinuityAsset", "ContinuityVariant",
    "ShotReorderIn",
    "ShotExtractFrameIn",
    "ShotExtractFrameOut",
    "ShotTransition",
    "SubtitleFileOut",
    "SupportedConnectionType",
    "UNITS",
    "UserCreateIn",
    "UserDeleteIn",
    "UserOut",
    "UserRolesIn",
    "UserUpdateIn",
    "VALIDATION_KINDS",
    "VARIANT_KINDS",
    "ValidationIn",
    "ValidationKind",
    "ValidationOut",
    "ValidationState",
    "VariantIn",
    "VariantOut",
    "VariantType",
    "VariantUpdateIn",
    "VariantSwapIn",
    "VariantTextSnapshot",
    "WorkbenchCounts",
    "WorkbenchOut",
    "WorkbenchProject",
    "WorkbenchThroughput",
    "WorkerStatusOut",
    "WorkerLimitIn",
    "WorkerLimitOut",
    "WorkerProcessOut",
    "WorkerStartIn",
    "WorkerStopIn",
    "WorkerDaemonIn",
    "WorkerDaemonOut",
    "NotificationOut",
    "NotificationInboxOut",
    "NotificationReadIn",
    "NotificationReadOut",
    "AgentActionQueueOut", "AgentConfigsOut", "AgentOverviewOut", "AgentPendingOut",
    "AgentPlanOptionsOut", "AgentRunCreateOut", "AgentRunDetailOut", "AgentRunListOut",
    "AgentStepReviewOut", "AgentToolsOut", "AssetImpactOut", "AssetReversePromptIn",
    "AssetReversePromptOut", "AssetRandomCharacterIn", "AssetRandomCharacterOut",
    "APPEARANCE_ATTR_KEYS", "AppearanceAttrKey", "clean_appearance_attrs",
    "ATTR_KEYS_BY_KIND", "AssetAttrKey", "PropAttrKey", "SceneAttrKey",
    "AssetRerollAttrIn", "AssetRerollAttrOut", "AssetRefinePromptIn", "AssetRefinePromptOut",
    "AssetTranslatePromptIn", "AssetTranslatePromptOut",
    "AssetInboxSlot", "AssetInboxImageOut", "AssetInboxSkippedOut", "AssetInboxImportOut",
    "AssetBatchDeleteIn", "AssetBatchDeleteFailedItem", "AssetBatchDeleteOut",
    "LicenseType", "LicenseReviewStatus", "ModelLicenseFields",
    "AudioCapabilitiesOut",
    "AuthProfileOut", "ChatGPTAcceptOut", "ChatGPTConnectionOut", "ChatGPTDraftOut",
    "ChatGPTModelsOut", "ChatGPTUsageOut", "ComfyUICheckpointsOut", "ComfyUIInstanceOut",
    "ComfyUIPreflightIn", "ComfyUIPreflightOut", "ConfigChangesOut", "ContextOut",
    "EngineActionOut", "EngineListOut", "EngineMutationOut", "EngineProbeOut",
    "EngineProbesOut", "ExtractionDecisionOut", "ExtractionOptionsOut",
    "JobChecklistOut", "JobComfyWorkflowOut", "JobRetryBatchOut", "JobReviewBatchOut",
    "ModelCatalogOut", "ModelMutationOut", "ModelPoliciesOut", "ModelPoliciesSaveOut",
    "ModelProbeOut", "ModelResolveOut", "ModelScenesOut", "ModelStatsOut",
    "CloudModelSyncOut", "GeminiCloudModelOut",
    "OkOut", "PasswordChangeOut", "PipelinePreflightOut", "PrecheckOut",
    "ProviderManifestOut", "ShotIndexItem", "ShotWorkbenchOut",
    "WorkbenchAsset", "WorkbenchVariant", "WorkbenchRefs", "WorkbenchReadiness",
    "CacheInfoOut", "CpuInfoOut", "DiskInfoOut", "MemInfoOut", "SystemResourcesOut",
    "_digest",
    "asset_version",
    "profile_version",
    "provider_slot_version",
]
