/**
 * 模块清单：侧栏、命令面板、首页卡片都从这里取，避免三处各写一遍。
 * subs 是二级导航；desc/ents 只给首页卡片用。
 * desc 按设计稿 §3.2 的职责矩阵写：只说这一模块自己写什么，别的一律写成"引用"。
 *
 * 0037 起每个模块多两个字段：`group` 与 `group_label`（任务书 §11 的分组导航）。
 * 按工作流调整展示顺序，保留模块 id 和二级页下标。
 * `#assets/1/a57` 这类深链照旧有效——为导航调整而删页面是任务书明确禁止的。
 * 侧栏高亮、命令面板、首页卡片仍读同一份 MODULES，不另建第二张导航表。
 */
export const GROUPS = [
  { key: 'desk', label: '工作台' },
  { key: 'prepare', label: '创作准备' },
  { key: 'produce', label: '生产执行' },
  { key: 'quality', label: '质量与交付' },
  { key: 'platform', label: '平台能力' },
];

const G = Object.fromEntries(GROUPS.map((g) => [g.key, g.label]));

export const MODULES = [
  {
    id: 'overview', short: '地图', label: '模块地图', icon: 'ic-overview', subs: [],
    group: 'desk', group_label: G.desk,
    desc: '', ents: '',
  },
  {
    // 0037：项目生产工作台。它是"看进度、给下一步"的一页，不写业务事实——
    // 提交仍在生成中心、签字仍在审核中心，所以它排在项目中心之前但不是任何表的家。
    // 项目工作台与项目中心原来共用 ic-projects（同一个文件夹图形），
    // 侧栏里两个相邻入口长得一模一样，只能靠读字分辨。
    // 工作台是「项目进度与分集待办」，用带勾选行的看板图形；
    // 文件夹留给项目中心——那才是管 Project 实体本身的一页。
    id: 'production', short: '工作台', label: '项目工作台', icon: 'ic-board', subs: [],
    group: 'desk', group_label: G.desk, perms: ['project:read'],
    desc: '查看全项目九阶段进度、各集待办和费用。',
    ents: '只读聚合：Episode · Shot · Job · Review · Composition',
  },
  {
    id: 'projects', label: '项目中心', icon: 'ic-projects',
    // 合并成一页：筛选、切换、增删改都在同一张表上，新建收进弹窗，所以没有二级页了
    subs: [],
    group: 'desk', group_label: G.desk,
    desc: '创建和切换项目，管理标签、成员与归档。',
    ents: 'Project',
  },
  {
    id: 'writing', label: '创作中心', icon: 'ic-writing',
    subs: ['小说原文', '剧本改编', '分镜脚本'],
    group: 'prepare', group_label: G.prepare,
    desc: '编排分集，撰写小说和剧本，拆分镜头。',
    ents: 'Episode · Doc · Shot',
  },
  {
    // 0037：单镜头生产工作台。`hidden: true`＝不进侧栏、不进命令面板、不进首页卡片，
    // 但它是真页面，深链 `#shot/a123` 直接可达——从分镜表点「工作台」进来。
    // 为什么不挂成创作中心的第四个子页：`writing` 的地址参数已经被文档详情占了
    // （`#writing/0/a12` 是第 12 号文档），再拿同一个参数当镜头 id 就是两个含义。
    id: 'shot', label: '镜头工作台', icon: 'ic-writing', subs: [], hidden: true,
    group: 'prepare', group_label: G.prepare, perms: ['project:read'],
    desc: '一镜的生产档案：设定、引用、关键帧、视频、音频、预览、审核、能不能进合成。',
    ents: 'Shot · Job · Review',
  },
  {
    id: 'assets', label: '资产中心', icon: 'ic-assets',
    // v0.98 起二级导航是**工作区**，类型（全部／角色／场景／道具）降为资产库页内的 chip。
    // 和创作中心（小说／剧本／分镜）、产线中心（运行／模板／整季）同一套做法：
    // 侧栏高亮与页内切换必须是同一个值，类型那种"筛选条件"不该占一级导航。
    // 顺序必须与 views/assets.js 的 WORKSPACES 一字不差。
    subs: ['资产总览', '资产创作', '文本提取'],
    group: 'prepare', group_label: G.prepare,
    desc: '整理角色、场景和道具，维护各形态的参考图。',
    ents: 'Asset · AssetVariant',
  },
  {
    // 业务资料，不是运行时配置——两者曾叫 setting / settings，差一个字母
    id: 'knowledge', label: '设定中心', icon: 'ic-knowledge',
    subs: ['画风词缀', '矛盾审阅', '世界设定', '角色关系', '剧情时序'],
    group: 'prepare', group_label: G.prepare,
    desc: '整理世界观和角色关系，对照剧情时间线、参考图与设定矛盾。',
    ents: 'Knowledge',
  },
  {
    id: 'generate', label: '生成中心', icon: 'ic-generate',
    // W08 起这一页就是"队列 + 成本账 + 详情抽屉 + 参数模板"一整页：
    // 原来的三个二级标签里只有"队列"有内容，另外两个点了什么都不变。
    // 收成一个，参数模板做成页头按钮、产物进详情抽屉，不再留两个死入口。
    subs: ['队列成本'],
    group: 'produce', group_label: G.produce,
    desc: '提交生成任务，查看进度、产物和费用。',
    ents: 'Job · Task',
  },
  {
    // v0.90 阶段 C：编排层，排在生成中心之后——它读的是生成中心的事实。
    // perms 是进入门槛：job:read 就够了（viewer 也能看进度，签字与发起另按点卡）
    id: 'pipeline', label: '产线中心', icon: 'ic-pipeline',
    subs: ['产线运行', '产线模板', '整季排产'],
    subAliases: { '产线运行': ['运行监控'] },
    perms: ['job:read'],
    group: 'produce', group_label: G.produce,
    desc: '安排单集或整季生产，跟踪各节点的运行情况。',
    ents: 'PipelineRun · PipelineNode · SeasonRun',
  },
  {
    id: 'audio', label: '音频中心', icon: 'ic-audio',
    subs: ['配音管理', '音乐管理', '口型对齐', '音效管理'],
    group: 'produce', group_label: G.produce,
    desc: '管理对白、配音、音乐和音效，校准口型。',
    ents: 'Task',
  },
  {
    id: 'review', label: '审核中心', icon: 'ic-review',
    // 二级页与页内分页一一对应（0025 起多了产物审核）：侧栏高亮和页面看到的
    // 必须是同一个值，所以这里的顺序要与 views/review.js 的 TABS 一字不差
    // 0041 起多了第三栏「动作审批」：智能体要执行的写操作在这里签。
    // 顺序仍须与 views/review.js 的 TABS 一字不差（router 按下标钳位）。
    subs: ['文档审核', '产物审核', '动作审批'],
    group: 'quality', group_label: G.quality,
    desc: '审核文档与生成结果，签字、退回或审批操作。',
    ents: 'Review',
  },
  {
    // v0.91 阶段 D：成片是产线的下游，读者先看"这一集什么时候能出片"。
    // 它同样只读 Job 的事实：视频、sha256、时长都来自那条合成作业。
    id: 'composition', label: '成片中心', icon: 'ic-composition',
    subs: ['成片合成'],
    perms: ['job:read'],
    group: 'quality', group_label: G.quality,
    desc: '编排已审核的镜头，预览时间线并导出成片。',
    ents: 'Composition',
  },
  {
    id: 'delivery', label: '交付中心', icon: 'ic-delivery', subs: [],
    perms: ['job:read'], group: 'quality', group_label: G.quality,
    desc: '核对成片签字和质检，导出多规格视频、字幕与音轨，追溯交付历史。',
    ents: 'DeliveryPackage',
  },
  {
    // v0.99 从系统设置里拆出来的一级菜单。放在 utility 分组、系统设置之前：
    // 它和系统设置一样不是业务模块，但管的是"模型与引擎"这件具体的事。
    // subs 的顺序必须与 views/models.js 的 SUBS 一字不差（router 会按这个下标钳位）。
    // perms 沿用 system:config——不新增权限点，18 个权限点保持原样。
    id: 'models', label: '模型中心', icon: 'ic-models',
    subs: ['模型仓库', '引擎管理', '调用策略', '进程验证', '训练中心', '存储管理'], utility: true,
    subAliases: { '进程验证': ['运行监控', '进程与日志', '进程与验证'] },
    perms: ['system:config'],
    group: 'platform', group_label: G.platform,
    desc: '管理模型、引擎、调用策略和 Worker 进程，查看日志与验证记录。'
      + '规格仍以适配器清单为唯一来源；选路与排队仍归生成中心那一个队列，这里不开第二条路。',
    ents: 'ModelRegistration · ModelPolicy',
  },
  {
    // 智能体中心（0041）。它管的是"谁替人做决定、做到哪一步了"，
    // 不管模型是什么、能不能跑——那半归上面那个「模型中心」，
    // 这一页对模型只做引用＋跳转，一个字段都不复制。
    // 取证与边界写在《文档/开发/智能体管理/00-接入前现状审计.md》§7。
    //
    // 入口权限刻意用 project:read 而不是 system:config：运行是属于项目的，
    // 制作角色要能发起、要看自己那批待办；配置那一档（本地／云端两张卡、
    // 工具白名单）在页内按 store.can('system:config') 决定显不显示。
    id: 'agents', short: '智能体', label: '智能体中心', icon: 'ic-agents',
    subs: ['工作台', '智能体配置'], utility: true,
    perms: ['project:read'],
    group: 'platform', group_label: G.platform,
    desc: '智能体配置、运行记录与待审批动作的统一入口。'
      + '它只负责规划与调用白名单工具；排队、成本、产物仍归生成中心，签字仍归审核中心。',
    ents: 'AgentRun · AgentStep · AgentEvent（配置与模型一律引用模型中心，不另存一份）',
  },
  {
    id: 'monitor', label: '平台监控', aliases: ['运行监控'], short: '监控', icon: 'ic-sub-pulse', subs: [], utility: true,
    group: 'platform', group_label: G.platform,
    desc: '查看主机负载、执行进程、队列告警和作业费用。',
    ents: 'Worker · Job',
  },
  {
    // 不是业务模块，是系统级配置；侧栏里单独放在最下面。
    // v0.99 模型那一页搬去「模型中心」；v0.111 剩下的「用户与角色」再拆成两页——
    // 加人是偶尔一次，调角色权限是一次长时间对照，挤在一页时滚到矩阵就看不见用户表。
    // subs 的顺序必须与 views/system-config.js 的 SUBS 一字不差（router 按下标钳位）。
    // perms 仍带 system:config：万一有人粘进旧地址，也要能落到"这一页已经搬走"的说明上
    id: 'system-config', short: '设置', label: '系统设置', icon: 'ic-system',
    subs: ['用户管理', '角色管理', '参数管理', '备份恢复', '操作日志'], utility: true,
    perms: ['system:config', 'user:read'],
    group: 'platform', group_label: G.platform,
    desc: '管理账号、角色权限、运行路径、密钥和备份。可查看操作记录，模型与引擎配置在「模型中心」。',
    ents: '系统',
  },
];

