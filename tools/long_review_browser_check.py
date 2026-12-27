"""同素材长片首审、返工与追溯。只允许独立测试项目和真实本地视频，计时不含造数与核验。"""

import argparse
import hashlib
import json
import subprocess
import tempfile
from contextlib import nullcontext
from functools import partial
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import production_browser_check as bc
from efficiency_meter import Meter

RECORDER = (
    bc.FORM_RECORDER
    + """
window.receipts=[]; window.writes=[]; window.failures=[];
performance.setResourceTimingBufferSize(12000);
const baseFetch=window.fetch;
window.fetch=async (input,opt={})=>{
    const path=new URL(input.url||input,location.href).pathname;
    const r=await baseFetch(input,opt);
    if(opt.method==='POST' && /^\\/api\\/shots\\/\\d+\\/media$/.test(path)){
        const item=await r.clone().json();
        receipts.push({sid:Number(path.split('/')[3]),job:item.job_id});
    }
    if(path.endsWith('/review-sign') && opt.method==='POST'){
        const body=JSON.parse(opt.body);
        writes.push({job:Number(path.split('/')[3]),version:body.base_version,decision:body.decision});
    }
    if(!r.ok && /review-|workbench/.test(path)) failures.push([path,r.status]);
    return r;
};
"""
)
APPROVE = "[data-jsign=approved]"
REPLACE = {6, 10}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(p):
    return json.loads(p.read_text(encoding="utf-8-sig"))


def save(p, data):
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2))


def materialize(source, archive, count, temp):
    """用真实镜头循环扩容，流复制只加每镜标识，故意让新旧版同名异内容。"""
    docs = read(source / "source/雨夜接头.json")["shots"]
    assert len(docs) == 10
    result = []
    for name in ("初剪", "修订"):
        (temp / name).mkdir()
    with ZipFile(archive) as z:
        for i in REPLACE:
            (temp / f"{i}.mp4").write_bytes(z.read(f"media/S01E01_Shot{i:03d}.mp4"))
    for i in range(1, count + 1):
        pos = (i - 1) % 10 + 1
        doc = docs[pos - 1]
        row = {
            "seq": i,
            "source": pos,
            "summary": f"镜{i:03} · " + doc["summary"],
            "duration": doc["duration_hint"],
            "media": {},
        }
        for stage, original in [
            ("初剪", source / "media" / f"{pos:02}.mp4"),
            ("修订", temp / f"{pos}.mp4"),
        ]:
            if stage == "修订" and pos not in REPLACE:
                continue
            dest = temp / stage / f"Shot{i:03}.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-i",
                    str(original),
                    "-map",
                    "0",
                    "-c",
                    "copy",
                    "-metadata",
                    f"title=shot-{i}",
                    "-movflags",
                    "+faststart",
                    str(dest),
                ],
                check=True,
            )
            row["media"][stage] = {
                "file": dest.name,
                "sha256": digest(dest),
                "origin": digest(original),
            }
        result.append(row)
    all_media = [v["sha256"] for r in result for v in r["media"].values()]
    assert len(set(all_media)) == len(all_media) == count * 6 // 5
    return result


