"""《雨夜旧码头》十镜真实浏览器计量。仅空库、本机素材、单步 Worker，不调用生成模型。"""

import argparse
import json
from collections import Counter
from pathlib import Path

import production_browser_check as bc
from efficiency_delivery import finish
from efficiency_meter import Meter
from journey_delivery import file_digest, verify_export
from production_journey_browser_check import NOTE


def import_story(m, source, pid):
    js = m.c.eval
    uri = f"/api/projects/{pid}"
    episode = None
    for i, title in enumerate(("雨夜旧码头", "雨夜接头")):
        m.stage(("小说导入", "剧本导入")[i])
        if i:
            m.click('[data-sub="1"]')
            m.wait(
                "location.hash.startsWith('#writing/1') && visible(q('#doc-import'))",
                "剧本页",
            )
        m.click("#doc-import")
        path = source / (title + ".md")
        m.choose("#nd-file-input", path, "选择稿件")
        m.wait(
            "!q('#nd-save')?.disabled && q('#nd-title')?.value && q('#nd-body')?.value",
            "读取原稿",
        )
        if i:
            assert int(js("q('#nd-target-episode').value")) == episode
        else:
            m.fill("#nd-episode-title", "雨夜接头", decision="填写本集名称")
        m.screen(f"0{i + 1}-稿件")
        m.click("#nd-save", "核对分集并入库")
        m.wait("visible(q('#doc-text')) && !visible(q('#nd-save'))", "文稿入库")
        assert (
            js("q('#doc-text').value").rstrip()
            == path.read_text(encoding="utf-8-sig").rstrip()
        )
        (ep,) = m.api(uri + "/episodes")
        episode = ep["id"]
        assert (
            m.api("/api/context")["episode_id"] == episode and ep["title"] == "雨夜接头"
        )
    docs = m.api(uri + "/documents")
    assert {d["kind"] for d in docs} == {"novel", "script"} and all(
        d["episode_id"] == episode for d in docs
    )
    m.stage("分镜与资产入库")
    m.click("#doc-extract")
    m.choose("#ex-file", source / "雨夜接头.json", "选择拆解文件")
    m.click("[data-ex-kind=shot]")
    m.click("#ex-batch-assets summary")
    m.click("#ex-asset-all", "确认同步资产范围")
    m.click("#ex-dialogue", "确认同步台词")
    assert js(
        "qa('.ex-shot-chk:checked').length===10 && qa('.ex-asset-chk:checked').length===7"
    )
    m.screen("03-入库")
    m.click("#ex-import-shots", "确认导入")
    m.wait("visible(q('#ex-goto-shots'))", "候选入库")
    m.click("#ex-goto-shots")
    m.wait("location.hash==='#writing/2' && !!q('[data-shot-wb]')", "回到新增分镜")
    rows = m.api(f"/api/episodes/{episode}/shots")
    assert [s["seq"] for s in rows] == list(range(1, 11))
    assert (
        sum(len(s["asset_ids"]) for s in rows) == 27
        and len(m.api(uri + "/assets")) == 7
    )
    return episode, rows


def checklist(m, root, approve):
    js = m.c.eval
    m.wait(f"!!q('{root} [data-state=pass]')", "清单加载")
    codes = js(f"qa('{root} [data-state=pass]').map(b=>b.dataset.check)")
    assert codes and len(codes) == len(set(codes)) and js(f"q('{approve}').disabled")
    for code in codes:
        button = f'{root} [data-check="{code}"][data-state=pass]'
        m.click(button, "判定 " + code)
        m.wait(f"q('{button}')?.classList.contains('primary')", "清单写入 " + code)
    m.wait(f"visible(q('{approve}'))", "全部核对后才可签字")
    return codes


