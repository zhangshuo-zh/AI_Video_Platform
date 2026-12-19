"""实测样片的镜间检查、精确选段、真实补拍文件替换和自动复检。"""

import argparse
import json
from pathlib import Path
from shutil import copyfile

import production_browser_check as bc

MUTATIONS = {"局部返工丢失选区": "定位传入首尾帧"}


def seed(pid, eid, folder, name):
    import jobfiles
    from config import FILES_DIR
    from db import get_conn
    from repositories.content import shots, assets, variants
    from repositories.jobs import jobs
    from services.jobs_pkg.source import shot_source_version
    import hashlib

    tide = name == "tide"

    def put(aid, source, vid=None):
        rel = f"{aid}/{source}.png"
        dest = FILES_DIR / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(folder / (source + ".png"), dest)
        if vid:
            variants.add_image(vid, rel)
        else:
            assets.add_image(aid, rel)

    def asset(kind, label, reference=None):
        a = assets.create(pid, kind, label, "", "")["id"]
        if reference:
            put(a, reference)
        return a

    who = asset("character", "岑听澜" if tide else "紫衣剑客", name + "-character")
    where = asset("scene", "日落海岸" if tide else "雨夜回廊", name + "-scene")
    base = [who, where]
    if tide:
        prop = asset("prop", "潮汐盘")

        def form(label, image):
            vid = variants.create(asset_id=prop, variant_type="prop_form", name=label)["id"]
            put(prop, image, vid)
            return [vid]

        left = shots.create(eid, "腰间取盘", "", 0.75, base + [prop], form("腰间悬挂", "hanging"))
        center = shots.create(
            eid, "托起发光的盘面", "", 2.0, base + [prop], form("掌心托起", "held")
        )
        right = shots.create(eid, "低头望海", "", 2.8, base)
    else:
        left = shots.create(
            eid, "室内问话", "", 4.9, [asset("character", "红衣女子"), asset("scene", "红烛内室")]
        )
        center = shots.create(eid, "回廊反问", "", 3.67, base)
        right = shots.create(eid, "雨夜挥剑", "", 1.08, base + [asset("prop", "长剑")])

    def register(shot, src):
        with get_conn() as conn:
            jid = conn.execute(
                """INSERT INTO job(project_id,episode_id,shot_id,capability,kind,execution_mode,
                provider_code,model_code,status,source_version)
                VALUES (?,?,?,'video','video_local','local','local-import','video-import','succeeded',?)""",
                (pid, eid, shot["id"], shot_source_version(shot)),
            ).lastrowid
        path = jobfiles.ensure_dirs(jid)[1] / "clip.mp4"
        copyfile(src, path)
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        with get_conn() as conn:
            conn.execute(
                "UPDATE job SET result_paths_json=?,params_json=?,resources_json=? WHERE id=?",
                (
                    json.dumps([jobfiles.relative(path)]),
                    json.dumps(dict(sha256=sha)),
                    json.dumps(dict(artifact_sha256=[sha])),
                    jid,
                ),
            )
        return jobs.get(jid)

    register(left, folder / (name + "0.mp4"))
    register(right, folder / (name + "2.mp4"))
    return center, register


