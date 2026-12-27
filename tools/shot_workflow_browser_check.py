"""13B 隔离 Chrome 验收。临时数据库、禁用 Worker，无需任何 GPU 或付费请求。"""
import argparse
import base64
import json
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {"遗失单镜替换": "预览没有带入替换图"}


def verify(c, token, out):
    from config import FILES_DIR
    from db import get_conn
    from repositories.content import shots, episodes
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs
    from repositories.projects import projects

    def wait(expr):
        assert bc.wait_for(c, expr, timeout=12), (expr, c.eval("document.body.innerText.slice(-470)"),
            c.eval("q('[data-wf-status]')?.innerText"), c.eval("window.__errs"))

    def choose(selector, value):
        c.eval(f"pick({json.dumps(selector)}, {json.dumps(str(value))})")
        if selector == "#wf-preset":
            wait("!q(\'[data-wf-editor]\').inert")

    def click(selector):
        c.eval(f"q({json.dumps(selector)}).click()")

    def open_shot(sid, step):
        c.cmd("Page.navigate", url=bc.BASE + f"/?wf={step}#shot/0/a{sid}")
        wait(f"location.search==='?wf={step}' && !!window.q && !!q('#sw-workflows')")
        c.eval("q('#sw-workflows').open=true")
        wait("!!q('#wf-preset') && !q('[data-wf-editor]').inert")

    pid = bc.api("/api/projects", token, "POST", {"name": "十三批 · 雪夜试镜"})["id"]
    projects.mark_opened(pid)
    eid = episodes.create(pid, "雪夜听笛")["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
    engine_instances.create(dict(engine_code="comfyui", display_name="本地离线验收",
                                 endpoint=f"http://127.0.0.1:{bc.mc.H.free_port()}"))
    first, last, other = (f"shots/{pid}/{name}.png" for name in ("first", "last", "other"))
    for path in (first, last, other):
        dest = FILES_DIR / path
        dest.parent.mkdir(exist_ok=True, parents=True)
        dest.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="))
    sid = shots.create(eid, "沈遥停步", "固定机位，沈遥停步", 3, [], first_frame_image=first, last_frame_image=last)["id"]
    second = shots.create(eid, "雪林", "雪中笛声", 3, [], first_frame_image=other)["id"]
    with get_conn() as conn:
        old = conn.execute("""INSERT INTO job(project_id,episode_id,shot_id,capability,kind,execution_mode,
            provider_code,model_code,status) VALUES (?,?,?,'video','video_local','local','mock','mock-1','succeeded')""",
            (pid, eid, sid)).lastrowid
    open_shot(sid, 1)
    assert c.eval("qa('#wf-preset option').map(o=>o.textContent).join('/')") == "国漫 CG/真人影视/日系赛璐璐/国风水墨"
    for style in ("film", "cel", "ink"):
        choose("#wf-preset", style)
        assert c.eval("q('#wf-style').value") == style
        assert c.eval("!!q('[data-source=\"1\"]')") == (style != "film")
    choose("#wf-model", "ltx")
    wait("visible(q('[data-d-ok]'))")
    click("[data-d-ok]")
    wait("!q('[data-number=steps]') && !q('[data-wf-editor]').inert")
    click("[data-wf=preview]")
    wait("q('.wf-preview').innerText.includes('LTX-2.5')")
    choose("#wf-model", "wan")
    click("[data-wf=add]")
    choose("textarea[data-value]", "稳住后握紧玉笛")
    click("[data-block]:last-child [data-wf=up]")
    choose("[data-number=frames]", 33)
    choose("#wf-name", "雪夜 · 取笛")
    choose('[data-image="0"]', "last")
    choose('[data-image="1"]', "first")
    click("[data-wf=preview]")
    wait("!q('.wf-preview').hidden && !q('[data-wf-editor]').inert")
    preview = c.eval("q('.wf-preview').innerText")
    assert preview.index(last) < preview.index(first), "预览没有带入替换图"
    assert "稳住后握紧玉笛" in preview and "33 帧" in preview and "国风水墨" in preview
    for width in (390, 1360):
        bc.viewport(c, width, 960)
        c.eval("q('#sw-workflows').scrollIntoView({block:'start'})")
        assert c.eval("q('#sw-workflows').scrollWidth<=q('#sw-workflows').clientWidth+1"), width
        bc.capture(c, out, f"editor-{width}")
    click("[data-wf=save]")
    wait("!!q('[data-wf=update]') && !q('[data-wf-editor]').inert")
    saved = c.eval("q('#wf-preset').value")
    assert saved.isdigit()
    open_shot(second, 2)
    choose("#wf-preset", saved)
    click("[data-wf=preview]")
    wait("q('.wf-preview').innerText.includes('other.png') && !q('[data-wf-editor]').inert")
    assert not c.eval("q('.wf-preview').innerText.includes('last.png')")
    click("[data-wf=copy]")
    click("[data-wf=left]")
    click("[data-wf=drop]")
    assert c.eval("qa('[data-stage]').length") == 2
    click("[data-wf=update]")
    wait("q('[data-wf-status]').innerText.includes('v2')")
    assert jobs.ids_for_project(pid) == [old]
    print("PASS 四画风、模型切换、提示模块、临时换图、双视口、保存更新与跨镜绑定")
    open_shot(sid, 3)
    choose("#wf-preset", saved)
    choose('[data-image="0"]', "last")
    choose('[data-image="1"]', "first")
    choose("#wf-rework", old)
    click("[data-wf=apply]")
    wait("!!q('#jm-prompt') && q('#jm-prompt').value.includes('稳住后握紧玉笛')")
    wait("visible(q('#jm-submit'))")
    assert c.eval("q('#jm-rework-context').innerText").find(f"#{old}") >= 0
    assert c.eval("q('[data-param=image]').value") == last
    assert c.eval("q('[data-param=last_frame_image]').value") == first
    assert jobs.ids_for_project(pid) == [old]
    click("#jm-cancel")
    wait("visible(q('[data-resume-draft]'))")
    c.cmd("Page.navigate", url=bc.BASE + "/?wf=draft#generate")
    wait("location.search==='?wf=draft' && !!window.q && visible(q('[data-resume-draft]'))")
    click("[data-resume-draft]")
    wait("visible(q('#jm-submit')) && q('#jm-prompt').value.includes('握紧玉笛')")
    assert c.eval("q('[data-param=last_frame_image]').value") == first
    click("#jm-submit")
    wait("!visible(q('#jm-prompt')) || !!q('#jm-error')?.innerText")
    ids = jobs.ids_for_project(pid)
    assert len(ids) == 2, (ids, c.eval("q('#jm-error')?.innerText"), c.eval("window.__errs"))
    job = jobs.get(next(k for k in ids if k != old))
    params = json.loads(job["params_json"])
    assert (job["shot_id"], job["rework_of_job_id"], job["status"]) == (sid, old, "queued")
    assert (params["seed"], params["frames"], params["image"], params["last_frame_image"]) == (121104, 33, last, first)
    assert "国风水墨" in job["prompt_snapshot"] and "稳住后握紧玉笛" in job["prompt_snapshot"]
    assert shots.get(sid)["first_frame_image"] == first and shots.get(second)["first_frame_image"] == other
    assert jobs.get(old)["status"] == "succeeded"
    assert not c.eval("window.__errs?.length"), c.eval("window.__errs")
    print("PASS 关闭并重开草稿、仅提交本镜一次，作业保留来源、实际参数和提示，原镜和邻镜未变")

    open_shot(sid, 4)
    choose("#wf-preset", "ink")
    click('[data-stage="0"]')
    choose('[data-source="0"]', "first")
    choose('[data-source="1"]', "last")
    click("[data-wf=apply]")
    wait("visible(q('#jm-prompt')) && q('#jm-capability').value==='image'")
    assert c.eval("q('[data-param=image]').value") == first
    assert c.eval("q('[data-param=image2]').value") == last
    assert "qwen_image_2.1" in c.eval("q('[data-param=checkpoint]').value")
    assert "国风水墨" in c.eval("q('#jm-prompt').value")
    assert jobs.ids_for_project(pid) == ids
    open_shot(second, 5)
    choose("#wf-preset", "film")
    click("[data-wf=apply]")
    wait("visible(q('#jm-prompt')) && q('#jm-workflow')?.value.includes('SaveVideo')")
    assert c.eval("q('[data-param=output_node]').value") == "42"
    assert c.eval("q('[data-param=image]').value") == other
    assert c.eval("!q('[data-param=last_frame_image]').value")
    assert "真人电影摄影" in c.eval("q('#jm-prompt').value")
    assert jobs.ids_for_project(pid) == ids
    print("PASS 实际生成表单收到 Qwen 多图和 LTX 单图音画，未额外入队")


def sample_check(c, token, folder, out):
    """取已有项目样片作本机输入，跨角色套用同一预设。"""
    from shutil import copyfile
    from config import FILES_DIR
    from repositories.content import assets, episodes, shots
    from repositories.jobs import jobs
    from runners_pkg.comfyui_workflow import _comfyui_workflow_payload

    pid = bc.api("/api/projects", token, "POST", {"name": "组合工作流验收"})["id"]
    eid = episodes.create(pid, "镜头试拍")["id"]
    bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))

    def attach(src, rel):
        dest = FILES_DIR / rel
        dest.parent.mkdir(exist_ok=True, parents=True)
        copyfile(folder / src, dest)
        return rel

    rows = []
    for code, who, where, action in [
        ("tide", "岑听澜", "海岸", "右手取下潮汐盘，低头查看盘面"),
        ("rain", "紫衣剑客", "雨夜回廊", "近景，紫衣剑客抬眼向对方反问"),
    ]:
        ids = []
        for kind, title in (("character", who), ("scene", where), ("prop", "潮汐盘")):
            if kind == "prop" and code == "rain":
                continue
            aid = assets.create(pid, kind, title, "", "")["id"]
            ids.append(aid)
            names = ["hanging", "held"] if kind == "prop" else [f"{code}-{kind}"]
            for name in names:
                assets.add_image(aid, attach(f"media/{name}.png", f"{aid}/{name}.png"))
        shot = shots.create(eid, action, action, 3, ids, camera_move="固定",
            first_frame_image=attach(f"gpu/{code}-first.png", f"shots/{pid}/{code}-first.png"),
            last_frame_image=attach(f"gpu/{code}-end.png", f"shots/{pid}/{code}-end.png"))
        endpoint = f"/api/shots/{shot['id']}/workflows"
        library = bc.api(endpoint, token)
        for item in library["builtins"]:
            spec = item["definition"]
            for stage in spec["stages"]:
                if stage["model"] == "qwen":
                    stage["refs"] = ["character", "scene", "prop" if code == "tide" else "none"]
                plan = bc.api(endpoint + "/preview", token, "POST",
                              dict(style=spec["style"], stage=stage, revision=shot["revision"]))
                video = plan["route"]["capability"] == "video"
                params = plan["params"]
                assert who in plan["prompt"] and where in plan["prompt"] and params["seed"] == 121104
                assert ("潮汐盘" in plan["prompt"]) == (code == "tide")
                if video and code == "rain":
                    assert "Both feet" not in plan["prompt"], "雨夜人脸近景不应要求全身入镜"
                graph = _comfyui_workflow_payload(plan["prompt"], params, init_filename="first.png", video=video)
                slots = [params[key] for key in ("image", "image2", "image3", "last_frame_image") if params.get(key)]
                assert len(slots) == sum(1 for node in graph.values() if node["class_type"] == "LoadImage")
                rows.append(dict(shot=action, style=item["name"], module=stage["title"], model=stage["model"],
                                 seed=params["seed"], slots=slots, prompt=plan["prompt"],
                                 negative=params.get("negative_prompt", ""), nodes=len(graph)))
        c.cmd("Page.navigate", url=bc.BASE + f"/?show={code}#shot/0/a{shot['id']}")
        assert bc.wait_for(c, f"location.search==='?show={code}' && !!window.q && !!q('#sw-workflows')")
        c.eval("q('#sw-workflows').open=true")
        assert bc.wait_for(c, "!!q('#wf-preset')")
        if code == "tide":
            for command in (
                "pick('#wf-preset','ink')", "q('[data-stage=\"0\"]').click()",
                "pick('[data-source=\"1\"]','scene')", "pick('[data-source=\"2\"]','prop')",
                """pick('[data-image="2"]',qa('[data-image="2"] option').find(x=>x.textContent.includes('潮汐盘 · 图 2')).value)""",
                "q('[data-wf=preview]').click()",
            ):
                assert bc.wait_for(c, "!q('[data-wf-editor]').inert")
                c.eval(command)
            assert bc.wait_for(c, "q('.wf-preview')?.innerText.includes('held.png')")
        else:
            c.eval("q('[data-wf=preview]').click()")
            assert bc.wait_for(c, "q('.wf-preview')?.innerText.includes('rain-end.png')")
        bc.viewport(c, 1440, 1230)
        c.eval("q('#sw-workflows').scrollIntoView({block:'start'});q('#sw-workflows').parentElement.closest('main')?.scrollBy(0,-70)")
        assert bc.wait_for(c, "qa('.wf-ref img').length>=2 && qa('.wf-ref img').every(i=>i.naturalWidth>0)")
        bc.capture(c, out, code)
    assert len(rows) == 16 and not jobs.ids_for_project(pid)
    if out:
        (out / "plans.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print("PASS 海岸、雨夜各四画风 × 两模块共 16 份节点图，三图独立绑定、替换道具与首尾帧预览，未送单")


def main(out, frontend=None, samples=None):
    recorder = bc.FORM_RECORDER + """
      // 覆盖自绘长选项在横竖屏间重排。
      if (!localStorage.getItem('fv.theme')) localStorage.setItem('fv.theme','night');
      window.pick=(s,value)=>{const el=q(s);el.value=value;
        for (const ev of ['input','change']) el.dispatchEvent(new Event(ev,{bubbles:true}));};
    """
    with bc.isolated_browser(recorder, frontend=frontend) as (c, token):
        if samples:
            sample_check(c, token, samples, out)
        else:
            verify(c, token, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--samples", type=Path, help="可选的海岸与雨夜复跑目录，含 gpu 和 media")
    parser.add_argument("--mutation", action="store_true")
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend("js/shot-workflows.js", "overrides: state.overrides[state.index]",
                                 "overrides: {}") as changed:
            try:
                main(None, changed)
            except AssertionError as exc:
                assert "预览没有带入替换图" in str(exc), exc
                print("PASS 已拦截单镜替换丢失")
            else:
                raise AssertionError("未拦截单镜替换丢失")
    else:
        main(args.out, samples=args.samples)
