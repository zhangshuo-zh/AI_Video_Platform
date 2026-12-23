"""D2 共用浏览器验收。隔离空库，--tide 可接入海岸六镜成片及定稿图。"""

import argparse
import hashlib
import json
import os
from pathlib import Path

from desktop_workspace_browser_check import SCRIPT, TIME, bc, seed
from view_density_browser_check import MEASURE
from desktop_composition_sample import PARTS, seed_cut


def seed_preparation(token, pid, eid, rows):
    import services
    from desktop_audio_sample import seed_audio
    from desktop_review_sample import seed_review
    from db import get_conn
    from repositories.content import assets, variants
    from repositories.extraction import runs
    from repositories.jobs import jobs

    admin = bc.mc._admin_id()
    sid, _ = rows[3]
    lead = assets.create(
        pid, "character", "岑听澜", "在退潮前听见异响", "海风吹动长发，暮光勾亮脸侧。"
    )
    aid = int(lead["id"])
    assets.add_image(aid, f"shots/{pid}/frame-3.png")
    assets.replace_image_slot(aid, f"shots/{pid}/frame-2.png", "腰间潮汐盘")
    variants.create(asset_id=aid, variant_type="outfit", name="雨夜行装")
    form = variants.create(
        asset_id=aid, variant_type="outfit", name="海岸暮色", prompt="暮光"
    )
    variants.add_image(form["id"], f"shots/{pid}/frame-1.png")
    assets.create(pid, "prop", "潮汐盘", "指针突然停转", "盘面青光")
    assets.create(pid, "scene", "海岸", "日落，潮水退去", "低机位，逆光，远处雾气")
    bc.api(
        f"/api/shots/{sid}",
        token,
        "PATCH",
        {"expected_revision": 1, "asset_ids": [aid]},
    )
    doc = services.create_document(
        pid,
        eid,
        "script",
        "海岸六镜 · 警觉回眸",
        "外景 · 海岸　日暮 🌊\n传令官：潮汐异动！\n岑听澜忽然回眸，目光越过肩头。\n海风向左吹起长发，余晖勾亮脸侧轮廓。\n潮汐盘的指针停住了。",
        "验收",
    )
    docid = int(doc["row"]["id"])
    novel = services.create_document(
        pid, eid, "novel", "潮音初起", "海上潮音由远及近。岑听澜立在海岸，手中的潮汐盘忽然停了。", "验收"
    )
    job = jobs.create(
        {
            "project_id": pid,
            "capability": "text",
            "kind": "text",
            "execution_mode": "local",
            "provider_code": "seed",
            "model_code": "seed",
            "pricing_snapshot": None,
            "created_by": admin,
        }
    )
    with get_conn() as conn:
        conn.execute(
            "UPDATE job SET status='succeeded', finished_at=datetime('now','localtime') WHERE id=?",
            (job["id"],),
        )
    body = doc["content"]
    run = runs.create_run(
        project_id=pid,
        doc_id=docid,
        job_id=job["id"],
        doc_title="海岸六镜",
        base_version=doc["version"],
        content_hash=hashlib.sha256(body.encode()).hexdigest(),
        model_code="seed",
        prompt_version="p1",
        created_by=admin,
    )
    quote = "岑听澜忽然回眸"
    pos = body.index(quote)
    runs.insert_items(
        run["id"],
        [
            {
                "kind": "character",
                "payload": {
                    "name": "岑听澜",
                    "summary": "听见身后的风声",
                    "aliases": [],
                },
                "confidence": 0.95,
                "evidence": {"quote": quote, "start": pos, "end": pos + len(quote)},
            }
        ],
    )
    runs.set_status(run["id"], "done", "种子", materialized=True)
    data = bc.api(f"/api/projects/{pid}/knowledge/consistency/scan", token, "POST", {})
    issue = next(i for i in data["issues"] if i["source_type"] == "document")
    # 使用真实接口建立人工设定，按剧情顺序而非镜号读取闪回。
    keeper = assets.create(pid, "character", "守潮人", "岸边守望者", "")["id"]
    last = rows[5][0]
    bc.api(f"/api/shots/{last}", token, "PATCH", {"expected_revision": 1, "asset_ids": [aid, keeper]})
    story = f"/api/projects/{pid}/knowledge/story"
    catalog = bc.api(story, token)
    world = bc.api(story, token, "POST", {
        "kind": "world", "title": "潮汐盘的规则", "asset_ids": [aid],
        "body": "退潮时指针沿岸线转动。指针停住时，守潮人须在下一次浪涌前示警。",
    })["id"]
    relation = bc.api(story, token, "POST", {
        "kind": "relation", "title": "引路人", "body": "守潮人教岑听澜辨认海雾中的潮线。",
        "asset_ids": [keeper, aid], "rule_id": world, "basis": {"rule": 1},
    })["id"]
    source = next(d for d in catalog["documents"] if d["id"] == docid)
    event = bc.api(story, token, "POST", {
        "kind": "event", "title": "潮汐盘停转", "time_label": "日暮", "story_order": 20,
        "body": "岑听澜在海岸听见异响，转身寻找示警人。", "concern": "示警与指针停转的先后需要核对",
        "asset_ids": [aid], "rule_id": world, "episode_id": eid, "shot_id": sid, "document_id": docid,
        "basis": {"rule": 1, "document": source["git_commit"],
                  "shot": next(s["revision"] for s in catalog["shots"] if s["id"] == sid)},
    })["id"]
    flashback = bc.api(story, token, "POST", {
        "kind": "event", "title": "初识守潮人", "time_label": "三年前", "story_order": 10,
        "asset_ids": [aid, keeper], "episode_id": eid, "shot_id": last,
        "basis": {"shot": next(s["revision"] for s in catalog["shots"] if s["id"] == last)},
    })["id"]
    # 第二个真实项目用来校验最近入口和跨项目筛选。Safari 页面仍然只允许读取。
    recent = bc.api("/api/projects", token, "POST", {"name": "海岸外传", "art_style": "2d"})["id"]
    other = bc.api(f"/api/projects/{recent}/episodes", token, "POST", {"title": "灯塔"})["id"]
    services.create_document(recent, other, "script", "海岸外传", "灯塔亮起。", "验收")
    failed = jobs.create({
        "project_id": recent, "capability": "text", "kind": "text", "execution_mode": "local",
        "provider_code": "seed", "model_code": "seed", "pricing_snapshot": None, "created_by": admin,
    })
    with get_conn() as conn:
        conn.execute("UPDATE job SET status='failed' WHERE id=?", (failed["id"],))
    bc.api(f"/api/projects/{recent}/open", token, "POST", {})
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    # 只操作隔离库。用缺提示词触发真实失败，恢复原稿后留给浏览器重试。
    template = next(t for t in bc.api("/api/pipeline/templates", token)
                    if t["name"] == "标准漫剧单集生产")
    with get_conn() as conn:
        original = conn.execute("SELECT prompt FROM shot WHERE id=?", (sid,)).fetchone()[0]
        conn.execute("UPDATE shot SET prompt='' WHERE id=?", (sid,))
    try:
        failure = bc.api(f"/api/projects/{pid}/pipeline/runs", token, "POST",
                         {"episode_id": eid, "template_id": template["id"]})
    finally:
        with get_conn() as conn:
            conn.execute("UPDATE shot SET prompt=? WHERE id=?", (original, sid))
    broken = next(n for n in failure["nodes"] if n["error_code"] == "shots_incomplete")
    assert failure["finished_at"] and broken["retryable"]
    return {
        "review": seed_review(token, pid, eid, rows, admin),
        "sound": seed_audio(pid, eid, rows, aid, admin),
        "failedRun": failure["id"], "brokenNode": broken["id"], "standard": template["id"],
        "world": world, "relation": relation, "event": event, "flashback": flashback, "keeper": keeper,
        "recent": recent,
        "pid": pid,
        "episode": eid,
        "aid": aid,
        "formId": form["id"],
        "doc": docid,
        "novel": int(novel["row"]["id"]),
        "issue": issue["id"],
        "sid": sid,
        "job": rows[3][1],
        "other_job": rows[0][1],
        "other": rows[0][0],
        "time": TIME,
    }


