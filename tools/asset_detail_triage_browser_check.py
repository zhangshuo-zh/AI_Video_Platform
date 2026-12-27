#!/usr/bin/env python3
"""资产详情页 ＋ 文本提取分诊页 ＋ 三个工作区的公共件：真浏览器验收。

为什么要补：2026-11-09 的覆盖面盘点里，`asset-detail.js`、
`asset-triage.js`（296 行）、`asset-workspaces.js`（102 行）从来没被任何浏览器
门禁打开过。`assets.js` 与 `writing.js` 上一轮刚补（见
`tools/writing_assets_browser_check.py`），这三个是同一批剩下的。后端有
`test_assets.py`／`test_asset_studio.py`／`test_extraction.py` 守着逻辑，所以这
补的又是**渲染盲区**：接口对不对有人管，"接口回来的东西有没有被画对"没人管。

优先挑**口算得出答案**的——这类断言改坏了立刻红，不依赖"看起来对"：

  * 详情表单和页签计数显示当前资产的简介、提示词、参考图和形态数量。已填与空白资产
    各验一条，道具的快速新建形态只列本类型适用的选项，并检查提交进行中与保存回显。
  * `suggest()` 与 `mergePlan()`（asset-triage.js:52、65）是同一条链上的两个
    纯函数：前者决定"标不标出来像已有的"，后者决定"合并会补哪几格、哪几格
    不动"。**它们与服务端的 `extraction_merge` 是两份实现**——口径一旦漂开，
    界面承诺"已有内容一个字都不覆盖"、服务端却覆盖了，人是在点完之后才发现。
    这里直接读确认框里那三行字（会补／别名追加／不动），两个方向都验。
  * `WORKSPACES` 的顺序与 `modules.js` 的 `assets.subs` 必须一字不差
    （asset-workspaces.js:13 的注释写了原因：反着写的结果是"高亮资产库、
    页面摆的是候选"）。这是**两个文件之间的约定**，跟 `charCount` 与
    `_tend()` 那一对同类：两边各自的测试都绿，也证明不了它们对得上。
  * 删除保护在界面上有没有落地：被镜头引用的资产，删除弹窗必须把引用数摆出来
    并禁用确认钮；不被引用的必须**真的可点**（只验前半句的话，一个"永远禁用"
    的实现也能绿——那是假绿）。

所有写入都在临时库。保存道具和场景形态，验证取消和确认删除形态，检查场景形态
AI 补全的队列快照与生图请求，并用假适配器登记一张表情作业的产物。文本提取和资产本体
删除弹窗只读验证。

反向验证记录见脚本底部的 `MUTATIONS`。

用法：python3 tools/asset_detail_triage_browser_check.py
（缺后端依赖时会自动用 `app/backend/.venv` 的解释器重执行自己）
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _harness as H


def _ensure_backend_deps() -> None:
    """本脚本要在进程内直插仓储造种子，一路 import 到 pydantic。

    服务用 `H.backend_python()` 起，那只管子进程；本机依赖只在
    `app/backend/.venv` 里，而 CI 装进系统解释器。缺依赖时用 venv 那只
    重执行自己一次，`python3 tools/...` 在哪都能直接跑。
    """
    try:
        import pydantic  # noqa: F401
        return
    except ModuleNotFoundError:
        pass
    target = Path(H.backend_python())
    # 比字符串而不是 resolve()：venv 的 bin/python 是软链，resolve() 后两个
    # 解释器会变成同一个真实文件，"已经在 venv 里"就永远判不出来。
    if Path(sys.executable) == target:
        raise SystemExit("这个解释器连 pydantic 都没有，后端 venv 里那份也一样："
                         "先按 requirements.txt 装依赖再跑")
    entry = sys.argv[0] if str(sys.argv[0]).endswith(".py") else __file__
    os.execv(str(target), [str(target), str(Path(entry).resolve()), *sys.argv[1:]])


_ensure_backend_deps()

BACKEND = H.BACKEND
TMP = H.temp_dir("fv-ad-")
PORT = H.free_port()
BASE = f"http://127.0.0.1:{PORT}"

# 报告整页未捕获异常：前端没有测试框架，这是唯一的自动化信号。
COLLECT_ERRORS = """
window.__fvErrors = [];
window.addEventListener('error', e => window.__fvErrors.push(String(e.message)));
window.addEventListener('unhandledrejection',
  e => window.__fvErrors.push('unhandled: ' + String(e.reason)));
"""

DOC_BODY = "第一集，雨落在旧码头，阿雨撑伞而立"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                    "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")


def prepare_env() -> None:
    for key, sub in [("FASTVIDEO_DB", "platform.db"), ("FASTVIDEO_FILES", "files"),
                     ("FASTVIDEO_JOBS", "jobs"), ("FASTVIDEO_WORKSPACE", "workspace")]:
        os.environ[key] = str(TMP / sub)
    os.environ["FASTVIDEO_ALLOW_MOCK"] = "1"
    TMP.mkdir(parents=True, exist_ok=True)
    H.prepare_backend_db(TMP / "platform.db", copy_live=False)


def _admin_id() -> int:
    from db import get_conn

    with get_conn() as conn:
        row = conn.execute(
            """SELECT u.id FROM app_user u
               JOIN user_role ur ON ur.user_id = u.id
               JOIN role r ON r.id = ur.role_id
               WHERE r.code = 'admin' AND u.is_active = 1
               ORDER BY u.is_superuser DESC, u.id LIMIT 1"""
        ).fetchone()
    if row is None:
        raise SystemExit("副本库里没有可用的 admin 账号，验不了这两个页面")
    return int(row["id"])


def mint_admin_session(token_hash: str, admin_id: int) -> None:
    from datetime import datetime, timedelta

    from db import get_conn
    from repositories.users import sessions

    sessions.create(token_hash, admin_id,
                    (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S"))
    # 仅初始化临时验收库的会话；空库新建的 admin 尚未改密，业务接口会被 403 拦住。
    with get_conn() as conn:
        conn.execute("UPDATE app_user SET must_change_password = 0 WHERE id = ?", (admin_id,))


def seed_db() -> dict:
    """造一份"用了半季"的库：五条资产（覆盖 missingOf 的每个分支）、一镜引用、
    一次抽取与七条候选（覆盖 suggest／mergePlan 的每个分支）。

    直插仓储而不走 HTTP：服务还没起；而且这些是"库里的历史"，不是要验的写路径。
    """
    if str(BACKEND) not in sys.path:
        sys.path.insert(0, str(BACKEND))

    from db import get_conn
    from repositories.content import assets as asset_repo
    from repositories.content import episodes as ep_repo
    from repositories.content import profiles as prof_repo
    from repositories.content import shots as shot_repo
    from repositories.content import variants as var_repo
    from repositories.extraction import runs as run_repo
    from repositories.jobs import jobs as job_repo
    from repositories.projects import projects as project_repo
    from services import documents as doc_service

    admin = _admin_id()
    project = project_repo.create("雨巷", "一条旧码头与它的雨", [], admin)
    project_id = int(project["id"])
    # 详情页与分诊页都读 `store.current`，而项目列表按 last_opened_at 倒序排——
    # 副本库里带着现役项目，不把种子项目顶到最前，页面打开时选中的就是别人。
    project_repo.mark_opened(project_id)

    made = doc_service.create_document(project_id, None, "novel", "第一集",
                                       DOC_BODY, actor="seed")
    doc_row = made["row"]

    # 五条资产覆盖已填、空白、道具和全局资产。
    rich = asset_repo.create(project_id, "character", "阿雨", "撑伞的人",
                             "短发，米色风衣", aliases=["小雨"], tags=["主角"])
    rich_id = int(rich["id"])
    prof_repo.upsert(rich_id, biography="生在码头", personality="寡言",
                     growth_arc="从渔家女到船娘", text_prompt="写她")
    var_repo.create(asset_id=rich_id, variant_type="outfit", name="雨夜外套", prompt="深色")

    empty = asset_repo.create(project_id, "character", "空人物", "", "")
    mid = asset_repo.create(project_id, "character", "老周", "船老大", "驼背，灰白胡")
    prop = asset_repo.create(project_id, "prop", "油纸伞", "一把旧伞", "竹骨，褪色")
    scene = asset_repo.create(project_id, "scene", "雨夜旧码头", "石阶通向旧木栈桥",
                              "赛璐璐线稿；石阶与木栈桥；清晨薄雾")
    # 全局资产：不该出现「升为全局」勾选框，且明说不能收回
    glob = asset_repo.create(None, "character", "全局人", "谁的都看得见", "固定的样子")

    # 一镜引用「阿雨」：删除保护与「被哪些镜头引用」都要有真对象
    ep = ep_repo.create(project_id, "第一集")
    shot_repo.create(int(ep["id"]), "阿雨站在雨里", "prompt", 3.0, [rich_id], [])

    # ── 一次抽取 ＋ 七条候选，每条对准 suggest／mergePlan 的一个分支 ──────
    job = job_repo.create({
        "project_id": project_id, "capability": "text", "kind": "text",
        "execution_mode": "local", "provider_code": "seed", "model_code": "seed-model",
        "pricing_snapshot": None, "created_by": admin,
    })
    # 作业早就跑完了：create() 只会写 queued，这里把它推到终态。
    # 直改 SQL 而不是走状态机，因为这是"库里的历史"，不是要验的转移路径。
    with get_conn() as conn:
        conn.execute("UPDATE job SET status = 'succeeded', "
                     "finished_at = datetime('now','localtime') WHERE id = ?",
                     (int(job["id"]),))
    run = run_repo.create_run(
        project_id=project_id, doc_id=int(doc_row["id"]), job_id=int(job["id"]),
        doc_title=doc_row["title"], base_version=made["version"], content_hash=made["version"],
        model_code="seed-model", prompt_version="p1", created_by=admin)
    run_id = int(run["id"])

    def evidence(quote: str) -> dict:
        # 与抽取服务一样按正文中的字符位置定位，页面另有固定的 13—15 字断言。
        start = made["content"].index(quote)
        return {"quote": quote, "start": start, "end": start + len(quote)}

    items = [
        # ① 同名命中「空人物」，且目标两格都空 → mergePlan 说"会补：简介、
        #    一致性提示词"；候选别名「旧名」不在目标上 → "别名追加：旧名"
        {"kind": "character",
         "payload": {"name": "空人物", "summary": "补来的简介",
                     "consistency_prompt": "补来的提示词", "aliases": ["旧名"]},
         "confidence": 0.9,
         "evidence": evidence("雨落在旧码头")},
        # ② 别名命中：候选名「小雨」是「阿雨」的别名，不是它的正名。
        #    名字本身已经在目标的别名里 → mergePlan 不该重复追加。
        {"kind": "character",
         "payload": {"name": "小雨", "summary": "另一个说法",
                     "consistency_prompt": "另一个说法", "aliases": []},
         "confidence": 0.7,
         "evidence": evidence("阿雨撑伞而立")},
        # ③ 同名命中「阿雨」，目标两格都有内容 → "不动：简介、一致性提示词"
        {"kind": "character",
         "payload": {"name": "阿雨", "summary": "撑伞的人",
                     "consistency_prompt": "短发，米色风衣", "aliases": []},
         "confidence": 0.92,
         "evidence": evidence("阿雨撑伞而立")},
        # ④ 没有任何原文证据 → 页面要明说"服务端不会让它进资产"
        {"kind": "scene",
         "payload": {"name": "码头", "summary": "旧码头", "consistency_prompt": "石阶"},
         "confidence": 0.65, "evidence": {}},
        # ⑤ 普通道具候选
        {"kind": "prop",
         "payload": {"name": "油纸伞", "summary": "一把旧伞", "consistency_prompt": "竹骨"},
         "confidence": 0.8,
         "evidence": evidence("撑伞")},
        # ⑥ 镜头候选：只给导出入口，不给「接受成新资产」
        {"kind": "shot",
         "payload": {"name": "镜1", "summary": "阿雨站在雨里"},
         "confidence": 0.6,
         "evidence": evidence("阿雨撑伞而立")},
        # ⑦ 已经处理过的那条：终态不该再给任何按钮
        {"kind": "character",
         "payload": {"name": "已处理的人", "summary": "x", "consistency_prompt": "y"},
         "confidence": 0.5, "evidence": evidence("雨")},
    ]
    run_repo.insert_items(run_id, items)
    run_repo.set_status(run_id, "done", "种子", materialized=True)
    rejected = [r for r in run_repo.items(run_id) if r["kind"] == "character"][-1]
    run_repo.decide(int(rejected["id"]), "rejected", admin)

    # 每条候选的 id 按插入顺序拿回来：断言要认准"哪一行"，不能只认"页面上有这串字"。
    rows = run_repo.items(run_id)
    by_name = {}
    for r in rows:
        try:
            name = json.loads(r["payload"]).get("name") or ""
        except ValueError:
            name = ""
        by_name.setdefault(name, []).append(int(r["id"]))

    return {
        "project_id": project_id,
        "run_id": run_id,
        "rich": rich_id,
        "empty": int(empty["id"]),
        "mid": int(mid["id"]),
        "prop": int(prop["id"]),
        "scene": int(scene["id"]),
        "global": int(glob["id"]),
        "item_empty": by_name["空人物"][0],      # ① 同名命中、目标两格都空
        "item_alias": by_name["小雨"][0],        # ② 别名命中
        "item_rich": by_name["阿雨"][0],         # ③ 同名命中、目标两格都有
        "item_scene": by_name["码头"][0],        # ④ 无原文证据
        "item_prop": by_name["油纸伞"][0],       # ⑤ 有原文证据
        "item_shot": by_name["镜1"][0],          # ⑥ 镜头
        "item_rejected": int(rejected["id"]),    # ⑦ 已驳回
    }


def go(cdp, url: str) -> None:
    """换页必须整页重载：应用没有 hashchange 监听（app.js 只在启动时读一次
    location.hash），只改 hash 的 Page.navigate 根本不会换视图。"""
    cdp.cmd("Page.navigate", url=url)
    time.sleep(0.5)
    cdp.cmd("Page.reload", ignoreCache=True)
    time.sleep(1.6)


def wait_css(cdp, sel: str, timeout: float = 8.0) -> bool:
    """等某个选择器出现。详情与候选都是异步取的，直接断言会测到"还没渲染"。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        if cdp.eval(f"!!document.querySelector({json.dumps(sel)})"):
            return True
        time.sleep(0.2)
    return False


