"""临时空库，验证别名消歧、工作版差异、沿用与人工返工。无模型请求。"""
import argparse
import json
from pathlib import Path

import production_browser_check as bc

MUTATIONS = {
    "ambiguity": ("views/writing-shot-import.js", "Boolean(preview && !preview.ready())", "false",
                  "未选重名资产时禁止导入"),
    "reuse": ("change-impact.js", "writable && item.can_reuse", "writable", "纯剪辑无需重新签素材"),
    "focus": ("change-impact.js", "shot_id: item.shot_id,\n          taskOrigin:", "shot_id: -1,\n          taskOrigin:",
              "定位到目标镜头"),
}


def check(c, token, output):
    import services
    import worker
    from composition import service
    from config import FILES_DIR
    from db import get_conn
    from repositories.audio import clips
    from repositories.content import assets, shots
    from repositories.jobs import jobs
    from repositories.reviews import reviews
    from services.jobs_pkg.dependencies import snapshot
    from tests.test_m3_features import _make_approved_video, _write_test_png

    def wait(expr, note):
        assert bc.wait_for(c, f"!!({expr})", 9), (note, c.eval(
            "[location.hash,window.__errs,q('#ex-body')?.innerText.slice(-360),q('[data-changes]')?.innerText]"))
        print("通过 ·", note, flush=True)

    def click(sel):
        assert bc.wait_for(c, f"visible(q('{sel}'))", 6), sel
        c.eval(f"q('{sel}').click()")

    def post(path, **data):
        return bc.api(path, token, "POST", data)

    uid = bc.mc._admin_id()
    pid = post("/api/projects", name="雨夜旧码头 · 变更复核")["id"]
    project = f"/api/projects/{pid}"
    eid = post(project + "/episodes", title="风起长桥")["id"]
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    ids = [assets.create(pid, "character", name, "", "", ["阿澜"])["id"] for name in ("云澜", "岑听澜")]
    bridge = assets.create(pid, "scene", "长桥", "", "", [])["id"]
    lines = ["阿澜走过长桥", "她转身看向岸边", "雨落在石阶上"]
    doc = services.create_document(pid, eid, "script", "风起长桥", "\n".join(lines), "验收")["row"]
    raw = [{"index": i + 1, "summary": line, "evidence": line} for i, line in enumerate(lines)]
    raw[0].update(scene="长桥", dialogue=["阿澜：等一下。"], asset_refs=["阿澜"])
    post(project + "/extract/import", doc_id=doc["id"], base_version=services.read_content(doc)["version"],
         raw=json.dumps({"shots": raw}, ensure_ascii=False))
    bc.viewport(c, 1440, 930)
    bc.mc.go(c, f"{bc.BASE}/#writing/1/a{doc['id']}")
    wait("visible(q('#doc-extract'))", "进入原稿")
    corpus = (Path(__file__).resolve().parents[1] / "app/backend/tests/asset_matching_cases.json").read_text()
    assert c.eval("""(async()=>{
      const {createMatcher}=await import('/js/views/writing-match.js');
      const {assets,cases}=""" + corpus + """;
      const match=createMatcher(assets);
      return cases.every(([text,want])=>JSON.stringify(match(text).map(i=>assets[i].id))===JSON.stringify(want))
        && match('文'.repeat(4095)+'长桥码头').join(',')==='5';
    })()"""), "编辑器与后端共用的词表"
    wait("qa('[data-matched-asset]').length===3", "编辑器标出两个别名候选与长桥")
    click("#doc-extract")
    click("#ex-resume")
    click("[data-ex-kind=shot]")
    wait("q('[data-match]')?.options.length===3 && qa('[data-match]').length===1", "只处理一处歧义")
    assert c.eval("q('#ex-import-shots').disabled"), "未选重名资产时禁止导入"
    click("#ex-dialogue")
    c.eval(f"q('[data-match]').value='{ids[1]}'; q('[data-match]').dispatchEvent(new Event('change'))")
    wait("visible(q('#ex-import-shots'))", "处理后允许导入")
    bc.capture(c, output, "01-match")
    click("#ex-import-shots")
    wait("visible(q('#ex-goto-shots'))", "一并登记对白")
    rows = shots.list_by_episode(eid)
    sids = [s["id"] for s in rows]
    assert set(json.loads(rows[0]["asset_ids"])) == {bridge, ids[1]}
    assert clips.list(pid)[0]["speaker"] == "岑听澜"
    print("通过 · 落库角色和台词均为岑听澜", flush=True)
    original = f"shots/{pid}/source.png"
    replacement = f"shots/{pid}/next.png"
    _write_test_png(FILES_DIR / original)
    _write_test_png(FILES_DIR / replacement, color="gold")
    for i, sid in enumerate(sids):
        shots.set_frame_image(sid, first_frame_image=original)
        shot = shots.get(sid)
        job = _make_approved_video(pid, eid, sid, uid, ["teal", "gold", "navy"][i])
        # 色片模拟生成的画面。输入快照走与真实提交相同的实现，第二镜模拟本地导入。
        inputs = snapshot(shot, pid, {"image": original} if i != 1 else {}, imported=i == 1)
        with get_conn() as conn:
            conn.execute("UPDATE job SET source_inputs_json=?, source_version=? WHERE id=?",
                         (inputs, services.shot_source_version(shot), job["id"]))
    comp = service.create(pid, eid, uid)
    assert worker.run_once("change-test") == comp["job_id"]
    job = jobs.get(comp["job_id"])
    assert job["status"] == "succeeded", job["error_message"]
    reviews.upsert_sign(project_id=pid, target_kind=reviews.JOB, target_id=job["id"], gate_id=None,
                        base_version=services.artifact_version(job), anchor="artifact", decision="approved",
                        note="验收", user_id=uid)
    for sid in sids:
        shots.set_frame_image(sid, first_frame_image=replacement)
    with get_conn() as conn:
        conn.execute("UPDATE shot SET trim_in_ms=300 WHERE id=?", (sids[1],))
    count = len(jobs.list([pid]))
    bc.mc.go(c, f"{bc.BASE}/#production")
    wait("qa('[data-change-shot]').length===3", "生产工作台对照已签版")
    first, second, third = [f'[data-change-shot=\\"{sid}\\"]' for sid in sids]
    wait(f"q('{first}').innerText.includes('首帧（已换图）') && visible(q('{first} [data-choose=reuse]'))",
         "旧首帧只影响用过该图的作业")
    assert c.eval(f"q('{second}').innerText.includes('入点 0 秒 → 0.3 秒') && !q('{second} [data-choose]') "
                  f"&& q('{second}').innerText.includes('2 → 3')"), "纯剪辑无需重新签素材"
    click("[data-task-group=changes] summary")
    click("[data-task-group=changes] li:nth-child(2) [data-plan]")
    wait(f"document.activeElement===q('{second}')", "待办准确聚焦第二镜的剪辑变更")
    c.eval("q('[data-changes]').scrollIntoView({block:'center'})")
    bc.capture(c, output, "02-changes")
    bc.viewport(c, 390, 844)
    wait("q('[data-changes]').scrollWidth<=q('[data-changes]').clientWidth+1", "390px 变更卡片无横向溢出")
    bc.viewport(c, 1440, 930)
    for row, kind, reason in [(first, "reuse", "手势与道具一致，保留原版"), (third, "rework", "按新首帧修改光线")]:
        click(f"{row} [data-choose={kind}]")
        assert c.eval(f"q('{row} [data-change-confirm]').disabled")
        c.eval(f"q('{row} textarea').value='{reason}';q('{row} textarea').dispatchEvent(new Event('input'))")
        click(f"{row} [data-change-confirm]")
        wait(f"q('{row}')?.textContent.includes('{reason}') && !q('{row} textarea')", "处理后保留理由 " + kind)
    assert len(jobs.list([pid])) == count
    c.eval("q('[data-change-list] details').open=true; q('[data-changes]').scrollIntoView({block:'center'})")
    bc.capture(c, output, "03-decision")
    click(f"{third} [data-change-work]")
    wait("q('.iw-dialog')?.innerText.includes('按新首帧修改光线')", "进入已有返工记录，未触发生成")
    bc.mc.go(c, f"{bc.BASE}/#production")
    wait(f"visible(q('{second} [data-change-go]'))", "重载保留剪辑提醒")
    wait("qa('[data-task-group=changes] li').length===1 && !!q('[data-task-group=issues]')",
         "沿用与返工后仅剩独立剪辑变化，问题另列")
    click(f"{second} [data-change-go]")
    wait(f"location.hash==='#shot/0/a{sids[1]}' && visible(q('#sw-trim-scrubber'))", "定位到目标镜头")
    assert not c.eval("window.__errs")


def main(frontend=None, output=None):
    with bc.isolated_browser(bc.FORM_RECORDER + "localStorage.setItem('fv.theme','day');",
                             frontend=frontend) as (c, token):
        check(c, token, output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--mutation", choices=MUTATIONS)
    args = parser.parse_args()
    if args.mutation:
        file, old, new, label = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + file, old, new) as copy:
            try:
                main(copy)
            except AssertionError as exc:
                assert label in str(exc), exc
                print("已拦截 ·", label)
            else:
                raise AssertionError("未拦截 " + label)
    else:
        main(output=args.output)
