"""隔离库与无头 Chrome，检查统一关键帧的跨页设计、图板切格、旧帧保护和真实写入。"""
import argparse
import hashlib
import json
from pathlib import Path

import production_browser_check as bc
from PIL import Image

RECORDER = bc.FORM_RECORDER + r"""
window.fill = (selector,value) => {
  const el = q(selector);
  el.value = value;
  el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', {bubbles:true}));
};
window.tiles = () => qa('#kb-grid canvas').map(canvas =>
  Array.from(canvas.getContext('2d').getImageData(10,10,1,1).data).slice(0,3));
window.writes = [];
const sendBoard = window.fetch;
window.fetch = (url,opts) => {
  if (String(url).endsWith('/keyframe-board') && opts?.method === 'POST') {
    writes.push(JSON.parse(opts.body.get('plan')));
  }
  return sendBoard(url,opts);
};
"""
MUTATIONS = {
    "mapping": ("keyframe-plan.js", "col = cell % columns;", "col = 0;", "逐格预览与图板位置一致"),
    "consent": ("keyframe-board.js", "|| !image || protectedShot;", "|| !image;", "已有首帧未确认不得写入"),
    "selection": ("keyframe-plan.js", "new Set(shotIds)", "new Set()", "继承分镜勾选"),
}
COLORS = [(204, 56, 52), (49, 152, 111), (48, 115, 187), (237, 179, 56)]


def board_job(pid, eid, path):
    import jobfiles
    from repositories.jobs import jobs

    job_id = jobs.create({
        "project_id": pid, "episode_id": eid, "shot_id": None, "capability": "image",
        "kind": "image", "execution_mode": "local", "provider_code": "mock",
        "model_code": "mock-1", "adapter_version": "mock", "prompt_snapshot": "四格图板",
        "params": {}, "input_refs": [], "created_by": bc.mc._admin_id(),
    })["id"]
    artifact = jobfiles.job_dir(job_id) / "outputs" / "board.png"
    artifact.parent.mkdir(parents=True, exist_ok=True)
    artifact.write_bytes(path.read_bytes())
    worker = "keyframe-fixture"
    assert jobs.claim_next(worker, 60)["id"] == job_id
    jobs.set_running(job_id, worker)
    jobs.succeed(job_id, worker, "", [jobfiles.relative(artifact)], 0)
    return job_id


