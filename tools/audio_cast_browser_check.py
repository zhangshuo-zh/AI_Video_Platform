"""角色声线回归。独立空库、测试音与真实档案，禁止向生成队列提交。"""

import argparse
import json
import os
import shutil
import tempfile
import time
from contextlib import closing
from pathlib import Path

import library_touch_browser_check as lib
import production_browser_check as bc
from desktop_audio_sample import seed_audio


def seed(token):
    from repositories.content import assets, profiles

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    project = post("/api/projects", name="潮汐异动", description="", tags=[])
    episode = post(f"/api/projects/{project}/episodes", title="海岸六镜")

    def role(name, voice="", shared=False, aliases=None):
        person = assets.create(None if shared else project, "character", name, "", "", aliases)[
            "id"
        ]
        if voice:
            profiles.upsert(
                person,
                biography="听潮人",
                personality="沉着",
                growth_arc="",
                text_prompt="",
                tts_voice=voice,
                tts_rate=0.92,
                tts_mood="放轻语气",
            )
        return person

    hero = role("岑听澜")
    local = role("沈遥", "温和低声")
    guest = role("沈遥", "清越少女音", shared=True)
    alias = role("沈先生", "略带沙哑", aliases=["岑听澜"])
    # 按资产名排序时主讲人位于第四行，检验超出可见区域的角色能否随镜头浮到首行。
    role("云舟")
    role("南乔", "沧桑的男声")
    role("唐原", "沉稳的少年音")
    shots = [
        post(
            f"/api/episodes/{episode}/shots",
            summary=title,
            prompt="傍晚的码头",
            duration=3,
            asset_ids=ids,
        )
        for title, ids in [
            ("潮声初起", [local]),
            ("两位同名的旅人", [local, guest]),
            ("隔岸相望", [alias]),
            ("逆光回眸", [hero]),
            ("渔船靠岸", [guest]),
            ("余晖散尽", []),
        ]
    ]
    seed_audio(project, episode, [(sid, None) for sid in shots], hero, bc.mc._admin_id())
    bc.api("/api/context", token, "PUT", {"project_id": project, "episode_id": episode})
    return dict(
        project=project,
        episode=episode,
        shots=shots,
        hero=hero,
        local=local,
        guest=guest,
        alias=alias,
    )


def visit(c, url=None):
    # Page.reload 可能在旧文档销毁前返回。等待新文档提交后才向其发送 Runtime.evaluate。
    def loader():
        return c.cmd("Page.getFrameTree")["frameTree"]["frame"]["loaderId"]

    old = loader()
    origin = c.eval("performance.timeOrigin")
    if url:
        c.cmd("Page.navigate", url=url)
    else:
        c.cmd("Page.reload", ignoreCache=True)
    deadline = time.monotonic() + 8
    while loader() == old:
        if time.monotonic() >= deadline:
            raise AssertionError("音频页未切换文档")
        time.sleep(0.05)
    lib.wait(
        c,
        f"performance.timeOrigin!=={origin} && document.readyState==='complete' && window.q && !!q('.au-bound')",
    )


