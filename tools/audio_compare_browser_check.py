"""A/B 试听、候选入混和异步换镜。仅临时库与 WAV 测试信号，绝不提交生成作业。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
from desktop_audio_sample import _sample, seed_audio

RECORD = (
    lib.RECORD
    + r"""
window.requests=[];window.revoked=[];window.holdMix=false;window.holdSave=false;
const revoke=URL.revokeObjectURL.bind(URL);
URL.revokeObjectURL=url=>{revoked.push(url);return revoke(url)};
const network=window.fetch;
window.fetch=async(input,init)=>{
 const path=new URL(input.url||input,location.href).pathname;
 if(path.endsWith('/audio/mix') && init.method==='PATCH'){
   requests.push(JSON.parse(init.body).changes);
   if(window.badReceipt) return new Response('[]',{status:200,headers:{'Content-Type':'application/json'}});
   if(holdSave) return new Promise(done=>window.unblock=()=>done(new Response('{}',{status:409})));
 }
 if (path.endsWith('/audio/audition') && holdMix){
   const response=await network(input,init);
   const copy=await response.blob();
   return new Promise(done=>window.resumeMix=()=>done(new Response(copy)));
 }
 return network(input,init);
};
"""
)

WIDTHS = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]


def seed(token):
    from repositories.audio import clips
    from repositories.content import assets
    from services.audio import audio_upload

    def post(route, **payload):
        return bc.api(route, token, "POST", payload)["id"]

    admin = bc.mc._admin_id()
    pid = post("/api/projects", name="潮汐异动", art_style="2d")
    episode = post(f"/api/projects/{pid}/episodes", title="海岸六镜")
    other = post(f"/api/projects/{pid}/episodes", title="无声分集")
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": episode})
    aid = assets.create(pid, "character", "岑听澜", "听潮人", "海风轻拂")["id"]
    shots = [
        post(
            f"/api/episodes/{episode}/shots",
            summary=title,
            prompt=title,
            duration=4,
            asset_ids=[aid] if i == 3 else [],
        )
        for i, title in enumerate(
            ["海岸薄暮", "浪花撞上礁石", "潮汐盘发出轻响", "岑听澜回眸", "海潮倒卷", "灯塔将亮"]
        )
    ]
    sounds = seed_audio(pid, episode, [(s, None) for s in shots], aid, admin)
    for name, speaker, text in [
        ("another", "岑听澜", "快离开这里。"),
        ("stranger", "守潮人", "等一下，潮水的方向变了。"),
        ("shift", "岑听澜", "等一下，潮水的方向变了。"),
    ]:
        clip = clips.create(
            project_id=pid,
            episode_id=episode,
            shot_id=shots[3],
            kind="dialogue",
            speaker=speaker,
            text=text,
            created_by=admin,
        )
        audio_upload(clip, _sample(name, 2.1, 523))
        sounds[name] = clip["id"]
    route = f"/api/projects/{pid}/episodes/{episode}/audio/mix"
    for key, offset, gain in [("a", 0, -3), ("b", 0, -5), ("shift", 540, -6)]:
        row = clips.get(sounds[key])
        bc.api(
            route,
            token,
            "PATCH",
            dict(
                changes=[
                    dict(
                        clip_id=row["id"],
                        revision=row["mix_revision"],
                        enabled=key == "a",
                        offset_ms=offset,
                        gain_db=gain,
                    )
                ]
            ),
        )
    return dict(
        pid=pid,
        episode=episode,
        other=other,
        sid=shots[3],
        empty=shots[1],
        first=shots[0],
        **sounds,
    )


def inspect(c, token, fixture, old=False, shots=None, scene="positive"):
    f = fixture
    pid, eid = f["pid"], f["episode"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    js = c.eval

    def check(name, condition, timeout=7):
        if bc.wait_for(c, f"Boolean({condition})", timeout=timeout) is not True:
            raise AssertionError(
                (
                    name,
                    js(
                        """[location.hash,window.__errs?.slice(-2),q('.au-listen')?.innerText, q('[data-listener]')?.currentTime, q('#view-root')?.innerText.slice(0,120)]"""
                    ),
                )
            )
        print("通过", name, flush=True)

    def click(s):
        result = c.cmd(
            "Runtime.evaluate", expression=f"q({json.dumps(s)}).click()", userGesture=True
        )
        assert "exceptionDetails" not in result, (s, result)

    def choose(key, i=1):
        js(
            f"""(()=>{{const x=q('[data-option="{i}"]');x.value='{f[key]}';x.dispatchEvent(new Event("change",{{bubbles:true}}))}})()"""
        )

    def capture(title):
        bc.capture(c, shots, "试听-" + ("改前" if old else "改后") + "-" + str(title), delay=260)

    def route(sub=0, shot=None, episode=eid):
        js(
            f"""({lib.NAVIGATE})('audio',{{project:{pid},episode:{episode},sub:{sub},param:{shot or "null"}}})"""
        )
        check(
            "切换分类与分集",
            f"q('[data-audio-episode]')?.dataset.audioEpisode==='{episode}' && !!q('[data-listener]')",
        )

    lib.size(c, 1440, 900)
    c.cmd("Page.navigate", url=bc.BASE + f"/?compare={scene}#audio/0/a{f['sid']}")
    check(
        "目标镜头与试听就绪",
        f"location.search==='?compare={scene}' && window.q && q('[data-scope]')?.innerText.includes('第 4 镜') && !!q('[data-listener]')",
        18,
    )
    js("""window.p=q('[data-listener]');p.muted=true;
      window.candidates=()=>qa('[data-option]').map(s=>Number(s.value));
      window.ids=()=>[...q('[data-option="0"]').options].map(o=>Number(o.value));
      window.blocked=()=>qa('[data-keep]').every(b=>b.disabled);""")
    check("默认同句双版", f"String(candidates())==='{f['a']},{f['b']}'")
    if not old:
        check("单镜候选不含别镜", f"!ids().includes({f['prologue']}) && ids().length===5")
    click('[data-hear="0"]')
    check("A 实际载入", "p.readyState>=1 && Math.abs(p.duration-2.34)<0.012")
    js("p.pause();p.currentTime=.75")
    check("A 定位", "!p.seeking && Math.abs(p.currentTime-.75)<.03")
    click('[data-hear="1"]')
    check("B 对齐播放", "p.readyState>=1 && p.currentTime>=.7 && Math.abs(p.duration-2.56)<.012")
    if not old:
        check(
            "B 真实播放有反馈",
            """!p.paused && p.currentTime>.8 && q('[data-hear="1"]').textContent.includes('暂停')""",
        )
    js("p.pause()")
    check("标签与 B 一致", f"q('[data-listener-label]').innerText.includes('#{f['b']} ·')")
    if shots or scene == "positive":
        for w, h, mode in WIDTHS:
            lib.size(c, w, h, mode)
            js("q('.au-listen').scrollIntoView({block:'center'})")
            capture(w)
            if not old:
                check(
                    f"{w} 对比栏边界与尺寸",
                    """document.documentElement.scrollWidth<=document.documentElement.clientWidth+1 &&
                   qa('.au-compare button,.au-compare select').filter(visible).every(e=>{const b=e.getBoundingClientRect();
                        return b.left>=0 && b.right<=innerWidth+1 && b.width>10 && b.height>=24})""",
                )
        lib.size(c, 1440, 900)
    choose("another")
    if old:
        print("改前同镜不同句仍可选用", js("!blocked()"))
        click(f'[data-cue="{f["empty"]}"]')
        check("改前切到空镜", "q('[data-scope]').textContent.includes('第 2 镜')")
        print(
            "改前空镜残留",
            js("[candidates(),!!p.getAttribute('src'),q('[data-listener-label]').textContent]"),
        )
        capture("空镜")
        return
    check(
        "不同句禁止互斥选用", "blocked() && q('[data-pair-note]').textContent.includes('描述不同')"
    )
    check("换候选释放原音", "!p.hasAttribute('src') && p.hidden")
    capture("不同句")
    choose("stranger")
    check(
        "不同角色禁止互斥选用", "blocked() && q('[data-pair-note]').textContent.includes('说话人')"
    )
    choose("shift")
    check("不同入点禁止互斥选用", "blocked() && q('[data-pair-note]').textContent.includes('入点')")
    choose("a")
    check("同一条禁用 B", "blocked() && q('[data-hear=\"1\"]').disabled")
    choose("b")
    check("恢复双版可切换", "!blocked() && !q('[data-hear=\"1\"]').disabled")
    click("[data-align]")
    click('[data-hear="0"]')
    check("关闭对齐前播放 A", "p.readyState>=1 && Math.abs(p.duration-2.34)<.012")
    js("p.pause();p.currentTime=1.9")
    click('[data-hear="1"]')
    check("关闭对齐从片头听 B", "Math.abs(p.duration-2.56)<.012 && p.currentTime<1")
    click(f'[data-cue="{f["empty"]}"]')
    check(
        "空镜清空播放器和候选",
        "p.paused && p.hidden && !p.hasAttribute('src') && !ids().length && blocked() && !q('[data-listener-label]').innerText",
    )
    capture("空镜")
    click(f'[data-cue="{f["first"]}"]')
    check("旁白仅一条", f"String(ids())==='{f['prologue']}' && q('[data-ab-slot=\"1\"]').hidden")
    check("本镜只有一条不显示对比按钮", "!qa('.au-clip [data-compare]').some(visible)")
    click(f'[data-cue="{f["sid"]}"]')
    check("回到本镜恢复同句双版", f"String(candidates())==='{f['a']},{f['b']}'")
    click(f'[data-compare="{f["b"]}"]')
    check("从卡片定位候选", f"String(candidates())==='{f['b']},{f['a']}'")
    click(f'[data-compare="{f["a"]}"]')
    click(f'[data-solo="{f["another"]}"]')
    check(
        "独听原音不会改写候选",
        f"String(candidates())==='{f['a']},{f['b']}' && p.readyState>=1 && q('[data-listener-label]').textContent.includes('#{f['another']} ·')",
    )
    click("[data-ab-stop]")
    check("主动停止释放音源", "!p.hasAttribute('src') && p.paused")
    js("window.holdMix=true")
    click("[data-mix-listen]")
    check(
        "慢混音已返回暂未交接",
        "typeof resumeMix==='function' && q('[data-mix-listen]').disabled",
        30,
    )
    click('[data-hear="0"]')
    check("混音等待期间改听 A", "p.readyState>=1 && Math.abs(p.duration-2.34)<.012")
    js("p.pause();window.holdMix=false;window.resumeMix()")
    check("延迟响应已处理", "!q('[data-mix-listen]').disabled")
    check("迟到混音不能打断原音", "!p.src.startsWith('blob:') && Math.abs(p.duration-2.34)<.012")
    js(
        "q('#au-start').value='13.125';q('#au-start').dispatchEvent(new Event('input',{bubbles:true}))"
    )
    click("[data-mix-listen]")
    check(
        "真实混音可读",
        "p.src.startsWith('blob:') && p.readyState>=1 && Math.abs(p.duration-10.875)<.002",
        30,
    )
    check(
        "试听入点与混音尺精确到毫秒",
        """q('[data-mix-status]').textContent.includes('0:13.125')
       && q('[data-listener-label]').textContent.includes('0:13.125')""",
    )
    check(
        "时间线可直接暂停",
        """!p.paused && p.currentTime>.1 && q('[data-mix-listen]').textContent.includes('暂停')""",
    )
    click("[data-mix-listen]")
    check("原位暂停混音", """p.paused && q('[data-mix-listen]').textContent.includes('继续')""")
    js("window.beforeBlob=p.src;window.atPause=p.currentTime")
    click("[data-mix-listen]")
    check("从暂停处继续同份混音", "!p.paused && p.src===beforeBlob && p.currentTime>atPause")
    js(
        "q('#au-start').value='1.25';q('#au-start').dispatchEvent(new Event('input',{bubbles:true}))"
    )
    check(
        "手动改起点停止旧混音",
        """!p.hasAttribute('src') && revoked.includes(beforeBlob)
       && q('[data-mix-listen]').textContent.includes('试听')""",
    )
    js("window.holdSave=true")
    click('[data-keep="1"]')
    check("保存时两侧同时禁用", "blocked() && requests.length===1 && typeof unblock==='function'")
    click('[data-keep="0"]')
    check(
        "只提交当前两版及原有参数",
        f"""requests.length===1 && requests[0].length===2 &&
      requests[0][0].clip_id==={f["a"]} && !requests[0][0].enabled && requests[0][0].gain_db===-3 &&
      requests[0][1].clip_id==={f["b"]} && requests[0][1].enabled && requests[0][1].gain_db===-5""",
    )
    js("window.holdSave=false;window.unblock()")
    check("冲突后保留两侧可重试", "!blocked() && q('[data-audio-message]').textContent.length>0")
    js("window.badReceipt=true")
    click('[data-keep="1"]')
    check(
        "拒绝空的双片回执",
        "!blocked() && q('[data-audio-message]').textContent.includes('与当前片段不符')",
    )
    js("window.badReceipt=false")
    click('[data-keep="1"]')
    check(
        "真实切换 B 保留 A",
        f"""!!q('[data-lane=dialogue] [data-level="{f["b"]}"]') &&
     !q('[data-lane=dialogue] [data-level="{f["a"]}"]') && !!q('[data-solo="{f["a"]}"]')""",
    )
    data = bc.api(f"/api/projects/{pid}/episodes/{eid}/audio/desk", token)
    rows = {row["clip_id"]: row for row in data["tracks"]}
    assert (
        not rows[f["a"]]["enabled"]
        and rows[f["b"]]["enabled"]
        and rows[f["another"]]["enabled"]
        and rows[f["stranger"]]["enabled"]
    )
    print("通过 写后核对未静音其他台词")
    route(1)
    check("只显示整集配乐", f"String(ids())==='{f['bed']}'")
    route(3)
    check("音效不把两处动作当作互斥版本", "ids().length===2 && blocked()")
    js("""(async()=>{const {store}=await import('/js/store.js');
       store.permissions=store.permissions.filter(p=>p!=='audio:write');})()""")
    route(0, f["sid"])
    check(
        "只读可对比无选用入口",
        "!q('.au-choice') && !q('.au-compare [data-keep]') && ids().length===5",
    )
    js("window.p=q('[data-listener]');p.muted=true")
    click('[data-hear="0"]')
    check("只读原音播放", "!p.paused && p.currentTime>0")
    click('[data-hear="0"]')
    check("同按钮可暂停", "p.paused && p.currentTime>0")
    click('[data-hear="0"]')
    check("从暂停处继续", "!p.paused && p.currentTime>0")
    route(0, episode=f["other"])
    check("跨集释放旧分集音源", "p.paused && !p.hasAttribute('src')")
    check(
        "空分集无残留",
        "!ids().length && !q('[data-listener]').hasAttribute('src') && !window.__errs.length",
    )
    check("没有创建生成作业", "!calls.includes('/api/jobs')")


MUTATIONS = [
    ("!current || c.shot_id===current", "true", "单镜候选不含别镜"),
    ("if (a.text!==b.text)", "if (false)", "不同句禁止互斥选用"),
    ("if (request!==pending || !valid()) return;", "if (!valid()) return;", "迟到混音不能打断原音"),
    ("if (ms===mixStart && toggle()) return;", "", "原位暂停混音"),
    ("levelChange(c,index===i)", "levelChange(c,index!==i)", "只提交当前两版及原有参数"),
]


def run(args, frontend):
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "1"
    os.environ.pop("FASTVIDEO_CHECK_VOICES", None)
    with bc.isolated_browser(RECORD, frontend=frontend) as (c, token), closing(c.s):
        f = seed(token)
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        if args.mutations:
            target = (frontend / "js/workspace/audio-compare.js").resolve(strict=True)
            assert target.is_relative_to(frontend.resolve())
            clean = target.read_text()
            for i, (original, change, name) in enumerate(MUTATIONS):
                assert clean.count(original) == 1, original
                target.write_text(clean.replace(original, change))
                try:
                    inspect(c, token, f, scene=i)
                except AssertionError as error:
                    if not error.args or error.args[0][0] != name:
                        raise
                    print("精确拦截", name, flush=True)
                else:
                    raise AssertionError("漏拦 " + name)
                finally:
                    target.write_text(clean)
        inspect(c, token, f, bool(args.before), args.screenshots)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--screenshots", type=Path)
    args_group = parser.add_mutually_exclusive_group()
    args_group.add_argument("--mutations", action="store_true")
    args_group.add_argument("--before", type=Path)
    args = parser.parse_args()
    if args.mutations:
        with tempfile.TemporaryDirectory(prefix="audio-compare-") as folder:
            run(args, shutil.copytree(bc.mc.H.FRONTEND, Path(folder) / "frontend"))
    else:
        run(args, args.before)