/**
 * 二级菜单独立线性图标映射（#ic-sub-* 定义在 index.html）。
 * 优先按 `moduleId:subLabel` 精确匹配，其次按 `subLabel` 匹配，缺省回退 `ic-sub-grid`。
 */
export const SUB_ICONS = {
  '资产总览': 'ic-sub-grid',
  '资产创作': 'ic-sub-spark',
  '文本提取': 'ic-sub-scan',
  '小说原文': 'ic-sub-book',
  '剧本改编': 'ic-sub-script',
  '分镜脚本': 'ic-sub-storyboard',
  '队列成本': 'ic-sub-queue',
  '产线运行': 'ic-sub-pulse',
  '进程验证': 'ic-sub-pulse',
  '产线模板': 'ic-sub-template',
  '整季排产': 'ic-sub-calendar',
  '成片合成': 'ic-sub-film',
  '配音管理': 'ic-sub-mic',
  '音乐管理': 'ic-sub-music',
  '口型对齐': 'ic-sub-lips',
  '音效管理': 'ic-sub-sfx',
  '文档审核': 'ic-sub-doc-check',
  '产物审核': 'ic-sub-img-check',
  '动作审批': 'ic-sub-shield-check',
  '画风词缀': 'ic-sub-style',
  '世界设定': 'ic-sub-globe',
  '角色关系': 'ic-sub-network',
  '剧情时序': 'ic-sub-timeline',
  '训练中心': 'ic-sub-train',
  '存储管理': 'ic-sub-storage',
  '矛盾审阅': 'ic-sub-pin',
  '模型仓库': 'ic-sub-box',
  '引擎管理': 'ic-sub-cpu',
  '调用策略': 'ic-sub-route',
  '总览': 'ic-sub-grid',
  'agents:工作台': 'ic-sub-grid',
  '智能体配置': 'ic-sub-sliders',
  '任务路由': 'ic-sub-route',
  '运行与审批': 'ic-sub-shield-check',
  '用户管理': 'ic-sub-users',
  '角色管理': 'ic-sub-key',
  '参数管理': 'ic-sub-sliders',
};

export function subIcon(moduleId, subLabel) {
  return SUB_ICONS[`${moduleId}:${subLabel}`] || SUB_ICONS[subLabel] || 'ic-sub-grid';
}