def test_loop(c, token, args):
    import jobfiles
    import worker
    from repositories.engine_instances import engine_instances
    from repositories.jobs import jobs
    from repositories.projects import projects

    if args.port:
        engine_instances.create(
            dict(
                engine_code="ollama",
                display_name="本机视觉",
                endpoint=f"http://127.0.0.1:{args.port}",
            )
        )

    def post(path, **body):
        return bc.api("/api/" + path, token, "POST", body, timeout=240)

    def wait(expr, reason="", timeout=18):
        assert bc.wait_for(c, expr, timeout=timeout), (
            reason,
            c.eval("document.body.innerText.slice(-600)"),
            c.eval("q('[data-cross-status]')?.textContent"),
            c.eval("window.__errs"),
        )

    def click(sel):
        c.eval(f"q('{sel}').click()")

    out = args.out
    out.mkdir(parents=True, exist_ok=True)
    pid = post("projects", name="连贯性验收")["id"]
    projects.mark_opened(pid)
    for name in args.cases:
        eid = post(f"projects/{pid}/episodes", title=name)["id"]
        bc.api("/api/context", token, "PUT", dict(project_id=pid, episode_id=eid))
        center, register = seed(pid, eid, args.media, name)
        sid = center["id"]
        path = f"shots/{sid}/segment-rework/continuity"

        def target(row):
            import services

            return dict(
                job_id=row["id"],
                artifact_index=0,
                expected_artifact_version=services.artifact_version(row),
                expected_revision=center["revision"],
            )

        natural = register(center, args.media / (name + "1.mp4"))
        if not args.mutation:
            r = post(path, **target(natural))
            print(name, "原片", r["recommendation"], r.get("model"), flush=True)
            (out / (name + "-natural.json")).write_text(json.dumps(r, ensure_ascii=False, indent=2))
            assert not r["ranges"], ("原镜头误报", r["ranges"])
            if args.port:
                assert r.get("model"), "原镜头视觉模型没有返回"
                if name == "tide":
                    assert set(r["sides_ms"]) == {"prev", "next"}
                    assert r["plan"]["neighbors"]["prev"]["switches"][0]["name"] == "潮汐盘"
                else:
                    assert set(r["sides_ms"]) == {"next"}
        if args.whole_swap:
            other = "rain" if name == "tide" else "tide"
            swapped = register(center, args.media / (other + "1.mp4"))
            swap = post(path, **target(swapped))
            assert swap["lighting"]["conflict"] and swap["recommendation"] == "rerun"
            assert [s["kind"] for s in swap["ranges"]] == ["lighting"]
            assert swap["ranges"][0]["end_ms"] == swap["duration_ms"]
            (out / (name + "-swap.json")).write_text(json.dumps(swap, ensure_ascii=False, indent=2))
            print(name, "整镜互换", swap["lighting"], flush=True)
        row = register(center, args.media / (name + "-fault.mp4"))
        jid = row["id"]
        c.cmd("Page.navigate", url=bc.BASE + f"/?cont={sid}#shot/0/a{sid}")
        wait("!!q('[data-cross-check]')", "检查入口")
        click("[data-panel=review]")
        c.eval("q('[data-continuity]').open=true")
        click("[data-cross-check]")
        wait("!!q('[data-cross-repair]')", "识别插镜", 230 if args.port else 12)
        wait("q('[data-continuity]').offsetWidth>0", "检查后回到原版本")
        old = json.loads(jobs.get(jid)["resources_json"])["continuity"]["0"]
        print(name, "疑点", old["ranges"], flush=True)
        (out / (name + "-before.json")).write_text(json.dumps(old, ensure_ascii=False, indent=2))
        assert not old.get("recheck")
        if args.port:
            assert old.get("model"), "错接检查缺少模型回执"
            assert all(c["state"] != "clear" for c in old["checks"].values())
        assert (
            len(old["plan"]["neighbors"]) == 2
            and len(c.eval("qa('[data-cross-code]').map(el=>el.innerText)")) == 4
        )
        r = next(i for i in old["ranges"] if i["kind"] == "insert")
        i = old["ranges"].index(r)
        limits = [8, 24] if name == "tide" else [37, 53]
        assert [r["start_frame"] + 1, r["end_frame"]] == limits
        c.eval("q('[data-continuity]').scrollIntoView({block:'center'})")
        bc.capture(c, out, name + "-inspect")
        click(f'[data-cross-play="{i}"]')
        wait("q('#sw-review-target video').currentTime>0", "原片回放")
        click(f'[data-cross-repair="{i}"]')
        wait("!!q('#sr-in')?.value", "返工弹窗")
        actual = c.eval("['#sr-in','#sr-out'].map(s=>Number(q(s).value))")
        assert actual == limits, ("定位传入首尾帧", actual, limits)
        click("#sr-anchors")
        wait("q('#sr-images img')?.naturalWidth>0", "提取首尾锚点")
        bc.capture(c, out, name + "-segment")
        bc.choose_file(c, "#sr-file", (args.patch / (name + ".mp4")).resolve())
        wait("q('#sr-replace')?.disabled===false", "匹配补拍文件")
        click("#sr-replace")
        wait("!!q('.sw-splices [data-stop]') && !q('.sr-dialog')", "真实拼接入队")
        task = c.eval("Number(q('.sw-splices [data-splice-id]').dataset.spliceId)")
        print(name, "拼接作业", task, flush=True)
        assert worker.run_once("splice-continuity") == task
        new = jobs.get(task)
        assert new["status"] == "succeeded", new["error_message"]
        data = json.loads(new["resources_json"])
        current = data["continuity"]["0"]
        segment = json.loads(new["params_json"])["segment"]
        print(name, current["recheck"], segment["changed_frames"], flush=True)
        (out / (name + "-after.json")).write_text(json.dumps(current, ensure_ascii=False, indent=2))
        (out / (name + "-segment.json")).write_text(
            json.dumps(segment, ensure_ascii=False, indent=2)
        )
        (out / (name + "-single.json")).write_text(
            json.dumps(data["shot_quality"], ensure_ascii=False, indent=2)
        )
        copyfile(
            jobfiles.resolve_artifact(json.loads(new["result_paths_json"])[0]),
            out / (name + "-fixed.mp4"),
        )
        assert segment["audio_sha256"] and segment["replacement_frames"] == 17
        assert segment["changed_frames"] == 17
        assert segment["retained_frames"] == (15 if name == "tide" else 71)
        assert current["times_ms"] == old["times_ms"]
        if args.port:
            assert current.get("model") == old["model"]
        assert current["sha256"] != old["sha256"] and current["context_key"] == old["context_key"]
        assert current["recheck"]["source_job_id"] == jid and current["recheck"]["prior_count"] >= 1
        assert not any(i["kind"] == "insert" for i in current["ranges"])
        selector = f'.sw-splices [data-splice-id="{task}"] [data-open]'
        wait(f"!!q('{selector}')", "补拍完成")
        click(selector)
        wait(
            f"Number(q('#sw-review-version')?.value)==={task} && !!q('[data-cross-result]')",
            "复检报告",
        )
        assert (
            c.eval("q('[data-cross-result]').dataset.crossResult") == current["recheck"]["outcome"]
        )
        assert not bc.api(f"/api/jobs/{task}/review", token)["signatures"]
        wait("!!q('[data-shot-quality]')", "本镜复检")
        for w in (1360, 390):
            c.cmd(
                "Emulation.setDeviceMetricsOverride",
                width=w,
                height=960,
                deviceScaleFactor=1,
                mobile=w < 500,
            )
            c.eval("q('[data-continuity]').scrollIntoView({block:'center'})")
            assert c.eval(
                "q('[data-continuity]').scrollWidth<=q('[data-continuity]').clientWidth+1"
            )
            bc.capture(c, out, f"{name}-review-{w}")
        c.cmd("Emulation.clearDeviceMetricsOverride")
        assert not c.eval("window.__errs?.length")
        print(name, "PASS", flush=True)


def main(args, frontend=None):
    recorder = (
        bc.FORM_RECORDER
        + "\nwindow.q=s=>document.querySelector(s);window.qa=s=>[...document.querySelectorAll(s)];"
    )
    with bc.isolated_browser(recorder, frontend=frontend) as (client, token):
        test_loop(client, token, args)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--media", type=Path, required=True)
    parser.add_argument("--patch", type=Path, required=True)
    parser.add_argument("--port", type=int)
    parser.add_argument("--cases", choices=["tide", "rain"], nargs="+", default=["tide", "rain"])
    parser.add_argument("--mutation", action="store_true")
    parser.add_argument("--whole-swap", action="store_true", help="另测无切点的整镜互换")
    args = parser.parse_args()
    if args.mutation:
        with bc.mutated_frontend(
            "js/views/shot-workbench.js",
            "if (repair) openSegment();",
            "if (repair) { markedRange = null; openSegment(); }",
        ) as frontend:
            try:
                main(args, frontend)
            except AssertionError as error:
                assert "定位传入首尾帧" in str(error), error
                print("已拦截选区丢失")
            else:
                raise AssertionError("未拦截选区丢失")
    else:
        main(args)