def exercise(c, token, fixture, run, shots=None, old=False):
    js = c.eval
    hero, local, guest, sids = (fixture[k] for k in ("hero", "local", "guest", "shots"))
    name = "声线-" + ("改前-" if old else "改后-")

    def check(label, cond):
        if bc.wait_for(c, "Boolean(" + cond + ")") is not True:
            raise AssertionError(
                (
                    label,
                    js("""[location.hash,window.__errs,q('[data-cast-note]')?.textContent,
            q('.au-modal')?.innerText.slice(0,100),q('#audio-speaker')?.value,q('.au-voices')?.innerText.slice(0,120)]"""),
                )
            )
        print("通过", label)

    def click(selector):
        js("q(" + json.dumps(selector) + ").click()")

    def input(selector, val):
        js(f"""(()=>{{const el=q({json.dumps(selector)});el.value={json.dumps(val)};
            el.dispatchEvent(new Event('input',{{bubbles:true}}))}})()""")

    def voice(aid):
        return f'[data-voice="{aid}"]'

    def cast(aid):
        return f'[data-cast="{aid}"]'

    def cue(i):
        return f'[data-cue="{sids[i - 1]}"]'

    bc.viewport(c, 1440, 900)
    # 同一空库的不同变异共享标签页，只清理上轮台词草稿。
    js(f"""if(location.origin==={json.dumps(bc.BASE)}) {{
        for (const key of Object.keys(sessionStorage)) {{
            if(key.includes(':draft-audio:')) sessionStorage.removeItem(key);
        }}
    }}""")
    visit(c, bc.BASE + f"/?cast={run}#audio/0/a{sids[3]}")
    check(
        "第 4 镜对应角色",
        f"""q('.au-bound')?.dataset.person==='{hero}' && q('[data-scope]')?.textContent.includes('第 4 镜')""",
    )
    widths = [
        (1440, 900, "day"),
        (1280, 800, "night"),
        (2560, 1440, "day"),
        (1024, 768, "night"),
        (820, 1180, "day"),
        (390, 844, "night"),
        (320, 568, "day"),
    ]
    for w, h, theme in widths if shots else widths[:1]:
        lib.size(c, w, h, theme)
        js("q('.au-side').scrollIntoView({block:'center',behavior:'instant'})")
        values = js("""(()=>{
          const box=el=>el.getBoundingClientRect(),list=q('.au-voices'),role=q('.au-bound');
          return [Math.round(box(role).top-box(list).top),Math.round(box(role).bottom-box(list).bottom),
                  document.documentElement.scrollWidth-innerWidth, list.scrollWidth-list.clientWidth];
        })()""")
        print("绑定位置", w, values)
        if not old:
            check(
                f"{w} 本镜角色直接可见且无横溢",
                json.dumps(0 <= values[0] <= 4 and values[1] <= 0 and max(values[2:]) <= 1),
            )
        bc.capture(c, shots, name + str(w))
    lib.size(c, 1440, 900)
    if old:
        click(cast(hero))
        print(
            "仅点填入后的暂存",
            js("Object.keys(sessionStorage).some(k=>k.includes(':draft-audio:'))"),
        )
        click(cue(1))
        click(cast(guest))
        print("选中同名共享角色后实际填入", js("q('#audio-speaker').value"))
        click(voice(hero))
        lib.wait(c, "!!q('.au-modal input[name=voice]')")
        bc.capture(c, shots, name + "档案")
        return
    validate(c, token, fixture, shots, check, click, input, voice, cast, cue)


