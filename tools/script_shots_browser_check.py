"""剧本候选核对、入镜与跨页联动。隔离 Chromium、临时空库、离线拆解，无生成请求。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import asset_extraction_browser_check as desk
import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    desk.RECORD
    + """
const beforeShotFetch = window.fetch;
window.fetch = async (input, options) => {
 const p = new URL(input.url || input, location.href).pathname;
 const res = await beforeShotFetch(input, options);
 if (p.endsWith('/import-shots') && res.ok && window.dropReceipt) {
   window.dropReceipt=false;
   throw new TypeError('模拟写入后丢失回执');
 }
 if (p.endsWith('/import-shots') && res.ok && window.dropRefresh) {
   window.offline=p.replace('/import-shots','/items');
 }
 return res;
};
window.writes=()=>sent.filter(([p])=>p.endsWith('/import-shots'));
"""
)
FRAMES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (820, 1180, "night"),
    (390, 844, "day"),
    (320, 568, "night"),
]


def seed(token):
    import services

    pid = bc.api("/api/projects", token, "POST", {"name": "雾港 · 回声"})["id"]
    for title in ["潮汐异动", "海上来信"]:
        bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": title})
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": 1})
    lines = [
        "船尾荡开第一道水纹，雾里的灯塔忽明忽暗。",
        "岑听澜提起青铜灯，走上望潮台。",
        "岑听澜：是谁敲响了潮钟？",
        "灯芯亮起，一封纸信从海里倒飞上岸。",
    ]
    source = "第一场 · 望潮台 / 外景 / 黎明\n" + "\n".join(lines)
    raw = {
        "characters": [{"name": "岑听澜", "evidence": lines[1]}],
        "props": [{"name": "青铜灯", "evidence": lines[1]}],
        "scenes": [{"name": "望潮台", "evidence": lines[1]}],
        "shots": [
            {
                "index": 3,
                "summary": "听澜停步，望向钟楼",
                "evidence": lines[2],
                "shot_size": "近景",
                "camera_move": "缓推",
                "duration_hint": 4,
                "dialogue": [lines[2]],
                "asset_refs": ["岑听澜"],
            },
            {
                "index": 1,
                "summary": "雾港初醒",
                "evidence": lines[0],
                "duration_hint": 2.5,
                "shot_size": "远景",
                "camera_move": "固定",
            },
            {
                "index": 2,
                "summary": "提灯登台",
                "evidence": lines[1],
                "duration_hint": 3,
                "scene": "望潮台",
                "shot_size": "中景",
                "camera_move": "跟拍",
                "asset_refs": ["岑听澜", "青铜灯"],
            },
            {
                "index": 4,
                "summary": "纸信倒飞上岸",
                "evidence": lines[3],
                "duration_hint": 6,
                "shot_size": "特写",
                "camera_move": "横移",
            },
        ],
    }
    for i, ep in enumerate([1, None], 1):
        if ep is None:
            raw["props"].append({"name": "潮钟", "evidence": lines[2]})
        doc = services.create_document(
            pid, ep, "script", "潮钟响起" if ep else "共用 · 灯塔往事", source, "验收"
        )
        result = bc.api(
            f"/api/projects/{pid}/extract/import",
            token,
            "POST",
            dict(
                doc_id=doc["row"]["id"],
                base_version=doc["version"],
                raw=json.dumps(raw, ensure_ascii=False),
            ),
        )
        assert result["id"] == result["doc_id"] == i
    services.create_document(pid, 2, "script", "另一份本集剧本", "旧版稿件，不是本次导入来源。", "验收")
    bc.api(
        "/api/episodes/1/shots",
        token,
        "POST",
        dict(summary="雾港初醒", prompt="雾港初醒", duration=2.5, asset_ids=[]),
    )


def exercise(frontend=None, shots=None, old=False):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        seed(token)
        js = c.eval
        generation = 0

        def test(name, cond, timeout=6):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.href,document.readyState,document.body?.dataset.view,innerWidth,window.__errs,
                               window.q?.('#ex-modal:not([hidden])')?.innerText.slice(0,500),
                               window.q?.('#view-root')?.innerText.slice(0,160),performance.getEntriesByType('resource').slice(-5).map(e=>e.name)]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(sel):
            assert bc.wait_for(c, f"visible(q({json.dumps(sel)}))") is True, (
                sel,
                js("[location.hash,__errs,q('#ex-modal')?.innerText.slice(0,240)]"),
            )
            js(f"q({json.dumps(sel)}).click()")

        def visit(doc=1):
            # 唯一 URL 触发整页导航。不要在应用启动期间再强刷一次，与首轮加载争用资源。
            nonlocal generation
            if generation:
                assert js(
                    "!__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.endsWith('/extract/runs'))"
                ), js("[__errs,sent]")
            generation += 1
            c.cmd("Page.navigate", url=f"{bc.BASE}/?shots={generation}#writing/1/a{doc}")
            test(
                f"载入剧本 #{doc}",
                f"""document.readyState==='complete' && document.body?.dataset.view==='writing'
                 && location.hash==='#writing/1/a{doc}' && window.q && visible(q('#doc-extract'))
                 && q('#doc-text')?.dataset.focusKey==='{doc}'""",
            )
            if not old:
                if js("q('#np-notes')?.hidden"):
                    click("[data-np-notes]")
                test("从资料面板查看同稿候选", "visible(q('[data-script-shots]'))")

        def open_board():
            if js("q('#np-notes')?.hidden"):
                click("[data-np-notes]")
            click("[data-script-shots]")
            test(
                "同版直达分镜候选",
                "visible(q('#ss-query')) && visible(q('#ex-import-shots')) && q('[data-ex-kind=shot]').getAttribute('aria-pressed')==='true'",
            )

        def capture(name):
            bc.capture(c, shots, ("分镜-改前-" if old else "分镜-改后-") + str(name), delay=150)

        bc.viewport(c, 1440, 900)
        visit()
        if old:
            click("#doc-extract")
            click("#ex-resume")
            click("[data-ex-kind=shot]")
            for w, h, theme in FRAMES:
                lib.size(c, w, h, theme)
                capture(w)
            return
        open_board()
        test(
            "与服务端导入顺序一致",
            """qa('.ss-row strong').map(el=>el.textContent).join('/')==='雾港初醒/提灯登台/听澜停步，望向钟楼/纸信倒飞上岸'
             && qa('.ss-row')[1].querySelector('.ex-quote').textContent.includes('岑听澜提起青铜灯')""",
        )
        test(
            "准确时长与默认选择",
            """q('#ex-shot-count').textContent.includes('15.5 秒') && !q('#ex-dialogue').checked &&
             !q('.ex-asset-chk:checked') && !gets.some(p=>p.endsWith('/extract/options'))""",
        )
        for w, h, theme in FRAMES:
            lib.size(c, w, h, theme)
            test(
                f"{w} · 候选与底栏不裁切",
                """['#ex-actions','#ex-body','.ss-board','.ss-destination','.ex-list'].every(s=>q(s).scrollWidth<=q(s).clientWidth+1)
              && qa('#ex-actions .btn').every(b=>{const r=b.getBoundingClientRect();return r.left>=0 && r.right<=innerWidth && r.bottom<=innerHeight})""",
            )
            capture(w)
        lib.tap(c, "#ex-shot-none")
        test(
            "全不选禁止导入",
            "q('#ex-import-shots').disabled && !q('.ex-shot-chk:checked') && q('#ex-dialogue').disabled",
        )
        lib.tap(c, "#ex-shot-all")
        test(
            "恢复全选后可导入",
            "visible(q('#ex-import-shots')) && qa('.ex-shot-chk:checked').length===4",
        )
        lib.tap(c, "[data-ss-list]")
        test(
            "小屏跳过设置直达镜头",
            "q('.ss-candidates')===document.activeElement && q('.ss-row').getBoundingClientRect().top < q('#ex-actions').getBoundingClientRect().top",
        )
        lib.type_text(c, "#ss-query", "潮钟")
        test(
            "搜索不丢勾选且提示隐藏项",
            """qa('.ss-row:not([hidden])').length===1 &&
             q('.ss-row:not([hidden]) .ss-no').textContent==='03' && q('[data-ss-found]').textContent.includes('另有 3 镜已选')""",
        )
        lib.tap(c, ".ss-row:not([hidden]) input")
        test(
            "取消有对白的镜头同步更新时长和台词",
            "q('#ex-dialogue').disabled && q('#ex-shot-count').textContent.includes('11.5 秒')",
        )
        lib.size(c, 1440, 900, "day")
        click("#ex-close")
        open_board()
        js("window.hold='/api/extract/runs/1/items'; q('#ex-import-shots').click()")
        test("提交之前可取消", "window.resumeWrite && visible(q('#ex-close'))")
        click("#ex-close")
        js("resumeWrite()")
        test("取消核对不写入", "window.doneHeld && q('#ex-modal').hidden && !writes().length")
        js("hold='';window.resumeWrite=null")
        open_board()
        click("#ex-batch-assets summary")
        click("#ex-asset-all")
        click("#ex-dialogue")
        click("[data-ex-kind=character]")
        click("[data-ex-kind=shot]")
        test(
            "跨分类保留资产与对白",
            "visible(q('#ex-import-shots')) && q('#ex-dialogue').checked && qa('.ex-asset-chk:checked').length===3",
        )
        capture("关联")
        js(
            "window.hold='/api/extract/runs/1/import-shots'; q('#ex-import-shots').click();q('#ex-import-shots').click()"
        )
        test(
            "写入中禁止重投",
            "window.resumeWrite && writes().length===1 && q('#ex-import-shots').disabled && q('#ex-actions').inert",
        )
        js("q('#ex-close').click(); resumeWrite()")
        test(
            "写入回执区分新建与跳过",
            """visible(q('#ex-goto-shots')) && q('#ex-import-note')?.textContent.includes('已导入 3 镜，跳过 1 镜')
          && qa('[data-ss-shot]').length===3 && qa('[data-ss-asset]').length===3 && writes().length===1""",
        )
        test(
            "已跳过的镜头不再自动选中",
            "!q('.ex-shot-chk:checked') && q('#ex-import-shots').disabled",
        )
        test(
            "回执中的名称逐项对应",
            """q('[data-ss-shot="2"] span').innerText==='提灯登台' && q('[data-ss-shot="3"] span').innerText.includes('听澜停步')
             && q('[data-ss-asset="1"] span').innerText==='岑听澜'""",
        )
        rows = bc.api("/api/episodes/1/shots", token)
        clips = bc.api("/api/projects/1/audio-clips", token)
        assert [r["summary"] for r in rows] == [
            "雾港初醒",
            "提灯登台",
            "听澜停步，望向钟楼",
            "纸信倒飞上岸",
        ]
        assert (
            len(rows[1]["asset_ids"]) == 3
            and len(clips) == 1
            and clips[0]["shot_id"] == rows[2]["id"]
            and clips[0]["job_id"] is None
        )
        capture("回执")
        destination = rows[2]["id"]
        click(f'[data-ss-shot="{destination}"]')
        test(
            "从回执精确进入对应镜头",
            f"location.hash==='#shot/0/a{destination}' && document.body.dataset.view==='shot' && q('#view-root').innerText.includes('听澜停步')",
        )
        visit(2)
        open_board()
        click("#ex-check-batch")
        test(
            "校对资产定位到本稿而非其他批次",
            "location.hash==='#assets/2' && q('#xc-run')?.value==='2' && q('#as-items').innerText.includes('青铜灯')",
        )
        visit(2)
        open_board()
        js("q('#ex-shot-ep').value='new';q('#ex-shot-ep').dispatchEvent(new Event('change'))")
        mirror = "/api/extract/runs/2"
        other = bc.api(mirror + "/items", token)
        taken = next(
            item["id"] for item in other if item["kind"] == "shot" and item["payload"]["index"] == 2
        )
        bc.api(mirror + "/import-shots", token, "POST", dict(episode_id=2, item_ids=[taken]))
        click("#ex-import-shots")
        test(
            "其他窗口已处理的候选不能重导或新建空集",
            """!writes().length && !sent.some(([p])=>p.endsWith('/episodes')) &&
          q('#ex-body .modal-err')?.textContent.includes('所选候选已变化') && qa('.ex-shot-chk').length===3""",
        )
        js("q('#ex-shot-ep').value='2';q('#ex-shot-ep').dispatchEvent(new Event('change'))")
        click("#ex-shot-none")
        click(".ss-row:nth-child(3) input")
        click("#ex-batch-assets summary")
        js(
            "qa('.ex-asset-options label').find(el=>el.textContent.includes('潮钟')).querySelector('input').click()"
        )
        click("#ex-import-shots")
        click('[data-ss-asset="4"]')
        test(
            "共用剧本导入后定位到本次新增道具",
            "location.hash==='#assets/0/a4' && q('#ad-name')?.value==='潮钟' && q('#cur-episode').innerText==='第 2 集'",
        )
        visit(2)
        # 保留作者在该集的旧搜索，验证导入回执不会清空筛选或定位到旧稿。
        js("""(async()=>{const {gotoEntry}=await import('/js/goto.js');
            gotoEntry({module:'writing',sub:2})})()""")
        test("先前浏览的分镜表", "visible(q('#prep-query')) && q('#cur-episode').innerText==='第 2 集'")
        js("q('#prep-query').value='#1';q('#prep-query').dispatchEvent(new Event('input'))")
        test("保留旧搜索", "q('#prep-results').innerText.includes('1 / 2')")
        click("#shot-ref-toggle")
        test("上一次分镜对照可选其他本集稿", """!!q('#ref-drawer-doc option[value="3"]')""")
        js("q('#ref-drawer-doc').value='3';q('#ref-drawer-doc').dispatchEvent(new Event('change'))")
        test("已读到其他本集稿", "q('#ref-drawer-body').value.includes('旧版稿件')")
        click("#ref-drawer-close")
        js("""(async()=>{const {gotoEntry}=await import('/js/goto.js');
            gotoEntry({module:'writing',sub:1,param:2})})()""")
        test("从分镜回共用剧本", "q('#doc-text')?.dataset.focusKey==='2' && !!q('[data-script-shots]:not([hidden])')")
        open_board()
        js("window.dropRefresh=true")
        click("#ex-import-shots")
        test(
            "已写入但刷新失败时不允许重投",
            """q('#ex-import-note')?.textContent.includes('已导入 2 镜') &&
          q('#ex-body .modal-err')?.textContent.includes('写入已完成') && !q('#ex-import-shots') && visible(q('#ex-goto-shots'))""",
        )
        result = bc.api("/api/episodes/2/shots", token)
        assert len(result) == 4
        first = result[2]["id"]
        click("#ex-goto-shots")
        test("回执进入正确集且不丢搜索", """q('#prep-query')?.value==='#1' &&
            q('#cur-episode').innerText==='第 2 集' && q('#prep-results').innerText.includes('1 / 4')""")
        capture("导入筛选")
        test("新增镜头在筛选外提供定位", "visible(q('#shot-order-status button')) && q('#shot-order-status').innerText.includes('本次导入')")
        lib.size(c, 390, 844, "night")
        test("窄屏导入定位可见", """visible(q('#shot-order-status button')) &&
            q('#shot-order-status button').getBoundingClientRect().right<=innerWidth &&
            document.documentElement.scrollWidth<=innerWidth+1""")
        capture("手机导入筛选")
        click("#shot-order-status button")
        test("按回执首镜编号定位", f"""q('#prep-query').value==='' &&
             document.activeElement?.dataset.shotWb==='{first}' && !qa('[data-pick-shot]:checked').length""")
        lib.size(c, 1440, 900, "day")
        click("#shot-ref-toggle")
        test("本次来源优先于其他本集剧本", """q('#ref-drawer-doc')?.value==='2' &&
            q('#ref-drawer-body').value.includes('海里倒飞') && writes().length===1""")
        capture("本次来源")
        copy = bc.api("/api/documents/2/content", token)
        bc.api(
            "/api/documents/2/content", token, "PUT",
            {"content": copy["content"] + "后续修订。", "expected_version": copy["version"]},
        )
        click("[data-source-refresh]")
        test("导入后改稿显示版本差异", """q('#ref-drawer-chars').innerText.includes('导入后原稿已更新') &&
            q('#ref-drawer-body').value.includes('后续修订') && q('#ref-drawer-doc').value==='2'""")
        js("""(async()=>{const {api}=await import('/js/api.js');
            const read=api.documents;api.documents=async (...args)=>(await read(...args)).filter(d=>d.id!==2);
            q('[data-source-refresh]').click()})()""")
        test("来源不可见不替换为本集其他稿", """q('#ref-drawer-doc').value==='' &&
            q('#ref-drawer-body').value.includes('不可见') && q('[data-open-manuscript]').disabled""")
        # 单独核对回执解析边界。之前的定位、筛选与来源均通过真实页面操作验证。
        guards = js("""(async()=>{
          const {importedShotsTarget}=await import('/js/views/script-shots.js');
          const {store}=await import('/js/store.js');
          const source={id:2,kind:'script',episode_id:null};
          const run={doc_id:2,project_id:1,base_version:'v1'};
          const target=(ids,episode=2)=>importedShotsTarget(run,{episode_id:episode,created_shot_ids:ids},source);
          const can=store.can;
          const valid=target([7]);
          const blocked=[target([]),target(),target(['7']),target([0]),target([7],null)];
          try {
            store.can=code=>code!=='doc:read' && can.call(store,code);
            blocked.push(target([7]));
          } finally {store.can=can}
          return valid.first===7 && blocked.every(t=>!t)
        })()""")
        assert guards is True, "旧回执或权限撤销不得推测镜号"
        visit()
        open_board()
        js("window.dropReceipt=true")
        click("#ex-import-shots")
        test(
            "回执丢失提示复查，不允许盲重试",
            "q('#ex-body .modal-err')?.textContent.includes('结果未确认') && !q('#ex-import-shots') && writes().length===1",
        )
        click("#ex-close")
        # 只在验收页插入排队和一次读取失败，重试必须取回真实批次，不能重新提交。
        js("""(async()=>{
          const {api}=await import('/js/api.js');
          const read=api.extractRun;
          let n=0;
          api.extractRun=async id=>{
            if (++n===1) return {...await read(id),status:'pending',status_label:'排队中'};
            api.extractRun=read;
            throw new Error('模拟状态中断');
          };
        })()""")
        click("[data-script-shots]")
        test(
            "轮询异常只提供读取重试",
            "visible(q('#ex-read-run')) && !q('#ex-start') && q('#ex-body').innerText.includes('模拟状态中断')",
            10,
        )
        click("#ex-read-run")
        test(
            "重试读取直接回到同版分镜",
            "visible(q('#ss-query')) && visible(q('#ex-import-shots')) && qa('.ex-shot-chk').length===1",
            10,
        )
        doc = bc.api("/api/documents/1/content", token)
        bc.api(
            "/api/documents/1/content",
            token,
            "PUT",
            dict(content=doc["content"] + "新修订。", expected_version=doc["version"]),
        )
        click("#ex-import-shots")
        test(
            "版本已变化不发送导入请求",
            "q('#ex-body').innerText.includes('证据已失配') && !q('#ex-import-shots') && writes().length===1",
        )
        click("#ex-close")
        test("关闭后资料栏同步隐藏旧批次", "q('[data-script-shots]').hidden")
        js("""(async()=>{
          const {api}=await import('/js/api.js');
          const {editor}=await import('/js/views/writing-state.js');
          api.extractOptions=async()=>({doc_id:1,episode_id:1,version:editor.draftVersion,execution_mode:'local',
            model:'offline',provider:'offline',health_state:'ok',chars:80,doc_title:'潮钟响起',unit:'million_token'});
        })()""")
        click("#doc-extract")
        click("#ex-start")
        test(
            "旧报价不能提交另一稿的提取",
            "visible(q('#ex-start')) && q('#ex-error').innerText.includes('剧本版本或分集已更新')",
        )
        test(
            "无生成请求与脚本错误",
            "!__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.endsWith('/extract/runs'))",
        )


MUTATIONS = [
    (
        "script-shots.js",
        "(Number(a.payload.index) || 0) - (Number(b.payload.index) || 0)",
        "0",
        "与服务端导入顺序一致",
    ),
    (
        "writing-shot-import.js",
        "for (const id of result.skipped_item_ids || [])",
        "for (const id of [])",
        "已跳过的镜头不再自动选中",
    ),
    (
        "script-shots.js",
        "module:'shot', shot_id:shot,",
        "module:'shot', shot_id:1,",
        "从回执精确进入对应镜头",
    ),
    (
        "writing-shot-import.js",
        "pending.length !== submitted.size || pending.some",
        "pending.some",
        "其他窗口已处理的候选不能重导或新建空集",
    ),
    (
        "script-shots.js",
        "const first = receipt.created_shot_ids[0];",
        "const first = receipt.created_shot_ids.at(-1);",
        "按回执首镜编号定位",
    ),
    (
        "writing-shots.js",
        "importedSource: imported && shotCache.shots.some",
        "importedSource: false && shotCache.shots.some",
        "本次来源优先于其他本集剧本",
    ),
    (
        "writing-references.js",
        "data.version !== state.imported.version",
        "false",
        "导入后改稿显示版本差异",
    ),
]

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        file, src, bad, label = MUTATIONS[args.case]
        with bc.mutated_frontend("js/views/" + file, src, bad) as copy:
            try:
                exercise(copy)
            except AssertionError as exc:
                if not exc.args or exc.args[0][0] != label:
                    raise
                print("精确拦截", label)
            else:
                raise AssertionError("漏拦 " + label)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run([sys.executable, "-u", __file__, "--case", str(i)], check=True)
        exercise(args.before, args.screenshots, bool(args.before))
