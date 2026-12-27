"""隔离百镜批签回归。清单是测试数据，三次签字均由浏览器发起，不评价实际画质。"""

import argparse
import hashlib
import json
import os
from contextlib import closing
from pathlib import Path

import production_browser_check as bc
from review_selection_browser_check import RECORD, check, seed

ORDER = list(range(100, 0, -1))
INCOMPLETE = 27  # 第二批中间，确认前后作业均能落签
MISSING = "content.no_defect"
STATES = {
    "content.matches_prompt": "pass",
    "content.subject_consistency": "pass",
    "content.motion_ok": "pass",
    MISSING: "pass",
    "content.dialogue_sync": "na",  # 种子没有对白轨
}

RECORDER = (
    RECORD
    + """
window.receipts=[];
const submit=window.fetch;
window.fetch=async(input,opts)=>{
  const response=await submit(input,opts);
  if(new URL(input.url||input,location.href).pathname==='/api/jobs/review-batch')
    receipts.push(await response.clone().json());
  return response;
};
"""
)


def checklist(token, jid, version, *, repair=False):
    missing = jid == INCOMPLETE and not repair
    expected = dict(STATES)
    if missing:
        expected[MISSING] = None
    items = [
        {"code": code, "state": state}
        for code, state in expected.items()
        if state and (not repair or code == MISSING)
    ]
    data = bc.api(
        f"/api/jobs/{jid}/review-checklist",
        token,
        "POST",
        {"base_version": version, "items": items},
    )
    assert data["job_id"] == jid and data["version"] == version, jid
    assert data["artifact_index"] is None and data["capability"] == "video"
    assert {row["code"]: row["state"] for row in data["human"]} == expected, jid
    assert data["missing"] == ([MISSING] if missing else []), jid
    assert data["can_approve"] is (not missing) and not data["counts"]["auto_blocking"]
    levels = {row["code"]: row["level"] for row in data["auto"]}
    for key in ("artifact.exists", "media.readable", "source.current"):
        assert levels[key] == "pass", (jid, key, levels)


def verify_queue(token, context, digest, notes, signatures):
    # 在隔离目录初始化完成后才导入后端。按镜号重读媒体，核对实际文件与所签版本。
    import jobfiles
    from artifact_fingerprint import version_for

    rows = bc.api(f"/api/projects/{context['project_id']}/job-reviews", token)
    assert [r["job_id"] for r in rows] == ORDER
    versions = {}
    combined = hashlib.sha256()
    for row in reversed(rows):
        jid = row["job_id"]
        assert row["episode_id"] == context["episode_id"] and row["shot_seq"] == jid
        assert row["reviewable"] and not row["stale"] and not row["block_reason"], jid
        (artifact,) = row["artifacts"]
        path = jobfiles.resolve_artifact(artifact["path"])
        assert path and path.name == f"{jid}.mp4" and artifact["exists"]
        data = path.read_bytes()
        assert artifact["size"] == len(data) > 0
        combined.update(data)
        version = version_for([artifact], [hashlib.sha256(data).hexdigest()])
        assert row["base_version"] == version, jid
        versions[jid] = version
        signed = jid in notes
        assert row["whole_approved"] is signed
        assert row["counts"] == {"approved": int(signed), "returned": 0, "rejected": 0}
        if signed:
            (sign,) = row["signatures"]
            assert sign["anchor"] == "artifact" and sign["decision"] == "approved"
            assert sign["note"] == notes[jid] and sign["signed_at"], jid
            assert signatures.setdefault(jid, sign) == sign, f"此前签字被改写 #{jid}"
        else:
            assert not row["signatures"], jid
    assert combined.hexdigest() == digest, "媒体内容或镜头次序改变"
    assert len({s["id"] for s in signatures.values()}) == len(notes)
    return versions