def validate(c, token, fixture, shots, check, click, input, voice, cast, cue):
    js = c.eval
    hero, local, guest, alias, sids = (
        fixture[k] for k in ("hero", "local", "guest", "alias", "shots")
    )
    act = "#audio-speaker"
    note = "q('[data-cast-note]')"
    visible_ids = "qa('[data-person]:not([hidden])').map(el=>+el.dataset.person)"
    initial = bc.api("/api/assets/%s/character-profile" % hero, token)
    check("键盘顺序优先本镜", f"q('.au-voices button')===q('{voice(hero)}')")
    check(
        "同名显示资产号和共享标记",
        f"""q('{voice(local)}').innerText.includes('#{local}') &&
      q('{voice(guest)}').innerText.includes('#{guest}') && q('{voice(guest)}').innerText.includes('共享')""",
    )
    click("[data-cast-bound]")
    check("仅看本镜", f"JSON.stringify({visible_ids})==='[{hero}]'")
    input("[data-cast-search]", "放轻")
    check("检索无匹配可恢复", "visible(q('[data-cast-reset]'))")
    click("[data-cast-reset]")
    check("重置后显示全部", f"{visible_ids}.length===7")
    input("[data-cast-search]", "沙哑")
    check("按音色找角色", f"JSON.stringify({visible_ids})==='[{alias}]'")
    input("[data-cast-search]", "短促")
    check("按情绪找角色", f"JSON.stringify({visible_ids})==='[{hero}]'")
    input("[data-cast-search]", "")
    click(cast(hero))
    check(
        "仅点填入也暂存姓名",
        """q('#audio-speaker').value==='岑听澜' &&
       Object.entries(sessionStorage).some(([k,v])=>k.includes(':draft-audio:') && JSON.parse(v).value.speaker==='岑听澜')""",
    )
    input("#audio-kind", "narration")
    input("#audio-text", "海面一片寂静。")
    input(act, "临时旁白")
    click(cast(hero))
    check(
        "旁白保留类型和正文",
        "q('#audio-speaker').value==='岑听澜' && q('#audio-kind').value==='narration' && q('#audio-text').value==='海面一片寂静。'",
    )
    visit(c)
    check(
        "刷新恢复旁白与说话人",
        "q('#audio-speaker').value==='岑听澜' && q('#audio-kind').value==='narration' && q('#audio-text').value==='海面一片寂静。'",
    )
    click(cue(1))
    check("切镜更新绑定", f"q('.au-bound').dataset.person==='{local}'")
    input("[data-cast-search]", "沈遥")
    check("同名候选并列可核对", f"JSON.stringify({visible_ids})==='[{local},{guest}]'")
    input(act, "保留已填")
    click(cast(guest))
    check(
        "同名不可错选",
        f"q('#audio-speaker').value==='保留已填' && {note}.textContent.includes('#{local}')",
    )
    bc.capture(c, shots, "声线-改后-同名")
    click(cast(local))
    check("允许本镜同名唯一绑定", "q('#audio-speaker').value==='沈遥'")
    input("[data-cast-search]", "")
    click(cue(2))
    input(act, "两人同名")
    click(cast(local))
    check(
        "同镜同名提醒改用别名",
        f"{note}.textContent.includes('同名') && q('#audio-speaker').value==='两人同名'",
    )
    click(cue(3))
    check("浏览新镜不带入上镜说话人", "q('#audio-speaker').value===''")
    input(act, "保留第三镜")
    click(cast(hero))
    check(
        "本镜别名优先",
        f"{note}.textContent.includes('#{alias}') && q('#audio-speaker').value==='保留第三镜'",
    )
    js("""(async()=>{const {api}=await import('/js/api.js');
        const orig=api.assets;
        api.assets=async(...args)=>{
          api.assets=orig;
          const data=await orig(...args);await new Promise(ok=>window.releaseNames=ok);return data;
        };
    })()""")
    click(cast(local))
    lib.wait(c, "typeof window.releaseNames==='function'")
    input(act, "手动改名")
    js("window.releaseNames()")
    check(
        "核对期间不覆盖新输入",
        f"!q('{cast(local)}').disabled && q('#audio-speaker').value==='手动改名'",
    )
    click(cue(5))
    input(act, "旧姓名")
    click(cast(guest))
    check("可填共享角色", "q('#audio-speaker').value==='沈遥'")
    click(voice(guest))
    lib.wait(c, "!!q('.au-modal [name=voice]')")
    check(
        "共享角色在音频页只读",
        "q('.au-modal [name=voice]').disabled && !q('.au-modal [type=submit]') && q('.au-modal').innerText.includes('共享角色')",
    )
    bc.capture(c, shots, "声线-改后-共享")
    click(".au-modal [data-dismiss]")
    click(cue(6))
    input(act, "未绑定")
    click(cast(guest))
    check(
        "无绑定优先项目角色",
        f"{note}.textContent.includes('#{local}') && q('#audio-speaker').value==='未绑定'",
    )
    click("[data-cast-bound]")
    check("本镜无角色可找回", f"visible(q('[data-cast-reset]')) && {visible_ids}.length===0")
    click("[data-cast-reset]")
    click(cue(4))
    js("""(async()=>{const {api}=await import('/js/api.js');
         window.restore=()=>api.assetProfile=orig;
         const orig=api.assetProfile;
         api.assetProfile=async(id,opts)=>({...await orig(id,opts),asset_id:999999});
       })()""")
    click(voice(hero))
    check("拒绝错角色档案", f"!q('.au-modal') && {note}.textContent.includes('不符')")
    js("window.restore()")
    js("""(async()=>{const {api}=await import('/js/api.js');
        const orig=api.assetProfile;
        api.assetProfile=async(id,opts)=>{
          const data=await orig(id,opts);await new Promise(ok=>window.releaseProfile=ok);return data;
        };
    })()""")
    click(voice(hero))
    lib.wait(c, "typeof window.releaseProfile==='function'")
    click(cue(1))
    js("window.restore();window.releaseProfile()")
    check("切镜后忽略迟到声线", f"visible(q('{voice(hero)}')) && !q('.au-modal')")
    click(cue(4))
    click(voice(hero))
    check(
        "独立档案与表演情绪",
        "q('.au-modal [name=voice]')?.value==='清亮女声' && q('.au-modal [name=mood]')?.value.includes('短促') && q('.au-modal [name=rate]')?.value==='1.05'",
    )
    bc.capture(c, shots, "声线-改后-档案")
    if shots:
        lib.size(c, 390, 844, "night")
        check(
            "手机编辑无横溢",
            "q('.au-modal .modal-box').getBoundingClientRect().right<=innerWidth+1 && q('.au-modal .modal-box').scrollWidth<=q('.au-modal .modal-box').clientWidth+1",
        )
        bc.capture(c, shots, "声线-改后-手机档案")
        lib.size(c, 1440, 900)
    input(".au-modal [name=rate]", "2.1")
    check("拒绝超限语速", "!q('.au-modal [name=rate]').validity.valid")
    input(".au-modal [name=rate]", "0.92")
    input(".au-modal [name=voice]", "低沉女声")
    click(".au-modal [data-dismiss]")
    click(voice(hero))
    check("声线草稿可恢复", "visible(q('.au-modal [data-draft-action=resume]'))")
    click(".au-modal [data-draft-action=resume]")
    check(
        "声线与语速同时恢复",
        "q('.au-modal [name=voice]').value==='低沉女声' && q('.au-modal [name=rate]').value==='0.92'",
    )
    click(".au-modal [type=submit]")
    check(
        "保存后更新声线", f"!q('.au-modal') && q('{voice(hero)}')?.textContent.includes('低沉女声')"
    )
    path = f"/api/assets/{hero}/character-profile"
    saved = bc.api(path, token)
    assert saved["version"] != initial["version"] and saved["tts_rate"] == 0.92
    assert all(
        saved[k] == initial[k]
        for k in ["biography", "personality", "growth_arc", "text_prompt", "tts_mood"]
    )
    print("通过 仅写声线与语速，档案其余字段不变")
    click(voice(hero))
    check(
        "重开已清草稿",
        "q('.au-modal [name=voice]')?.value==='低沉女声' && !q('[data-draft-action=resume]')",
    )
    input(".au-modal [name=voice]", "本页改动")
    body = {
        k: saved[k]
        for k in [
            "biography",
            "personality",
            "growth_arc",
            "text_prompt",
            "tts_voice",
            "tts_mood",
            "tts_rate",
        ]
    }
    latest = bc.api(
        path, token, "PUT", dict(body, personality="另一页面修改", seen_version=saved["version"])
    )
    click(".au-modal [type=submit]")
    check(
        "版本冲突保留输入",
        "q('.au-modal [name=voice]')?.value==='本页改动' && !!q('.au-modal .modal-err')?.textContent",
    )
    assert bc.api(path, token)["version"] == latest["version"]
    print("通过 未覆盖并发档案")
    click(".au-modal [data-dismiss]")
    check(
        "声线操作不提交作业",
        "!window.__errs.length && !calls.some(p=>p==='/api/jobs' || p.endsWith('/submit'))",
    )
    js(f"""(async()=>{{
       const {{store}}=await import('/js/store.js'),{{renderView}}=await import('/js/router.js');
       const can=store.can.bind(store);
       store.can=code=>!['asset:write','audio:write'].includes(code) && can(code);
       await renderView('audio',{{sub:2,param:{sids[3]}}});
    }})()""")
    check(
        "只读音画页不提供填入", f"!!q('{voice(hero)}') && !q('#audio-speaker') && !q('[data-cast]')"
    )
    click(voice(hero))
    check(
        "无资产编辑权限只读",
        "q('.au-modal [name=voice]')?.disabled && !q('.au-modal [type=submit]') && !window.__errs.length",
    )