def card_text(cdp, title: str):
    """按 h2 取一整张卡片的 innerText。比 nth-child 稳：卡片是条件渲染的，
    序号会跟着"档案读不到／形态读不到"那几个分支变。"""
    return cdp.eval("(() => { const c = [...document.querySelectorAll('.card')].find("
                    "el => el.querySelector('.card-head h2')?.innerText.trim() === "
                    f"{json.dumps(title)}); return c ? c.innerText : null; }})()")


def item_text(cdp, item_id: int):
    """取某一条候选整块的 innerText。断言必须认出"哪一行"：
    同名与别名命中会给出**完全相同**的 chip 文字（都是「像是已有的「阿雨」」），
    只认那串字的话，两条候选各自都能让断言绿——那正是假绿。"""
    return cdp.eval(f"document.querySelector('#as-item-{item_id}')?.innerText")


def check_variant_delete(cdp, asset_id: int, check) -> None:
    from config import FILES_DIR
    from repositories.content import assets, variants

    target = next(row for row in variants.list_by_asset(asset_id) if row["name"] == "折叠油纸伞")
    button = f'[data-del-variant="{target["id"]}"]'
    empty_can_delete = bool(cdp.eval(f"document.querySelector({json.dumps(button)})?.offsetWidth"))
    sibling = variants.create(asset_id=asset_id, variant_type="prop_form", name="展开油纸伞")
    base_path = f"{asset_id}/base.png"
    variant_path = f"{asset_id}/folded.png"
    (FILES_DIR / str(asset_id)).mkdir(parents=True, exist_ok=True)
    for path in (base_path, variant_path):
        (FILES_DIR / path).write_bytes(PNG)
    assets.add_image(asset_id, base_path)
    variants.add_image(target["id"], variant_path)

    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, '[data-ad-tab="profile"]')
    cdp.eval("""(() => {
      const fetch = window.fetch;
      window.__variantDeletes = [];
      window.fetch = (url, options) => {
        if (options?.method === 'DELETE') window.__variantDeletes.push(String(url));
        return fetch(url, options);
      };
      document.querySelector('[data-ad-tab="profile"]').click();
    })()""")
    dialog = '.modal:not([hidden])'
    cdp.eval(f"document.querySelector({json.dumps(button)})?.click()")
    assert wait_css(cdp, f"{dialog} [data-d-cancel]")
    warning = cdp.eval(f"document.querySelector('{dialog} [data-d-body]')?.textContent") or ""
    check("详情可删除空形态，有图时确认框提示形态名、图片数和保留范围",
          empty_can_delete and "折叠油纸伞" in warning and "1 张参考图" in warning and "基础参考图会保留" in warning,
          warning)

    cdp.eval(f"document.querySelector('{dialog} [data-d-cancel]')?.click()")
    check("取消删除会关闭确认框并保留形态和图片",
          not cdp.eval(f"!!document.querySelector('{dialog}')")
          and cdp.eval("window.__variantDeletes") == []
          and bool(cdp.eval(f"document.querySelector({json.dumps(button)})?.offsetWidth"))
          and variants.get(target["id"]) is not None and (FILES_DIR / variant_path).is_file())

    cdp.eval(f"document.querySelector({json.dumps(button)})?.click()")
    assert wait_css(cdp, f"{dialog} [data-d-ok]")
    cdp.eval(f"document.querySelector('{dialog} [data-d-ok]')?.click()")
    refreshed = wait_css(cdp, f'[data-ad-panel="profile"]:not([hidden]):not(:has({button}))')
    check("确认删除后停在形态页，清除所选形态和图片，保留同资产的其他形态及基础图",
          refreshed and cdp.eval("""document.querySelector('[data-ad-tab="profile"] .ad-sec-cnt')?.textContent""") == "1"
          and cdp.eval("window.__variantDeletes") == [f"/api/asset-variants/{target['id']}"]
          and "展开油纸伞" in (card_text(cdp, "命名形态") or "")
          and variants.get(target["id"]) is None and not (FILES_DIR / variant_path).exists()
          and variants.get(sibling["id"]) is not None
          and json.loads(assets.get(asset_id)["ref_images"]) == [base_path] and (FILES_DIR / base_path).is_file())


def check_prop_use_state(cdp, project_id: int, check) -> None:
    from config import FILES_DIR
    from repositories.content import assets, variants

    function = "中央玉蕊随周遭灵息明暗显色"
    form_hint = "玉蕊呈浅蓝色"
    asset = assets.create(project_id, "prop", "纳灵仪", function, "扁圆铜盘，中央有玉蕊",
                          consistency_prompt_en="black bronze plate",
                          consistency_prompt_en_source="扁圆铜盘，中央有玉蕊")
    asset_id = asset["id"]
    cover = f"{asset_id}/front.png"
    (FILES_DIR / cover).parent.mkdir(parents=True, exist_ok=True)
    (FILES_DIR / cover).write_bytes(PNG)
    assets.replace_image_slot(asset_id, cover, "正面全貌")
    variant = variants.create(asset_id=asset_id, variant_type="prop_form", name="清辉", prompt=form_hint)
    variants.add_image(variant["id"], cover)
    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, "#ad-tv-mode")
    cdp.eval("""(() => {
      if (document.querySelector('#ad-gen-studio-body')?.hidden) document.querySelector('#ad-studio-collapse').click();
      document.querySelector('#ad-tv-prompt-preview').open = true;
      Object.defineProperty(navigator, 'clipboard', {
        configurable: true, value: {writeText: async value => { window.__propCopied = value; }},
      });
    })()""")
    assert wait_css(cdp, '#ad-tv-prompt-preview .ad-tv-preview-job pre')
    prompt_version = cdp.eval("""(() => {
      const zh = document.querySelector('#ad-prompt');
      const original = zh.value;
      const read = () => document.querySelector('.ad-tv-preview-job pre').textContent;
      const before = read().includes('black bronze plate');
      zh.value = '白玉盘';
      zh.dispatchEvent(new Event('input', {bubbles: true}));
      const stale = read().includes('白玉盘') && !read().includes('black bronze plate');
      document.querySelector('#ad-keep-prompt-en').click();
      const manual = read().includes('black bronze plate');
      zh.value = original;
      document.querySelector('#ad-prompt-en-source').value = JSON.stringify(original);
      zh.dispatchEvent(new Event('input', {bubbles: true}));
      return {before, stale, manual};
    })()""")
    check("修改中文后停用旧译稿，明确沿用时才作为独立英文稿使用",
          prompt_version == {"before": True, "stale": True, "manual": True}, str(prompt_version))
    previews = cdp.eval("""(() => {
      const mode = document.querySelector('#ad-tv-mode');
      const read = () => [...document.querySelectorAll('.ad-tv-preview-job')]
        .map(node => [node.querySelector('strong').textContent, node.querySelector('pre').textContent]);
      const initial = read();
      document.querySelector('#ad-copy-gpt').click();
      const copiedDefault = window.__propCopied;
      mode.value = 'with-state';
      mode.dispatchEvent(new Event('change', {bubbles: true}));
      document.querySelector('#ad-copy-gpt').click();
      return {initial, withState: read(), copiedDefault, copiedWithState: window.__propCopied};
    })()""")
    initial, with_state = previews["initial"], previews["withState"]
    check("道具基础设定集默认三张，明确选择后第四张才使用道具功能设定",
          [label.split(" · ")[0] for label, _ in initial] == ["正面全貌", "比例对照", "材质细节"]
          and len(with_state) == 4 and with_state[-1][0].startswith("使用状态")
          and function in with_state[-1][1] and "Do not invent components" in with_state[-1][1]
          and "lid" not in with_state[-1][1].lower(),
          str([len(initial), len(with_state)]))
    check("复制道具设定图提示词时按所选范围输出基本图或使用状态",
          "使用状态" not in previews["copiedDefault"] and "生成 3 张" in previews["copiedDefault"]
          and "第 4 张【使用状态】" in previews["copiedWithState"] and "禁止补造部件" in previews["copiedWithState"])

    submitted_prompt = cdp.eval("""(async () => {
      const zh = document.querySelector('#ad-prompt');
      zh.value = '白玉盘，浅青色玉蕊';
      zh.dispatchEvent(new Event('input', {bubbles: true}));
      const expected = document.querySelector('.ad-tv-preview-job pre').textContent;
      const original = window.fetch;
      const requests = new Promise(resolve => {
        window.fetch = (url, options) => {
          if (options?.method !== 'POST' || !String(url).endsWith('/generation-steps')) return original(url, options);
          window.fetch = original;
          resolve(JSON.parse(options.body).steps[0].image_prompt);
          return Promise.resolve(new Response('[{"id":8811,"status":"waiting"}]', {
            status: 202, headers: {'Content-Type':'application/json'},
          }));
        };
      });
      document.querySelector('#ad-save-tv').click();
      const actual = await Promise.race([requests, new Promise(resolve => setTimeout(() => resolve(''), 5000))]);
      window.fetch = original;
      return {matches: expected === actual, fresh: actual.includes('白玉盘') && !actual.includes('black bronze plate')};
    })()""")
    check("中文更新后的设定图提交与预览采用同一份提示词",
          submitted_prompt == {"matches": True, "fresh": True}, str(submitted_prompt))

    def open_and_submit_state(opener, panel, prefix, state_value):
        cdp.eval(f"""(() => {{
          document.querySelector('[data-ad-tab="{panel}"]').click();
          document.querySelector({json.dumps(opener)}).click();
        }})()""")
        state = f'[data-{prefix}-{"purpose" if prefix == "cc" else "key"}="{state_value}"]'
        assert wait_css(cdp, f"dialog[open] {state}")
        return cdp.eval(f"""(async () => {{
          const dialog = document.querySelector('dialog[open]');
          const state = dialog.querySelector({json.dumps(state)});
          const defaults = [...dialog.querySelectorAll('input[type="checkbox"]:checked')].length;
          const optional = !state.checked;
          const engine = dialog.querySelector('.emp-engine');
          engine.value = 'local|mock';
          engine.dispatchEvent(new Event('change', {{bubbles: true}}));
          if (dialog.querySelector('[data-{prefix}-model]').value !== 'local|mock|mock-1') return null;
          for (const input of dialog.querySelectorAll('input[type="checkbox"]:checked')) input.click();
          state.click();
          const original = window.fetch;
          const submitted = new Promise(resolve => {{
            window.fetch = (url, options) => {{
              if (options?.method !== 'POST' || !String(url).endsWith('/generation-steps')) return original(url, options);
              window.fetch = original;
              const body = JSON.parse(options.body);
              resolve({{...body.steps[0], target_variant_id: body.variant_id}});
              return Promise.resolve(new Response(JSON.stringify([{{id: 8811, status: 'waiting'}}]), {{
                status: 202, headers: {{'Content-Type': 'application/json'}},
              }}));
            }};
          }});
          dialog.querySelector('[data-{prefix}-submit]').click();
          return {{defaults, optional, body: await submitted}};
        }})()""")

    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, "#ad-name")
    cover_result = open_and_submit_state('[data-complete-from-cover]', 'refs', 'cc', '展开状态')
    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, "#ad-name")
    variant_result = open_and_submit_state(f'[data-gen-variant-views="{variant["id"]}"]', 'profile', 'vv', 'state')
    check("从主图和形态补全时使用状态默认不勾选，选中后按目标的真实设定提交",
          cover_result and variant_result
          and all(item["defaults"] == 2 and item["optional"] and item["body"]["params"]["image"] == cover
                  and function in item["body"]["image_prompt"] and "lid" not in item["body"]["image_prompt"].lower()
                  for item in (cover_result, variant_result))
          and variant_result["body"]["target_variant_id"] == variant["id"]
          and form_hint in variant_result["body"]["image_prompt"])


