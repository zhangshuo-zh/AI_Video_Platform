"""多轨混音与片尾边界验收。仅使用隔离的测试音和本机 FFmpeg，不连接生成服务。"""

import argparse
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc

SIZES = [
    (1440, 900, "day"),
    (1280, 800, "night"),
    (2560, 1440, "day"),
    (1024, 768, "night"),
    (820, 1180, "day"),
    (390, 844, "night"),
    (320, 568, "day"),
]
RECORD = (
    lib.RECORD
    + """
window.mixCalls=[];window.mixMode='';window.listenCalls=[];
const mixFetch=window.fetch.bind(window);
window.fetch=async (url,opt={})=>{
  const route=new URL(url.url||url,location.href).pathname;
  if(route.endsWith('/audio/audition')) listenCalls.push(JSON.parse(opt.body));
  if(route.endsWith('/audio/mix')) {
    const body=JSON.parse(opt.body);
    mixCalls.push(body);
    if(mixMode==='wrong'){
      const change=body.changes[0],parts=route.split('/');
      return Response.json([{id:change.clip_id+1,project_id:Number(parts[3]),episode_id:Number(parts[5]),
        mix_revision:change.revision+1,offset_ms:change.offset_ms,clip_gain_db:change.gain_db,mix_enabled:change.enabled}]);
    }
    if(mixMode==='hold')await new Promise(done=>window.releaseMix=done);
  }
  return mixFetch(url,opt);
}
"""
)


def seed(token):
    from desktop_audio_sample import _sample, seed_audio
    from repositories.audio import clips
    from repositories.content import assets
    from services.audio import audio_upload

    def post(url, **data):
        return bc.api(url, token, "POST", data)["id"]

    pid = post("/api/projects", name="潮汐异动", description="", tags=[])
    eid = post(f"/api/projects/{pid}/episodes", title="海岸六镜")
    aid = assets.create(pid, "character", "岑听澜", "潮汐", "在日落前听潮")["id"]
    rows = [
        (
            post(
                f"/api/episodes/{eid}/shots",
                summary=s,
                duration=3,
                prompt=s,
                asset_ids=[aid] if i == 3 else [],
            ),
            None,
        )
        for i, s in enumerate(lib.desk.NAMES)
    ]
    admin = bc.mc._admin_id()
    sounds = seed_audio(pid, eid, rows, aid, admin)
    short = clips.create(
        project_id=pid,
        episode_id=eid,
        shot_id=rows[2][0],
        kind="sfx",
        speaker="短铃",
        text="风铃余响",
        created_by=admin,
    )
    audio_upload(short, _sample("mix-short", 0.14, 640))
    sounds["short"] = short["id"]
    path = f"/api/projects/{pid}/episodes/{eid}/audio"
    first = bc.api(path + "/desk", token)
    assert first["total_ms"] == 18000
    changes = []
    for key, enabled, offset, gain in [
        ("b", False, 0, 0),
        ("short", True, 300, -6),
        ("chime", True, 125, -3),
    ]:
        cid = sounds[key]
        track = next(c for c in first["tracks"] if c["clip_id"] == cid)
        changes.append(
            dict(
                clip_id=cid,
                revision=track["revision"],
                enabled=enabled,
                offset_ms=offset,
                gain_db=gain,
            )
        )
    bc.api(path + "/mix", token, "PATCH", dict(changes=changes))
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    return dict(sounds, project=pid, episode=eid, shot=rows[3][0], path=path)


