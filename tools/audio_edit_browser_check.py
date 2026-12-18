"""隔离库 Chrome 验证音频素材编辑及保存时升级为就绪的冲突。"""
import argparse

import production_browser_check as bc
from audio_target_browser_check import seed
from nav_keyboard_browser_check import press


def check(frontend=None):
    with bc.isolated_browser(bc.FORM_RECORDER, frontend=frontend) as (c, token):
        from db import get_conn

        d = seed(token)
        path = f"/api/projects/{d['project']}/audio-clips"
        ids = {}
        for status in ("draft", "failed", "ready", "queued"):
            payload = {"episode_id": d["episodes"][0], "shot_id": d["shots"][0], "kind": "dialogue",
                           "speaker": "听澜", "text": f"潮水回来了 · {status}"}
            cid = ids[status] = bc.api(path, token, "POST", payload)["id"]
            with get_conn() as conn:
                conn.execute("UPDATE audio_clip SET status=?,notes='保留此备注' WHERE id=?", (status, cid))

        def wait(expr):
            assert bc.wait_for(c, expr), (expr, c.eval("window.__errs"))

        def open_editor(status):
            c.eval(f"""q('[data-audio-edit="{ids[status]}"]').click()""")
            wait("visible(q('#audio-edit-save')) && !q('#audio-edit').classList.contains('closing')")
            assert c.eval("q('#audio-edit-speaker').value") == "听澜"
            assert c.eval("q('#audio-edit-text').value") == f"潮水回来了 · {status}"

        bc.viewport(c, 390, 844)
        c.cmd("Page.navigate", url=f"{bc.BASE}/#audio/0")
        wait("qa('[data-audio-edit]').length===2")
        assert set(c.eval("qa('[data-audio-edit]').map(b=>Number(b.dataset.audioEdit))")) == {
            ids["draft"], ids["failed"]}
        open_editor("draft")
        c.eval("""q('#audio-edit-text').value='  ';q('#audio-edit-save').click()""")
        wait("!!q('#audio-edit-error').textContent")
        press(c, "Escape")
        wait("q('#audio-edit').hidden")
        open_editor("draft")
        c.eval("""q('#audio-edit-speaker').value=' 岑听澜 ';q('#audio-edit-text').value='潮声变了。';
                  q('#audio-edit-save').click()""")
        wait("qa('.audio-text').some(el=>el.textContent==='潮声变了。')")
        row = next(x for x in bc.api(path, token) if x["id"] == ids["draft"])
        assert (row["speaker"], row["text"], row["notes"], row["kind"], row["shot_id"]) == (
            "岑听澜", "潮声变了。", "保留此备注", "dialogue", d["shots"][0]), "保留备注与引用"
        open_editor("failed")
        with get_conn() as conn:
            conn.execute("UPDATE audio_clip SET status='ready' WHERE id=?", (ids["failed"],))
        c.eval("q('#audio-edit-text').value='保留我的输入';q('#audio-edit-save').click()")
        wait("!!q('#audio-edit-error').textContent && visible(q('#audio-edit-save'))")
        assert c.eval("q('#audio-edit-text').value") == "保留我的输入"
        assert not c.eval("window.__errs"), c.eval("window.__errs")
        print("通过 · 草稿保存、空白拒绝、Esc 取消、失败行冲突保留输入、就绪及排队隐藏编辑")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", action="store_true")
    if parser.parse_args().mutation:
        with bc.mutated_frontend("js/views/audio-edit.js", "{ kind, notes, speaker:", "{ kind, speaker:") as copy:
            try:
                check(copy)
            except AssertionError as exc:
                assert "保留备注与引用" in str(exc), exc
                print("已拦截 · 保存时清空备注")
            else:
                raise AssertionError("丢失备注未被检出")
    else:
        check()