def shots(m, rows, media, advance):
    js = m.c.eval
    m.stage("批量匹配视频")
    m.click("#shot-batch-media")
    m.choose("#bm-dir", media, "选取十镜目录")
    m.wait("visible(q('#bm-submit'))", "目录匹配", 30)
    assert js(
        "qa('[data-bm-pick]:checked').map(b=>+b.closest('article').dataset.seq)"
    ) == list(range(1, 11))
    m.screen("04-镜号匹配")
    m.click("#bm-submit", "核对镜号和文件")
    m.wait(
        "!q('#bm-body').inert && qa('[data-bm-review]').length===10",
        "十镜全部入库",
        100,
    )
    ids = js("qa('[data-bm-review]').map(b=>+b.dataset.bmReview)")
    assert len(set(ids)) == 10
    m.stage("逐镜审核")
    m.click("[data-bm-review]")
    signed = []
    for i, (row, jid) in enumerate(zip(rows, ids, strict=True), 1):
        sid = row["id"]
        m.wait(
            f"""!!q('[data-jump="{sid}"][aria-current=step]') &&
            q('#sw-review-target')?.dataset.reviewJob==='{jid}' &&
            q('#sw-review-target video')?.readyState>=2""",
            f"第{i}镜载入",
        )
        assert (
            js("q('#sw-review-version').selectedOptions[0].textContent").find(
                f"{i:02}.mp4"
            )
            >= 0
        )
        review = m.api(f"/api/jobs/{jid}/review")
        assert not review["signatures"] and review["shot_id"] == sid
        m.play("#sw-review-target video")
        codes = checklist(m, "#sw-checks", "[data-jsign=approved]")
        assert len(codes) == 5
        m.fill("#sw-review-note", NOTE, decision="填写逐镜意见")
        if i == 4:
            m.screen("05-逐镜签字")
        fast = advance and i < len(rows)
        m.click("#sw-approve-next" if fast else "[data-jsign=approved]", "签署本镜")
        if fast:
            m.wait(
                f"""q('#sw-review-target')?.dataset.reviewJob==='{ids[i]}'""",
                f"签后切换到第{i + 1}镜",
            )
        else:
            m.wait(
                "q('.sd-version .chip')?.textContent==='通过' && !q('#sw-review-target')?.inert",
                f"第{i}镜签字写回",
            )
            if i < len(rows):
                m.click("[data-step=next]")
        assert m.api(f"/api/shots/{sid}/workbench")["videos"]["formal_job_id"] == jid
        after = m.api(f"/api/jobs/{jid}/review")
        (signature,) = after["signatures"]
        assert signature["decision"] == "approved" and signature["note"] == NOTE
        signed.append({"shot": i, "job": jid, "checks": codes})
    return signed


def sound(m, uri, episode, media, direct):
    js = m.c.eval
    m.stage("对白配音")
    m.click("#sw-episode-audio")
    m.wait("qa('[data-audio-upload]').length===2", "对白就绪")
    voices = sorted(m.api(uri + "/audio-clips"), key=lambda v: v["id"])
    assert js("qa('[data-audio-edit]').map(e=>+e.dataset.audioEdit)") == [
        v["id"] for v in voices
    ]

    def upload(clip, filename):
        assert clip["job_id"] is None and clip["episode_id"] == episode
        selector = f'[data-audio-upload="{clip["id"]}"]'
        m.choose(selector, media / filename, "核对音频文件")
        m.wait(
            f"""!q('{selector}') && !!q('[data-audio-del="{clip["id"]}"]')?.closest('tr').querySelector('audio')""",
            "音轨写入 " + filename,
        )

    order = Counter()
    for v in voices:
        seq = v["shot_seq"]
        upload(v, f"{seq:02d}_{order[seq]:03d}.wav")
        order[seq] += 1
    m.wait("qa('audio').filter(a=>a.duration>0).length===2", "配音就绪")
    m.screen("06-对白")
    for tab, kind, name in ((1, "music", "配乐"), (3, "sfx", "环境与动作")):
        m.stage("背景音乐" if tab == 1 else "音效配置")
        m.click(f'.audio-tabs [data-sub="{tab}"]')
        m.wait(
            f"q('#audio-kind')?.value==='{kind}' && +q('#audio-ep').value==={episode}",
            "本集音频",
        )
        assert js("q('#audio-shot').value") == ""
        m.fill("#audio-text", "雨夜接头 · " + name, decision="填写音轨说明")
        m.screen("06-" + name)
        if direct:
            # 一次选择文件包含唤起系统选择器。CDP 仅接管文件选择，仍由按钮锁定目标。
            m.wait("visible(q('#audio-add-file'))", "本集音轨登记入口")
            m.c.cmd("Page.setInterceptFileChooserDialog", enabled=True)
            try:
                js("q('#audio-add-file').click()")
                m.choose(
                    "#audio-add-file-input", media / (kind + ".wav"), "核对音频文件"
                )
            finally:
                m.c.cmd("Page.setInterceptFileChooserDialog", enabled=False)
            m.wait(
                "!!q('[data-audio-del]')?.closest('tr').querySelector('audio')",
                "音轨写入 " + kind,
            )
        else:
            m.click("#audio-add")
            m.wait("!!q('[data-audio-upload]')", "创建音轨")
        (clip,) = [v for v in m.api(uri + "/audio-clips") if v["kind"] == kind]
        assert (
            clip["shot_id"] is None
            and clip["text"] == "雨夜接头 · " + name
            and clip["episode_id"] == episode
        )
        if not direct:
            upload(clip, kind + ".wav")
        assert js(
            f"""!!q('[data-audio-del="{clip["id"]}"]')?.closest('tr').querySelector('audio')"""
        )
    return voices


