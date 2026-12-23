"""14 批。已签前镜剪点、四状态、三段合片、四路对比与跨刷新回退。临时库，无外部推理。"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

import production_browser_check as bc


def verify(c, token, out, samples, style):
    import jobfiles
    import services
    from config import FILES_DIR
    from repositories.content import assets, episodes, shots
    from repositories.jobs import jobs
    from repositories.projects import projects
    from repositories.reviews import reviews
    from composition.validators import inspect

    film = style == "film"
    fps = 24 if film else 16
    frames = 3*fps + 1

    def wait(expr, label):
        assert bc.wait_for(c, expr, timeout=14), (label, expr, c.eval("""[location.hash,window.__errs,
            q('[data-wf-status]')?.textContent,q('[data-cut-status]')?.textContent,
            q('[data-cut-note]')?.textContent,document.body.innerText.slice(-240)]"""))

    def click(selector):
        target = json.dumps(selector)
        wait(f"!!q({target}) && !q({target}).disabled", selector)
        c.eval(f"q({target}).click();true")

    def choose(selector, value):
        c.eval(f"pick({json.dumps(selector)},{json.dumps(str(value))})")
        wait("!q('[data-wf-editor]')?.inert", "编辑器响应")

    def visit(n):
        c.cmd("Page.navigate", url=bc.BASE + f"/?flute={n}#shot/0/a{sid}")
        wait(f"location.search==='?flute={n}' && !!window.q && !!q('#sw-workflows')", "载入工作台")

    def open_board():
        c.eval("q('#sw-workflows').open=true")
        wait("!!q('.wf-flute') && !q('[data-wf-editor]').inert", "载入状态图")
        if style != "cg":
            choose("#wf-preset", style)
        c.eval("q('.wf-flute').open=true")

    uid = bc.mc._admin_id()
    pid = bc.api("/api/projects", token, "POST", {"name": "沈遥 · 取笛离线验收"})["id"]
    projects.mark_opened(pid)
    eid = episodes.create(pid, "雪中笛声")["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))

    def ff(*args):
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *map(str, args)], check=True)

    def media(target, name, color):
        if samples:
            shutil.copyfile(samples / "clips" / f"{style}_{name}.mp4", target)
        else:
            ff("-f", "lavfi", "-i", f"color=c={color}:s=640x480:r={fps}:d=3.06", "-c:v", "libx264", target)

    def add(shot, name, color, *, params=None, leg=None, sign=True):
        job = jobs.create(dict(project_id=pid, episode_id=eid, shot_id=shot, capability="video", kind="video_local",
            execution_mode="local", provider_code="comfyui" if leg is not None else "mock", model_code="test",
            adapter_version="test", prompt_snapshot="旧样片用于本地验收", params=params or {}, input_refs=[], created_by=uid))
        jid = job["id"]
        assert jobs.claim_next("flute", 60)["id"] == jid
        _, folder = jobfiles.ensure_dirs(jid)
        target = folder / "take.mp4"
        if leg is None:
            media(target, name, color)
        else:
            ff("-ss", str(leg), "-i", source, "-frames:v", str(fps + 1), *(["-c:a", "aac"] if film else ["-an"]), "-c:v", "libx264", target)
        jobs.succeed(jid, "flute", "", [jobfiles.relative(target)], 1)
        if sign:
            approve(jid)
        return jid, target

    def approve(jid):
        reviews.upsert_sign(project_id=pid, target_kind=reviews.JOB, target_id=jid, gate_id=None,
            base_version=services.artifact_version(jobs.get(jid)), anchor="artifact",
            decision="approved", note="仅临时库", user_id=uid)

    prev = shots.create(eid, "停步", "沈遥停步", 3, [])["id"]
    add(prev, "walk", "cyan")
    aid = assets.create(pid, "prop", "浅青玉笛", "", "唯一红穗")["id"]
    first = f"shots/{pid}/master.png"
    master = FILES_DIR / first
    master.parent.mkdir(parents=True, exist_ok=True)
    if samples:
        shutil.copyfile(samples / f"masters/{style}_master.png", master)
    else:
        ff("-f", "lavfi", "-i", "color=c=gray:s=640x480", "-frames:v", 1, master)
    sid = shots.create(eid, "取笛", "沈遥取笛", 3, [aid], first_frame_image=first)["id"]
    original, _ = add(sid, "take", "yellow")
    revised, source = add(sid, "retake", "red")
    refs = []
    for i in range(3):
        path = f"{aid}/state{i}.png"
        target = FILES_DIR / path
        target.parent.mkdir(exist_ok=True)
        if samples:
            ff("-ss", str([1, 1.45, 2.8][i]), "-i", source, "-frames:v", 1, target)
        else:
            color = ["red", "green", "blue"][i]
            ff("-f", "lavfi", "-i", f"color=c={color}:s=640x480", "-frames:v", 1, target)
        assets.add_image(aid, path)
        refs.append(path)
    url = f"/api/shots/{sid}/workflows"
    lib = bc.api(url, token)
    visit(1)
    open_board()
    click("[data-flute=load]")
    wait("qa('[data-stage]').length===8", "四个姿态、三段过渡和整镜")
    click("[data-flute=capture]")
    wait("q('[data-wf-status]').innerText.includes('v1')", "截取前镜工作版")
    for key, ref in zip(["grip", "free", "hold"], refs, strict=True):
        value = next(k for k,v in lib["images"].items() if k.startswith("ref-") and v["path"] == ref)
        choose(f"[data-flute-ref={key}]", value)
    click("[data-flute=save]")
    wait("q('[data-wf-status]').innerText.includes('v2')", "状态图保存")
    wait("qa('.wf-state-grid img').length===4 && qa('.wf-state-grid img').every(i=>i.naturalWidth)", "状态图内容")
    click('[data-stage="5"]')
    click('[data-wf=preview]')
    wait("!q('.wf-preview').hidden && !q('[data-wf-editor]').inert", "状态预览")
    txt = c.eval("q('.wf-preview').innerText")
    assert "121104" in txt and refs[0] in txt
    if film:
        assert refs[1] not in txt and "空腰扣" in txt
    else:
        assert refs[1] in txt and txt.index(refs[0]) < txt.index(refs[1]), "握住到离扣必须绑定相邻状态"
    for width in (390, 1440):
        bc.viewport(c, width, 1000)
        c.eval("q('.wf-flute').scrollIntoView({block:'center'})")
        wait("q('.wf-flute').scrollWidth<=q('.wf-flute').clientWidth+1", "状态图窄屏")
        bc.capture(c, out, f"states-{width}")
    click("[data-flute=overlay]")
    wait("qa('.wf-guide').length===3", "叠看悬挂参照")
    click("[data-flute=zoom]")
    wait("getComputedStyle(q('.wf-contact img')).transform.startsWith('matrix(2,')", "手部放大")
    click("[data-flute=overlay]")
    bc.capture(c, out, "hands")
    assert shots.get(sid)["first_frame_image"] == first
    print("PASS 前镜交接、四状态、首尾顺序与双视口", flush=True)
    state = bc.api(url + "/flute?style="+style, token)
    assert state["version"] == 2
    legs = []
    for i, stage in enumerate(state["stages"][4:7]):
        args = bc.api(url+"/preview", token, "POST", dict(style=style, stage=stage, revision=lib["revision"],
                                                        board_version=state["version"]))
        jid, _ = add(sid, "retake", "red", params=args["params"], leg=i, sign=False)
        legs.append(jid)
    visit(2)
    open_board()
    wait("qa('.wf-state-grid img').length===4", "刷新保留状态图")
    for i, jid in enumerate(legs):
        choose(f'[data-leg="{i}"]', jid)
    click("[data-flute=join]")
    wait(f"q('[data-wf-status]').innerText.includes('{frames} 帧')", "拼成待审候选")
    joined = max(jobs.ids_for_project(pid))
    result = jobs.get(joined)
    media_path = jobfiles.artifact_at(result["result_paths_json"], 0)
    info = inspect(media_path, timings=True)
    assert info["frames"] == frames and info["has_audio"] == bool(film and samples)
    print(style, frames, "audio", info["has_audio"])
    assert not shots.get(sid)["adopted_video_json"]
    if out and samples:
        shutil.copyfile(media_path, out / "offline-reassembly.mp4")
    print("PASS 三段合片为独立待审候选，未代签", flush=True)

    def compare():
        click('[data-panel=preview]')
        click('[data-open-cut]')
        wait("qa('.wb-ab-pane video').length===4 && qa('.wb-ab-pane video').every(v=>v.readyState>=2)", "四路媒体")

    visit(3)
    compare()
    assert c.eval("q('[data-pane=a] [data-adopt]').disabled"), "未签合片禁止采用"
    for side, job_id in zip("bcd", [revised, original, legs[1]], strict=True):
        choose("#sw-ab-sel-" + side, job_id)
    wait("qa('.wb-ab-pane video').every(v=>v.readyState>=2)", "切换候选")
    choose("#sw-ab-rate", "0.5")
    click("#sw-ab-toggle")
    wait("qa('.wb-ab-pane video').every(v=>v.playbackRate===0.5 && v.currentTime>.05)", "四路同步半速")
    click("#sw-ab-toggle")
    click("#sw-ab-zoom")
    wait("qa('.wb-ab-pane video').every(v=>getComputedStyle(v).transform.startsWith('matrix(2,'))", "四路手部放大")
    click("#sw-ab-zoom")
    bc.capture(c, out, "compare")
    bc.viewport(c, 390, 844)
    wait("q('#sw-ab-modal .modal-body').scrollWidth<=q('#sw-ab-modal .modal-body').clientWidth+1", "四路窄屏")
    bc.viewport(c, 1440, 1000)
    for side, jid in [('c',original), ('b',revised)]:
        click(f"[data-pane={side}] [data-adopt]")
        wait(f"q('[data-cut-status]').textContent.includes('已采用 #{jid} ')", "签字选用")
    click("#sw-ab-close")
    wait(f"q('.cut-tools')?.textContent.includes('本集采用 #{revised}')", "选用已保存")
    visit(4)
    click('[data-panel=preview]')
    wait("!!q('[data-cut-history]')", "刷新保留历史")
    assert f"#{original}" in c.eval("q('[data-cut-history]').selectedOptions[0].textContent"), "历史首项必须是刚才的原版"
    click('[data-cut-restore]')
    wait("visible(q('[data-d-ok]'))", "回退确认")
    click('[data-d-ok]')
    wait(f"q('.cut-tools')?.textContent.includes('本集采用 #{original}')", "回退到原版")
    assert json.loads(shots.get(sid)["adopted_video_json"])["job_id"] == original
    assert len(jobs.ids_for_project(pid)) == 7
    assert not c.eval("window.__errs?.length"), c.eval("window.__errs")
    print("PASS 四路半速、未签禁用、采用两版、刷新回退，原作业保留")


MUTATIONS = {
    "回退串版": ("js/shot-comparison.js", "const list = d.videos.cut_history || [];",
             "const list = [...(d.videos.cut_history || [])].reverse();", "历史首项必须是刚才的原版"),
}


def run(args, frontend=None):
    recorder = bc.FORM_RECORDER + """
      window.pick=(s,value)=>{const el=q(s);el.value=value;
        for (const ev of ['input','change']) el.dispatchEvent(new Event(ev,{bubbles:true}));};
    """
    with bc.isolated_browser(recorder, frontend=frontend) as (c, token):
        verify(c, token, args.out, args.samples, args.style)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--samples", type=Path, help="可选的 13C 交付目录，用旧片做回放夹具")
    parser.add_argument("--style", choices=["cg","film","cel","ink"], default="cg")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    if args.mutation:
        path, before, after, expected = MUTATIONS["回退串版"]
        with bc.mutated_frontend(path, before, after) as modified:
            try:
                run(args, modified)
            except AssertionError as exc:
                assert expected in str(exc), exc
                print("PASS 变异验红", expected)
            else:
                raise AssertionError("未拦截历史顺序反转")
    else:
        run(args)
