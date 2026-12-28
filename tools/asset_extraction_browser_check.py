"""离线 JSON 进入真实提取流程，独立数据库、浏览器与文件夹，无生成服务和 Worker。"""

import argparse
import json
import subprocess
import sys
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

RECORD = (
    lib.RECORD
    + r"""
window.gets=[];window.sent=[];window.offline='';window.hold='';
const nextFetch=window.fetch.bind(window);
window.fetch=async(input,options={})=>{
 const p=new URL(input.url || input,location.href).pathname;
 if((options.method||'GET')==='GET')gets.push(p);
 else{
   sent.push([p,options.body]);
   if(p.startsWith('/api/jobs')||p.includes('asset-generations')||p.endsWith('/extract/runs'))throw Error('禁止发起生成');
 }
 if(p===hold)await new Promise(r=>window.resumeWrite=r);
 if(p===offline)return new Response('{}',{status:503});
 const response=await nextFetch(input,options);
 if (p===hold) window.doneHeld=response.ok;
 return response;
};
"""
)


def seed(token):
    import services
    from repositories.content import assets

    api = bc.api
    pid = api("/api/projects", token, "POST", {"name": "潮汐异动"})["id"]
    eid = api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "雾港来信"})[
        "id"
    ]
    api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    assert pid == eid == 1
    assets.create(
        pid,
        "character",
        "岑听澜",
        "守潮人，独自看守海岸。",
        "墨蓝衣袍，青玉发簪。",
        aliases=["阿澜"],
        tags=["主角"],
    )
    assets.create(pid, "scene", "望潮台", "", "")
    assets.create(pid, "prop", "青铜灯", "旧灯", "")
    assets.create(pid, "prop", "潮钟", "黄铜座，海水蚀痕。", "", aliases=["雾钟"])
    assets.create(None, "prop", "守夜钟", "港口的警钟。", "", aliases=["雾钟"])

    def load(title, raw):
        text = "雾港 · 黄昏 🌊\n\n" + "\n".join(
            v["evidence"] for rows in raw.values() for v in rows
        )
        doc = services.create_document(pid, eid, "novel", title, text, "验收")
        return api(
            f"/api/projects/{pid}/extract/import",
            token,
            "POST",
            {
                "doc_id": doc["row"]["id"],
                "base_version": doc["version"],
                "raw": json.dumps(raw, ensure_ascii=False),
            },
        )

    for i, name in enumerate(
        ["灯下旧事", "渡口", "夜航", "山雨", "退潮之后", "白塔来客"]
    ):
        load(
            f"第 {i + 1} 节 · {name}",
            {
                "scenes": [
                    {
                        "name": name,
                        "description": "旧码头",
                        "evidence": name + "，暮色渐沉。",
                    }
                ]
            },
        )
    run = load(
        "第 7 节 · 雾港来信",
        {
            "characters": [
                {
                    "name": "阿澜",
                    "aliases": ["听澜"],
                    "role": "守潮人",
                    "appearance": "墨蓝长袍，发间一支青玉簪",
                    "personality": "寡言而警觉",
                    "confidence": 0.96,
                    "suggested_prompt": "海风吹动蓝色袍角，青玉簪固定长发。",
                    "evidence": "阿澜站在礁石上，墨蓝长袍被海风吹起。",
                },
                {
                    "name": "披风女子",
                    "identity_name": "岑听澜",
                    "variant_name": "夜航斗篷",
                    "appearance": "深色防水斗篷，肩头沾着盐霜",
                    "confidence": 0.91,
                    "evidence": "岑听澜披上夜航斗篷，悄声走过栈桥。",
                },
                {
                    "name": "陆舟",
                    "aliases": ["小舟"],
                    "role": "摆渡人",
                    "appearance": "手背上有一道旧疤",
                    "personality": "爽朗",
                    "confidence": 0.87,
                    "evidence": "摆渡人陆舟收起长篙，手背上的旧疤在灯下泛白。",
                },
                {
                    "name": "守塔人",
                    "role": "灯塔守卫",
                    "personality": "谨慎",
                    "confidence": 0.72,
                    "evidence": "守塔人推开窗，望向潮声深处。",
                },
                {
                    "name": "老顾",
                    "aliases": ["顾伯"],
                    "role": "木匠",
                    "confidence": 0.83,
                    "evidence": "木匠老顾正在修补甲板。",
                },
                {
                    "name": "顾伯",
                    "role": "船匠",
                    "confidence": 0.79,
                    "evidence": "顾伯回过头来，指向远处的白塔。",
                },
            ],
            "scenes": [
                {
                    "name": "望潮台",
                    "time_of_day": "日暮",
                    "weather": "微雨",
                    "description": "石阶通向临海的观测台",
                    "suggested_prompt": "海雾笼罩石台，暖色余晖。",
                    "confidence": 0.97,
                    "evidence": "日暮微雨，望潮台下的石阶被海水打湿。",
                },
                {
                    "name": "白塔码头",
                    "time_of_day": "凌晨",
                    "weather": "浓雾",
                    "description": "旧木栈桥旁停着一排渔船",
                    "confidence": 0.93,
                    "evidence": "白塔码头的雾更浓了，木栈桥下渔船轻轻摇动。",
                },
            ],
            "props": [
                {
                    "name": "潮汐盘",
                    "description": "盘面有三道刻痕，铜针逆转",
                    "confidence": 0.99,
                    "evidence": "潮汐盘的铜针逆转，越过第三道刻痕。",
                },
                {
                    "name": "雾钟",
                    "description": "雾中传递信号的古钟",
                    "confidence": 0.65,
                    "evidence": "雾钟响过两次，海面随即沉寂。",
                },
                {
                    "name": "密信",
                    "description": "封蜡上刻着白塔",
                    "confidence": 0.75,
                    "evidence": "陆舟从袖中取出一封密信。",
                },
            ],
            "shots": [
                {
                    "index": 1,
                    "scene": "白塔码头",
                    "summary": "海雾中传来钟声",
                    "shot_size": "远景",
                    "duration_hint": 4,
                    "evidence": "海雾吞没了白塔下的灯火。",
                }
            ],
        },
    )
    assert run["id"] == 7
    return run


