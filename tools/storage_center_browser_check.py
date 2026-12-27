"""隔离项目存储回归。所有清理、冲突和恢复仅使用本程序创建的测试文件。"""

import argparse
import hashlib
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from desktop_workspace_browser_check import bc, seed
from desktop_training_case import seed_training

SCRIPT = """
window.q = s=>document.querySelector(s);
window.qa = s=>[...document.querySelectorAll(s)];
window.set=(s,v)=>{let e=q(s);e.value=v;['input','change'].forEach(t=>e.dispatchEvent(new Event(t,{bubbles:true})))};
window.hit=s=>{let el=q(s);if(!el||el.disabled||!el.getClientRects().length)throw Error(s);el.click()};
window.calls=[];window.writes=[];window.forbidden=[];window.failPath='';
const baseFetch=window.fetch;
window.fetch=async function(u,options={}){
  const parsed=new URL(u.url||u,location), p=parsed.pathname;
  calls.push(parsed.pathname+parsed.search);
  if((options.method||'GET')!=='GET' && p.startsWith('/api/')){
    if(options.method!=='POST'||![`/api/workbench/${ctx.pid}/storage`,'/api/workbench/storage/clear-previews',
        `/api/workbench/downloads/parts/${ctx.receipt}`,'/api/system/gc-execute'].includes(p)){
      forbidden.push(p);throw Error('unexpected write '+p);
    }
    writes.push([p,JSON.parse(options.body||'{}')]);
  }
  if(failPath&&p.endsWith(failPath))return Response.json({detail:'读取模拟中断'},{status:503});
  return baseFetch.apply(this,arguments);
};
"""
SIZES = [
    (1440, 900),
    (1280, 800),
    (2560, 1440),
    (1024, 768),
    (820, 1180),
    (390, 844),
    (320, 568),
    (844, 390),
]
BASE = bc.mc.TMP


def setup_env(root):
    os.environ.update(
        FASTVIDEO_DOWNLOAD_DIR=str(root / "download"),
        FASTVIDEO_CHECKPOINTS=str(root / "base"),
        FASTVIDEO_LORA_DIR=str(root / "lora"),
    )
    for k in ["FV_TRAINING_SAMPLES", "FV_TEST_PROP_ATLAS"]:
        os.environ.pop(k, None)