def import_batch(m, folder, rows):
    again = folder.name == "修订"
    m.stage("返工导入" if again else "首批导入")
    js = m.c.eval
    if again:
        m.click("#sw-back")
        m.wait(
            "location.hash.startsWith('#writing/2') && visible(q('#shot-batch-media'))",
            "回到本集",
        )
    m.click("#shot-batch-media")
    js("window.receipts=[]")
    m.choose("#bm-dir", folder, "选择目录")
    n = len(rows)
    m.wait(
        f"q('[data-bm-tab=all]')?.textContent==='全部 {n}' && !q('#bm-body').inert",
        "本地预览",
        60,
    )
    if again:
        assert js("q('#bm-submit').disabled && !q('[data-bm-pick]:checked')")
        for i, row in enumerate(rows):
            if i and i % 12 == 0:
                m.click('[data-bm-page="1"]')
            card = f'[data-bm-row][data-seq="{row["seq"]}"]'
            assert js(
                f"q('{card}')?.innerText.includes('已有视频作业') && !q('{card} [data-bm-pick]').checked"
            )
            m.click(card + " [data-bm-pick]", "核对已有版本并允许上传")
    assert js("q('#bm-submit').textContent") == f"确认导入 {n} 镜"
    m.screen(folder.name + "文件核对")
    m.click("#bm-submit", "核对镜号与数量")
    m.wait(
        f"!q('#bm-body').inert && q('[data-bm-tab=done]')?.textContent==='已完成 {n}'",
        "完成导入",
        180,
    )
    got = js("receipts")
    assert [v["sid"] for v in got] == [r["sid"] for r in rows]
    assert len({v["job"] for v in got}) == n
    for row, item in zip(rows, got, strict=True):
        row["media"][folder.name]["job"] = item["job"]
    m.stage("返工复审" if again else "逐镜初审")
    m.click(f'[data-bm-review="{got[0]["job"]}"]')


def trace(m, row, inline):
    m.stage("新旧版追踪")
    js = m.c.eval
    old = row["media"]["初剪"]
    jid = old["job"]
    if not inline:
        m.click("#sw-review-history summary")
        assert js(f"""qa('#sw-review-history[open] .sw-review-note').some(n=>
            n.innerText.split(/\\s+/)[0]==='#{jid}' && n.innerText.includes('退回') && n.innerText.includes('{old["note"]}'))""")
    m.click("#sw-ab-review", "对照原件与新版")
    m.wait(
        "['a','b'].every(k=>q('#sw-ab-vid-'+k)?.readyState>=2 && visible(q('#sw-ab-vid-'+k)))",
        "双侧画面可用",
    )
    for side, stage in [("a", "修订"), ("b", "初剪")]:
        job = row["media"][stage]["job"]
        assert js(f"""+q('#sw-ab-sel-{side}').value==={job} &&
            new URL(q('#sw-ab-vid-{side}').currentSrc).pathname==='/api/jobs/{job}/artifacts/0'""")
    if inline:
        assert js(f"""(()=>{{const pane=q('#sw-ab-modal [data-pane=b] [data-take-review]');
            return pane?.dataset.decision==='returned' && +pane.dataset.job==={jid} &&
            pane.dataset.relation==='candidate' && pane.querySelector('[data-take-note]')?.textContent.includes('{old["note"]}')}})()""")
    if row["seq"] == 6:
        m.screen("同名版本追溯")
    m.record(
        "compare", "对照核对", seq=row["seq"], old=jid, new=row["media"]["修订"]["job"]
    )
    m.click("#sw-ab-close")
    m.wait("!visible(q('#sw-ab-close'))", "返回待签版本")
    m.stage("返工复审")