def check_scene_variant_prompt(cdp, asset_id: int, check) -> None:
    import jobfiles
    from config import FILES_DIR
    from repositories.content import assets, variants
    from repositories.jobs import jobs

    cover = f"{asset_id}/scene-cover.png"
    (FILES_DIR / cover).parent.mkdir(parents=True, exist_ok=True)
    (FILES_DIR / cover).write_bytes(PNG)
    assets.replace_image_slot(asset_id, cover, "全景定调")
    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, '[data-ad-tab="profile"]')
    cdp.eval("""(() => {
      document.querySelector('[data-ad-tab="profile"]').click();
      document.querySelector('[data-quick-variant]').click();
    })()""")
    assert wait_css(cdp, 'dialog[open] [data-qv-ai]')
    result = cdp.eval(r"""(async () => {
      const dialog = document.querySelector('dialog[open]');
      const engine = dialog.querySelector('.emp-engine');
      engine.value = 'local|mock';
      engine.dispatchEvent(new Event('change', {bubbles: true}));
      if (dialog.querySelector('[data-qv-model]').value !== 'local|mock|mock-1') return null;
      const original = window.fetch;
      const queued = new Promise(resolve => {
        window.fetch = async (url, options) => {
          if (options?.method === 'POST' && String(url).endsWith('/generation-steps')) {
            const body = JSON.parse(options.body);
            window.__sceneVariantImage = {...body.steps[0], target_variant_id: body.variant_id};
            return new Response(JSON.stringify([{id: 8806, status: 'waiting'}]), {
              status: 202, headers: {'Content-Type': 'application/json'},
            });
          }
          if (options?.method !== 'POST' || !String(url).endsWith('/asset-generations')) {
            return original(url, options);
          }
          const response = await original(url, options);
          resolve(await response.clone().json());
          return response;
        };
      });
      dialog.querySelector('[data-qv-name]').value = '战损火光';
      dialog.querySelector('[data-qv-prompt]').value = '点燃左侧香炉并显示橙色火苗，从石台上方俯瞰。';
      dialog.querySelector('[data-qv-ai]').click();
      return queued;
    })()""")
    assert result and "job_id" in result, result
    job_id = result["job_id"]
    snapshot = jobs.get(job_id)["prompt_snapshot"]
    check("场景 AI 补全的队列快照保留形态名和草稿，并要求写出可见火源与机位变化",
          all(word in snapshot for word in (
              "战损火光", "点燃左侧香炉并显示橙色火苗，从石台上方俯瞰。",
              "开头先写必须画出的变化", "画内可见的火源或火焰", "明确新的机位",
              "石阶通向旧木栈桥",
          )), snapshot[-410:])

    worker = "scene-variant-browser-check"
    claimed = jobs.claim_next(worker, 60)
    assert claimed and claimed["id"] == job_id
    jobs.set_running(job_id, worker)
    output = jobfiles.job_dir(job_id) / "outputs" / "scene-variant.txt"
    output.parent.mkdir(parents=True, exist_ok=True)
    edited = "点燃左侧香炉，炉口上方有橙色火苗，照亮裂石；从石台上方俯瞰，保留石径和木栈桥。"
    output.write_text(f"【一致性提示词】\n{edited}", encoding="utf-8")
    jobs.succeed(job_id, worker, "", [jobfiles.relative(output)], 0)
    assert wait_css(cdp, 'dialog[open] [data-qv-ai]:not([disabled])')
    assert cdp.eval("document.querySelector('[data-qv-prompt]').value") == edited
    cdp.eval("document.querySelector('[data-qv-save]').click()")
    assert wait_css(cdp, '[data-ad-panel="profile"] .as-variant ~ .as-variant [data-gen-variant]')
    variant = next(row for row in variants.list_by_asset(asset_id) if row["name"] == "战损火光")
    button = f'[data-gen-variant="{variant["id"]}"]'
    assert wait_css(cdp, button)
    cdp.eval(f"document.querySelector({json.dumps(button)}).click()")
    assert wait_css(cdp, 'dialog[open] [data-gv-prompt]')
    preview = cdp.eval("document.querySelector('[data-gv-prompt]').value")
    body = cdp.eval("""(() => {
      const dialog = document.querySelector('dialog[open]');
      const engine = dialog.querySelector('.emp-engine');
      engine.value = 'local|mock';
      engine.dispatchEvent(new Event('change', {bubbles: true}));
      if (dialog.querySelector('[data-gv-model]').value !== 'local|mock|mock-1') return null;
      dialog.querySelector('[data-gv-submit]').click();
      return window.__sceneVariantImage;
    })()""")
    check("视角生图先送出 AI 的可见变化，再保留场景结构并允许指定的新机位",
          body and body["image_prompt"] == preview and body["target_variant_id"] == variant["id"]
          and body["params"]["image"] == cover
          and 0 <= preview.find(edited) < preview.find("Preserve the architecture")
          and "unless the requested edit specifies a new viewpoint" in preview,
          preview)


def check_expression_slot(cdp, asset_id: int, check) -> None:
    from unittest.mock import patch

    import jobfiles
    from asset_studio_pkg import batches
    from config import FILES_DIR
    from repositories.content import assets
    from repositories.jobs import jobs

    cover = f"{asset_id}/old-front.png"
    old = f"{asset_id}/old-smile.png"
    (FILES_DIR / str(asset_id)).mkdir(parents=True, exist_ok=True)
    for path, purpose in ((cover, "封面定妆"), (old, "表情·自然微笑")):
        (FILES_DIR / path).write_bytes(PNG)
        assets.replace_image_slot(asset_id, path, purpose)

    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, "#ad-name")
    cdp.eval("""(() => {
      const original = window.fetch;
      window.fetch = async (url, options) => {
        if (String(url).endsWith('/generation-steps') && options?.method === 'POST') {
          const body = JSON.parse(options.body);
          if (body.steps[0].provider_code !== 'mock') throw new Error('验收必须使用假适配器');
          // 假适配器没有参考图参数；本用例验证排队、状态更新和真实入槽接口。
          body.steps[0].params = {};
          const result = await original(url, {...options, body: JSON.stringify(body)});
          window.__slotSubmit = await result.clone().json();
          return result;
        }
        return original(url, options);
      };
      document.querySelector('[data-ad-tab="refs"]').click();
      document.querySelector('[data-gen-exprs]').click();
    })()""")
    assert wait_css(cdp, "dialog[open] [data-expr-submit]")
    submitted = cdp.eval("""(() => {
      const dialog = document.querySelector('dialog[open]');
      const engine = dialog.querySelector('.emp-engine');
      engine.value = 'local|mock';
      engine.dispatchEvent(new Event('change', {bubbles: true}));
      if (dialog.querySelector('[data-expr-model]').value !== 'local|mock|mock-1') return false;
      for (const input of dialog.querySelectorAll('[data-expr-key]:not([data-expr-key="smile"])')) input.click();
      dialog.querySelector('[data-expr-submit]').click();
      return true;
    })()""")
    assert submitted and wait_css(cdp, '[data-ad-durable-watch="base"]:not([hidden])'), cdp.eval("window.__slotSubmit || window.__fvErrors")
    check("表情任务排队时旧表情和定妆照仍可用",
          json.loads(assets.get(asset_id)["ref_images"]) == [cover, old]
          and (FILES_DIR / cover).is_file() and (FILES_DIR / old).is_file())

    worker = "asset-browser-check"
    batches.tick()
    claimed = jobs.claim_next(worker, 60)
    assert claimed and claimed["provider_code"] == "mock"
    job_id = claimed["id"]
    jobs.set_running(job_id, worker)
    output = jobfiles.job_dir(job_id) / "outputs" / "smile.png"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(PNG)
    jobs.succeed(job_id, worker, "", [jobfiles.relative(output)], 0)

    with patch.object(batches, "import_generated_image_tx", side_effect=OSError("模拟后台入槽失败")):
        batches.tick()
    can_retry = wait_css(cdp, '[data-ad-durable-watch="base"] [data-retry-asset-step]')
    check("入槽失败保留旧图并显示重试",
          can_retry and (FILES_DIR / old).is_file())
    if can_retry:
        cdp.eval("document.querySelector('[data-retry-asset-step]').click()")
        for _ in range(20):
            batches.tick()
            if old not in json.loads(assets.get(asset_id)["ref_images"]):
                break
            time.sleep(0.15)
        wait_css(cdp, f'[data-ref-path^="{asset_id}/"]:not([data-ref-path="{cover}"]):not([data-ref-path="{old}"])')
    row = assets.get(asset_id)
    images = json.loads(row["ref_images"])
    check("重试成功只替换同用途的图并撤下进度提示",
          len(images) == 2 and images[0] == cover and images[1] != old
          and json.loads(row["image_purposes"]).get(images[1]) == "表情·自然微笑"
          and not (FILES_DIR / old).exists() and output.is_file()
          and not cdp.eval("!!document.querySelector('[data-retry-asset-step]')"), str(images))