def check(c, token, fixture, number, shots=None, old=False):
    js = c.eval
    chime = fixture["chime"]
    first = fixture["a"]
    other = fixture["b"]
    short = fixture["short"]

    def test(label, expr, timeout=4):
        if bc.wait_for(c, f"Boolean({expr})", timeout) is not True:
            raise AssertionError(
                (
                    label,
                    js(
                        """[location.hash,window.__errs,q('.au-timeline')?.innerText.slice(0,280),q('.au-modal')?.innerText.slice(0,290),q('#au-start')?.value]"""
                    ),
                )
            )
        print("通过", label, flush=True)

    def click(sel):
        result = c.cmd(
            "Runtime.evaluate", expression=f"q({json.dumps(sel)}).click()", userGesture=True
        )
        assert "exceptionDetails" not in result, (sel, result)

    def fill(sel, v):
        js(
            f"(()=>{{const input=q({json.dumps(sel)});input.value={json.dumps(str(v))};input.dispatchEvent(new Event('input',{{bubbles:true}}))}})()"
        )

    def snap(name):
        if shots:
            bc.capture(c, shots, f"混音-{'改前' if old else '改后'}-{name}", delay=260)

    lib.size(c, 1440, 900)
    c.cmd("Page.navigate", url=f"{bc.BASE}/?mix={number}#audio/0/a{fixture['shot']}")
    test(
        "本镜工作版",
        f"location.search==='?mix={number}' && !!window.q && !!q('.au-timeline') && +q('#au-start').value===9",
        12,
    )
    test(
        "已入混和备选分开",
        f"!!q('[data-lane=dialogue] [data-level=\"{first}\"]') && !q('[data-lane=dialogue] [data-level=\"{other}\"]')",
    )
    test(
        "同轨重叠不遮挡",
        "qa('[data-lane=sfx]>div').length===2 && qa('[data-lane=sfx] [data-level]').length===3",
    )
    if number == "final":
        for w, h, theme in SIZES:
            lib.size(c, w, h, theme)
            js("""(()=>{const el=q('.au-timeline');
                el.style.scrollMarginTop='58px';
                el.scrollIntoView({block:innerWidth<360?'start':'center',behavior:'instant'});
                el.style.scrollMarginTop=''})()""")
            shape = js(f"""(()=>{{const box=el=>el.getBoundingClientRect();return [innerWidth,
                Math.round(box(q('[data-lane=sfx] [data-level="{short}"]')).width),
                document.documentElement.scrollWidth-document.documentElement.clientWidth]}})()""")
            print("短片段宽度和横溢", shape, flush=True)
            snap(w)
            if not old:
                test(
                    f"{w} 时间线不横溢",
                    "document.documentElement.scrollWidth<=document.documentElement.clientWidth+1 && q('.au-timeline').scrollWidth<=q('.au-timeline').clientWidth+1",
                )
        lib.size(c, 1440, 900)
    block = f'[data-lane=sfx] [data-level="{chime}"]'
    if old:
        click(block)
        test("镜头定位", "q('.au-modal')?.innerText.includes('第 3 镜起点')")
        fill(".au-modal [name=delay]", 11.125)
        fill(".au-modal [name=gain]", -8)
        for w, h, theme in SIZES:
            if w in (320, 390, 1440):
                lib.size(c, w, h, theme)
                snap("设置" if w == 1440 else f"设置-{w}")
                print(
                    "原设置保存按钮底边与视口",
                    w,
                    js("[q('.au-modal [type=submit]').getBoundingClientRect().bottom,innerHeight]"),
                )
        return

    test(
        "仅标记所选镜头的声音",
        f"q('.au-stack .mix-focus')?.dataset.level==='{first}' && qa('.au-stack .mix-focus').length===1",
    )
    test(
        "入混和待核对计数",
        "q('[data-mix-filter=active]').innerText.includes('6') && q('[data-mix-filter=issues]').innerText.includes('1')",
    )
    click("[data-mix-filter=issues]")
    test(
        "配乐截断精确到毫秒",
        f"q('[data-mix-row=\"{fixture['bed']}\"]')?.innerText.includes('片尾截去 250 ms')",
    )
    click("[data-mix-filter=backup]")
    test(
        "备选清单只收落选版本",
        f"qa('[data-mix-row]').length===1 && q('[data-mix-row]').dataset.mixRow==='{other}' && !q('[data-mix-at]')",
    )
    click("[data-mix-filter=active]")
    mini = f'[data-mix-row="{short}"]'
    if number == "final":
        for w, h, theme in SIZES:
            lib.size(c, w, h, theme)
            js(f"q('{mini}').scrollIntoView({{block:'center',behavior:'instant'}})")
            width = js(f"Math.round(q('{mini} [data-level]').getBoundingClientRect().width)")
            print("清单入口", w, width)
            test(
                f"{w} 短音清单可点击",
                f"""q('{mini} [data-level]').getBoundingClientRect().width>=44 &&
                    q('#mix-clips').scrollWidth<=q('#mix-clips').clientWidth+1 && q('{mini} [data-level]').getBoundingClientRect().right<=innerWidth &&
                    document.documentElement.scrollWidth<=document.documentElement.clientWidth+1""",
            )
            if w in (390, 1440):
                snap(f"清单-{w}")
        lib.size(c, 1440, 900)
    click(mini + " [data-mix-at]")
    test(
        "短音毫秒定位",
        "+q('#au-start').value===6.3 && +q('[data-mix-ruler]').value===6300 && parseFloat(q('.au-headline i').style.left)===35",
    )
    click("[data-mix-filter=active]")
    fill("[data-mix-ruler]", 12001)
    test(
        "时间尺换算秒",
        "+q('#au-start').value===12.001 && parseFloat(q('.au-headline i').style.left)===66.672",
    )
    click("[data-mix-home]")
    test(
        "回本镜起点不误播",
        "+q('[data-mix-ruler]').value===9000 && !listenCalls.length && !mixCalls.length",
    )
    click(block)
    test(
        "延迟不重复叠加",
        "q('#mix-fit')?.textContent.includes('0:06.125') && q('#mix-fit').textContent.includes('0:07.225')",
    )
    click('[data-delay-step="100"]')
    test(
        "微调 100 毫秒",
        "q('#mix-delay').value==='0.225' && q('#mix-fit').textContent.includes('0:06.225')",
    )
    fill("[data-mix-gain]", -7.3)
    test("滑杆回填增益", "q('#mix-db').value==='-7.3'")
    click("[data-mix-unity]")
    test("增益还原", "+q('#mix-db').value===0")
    fill("#mix-db", -8)
    fill("#mix-delay", 11.125)
    test(
        "截断只提醒不禁用",
        "q('#mix-fit').textContent.includes('截去 225 ms') && q('#mix-delay').validity.valid",
    )
    if number == "final":
        for w, h, theme in SIZES:
            lib.size(c, w, h, theme)
            if w in (320, 390, 1440):
                snap("设置" if w == 1440 else f"设置-{w}")
            print(
                "设置宽度、保存按钮底边与视口",
                w,
                js("""(()=>{const el=q('.au-modal .modal-body');
                return [el.clientWidth,el.scrollWidth,q('.au-modal [type=submit]').getBoundingClientRect().bottom,innerHeight]})()"""),
            )
            test(
                f"{w} 设置无横溢",
                """(()=>{const panel=q('.au-modal .modal-body'),ok=q('.au-modal [type=submit]'),rect=ok.getBoundingClientRect();
                    return panel.scrollWidth<=panel.clientWidth+1 && rect.bottom<=innerHeight+1 &&
                        ok.contains(document.elementFromPoint(rect.left+rect.width/2,rect.top+rect.height/2));})()""",
            )
        lib.size(c, 1440, 900)
    fill("#mix-delay", 12)
    test(
        "入点等于片尾拦截",
        "!q('#mix-delay').validity.valid && q('#mix-fit').textContent.includes('早于片尾')",
    )
    click(".au-modal [type=submit]")
    test("越界不发送", "!mixCalls.length && !!q('.au-modal')")
    click(".au-modal [name=enabled]")
    test(
        "转为备选解除越界拦截",
        "q('#mix-delay').validity.valid && q('#mix-fit').textContent.includes('备选')",
    )
    click(".au-modal [name=enabled]")
    fill("#mix-delay", 0.25)
    js("window.mixMode='wrong'")
    click(".au-modal [type=submit]")
    test(
        "错片回执不清草稿",
        "q('.au-modal .modal-err')?.textContent.includes('不符') && q('#mix-delay').value==='0.25'",
    )
    click(".au-modal [data-dismiss]")
    click(block)
    click(".au-modal [data-draft-action=resume]")
    test(
        "草稿同步预览",
        "q('#mix-fit').textContent.includes('0:06.250') && +q('[data-mix-gain]').value===-8",
    )

    js("window.mixMode='hold'")
    click(".au-modal [type=submit]")
    test(
        "保存锁定",
        "typeof window.releaseMix==='function' && q('.au-modal [type=submit]').disabled && q('.au-modal .modal-body').inert",
    )
    js("q('.au-modal form').requestSubmit()")
    test("保存不能重复发起", "mixCalls.length===2")
    js("window.mixMode='';window.releaseMix()")
    test("保存后真实更新", f"""!q('.au-modal') && q('{block}')?.title.includes('-8 dB')""", 10)
    desk = bc.api(fixture["path"] + "/desk", token)
    current = next(t for t in desk["tracks"] if t["clip_id"] == chime)
    assert (current["offset_ms"], current["start_ms"], current["gain_db"]) == (250, 6250, -8), (
        current
    )
    print("通过 后端复读音量与时间", current)
    fill("#au-start", 13.125)
    js("q('[data-listener]').muted=true")
    click("[data-mix-listen]")
    test(
        "真实混音时长与起点",
        f"""q('[data-listener]').readyState>=1 && Math.abs(q('[data-listener]').duration-4.875)<0.002 &&
                listenCalls.length===1 && listenCalls[0].start_ms===13125 && listenCalls[0].revision==='{desk["revision"]}'""",
        25,
    )
    print("混音实测", js("q('[data-listener]').duration"))
    test(
        "混音播放推动指针",
        """!q('[data-listener]').paused && parseFloat(q('.au-headline i').style.left)>73 &&
            q('[data-mix-status]').textContent.includes('0:13.125') && q('[data-mix-listen]').textContent.includes('暂停')""",
    )
    click("[data-mix-listen]")
    test(
        "时间线上暂停",
        "q('[data-listener]').paused && q('[data-mix-listen]').textContent.includes('继续')",
    )
    fill("[data-mix-ruler]", 9000)
    test(
        "移动时间尺释放旧试听",
        """!q('[data-listener]').hasAttribute('src') && parseFloat(q('.au-headline i').style.left)===50 &&
            q('[data-mix-listen]').textContent.includes('试听') && listenCalls.length===1""",
    )
    click(block)
    change = dict(
        clip_id=chime, enabled=True, offset_ms=12000, gain_db=-15, revision=current["revision"]
    )
    bc.api(fixture["path"] + "/mix", token, "PATCH", dict(changes=[change]))
    fill("#mix-db", 9)
    click(".au-modal [type=submit]")
    test(
        "同一片段并发冲突保留输入",
        "q('.au-modal .modal-err')?.innerText.includes('音轨已变化') && +q('#mix-db').value===9",
    )
    assert (
        next(
            t for t in bc.api(fixture["path"] + "/desk", token)["tracks"] if t["clip_id"] == chime
        )["gain_db"]
        == -15
    )
    print("通过 过期设置未覆盖新值")
    click(".au-modal [data-dismiss]")
    click(".au-desk [data-reload]")
    test(
        "历史越界片段不可试听",
        f"""!q('{block}') && q('[data-mix-listen]')?.disabled &&
        q('[data-mix-filter=issues]')?.textContent.includes('2')""",
    )
    click("[data-mix-filter=issues]")
    click(f'[data-mix-row="{chime}"] [data-level]')
    test(
        "旧草稿不可覆盖新版本",
        "!q('[data-draft-action=resume]') && !q('#mix-delay').validity.valid && +q('#mix-db').value===-15",
    )
    click('[data-delay-step="0"]')
    click(".au-modal [type=submit]")
    test(
        "越界片段可直接修复",
        f"""!q('.au-modal') && q('{block}')?.title.includes('0:06.000') &&
        !q('[data-mix-listen]').disabled && q('[data-mix-filter=issues]').textContent.includes('1')""",
        10,
    )
    js("""(async()=>{
      const {store}=await import('/js/store.js'), original=store.can.bind(store);
      store.can=key=>!['audio:write','job:read'].includes(key)&&original(key);
      const {renderView}=await import('/js/router.js');
      await renderView('audio',{sub:0});
    })()""")
    test("只读仍可查看", f"!!q('{block}') && !q('#audio-add')")
    test(
        "无查看作业权限时仅定位",
        """!q('[data-mix-listen]') && q('[data-mix-window]').textContent.includes('当前位置') &&
            q('.au-timeline').textContent.includes('混音试听需要查看作业的权限')""",
    )
    click(block)
    test(
        "只读无提交入口",
        "q('#mix-delay').disabled && q('#mix-db').disabled && !q('.au-modal [type=submit]')",
    )
    test("未创建生成任务与无脚本异常", "!calls.includes('/api/jobs') && !window.__errs.length")