def submit(c, versions, pending, note, expected_writes, *, reject=None):
    js = c.eval
    ids = pending[:50]
    items = [{"job_id": jid, "base_version": versions[jid]} for jid in ids]
    assert js("q('[data-rv-filter=\"1\"]').getAttribute('aria-pressed')==='true'")
    assert js("qa('tr[data-rq-id]:not([hidden])').map(r=>+r.dataset.rqId)") == pending
    assert js("!checked().length && !q('[data-batch]') && visible(q('[data-rq-mark]'))")
    js("hit('[data-rq-mark]')")
    check(c, "ready() && visible(q('#batch-review-note'))", "核验后显示批签工具栏")
    assert js("checked()") == ids
    assert (
        js("""qa('[data-pick]:checked').map(b=>({
        job_id:+b.dataset.pick,base_version:b.dataset.version
    }))""")
        == items
    )
    assert js("!q('#batch-review-note').value && !q('.selection-receipt')"), (
        "上批信息串入"
    )
    assert js("writes") == expected_writes, "勾选不能代替签字"
    js("hit('#batch-review-note');q('#batch-review-note').focus()")
    c.cmd("Input.insertText", text=note)
    assert js("q('#batch-review-note').value") == note
    js("hit('[data-batch=approved]')")
    expected_writes.append(
        {
            "items": [dict(item, pending_only=True) for item in items],
            "decision": "approved",
            "note": note,
        }
    )
    check(c, "ready() && !!q('.selection-receipt') && !q('[data-batch]')", "批签刷新")
    assert js("writes") == expected_writes and not js("__errs.length")
    assert js("receipts.length") == len(expected_writes)
    receipt = js("receipts.at(-1)")
    refused = int(reject is not None)
    signed = len(ids) - refused
    assert receipt["total"] == len(ids) and receipt["decision"] == "approved"
    assert receipt["signed"] == signed and receipt["refused"] == refused
    assert [r["job_id"] for r in receipt["results"]] == ids
    summary = f"批量通过 · {signed} 条已签、{refused} 条未签"
    assert summary in js("q('.selection-receipt').innerText")
    assert js("qa('.selection-receipt li').length") == refused
    for result in receipt["results"]:
        if result["job_id"] == reject:
            assert not result["ok"] and "还差 1 项" in result["reason"]
            js("hit('.selection-receipt summary')")
            assert (
                js("q('.selection-receipt li').innerText")
                == f"#{reject}：{result['reason']}"
            )
        else:
            assert (
                result["ok"] and result["signed"] and result["decision"] == "approved"
            )
    print(f"{note} · {summary} · 未签作业 {reject or '无'}", flush=True)


def run(media):
    os.environ.update(
        FASTVIDEO_PILOT_DESKTOP_PREPARATION="0",
        FASTVIDEO_PILOT_DESKTOP_WORKSPACE="1",
        FASTVIDEO_PILOT_REVIEW_ISSUES="1",
    )
    with bc.isolated_browser(RECORDER) as (c, token), closing(c.s):
        digest = seed(token, 100, media)
        context = bc.api("/api/context", token)
        notes, signatures, writes = {}, {}, []
        versions = verify_queue(token, context, digest, notes, signatures)
        for jid in ORDER:
            checklist(token, jid, versions[jid])
        bc.viewport(c, 1440, 960)
        c.cmd("Page.navigate", url=bc.BASE + "/#review/1/a100")
        assert bc.wait_for(c, "window.ready && ready()", 14), "百镜审核中心未就绪"
        check(
            c, "qa('tr[data-rq-id] .finish-identity strong').length===100", "分镜摘要"
        )
        c.eval("""hit('[data-rv-filter="1"]')""")
        for index, note in enumerate(("首批核对", "第二批核对", "补齐后复审")):
            pending = [jid for jid in ORDER if jid not in notes]
            if index == 2:
                assert pending == [INCOMPLETE]
                checklist(token, INCOMPLETE, versions[INCOMPLETE], repair=True)
            reject = INCOMPLETE if index == 1 else None
            submit(c, versions, pending, note, writes, reject=reject)
            notes.update({jid: note for jid in pending[:50] if jid != reject})
            assert len(notes) == (50, 99, 100)[index]
            assert verify_queue(token, context, digest, notes, signatures) == versions
        assert c.eval(
            "!checked().length && q('[data-rq-mark]').disabled && !__errs.length"
        )
        assert c.eval("qa('tr[data-rq-id]:not([hidden])').length") == 0
        assert c.eval("writes") == writes
        print(
            json.dumps(
                {"sha256": digest, "signed": len(signatures), "batches": [50, 50, 1]}
            )
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--media", type=Path, help="01.mp4 至 10.mp4 所在目录，缺省使用临时色片"
    )
    if not __debug__:
        parser.error("必须开启断言")
    run(parser.parse_args().media)