def review(m, rows, stage, opts):
    js = m.c.eval
    again = stage == "修订"
    for i, row in enumerate(rows):
        item = row["media"][stage]
        seq, jid, sid = row["seq"], item["job"], row["sid"]
        m.wait(
            f"""!!q('[data-jump="{sid}"][aria-current=step]') &&
           +q('#sw-review-target')?.dataset.reviewJob==={jid} &&
           q('#sw-review-target video')?.readyState>=2 && !!q('#sw-checks [data-check]')""",
            f"就绪 {seq}",
        )
        assert js(
            f"new URL(q('#sw-review-target video').currentSrc).pathname==='/api/jobs/{jid}/artifacts/0'"
        )
        if again:
            trace(m, row, opts.inline)
        codes = js("qa('#sw-checks [data-state=pass]').map(x=>x.dataset.check)")
        assert len(codes) == len(set(codes)) == 5 and "content.no_defect" in codes
        assert js(
            f"q('{APPROVE}').disabled && !q('#sw-checks button.primary') && !q('#sw-review-note').value"
        ), "新版不得继承清单、意见或签署"
        send_back = not again and "修订" in row["media"]
        states = {}
        for code in codes:
            state = "issue" if send_back and code == "content.no_defect" else "pass"
            key = f'#sw-checks [data-check="{code}"][data-state="{state}"]'
            m.click(key, "判断 " + code + " " + state)
            m.wait(
                f"q('{key}')?.classList.contains('primary') && !q('#sw-checks').hasAttribute('aria-busy')",
                "清单落库",
            )
            states[code] = state
        decision = "returned" if send_back else "approved"
        note = f"镜{seq}" + (
            "请修正跨镜道具"
            if send_back
            else "修订对照已核验"
            if again
            else "初审核对完成"
        )
        # 能签表示已看完必看项，判定不合格仍须由审核人决定是否退回。
        assert js(f"visible(q('{APPROVE}'))")
        m.fill("#sw-review-note", note, decision="填写审核意见")
        item.update(states=states, decision=decision, note=note)
        if seq == 6 and not again:
            m.screen("退回前")
        more = i + 1 < len(rows)
        js("window.prior=q('#sw-review-target')")
        if more and (not send_back or opts.advance):
            m.click(
                "#sw-return-next" if send_back else "#sw-approve-next",
                "签字 " + decision,
            )
            nxt = rows[i + 1]["media"][stage]["job"]
            m.wait(
                f"!prior.isConnected && +q('#sw-review-target')?.dataset.reviewJob==={nxt}",
                "签字并换镜",
            )
        else:
            m.click(f"[data-jsign={decision}]", "签字 " + decision)
            m.wait(
                f"""!prior.isConnected && +q('#sw-review-target')?.dataset.reviewJob==={jid}
              && q('.sd-version .chip')?.textContent==='{"退回" if send_back else "通过"}'""",
                "原镜签字确认",
            )
            if more:
                m.click("[data-step=next]")
        if (i + 1) % 10 == 0 or i + 1 == len(rows):
            print(stage, i + 1, len(rows), flush=True)
        m.record("sign", decision, shot=sid, seq=seq, job=jid)


def verify(m, rows):
    from repositories.jobs import jobs

    writes = m.c.eval("writes")
    items = [
        (r, r["media"][stage])
        for stage in ("初剪", "修订")
        for r in rows
        if stage in r["media"]
    ]
    assert len(writes) == len(items) == len({w["job"] for w in writes})
    for (row, item), write in zip(items, writes, strict=True):
        jid = item["job"]
        assert write["job"] == jid and write["decision"] == item["decision"]
        job = jobs.get(jid)
        assert (
            job["shot_id"] == row["sid"]
            and json.loads(job["params_json"])["sha256"] == item["sha256"]
        )
        review = bc.api(f"/api/jobs/{jid}/review", m.token)
        checks = bc.api(f"/api/jobs/{jid}/review-checklist", m.token)
        (signature,) = review["signatures"]
        assert checks["version"] == review["base_version"] == write["version"]
        assert (
            signature["anchor"] == "artifact"
            and signature["decision"] == item["decision"]
            and signature["note"] == item["note"]
        )
        assert checks["can_approve"] and checks["counts"]["human_issues"] == int(
            item["decision"] == "returned"
        )
        assert review["whole_approved"] == (item["decision"] == "approved")
        from repositories.reviews import reviews

        (signed,) = reviews.signs(reviews.JOB, jid)
        assert (
            signed["base_version"] == write["version"]
            and signed["id"] == signature["id"]
        )
        assert {h["code"]: h["state"] for h in checks["human"]} == item["states"]
        item["version"] = write["version"]
    for row in rows:
        board = bc.api(f"/api/shots/{row['sid']}/workbench", m.token)
        assert (
            board["videos"]["formal_job_id"]
            == row["media"].get("修订", row["media"]["初剪"])["job"]
        )
        if "修订" in row["media"]:
            assert row["media"]["修订"]["version"] != row["media"]["初剪"]["version"]