def exercise(frontend=None, old=False, shots=None):
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        run = seed(token)
        js = c.eval

        def test(name, cond, timeout=7):
            if bc.wait_for(c, f"Boolean({cond})", timeout=timeout) is not True:
                raise AssertionError(
                    (
                        name,
                        js(
                            """[location.hash,window.__errs,innerWidth,q('#view-root').innerText.slice(345,710),q('dialog[open], .modal:not([hidden])')?.innerText.slice(0,120)]"""
                        ),
                    )
                )
            print("通过", name, flush=True)

        def click(selector):
            js(f"q({json.dumps(selector)}).click()")

        def setval(selector, val, event="change"):
            js(
                f"(()=>{{const s=q({json.dumps(selector)});s.value={json.dumps(str(val))};s.dispatchEvent(new Event('{event}',{{bubbles:true}}))}})()"
            )

        def snap(name):
            bc.capture(
                c, shots, ("改前" if old else "改后") + "-" + str(name), delay=125
            )

        bc.viewport(c, 1440, 900)
        bc.mc.go(c, bc.BASE + "/#assets/2")
        test("离线拆解 12 条", "qa('[data-item]').length===12", 12)
        rows = bc.api(f"/api/extract/runs/{run['id']}/items", token)
        ids = {row["payload"].get("name"): row["id"] for row in rows}
        assert list(ids.values()) == list(range(7, 19)), ids
        print(ids, flush=True)
        for w, h, theme in [
            (1440, 900, "day"),
            (1280, 800, "night"),
            (2560, 1440, "day"),
            (1024, 768, "night"),
            (820, 1180, "day"),
            (390, 844, "night"),
            (320, 568, "day"),
        ]:
            lib.size(c, w, h, theme)
            js("window.scrollTo(0,0)")
            top, spill = js(
                "[Math.round(q('[data-item]').getBoundingClientRect().top),document.documentElement.scrollWidth-document.documentElement.clientWidth]"
            )
            print(w, top, spill, flush=True)
            if not old:
                assert spill <= 1, (w, spill)
                assert js(
                    "qa('.xc-item,.xc-tools,.xc-batch,.xc-filters').every(e=>e.scrollWidth<=e.clientWidth+1)"
                ), w
                if w <= 820:
                    assert top <= 500, (w, top)
            snap(w)
        lib.size(c, 1440, 900)
        js("window.scrollTo(0,0);window.gets=[]")
        for k, n in [("character", 6), ("scene", 2), ("prop", 3), ("", 12)]:
            click(f'[data-filter="{k}"]')
            test("筛选 " + (k or "全部"), f"qa('[data-item]').length==={n}")
            if k == "scene":
                snap("场景")
        reads = js(
            "gets.filter(p=>p.endsWith('/extract/runs')||p.endsWith('/assets')||p.endsWith('/items'))"
        )
        print("四次筛选列表请求", len(reads), flush=True)
        if old:
            print(
                "场景简介可见",
                js("q('#as-items').innerText.includes('石阶通向临海的观测台')"),
            )
            return
        test("分类切换零列表请求", str(not reads).lower())
        click('[data-proof-for="7"]')
        test(
            "结构字段与高亮",
            "q('#as-item-7').innerText.includes('寡言而警觉') && q('#as-item-13').innerText.includes('日暮；微雨；石阶通向临海的观测台') && q('[data-proof] mark')?.innerText.startsWith('阿澜站')",
        )
        test(
            "仅五个无冲突项能勾选",
            "qa('[data-pick]').map(e=>e.dataset.pick).join()==='9,10,14,15,17'",
        )
        test(
            "同批关联不丢",
            "q('#as-item-11').innerText.includes('顾伯') && q('#as-item-12').innerText.includes('老顾')",
        )
        test(
            "歧义目标不预选",
            "q('[data-merge-sel=\"16\"]').value==='' && q('[data-merge=\"16\"]').disabled && q('#as-item-16').innerText.includes('2 个目标')",
        )
        click('[data-proof-for="16"]')
        test(
            "项目与全局分开",
            "qa('[data-proof] .xc-match').length===2 && q('[data-proof]').innerText.includes('全局 #5') && q('[data-proof]').innerText.includes('本项目 #4')",
        )
        js("q('#as-item-16').scrollIntoView({block:'center'})")
        snap("多目标核对")
        click('[data-proof-for="11"]')
        click('[data-related="12"]')
        test("同批跳转", "q('#as-item-12 [data-proof-for]').ariaPressed==='true'")
        click("[data-state=duplicate]")
        test("疑似重复六条", "qa('[data-item]').length===6 && !q('[data-pick]')")
        click("[data-state=duplicate]")
        click("[data-pick-all]")
        setval("[data-search]", "旧疤", "input")
        test(
            "筛走的选择已清除",
            "qa('[data-item]').length===1 && q('[data-batch]').innerText.includes('1')",
        )
        setval("[data-search]", "", "input")
        test(
            "恢复列表不复选隐藏项",
            "qa('[data-pick]:checked').length===1 && q('#as-item-9 input').checked",
        )
        click('[data-pick="9"]')
        setval("#xc-run", 2)
        test("切到历史批次", "!!q('#as-item-2') && !q('#as-item-7')")
        setval("#xc-run", 7)
        test("切回本批", "!!q('#as-item-7') && !q('#as-item-2')")
        ok = ".modal:not([hidden]) [data-d-ok]"
        cancel = ".modal:not([hidden]) [data-d-cancel]"
        dialog = ".modal:not([hidden]) [data-d-body]"
        click('[data-merge="7"]')
        test(
            "预览保留已有字段与标签",
            f"""q('{dialog}')?.innerText.includes('听澜') && q('{dialog}').innerText.includes('不追加候选标签') && q('{dialog}').innerText.includes('守潮人，独自看守海岸。')""",
        )
        snap("保留已有字段")
        click(cancel)
        test("取消合并零写入", "!sent.some(([p])=>p.endsWith('/merge'))")
        click('[data-merge="13"]')
        test(
            "合并空位预览",
            f"""q('{dialog}')?.innerText.includes('会补：简介、一致性提示词') && q('{dialog}').innerText.includes('石阶通向临海的观测台')""",
        )
        snap("合并预览")
        click(ok)
        test(
            "合并已完成",
            "!!q('#as-item-13.is-decided [data-library]') && !!JSON.parse(sent.find(([p])=>p.endsWith('/13/merge'))[1]).seen_version",
        )
        a = bc.api("/api/assets/2", token)
        assert (
            a["summary"] == "石阶通向临海的观测台"
            and a["consistency_prompt"] == "海雾笼罩石台，暖色余晖。"
        )
        click('[data-library="13"]')
        test(
            "合并直达资产详情",
            "visible(q('[data-return-extract]')) && q('#ad-name')?.value==='望潮台'",
        )
        snap("资产详情")
        click("[data-return-extract]")
        test("资产详情返回原卡", "!!document.activeElement.closest('#as-item-13')")
        lib.size(c, 390, 844, "night")
        click('[data-proof-for="8"]')
        test(
            "手机原文区域",
            "visible(q('dialog[open] mark')) && q('dialog[open] mark').innerText.includes('夜航斗篷') && q('dialog[open]').scrollWidth<=q('dialog[open]').clientWidth+1",
        )
        snap("手机原文")
        js("q('dialog[open]').close()")
        click('[data-accept-variant="8"]')
        test(
            "服饰形态名与归属分开",
            "q('dialog[open] [name=variant]')?.value==='夜航斗篷' && q('dialog[open] [name=asset]').value===''",
        )
        setval("dialog[open] [name=asset]", 1, "input")
        snap("手机存形态")
        click("dialog[open] [data-save-extracted-variant]")
        test(
            "实际保存形态",
            "!!q('#as-item-8 [data-create]') && !q('dialog[open]') && !!JSON.parse(sent.find(([p])=>p.endsWith('/8/accept'))[1]).seen_version",
        )
        lib.size(c, 1440, 900)
        click('[data-create="8"]')
        test(
            "直达定妆与准确形态",
            "visible(q('[data-return-extract]')) && q('#as-target')?.value==='1' && q('[data-look-group]')?.value==='1'",
        )
        snap("角色定妆")
        click("[data-return-extract]")
        test("定妆返回原卡", "!!document.activeElement.closest('#as-item-8')")
        click('[data-accept="9"]')
        test(
            "校对预填字段",
            "q('dialog[open] [name=summary]')?.value.includes('摆渡人；手背上有一道旧疤')",
        )
        setval("dialog[open] [name=name]", "岑听澜", "input")
        click("dialog[open] [data-save-extracted]")
        test(
            "同名不写入",
            "q('[data-error]').innerText.includes('不能重名') && !sent.some(([p])=>p.endsWith('/9/accept'))",
        )
        setval("dialog[open] [name=name]", "陆小舟", "input")
        setval("dialog[open] [name=aliases]", "小舟、摆渡人、小舟", "input")
        setval("dialog[open] [name=tags]", "旅人、渡口", "input")
        snap("校对草稿")
        js("q('dialog[open]').close()")
        test(
            "草稿退出批量池",
            "!q('#as-item-9 [data-pick]') && q('#as-item-9').innerText.includes('继续校对')",
        )
        # 等新文档挂载，旧页的草稿文案在 reload 刚发出时仍可见。
        js("window.previousDraftPage=true")
        bc.mc.reload_document(c, "#as-item-9", timeout=7)
        test(
            "硬刷新草稿仍在",
            """!window.previousDraftPage && document.readyState==='complete' && window.q &&
            q('#as-item-9')?.innerText.includes('继续校对') && !q('#as-item-9 [data-pick]') &&
            visible(q('[data-accept="9"]'))""",
        )
        click('[data-accept="9"]')
        test("草稿字段恢复", "q('dialog[open] [name=name]')?.value==='陆小舟'")
        js("window.hold='/api/extract/items/9/accept'")
        js("q('[data-save-extracted]').click();q('[data-save-extracted]').click()")
        test(
            "连点只创建一次",
            "typeof resumeWrite==='function' && sent.filter(([p])=>p===hold).length===1",
        )
        js("window.hold='';resumeWrite();window.resumeWrite=null")
        test("改名入库回执", "q('#as-item-9.is-decided')?.innerText.includes('陆小舟')")
        created = next(
            a for a in bc.api("/api/projects/1/assets", token) if a["name"] == "陆小舟"
        )
        assert created["aliases"] == ["小舟", "摆渡人"] and created["tags"] == [
            "旅人",
            "渡口",
        ]
        click('[data-reject="10"]')
        test("驳回前核对", f"q('{dialog}')?.innerText.includes('守塔人')")
        click(ok)
        test(
            "驳回不再可写",
            "q('#as-item-10.is-decided')?.innerText.includes('已驳回') && !q('#as-item-10 button')",
        )
        test(
            "仅余三条可批量",
            "qa('[data-pick]').map(e=>e.dataset.pick).join()==='14,15,17'",
        )
        click("[data-pick-all]")
        click("[data-batch]")
        test(
            "批量清单准确",
            f"""qa('{dialog} li').length===3 && q('{dialog}').innerText.includes('潮汐盘') && !q('{dialog}').innerText.includes('雾钟')""",
        )
        snap("批量确认")
        js("window.offline='/api/extract/items/15/accept'")
        click(ok)
        test(
            "断网停队并重读",
            "q('[data-receipt]')?.innerText.includes('已确认入库 1 / 3') && !!q('#as-item-14.is-decided') && qa('[data-pick]:checked').length===2 && !sent.some(([p])=>p.endsWith('/17/accept'))",
        )
        test(
            "每条带库内防重",
            "sent.filter(([p])=>p.endsWith('/14/accept')||p===offline).every(([,body])=>JSON.parse(body).skip_existing===true)",
        )
        snap("中断重读")
        js("window.offline=''")
        click("[data-batch]")
        click(ok)
        test(
            "只重试未写入项",
            "q('[data-receipt]')?.innerText.includes('已确认入库 2 / 2') && sent.filter(([p])=>p.endsWith('/14/accept')).length===1 && !q('[data-pick]')",
        )
        snap("批量完成")
        click("[data-filter=shot]")
        test(
            "分镜有独立入口",
            "!q('#as-items button[data-accept]') && visible(q('#as-import-shots')) && visible(q('#as-shots-md'))",
        )
        click("#as-import-shots")
        test("导入确认标明分集和集名", f"""q('{dialog}')?.innerText.includes('第 1 集 · 雾港来信')""")
        click(ok)
        test(
            "分镜写入准确",
            """q('[data-receipt]')?.innerText.includes('新建 1 镜') && q('[data-receipt]').innerText.includes('第 1 集 · 雾港来信')
            && q('#as-item-18').innerText.includes('已导入分镜') && !q('#as-import-shots')""",
        )
        snap("导入回执")
        test("资产回执有分镜入口", "visible(q('[data-receipt] [data-imported-shots]'))")
        lib.size(c, 390, 844, "night")
        test("手机回执入口不横溢", """q('[data-imported-shots]').getBoundingClientRect().right<=innerWidth &&
            document.documentElement.scrollWidth<=innerWidth+1""")
        snap("手机导入回执")
        click("[data-imported-shots]")
        test(
            "资产回执到新增镜头",
            """location.hash==='#writing/2' && document.activeElement.dataset.shotWb==='1' &&
            q('#cur-episode').innerText==='第 1 集' && !qa('[data-pick-shot]:checked').length""",
        )
        click("#shot-ref-toggle")
        test(
            "对照精确定位提取来源小说",
            """q('#ref-drawer-doc')?.value==='7' && q('#ref-drawer-body').value.includes('墨蓝')
            && q('#shot-ref-toggle').innerText==='对照来源' && q('#ref-drawer-panel h2').innerText==='小说对照'
            && sent.filter(([p])=>p.endsWith('/import-shots')).length===1""",
        )
        js("""(async()=>{ const {gotoEntry}=await import('/js/goto.js');
            gotoEntry({module:'assets',sub:2}); })()""")
        test("回到原批次与筛选", "q('#xc-run')?.value==='7' && q('[data-filter=shot]').getAttribute('aria-pressed')==='true'")
        lib.size(c, 1440, 900)
        click('[data-filter=""]')
        copy = bc.api("/api/documents/7/content", token)
        bc.api(
            "/api/documents/7/content",
            token,
            "PUT",
            {
                "content": copy["content"] + "\n原稿已修订",
                "expected_version": copy["version"],
            },
        )
        click("[data-refresh]")
        test(
            "过期原文禁止入库与合并",
            "!!q('.xc-warning') && !q('[data-accept],[data-merge],[data-accept-variant],[data-pick]') && !!q('[data-library]')",
        )
        snap("原稿已变更")
        test(
            "零脚本错误和生成请求",
            "!window.__errs.length && !sent.some(([p])=>p.startsWith('/api/jobs')||p.includes('asset-generations')||p.endsWith('/extract/runs'))",
        )
        # 真实超长清单及大库。老资产仅在打开合并选择器时枚举。
        import services
        from repositories.content import assets

        for n in range(56):
            assets.create(1, "prop", f"道具 {n}", "", "", aliases=[f"青釉瓷片{n}"])
        raw = [
            {
                "name": f"信物{i:02d}",
                "description": "铜片",
                "evidence": f"信物{i:02d}藏在柜中。",
            }
            for i in range(60)
        ]
        doc = services.create_document(
            1, 1, "novel", "旧城遗物", "\n".join(i["evidence"] for i in raw), "验收"
        )
        large = bc.api(
            "/api/projects/1/extract/import",
            token,
            "POST",
            {
                "doc_id": doc["row"]["id"],
                "base_version": doc["version"],
                "raw": json.dumps({"props": raw}, ensure_ascii=False),
            },
        )
        click("[data-refresh]")
        test("新批次已可选", f"""!!q('#xc-run option[value="{large["id"]}"]')""")
        setval("#xc-run", large["id"])
        test(
            "长清单仅挂首批",
            "qa('[data-item]').length===24 && !!q('[data-more]') && qa('[data-merge-sel] option').length===24",
        )
        click("[data-pick-all]")
        click("[data-more]")
        test(
            "显示更多不擅自扩大批量范围",
            "qa('[data-pick]').length===48 && qa('[data-pick]:checked').length===24 && q('[data-pick-all]').indeterminate",
        )
        setval("[data-search]", "信物59", "input")
        test(
            "尾页搜索和勾选隔离",
            "qa('[data-item]').length===1 && q('[data-batch]').disabled && q('[data-item]').innerText.includes('信物59')",
        )
        lib.size(c, 320, 568, "day")
        click(".xc-item details summary")
        setval("[data-find-target]", "青釉瓷片55", "input")
        test(
            "大库按别名找目标",
            "qa('[data-merge-sel] option').length===2 && q('[data-merge-sel] option:last-child').innerText.includes('道具 55') && q('[data-merge]').disabled && document.documentElement.scrollWidth<=document.documentElement.clientWidth+1",
        )
        setval("[data-merge-sel]", js("q('[data-merge-sel] option:last-child').value"))
        click("[data-merge]")
        test(
            "小屏手工合并按目标确认",
            f"""q('{dialog}')?.innerText.includes('道具 55') && q('{dialog}').innerText.includes('信物59')""",
        )
        click(cancel)
        setval("[data-search]", "", "input")
        click("[data-pick-all]")
        click("[data-batch]")
        js(
            "window.doneHeld=false;window.sent=[];window.hold='/api/extract/items/'+q('[data-item]').dataset.item+'/accept'"
        )
        click(ok)
        test(
            "批量首条挂起",
            "!!window.resumeWrite && sent.filter(([p])=>p===hold).length===1",
        )
        js("q('[data-batch]').click();q('[data-sub=\"0\"]').click()")
        test("离开校对页", "!q('.xc-desk') && location.hash!=='#assets/2'")
        js("window.resumeWrite()")
        test("离开后只完成在途请求", "window.doneHeld===true")
        js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        test(
            "离开后无后续入库",
            "sent.filter(([p])=>p===hold).length===1 && sent.filter(([p])=>p.endsWith('/accept')).length===1 && !window.__errs.length",
        )
        actual = bc.api(f"/api/extract/runs/{large['id']}/items", token)
        assert sum(row["status"] == "accepted" for row in actual) == 1