def check_reference_history(cdp, project_id: int, check) -> None:
    from config import FILES_DIR
    from db import get_conn
    from repositories.content import assets, episodes, shots
    from repositories.jobs import jobs

    asset_id = assets.create(project_id, "scene", "历史机位", "", "")["id"]
    old, current = f"{asset_id}/retired.png", f"{asset_id}/current.png"
    (FILES_DIR / old).parent.mkdir(parents=True, exist_ok=True)
    for path in (old, current):
        (FILES_DIR / path).write_bytes(PNG)
    assets.add_image(asset_id, current)
    ep_id = episodes.create(project_id, "历史用图验证")["id"]
    shot_id = shots.create(ep_id, "回看机位", "", 3, [asset_id], first_frame_image=current)["id"]
    for path in (old, current):
        job_id = jobs.create({
            "project_id": project_id, "episode_id": ep_id, "shot_id": shot_id,
            "capability": "video", "kind": "video_local", "execution_mode": "local", "provider_code": "mlx-video",
            "model_code": "fixture", "created_by": _admin_id(),
        })["id"]
        with get_conn() as conn:
            conn.execute("UPDATE job SET status = 'succeeded', resources_json = ? WHERE id = ?",
                         (json.dumps({"runner": "mlx-video", "image": path}), job_id))

    go(cdp, f"{BASE}/#assets/0/a{asset_id}")
    assert wait_css(cdp, '[data-ad-tab="usage"]')
    cdp.eval("""(() => {
      document.querySelector('[data-ad-tab="usage"]').click();
      document.querySelector('[data-reference-usage-open]').click();
    })()""")
    assert wait_css(cdp, f'dialog[open] [data-usage-new] option[value="{old}"]')
    cdp.eval(f"""(() => {{
      const selection = document.querySelector('[data-usage-new]');
      selection.value = {json.dumps(old)};
      selection.dispatchEvent(new Event('change'));
    }})()""")
    shown = wait_css(cdp, f'dialog[open] [data-usage-previews] [download][href="/files/{old}"]')
    cdp.eval("""(() => {
      document.querySelector('[data-usage-frame]:enabled').click();
      document.querySelector('[data-usage-apply]').click();
    })()""")
    deadline = time.monotonic() + 5
    while shots.get(shot_id)["first_frame_image"] != old and time.monotonic() < deadline:
        time.sleep(0.1)
    check("实际用图可预览和下载已换下的旧图，并恢复到原来的分镜帧",
          shown and shots.get(shot_id)["first_frame_image"] == old)


def check_asset_generation_editor(cdp, project_id: int, check) -> None:
    from repositories.content import assets

    aid = assets.create(project_id, "prop", "生成编辑验收", "", "")["id"]
    go(cdp, f"{BASE}/#assets/0/a{aid}")
    assert wait_css(cdp, "#ad-ai-translate")
    translated = cdp.eval("""(async () => {
      const {api} = await import('/js/api.js');
      const original = api.assetTranslatePrompt;
      const zh = document.querySelector('#ad-prompt');
      const en = document.querySelector('#ad-prompt-en');
      const btn = document.querySelector('#ad-ai-translate');
      const edit = value => {
        zh.value = value;
        zh.dispatchEvent(new Event('input', {bubbles:true}));
      };
      const waitButton = async () => {
        for (let i = 0; i < 40 && btn.disabled; i++) await new Promise(r => setTimeout(r, 50));
      };
      let sent;
      try {
        let finish;
        api.assetTranslatePrompt = (_pid, body) => {
          sent = body.consistency_prompt;
          return new Promise(resolve => { finish = resolve; });
        };
        edit('旧中文');
        btn.click();
        edit('新中文');
        finish?.({image_prompt_en: 'old translation'});
        await waitButton();
        const ignored = en.value === '' && sent === '旧中文';
        api.assetTranslatePrompt = async () => ({image_prompt_en: 'new translation'});
        btn.click();
        await waitButton();
        return {ignored, current: en.value === 'new translation',
          source: JSON.parse(document.querySelector('#ad-prompt-en-source').value)};
      } finally {
        api.assetTranslatePrompt = original;
      }
    })()""")
    check("迟到的 AI 译稿不覆盖新草稿，重译时记录最新中文来源",
          translated == {"ignored": True, "current": True, "source": "新中文"}, str(translated))

    check_setup = cdp.eval("""(async () => {
      const {api} = await import('/js/api.js');
      const run = window.__detailGeneration = {probeIds: []};
      api.comfyuiInstances = async () => [
        {id: 731, display_name: '节点一'}, {id: 732, display_name: '节点二'},
      ];
      api.comfyuiCheckpoints = id => {
        run.probeIds.push(id);
        const data = {ok:true, checkpoints:[id === 732 ? 'qwen-image-732.safetensors' : 'flux-731.safetensors']};
        if (run.pauseProbe) return new Promise(resolve => { run.resume = () => resolve(data); });
        return Promise.resolve(data);
      };
      api.enqueueAssetGeneration = async (pid, aid, body) => {
        run.batch = {pid, aid, steps:body.steps};
        return [{id:8831, status:'waiting'}];
      };
      const select = document.querySelector('#ad-tv-model');
      if (![...select.options].some(o => o.value === 'local|comfyui|comfyui-workflow'))
        select.add(new Option('ComfyUI', 'local|comfyui|comfyui-workflow'));
      if (document.querySelector('#ad-gen-studio-body').hidden) document.querySelector('#ad-studio-collapse').click();
      select.value = 'local|comfyui|comfyui-workflow';
      select.dispatchEvent(new Event('change', {bubbles:true}));
      return select.value;
    })()""")
    assert check_setup == "local|comfyui|comfyui-workflow"
    assert wait_css(cdp, '#ad-tv-instance option[value="732"]')
    cdp.eval("""(() => {
      const sel = document.querySelector('#ad-tv-instance');
      sel.value = '732';
      sel.dispatchEvent(new Event('change', {bubbles:true}));
    })()""")
    configured = wait_css(cdp, '#ad-tv-checkpoint option[value="qwen-image-732.safetensors"]')
    check("切换 ComfyUI 节点实例后权重列表随节点更新",
          configured and cdp.eval("window.__detailGeneration.probeIds.includes(732)"))
    # 继续从同一资产发起真实保存，隔离模型探测与图片批次提交。
    cdp.eval("""(() => {
      const run = window.__detailGeneration;
      const mode = document.querySelector('#ad-tv-mode');
      mode.value = 'single';
      mode.dispatchEvent(new Event('change', {bubbles:true}));
      document.querySelector('#ad-tv-checkpoint').value = 'qwen-image-732.safetensors';
      document.querySelector('#ad-tv-checkpoint').dispatchEvent(new Event('change', {bubbles:true}));
      const field = document.querySelector('#ad-summary');
      const edit = value => {
        field.value = value;
        field.dispatchEvent(new Event('input', {bubbles:true}));
      };
      edit('发起生成时的简介');
      field.dataset.beforeProbe = '1';
      run.pauseProbe = true;
      document.querySelector('#ad-save-tv').click();
      edit('探测时继续输入的简介');
      run.pauseProbe = false;
      run.resume?.();
    })()""")
    refreshed = wait_css(cdp, '#ad-summary:not([data-before-probe])')
    batch = cdp.eval("window.__detailGeneration.batch || null")
    steps = (batch or {}).get("steps", [])
    check("单张设定图批次使用选中的节点与权重",
          batch and batch["pid"] == project_id and batch["aid"] == aid and len(steps) == 1
          and steps[0].get("engine_instance_id") == 732
          and steps[0]["params"].get("checkpoint") == "qwen-image-732.safetensors", str(steps)[:150])
    check("保存并生成只确认 ComfyUI 探测前提交的字段",
          refreshed and assets.get(aid)["summary"] == "发起生成时的简介"
          and cdp.eval("document.querySelector('#ad-summary').value") == "探测时继续输入的简介"
          and wait_css(cdp, '#ad-save.is-dirty'))


def check_form_and_cover(cdp, project_id: int, check) -> None:
    from PIL import Image
    from config import FILES_DIR
    from repositories.content import assets

    aid = assets.create(project_id, "prop", "草稿与封面", "", "")["id"]
    paths = [f"{aid}/{color}.png" for color in ("red", "blue")]
    for path, color in zip(paths, ("red", "blue")):
        (FILES_DIR / path).parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (64, 64), color).save(FILES_DIR / path)
        assets.add_image(aid, path)
    go(cdp, f"{BASE}/#assets/0/a{aid}")
    assert wait_css(cdp, "#ad-summary")
    # 在同一个事件循环内继续输入，确保第二次修改发生在保存响应之前。
    cdp.eval("""(() => {
      const field = document.querySelector('#ad-summary');
      const edit = value => {
        field.value = value;
        field.dispatchEvent(new Event('input', {bubbles: true}));
      };
      field.dataset.original = '1';
      edit('提交的简介');
      document.querySelector('#ad-save').click();
      edit('继续编辑的简介');
    })()""")
    refreshed = wait_css(cdp, '#ad-summary:not([data-original])')
    draft = cdp.eval("document.querySelector('#ad-summary')?.value")
    dirty = cdp.eval("!!document.querySelector('#ad-save.is-dirty')")
    protected = cdp.eval("!window.dispatchEvent(new Event('beforeunload', {cancelable:true}))")
    check("保存响应只确认已提交的字段，保留提交后继续输入的草稿",
          refreshed and assets.get(aid)["summary"] == "提交的简介" and draft == "继续编辑的简介" and dirty and protected)
    # 从独立的编辑动作开始测封面刷新，避免上一个断言失败时连带误报。
    cdp.eval("""(() => {
      const field = document.querySelector('#ad-summary');
      field.value = '更换封面前的草稿';
      field.dispatchEvent(new Event('input', {bubbles: true}));
    })()""")
    cdp.eval("""(() => {
      document.querySelector('[data-ad-tab="refs"]').click();
      document.querySelector('[data-cover]').click();
    })()""")
    changed = wait_css(cdp, f'.ad-img.cover img[data-ref-path="{paths[1]}"]')
    check("更换参考图封面后页面与入库顺序一致",
          changed and json.loads(assets.get(aid)["ref_images"]) == paths[::-1])
    if not changed:
        # 已记录封面刷新失败，重新读版本再测保存，避免旧版本冲突影响后续用例。
        cdp.eval("window.dispatchEvent(new CustomEvent('app:refresh'))")
        wait_css(cdp, f'.ad-img.cover img[data-ref-path="{paths[1]}"]')
    cdp.eval("""(() => {
      document.querySelector('[data-ad-tab="basic"]').click();
      document.querySelector('#ad-save').click();
    })()""")
    clean = wait_css(cdp, '#ad-save:not(.is-dirty):not([disabled])')
    check("切换封面后仍能保存草稿并解除离开保护",
          clean and assets.get(aid)["summary"] == "更换封面前的草稿"
          and cdp.eval("window.dispatchEvent(new Event('beforeunload', {cancelable:true}))"))


def check_scale_card(cdp, project_id: int, check) -> None:
    from PIL import Image
    from config import FILES_DIR
    from repositories.content import assets

    aid = assets.create(project_id, "prop", "尺度卡验收", "", "", prop_dimensions={"length_mm": 320})["id"]
    cover = f"{aid}/front.png"
    (FILES_DIR / cover).parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (64, 64), "red").save(FILES_DIR / cover)
    assets.replace_image_slot(aid, cover, "正面全貌")
    go(cdp, f"{BASE}/#assets/0/a{aid}")
    assert wait_css(cdp, "[data-prop-scale-card]")
    cdp.eval("""(() => {
      document.querySelector('[data-ad-tab="refs"]').click();
      document.querySelector('[data-prop-scale-card]').click();
    })()""")
    wait_css(cdp, f'img[data-ref-path]:not([data-ref-path="{cover}"])')
    purposes = json.loads(assets.get(aid)["image_purposes"])
    cards = [path for path, purpose in purposes.items() if purpose == "比例对照"]
    shown = cdp.eval("[...document.querySelectorAll('img[data-ref-path]')].map(img => img.dataset.refPath)")
    check("生成尺度卡后当前道具图库直接显示新卡", len(cards) == 1 and cards[0] in shown, str(shown))