def seed_storage(token, root):
    import config
    import managed_storage
    import jobfiles
    import model_parts
    from db import get_conn
    from repositories.jobs import jobs
    from repositories.content import assets

    assert config.DB_PATH.resolve().is_relative_to(root.resolve())
    assert jobfiles.JOBS_DIR.resolve().is_relative_to(root.resolve())
    pid, eid, rows = seed(token)
    ctx = seed_training(token, pid, eid, rows)
    other = bc.api(
        "/api/projects", token, "POST", dict(name="其他项目 · 请勿清理", art_style="2d")
    )["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    ctx.update(pid=pid, other=other)
    with get_conn() as db:
        db.execute("UPDATE project SET name=? WHERE id=?", ("潮汐异动 · 存储样例", pid))

    def sized(path, size):
        path.parent.mkdir(exist_ok=True, parents=True)
        with path.open("xb") as f:
            f.truncate(size)

    def file(project, name, mb, state="failed"):
        jid = jobs.create(
            dict(
                project_id=project,
                capability="video",
                kind="video_local",
                execution_mode="local",
                provider_code="mock",
                model_code="mock-1",
                created_by=bc.mc._admin_id(),
            )
        )["id"]
        path = jobfiles.ensure_dirs(jid)[1] / name
        sized(path, mb * 1024**2)
        os.utime(path, (1, 1))
        with get_conn() as db:
            db.execute("UPDATE job SET status=? WHERE id=?", (state, jid))
        return jid

    for n, (kind, name) in enumerate([("scene", "港口 · 夜雨"), ("prop", "怀表")]):
        aid = assets.create(pid, kind, name, "", "", [])["id"]
        ref = f"{aid}/cover.png"
        sized(config.FILES_DIR / ref, (n + 2) * 1024**2)
        with get_conn() as db:
            db.execute("UPDATE asset SET ref_images=? WHERE id=?", (json.dumps([ref]), aid))
    ctx["old"] = file(pid, "tmp-片头.wav", 1)
    ctx["pin"] = file(pid, "preview-海岸灯塔.png", 2)
    ctx["safe"] = file(pid, "港口终版.mp4", 38, "succeeded")
    ctx["abort"] = file(pid, "雨幕-合成中断.mp4", 84, "cancelled")
    ctx["stale"] = file(pid, "海边-旧稿.mp4", 45)
    ctx["sibling"] = file(other, "其他项目-合成中断.mp4", 62)
    ctx["draft"] = file(pid, "draft-沿海长镜头-第三次剪辑.mp4", 12)
    ctx["temp"] = file(pid, "tmp-海岸环境声.wav", 3)
    ctx["preview"] = file(pid, "preview-角色校对.png", 4)
    ctx["live"] = file(pid, "preview-正在生成的镜头.png", 6, "running")
    ctx["large"] = file(
        pid,
        "draft-暴雨夜的长堤与远处的灯塔-横移-候选镜头-20261226-首次剪辑-中文长文件名测试.mp4",
        32,
    )
    endpoint = f"/api/workbench/{pid}/storage"
    snapshot = bc.api(endpoint, token)
    for label, action in [("old", "isolate"), ("pin", "pin")]:
        r = next(row for row in snapshot["items"] if row["job"] == ctx[label])
        bc.api(
            endpoint,
            token,
            "POST",
            dict(action=action, job=r["job"], name=r["name"], proof=r["proof"]),
        )
    for folder, name, mb in [
        ("base", ctx["checkpoint"], 3072),
        ("base", "sd_xl_base_1.0.safetensors", 2200),
        ("lora", "studio-100.safetensors", 216),
        ("lora", "studio-0.safetensors", 285),
        ("lora", "服饰/长衫.safetensors", 144),
    ]:
        sized(root / folder / name, mb * 1024**2)
    blob = b"test" * 1024**2
    with patch.object(managed_storage, "occupied", return_value=True):
        receipt = model_parts.receive(
            "coast-model.safetensors", hashlib.sha256(blob).hexdigest(), [blob]
        )
    ctx["receipt"] = receipt["id"]
    sized(root / "download" / "unfinished.part", 18)
    return ctx


def visit(c, key):
    c.cmd("Page.navigate", url=bc.BASE + f"/?store={key}#models/5")
    assert bc.wait_for(
        c,
        f"location.search==='?store={key}' && window.q && q('[data-op=scan]') && !q('#wb-note')?.textContent",
        timeout=12,
    ), c.eval("document.body.innerText.slice(0,240)")


def snapshots(c, out, old):
    js = c.eval
    if old:
        assert bc.wait_for(c, "!!q('#mc-gc-cleaner')")
        js("hit('[data-op=scan]')")
        assert bc.wait_for(c, "!!q('#wb-parts [data-op=remove]')", timeout=12)
    else:
        assert bc.wait_for(c, "!!q('[data-storage-ready]')")
    for width, height in SIZES:
        bc.viewport(c, width, height)
        theme = "night" if width in [1280, 390, 844] else "day"
        for _ in range(3):
            if js("document.documentElement.dataset.theme") == theme:
                break
            js("hit('.topbar [data-theme-toggle]')")
        assert bc.wait_for(c, f"document.documentElement.dataset.theme==='{theme}'")
        for name, tab, anchor in [
            ("项目", "files", "#wb-panel"),
            ("缓存", "cache", "#wb-parts"),
            ("废片", "gc", "#mc-gc-cleaner"),
            ("恢复", "archive", ".ops-files:nth-child(2)"),
            *([] if old else [("权重", "weights", "[data-weights]")]),
        ]:
            if not old:
                js(f"hit('[data-storage-tab={tab}]')")
                if tab == "cache" and not js("q('[data-op=remove]')!==null"):
                    js("hit('[data-op=scan]')")
                if tab == "weights":
                    assert bc.wait_for(c, "!!q(\x27[data-op=version]\x27)", timeout=10)
                if tab == "gc":
                    assert bc.wait_for(c, "!!q('#mc-gc-cleaner [data-gc-job]')", timeout=10)
                if tab == "cache":
                    assert bc.wait_for(c, "!!q('[data-op=remove]')", timeout=12)
            js("window.scrollTo({top:0,behavior:'instant'})")
            if old:
                js("q('.wb-list').scrollTop=0")
            if old and tab != "files":
                js(
                    "q("
                    + json.dumps(anchor)
                    + ").scrollIntoView({block:'center',behavior:'instant'})"
                )
            elif not old and (height < 700 or tab != "files" and width <= 860):
                js("q('[data-storage-tabs]').scrollIntoView({block:'start',behavior:'instant'})")
            bc.capture(c, out, f"{name}-{width}", delay=210)
            metrics = js("""(()=>{let y=s=>{const e=q(s);return e?.getClientRects().length?Math.round(e.getBoundingClientRect().bottom+scrollY):null};
            return [document.documentElement.scrollWidth-innerWidth,y('[data-op=isolate]'),y('[data-op=restore]'),y('[data-storage-tab=archive]'),qa('[data-gc-job]:checked').length]})()""")
            print(name, width, metrics, flush=True)
            assert old or metrics[0] <= 1, (name, width, metrics)
            if not old:
                selector = {
                    "gc": "[data-gc-job]",
                    "cache": "[data-op=remove]",
                    "files": "[data-op=isolate]",
                    "weights": "[data-op=version]",
                    "archive": "[data-op=restore]",
                }[tab]
                js(
                    "q("
                    + json.dumps(selector)
                    + ").scrollIntoView({block:'center',behavior:'instant'})"
                )
                hit = js(
                    """(sel=>{let el=q(sel),r=el.getBoundingClientRect(), top=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                    return [el.contains(top),Math.round(r.y),Math.round(r.height),top?.outerHTML.slice(0,128)]})("""
                    + json.dumps(selector)
                    + ")"
                )
                assert hit[0], (name, width, hit)
                if width <= 820 and tab != "gc":
                    assert hit[2] >= 40, (name, width, hit)
                if tab == "gc":
                    js("hit('[data-gc-job]'); hit('#gc-exec-btn')")
                    assert bc.wait_for(
                        c,
                        "!q('.ui-confirm').hidden && !!q('[data-d-ok]') && document.documentElement.scrollWidth<=innerWidth+1",
                    )
                    js("hit('[data-d-cancel]'); hit('[data-gc-job]')")
                    assert js("q('#gc-exec-btn').disabled")
    assert not js("window.__errs.length || forbidden.length || writes.length")


MUTATIONS = [
    ("storage-list.js", "const PAGE=24;", "const PAGE=240;", "分页上限"),
    ("storage.js", "references.disabled=true;", "references.disabled=false;", "失败撤下参考图容量与隔离规则"),
    ("storage.js", "references.disabled=false;", "references.disabled=true;", "盘点恢复参考图及规则"),
    (
        "storage.js",
        "if(key==='weights')models.show();",
        "models.show();",
        "初次加载不盘点权重或分片",
    ),
    (
        "storage.js",
        "r.recoverable?'':' disabled'",
        "!r.recoverable?'':' disabled'",
        "可恢复项可操作",
    ),
    ("storage-gc.js", '废片" data-gc-job="', '废片" checked data-gc-job="', "删除默认零选择"),
    ("storage-gc.js", "scope.value==='project'?pid:undefined", "undefined", "废片限定当前项目"),
    (
        "storage-gc.js",
        "for(const box of boxes())box.checked=false",
        "for(const box of boxes())box.checked=true",
        "离开清单清除选择",
    ),
    ("storage-gc.js", "leave(){for(", "leave(){if(busy)return;for(", "取消即切区撤销选择"),
    ("storage-gc.js", "n+r.file_count", "n+8", "确认清单真实文件数"),
    ("storage-models.js", "!item.reason&&item.proof", "true", "未核验分片不能删除"),
    (
        "storage-models.js",
        'data-point-id="${v.id}-${v.checkpoint_step}',
        'data-point-id="${v.id}-500',
        "权重匹配项目版本",
    ),
]


def mutations(c, front, ctx, token):
    for n, (file, needle, bad, label) in enumerate(MUTATIONS):
        path = front / "js/views/models" / file
        original = path.read_text()
        assert original.count(needle) == 1, needle
        try:
            path.write_text(original.replace(needle, bad))
            visit(c, "mutation" + str(n))
            exercise(c, ctx, token, None, negative=True)
        except AssertionError as e:
            if not e.args or e.args[0][0] != label:
                raise
            print("精确拦截", label, flush=True)
        else:
            raise AssertionError("漏检 " + label)
        finally:
            path.write_text(original)


def exercise(c, d, token, out, negative=False):
    import jobfiles
    from config import FILES_DIR

    js = c.eval

    def check(label, expr, secs=5):
        if bc.wait_for(
            c, "!q('#wb-panel[aria-busy=true]') && Boolean(" + expr + ")", timeout=secs
        ) is not True:
            raise AssertionError(
                (
                    label,
                    expr,
                    js(
                        "[location.hash,document.body.innerText.slice(-650),window.__errs,forbidden,writes,calls.slice(-4)]"
                    ),
                )
            )
        if not negative:
            print("通过", label, flush=True)

    def click(selector):
        js("hit(" + json.dumps(selector) + ")")

    def tab(key):
        click("[data-storage-tab=" + key + "]")

    def card(key, op):
        return f'[data-output="{d[key]}"] [data-op={op}]'

    def gc(key):
        return f'[data-gc-job="{d[key]}"]'

    def snap(label):
        if out:
            bc.capture(c, out, label)

    def fresh(key):
        check("换页前无越界请求或脚本异常", "!forbidden.length&&!window.__errs.length")
        visit(c, key)
        check("独立重载完成", "!!q('[data-storage-ready]')", 12)

    ok = ".ui-confirm:not([hidden]) [data-d-ok]"
    cancel = ".ui-confirm:not([hidden]) [data-d-cancel]"
    check(
        "项目与磁盘就绪",
        "q('[data-storage-ready]') && q('[data-space] [role=meter]') && q('[data-files]').textContent.includes('MiB')",
        12,
    )
    check(
        "初次加载不盘点权重或分片",
        "!calls.some(p=>/weights=true|gc-preview|downloads\\/parts/.test(p))",
        0.4,
    )
    js("window.failPath='/storage';hit('[data-op=refresh]')")
    check(
        "断网后旧清单不可操作",
        "q('[data-read]').textContent.includes('读取失败') && q('[data-files-list]').hidden && q('[role=meter]') && !q('[data-op=refresh]').disabled",
    )
    check("失败撤下参考图容量与隔离规则", """q('[data-op=references]').disabled
        && q('[data-op=references]').textContent==='资产参考图' && !q('[data-days]').textContent
        && q('[data-files]').textContent==='—' && !writes.length""", 1)
    snap("文件盘点失败")
    js("window.failPath='';hit('[data-op=refresh]')")
    check("盘点恢复参考图及规则", """!q('[data-op=references]').disabled
        && q('[data-op=references]').textContent.includes('·') && q('[data-days]').textContent.includes('临时')
        && !q('[data-files-list]').hidden && !q('[data-op=refresh]').disabled""", 12)
    check("分页上限", "qa('[data-files-list] .sg-row').length===24", 0.4)
    click("[data-files-list] [data-sg-next]")
    check("分页换页", "q('[data-files-list] [data-sg-total]').textContent.includes('25–')")
    js("set('[data-files-list] [data-sg-filter]','eligible')")
    check(
        "只列可隔离项",
        "qa('[data-files-list] .sg-row').length===4 && qa('[data-op=isolate]').length===4",
    )
    js("set('[data-files-list] [data-sg-sort]','size')")
    check("按空间排序", "q('[data-files-list] .sg-row').dataset.output==ctx.large")
    js("set('[data-files-list] [data-sg-query]','环境声')")
    check(
        "筛选保留源作业",
        "qa('[data-files-list] .sg-row').length===1 && q('[data-files-list] .sg-row').dataset.output==ctx.temp",
    )
    click("[data-files-list] [data-sg-reset]")
    tab("archive")
    check(
        "可恢复项可操作",
        "q('[data-op=restore]:enabled') && q('[data-archive]').textContent==='1.0 MiB'",
        0.4,
    )
    tab("gc")
    check("预览已到达", "!!q('[data-gc-job]')", 10)
    check(
        "删除默认零选择", "!qa('[data-gc-job]:checked').length && q('#gc-exec-btn').disabled", 0.4
    )
    check(
        "废片限定当前项目",
        f"""q('[data-gc-scope]').value==='project' && !q('{gc("sibling")}') && !q('{gc("pin")}') && !q('{gc("old")}') && !q('{gc("safe")}') && !q('{gc("live")}')""",
        0.4,
    )
    click("[data-gc-page]")
    check("只选本页", "qa('[data-gc-job]:checked').length===6 && !q('#gc-exec-btn').disabled")
    tab("files")
    tab("gc")
    check(
        "离开清单清除选择", "q('#gc-exec-btn').disabled && !qa('[data-gc-job]:checked').length", 0.4
    )
    js("set('[data-gc-scope]','all')")
    check("明确切换所有项目", f"""q('{gc("sibling")}') && q('#gc-exec-btn').disabled""")
    click(gc("sibling"))
    js("set('[data-gc-scope]','project')")
    check(
        "换范围撤销选择",
        f"""q('{gc("stale")}') && !q('{gc("sibling")}') && q('#gc-exec-btn').disabled""",
    )
    click(gc("stale"))
    js("set('#mc-gc-cleaner [data-sg-filter]','cancelled')")
    check(
        "筛选不暗中保留",
        f"""q('#gc-exec-btn').disabled && !q('{gc("stale")}') && q('{gc("abort")}')""",
    )
    click(gc("abort"))
    click("#gc-exec-btn")
    check(
        "确认清单真实文件数",
        """q('.ui-confirm:not([hidden]) [data-d-body]')?.innerText.includes('1 条作业 · 1 个文件 · 84.0 MiB') && q('[data-d-body]').innerText.includes('无法恢复')""",
        0.6,
    )
    snap("永久删除确认")
    # 两次点击必须在同一事件循环内完成，复现确认 Promise 的回调晚于切区。
    js("hit('[data-d-cancel]');hit('[data-storage-tab=cache]')")
    check("取消后无写入", "!writes.length && !q('.ui-confirm:not([hidden])')")
    check(
        "取消即切区撤销选择",
        "q('[data-storage-tab=cache]').getAttribute('aria-pressed')==='true' && !qa('[data-gc-job]:checked').length && q('#gc-exec-btn').disabled",
        0.6,
    )
    click("[data-op=scan]")
    check("分片预览完成", "!!q('[data-op=remove]')", 12)
    check(
        "未核验分片不能删除",
        "qa('[data-op=remove]').length===1 && q('#wb-parts').textContent.includes('unfinished.part')",
        0.4,
    )
    tab("weights")
    check("按需盘点", "qa('[data-weights] .sg-row').length===6", 10)
    check(
        "权重匹配项目版本",
        f"""!!q('[data-point-id="{d["jid"]}-100"]') && qa('[data-op=version]').length===2 && !q('[data-weights] [data-op=remove]')""",
        0.4,
    )
    check("检查阶段无意外写入", "!writes.length && !forbidden.length && !window.__errs.length")
    if negative:
        return
    snap("模型权重")
    js("set('[data-weights] [data-sg-filter]','match')")
    check("只看同名版本", "qa('[data-weights] .sg-row').length===2")
    click(f'[data-point-id="{d["jid"]}-100"]')
    check(
        "训练版本精确定位",
        f"""!!q('[data-point="{d["jid"]}-100"][data-located] details[open]')""",
        12,
    )
    snap("训练版本")
    fresh("library")
    tab("weights")
    click("[data-sg-panel=weights] [data-op=repo]")
    check(
        "模型仓库展开项目版本",
        "q('[data-lora-list]')?.getAttribute('aria-expanded')==='true'&&qa('[data-version]').length===3",
        12,
    )
    snap("项目版本库")
    fresh("assets")
    click("[data-op=references]")
    check(
        "资产引用按来源聚合",
        "!!q('[data-op=asset]')&&q('[data-files-list]').innerText.includes('怀表')",
    )
    snap("资产引用")
    click(f'[data-op=asset][data-asset="{d["aid"]}"]')
    check(
        "资产中心对应参考图",
        "location.hash.endsWith('/a'+ctx.aid)&&q('[data-ad-panel=refs]')?.getClientRects().length",
        12,
    )
    snap("参考图详情")
    fresh("job")
    click(card("draft", "job"))
    check("作业抽屉定位", "q('#gen-drawer-title')?.innerText==='作业 #'+ctx.draft", 12)
    snap("作业来源")
    fresh("monitor")
    tab("archive")
    click("[data-op=monitor]")
    check("运行监控标明来处", "q('[data-run-link=back]')?.textContent==='返回存储管理'", 12)
    snap("监控往返")
    click("[data-run-link=back]")
    check(
        "返回隔离区",
        "q('[data-storage-tab=archive]')?.getAttribute('aria-pressed')==='true'&&q('[data-op=restore]')",
        10,
    )
    fresh("writes")
    check("只读初态", "!writes.length")
    js("window.failPath='/storage';hit('[data-op=refresh]')")
    check(
        "断网后旧清单不可操作",
        "q('[data-read]').textContent.includes('读取失败') && q('[data-files-list]').hidden && q('[role=meter]') && !q('[data-op=refresh]').disabled",
    )
    js("window.failPath='';hit('[data-op=refresh]')")
    check("重读恢复", "!q('[data-files-list]').hidden && !q('[data-op=refresh]').disabled", 12)
    tab("gc")
    check("首次预览", f"""!!q('{gc("draft")}')""")
    tab("files")
    js("set('[data-files-list] [data-sg-query]','长镜头')")
    click(card("draft", "pin"))
    check(
        "过滤后保留准确文件",
        f"""q('{card("draft", "unpin")}') && !q('[data-files-list]').hidden && writes.length===1 && writes[0][1].job===ctx.draft && writes[0][1].proof.every(x=>typeof x==='string')""",
        10,
    )
    tab("gc")
    check("手动保留立即排除废片", f"""q('{gc("temp")}') && !q('{gc("draft")}')""")
    tab("files")
    click(card("draft", "unpin"))
    click(ok)
    check(
        "解除保留后仍有文件",
        f"""q('{card("draft", "isolate")}') && !q('[data-files-list]').hidden""",
        10,
    )
    click("[data-files-list] [data-sg-reset]")
    original = jobfiles.job_dir(d["temp"]) / "outputs" / "tmp-海岸环境声.wav"
    assert original.resolve().is_relative_to(BASE.resolve()) and original.exists()
    digest = hashlib.sha256(original.read_bytes()).hexdigest()
    click(card("temp", "isolate"))
    click(cancel)
    check("取消隔离不发请求", "writes.length===2")
    assert original.exists()
    click(card("temp", "isolate"))
    click(ok)
    check(
        "隔离从项目移除",
        f"""!q('{card("temp", "isolate")}') && !q('[data-files-list]').hidden && q('[data-archive]').textContent==='4.0 MiB'""",
        12,
    )
    assert not original.exists()
    tab("archive")
    with original.open("xb") as f:
        f.write(b"new occupant")
    click(card("temp", "restore"))
    click(ok)
    check(
        "恢复时发现同名，拒绝覆盖",
        f"""q('{card("temp", "restore")}')?.disabled && !q('[data-archive-list]').hidden && q('[data-archive-list]').innerText.includes('不覆盖')""",
        12,
    )
    assert original.read_bytes() == b"new occupant"
    snap("同名冲突")
    original.unlink()
    click("[data-op=refresh]")
    check(
        "解除冲突后可恢复",
        f"""q('{card("temp", "restore")}:enabled') && !q('[data-archive-list]').hidden""",
        12,
    )
    click(card("temp", "restore"))
    click(ok)
    check(
        "恢复后自动保留",
        f"""q('{card("temp", "unpin")}') && !q('[data-archive-list]').hidden && q('#wb-note').textContent.includes('自动保留')""",
        12,
    )
    assert hashlib.sha256(original.read_bytes()).hexdigest() == digest
    click("[data-op=recent]")
    check(
        "跳到已保留清单",
        "q('[data-sg-filter]').value==='pin' && q('[data-files-list]').innerText.includes('环境声')",
    )
    snap("恢复完成")
    tab("gc")
    check("清理排除刚恢复的文件", f"""q('{gc("stale")}') && !q('{gc("temp")}')""")
    stale = jobfiles.job_dir(d["stale"]) / "outputs" / "海边-旧稿.mp4"
    sibling = jobfiles.job_dir(d["sibling"]) / "outputs" / "其他项目-合成中断.mp4"
    assert stale.resolve().is_relative_to(BASE.resolve())
    click(gc("stale"))
    click("#gc-exec-btn")
    stale.write_bytes(b"changed after preview")
    click(ok)
    check(
        "旧预览跳过，解除所有选中",
        f"""q('[data-gc-note]').textContent.includes('跳过') && q('{gc("stale")}') && q('#gc-exec-btn').disabled && !q('#gc-scan-btn').disabled""",
        12,
    )
    assert stale.read_bytes() == b"changed after preview"
    snap("过期预览")
    click(gc("stale"))
    click("#gc-exec-btn")
    click(ok)
    check(
        "新预览只删除选中文件",
        f"""q('[data-gc-note]').textContent.includes('已删除 1 个文件') && q('{gc("draft")}') && !q('{gc("stale")}') && q('#gc-exec-btn').disabled""",
        12,
    )
    check(
        "发送范围和唯一摘要",
        """writes.filter(x=>x[0].endsWith('/gc-execute')).length===2 && writes.slice(-2).every(([,b])=>b.project_id===ctx.pid && b.job_ids.length===1 && b.job_ids[0]===ctx.stale && b.proofs[ctx.stale].length===64)""",
    )
    assert not stale.exists() and sibling.exists() and original.exists()
    tab("cache")
    ref = FILES_DIR / str(d["aid"]) / "ref0.png"
    source = ref.read_bytes()
    js("fetch('/files/'+ctx.aid+'/ref0.png?thumb=true').then(r=>r.blob()).then(()=>true)")
    check("等待清理后的空间刷新", "!q('[data-op=refresh]').disabled")
    click("[data-op=refresh]")
    check("预热缩略图", "!q('[data-op=clear]').disabled && !q('[data-op=refresh]').disabled", 12)
    click("[data-op=clear]")
    click(ok)
    check(
        "清内存、保留源图",
        "q('[data-sg-memory]').textContent.startsWith('0 /') && q('[data-op=clear]').disabled",
    )
    assert ref.read_bytes() == source
    weight = BASE / "download" / "coast-model.safetensors"
    chunk = BASE / "download" / d["receipt"] / "0.chunk"
    untouched = BASE / "download" / "unfinished.part"
    assert chunk.exists()
    saved = weight.read_bytes()
    click("[data-op=scan]")
    check("分片核验可用", "q('[data-op=remove]') && !q('[data-op=scan]').disabled", 12)
    click("[data-op=remove]")
    click(cancel)
    assert chunk.exists() and weight.read_bytes() == saved
    click("[data-op=remove]")
    click(ok)
    check(
        "只清已核验分片",
        "!q('[data-op=remove]') && !q('#wb-parts').hidden && q('#wb-note').textContent.includes('已移除分片')",
        12,
    )
    assert not chunk.exists() and untouched.exists() and weight.read_bytes() == saved
    check(
        "清理完成，无越界请求与脚本异常",
        "!forbidden.length && !window.__errs.length && writes.length===9",
    )
    print("隔离样本真实文件、冲突占位、引用原图、完整权重和其他项目校验通过")


def main(args):
    setup_env(BASE)
    with tempfile.TemporaryDirectory(prefix="fv-storage-") as tmp:
        front = args.before
        if args.before and args.mutations:
            raise ValueError("基线与故障注入须分开运行")
        if args.mutations:
            front = Path(tmp) / "web"
            shutil.copytree(bc.mc.H.FRONTEND, front)
        with bc.isolated_browser(SCRIPT, frontend=front) as (c, token), closing(c.s):
            ctx = seed_storage(token, BASE)
            c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
            c.cmd("Network.setCacheDisabled", cacheDisabled=True)
            c.cmd(
                "Page.addScriptToEvaluateOnNewDocument",
                source="window.ctx=" + json.dumps(ctx) + ";",
            )
            bc.viewport(c, 1440, 900)
            if args.mutations:
                mutations(c, front, ctx, token)
            visit(c, "start")
            if args.screenshots:
                snapshots(c, args.screenshots, bool(args.before))
            if not args.before:
                bc.viewport(c, 1440, 900)
                visit(c, "normal")
                exercise(c, ctx, token, args.screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--mutations", action="store_true")
    main(parser.parse_args())