TRIAGE = "js/views/asset-triage.js"
MUTATIONS = [
    (
        "js/views/extract-review.js",
        "    review.duplicate = true;",
        "    review.duplicate = false;",
        "仅五个无冲突项能勾选",
    ),
    (
        TRIAGE,
        "if (!safeIds.has(id)) picks.delete(id);",
        "if (false) picks.delete(id);",
        "筛走的选择已清除",
    ),
    (
        "js/views/extract-cards.js",
        "matches.length === 1 && matches[0].exact",
        "matches.length > 0 && matches[0].exact",
        "歧义目标不预选",
    ),
    (TRIAGE, "asset.id,asset.version)", "asset.id,undefined)", "合并已完成"),
    (TRIAGE, "? form.variant : null", "? null : null", "直达定妆与准确形态"),
    (TRIAGE, "!info.duplicate && !info.draft", "!info.duplicate", "草稿退出批量池"),
    (
        TRIAGE,
        "api.extractAccept(row.id, { skip_existing:true })",
        "api.extractAccept(row.id, {})",
        "每条带库内防重",
    ),
    (TRIAGE, "          break;", "          continue;", "断网停队并重读"),
    (
        "js/views/script-shots.js",
        "['script', 'novel'].includes(doc.kind)",
        "['script'].includes(doc.kind)",
        "资产回执有分镜入口",
    ),
    (TRIAGE, "esc(destination(target))", "target", "导入确认标明分集和集名"),
]
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int)
    args = parser.parse_args()
    if args.case is not None:
        file, src, bad, name = MUTATIONS[args.case]
        with bc.mutated_frontend(file, src, bad) as front:
            try:
                exercise(front)
            except AssertionError as e:
                if not e.args or e.args[0][0] != name:
                    raise
                print("精确拦截", name)
            else:
                raise AssertionError("漏拦 " + name)
    else:
        if args.mutations:
            for i in range(len(MUTATIONS)):
                subprocess.run(
                    [sys.executable, "-u", __file__, "--case", str(i)], check=True
                )
        exercise(args.before, bool(args.before), args.screenshots)