def check_second_batch(cdp, project_id: int, check) -> None:
    from PIL import Image

    from config import FILES_DIR
    from repositories.content import assets, episodes, shots, variants

    aid = assets.create(project_id, "prop", "三槽验收道具", "", "白玉盘")["id"]
    source = variants.create(asset_id=aid, variant_type="prop_form", name="旧形态")["id"]
    target = variants.create(asset_id=aid, variant_type="prop_form", name="新形态")["id"]
    eid = episodes.create(project_id, "第二批验收")["id"]
    shots.create(eid, "两种用途", "", 3, [aid], [source], reference_requirements=[
        {"asset_id": aid, "variant_id": None, "purpose": "玉蕊发光"},
        {"asset_id": aid, "variant_id": source, "purpose": "匣内机位"},
    ])
    episodes.set_asset_presets(eid, {"夜戏搭配": {"asset_ids": [aid], "variant_ids": [source]}})
    (FILES_DIR / str(aid)).mkdir(parents=True, exist_ok=True)
    for index, purpose in enumerate(("正面全貌", "比例对照", "材质细节")):
        path = f"{aid}/{index}.png"
        Image.effect_noise((1600, 1200), 45).convert("RGB").save(FILES_DIR / path)
        assets.replace_image_slot(aid, path, purpose)
    go(cdp, f"{BASE}/#assets/0")
    cdp.eval(f"""(async () => {{
      const {{store}} = await import('/js/store.js');
      const {{renderView}} = await import('/js/router.js');
      await store.selectEpisode({eid});
      await renderView('assets');
    }})()""")
    row = f'.asset-row[data-open="{aid}"],.asset-card[data-open="{aid}"]'
    assert wait_css(cdp, row)
    listing = cdp.eval(f"""(() => {{
      const row = document.querySelector({json.dumps(row)});
      const image = row.querySelector('img');
      return {{text: row.innerText, thumb: new URL(image.src).searchParams.get('thumb'),
        original: !row.querySelector('img').dataset.preview.includes('?')}};
    }})()""")
    check("道具基础图 3/3，分镜要求和可选状态分别展示",
          all(word in listing["text"] for word in ("基础图 3/3", "使用状态可选", "分镜缺玉蕊发光", "分镜缺旧形态 · 匣内机位")),
          listing["text"].replace("\n", " ")[:125])
    check("总览列表首屏读取缩略图，保留原图入口", listing["thumb"] == "true" and listing["original"])
    payloads = cdp.eval(f"""(async () => {{
      const image = document.querySelector({json.dumps(row)}).querySelector('img');
      const responses = await Promise.all([fetch(image.src), fetch(image.dataset.preview)]);
      return await Promise.all(responses.map(async (res) => (await res.arrayBuffer()).byteLength));
    }})()""")
    check("同一封面的缩略图响应小于原图并可打开原图",
          0 < payloads[0] < payloads[1] / 4, f"缩略图 {payloads[0]} B · 原图 {payloads[1]} B")
    cdp.eval(f"document.querySelector({json.dumps(row)}).querySelector('img').click()")
    assert wait_css(cdp, f'dialog[open] [download][href$="/files/{aid}/0.png"]')
    cdp.eval("document.querySelector('dialog[open]').close()")
    base_gap = f'[data-gap-asset="{aid}"][data-gap-purpose="玉蕊发光"]'
    cdp.eval(f"document.querySelector({json.dumps(base_gap)}).click()")
    check("点击分镜缺项直达按用途上传入口",
          wait_css(cdp, '[data-ad-panel="refs"]:not([hidden]) [data-ad-gap-upload][data-purpose="玉蕊发光"]'))
    cdp.eval(f"""(() => {{
      document.querySelector('[data-ad-tab="profile"]').click();
      document.querySelector('[data-del-variant="{source}"]').click();
    }})()""")
    assert wait_css(cdp, "dialog[open] [data-replacement]")
    info = cdp.eval("""(() => {
      const dialog = document.querySelector('dialog[open]');
      return {text: dialog.innerText, blocked: dialog.querySelector('[data-variant-replace]').disabled};
    })()""")
    check("形态删除弹窗展示受影响的分镜和搭配，选替代项前禁用删除",
          info["blocked"] and "第 1 镜" in info["text"] and "夜戏搭配" in info["text"])
    cdp.eval(f"""(() => {{
      const select = document.querySelector('[data-replacement]');
      select.value = '{target}';
      select.dispatchEvent(new Event('change'));
      document.querySelector('[data-variant-replace]').click();
    }})()""")
    check("确认替换后刷新形态页并迁移搭配",
          wait_css(cdp, f'[data-ad-panel="profile"]:not([hidden]):not(:has([data-del-variant="{source}"]))')
          and json.loads(episodes.get(eid)["asset_presets"])["夜戏搭配"]["variant_ids"] == [target]
          and variants.get(source) is None)
    cdp.eval("(async () => {const {store} = await import('/js/store.js'); await store.selectEpisode(null);})()")


