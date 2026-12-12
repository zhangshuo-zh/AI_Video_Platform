# AI 视频生产平台

2–5 人局域网自部署的 AI 动漫／视频生产平台。后端 FastAPI + SQLite（WAL），
前端是原生 ES Module 静态页面（无构建链、不依赖 node），
生成作业由独立的 `worker.py` 进程执行（可多开，按资源类并发）。

- 文档类型：仓库门面与运行入口（怎么跑起来、怎么验、文档在哪）
- 版本：v1.2（2026-11-06），对应设计稿 v0.124

## 目录

1. [这是什么](#这是什么)
2. [当前状态](#当前状态)
3. [仓库地图](#仓库地图)
4. [快速开始](#快速开始)
5. [测试与门禁](#测试与门禁)
6. [配置](#配置)
7. [数据与 Git](#数据与-git)
8. [按角色读文档](#按角色读文档)
9. [文档入口](#文档入口)
10. [不做的事](#不做的事)
11. [许可](#许可)

## 这是什么

一句话：把「小说 → 剧本 → 分镜 → 关键帧 → 视频 → 配音 → 成片 → 审核签字」
这条 AI 动漫生产线，做成一台机器上能自己跑的 Web 系统。

三条不肯让步的规矩，改代码前先读：

- **只有一个队列。** 所有生成作业进 `job` 表，由 `worker.py` 领取，没有第二条通道。
- **只有一个选路出处。** `services.resolve_provider()` 按默认轨走，不补位、不兜底，
  本地失败不会自动转云端。
- **规格住代码。** 参数范围、计价、出处住在 `app/backend/adapters.py` 的清单里，
  界面只登记实例、只读规格；密钥只存环境变量名，值永远不出后端。

v0.123 起再补一条同级别的：**只有一个签字入口。** 人工签字只住审核中心那一处；
智能体要落的写操作先变成待审批动作摆到那里，签过的才由 worker 的下一拍执行——
编排层不自建第二套状态、也不复制一份模型配置。

## 当前状态

W00—W18、评审阶段 0＋1、自动化漫剧产线阶段 A—E、综合优化轮与资产中心两轮增强
全部走完；模型中心（v0.99 起独立成一级菜单）、项目与镜头工作台、统一预检、
产线编排、成片合成、审核签字、音频台账、备份恢复、故障演练都已接线。
其后四轮也已落地：成片导出前的一道 RIFE 补帧（v0.120）、本机常驻服务型引擎接入
（v0.121，Draw Things 真出图）、worker 心跳读数改口（v0.122）、
智能体中心（v0.123，三张运行记录表＋白名单工具＋签字第三档）。

**可复算的数字一律以 [文档/发布基线.md](文档/发布基线.md) 为准**（表数、迁移号、
路由数、测试数都由 `tools/make_release_baseline.py` 现算，`--check` 是提交门禁）。
本文件不重述它们——上一版 README 抄了「709 项／144 条端点」，
数字过期了却看着像当前口径，这比没写更糟。

这台 16GB 无风扇 M4 Air 上的真实模型现状（细节见《发布基线》§2 与《发布基线》§3）：

| 能力 | 本机能不能真跑 | 说明 |
|---|---|---|
| 视频 · 本地 | 能 | FastMetal 1.3B-QAD，640×352×81 必须带 `--fast-spatial`；一集 60 镜实测单镜 avg 41.7s |
| 图像 · 本地 | 能 | 两条形状：mflux 子进程（FLUX.1-schnell Q4，1024×1024 单张约 203s，每张≈视频的 6 倍成本）与 Draw Things 服务型（v0.121 真出图跑通 512×512；2026-11-07 起「模型中心 · 引擎管理 · 引擎实例」那张卡能在界面上加端点／探测／停启用／撤实例，详见《模型中心使用说明书》§3.4.1） |
| 配音 · 本地 | 能 | mlx-audio ＋ VoxCPM2-8bit，平台队列真跑通过 |
| 音乐 · 本地 | 不能 | ACE-Step 权重已装，但 mlx-audio 的注册表里没有 `acestep` 档；提交在扣资源前就 422 并写明缺哪一档 |
| 文本 · 本地 | 能 | 清单 `2026-11-06.2` 起有 `ollama`（`qwen3:8b`）：带 tools 的调用与 `think=false` 的结构化输出都本机实测过，端点已登记且环境检查 ok（《发布基线》§2 的槽位矩阵）；它没进 `_service_engine_gate` 那一族，因为模型名是每次请求带上的，不存在"引擎自己另选了一档"这件事 |
| 文本 · 云端 | 能 | 默认轨 `deepseek`；真实调用跑过但还没落成验证记录。**创作中心的文档 AI 仍硬性只接受云端**（`services.text_ai_route()`），智能体的文本腿走默认轨、不受这条限制 |
| 口型／音效 | 未接线 | Rhubarb 与音效运行时都没装 |

还开着的开口：M5 Ultra 目标机基准、带 libass 的硬字幕烧录验证、目标机盘余复核、
设定中心（只有入口与空态文案）。

## 仓库地图

```
app/
  run.sh                 启 API / worker / 停止；首次运行自动建 .venv
  backend/               FastAPI 应用、仓储、迁移、独立 worker
    migrations/          SQLite 迁移，启动时自动补到最新
    tests/               pytest 全量测试（不跑模型、无需密钥）
    data/                运行数据（已被 .gitignore 排除，见下）
  frontend/              index.html + js/ + css/ + img/
文档/                   主干说明书与规范：需求概要、系统设计、数据字典、
                       系统使用、模型中心使用、生产工作台使用、黄金样例、
                       发布基线、写作与引用规范（截图在 assets/，HTML 在 导出/，
                       逐轮工作包在 开发/）
设计稿.md               产品边界、关键决策与分期（修订速览＋附录详录）
盘点/                   W09—W18 的规格差异回填与验收留档（历史）
tools/                  验收与生成脚本，包括各业务页面的浏览器回归、
                       实拍两套、专项取证四类（插帧、音频腿、整集真跑、模型体积）、
                       基线生成、文档结构门禁、JS 加载检查、基准与演练
```

## 快速开始

要求：Python 3.12、Git（文档正文的版本历史依赖它）。macOS 与 Linux 均可；
模型运行时（FastMetal／mlx-video／mflux）不是跑平台的前提。

```bash
cd app
./run.sh            # 首次运行会创建 .venv 并装依赖
```

浏览器打开 <http://127.0.0.1:8000>。生成队列要另开一个终端：

```bash
cd app
./run.sh worker     # 独立进程；Ctrl+C 停
```

日常开发嫌开两个窗口麻烦，可以一次起两个：

```bash
cd app
./run.sh dev        # API + worker 一起起；dev 之后的参数只给 worker
```

`dev` 只是把两个进程在同一个终端里拉起来（worker 仍是独立进程，PID 分开记，
`./run.sh stop` 照样一起停）。它**不接受 `--reload`**：uvicorn 重载会起壳进程再
fork 工作进程，worker 挂在下面会变成没人认领的孤儿；要自动重载请分开跑。

默认全局并发 1、每类 1（仍是「一次只跑一条」）。要并行可再开一个终端，并显式声明上限：

```bash
./run.sh worker --max-global 2 --max-video 1 --max-compose 1
```

上限是**每个进程**的；多个 worker 通过 SQLite 原子领取，同一条作业只会被一个进程拿走。
「模型中心 · 运行监控」与「产线中心 · 整季」的 worker 面板默认只列在线进程，
离线历史点开才展开——一行＝一个进程，这是租约归属的要求，不是显示冗余。

**也可以在网页上改**（模型中心 · 运行监控 · 并发设置）：那一页会拿这台机器
**自己历史作业的实测内存峰值**算出"这套上限要多少、本机还剩多少"，结论为
「会溢出」时不许直接保存，要先勾一句「我知道有内存溢出风险」；判定为溢出还会
进顶栏告警（`concurrency_over_memory`），因为设置页平时没人打开，而 OOM 是
下一次领活就发生的事。命令行显式给的 `--max-global` **优先于**网页设置——
`./run.sh worker --max-global 2` 是当下对着这台机器下的指令，不该被一周前
在网页上设的旧值悄悄盖掉。

停止两者：`./run.sh stop`。

**也可以从网页启停 worker**（模型中心 · 运行监控 · worker 进程）：省掉开终端敲命令。
但要说清楚：**那是手动启停，不是守护进程**——API 重启不会带走它（它自成一个会话），
worker 自己崩了也**不会**自动拉起，发现队列不动就回那一页再点一次。启停与命令行
共用同一个 `data/run/worker.pid`，所以 `./run.sh stop` 照样管得到网页起的进程。

首次启动时库里没有用户，会建超级用户 `superadmin`：

- 设了 `FASTVIDEO_ADMIN_PASSWORD`：初始口令就是它；
- 没设：随机生成 16 位，**只在启动那一次打印到 stderr**。

两种情况第一次登录都会强制改密。口令值不要写进仓库、文档或提交记录。

对局域网开放：`FASTVIDEO_HOST=0.0.0.0 ./run.sh`（默认只监听 `127.0.0.1`）。

## 测试与门禁

```bash
cd app/backend
source .venv/bin/activate
python -m pip install -c constraints.txt -r requirements.txt -r requirements-dev.txt
python -m pip check
python -m ruff check .
python -m mypy
python -m pytest -q
cd ../..
python -m ruff check --config app/backend/pyproject.toml tools/*.py
```

如果虚拟环境由 uv 创建且没有 pip，请将上述安装和依赖检查两行换成 `uv pip install -c constraints.txt -r requirements.txt -r requirements-dev.txt` 和 `uv pip check`。升级时同步修改版本范围和精确快照。测试按当前平台与启用的 extras 递归核对传递依赖。

测试用 ASGI 进程内调用，不起端口；数据库、文件、稿件工作区、作业目录全部落在临时目录
（`tests/conftest.py` 在 import 前设置环境变量），不会污染 `data/`。
假适配器只在测试里开启（`FASTVIDEO_ALLOW_MOCK=1`）。

以下工具从仓库根目录运行。CI 的执行清单见 `.github/workflows/tests.yml`，临时目录清理仅供本机维护。

| 改了什么 | 跑什么 |
|---|---|
| 后端代码 | 在 `app/backend` 运行 `python -m pytest -q`，回到仓库根目录再运行 `python3 tools/make_release_baseline.py --check` |
| 前端 JS | `python3 tools/js_load_check.py`（模块能不能加载；模块数由脚本现数，本文件不写死，一个失败都不许留） |
| 界面行为 | CI 逐个执行 `tools/*_browser_check.py`，覆盖智能体、模型中心、产线、编辑状态、引擎设置与选择、运行监控、资产详情、写作与资产搜索。另跑 `python tools/generate_scene_check.py` 验证场景预填与云端计费确认。单独复跑示例为 `python tools/writing_assets_browser_check.py` |
| 金额显示 | `python tools/money_format_check.py` 在浏览器直接调用页面使用的格式化函数，检查空值、小额、千分位与整季多币种显示 |
| 文档 | `python3 tools/doc_structure_check.py`（目录、锚点、跨册引用、修订记录格式、历史不丢、留档头部、图） |
| 清临时目录 | `python3 tools/_harness.py --prune`（收 `.pytest-tmp` 下历史残留的 `fv-*`／`fvtest-*`／`test_*` 等，`--dry-run` 先看、`--keep 前缀` 点名保留） |

**工具维护**。公共底座为 `tools/_harness.py`。长期维护的脚本放在 `tools/` 顶层，提交时同步检查 CI 入口。一次性取证、截图和源码替换脚本放入本机忽略目录 `tools/local/`。旧脚本已移出工具清单，可从 Git 历史查阅。需要模型权重、外部服务、真实作业或会修改业务数据的工具仅按需人工执行。

浏览器验收各建一个 50–110MB 的 Chromium profile，跑完由 `tools/_harness.py`
的退出清理自动删掉（`FASTVIDEO_KEEP_TMP=1` 可留着排查）。**历史遗留的那一堆**用
`--prune` 收一次——2026-11-07 实测收掉 1.6G／242 项。

真模型跑没跑过，界面上「生产可用」那一列与《发布基线》§2 的矩阵说话；
mock 只证明代码路径，不作为真实模型生产验证证据。

## 配置

全部走环境变量；代码里没有写死的路径、端口或密钥。

| 变量 | 默认 | 说明 |
|---|---|---|
| `FASTVIDEO_DB` | `app/backend/data/platform.db` | SQLite 库 |
| `FASTVIDEO_FILES` | `app/backend/data/files` | 上传的定妆图等 |
| `FASTVIDEO_WORKSPACE` | `app/backend/data/workspace` | 文档正文的 Git 工作区，可指向已有稿目录 |
| `FASTVIDEO_JOBS` | `app/backend/data/jobs` | 作业日志与产物 |
| `FASTVIDEO_HOST` / `FASTVIDEO_PORT` | `127.0.0.1` / `8000` | 监听地址 |
| `FASTVIDEO_ADMIN_PASSWORD` | 空（随机生成） | 首次建超级用户时的初始口令 |
| `FASTVIDEO_LOCK_MINUTES` | `15` | 文档编辑锁时长 |
| `FASTVIDEO_DOC_MAX_BYTES` | `1048576` | 单份正文上限 |
| `FASTVIDEO_SESSION_HOURS` | `12` | 登录会话有效期 |
| `FASTVIDEO_COMPOSE_INTERPOLATE` | 开 | 成片导出前的 RIFE 补帧；设 `0` 退回复制帧。开着而本地运行时不齐会**直接失败并点名**，不静默降级（口径见《系统设计说明书》§8.13） |
| `FASTVIDEO_CORS` | 空 | 前端换 nginx 托管时填来源，逗号分隔 |

模型 provider 的密钥**只从进程环境读**，库里只存"用哪个环境变量名"
（如 `DEEPSEEK_API_KEY`、`DASHSCOPE_API_KEY`），不存值，也不回显到接口、日志或错误消息。
示例一律用占位符：

```bash
export DEEPSEEK_API_KEY=YOUR_API_KEY
export ALIYUN_WAN_BASE_URL=https://your_workspace_id.cn-beijing.maas.aliyuncs.com
```

provider 与默认轨在「模型中心 · 引擎管理」的能力轨表里选，逐屏步骤见
《模型中心使用说明书》§3。新部署要自己选一次 provider，并在进程环境里提供对应密钥；
Wan 真实付费调用还需要带 Workspace 的 `ALIYUN_WAN_BASE_URL`。

## 数据与 Git

`app/backend/data/` 整个目录被忽略，不会进仓库：
里面有 `platform.db`（含用户口令哈希与会话）、稿件工作区、作业产物与日志。

- 小说／剧本正文的事实来源是工作区里的 Markdown 文件 + Git 提交；库里只有元数据。
- 每保存一次、或应用一次 AI 改写，就生成一次提交，提交身份是操作的人。
- 备份用脚本，不要只手拷数据库：

```bash
cd app/backend
.venv/bin/python backup.py create
.venv/bin/python backup.py verify <备份目录>
.venv/bin/python backup.py restore <备份目录> --yes
```

`create` 用 SQLite 自己的 `backup()`（WAL 下直接拷文件会漏已提交数据），
把库、上传文件、文档工作区、作业产物打成一个目录；
manifest 记 sha256、`integrity_check`、`foreign_key_check` 与逐表行数。
恢复必须先验证，且会自动留一份 `restore-safety-<stamp>`。备份是整目录快照，不是增量。

提交信息沿用「工作包 + 版本」的风格（例如 `v0.71：W11 文档 AI 操作——…`）。
推送前先确认 `pytest` 全绿；需要代理的网络给 git 命令临时加环境变量即可，
不要把代理或凭据写进仓库配置。

## 按角色读文档

| 你是谁 | 先读 | 再读 |
|---|---|---|
| 制作／审核（用界面的人） | 《生产工作台使用说明书》 | 《系统使用说明书》《模型中心使用说明书》 |
| 管理员（配模型与账号） | 《模型中心使用说明书》 | 《系统使用说明书》§11 |
| 后端／架构 | 《系统设计说明书》 | 《数据字典》《需求概要说明书》 |
| 产品／设计 | 《需求概要说明书》 | 《设计稿》正文（《设计稿》§0—《设计稿》§8） |
| 测试／验收 | 《黄金样例与故障演练》 | 《发布基线》§3 阻塞项 |
| 改文档的人 | 《写作与引用规范》 | `tools/doc_structure_check.py` |

## 文档入口

- [文档/写作与引用规范.md](文档/写作与引用规范.md)：文档怎么写、怎么互相指、事实住在哪一册；《写作与引用规范》§13 是文档生命周期与废弃退场判据
- [文档/系统使用说明书.md](文档/系统使用说明书.md)：面向制作、审核与管理员的逐步操作手册
- [文档/生产工作台使用说明书.md](文档/生产工作台使用说明书.md)：项目工作台与镜头工作台逐屏
- [文档/模型中心使用说明书.md](文档/模型中心使用说明书.md)：模型登记、默认轨、验证、策略、监控
- [文档/需求概要说明书.md](文档/需求概要说明书.md)：产品定位、角色权限、逐页功能需求与截图
- [文档/系统设计说明书.md](文档/系统设计说明书.md)：架构、分层、状态机、端点目录、运维与测试
- [文档/数据字典.md](文档/数据字典.md)：逐表字段、外键、索引、枚举与删除级联
- [文档/黄金样例与故障演练.md](文档/黄金样例与故障演练.md)：黄金样例八步、各类演练与逐轮真浏览器观测记录
- [文档/发布基线.md](文档/发布基线.md)：可复算数字的唯一出处，`--check` 是提交门禁
- [文档/开发/](文档/开发/)：逐轮工作包（改造方案、交付报告、业务验收记录、一轮性优化报告），全部标「历史留档」，当前口径一律回主干册
- [文档/导出/](文档/导出/)：主干说明书的单文件 HTML，截图已 base64 内嵌，适合直接发送；
  重新生成用 `python3 tools/build_doc_html.py`
- [设计稿.md](设计稿.md)：产品边界、模块职责、关键决策与分期；逐轮原文在附录 A
- [盘点/SPEC_DIFF.md](盘点/SPEC_DIFF.md)：规格与实际实现的逐包差异回填
- [盘点/W17_LICENSE_BENCHMARKS.md](盘点/W17_LICENSE_BENCHMARKS.md)：许可、价格与真机基准
- [盘点/W18_RELEASE.md](盘点/W18_RELEASE.md)：发布清单、备份恢复与故障恢复
- 外部规格包原文（`AI视频生产平台_Qwen开发规格包/`）已随评审收口移出仓库；
  它是历史输入，当前口径以 `文档/` 与 `盘点/SPEC_DIFF.md` 为准。
  要看原文从 git 历史取：`git show beebee6:"AI视频生产平台_Qwen开发规格包/README_交付说明.md"`

## 不做的事

当前明确不做：节点画布、自建常驻推理服务（v0.121 起平台**连**本机已有的服务型引擎，
如 Draw Things／Ollama，但不自带推理服务）、失败自动转云端、把密钥或口令写进提交。
产线这一版另有三条：不做并发与整季批量以外的编排扩展、
不允许模板里出现云端节点（云端要逐镜头确认计费，建 run 时直接 422）、
成片不回头重取「最新成功」以外的素材版本。

完整清单见《设计稿》§6（明确不做）与《需求概要说明书》§6。

## 许可

代码与文档采用 [Apache License 2.0](LICENSE)，Copyright © 2026 zhangshuo-zh。

这一许可**只覆盖本仓库的代码与文档，不覆盖任何模型权重、字体、音色或第三方素材**。
本项目调用的模型各有各的条款——例如 Wan 2.2 是 Apache-2.0，
而不少开源音乐／语音模型带非商用限制，还有的是"代码宽松、权重另签"这种分叉许可
（仓库 license ≠ 权重 license）。
真要拿去生产之前，按 [盘点/W17_LICENSE_BENCHMARKS.md](盘点/W17_LICENSE_BENCHMARKS.md)
里逐条取证的许可与商用边界对一遍，别把本文件的 Apache-2.0 当成对模型的授权。