def run(opts, temp, rows):
    service = bc.mc.H.start_service
    source = (
        patch.object(
            bc.mc.H, "start_service", partial(service, backend=opts.backend.resolve())
        )
        if opts.backend
        else nullcontext()
    )
    with source, bc.isolated_browser(RECORDER, frontend=opts.frontend) as (c, token):
        pid = bc.api("/api/projects", token, "POST", {"name": "长片复审 · 旧码头"})[
            "id"
        ]
        eid = bc.api(
            f"/api/projects/{pid}/episodes",
            token,
            "POST",
            {"title": f"第 1 集 · {len(rows)} 镜"},
        )["id"]
        for row in rows:
            shot = bc.api(
                f"/api/episodes/{eid}/shots",
                token,
                "POST",
                {
                    "summary": row["summary"],
                    "prompt": row["summary"],
                    "duration": row["duration"],
                },
            )
            assert shot["seq"] == row["seq"]
            row["sid"] = shot["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
        bc.viewport(c, 1440, 960)
        c.cmd("Page.navigate", url=bc.BASE + "/#writing/2")
        assert bc.wait_for(c, "window.q && visible(q('#shot-batch-media'))", 15)
        m = Meter(c, token, opts.output, False, opts.pictures)
        ok = False
        try:
            for stage in ("初剪", "修订"):
                selected = [row for row in rows if stage in row["media"]]
                import_batch(m, temp / stage, selected)
                review(m, selected, stage, opts)
            m.track()
            assert not c.eval("__errs") and not c.eval("failures") and not c.dialogs
            save(
                opts.output / "resources.json",
                c.eval("""performance.getEntriesByType('resource')
              .filter(e=>/\\/(workbench|review-checklist|review-sign)$/.test(new URL(e.name).pathname))
              .map(e=>[new URL(e.name).pathname,e.startTime,e.responseEnd,e.transferSize])"""),
            )
            print("核验清单、版本和正式作业", flush=True)
            with m.timed("probe", "终态逐项回读"):
                verify(m, rows)
            ok = True
        except Exception:
            print(
                c.eval("""[location.hash,window.__errs,window.failures,
              q('#bm-message')?.textContent,q('#sw-review-history')?.innerText?.slice(0,180),
              q('#sw-review-target')?.innerText?.slice(-300),document.body.innerText.slice(-250)]""")
            )
            bc.capture(c, opts.output, "失败", 0)
            raise
        finally:
            save(opts.output / "proof.json", rows)
            m.save(ok)
        print(
            {
                k: round(sum(row[k] for row in m.rows), 3)
                for k in ["actions", "decisions", "pages", "wait_ms"]
            }
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, choices=[10, 50, 100], required=True)
    parser.add_argument(
        "--source", type=Path, default=Path("deliverables/production-tour-20261216")
    )
    parser.add_argument(
        "--rework", type=Path, required=True, help="含第六、十镜真实修订视频的工程包"
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--frontend", type=Path)
    parser.add_argument("--backend", type=Path)
    parser.add_argument(
        "--inline", action="store_true", help="直接在对比窗口查看原版的退回意见"
    )
    parser.add_argument("--advance", action="store_true", help="使用退回并继续")
    parser.add_argument("--pictures", action="store_true")
    opts = parser.parse_args()
    opts.output.mkdir(parents=True, exist_ok=True)
    if not __debug__ or any(opts.output.iterdir()):
        parser.error("请启用断言并指定空目录")
    with tempfile.TemporaryDirectory() as folder:
        temp = Path(folder)
        rows = materialize(opts.source, opts.rework, opts.count, temp)
        run(opts, temp, rows)


if __name__ == "__main__":
    main()