def main() -> int:
    prepare_env()
    seed = seed_db()

    from security import new_session_token

    token, token_hash = new_session_token()
    mint_admin_session(token_hash, _admin_id())

    proc = H.start_service(PORT)
    results: list[tuple[str, bool, str]] = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(("  OK  " if ok else "  FAIL") + f" {name}"
              + (f"  · {detail}" if detail else ""), flush=True)

    chrome = None
    try:
        H.wait_http(f"{BASE}/api/health")
        import proto_cdp_check as P

        chrome, cdp = P.launch_browser()
        cdp.cmd("Page.enable")
        cdp.cmd("Page.addScriptToEvaluateOnNewDocument", source=COLLECT_ERRORS)
        cdp.cmd("Runtime.enable")
        cdp.cmd("Network.enable")
        cdp.cmd("Network.setCookie", name="fv_session", value=token,
                url=BASE, path="/", httpOnly=True)

        check_asset_generation_editor(cdp, seed["project_id"], check)
        if "--generation-editor-only" in sys.argv:
            passed = sum(ok for _, ok, _ in results)
            print(f"\n{passed}/{len(results)} 通过")
            return int(passed != len(results))
        check_form_and_cover(cdp, seed["project_id"], check)
        check_scale_card(cdp, seed["project_id"], check)
        check_second_batch(cdp, seed["project_id"], check)
        if "--second-batch-only" in sys.argv:
            passed = sum(ok for _, ok, _ in results)
            print(f"\n{passed}/{len(results)} 通过")
            return int(passed != len(results))

        # ── 详情页 · 已填档案 ───────────────────────────────────────────
        # 深链 `#assets/0/a<id>`：assets.js 的 render 先看 getParam('assets')，
        # 有值就整页交给 asset-detail.js（assets.js:184）。
        go(cdp, f"{BASE}/#assets/0/a{seed['rich']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.6)

        head = P.text_of(cdp, ".page-head") or ""
        check("深链打开的就是那一条资产（不是列表也不是别的条目）",
              "阿雨" in head and "空人物" not in head and "老周" not in head,
              head.replace("\n", " ")[:70])

        detail_fields = """[
          document.querySelector('#ad-summary')?.value,
          document.querySelector('#ad-prompt')?.value,
          document.querySelector('[data-ad-tab="refs"] .ad-sec-cnt')?.textContent,
          document.querySelector('[data-ad-tab="profile"] .ad-sec-cnt')?.textContent,
        ]"""
        values = P.eval_js(cdp, detail_fields)
        check("已填角色回显简介与提示词，并显示当前参考图和形态数量",
              values == ["撑伞的人", "短发，米色风衣", "0", "1"], str(values))

        # 页头那个数是 SQL 里 json_each 数出来的，引用卡里那个数是 shots 接口
        # 算出来的——两条不同的代码路径，必须给出同一个数。
        ref_card = card_text(cdp, "被哪些镜头引用") or ""
        check("引用计数两条路径一致（页头 vs 引用卡）",
              "被 1 条镜头引用" in head and ref_card.count("1 条") >= 1
              and "阿雨站在雨里" in ref_card,
              f"页头行={head.strip().splitlines()[-1][:44]} / 卡片={ref_card.splitlines()[1:2]}")

        var_card = card_text(cdp, "命名形态") or ""
        check("形态清单把「几个形态」与「几张图」分开数",
              "1 个" in var_card and "0 图" in var_card and "雨夜外套" in var_card,
              var_card.replace("\n", " ")[:90])

        # 被引用的资产：删除弹窗必须把引用数摆出来，且确认钮真的禁用。
        P.eval_js(cdp, "(() => {const b=document.querySelector('#ad-del');"
                       " if(b) b.click(); return true})()")
        time.sleep(0.4)
        modal = P.text_of(cdp, "#ad-del-modal") or ""
        del_disabled = P.eval_js(cdp, "document.querySelector('#ad-del-ok')?.disabled")
        check("被引用时删除弹窗摆出引用数并禁用确认钮",
              "正被 1 条镜头引用" in modal and "删不掉" in modal and del_disabled is True,
              f"disabled={del_disabled}")

        P.eval_js(cdp, "document.querySelector('#ad-del-cancel').click()")
        time.sleep(0.3)
        P.eval_js(cdp, "document.querySelector('#ad-del').click()")
        time.sleep(0.3)
        check("被引用的资产关闭再开仍不可删除，首焦点在取消",
              P.eval_js(cdp, "document.querySelector('#ad-del-ok').disabled && document.activeElement.id==='ad-del-cancel'"))

        # ── 详情页 · 空白档案 ───────────────────────────────────────────
        go(cdp, f"{BASE}/#assets/0/a{seed['empty']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.6)
        values = P.eval_js(cdp, detail_fields)
        profile_values = P.eval_js(cdp, "Array.from(document.querySelectorAll('.ad-profile-item p'), el => el.textContent)")
        check("空白角色的简介、提示词、图、形态和档案均按空值显示",
              values == ["", "", "0", "0"] and profile_values == ["—"] * 4,
              f"表单和页签 {values} · 档案 {profile_values}")

        # ── 详情页 · 道具那一条的说法 ──────────────────────────────────
        go(cdp, f"{BASE}/#assets/0/a{seed['prop']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.6)
        prop_attrs = P.eval_js(cdp, """(() => ({
          hasShapeScale: !!document.querySelector('[data-attr-key="shape_scale"]'),
          hasMaterial: !!document.querySelector('[data-attr-key="material_craft"]'),
          hasFaceShape: !!document.querySelector('[data-attr-key="face_shape"]'),
        }))()""")
        check("道具详情页展示 6 维道具属性而不是人物五官属性",
              prop_attrs == {"hasShapeScale": True, "hasMaterial": True, "hasFaceShape": False},
              str(prop_attrs))
        synced_prop_prompt = P.eval_js(cdp, """(() => {
          const el = document.querySelector('[data-attr-key="shape_scale"]');
          if (!el) return '';
          el.value = '掌心大小扁圆黄铜伞柄';
          el.dispatchEvent(new Event('input', { bubbles: true }));
          return document.querySelector('#ad-prompt')?.value || '';
        })()""")
        check("道具属性修改可自动合成带道具一致性后缀的提示词",
              "掌心大小扁圆黄铜伞柄" in (synced_prop_prompt or "")
              and "不同视角下道具比例、材质与部件位置保持一致" in (synced_prop_prompt or ""),
              (synced_prop_prompt or "")[:100])
        P.eval_js(cdp, r"""(() => {
          const btn = document.querySelector('#ad-studio-collapse');
          if (btn && document.querySelector('#ad-gen-studio-body')?.hidden) btn.click();
          const det = document.querySelector('#ad-tv-prompt-preview');
          if (det) det.open = true;
        })()""")
        wait_css(cdp, '#ad-tv-prompt-preview .ad-tv-preview-job pre')
        prop_prompt_check = P.eval_js(cdp, """(() => ({
          previewText: document.querySelector('#ad-tv-prompt-preview')?.innerText || '',
          addBtnText: document.querySelector('[data-quick-variant]')?.textContent?.trim() || '',
          coverBtnText: document.querySelector('[data-complete-from-cover]')?.textContent?.trim() || '',
          coverBtnTitle: document.querySelector('[data-complete-from-cover]')?.getAttribute('title') || '',
        }))()""")
        ppt = (prop_prompt_check or {}).get("previewText", "")
        check("道具设定图 Prompt 隔离人物与场景词且形态/补全按钮文案正确",
              "Taoist robes" not in ppt and "head-to-body" not in ppt and "empty scene" not in ppt
              and ("正面全貌" in ppt or "isolated prop" in ppt)
              and (prop_prompt_check or {}).get("addBtnText") == "+ 新建道具形态"
              and "补全设定图" in (prop_prompt_check or {}).get("coverBtnText", "")
              and "比例对照、材质细节，可按需生成使用状态" in (prop_prompt_check or {}).get("coverBtnTitle", ""),
              f"btn={(prop_prompt_check or {}).get('addBtnText')} · cover={(prop_prompt_check or {}).get('coverBtnText')} · preview={ppt[:100]}")
        P.eval_js(cdp, r"""(() => {
          document.querySelector('[data-ad-tab="profile"]')?.click();
          document.querySelector('[data-quick-variant]')?.click();
        })()""")
        wait_css(cdp, "dialog[open] [data-qv-name]")
        prop_dims = P.eval_js(cdp, "document.querySelectorAll('dialog[open] [data-qv-dim]').length")

        P.eval_js(cdp, r"""(() => {
          const originalFetch = window.fetch;
          window.__lastVariantBody = null;
          window.fetch = (url, options) => {
            if (options?.method !== 'POST' || !String(url).endsWith('/variants')) {
              return originalFetch(url, options);
            }
            window.__lastVariantBody = JSON.parse(options.body || '{}');
            return new Promise(resolve => {
              window.__finishVariantRequest = () => {
                window.fetch = originalFetch;
                resolve(originalFetch(url, options));
              };
            });
          };
          document.querySelector('[data-qv-name]').value = '折叠油纸伞';
          document.querySelector('[data-qv-save]').click();
        })()""")
        busy = P.eval_js(cdp, """(() => {
          const button = document.querySelector('[data-qv-save]');
          return [button.disabled, button.getAttribute('aria-busy'), button.textContent];
        })()""")
        prop_vtype = P.eval_js(cdp, "window.__lastVariantBody?.variant_type")
        check("道具快速新建不展示角色变化部位且提交的 variant_type 为 prop_form",
              prop_dims == 0 and prop_vtype == "prop_form",
              f"dims={prop_dims} · variant_type={prop_vtype}")
        P.eval_js(cdp, "window.__finishVariantRequest?.()")
        created = wait_css(cdp, '.as-variant-head b') and "折叠油纸伞" in (card_text(cdp, "命名形态") or "")
        check("快速新建保存时显示进行中态，成功后回显形态",
              busy == [True, "true", "新建形态中…"] and created, f"进行中 {busy} · 回显 {created}")
        if created:
            check_variant_delete(cdp, seed["prop"], check)
        check_prop_use_state(cdp, seed["project_id"], check)

        # ── 详情页 · 场景资产属性拆解与视角变体 ──────────────────────────
        go(cdp, f"{BASE}/#assets/0/a{seed['scene']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.6)
        scene_attrs = P.eval_js(cdp, """(() => ({
          hasSpaceLayout: !!document.querySelector('[data-attr-key="space_layout"]'),
          hasLandmarks: !!document.querySelector('[data-attr-key="focal_landmarks"]'),
          hasFaceShape: !!document.querySelector('[data-attr-key="face_shape"]'),
        }))()""")
        check("场景详情页展示 6 维场景属性而不是人物五官属性",
              scene_attrs == {"hasSpaceLayout": True, "hasLandmarks": True, "hasFaceShape": False},
              str(scene_attrs))
        synced_scene_prompt = P.eval_js(cdp, """(() => {
          const el = document.querySelector('[data-attr-key="space_layout"]');
          if (!el) return '';
          el.value = '前景石阶通向木栈桥';
          el.dispatchEvent(new Event('input', { bubbles: true }));
          return document.querySelector('#ad-prompt')?.value || '';
        })()""")
        check("场景属性修改可自动合成带场景一致性后缀的提示词",
              "前景石阶通向木栈桥" in (synced_scene_prompt or "")
              and "不同镜头下空间布局、光照与核心地标保持一致" in (synced_scene_prompt or ""),
              (synced_scene_prompt or "")[:100])
        P.eval_js(cdp, r"""(() => {
          document.querySelector('[data-ad-tab="profile"]')?.click();
          document.querySelector('[data-quick-variant]')?.click();
        })()""")
        wait_css(cdp, "dialog[open] [data-qv-name]")
        scene_dims = P.eval_js(cdp, "document.querySelectorAll('dialog[open] [data-qv-dim]').length")
        P.eval_js(cdp, r"""(() => {
          const originalFetch = window.fetch;
          window.__lastSceneVariantBody = null;
          window.fetch = (url, options) => {
            if (options?.method === 'POST' && String(url).endsWith('/variants')) {
              window.__lastSceneVariantBody = JSON.parse(options.body || '{}');
              window.fetch = originalFetch;
            }
            return originalFetch(url, options);
          };
          document.querySelector('[data-qv-name]').value = '俯瞰全景';
          document.querySelector('[data-qv-save]').click();
        })()""")
        scene_created = wait_css(cdp, '.as-variant-head b') and "俯瞰全景" in (card_text(cdp, "命名形态") or "")
        scene_vtype = P.eval_js(cdp, "window.__lastSceneVariantBody?.variant_type")
        check("场景快速新建自动推断 variant_type 为 scene_view 并回显视角形态",
              scene_dims == 0 and scene_vtype == "scene_view" and scene_created,
              f"dims={scene_dims} · variant_type={scene_vtype} · 回显={scene_created}")

        # details 的 toggle 异步派发，先等真实预览内容画出来再读。
        P.eval_js(cdp, r"""(() => {
          document.querySelector('[data-ad-tab="basic"]').click();
          const btn = document.querySelector('#ad-studio-collapse') || document.querySelector('#ad-toggle-draw');
          if (btn && document.querySelector('#ad-gen-studio-body')?.hidden) btn.click();
          const det = document.querySelector('#ad-tv-prompt-preview');
          if (det) det.open = true;
        })()""")
        wait_css(cdp, '#ad-tv-prompt-preview .ad-tv-preview-job pre')
        scene_prompt_check = P.eval_js(cdp, """(() => {
          const det = document.querySelector('#ad-tv-prompt-preview');
          const previewText = det?.innerText || '';
          const addBtnText = document.querySelector('[data-quick-variant]')?.textContent?.trim() || '';
          const coverBtnText = document.querySelector('[data-complete-from-cover]')?.textContent?.trim() || '';
          const coverBtnTitle = document.querySelector('[data-complete-from-cover]')?.getAttribute('title') || '';
          return { previewText, addBtnText, coverBtnText, coverBtnTitle };
        })()""")
        check("场景补全3视角按钮具备全景定调与三视图案提示",
              "补全3视角" in (scene_prompt_check or {}).get("coverBtnText", "")
              and "机位结构、光影时段、材质细节" in (scene_prompt_check or {}).get("coverBtnTitle", ""),
              f"cover={(scene_prompt_check or {}).get('coverBtnText')} · title={(scene_prompt_check or {}).get('coverBtnTitle')}")
        pt = (scene_prompt_check or {}).get("previewText", "")
        check("场景设定图 Prompt 隔离人物立绘词且视角按钮文案正确",
              "Taoist robes" not in pt and "head-to-body" not in pt and "crown to footwear" not in pt
              and ("全景定调" in pt or "empty scene" in pt or "空镜" in pt)
              and (scene_prompt_check or {}).get("addBtnText") == "+ 新建场景视角",
              f"btn={(scene_prompt_check or {}).get('addBtnText')} · preview={pt[:100]}")

        # 已有资产无图时隐藏补全钮；切换未保存的类型时禁用，切回恢复
        kind_guard = P.eval_js(cdp, """(() => {
          const btn = document.querySelector('[data-complete-from-cover]');
          const sel = document.querySelector('#ad-kind');
          const studioInstVisible = !document.querySelector('#ad-tv-inst-wrap')?.hidden;
          const initiallyHidden = !!btn?.hidden;
          sel.value = 'prop';
          sel.dispatchEvent(new Event('change', { bubbles: true }));
          const disabledOnChange = !!btn?.disabled;
          sel.value = 'scene';
          sel.dispatchEvent(new Event('change', { bubbles: true }));
          const reEnabledOnRevert = !btn?.disabled;
          return { initiallyHidden, disabledOnChange, reEnabledOnRevert, studioInstVisible };
        })()""")
        check("已有场景无图隐藏补全钮，未保存改类型时禁用且切回恢复",
              kind_guard == {"initiallyHidden": True, "disabledOnChange": True, "reEnabledOnRevert": True, "studioInstVisible": True},
              str(kind_guard))

        # 不被引用的资产：确认钮必须真的可点。只验"被引用时禁用"的话，
        # 一个恒禁用的实现也能绿——那是假绿。
        P.eval_js(cdp, "(() => {const b=document.querySelector('#ad-del');"
                       " if(b) b.click(); return true})()")
        time.sleep(0.4)
        prop_modal = P.text_of(cdp, "#ad-del-modal") or ""
        prop_disabled = P.eval_js(cdp, "document.querySelector('#ad-del-ok')?.disabled")
        check("不被引用时删除确认钮可用（不是恒禁用）",
              bool(prop_modal) and prop_disabled is False
              and "删不掉" not in prop_modal,
              f"disabled={prop_disabled}")
        P.eval_js(cdp, "(() => {const b=document.querySelector('#ad-del-cancel');"
                       " if(b) b.click(); return true})()")

        # ── 新建资产：场景/道具预选首图补全 3 视角全流程拦截验证 ───────────
        go(cdp, f"{BASE}/#assets/0/anew")
        wait_css(cdp, "#ad-name")
        time.sleep(0.5)
        pre_pick = P.eval_js(cdp, """(() => {
          const nameEl = document.querySelector('#ad-name');
          const kindEl = document.querySelector('#ad-kind');
          const btn = document.querySelector('[data-complete-from-cover]');
          const emptyHidden = !!btn?.hidden;
          nameEl.value = '灵山古刹';
          kindEl.value = 'scene';
          kindEl.dispatchEvent(new Event('change', { bubbles: true }));
          document.querySelector('[data-ad-tab="refs"]')?.click();
          const slotInput = document.querySelector('[data-slot-upload="全景定调"]') || document.querySelector('#ad-upload');
          const cv = document.createElement('canvas');
          cv.width = 960;
          cv.height = 540;
          const ctx = cv.getContext('2d');
          ctx.fillStyle = '#334455';
          ctx.fillRect(0, 0, 960, 540);
          cv.toBlob((blob) => {
            const dt = new DataTransfer();
            dt.items.add(new File([blob], 'cover.png', { type: 'image/png' }));
            slotInput.files = dt.files;
            slotInput.dispatchEvent(new Event('change', { bubbles: true }));
          }, 'image/png');
          return emptyHidden;
        })()""")
        wait_css(cdp, 'dialog.ad-crop-dialog[open] [data-act="crop"]')
        P.eval_js(cdp, "document.querySelector('dialog.ad-crop-dialog[open] [data-act=\"crop\"]')?.click()")
        time.sleep(0.5)
        new_cover_check = P.eval_js(cdp, """(() => {
          const kindEl = document.querySelector('#ad-kind');
          const btn = document.querySelector('[data-complete-from-cover]');
          const visibleAfterPick = !btn?.hidden;
          const sceneText = btn?.textContent?.trim() || '';
          kindEl.value = 'prop';
          kindEl.dispatchEvent(new Event('change', { bubbles: true }));
          const propText = btn?.textContent?.trim() || '';
          kindEl.value = 'scene';
          kindEl.dispatchEvent(new Event('change', { bubbles: true }));
          return { visibleAfterPick, sceneText, propText };
        })()""")
        new_cover_check = {"emptyHidden": pre_pick, **(new_cover_check or {})}
        check("新建模式选图前后补全按钮显隐与场景/道具切换文案正确",
              new_cover_check == {
                  "emptyHidden": True,
                  "visibleAfterPick": True,
                  "sceneText": "✨ 保存并按全景定调补全3视角",
                  "propText": "✨ 保存并按正面全貌补全设定图",
              },
              str(new_cover_check))

        P.eval_js(cdp, r"""(() => {
          const tvSel = document.querySelector('#ad-tv-model');
          if (tvSel && !tvSel.value) {
            const opt = document.createElement('option');
            opt.value = 'local|comfyui|flux-kontext';
            opt.textContent = 'comfyui / flux-kontext';
            tvSel.appendChild(opt);
            tvSel.value = opt.value;
          } else if (tvSel && tvSel.value.startsWith('cloud|')) {
            const opt = document.createElement('option');
            opt.value = 'local|comfyui|flux-kontext';
            opt.textContent = 'comfyui / flux-kontext';
            tvSel.appendChild(opt);
            tvSel.value = opt.value;
          }
          const origFetch = window.fetch;
          window.__coverGenCalls = [];
          window.fetch = async (url, options) => {
            const u = String(url);
            const m = (options?.method || 'GET').toUpperCase();
            if (m === 'POST' && /\/api\/projects\/\d+\/assets$/.test(u)) {
              return new Response(JSON.stringify({ id: 9999, kind: 'scene', name: '灵山古刹', ref_images: [], image_purposes: {} }), { status: 200, headers: { 'Content-Type': 'application/json' } });
            }
            if (m === 'POST' && u.includes('/api/assets/9999/images')) {
              return new Response(JSON.stringify({ id: 9999, kind: 'scene', name: '灵山古刹', cover_path: 'mock/scene-cover.png', ref_images: ['mock/scene-cover.png'], image_purposes: { 'mock/scene-cover.png': '全景定调' } }), { status: 200, headers: { 'Content-Type': 'application/json' } });
            }
            if (m === 'PUT' && u.includes('/api/assets/9999/image-purpose')) {
              return new Response(JSON.stringify({ ok: true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
            }
            if (m === 'GET' && /\/api\/assets\/9999(\?|$)/.test(u)) {
              return new Response(JSON.stringify({ id: 9999, kind: 'scene', name: '灵山古刹', cover_path: 'mock/scene-cover.png', ref_images: ['mock/scene-cover.png'], image_purposes: { 'mock/scene-cover.png': '全景定调' } }), { status: 200, headers: { 'Content-Type': 'application/json' } });
            }
            if (m === 'POST' && String(u).endsWith('/generation-steps')) {
              const body = JSON.parse(options?.body || '{}');
              window.__coverGenCalls.push(...body.steps);
              window.fetch = origFetch;
              return new Response(JSON.stringify(body.steps.map((_, index) => ({id: 8800 + index, status: 'waiting'}))),
                { status: 202, headers: { 'Content-Type': 'application/json' } });
            }
            return origFetch(url, options);
          };
          document.querySelector('[data-complete-from-cover]')?.click();
        })()""")
        wait_css(cdp, "dialog[open] [data-cc-model]")
        modal_check = P.eval_js(cdp, r"""(() => {
          const dlg = document.querySelector('dialog[open]');
          const sel = dlg?.querySelector('[data-cc-model]');
          const loraSel = dlg?.querySelector('[data-cc-lora]');
          const wrapAlwaysVisible = !dlg?.querySelector('[data-cc-comfy-wrap]')?.hidden;
          const initialNonComfyLoraDisabled = !String(sel?.value || '').includes('|comfyui|') ? !!loraSel?.disabled : null;
          const purposes = Array.from(dlg?.querySelectorAll('[data-cc-purpose]:checked') || []).map((el) => el.dataset.ccPurpose);
          if (sel && ![...sel.options].some((o) => o.value === 'local|comfyui|flux-kontext')) {
            const opt = document.createElement('option');
            opt.value = 'local|comfyui|flux-kontext';
            opt.textContent = '本地 · comfyui / flux-kontext';
            sel.appendChild(opt);
          }
          if (sel) {
            sel.value = 'local|comfyui|flux-kontext';
            sel.dispatchEvent(new Event('change', { bubbles: true }));
          }
          const estText = dlg?.querySelector('[data-cc-estimate]')?.textContent?.trim() || '';
          const comfyVisible = !dlg?.querySelector('[data-cc-comfy-wrap]')?.hidden;
          const comfyLoraEnabled = !loraSel?.disabled;
          if (loraSel) loraSel.value = '';
          const hasCkptAndLora = !!dlg?.querySelector('[data-cc-ckpt]') && !!loraSel;
          dlg?.querySelector('[data-cc-submit]')?.click();
          return { hasModelSel: !!sel, purposes, estText, comfyVisible, wrapAlwaysVisible, initialNonComfyLoraDisabled, comfyLoraEnabled, hasCkptAndLora };
        })()""")
        check("点击按主图补全弹出模型选择与3视角勾选框且支持切换本地模型",
              (modal_check or {}).get("hasModelSel") is True
              and (modal_check or {}).get("purposes") == ["机位结构", "光影时段", "材质细节"]
              and (modal_check or {}).get("wrapAlwaysVisible") is True
              and (modal_check or {}).get("initialNonComfyLoraDisabled") in (True, None)
              and (modal_check or {}).get("comfyVisible") is True
              and (modal_check or {}).get("comfyLoraEnabled") is True
              and (modal_check or {}).get("hasCkptAndLora") is True
              and "本地生图任务" in (modal_check or {}).get("estText", ""),
              str(modal_check))
        ref_filter_check = P.eval_js(cdp, r"""(async () => {
          const { attachEngineFilter, supportsRefImage } = await import('/js/engine-model-picker.js');
          const opts = [
            { backend: 'local', provider: 'mflux', model: 'flux1-schnell', adapter_label: 'FLUX.1', health_state: 'ok', models: [{ code: 'flux1-schnell', params: [{ name: 'width' }, { name: 'height' }] }] },
            { backend: 'local', provider: 'comfyui', model: 'comfyui-workflow', adapter_label: 'ComfyUI', health_state: 'ok', models: [{ code: 'comfyui-workflow', params: [{ name: 'image' }, { name: 'width' }] }] },
          ];
          const host = document.createElement('div');
          const sel = document.createElement('select');
          host.appendChild(sel);
          attachEngineFilter(sel, opts, { requireRefImage: true });
          const engDisabled = [...host.querySelectorAll('.emp-engine option')].map((o) => [o.value, o.disabled, o.textContent]);
          return {
            mfluxOk: supportsRefImage(opts[0]),
            comfyOk: supportsRefImage(opts[1]),
            selectedVal: sel.value,
            engDisabled,
          };
        })()""")
        check("参考图场景自动跳过并置灰不支持参考图的纯文生图模型",
              ref_filter_check == {
                  "mfluxOk": False,
                  "comfyOk": True,
                  "selectedVal": "local|comfyui|comfyui-workflow",
                  "engDisabled": [
                      ["local|mflux", True, "本地 · FLUX.1（不支持参考图）"],
                      ["local|comfyui", False, "本地 · ComfyUI (1)"],
                  ],
              },
              str(ref_filter_check))
        time.sleep(0.8)
        submitted_calls = P.eval_js(cdp, """(() => (window.__coverGenCalls || []).map((c) => ({
          image: c.params?.image,
          w: c.params?.width,
          h: c.params?.height,
          hasEmptyScene: /empty scene|uninhabited (?:architectural )?environment/i.test(c.image_prompt || ''),
          hasCharWord: /\\bcharacter\\b|portrait|head-to-toe/i.test(c.image_prompt || ''),
        })))()""")
        check("场景按全景定调补全提交 3 条无角色参考图任务且材质细节为 1:1",
              submitted_calls == [
                  {"image": "mock/scene-cover.png", "w": 1280, "h": 720, "hasEmptyScene": True, "hasCharWord": False},
                  {"image": "mock/scene-cover.png", "w": 1280, "h": 720, "hasEmptyScene": True, "hasCharWord": False},
                  {"image": "mock/scene-cover.png", "w": 1024, "h": 1024, "hasEmptyScene": True, "hasCharWord": False},
              ],
              str(submitted_calls))
        time.sleep(0.3)

        check_scene_variant_prompt(cdp, seed["scene"], check)
        check_expression_slot(cdp, seed["empty"], check)
        check_reference_history(cdp, seed["project_id"], check)

        # ── 详情页 · 全局资产 ──────────────────────────────────────────
        go(cdp, f"{BASE}/#assets/0/a{seed['global']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.6)
        ghead = P.text_of(cdp, ".page-head") or ""
        grid = P.eval_js(cdp, "document.querySelector('.ad-basic-form')?.innerText") or ""
        check("全局资产不给「升为全局」勾选框，并说明不能收回",
              "全局资产池" in ghead
              and not P.has(cdp, "#ad-global")
              and "不能收回成单个项目资产" in grid,
              f"有勾选框={P.has(cdp, '#ad-global')}")
        # 反过来：项目资产上那个勾选框必须在（否则"永远不显示"也能绿）
        go(cdp, f"{BASE}/#assets/0/a{seed['mid']}")
        wait_css(cdp, "#ad-name")
        time.sleep(0.5)
        check("项目资产上「升为全局」勾选框在（不是永远不显示）",
              bool(P.has(cdp, "#ad-global")))

        # ── 交棒：详情 → 资产创作选中那一条 ────────────────────────────
        # 走 setStudioTarget／takeStudioTarget（asset-workspaces.js:43、49）。
        # 这里真出过缺陷的形态就是"只切了工作区却没交出目标"，页面停在草稿上。
        go(cdp, f"{BASE}/#assets/0/a{seed['rich']}")
        wait_css(cdp, "[data-goto-studio]")
        time.sleep(0.5)
        P.eval_js(cdp, "(() => {const b=document.querySelector('[data-goto-studio]');"
                       " if(b) b.click(); return true})()")
        time.sleep(1.6)
        handed = P.eval_js(cdp, "document.querySelector('#as-target')?.value")
        check("详情页交棒到资产创作：工作区切过去且选中那一条资产",
              P.eval_js(cdp, "location.hash") == "#assets/1"
              and str(handed) == str(seed["rich"]),
              f"hash={P.eval_js(cdp, 'location.hash')} / #as-target={handed}")

        # ── 分诊页 ─────────────────────────────────────────────────────
        go(cdp, f"{BASE}/#assets/2")
        wait_css(cdp, "#as-items")
        time.sleep(1.0)

        # suggest()：同名与别名命中必须说成两件不同的事。
        # 判据只有字面相等一条（asset-triage.js:52），所以「小雨」只能算别名命中。
        # 认行不认字：两条候选的 chip 文案一模一样，只能靠 data-item 分。
        alias_row = item_text(cdp, seed["item_alias"]) or ""
        same_row = item_text(cdp, seed["item_rich"]) or ""
        check("别名命中的候选在它自己那一行说「别名命中」",
              "像是已有的「阿雨」" in alias_row and "别名命中" in alias_row
              and "同名" not in alias_row,
              alias_row.replace("\n", " ")[:100])
        check("同名候选在它自己那一行说「同名」",
              "像是已有的「阿雨」" in same_row and "同名" in same_row
              and "别名命中" not in same_row,
              same_row.replace("\n", " ")[:100])

        # 没有原文证据的候选：服务端不会让它进资产，页面必须先说清。
        # 反例同时要验：有证据的那条**不能**也挂这句话——否则一句
        # 恒显示的文案就能让断言绿。
        scene_row = item_text(cdp, seed["item_scene"]) or ""
        evidence_row = item_text(cdp, seed["item_prop"]) or ""
        check("没有原文证据的候选明说不会进资产，有证据的不说这句",
              "这一条没有原文证据，服务端不会让它进资产" in scene_row
              and "原文第" not in scene_row
              and "这一条没有原文证据" not in evidence_row
              and "原文第 13—15 字" in evidence_row,
              scene_row.replace("\n", " ")[:100])

        # 镜头候选：只给导出，不给接受／拒绝。
        shot_row = P.eval_js(cdp, f"""(() => {{
          const el = document.querySelector('#as-item-{seed['item_shot']}');
          return el ? {{accept: !!el.querySelector('[data-accept]'),
                        reject: !!el.querySelector('[data-reject]'),
                        merge: !!el.querySelector('[data-merge]')}} : null;
        }})()""")
        md_href = P.eval_js(cdp, "document.querySelector('#as-shots-md')?.getAttribute('href')")
        check("镜头候选只给 Markdown 导出，不给接受／拒绝／合并钮",
              shot_row and not shot_row["accept"] and not shot_row["reject"]
              and not shot_row["merge"]
              and str(md_href or "").endswith(f"/extract/runs/{seed['run_id']}/shots.md"),
              f"{shot_row} / href={md_href}")

        # 已处理的候选：一次一条，刷新后以服务端状态为准。
        done_row = P.eval_js(cdp, f"""(() => {{
          const el = document.querySelector('#as-item-{seed['item_rejected']}');
          return el ? {{buttons: [...el.querySelectorAll('button')].length,
                        text: el.innerText}} : null;
        }})()""")
        check("已处理的候选不再给任何按钮",
              done_row and done_row["buttons"] == 0 and "已驳回" in done_row["text"],
              str(done_row and done_row["text"].replace("\n", " ")[:70]))

        # 分组必须按 角色→场景→道具→镜头（ITEM_ORDER 只决定显示顺序）。
        # 2026-11-10 起资产类型统一叫「角色」（与服务端 `ASSET_KINDS` 一致），
        # 原来这里写的是「人物」——术语统一时必须同步改这条验收，否则面板
        # 会一直红着，而红的原因还是"界面改对了"。
        groups = P.eval_js(cdp, "[...document.querySelectorAll('.grp')]"
                               ".map(e => e.innerText.trim())") or []
        check("分组按 角色→场景→道具→镜头 排，且每条数对得上",
              groups == ["角色 · 4 条", "场景 · 1 条", "道具 · 1 条", "镜头 · 1 条"],
              str(groups))

        # ── mergePlan 的两个方向 ───────────────────────────────────────
        def open_merge(item_id: int, target_name: str | None):
            return P.eval_js(cdp, f"""(() => {{
              const item = document.querySelector('#as-item-{item_id}');
              if (!item) return 'no-item';
              const sel = item.querySelector('[data-merge-sel]');
              if (!sel) return 'no-sel';
              if ({json.dumps(target_name)} !== null) {{
                const opt = [...sel.options]
                  .find(o => o.innerText.trim() === {json.dumps(target_name)});
                if (!opt) return 'no-opt';
                sel.value = opt.value;
              }}
              const btn = item.querySelector('[data-merge]');
              if (btn) btn.click();
              return 'ok';
            }})()""")

        def dialog_text():
            return " ".join(P.eval_js(
                cdp, "[...document.querySelectorAll('.modal')]"
                     ".filter(m => !m.hidden).map(m => m.innerText)") or [])

        def close_dialog():
            P.eval_js(cdp, "(() => {const b=document.querySelector('[data-d-cancel]');"
                           " if(b) b.click(); return true})()")
            time.sleep(0.4)

        # ① 合并到两格都空的目标：「空人物」候选同名命中「空人物」，不指定
        #    target 就用 suggest 预选的那条——正是"两格都空"。
        assert open_merge(seed["item_empty"], None) == "ok"
        time.sleep(0.7)
        dlg = dialog_text()
        check("合并前说清「会补」哪两格（目标两格都空）",
              "会补：简介、一致性提示词" in dlg, dlg[:190])
        check("合并前把候选别名列进「别名追加」",
              "别名追加：旧名" in dlg, dlg[:190])
        close_dialog()

        # ② 合并到两格都满的目标：「小雨」预选的是「阿雨」（两格都有内容），
        #    且「小雨」本来就在阿雨的别名里 → 不该说"会补"，也不该重复追加别名。
        assert open_merge(seed["item_alias"], None) == "ok"
        time.sleep(0.7)
        dlg2 = dialog_text()
        check("合并前说清「不动」哪两格（已有内容不覆盖）",
              "不动：简介（已有，不会覆盖）" in dlg2
              and "不动" in dlg2 and "一致性提示词（已有，不会覆盖）" in dlg2, dlg2[:210])
        check("目标两格都满、候选名已是其别名时：不补、不追加别名",
              "没有空格子可补" in dlg2 and "别名不追加" in dlg2, dlg2[:210])
        close_dialog()

        # ── 工作区顺序：两个文件之间的约定 ─────────────────────────────
        # 页内 chip 读 asset-workspaces.js 的 WORKSPACES，侧栏读 modules.js 的
        # assets.subs。两边反着写的结果是"高亮资产库、页面摆的是候选"。
        chips_txt = P.eval_js(cdp, "[...document.querySelectorAll('[data-sub]')]"
                                   ".map(e => e.innerText.trim())") or []
        nav_txt = P.eval_js(cdp, """(() => {
          const g = [...document.querySelectorAll('.nav-group')]
            .find(x => x.querySelector('[data-v="assets"]'));
          // 读 textContent 而不是 innerText：Dock 模式下侧栏那排二级项是收起的
          // （visibility:hidden，二级入口走浮卡），innerText 对不可见文字返回空串。
          // 这条断言要的是"两份名单的名称与顺序一字不差"，与画没画出来无关。
          return g ? [...g.querySelectorAll('.nav-sub .sub')].map(e => e.textContent.trim())
                   : null;
        })()""")
        check("页内工作区顺序与侧栏二级导航一字不差",
              chips_txt == nav_txt == ["资产总览", "资产创作", "文本提取"],
              f"页内={chips_txt} / 侧栏={nav_txt}")
        active = P.eval_js(cdp, "[...document.querySelectorAll('[data-sub]')]"
                                ".findIndex(e => e.classList.contains('blue'))")
        check("当前工作区高亮的是「文本提取」（下标 2）", active == 2, f"blue 下标={active}")

        # ── wsIndex 越界：钳回第一个工作区 ─────────────────────────────
        # 撤掉某个二级页之后旧地址仍可能被粘过来，钳不回就会渲染出一个
        # 高亮和内容对不上的页面（router.js:76 那道钳位）。
        go(cdp, f"{BASE}/#assets/9")
        wait_css(cdp, "#asset-count")
        time.sleep(0.8)
        check("越界的二级下标钳回第一个工作区",
              P.eval_js(cdp, "location.hash") == "#assets/0"
              and P.eval_js(cdp, "[...document.querySelectorAll('[data-sub]')]"
                                 ".findIndex(e => e.classList.contains('blue'))") == 0,
              f"hash={P.eval_js(cdp, 'location.hash')}")

        errors = P.eval_js(cdp, "(window.__fvErrors||[])")
        check("整轮没有 JS 异常", not errors, str(errors)[:220])
    finally:
        if chrome is not None:
            try:
                chrome.terminate()
            except Exception:
                pass
        H.stop(proc)

    passed = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    print(f"\n{passed}/{total} 通过")
    return 0 if passed == total else 1


# 变异清单：每条都在本机真跑过一遍（改一行 → 跑 → 看到指定的那条红 → 改回）。
# 不做这一步的"全绿"没有信息量：断言写错的绿与被测代码正确的绿长得一模一样。
MUTATIONS = """
asset-detail-ai.js 移除中文来源比较 → 迟到的 AI 译稿不覆盖新草稿 红
asset-detail-models.js 权重探测忽略实例 ID → 切换 ComfyUI 节点实例后权重列表随节点更新 红
asset-detail-generation.js 探测返回后才读取字段快照 → 保存并生成只确认 ComfyUI 探测前提交的字段 红
asset-detail-form.js 用当前值覆盖已提交字段快照 → 保存响应只确认已提交的字段 红
asset-detail-references.js 设封面后跳过刷新 → 更换参考图封面后页面与入库顺序一致 红
asset-detail-references.js 移除生成尺度卡后的 refresh() → 生成尺度卡后当前道具图库直接显示新卡 红
1. asset-detail.js  已有资产的参考图页签计数加一
     → 已填角色、空白角色的实际页签计数                   红
2. asset-detail-variants.js  道具快速新建的「备选方案」改为服饰类型
     → 道具快速新建只提供道具形态和备选方案               红
3. asset-triage.js:109  同名／别名那个三元改成写死 '同名'
     → 别名命中的候选在它自己那一行说「别名命中」            红
4. asset-triage.js:68   mergePlan 把 !(target.summary) 改成 target.summary
     → 合并前说清「会补」哪两格（目标两格都空）              红
5. asset-workspaces.js:14  WORKSPACES 把 library 与 studio 对调
     → 页内工作区顺序与侧栏二级导航一字不差                  红
6. asset-detail.js:302  删除确认钮去掉 ${a.ref_shot_count ? ' disabled' : ''}
     → 被引用时删除弹窗摆出引用数并禁用确认钮                红
7. asset-detail.js:329  去掉 setStudioTarget(cache.asset.id) 那一行
     → 详情页交棒到资产创作：工作区切过去且选中那一条资产    红
8. asset-triage.js:110  镜头也放进"可接受"那一支（去掉 kind !== 'shot'）
     → 镜头候选只给 Markdown 导出，不给接受／拒绝／合并钮    红
9. asset-detail-variants.js  快速新建形态不向 run 传入保存按钮
     → 快速新建保存时显示进行中态，成功后回显形态          红
10. asset-detail.js  移除全局资产的不可收回提示
     → 全局资产不给「升为全局」勾选框，并说明不能收回     红
11. asset-detail-generation.js  表情任务提交后提前删掉相同用途的旧图
     → 表情任务排队时旧表情和定妆照仍可用、入槽失败保留旧图并显示重试  红
12. asset-detail-generation.js  入槽请求省略 replace_purpose
     → 重试成功只替换同用途的图并撤下进度提示             红
13. asset-detail-variants.js  删除形态时忽略取消结果
     → 取消删除会关闭确认框并保留形态和图片               红
14. asset-detail-variants.js  删除形态成功后不刷新当前详情
     → 确认删除后停在形态页，清除所选形态和图片           红
15. asset-detail-variants.js  从队列指令里移除形态名称和变化草稿
     → 场景 AI 补全的队列快照保留形态名和草稿            红
16. asset-detail-variants.js  视角生图时把场景保留要求放回变化之前
     → 视角生图先送出 AI 的可见变化，再保留场景结构      红
17. asset-detail-models.js  默认道具设定集重新包含使用状态
     → 道具基础设定集默认三张                           红
18. asset-detail-generation.js  使用状态模板重新要求掀盖
     → 整套、主图和形态的使用状态提示词检查              红
19. asset-detail-generation.js  按主图补全时默认勾选使用状态
     → 从主图和形态补全时使用状态默认不勾选              红
20. assets.js  批图清单重新列入可选使用状态槽位
     → Codex 批图清单按基础槽位列出道具图片              红
21. assets.js  将可选使用状态计入基础槽、或改回原图链接
     → 道具基础图统计、总览列表首屏读取缩略图             红
22. asset-variant-delete.js  默认启用替换确认或隐藏搭配行
     → 形态删除弹窗展示受影响的分镜和搭配                  红
"""


if __name__ == "__main__":
    sys.exit(main())