MUTATIONS = [
    (
        "audio-timeline.js",
        "c.status === 'ready' && c.mix_enabled",
        "c.status === 'ready'",
        "已入混和备选分开",
    ),
    ("audio-timeline.js", "endOf(c)-total", "total-endOf(c)", "配乐截断精确到毫秒"),
    (
        "audio-timeline.js",
        "seek(Number(ruler.value))",
        "seek(Number(ruler.value)+1)",
        "时间尺换算秒",
    ),
    ("audio-level.js", "c.start_ms - c.offset_ms", "c.start_ms", "延迟不重复叠加"),
    ("audio-level.js", "start>=total", "start>total", "入点等于片尾拦截"),
    ("audio-editor.js", "saved?.id!==change.clip_id", "false", "错片回执不清草稿"),
]


def exercise(args, front=None):
    with bc.isolated_browser(RECORD, frontend=front) as (c, token), closing(c.s):
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        fixture = seed(token)
        if args.mutations:
            for i, (file, source, wrong, title) in enumerate(MUTATIONS):
                path = front / "js/workspace" / file
                original = path.read_text()
                assert original.count(source) == 1, source
                path.write_text(original.replace(source, wrong))
                try:
                    check(c, token, fixture, i)
                except AssertionError as e:
                    if not e.args or e.args[0][0] != title:
                        raise
                    print("精确拦截", title, flush=True)
                else:
                    raise AssertionError("漏拦 " + title)
                finally:
                    path.write_text(original)
        check(c, token, fixture, "final", args.screenshots, bool(args.before))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--before", type=Path)
    group.add_argument("--mutations", action="store_true")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="1", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1"
    )
    os.environ.pop("FASTVIDEO_CHECK_VOICES", None)
    if args.mutations:
        with tempfile.TemporaryDirectory() as temp:
            exercise(args, shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "frontend"))
    else:
        exercise(args, args.before)
