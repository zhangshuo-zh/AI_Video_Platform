# AI 视频生产平台开发规则

Codex 与 Antigravity 共用本规则。先读[开发与发布说明](文档/主线发布与回归.md)和本机 avp-flow 手册。规则、身份或路径不清时先只读核对，不猜测任务归属。

## 目录和会话

- Codex 方案 B 在同一项目内以 `01-正式项目` 为主目录、项目总目录为辅助目录。正式目录保留已验证的 main，仅用于查看、管理工作树及已授权的维护。禁止直接开发、提交、推送或切换分支。
- 仅主账号单仓。受支持的 Codex 会话在正式管理根执行 `avp-flow check`，核对最新主仓基线、工作树和分支。依次执行 `dev-review prepare avp <分支>`、`avp-flow start <分支>`，核对路径与完整起点，再由原会话在首次编辑前执行 `dev-review bind`。仅在 `02-开发任务` 下本会话登记的工作树开发。续作只用 `dev-review show`，按实际任务目录临时关联变更面板。
- Antigravity 默认只读分析与草案。仅桌面端顶层会话在本机官方钩子核验身份后，可用 `~/.local/bin/agy-task whoami` 核对项目，按明确授权用 `~/.local/bin/agy-task start feat/example` 新建并登记自己的独立任务。首次修改前及续作均用 `~/.local/bin/agy-task show feat/example` 核实路径和分支，示例分支换成本次任务名。项目文件只在本人新建且已核实的任务根按授权编辑，不接管旧任务。不得借用 CODEX_THREAD_ID、直接转交工作树、绕过受管流程预览、暂存、提交或推送，也不得自行部署或清理任务。身份缺失、冲突或规则不明时停止写入。
- 保持默认沙箱。只认带有 `client`、`project`、`identity` 和对应 `operation` 的最终登记回执。仅有中间确认、超时或错误时停止，先核对任务现场，不重放参数、不补绑、不改权限。
- 反重力仅可在原桌面顶层会话预览本人独立任务。保持默认沙箱，通过 `run_command` 逐条单独执行。先用 `~/.local/bin/agy-task whoami` 和 `~/.local/bin/agy-task show feat/example` 核对身份与任务，示例分支替换为实际分支。除只读查询外，每次操作均须用户明确授权并在桌面逐次确认。
- 用 `~/.local/bin/agy-task preview-start feat/example` 启动。视频平台仅支持本机演示数据（demo）或空库（改用 `~/.local/bin/agy-task preview-empty feat/example`）。每次使用独立临时快照和专属 Chrome，不复用用户浏览器或数据。禁止接入正式服务、导入真实快照、使用云档或付费生成。不得展示凭据或私有路径。
- 用 `~/.local/bin/agy-task preview-status feat/example` 查询，`~/.local/bin/agy-task preview-stop feat/example` 停止。确认已停止且用户确认数据可丢弃后，才可用 `~/.local/bin/agy-task preview-clean feat/example 012345abcdef` 仅清理该实例及临时浏览器数据。示例号须换成状态回执中的 `preview.id`（12 位小写十六进制）。状态不明、占用或有 KEEP 时保留现场。代码变化后须先停止、确认并清理旧实例，再重新启动。预览不替代全量验收，不授权清理任务或发布。
- 启动测试、复核申请、获取计划、批准、提交、提交后预检、发布计划、推送、本机维护计划和执行限官方 Antigravity 桌面顶层会话。保持默认沙箱，通过 `run_command` 逐条单独执行，均须用户明确授权并在桌面逐次确认。
- 作者用 `~/.local/bin/agy-task show feat/example` 核对归属、基线和全部变更，获准后用 `~/.local/bin/agy-task test feat/example` 在隔离副本运行全量测试，再用 `~/.local/bin/agy-task result feat/example` 查询。身份、项目、分支、轮次和快照一致且 `local.status=passed` 才算该快照通过。运行中只查询，失效或不明时停止，不重复启动。测试不替代专项、独立复核或发布验收。
- 同轮 `review=available` 只表示可申请复核。作者暂停编辑，可用 `~/.local/bin/agy-task review-request feat/example` 申请独立复核，有效 24 小时。禁止同会话自审、借用身份或自动转派。也可由 Codex 或用户在反重力外沿用 `agy-local-review plan` 和 `agy-local-review approve`，每轮只选一种方式。
- 复核人须在同一项目的另一独立官方桌面顶层会话，先用 `~/.local/bin/agy-task whoami` 核对独立身份，再用 `~/.local/bin/agy-task review-plan feat/example` 获取清单。逐项只读核对完整快照、真实差异和测试，不得修改或接管作者工作树。无阻塞后按 `~/.local/share/dev-review/ANTIGRAVITY.md` 在本人官方 `artifactDirectoryPath` 新建仅本人可读写的普通文件 `agy-review-<run>.json`，禁止链接。用 `~/.local/bin/agy-task review-approve feat/example <run>` 一次性批准。将 `<run>` 换成本轮 24 位小写十六进制编号。
- 作者原会话再用 `show` 和 `result` 核实同轮快照通过。核对独立复核的批准回执，另获提交授权后单独执行 `~/.local/bin/agy-task commit feat/example`。仅由宿主精确暂存已审核文件，通过现有钩子提交到本人本地任务分支。禁止直接运行 `git add`、`git commit` 或绕过钩子。提交后用 `show` 核对新提交和剩余变更。证据缺失、快照变化或回执不明时停止写入，先核查现场，不重复提交。追加提交须重新测试、复核和授权。禁止只提交部分变更或改写历史。
- 作者用 `show` 核对当前提交，确认工作树干净，另获授权后用 `~/.local/bin/agy-task preflight feat/example` 对已提交版本重跑全量，单独记录结果并保留原移交证据。用 `~/.local/bin/agy-task preflight-result feat/example` 只查询本轮。预检核对完整提交历史和复核证据，只读核对远端基线。仅 `preflight.status=passed` 且 `preflight.baseline=remote` 才算已核验远端基线。
- 默认只保留本地提交。仅作者原桌面顶层会话可从本人登记的干净任务树发布到用户已授权绑定的唯一主仓。无远端或 `local-only` 时禁止发布，反重力不得建仓或执行 `connect`。预检、复核和移交均不授权推送。按项目要求完成文档、专项验收和高风险变更的独立复审及恢复方案。代码、工具、依赖、证据或基线变化时停止，重新验收和复核。
- 仅当本轮预检通过且远端基线已核验，才可另获用户授权后单独执行 `~/.local/bin/agy-task publish-plan feat/example` 并在桌面确认。核对 `repo`、`branch`、`head`、`base`、`remote_base`、`run`、`snapshot`、完整提交清单和文件范围。计划不授权推送。
- 核对计划后，须另获用户当轮对主仓 `main`、`head` 和 `remote_base` 的明确推送授权，在桌面逐次确认，单独执行 `~/.local/bin/agy-task push feat/example <head> <remote_base>` 一次。用计划中的两个完整 SHA 按顺序替换占位符，各为 40 位小写十六进制值。只允许快进主仓 `main`。禁止手工 `git push`、强推、推送任务分支、删除主线、绕过钩子、使用 PR 或 Fork、另行触发 CI。
- 回读 `publication.status=confirmed` 后，原作者单独执行 `~/.local/bin/agy-task verify feat/example <head>`，使用同一完整提交号主动跟踪。推送失败或回执不明时只允许原作者用 `verify` 只读回查，绝不重发。`pending` 时只等待再查。核对同仓 `main` 的 `push`、完整 SHA、工作流、`run_id` 和 `attempt=1`。核对 `tests` 的 10 个分组及 `pytest` 汇总。只有首轮全部作业和步骤成功且 `ci.status=passed` 才算通过。失败、取消、漏跑、跳过、重跑或结果不明时停止，不自行重跑。Codex 沿用原发布流程，双方不得混用身份、工具或凭据。
- 反重力本机维护仅限本人发布时的原桌面顶层会话。保持默认沙箱，通过 `run_command` 逐条单独执行，计划和执行分别取得用户明确授权并逐次在桌面确认。先用 `whoami`、`show` 和 `verify` 重新核对身份、授权、本人登记的干净任务、工具、基线、测试和独立复核证据，确认远端主线仍是已推送的同一 `head` 且首轮 CI 全绿。任何变化或疑点均停止。
- 另获计划授权后执行 `~/.local/bin/agy-task maintain-plan feat/example`。只认 `maintenance.status=planned`，核对 `repo`、`previous`（本机正式 `main` 当前提交）、`head`、`run_id`、`attempt=1` 和 `restart`，确认本机更新范围、数据保护、恢复方案和停机要求。推送授权与计划均不授权执行维护。
- 另获用户对确切 `previous` 和 `head` 的本机维护授权后，视频平台还须单独取得短暂启停 API 与 Worker 的授权，仅用 `~/.local/bin/agy-task maintain-restart feat/example <previous> <head>`。确认 API 与单个受管 Worker 健康、无活动连接且队列空闲，保留局域网监听配置。宿主在服务在线时和停稳后各备份并校验一次数据库，更新后复验版本、API、Worker 心跳和受影响资源。禁止强停。
- 按顺序将 `<previous>` 和 `<head>` 换成计划中的完整 SHA，各为 40 位小写十六进制值。仅启动一次后台维护。宿主先保留并校验可恢复备份，只允许干净的正式 `main` 快进，更新后完整复验。
- 仅原作者原会话用 `~/.local/bin/agy-task maintain-result feat/example <head>` 只读回查同一提交。`running` 时只等待再查。仅 `maintenance.status=passed` 且备份校验和完整复验通过才算完成。失败、中断或回执不明时停止并保留现场，禁止盲重试、自动回滚、接管或手工操作正式目录及服务。维护成功与回收结果分别报告。Codex 沿用原维护与清理流程。
- 反重力自动回收仅限本次发布的原作者、原会话和同一任务实例。维护前停止预览，退出占用任务目录的程序。核对维护计划的 `cleanup`、分支、`previous` 和 `head`，另获用户对本次维护及回收范围的明确授权。有预览时须逐一确认该实例数据及专属临时浏览器资料可丢弃。
- 仅当计划为 `eligible` 且获准回收时，在上述维护命令的两个完整提交号后追加 `cleanup <preview>`，在同一次桌面维护确认中核准。将 `<preview>` 换成计划中的 12 位小写十六进制预览编号，无预览时填 `none`。需要保留、计划为 `retain` 或仅授权维护时不追加，保留整棵树。计划确认后条件变化即停止，禁止改参数续跑。旧授权不追溯，禁止单独补执行回收。
- 宿主在首轮 CI、备份、本机快进与完整复验全部通过后，再核实主线、归属、证据、锁、占用和全部文件，验证任务恢复包。仅自动移除本次已合入的工作树、本地分支及获准的已停止预览。遇到 KEEP、未提交或忽略文件、快照不符、视频预览业务数据变化或归属不明时保留。保留备份与审计记录，不授权其他部署或任务清理。
- 保持发布时的同一挂载目录（项目总目录或正式目录），用原会话的 `maintain-result` 查 `maintenance.cleanup.status`。仅 `cleaned` 表示回收完成，`retained` 表示保留，`interrupted` 表示可能部分完成。中断或结果不明时保留现场，只读核对恢复包、工作树、分支和预览，禁止重试、强删、自动回滚或处理其他会话。
- 跨客户端快照移交仅限同一受管项目、同一最新本地基线的 Codex 与 Antigravity。源任务须由本人提交、通过验收和独立复核且工作树干净。Codex 在本人任务根用 `~/.local/bin/task-bridge`，反重力在原桌面顶层会话中通过 `run_command` 调用 `~/.local/bin/agy-task`，保持默认沙箱，逐条原样执行。除只读的 `inspect` 外，四项写操作均须逐次明确授权，反重力还须逐次在桌面确认。
- 接收方按原流程新建并登记本人的干净目标分支和工作树，`show` 核实后执行 `request 目标分支 源分支`。源任务原会话 `show` 核实后执行 `offer 源分支 目标分支`，接收前可用 `revoke 源分支 目标分支` 撤销。接收方用 `inspect 目标分支 源分支` 只读核对范围，再用 `accept 目标分支 源分支` 一次性接收。申请与授权自申请起共 24 小时，反重力单次请求仍限 120 秒。源任务原会话须在额度耗尽前完成 `offer`，缺少有效授权时不得接收或接管。
- 仅将支持的文本差异复制到目标工作区，改动不暂存，目标 HEAD 和索引不变。保留源任务原状，禁止直接移交工作树、继承身份或凭据、自动转派或自动清理。双方各自重新 `show` 核对，异常保留现场，不盲重试。接收方须重新完整验收、独立复核并另获提交授权，提交后按项目要求复验和登记。移交不授权推送，原发布流程和权限不变。

## Codex 验收和发布

- 同步实现、测试和文档，核实完整差异、敏感信息与署名，精确暂存并执行 `git diff --cached --check`。先在独立任务根用 `avp-flow test` 验收暂存树，按影响范围补做浏览器及业务专项。独立复审通过后本地提交，用 `avp-flow review` 登记最终提交。预览仅使用隔离实例和测试数据，禁止连接正式数据库、读取真实密钥或发起付费生成。代码、工具或主线变化后重新验收，禁止绕过钩子。
- 默认仅本地保留。仅获当轮明确授权才可由原任务按专用流程快进主仓 main，不走 PR 或 Fork。核对同一提交全部云端检查，不擅自重跑。推送前同步维护受影响的使用说明、设计、需求和数据字典。更新本机需另获授权，先核对空闲状态、备份校验数据库，启停服务也须授权。本机更新及复验成功后仅回收本次已合入且无保留需求的任务，保留其他会话。
