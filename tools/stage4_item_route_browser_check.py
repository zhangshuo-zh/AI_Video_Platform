"""同一作业先签蓝片并合成，再改签红片。旧成片与旧问题必须仍定位蓝片。"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from contextlib import closing
from pathlib import Path

import artifact_binding_browser_check as binding
import production_browser_check as bc

RECORDER = (
    binding.RECORDER
    + """
window.isRed=v=>{
  if (!v || v.readyState<2) return false;
  const ctx=document.createElement('canvas').getContext('2d');
  ctx.drawImage(v,0,0,1,1);
  const [r,g,b]=ctx.getImageData(0,0,1,1).data;
  return r>220 && g<20 && b<20;
};
window.loadedPair=()=>qa('.ct-screen img').length===2 &&
  qa('.ct-screen img').every(i=>i.complete && i.naturalWidth);
window.reviewVideo=()=>q('#sw-review-target video');
"""
)


def run(c, token, out):
    import jobfiles
    import worker
    from repositories.jobs import jobs
    from tests.test_m3_features import _make_approved_video

    def api(url, method="GET", body=None):
        return bc.api(url, token, method, body)

    def wait(expr, label):
        assert bc.wait_for(c, expr, timeout=10) is True, (
            label,
            c.eval("""[location.hash,window.__errs,
            q('.iw-status')?.textContent,q('.ri-message')?.textContent,
            q('#ct-alert')?.textContent,document.body.innerText.slice(-210)]"""),
        )
        assert not c.eval("window.__errs")

    def click(selector):
        encoded = json.dumps(selector)
        wait("visible(q(" + encoded + "))", selector)
        c.eval("q(" + encoded + ").click()")

    pid = api("/api/projects", "POST", {"name": "成片快照多件定位"})["id"]
    eid = api(f"/api/projects/{pid}/episodes", "POST", {"title": "双件换签"})["id"]
    api("/api/context", "PUT", {"project_id": pid, "episode_id": eid})
    sid = api(
        f"/api/episodes/{eid}/shots", "POST", {"summary": "红蓝双件", "duration": 1}
    )["id"]
    sid2 = api(
        f"/api/episodes/{eid}/shots", "POST", {"summary": "绿色后镜", "duration": 1}
    )["id"]
    _make_approved_video(pid, eid, sid2, bc.mc._admin_id(), "green")
    job = jobs.create(
        {
            "project_id": pid,
            "episode_id": eid,
            "shot_id": sid,
            "capability": "video",
            "kind": "video_local",
            "execution_mode": "local",
            "provider_code": "mock",
            "model_code": "mock-1",
            "created_by": bc.mc._admin_id(),
            "prompt_snapshot": "同单两件",
            "params": {},
            "input_refs": [],
        }
    )["id"]
    assert jobs.claim_next("item-route", 60)["id"] == job
    _, folder = jobfiles.ensure_dirs(job)
    paths = []
    for color in ("red", "blue"):
        target = folder / f"{color}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                f"color=c={color}:s=640x360:r=24:d=1",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                str(target),
            ],
            check=True,
        )
        paths.append(jobfiles.relative(target))
    jobs.succeed(job, "item-route", "", paths, 1)
    endpoint = f"/api/jobs/{job}/review"
    version = api(endpoint)["base_version"]

    def sign(index, decision):
        if decision == "approved":
            checklist = endpoint + f"-checklist?artifact_index={index}"
            items = [
                {"code": entry["code"], "state": "pass"}
                for entry in api(checklist)["human"]
            ]
            assert api(checklist, "POST", {"base_version": version, "items": items})[
                "can_approve"
            ]
        return api(
            endpoint + "-sign",
            "POST",
            {
                "base_version": version,
                "anchor": f"artifact:{index}",
                "decision": decision,
                "note": "空库对照",
            },
        )

    assert sign(1, "approved")["media_index"] == 1
    created = api(
        f"/api/projects/{pid}/compositions", "POST", {"episode_id": eid, "fps": 24}
    )
    cid, jid = created["id"], created["job_id"]
    assert worker.run_once("item-route") == jid
    film = api(f"/api/compositions/{cid}")
    assert film["status"] == "succeeded", film.get("error_message")
    video = film["timeline"]["shots"][0]["video"]
    assert (video["job_id"], video["artifact_index"], video["artifact_version"]) == (
        job,
        1,
        version,
    ), video
    source = jobfiles.artifact_at(jobs.get(job)["result_paths_json"], 1)
    assert hashlib.sha256(source.read_bytes()).hexdigest() == video["sha256"]
    print("通过 真实成片快照的作业号、第二件、版本和蓝片 SHA-256 完全一致")
    (issue,) = api(
        f"/api/jobs/{jid}/review-issues",
        "POST",
        {
            "base_version": api(f"/api/jobs/{jid}/review")["base_version"],
            "artifact_index": 0,
            "start_ms": 230,
            "x": 0.5,
            "y": 0.5,
            "note": "核对原成片第一镜",
        },
    )["items"]
    sign(1, "returned")
    assert sign(0, "approved")["media_index"] == 0
    before = api(endpoint)
    assert before["base_version"] == version
    formal = api(f"/api/shots/{sid}/workbench")["preview"]["formal_video"]
    print("正式舞台当前作业与件号", formal["job_id"], formal["media_index"])
    assert (formal["job_id"], formal["media_index"]) == (job, 0)
    assert api(f"/api/compositions/{cid}")["timeline"]["shots"][0]["video"] == video
    print("通过 改签第 1 件红片后旧成片仍冻结第 2 件蓝片")
    bc.viewport(c, 1440, 960)
    failures = []

    def route(name):
        wait(
            f"""location.hash==='#shot/0/a{sid}' && q('#sw-review-target')?.dataset.reviewJob==='{job}'
                 && reviewVideo()?.readyState>=2 && q('#sw-stage-player')?.readyState>=2""",
            name,
        )
        wait("isBlue(reviewVideo()) || isRed(reviewVideo())", "审核实帧到达")
        evidence = c.eval("""[q('[data-review-file]').value,window.inspected,
              isBlue(reviewVideo()),reviewVideo().src.split('/').at(-1)]""")
        bc.capture(c, out, name)
        click("[data-panel=preview]")
        wait(
            "visible(q('#sw-stage-player')) && isRed(q('#sw-stage-player'))",
            "正式舞台保持红片",
        )
        evidence += c.eval(
            """[isRed(q('#sw-stage-player')), q('#sw-stage-player').src.split('/').at(-1)]"""
        )
        print(name, "选件、核对下标、审核为蓝、审核下标、正式为红、正式下标", evidence)
        if evidence != ["1", "1", True, "1", True, "0"]:
            failures.append(name)
        if name == "composition" and not failures:
            click("[data-panel=review]")
            c.eval("change('[data-review-file]',0)")
            wait("window.inspected==='0' && isRed(reviewVideo())", "允许手动选回第一件")
            c.eval("change('[data-review-file]',1)")
            wait(
                "window.inspected==='1' && isBlue(reviewVideo())",
                "再手动选回原片第二件",
            )
            print("通过 人工切换件号优先于入口的初次定位")
        assert not c.eval(
            "window.signBody || window.savedCheck || window.__errs.length"
        )
        click("#sw-back")

    for section, target in [("composition", cid), ("review", jid)]:
        url = (
            f"#{section}/" + ("0" if section == "composition" else "1") + f"/a{target}"
        )
        bc.mc.go(c, bc.BASE + "/" + url)
        click("[data-continuity]")
        wait("loadedPair() && isBlue(q('.ct-screen img'))", "成片跨镜仍取原蓝片")
        click('[data-ct-side="left"] [data-ct-open]')
        route(section)
        wait(f"location.hash==='{url}' && loadedPair()", "原版及切点回跳")
        click("[data-ct-close]")

    bc.mc.go(c, bc.BASE + f"/#review/1/a{jid}")
    click("#job-review-detail .ri-panel summary")
    click(f'[data-ri-id="{issue["id"]}"] [data-ri-work]')
    card = f'.iw-dialog [data-iw-item="{issue["id"]}"]'
    click(card + " [data-iw-dispatch]")
    wait(f"q('{card}')?.dataset.state==='dispatched'", "派发到第一镜")
    (row,) = api(f"/api/episodes/{eid}/issue-work")["items"]
    (t,) = row["targets"]
    assert (t["shot_id"], t["job_id"], t["artifact_index"]) == (sid, job, 1)
    print("派发目标字段", sorted(t))
    original = card + f' [data-iw-open="{sid}"]'
    click(original)
    route("issue")
    wait(
        f"location.hash==='#review/1/a{jid}' && q('{card}')?.open===true",
        "原成片问题回跳",
    )
    assert api(endpoint)["signatures"] == before["signatures"]
    assert not c.dialogs and not c.eval("window.__errs")
    assert not failures, ("跨件误定位", failures)
    print("通过 三个入口均回到原片第二件，不改变当前签字或正式片")

    # 复用真实文件清单。去除新版绑定字段，验证老快照只靠原路径和长度的兼容逻辑。
    job_fields = {
        key: formal[key]
        for key in ("job_id", "artifact_version", "artifacts", "capability")
    }
    assert (
        c.eval(
            """import('/js/review-media.js').then(({snapshotChoice:choose})=>{
        const [job, media] = """
            + json.dumps([job_fields, video])
            + """;
        const {job_id,path,bytes,media_kind}=media;
        const legacy={job_id,path,bytes,media_kind};
        return choose(job,legacy)?.index===1 &&
          !choose(job,{...legacy,bytes:bytes+1}) &&
          !choose(job,{...legacy,path:'wrong.mp4'}) &&
          !choose({...job,artifacts:[...job.artifacts,job.artifacts[1]]},legacy) &&
          !choose(job,{...media,artifact_index:0}) &&
          !choose(job,{...media,artifact_version:'stale'}) &&
          !choose(job,{...media,job_id:9999}) &&
          !choose(job,{job_id});
    })"""
        )
        is True
    )
    print("通过 旧快照兼容且拒绝路径、长度、版本、作业号或件号不符及歧义")
    c.cmd("Network.setBlockedURLs", urls=[f"*/api/compositions/{cid}"])
    try:
        click(original)
        wait(
            f"visible(q('{original}')) && q('.iw-status').classList.contains('iw-error') && !q('.iw-dialog .modal-body').inert",
            "原成片不可读时恢复操作并留在问题清单",
        )
        assert c.eval(f"location.hash==='#review/1/a{jid}' && !reviewVideo()")
    finally:
        c.cmd("Network.setBlockedURLs", urls=[])
    print("通过 断网未误跳转，错误后可重试")

    # 只暂移本轮新建的空库测试色片，让入口读取到旧快照但单镜面对缺件。
    temporarily_hidden = source.with_suffix(".offline")
    source.rename(temporarily_hidden)
    try:
        click(original)
        wait(
            f"""location.hash==='#shot/0/a{sid}' &&
             q('#view-root [role=alert]')?.textContent.includes('文件已变化') &&
             !reviewVideo() && !q('[data-jsign]') && !q('#sw-stage-player')""",
            "原件缺失拒绝回退到红片",
        )
        bc.capture(c, out, "missing")
        print("通过 原件缺失时拒绝替代文件，不出现签字入口")
    finally:
        temporarily_hidden.rename(source)
    assert api(endpoint)["signatures"] == before["signatures"]
    assert not c.dialogs and not c.eval("window.__errs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--frontend", type=Path, default=bc.mc.H.FRONTEND)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("要求启用断言")
    with (
        bc.isolated_browser(RECORDER, frontend=args.frontend) as (c, token),
        closing(c.s),
    ):
        run(c, token, args.screenshots)


if __name__ == "__main__":
    main()