def compose(m, uri, episode, voices):
    m.stage("混音与字幕")
    m.click("#audio-compose")
    m.click("[data-new-comp]")
    m.wait("!!q('#cp-pre') && !q('#cp-pre').innerText.includes('正在检查')", "合成预检")
    assert m.c.eval("+q('#cp-ep').value") == episode
    m.fill("#cp-fps", "16", "change", "确定帧率")
    m.fill('[data-cp-gain="dialogue"]', "2", decision="对白增益")
    m.fill('[data-cp-gain="music"]', "-3", decision="配乐增益")
    m.click("#cp-sub-auto", "选择字幕来源")
    path = m.download("#cp-sub-download", "review.srt")
    text = path.read_text(encoding="utf-8-sig")
    assert all(v["text"] in text for v in voices) and text.count(" --> ") == 2
    m.screen("07-合成参数")
    m.stage("合成与预览")
    m.c.eval("""performance.clearResourceTimings(); window.firstFrame=null;
        document.addEventListener('loadeddata', e=>{
          if(e.target.matches?.('.cp-video')) window.firstFrame ??= performance.now()
        },true)""")
    m.click("[data-cp-ok]", "确认合成")
    m.wait("!!q('.cp-detail[data-status=queued]')", "作业排队")
    (comp,) = m.api(uri + "/compositions")
    jid, cid = comp["job_id"], comp["id"]
    m.worker(jid)
    done = m.c.eval("performance.now()")
    m.wait(
        f"""visible(q('[data-review-composition="{jid}"]')) && q('.cp-video')?.readyState>=2""",
        "完成后首帧可用",
        20,
    )
    m.wait("!!window.firstFrame", "首帧事件")
    timing = m.c.eval(
        f"""({{first:firstFrame,url:q('.cp-video').currentSrc,
        reads:performance.getEntriesByType('resource')
          .filter(e=>new URL(e.name).pathname==='/api/compositions/{cid}' && e.responseEnd<=firstFrame)
          .map(e=>[e.startTime,e.responseEnd])}})"""
    )
    assert timing["reads"]
    reads = timing["reads"]
    m.record(
        "timing",
        "合成状态与首帧",
        reads=reads,
        worker_done=done,
        first_frame=timing["first"],
    )
    m.screen("08-合成完成")
    with m.timed("probe", "实际预览地址的分段读取"):
        info = m.c.eval("""(async()=>{
          const r=await fetch(q('.cp-video').currentSrc,{headers:{Range:'bytes=0-31'},cache:'no-store'});
          return [r.status,r.headers.get('Content-Range'),(await r.arrayBuffer()).byteLength]})()""")
        m.record("range", "预览分段响应", result=info)
    return jid, cid, text


def review_film(m, jid, cid):
    m.stage("整片审核")
    m.click(f'[data-review-composition="{jid}"]')
    m.wait(
        f"location.hash==='#review/1/a{jid}' && q('#job-review-detail video')?.readyState>=2",
        "整片载入",
    )
    js = m.c.eval
    assert js("!q('[data-export-composition]')")
    m.play("#job-review-detail video")
    review = m.api(f"/api/jobs/{jid}/review")
    approve = "[data-jsign=approved][data-anchor=artifact]"
    codes = checklist(m, "#job-review-detail", approve)
    m.fill("#job-review-note", NOTE, decision="填写整片意见")
    m.screen("09-整片审核")
    m.click(approve, "签署整片")
    m.wait(
        f"""!!q('[data-export-composition="{cid}"]') &&
        q('#job-review-detail .cr-head').innerText.includes('整条已通过')""",
        "整片签字写回",
    )
    assert js("signBody.base_version") == review["base_version"]
    assert m.api(f"/api/jobs/{jid}/review")["signatures"][0]["note"] == NOTE
    m.stage("导出工程与母版")
    m.download("[data-export-composition]", "review.zip")
    m.download("[data-download-composition]", "review.mp4")
    return codes