def check(c, token, out, rain):
    from config import FILES_DIR
    from repositories.content import shots

    assert FILES_DIR.resolve() == (bc.mc.TMP / "files").resolve()

    def post(url, **fields):
        return bc.api(url, token, "POST", fields)["id"]

    def wait(expr, label):
        assert bc.wait_for(c, expr, timeout=10), (label, c.eval("""[
          location.hash,window.__errs,q('.kb-dialog')?.innerText.slice(-420),
          q('#jm-error')?.innerText, q('.toast')?.innerText, window.writes,
          document.body.innerText.slice(-400)]"""))

    def click(sel):
        wait(f"visible(q('{sel}'))", sel)
        c.eval(f"q('{sel}').click()")

    def screen(width):
        bc.viewport(c, width, 832 if width < 500 else (1120 if rain else 960))
        if rain and width < 500:
            c.eval("q('#kb-grid').scrollIntoView({block:'start'})")
        wait("""[q('.kb-dialog .modal-box'),q('.kb-dialog .modal-body'), ...qa('#kb-grid article')]
          .every(box=>box.scrollWidth<=box.clientWidth+1 && box.getBoundingClientRect().right<=innerWidth+1)
          && q('#kb-apply').getBoundingClientRect().bottom<=innerHeight+1""", f"{width} 像素布局")
        bc.capture(c, out, f"keyframe-{'rain-' if rain else ''}{width}")

    pid = post("/api/projects", name="雨夜旧码头" if rain else "码头 · 关键帧验收")
    eid = post(f"/api/projects/{pid}/episodes", title="旧码头")
    path = f"/api/episodes/{eid}/shots"
    bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
    if rain:
        audit = json.loads((rain / "audit.json").read_text())
        order = [row["shot"] for row in audit["shots"] if row["replaced"]]
        assert order == [6, 7, 8, 10]
        props = [post(f"/api/projects/{pid}/assets", name=name, kind=kind, consistency_prompt=prompt)
                 for name, kind, prompt in [
                     ("黑色长条琴盒", "prop", "封闭黑色硬皮盒，银边与齿轮锁扣。"),
                     ("来客", "character", "灰色鸭舌帽，深蓝长雨衣。")]]
        summaries = {
            6: ("远景 · 来客走上码头", "右肩背琴盒，沿湿木栈道走近"),
            7: ("过肩 · 来客停步", "接上一步，视线朝画面左下方"),
            8: ("近景 · 来客开口前", "嘴唇闭合，肩头仍能看见琴盒"),
            10: ("特写 · 琴盒锁扣", "银色齿轮刻在锁扣上，左侧灯影虚化"),
        }
        for row in audit["shots"]:
            seq = row["shot"]
            post(path, summary=summaries[seq][0] if seq in summaries else f"原片第 {seq} 镜",
                 duration=row["frames"] / audit["fps"], asset_ids=props if seq in summaries else [])
        board = rain / "refs" / "plate.png"
        bc.viewport(c, 1440, 1120)
        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-keyframe-board")
        click("#kb-clear")
        for i, seq in enumerate(order):
            c.eval(f"qa('[data-kb-shot]')[{seq-1}].click()")
            c.eval(f"""fill('[data-kb-direction="'+qa('[data-kb-shot]')[{seq-1}].dataset.kbShot+'"]',
                      '{summaries[seq][1]}')""")
        c.eval("""fill('#kb-inset','6');fill('#kb-inset-y','4');
          fill('#kb-guide','雨夜旧码头，蓝绿冷雾与琥珀色灯光。来客右肩背黑色长条琴盒，朝画面左侧。各镜保持帽檐、雨衣和银色锁扣一致。')""")
        click("#kb-save")
        wait("q('#kb-status').textContent.includes('已保存')", "保存雨夜设计")
        click("#kb-close")
        bc.mc.go(c, bc.BASE + "/#production")
        click("#pb-keyframe-board")
        wait("visible(q('#kb-save'))", "工作台重开设计")
        bc.choose_file(c, "#kb-file", board)
        wait("visible(q('#kb-apply')) && qa('#kb-grid canvas').length===4", "真实图板预览")
        assert c.eval("qa('.kb-size').every(e => e.textContent==='824 × 462')")
        c.eval("qa('[data-kb-shot]:checked').at(-1).closest('label').scrollIntoView({block:'nearest'})")
        screen(1440)
        c.eval("document.documentElement.dataset.theme='night'")
        screen(390)
        click("#kb-apply")
        wait("!q('.kb-dialog') && writes.length===1", "图板持久化")
        rows = bc.api(path, token)
        report = {"plate_sha256": hashlib.sha256(board.read_bytes()).hexdigest(),
                  "size": [1672, 941], "columns": 2, "rows": 2, "inset": 6, "inset_y": 4, "frames": []}
        for row in rows:
            seq = row["seq"]
            if seq not in order:
                assert not row["first_frame_image"]
                continue
            ref = rain / "refs" / f"{seq:02d}.png"
            with Image.open(ref) as expected, Image.open(FILES_DIR / row["first_frame_image"]) as actual:
                assert actual.size == expected.size == (824, 462)
                assert actual.mode == expected.mode == "RGB"
                assert actual.tobytes() == expected.tobytes(), f"第 {seq} 镜切图与原帧像素不符"
                report["frames"].append({"seq": seq, "cell": order.index(seq), "reference": ref.name,
                                         "size": list(actual.size), "equal_pixels": True,
                                         "rgb_sha256": hashlib.sha256(actual.tobytes()).hexdigest()})
        assert len(report["frames"]) == 4 and not c.eval("window.__errs")
        if out:
            (out / "keyframe-rain.json").write_text(json.dumps(report, indent=2) + "\n")
        print("通过 · 《雨夜旧码头》分镜设计、工作台接回，6、7、8、10 四镜切图与原首帧逐像素一致")
        return
    aid = post(f"/api/projects/{pid}/assets", name="铜钥匙", kind="prop", consistency_prompt="钥匙柄有缺口")
    ids = [post(path, summary=s, duration=2, asset_ids=[aid]) for s in
           ["沿护栏走近", "抬手看钥匙", "回头寻找脚步声", "转身离开", "码头空镜"]]
    first = f"shots/{pid}/old.png"
    (FILES_DIR / first).parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (200, 110), (80, 78, 93)).save(FILES_DIR / first)
    shots.set_frame_image(ids[0], first_frame_image=first, last_frame_image=first)
    board = bc.mc.TMP / "雨夜四格.png"
    image = Image.new("RGB", (800, 450))
    for cell, color in enumerate(COLORS):
        x, y = cell % 2 * 400, cell // 2 * 225
        image.paste(color, (x, y, x + 400, y + 225))
    image.save(board)
    job_id = board_job(pid, eid, board)
    bc.viewport(c, 1440, 960)
    bc.mc.go(c, bc.BASE + "/#writing/2")
    wait("qa('input[data-pick-shot]').length===5", "分镜列表")
    click("#shot-pick-all")
    assert c.eval("q('#shot-batch-count').textContent.trim()==='已选 5 镜'"), "全选只能选中真实镜头"
    click("#shot-pick-all")
    c.eval("qa('input[data-pick-shot]').slice(0,3).forEach(el=>el.click())")
    click("#shot-keyframe-board")
    wait("!!q('#kb-guide')", "打开统一关键帧")
    assert c.eval("qa('[data-kb-shot]:checked').length===3"), "继承分镜勾选"
    click(f'[data-kb-shot="{ids[3]}"]')
    c.eval("fill('#kb-guide','蓝色逆光 · 右手握钥匙');fill('[data-kb-direction]','左脚向前')")
    c.eval("fill('[data-kb-cell]','1');fill('#kb-inset','3');fill('#kb-inset-y','3')")
    assert c.eval("""['2 列 × 2 行','蓝色逆光','左脚向前','钥匙柄有缺口','第 1 行第 1 列 · 第 2 镜']
        .every(s=>q('#kb-prompt').value.includes(s))"""), "统一提示词缺少镜头或道具要求"
    prompt = c.eval("q('#kb-prompt').value")
    click("#kb-generate")
    wait("visible(q('#jm-prompt')) && q('#jm-capability').value==='image' && q('#jm-prompt').value", "生图交接")
    assert c.eval("q('#jm-prompt').value") == prompt
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    saved = bc.api(f"/api/episodes/{eid}/keyframe-guide", token)
    assert saved["targets"][0]["expected_revision"] == 2, "恢复最新镜头版本"
    assert saved["targets"][0]["cell"] == 1
    print("通过 · 跨页保留本集四镜设计、镜头版本、资产设定与调换后的格号，生图只预填")
    bc.mc.go(c, bc.BASE + "/#production")
    click("#pb-keyframe-board")
    wait("visible(q('#kb-save'))", "重新载入设计")
    assert c.eval("q('#kb-prompt').value") == prompt
    bc.choose_file(c, "#kb-file", board)
    wait("qa('#kb-grid canvas').length===4 && visible(q('#kb-save'))", "切图预览")
    assert c.eval("tiles()") == [list(color) for color in COLORS], "逐格预览与图板位置一致"
    assert c.eval("q('#kb-apply').disabled && !writes.length"), "已有首帧未确认不得写入"
    assert c.eval("qa('.kb-size').every(e => e.textContent==='394 × 219')")
    screen(1440)
    c.eval("document.documentElement.dataset.theme='night'")
    screen(390)
    bc.viewport(c, 1440, 960)
    click("[data-kb-replace]")
    wait("visible(q('#kb-apply'))", "替换确认")
    c.eval(f"fill('#kb-job','{job_id}')")
    wait("q('#kb-source').textContent.includes('作业') && qa('#kb-grid canvas').length===4", "接回本集生图作业")
    assert c.eval("q('#kb-apply').disabled && !q('[data-kb-replace]').checked"), "换图重置确认"
    assert not c.eval("writes.length")
    print("通过 · 手机与桌面预览、像素级切格、替换保护、从本集作业取回图板")
    click("[data-kb-replace]")
    click("#kb-apply")
    wait("!q('.kb-dialog') && writes.length===1", "原子写入")
    rows = bc.api(path, token)
    for row, cell in zip(rows[:4], [1, 0, 2, 3], strict=True):
        with Image.open(FILES_DIR / row["first_frame_image"]) as tile:
            assert tile.size == (394, 219)
            assert tile.getpixel((10, 10)) == COLORS[cell]
        assert row["asset_ids"] == [aid]
    assert rows[0]["last_frame_image"] == first and (FILES_DIR / first).is_file()
    assert not rows[4]["first_frame_image"]
    bc.mc.go(c, bc.BASE + "/#writing/2")
    wait("qa('input[data-pick-shot]').length===5", "回到分镜页")
    c.eval("qa('input[data-pick-shot]').forEach((e,i)=>{if(e.checked!==(i===0))e.click()})")
    click("#shot-keyframe-board")
    wait("visible(q('#kb-save'))", "只打开原方案的一镜")
    assert c.eval("qa('[data-kb-id]').length===1 && q('[data-kb-cell]').value==='1'"), "只选部分镜头仍保留原格号"
    click("#kb-close")
    assert not c.eval("window.__errs"), c.eval("window.__errs")
    print("通过 · 一次提交落盘 4 张新首帧，旧帧、尾帧、资产及未选镜头不变")


def main(frontend=None, screenshots=None, rain=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        check(c, token, screenshots, rain)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--rain", type=Path, help="《雨夜旧码头》返工目录，需包含 audit.json 与 refs/")
    args = parser.parse_args()
    if args.mutation:
        module, original, change, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend("js/" + module, original, change) as copy:
            try:
                main(frontend=copy)
            except AssertionError as error:
                if str(error) != expected:
                    raise
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
    else:
        main(screenshots=args.screenshots, rain=args.rain)