def probe():
    return Path(__file__).with_name("desktop_preparation_probe.js").read_text()


def execute(args, frontend=None):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0" if args.classic else "1",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
    )
    script = SCRIPT + "\nwindow.readPrepView=()=>" + MEASURE + ";\n" + probe()
    script += Path(__file__).with_name("desktop_preparation_writes.js").read_text()
    with bc.isolated_browser(script, frontend=frontend) as (c, token):
        cut = args.composition_only or args.mutation == "composition"
        sample = (seed_cut if cut else seed_preparation)(token, *seed(token, args.tide))
        bc.viewport(
            c, args.width, 984 if args.width == 1710 else 844 if args.width < 500 else round(args.width * 0.62)
        )
        c.cmd("Page.bringToFront")
        c.cmd("Emulation.setFocusEmulationEnabled", enabled=True)
        if not args.classic:
            c.cmd("Page.navigate", url=bc.BASE + "/")
            assert bc.wait_for(c, "visible(q('[data-map-project]')) && location.hash==='#overview'"), c.eval(
                "[location.hash,window.__errs]"
            )
        if not args.review_only and not cut:
            c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
            assert bc.wait_for(c, "visible(q('[data-desktop-start]'))"), c.eval(
                "[location.hash,window.__errs]"
            )
        c.eval("window.prepArgs=" + json.dumps(sample))
        parts = c.eval("window.prepParts")
        if args.mutation:
            parts = {
                "map": ["overview"],
                "project": ["projects"],
                "asset": ["assets"],
                "writing": ["references"],
                "story": ["timeline"],
                "generation": ["queue"],
                "pipeline": ["pipeline", "branches"],
                "audio": ["voices"],
                "review": ["screen", "linked"],
                "composition": ["assembly"],
                "stage": ["overview", "production"],
                "selection": ["shots"],
            }[args.mutation]
        if args.audio_only:
            parts = ["voices", "mix", "score", "effects", "sync"]
        if args.review_only:
            parts = ["screen", "linked", "monitor", "cues", "handback"]
        if args.composition_only:
            parts = PARTS
        if args.writes_only:
            parts = []
        report = []
        for mode in ["day"] if args.mutation else ["day", "night"]:
            for name in parts:
                if args.classic and name in (
                    "screen", "linked", "monitor", "cues", "handback",
                    "source",
                    "review",
                    "return",
                    "reading",
                    "manuscript",
                    "references",
                    "storyboard",
                    "world", "relations", "timeline", "storyIssue",
                    "gap",
                    "studio",
                    "voices", "mix", "score", "effects", "sync",
                    "queue", "compare", "compose", "gallery", "pipeline", "branches", "budget",
                ):
                    continue
                step = json.dumps([name, mode, args.classic])
                row = c.eval(
                    "window.probePreparation(window.prepArgs,..."
                    + step
                    + ").catch(e=>({error:String(e),hash:location.hash,body:q('#view-root')?.innerText.slice(0,420),errors:window.__errs}))"
                )
                print(mode, name, row, flush=True)
                delay = 1550 if name == "receipt" else 640 if cut else 160
                bc.capture(c, args.screenshots, f"{mode}-{name}", delay=delay)
                assert not row.get("error"), row["error"]
                assert args.classic or row["small"] == 0, row
                report.append(row)
        if args.screenshots:
            (args.screenshots / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2)
            )
        if not args.classic and not args.mutation:
            c.eval("if (visible(q('#job-modal'))) q('#jm-cancel').click()")
            c.eval("if (visible(q('#pl-modal'))) q('[data-pl-cancel]').click()")
            if cut:
                from desktop_composition_sample import verify_drag
                verify_drag(c, sample)
                print("已核对平移草稿与还原", flush=True)
            for step in ("composition",) if cut else ("audio",) if args.audio_only else ("review",) if args.review_only else (
                "cover",
                "archive",
                "preload",
                "task",
                "review",  # 通过后该镜从待办消失，首页回到首镜
                "batch",
                "edit",
                "stale",
                "upload",
                "artwork",
                "library",
                "toggle",
                "project",
                "map",
                "writing",
                "recovery",  # 摘录测试随后会创建无提示词的第七镜
                "excerpt",
                "story",
                "generation", "pipeline", "audio",
            ):
                expression = (
                    "window.prepWriteCheck(prepArgs,"
                    + json.dumps(step)
                    + ").catch(e=>({error:String(e),hash:location.hash,detail:q('#view-root')?.innerText.slice(0,300),errors:window.__errs}))"
                )
                # 有声轨的联播必须由用户操作触发。仅对本地审片模拟点击手势。
                if step == "review":
                    result = c.cmd("Runtime.evaluate", expression=expression, userGesture=True,
                                   returnByValue=True, awaitPromise=True)["result"].get("value")
                    print("联播采样差值 ms", c.eval("window.reviewSamples"), flush=True)
                else:
                    result = c.eval(expression)
                print(step, result, flush=True)
                assert result is True, result
                if step == "composition":
                    from desktop_composition_sample import verify_saved
                    verify_saved(sample)
        assert not c.eval("window.__errs"), c.eval("window.__errs")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--tide", type=Path)
    p.add_argument("--screenshots", type=Path)
    p.add_argument("--width", type=int, default=1710)
    p.add_argument("--composition-only", action="store_true")
    p.add_argument("--review-only", action="store_true")
    p.add_argument("--audio-only", action="store_true")
    p.add_argument("--classic", action="store_true")
    p.add_argument("--writes-only", action="store_true")
    p.add_argument("--mutation", choices=("selection", "stage", "map", "project", "asset", "writing", "story", "generation", "pipeline", "audio", "review", "composition"))
    args = p.parse_args()
    if args.composition_only and (args.classic or args.review_only or args.audio_only or args.mutation):
        p.error("--composition-only 单独使用")
    if args.review_only and (args.classic or args.mutation or args.audio_only):
        p.error("--review-only 单独使用")
    if args.audio_only and (args.classic or args.mutation):
        p.error("--audio-only 单独使用")
    if not args.mutation:
        execute(args)
        return
    if args.mutation == "composition":
        change = ("js/workspace/film-inspector.js", "const ok = s.binding", "const ok = false && s.binding")
        expected = "已签镜头必须可调整剪点和转场"
    elif args.mutation == "review":
        change = ("js/ui/media-link.js", "if (source !== 'a') a.muted = true;", "if (source !== 'a') a.muted = false;")
        expected = "只听 B 时 A 必须静音"
    elif args.mutation == "audio":
        change = ("js/workspace/audio-timeline.js", "c.status === 'ready' && c.mix_enabled", "c.status === 'ready'")
        expected = "第 4 镜只混入选用的 A 版，保留 B 版试听"
    elif args.mutation == "pipeline":
        change = ("js/workspace/pipeline-editor.js", "mode === 'proof' ? ids[0] : ids[i]", "ids[i]")
        expected = "第 4 镜必须等待第 1 镜审核，不能误连第 3 镜"
    elif args.mutation == "generation":
        change = ("js/workspace/generation-desk.js", "j.shot_id,j.shot_seq", "j.shot_id,j.shot_seq+1")
        expected = "队列定位第 4 镜并排除第 1 镜"
    elif args.mutation == "story":
        change = ("js/workspace/story-data.js", "r.kind === kind).map", "r.kind === kind).reverse().map")
        expected = "倒叙按剧情顺序优先展示"
    elif args.mutation == "writing":
        change = ("js/ui/reference-library.js", "f.id === focus", "f.id === 0")
        expected = "按形态打开正确参考图"
    elif args.mutation == "asset":
        change = ("js/views/asset-readiness.js", "base.slots.filter(s => !s.optional)", "base.slots")
        expected = "道具可选用途不计入三张基础图"
    elif args.mutation == "project":
        change = ("js/workspace/project-center.js", "done: card.delivered", "done: card.episodes")
        expected = "未签项目不算已交付"
    elif args.mutation == "map":
        change = ("js/workspace/module-map.js", "project_id: pid, param: key", "project_id: pid, param: 'audio'")
        expected = "首页进度直达对应项目阶段"
    elif args.mutation == "stage":
        change = ("js/workspace/production.js", "const selected = item === tab;", "const selected = false;")
        expected = "阶段留在全项目统计"
    else:
        change = ("js/ui/collection.js", "if (!visible.has(id)) {", "if (false) {")
        expected = "隐藏分镜退出批量范围"
    with bc.mutated_frontend(*change) as copy:
        try:
            execute(args, copy)
        except AssertionError as exc:
            if str(exc) != "Error: " + expected:
                raise
            print("已拦截", exc)
        else:
            raise AssertionError("未检出回归 " + expected)


if __name__ == "__main__":
    main()