def check(c, token, args):
    from repositories.jobs import jobs

    folder = args.source
    media = folder / "media"
    inputs = sorted(
        [
            *folder.glob("source/*.md"),
            *folder.glob("source/*.json"),
            *media.glob("*.mp4"),
            *media.glob("*.wav"),
        ]
    )
    hashes = {str(p.relative_to(folder)): file_digest(p) for p in inputs}
    pid = bc.api("/api/projects", token, "POST", {"name": "旧码头 · 计量"})["id"]
    uri = f"/api/projects/{pid}"
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
    bc.viewport(c, 1440, 960)
    c.cmd("Page.navigate", url=bc.BASE + "/#writing/0")
    assert bc.wait_for(c, "window.q && visible(q('#doc-import'))", 12)
    m = Meter(c, token, args.output, args.watch, args.pictures)
    success = False
    try:
        eid, rows = import_story(m, folder / "source", pid)
        signed = shots(m, rows, media, args.advance)
        voices = sound(m, uri, eid, media, args.direct_audio)
        jid, cid, text = compose(m, uri, eid, voices)
        codes = review_film(m, jid, cid)
        comp = m.api(f"/api/compositions/{cid}")
        assert comp["audio_count"] == 4 and comp["shot_count"] == 10
        delivery = finish(m, cid, jid, comp["sha256"], args.output)
        m.track()
        assert not c.eval("window.__errs") and not c.dialogs
        with m.timed("probe", "交付后逐镜核对与全片解码"):
            export = verify_export(args.output, "review", comp, text, media, {})
            for proof in [*signed, {"job": jid, "checks": codes}]:
                job_id = proof["job"]
                check = bc.api(f"/api/jobs/{job_id}/review-checklist", token)
                review = bc.api(f"/api/jobs/{job_id}/review", token)
                assert (
                    check["version"] == review["base_version"]
                    and review["whole_approved"]
                )
                assert [h["code"] for h in check["human"]] == proof["checks"] and len(
                    proof["checks"]
                ) == 5
                assert all(h["state"] == "pass" for h in check["human"])
                proof["version"] = check["version"]
                proof["required"] = check["counts"]["human_required"]
                m.record(
                    "audit",
                    str(job_id),
                    version=proof["version"],
                    required=proof["required"],
                    saved=proof["checks"],
                )
            for row in signed:
                job = jobs.get(row["job"])
                assert job["idempotency_key"].startswith("shot-batch:")
                row["sha256"] = export["shots"][row["shot"]]
                assert row["sha256"] == json.loads(job["params_json"])["sha256"]
            assert all(file_digest(folder / name) == h for name, h in hashes.items())
        result = {
            "inputs": hashes,
            "composition": comp,
            "shots": signed,
            "film_checks": codes,
            "delivery": delivery,
            "export": export,
        }
        (args.output / "journey.json").write_text(
            json.dumps(result, indent=2, ensure_ascii=False)
        )
        success = True
    except Exception:
        print(
            c.eval("""[location.hash,window.__errs,document.body.innerText.slice(-600),
            qa('[data-sub]').map(e=>[e.outerHTML.slice(0,90),!!e.offsetWidth])]""")
        )
        bc.capture(c, args.output, "failed", delay=0)
        raise
    finally:
        m.save(success)
    print("通过", m.rows, delivery["source_sha256"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "--source", type=Path, default=Path("deliverables/production-tour-20261216")
    )
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--frontend", type=Path)
    p.add_argument(
        "--direct-audio", action="store_true", help="新建配乐和环境音时同时导入文件"
    )
    p.add_argument(
        "--advance", action="store_true", help="从本批移交的镜头使用通过并审下一镜"
    )
    p.add_argument("--watch", action="store_true", help="每镜和整片以原速播至结束")
    p.add_argument("--pictures", action="store_true", help="留存实拍，单独标识截图时间")
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if not __debug__ or any(args.output.iterdir()):
        p.error("要求启用断言并使用空目录")
    with bc.isolated_browser(
        bc.SIGN_RECORDER + "localStorage.setItem('fv.theme','day');",
        frontend=args.frontend.resolve() if args.frontend else None,
    ) as browser:
        check(*browser, args)