MUTATIONS = [
    (
        "audio-cast.js",
        "(bound ? first : rest).push(el)",
        "rest.push(el)",
        "1440 本镜角色直接可见且无横溢",
    ),
    (
        "audio-cast.js",
        "speaker.dispatchEvent(new Event('input',{bubbles:true}));",
        "",
        "仅点填入也暂存姓名",
    ),
    ("audio-cast.js", "winner!==id", "false", "同名不可错选"),
    ("audio-cast.js", "asset.aliases?.some(alias=>key(alias)===name)", "false", "本镜别名优先"),
    ("audio-editor.js", "&& !voice.shared", "", "共享角色在音频页只读"),
    ("audio-editor.js", "data.asset_id!==voice.asset_id", "false", "拒绝错角色档案"),
]


def run(front, args):
    os.environ["FASTVIDEO_PILOT_DESKTOP_PREPARATION"] = "1"
    os.environ.pop("FASTVIDEO_CHECK_VOICES", None)
    with bc.isolated_browser(lib.RECORD, frontend=front) as (c, token), closing(c.s):
        c.cmd("Network.setCacheDisabled", cacheDisabled=True)
        fixture = seed(token)
        if args.mutations:
            for i, (file, original, bad, expected) in enumerate(MUTATIONS):
                path = (front / "js/workspace" / file).resolve(strict=True)
                assert path.is_relative_to(front.resolve())
                clean = path.read_text()
                assert clean.count(original) == 1, original
                path.write_text(clean.replace(original, bad))
                try:
                    exercise(c, token, fixture, i)
                except AssertionError as exc:
                    if not exc.args or exc.args[0][0] != expected:
                        raise
                    print("精确拦截", expected)
                else:
                    raise AssertionError("漏拦 " + expected)
                finally:
                    path.write_text(clean)
        exercise(c, token, fixture, "final", args.screenshots, bool(args.before))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--mutations", action="store_true")
    group.add_argument("--before", type=Path)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if args.mutations:
        with tempfile.TemporaryDirectory(prefix="fv-cast-") as temp:
            run(shutil.copytree(bc.mc.H.FRONTEND, Path(temp) / "frontend"), args)
    else:
        run(args.before, args)
