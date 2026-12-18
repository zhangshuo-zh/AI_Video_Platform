"""空库 Chrome 验收原稿导入、目标分集、离线历史恢复和可选资产入库。无需外部模型。"""
from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path

import production_browser_check as bc

RECORDER = bc.FORM_RECORDER + "localStorage.setItem('fv.theme', 'day');"
MUTATIONS = {
    "context": ("writing-draft.js", "episode_id: created.episode_id,", "episode_id: null,", "文档与当前集同步"),
    "assets": ("writing-shot-import.js", "payload.asset_item_ids = [...state.includeAssets]",
               "payload.asset_item_ids = []", "仅导入所选镜头和所选资产"),
    "dialogue": ("writing-shot-import.js", "payload.include_dialogue = true",
                 "payload.include_dialogue = false", "台词只登记到该镜头，不提交配音"),
    "history": ("writing-extraction.js", "api.extractRuns(state.pid, state.docId)",
                "api.extractRuns(state.pid)", "历史按当前文档查询"),
    "version": ("writing-extraction.js", "runs.find(run => same(run)", "runs.find(run => true", "旧版候选不可续用"),
}


def sample(source: Path) -> dict:
    lines = [line.strip() for line in source.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    assert len(lines) >= 2, "示例至少两行"
    dialogue = next((line for line in lines if "：" in line), lines[1])
    return {
        "characters": [{"name": "听雨人", "evidence": {"quote": lines[0]}}],
        "scenes": [{"name": "廊下", "evidence": {"quote": lines[0]}}],
        "props": [{"name": "旧灯", "evidence": {"quote": lines[1]}}],
        "shots": [{"summary": "起风", "index": 1, "evidence": {"quote": lines[0]}},
                  {"summary": "雨落", "index": 2, "scene": "廊下", "asset_refs": ["听雨人", "旧灯"],
                   "dialogue": [dialogue], "evidence": {"quote": dialogue}}],
    }


def check(c, token, source: Path, out: Path | None):
    def wait(expr: str, label: str):
        assert bc.wait_for(c, expr), (label, c.eval("""[location.hash,window.__errs,
            q('#nd-manual-error')?.innerText,q('#ex-body')?.innerText?.slice(0,180)]"""))
        print("通过 ·", label, flush=True)

    def click(selector: str):
        assert c.eval(f"visible(q('{selector}'))"), selector
        c.eval(f"q('{selector}').click()")

    def fill(selector: str, value: str, event="input"):
        c.eval(f"q('{selector}').value={json.dumps(value)};q('{selector}').dispatchEvent(new Event('{event}'))")

    def capture(name):
        bc.capture(c, out, name)

    def viewport(width, height):
        bc.viewport(c, width, height)

    def choose_file(selector, file):
        bc.choose_file(c, selector, file)

    def upload():
        choose_file("#nd-file-input", source)
        wait("!q('#nd-save').disabled && q('#nd-title').value.length && q('#nd-body').value.length", "文件读取与标题填充")
        assert c.eval("q('#nd-title').value") == source.stem[:80]
        assert c.eval("q('#nd-body').value") == source.read_text(encoding="utf-8-sig")

    def extraction(doc_id):
        content = bc.api(f"/api/documents/{doc_id}/content", token)
        return bc.api(f"{project}/extract/import", token, "POST", {
            "doc_id": int(doc_id), "base_version": content["version"],
            "raw": json.dumps(sample(source), ensure_ascii=False)})

    pid = bc.api("/api/projects", token, "POST", {"name": "原稿导入与分镜复查"})["id"]
    project = f"/api/projects/{pid}"
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": None})
    viewport(1440, 900)
    c.cmd("Page.navigate", url=f"{bc.BASE}/#writing/1")
    wait("window.q && visible(q('#doc-import'))", "空项目不必先建分集")
    click("#doc-import")
    assert c.eval("q('#nd-target-episode').value==='new'")
    with tempfile.TemporaryDirectory(prefix="fv-manuscript-invalid-") as tmp:
        bad = Path(tmp) / "乱码.txt"
        bad.write_bytes(b"\xff\xff")
        choose_file("#nd-file-input", bad)
        wait("""q('#nd-manual-error').innerText.includes('UTF-8') && !q('#nd-body').value
             && !q('#nd-title').value && !q('#nd-body').readOnly""", "拒绝乱码，允许重新选稿")
        assert not bc.api(f"{project}/episodes", token)
    upload()
    capture("import")
    viewport(390, 844)
    wait("""q('#nd-modal .modal-body').scrollWidth<=q('#nd-modal .modal-body').clientWidth+1
         && q('#nd-save').getBoundingClientRect().right<=innerWidth""", "窄屏导入不横向裁切")
    capture("import-mobile")
    # 第一次建档失败，已建的集仍应在表单中，第二次点击不得再建一集。
    c.eval("""(async()=>{const {api}=await import('/js/api.js');const old=api.createDocument;
      api.createDocument=async()=>{api.createDocument=old;throw Error('模拟登记失败')};})()""")
    click("#nd-save")
    wait("visible(q('#nd-save')) && +q('#nd-target-episode').value>0", "部分失败保留分集与正文")
    c.eval("q('.toast-x')?.click()")
    click("#nd-save")
    wait("visible(q('#doc-editor-title')) && q('#cur-episode').innerText==='第 1 集'", "文档与当前集同步")
    episodes = bc.api(f"{project}/episodes", token)
    assert len(episodes) == 1 and episodes[0]["title"] == source.stem[:60]
    eid = episodes[0]["id"]
    doc = bc.api(f"{project}/documents", token)[0]
    assert doc["episode_id"] == eid == bc.api("/api/context", token)["episode_id"]
    text = source.read_text(encoding="utf-8-sig").rstrip("\n")
    assert c.eval("q('#doc-text').value").rstrip("\n") == text
    did = doc["id"]
    extraction(did)
    viewport(1440, 900)
    click("#doc-extract")
    wait("visible(q('#ex-resume'))", "未配置模型也能继续已有拆解")
    assert c.eval(f"""performance.getEntriesByType('resource').some(
                  r => r.name.includes('{project}/extract/runs?doc_id={did}'))"""), "历史按当前文档查询"
    click("#ex-resume")
    wait("visible(q('[data-ex-kind=shot]'))", "候选无需重新提交")
    click("[data-ex-kind=shot]")
    assert c.eval("""!q('.ex-asset-chk:checked') && !q('#ex-dialogue').checked
                  && document.querySelectorAll('.ex-shot-chk:checked').length===2""")
    click("#ex-batch-assets summary")
    click("#ex-asset-all")
    click(".ex-asset-chk")
    click(".ex-shot-chk")
    click("#ex-dialogue")
    click("[data-ex-kind=scene]")
    click("[data-ex-kind=shot]")
    assert c.eval("""document.querySelectorAll('.ex-asset-chk:checked').length===2 && !q('.ex-shot-chk').checked
                  && q('#ex-dialogue').checked && q('#ex-dialogue-count').innerText.includes('1 条')""")
    capture("choices")
    viewport(390, 844)
    wait("""q('#ex-actions').scrollWidth<=q('#ex-actions').clientWidth+1
         && q('#ex-import-shots').getBoundingClientRect().right<=innerWidth
         && q('#ex-body').scrollWidth<=q('#ex-body').clientWidth+1""", "窄屏候选和提交按钮可见")
    capture("choices-mobile")
    wait("visible(q('#ex-import-shots'))", "所选镜头资产匹配完成")
    click("#ex-import-shots")
    wait("visible(q('#ex-goto-shots')) || q('#ex-body').innerText.includes('资产匹配已变化')",
         "一次提交后可继续查看该集分镜")
    assert c.eval("visible(q('#ex-goto-shots'))"), "仅导入所选镜头和所选资产"
    shots = bc.api(f"/api/episodes/{eid}/shots", token)
    assert len(shots) == 1 and shots[0]["summary"] == "雨落" and len(shots[0]["asset_ids"]) == 2, "仅导入所选镜头和所选资产"
    clips = bc.api(f"{project}/audio-clips", token)
    assert (len(clips) == 1 and clips[0]["shot_id"] == shots[0]["id"] and clips[0]["job_id"] is None
            and clips[0]["kind"] == "dialogue"), "台词只登记到该镜头，不提交配音"
    wait("q('#ex-import-note').innerText.includes('登记 1 条台词')", "登记台词回执与音频中心一致")
    click("#ex-goto-shots")
    wait("location.hash==='#writing/2' && !!q('[data-shot-wb]')", "直接进入分镜页")

    viewport(1440, 900)
    bc.mc.go(c, f"{bc.BASE}/#writing/1/a{did}")
    wait("visible(q('#doc-text'))", "按文档链接返回")
    fill("#doc-text", text + "\n新版本")
    click("#doc-extract")
    wait("visible(q('[data-d-ok]'))", "脏稿先询问")
    click("[data-d-ok]")
    wait("visible(q('#ex-close')) && q('#ex-body').innerText.includes('暂时不可用')", "保存后继续")
    assert "新版本" in bc.api(f"/api/documents/{did}/content", token)["content"]
    wait("!q('#ex-resume').hasAttribute('aria-busy')", "历史查询完毕")
    assert not c.eval("visible(q('#ex-resume'))"), "旧版候选不可续用"
    click("#ex-close")
    wait("q('#ex-modal').hidden", "可关闭")
    click("#doc-import")
    fill("#nd-target-episode", "", "change")
    upload()
    click("#nd-save")
    wait(f"visible(q('#doc-extract')) && location.hash!=='#writing/1/a{did}'", "支持共用稿")
    shared = next(d for d in bc.api(f"{project}/documents", token) if d["episode_id"] is None)
    extraction(shared["id"])
    histories = bc.api(f"{project}/extract/runs?doc_id={did}", token)
    assert [run["doc_id"] for run in histories] == [did]
    click("#doc-extract")
    wait("visible(q('#ex-resume'))", "共用稿匹配本稿历史")
    with tempfile.TemporaryDirectory(prefix="fv-breakdown-") as tmp:
        raw = Path(tmp) / "拆解.json"
        raw.write_text(json.dumps(sample(source), ensure_ascii=False), encoding="utf-8")
        choose_file("#ex-file", raw)
        wait("visible(q('[data-ex-kind=shot]')) && q('#ex-body').innerText.includes('保留上次') && !q('#ex-force-rerun')",
             "重复载入共用稿拆解保留进度，不显示重新计费操作")
    click("[data-ex-kind=shot]")
    fill("#ex-shot-ep", "new", "change")
    fill("#ex-episode-title", "台风过后")
    click("#ex-batch-assets summary")
    click("#ex-asset-all")
    wait("visible(q('#ex-import-shots'))", "所选镜头资产匹配完成")
    click("#ex-import-shots")
    wait("""visible(q('#ex-import-shots')) && q('#ex-body .modal-err')?.innerText.includes('合并')
         && +q('#ex-shot-ep').value>0 && document.querySelectorAll('.ex-asset-chk:checked').length===3""",
         "资产冲突时保留分集与勾选，可取消资产后重试")
    retry_target = c.eval("+q('#ex-shot-ep').value")
    assert not bc.api(f"/api/episodes/{retry_target}/shots", token)
    click("#ex-asset-none")
    wait("visible(q('#ex-import-shots'))", "所选镜头资产匹配完成")
    click("#ex-import-shots")
    wait("visible(q('#ex-goto-shots')) && q('#cur-episode').innerText==='第 2 集'", "共用稿原地建集并同步上下文")
    eps = bc.api(f"{project}/episodes", token)
    assert len(eps) == 2 and eps[1]["title"] == "台风过后" and eps[1]["id"] == retry_target
    assert len(bc.api(f"/api/episodes/{eps[1]['id']}/shots", token)) == 2
    assert bc.api(f"{project}/audio-clips", token) == clips, "未勾选登记，台词不重复写入"
    assert not c.eval("window.__errs"), c.eval("window.__errs")


def main(source, out=None, frontend=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, source, out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=list(MUTATIONS))
    parser.add_argument("--source", type=Path, help="可选本地 UTF-8 测试稿，至少两行非空正文")
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="fv-manuscript-") as tmp:
        src = args.source or Path(tmp) / "廊下听雨.md"
        if not args.source:
            src.write_text("廊下的人听着风声。\n听雨人：雨落在旧灯边上。\n", encoding="utf-8")
        if args.mutation:
            script, old, new, reason = MUTATIONS[args.mutation]
            with bc.mutated_frontend("js/views/" + script, old, new) as copy:
                try:
                    main(src, frontend=copy)
                except AssertionError as error:
                    assert reason in str(error), error
                    print("已拦截 ·", reason)
                else:
                    raise AssertionError("未被拦截 " + reason)
        else:
            main(src, out=args.screenshots)
