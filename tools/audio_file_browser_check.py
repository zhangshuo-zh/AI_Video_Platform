"""在独立空库中核对登记及文件导入，不提交生成。仅变更临时前端副本。"""
import argparse
import base64
import json
import os
import subprocess
import sys
import tempfile
import wave
from contextlib import closing, nullcontext
from pathlib import Path

import audio_target_browser_check as audio
import production_browser_check as bc

SETUP = bc.FORM_RECORDER + """
window.notices = [];
window.addEventListener('app:toast', e => notices.push(e.detail.text));
window.chosen = 0;
window.writes = [];
window.stopUpload = false;
const realFetch = window.fetch.bind(window);
window.fetch = async (url,opt={}) => {
  const path = new URL(url.url||url, location.href).pathname;
  if (opt.method==='POST') {
    writes.push(path);
    if (stopUpload && path.endsWith('/upload')) return new Response('{"detail":"模拟网络中断"}',{status:503});
  }
  const res = await realFetch(url,opt);
  if (path.endsWith('/audio-clips') && opt.method==='POST' && window.corrupt) {
    const clip=await res.json();
    clip.episode_id++;
    return new Response(JSON.stringify(clip),{status:201,headers:{'Content-Type':'application/json'}});
  }
  if (path.endsWith('/audio-clips') && opt.method==='POST' && window.hold)
    await new Promise(resolve=>window.release=resolve);
  return res;
};
window.startPick = () => {
    q('#audio-add-file-input').click = () => { chosen++ };
    q('#audio-add-file').click();
};
window.change = (id,v,ev='change') => {
    const e=q('#audio-'+id); e.value=v; e.dispatchEvent(new Event(ev,{bubbles:true}));
};
"""


def run(c, token, directory, pictures):
    data = audio.seed(token)
    pid, eid, shot = data["project"], data["episodes"][-1], data["shots"][-1]
    sample = directory / "clip.wav"
    with wave.open(str(sample), "wb") as wave_file:
        wave_file.setparams((1, 2, 16000, 0, "NONE", ""))
        wave_file.writeframes(bytes(8000))
    bad = directory / "pretend.wav"
    bad.write_bytes(b"not audio")
    js = c.eval
    picker = "#audio-add-file-input"

    def clips():
        return bc.api(f"/api/projects/{pid}/audio-clips", token)

    def test(label, expr, timeout=5):
        if not bc.wait_for(c, f"Boolean({expr})", timeout):
            raise AssertionError(label, js("""[location.hash,window.__errs,writes,notices,
                q('#audio-ep')?.value,q('#audio-shot')?.value,q('.audio-new')?.innerText]"""))
        print("通过", label, flush=True)

    def visit(tab):
        bc.mc.go(c, f"{bc.BASE}/#audio/{tab}")
        test("当前集", f"+q('#audio-ep')?.value==={eid}")

    def choose():
        bc.choose_file(c, picker, sample)

    visit(0)
    test("对白保留原入口", "visible(q('#audio-add')) && !q('#audio-add-file')")
    visit(1)
    test("音乐入口", "visible(q('#audio-add-file')) && q('#audio-kind').value==='music'")
    for layout in ("列表", "工作区"):
        test(layout, f"!!q('.au-desk')==={json.dumps(layout == '工作区')}")
        for width in (320, 390, 820, 1024, 1280, 1440, 2560):
            bc.viewport(c, width, 950)
            test(f"{layout} {width}", """(()=>{
              const form=q('.audio-new>.row'),a=q('#audio-add-file'),b=q('#audio-add');
              const x=a.getBoundingClientRect(),y=b.getBoundingClientRect();
              return visible(a) && visible(b) && x.left>=0 && x.right<=innerWidth && x.height>=33 &&
                  y.left>=0 && y.right<=innerWidth && form.scrollWidth<=form.clientWidth+1 &&
                  (x.left>=y.right || x.top>=y.bottom) && document.documentElement.scrollWidth<=innerWidth+1;
            })()""")
            if pictures:
                js("q('#audio-add-file').scrollIntoView({block:'center'})")
                bc.capture(c, pictures, layout + str(width), delay=240)
        js("q('[data-au-layout]').click()")
    test("返回列表", "!q('.au-desk') && visible(q('#audio-add-file'))")
    js("startPick()")
    test("空说明不弹窗", "!chosen && !writes.length && q('#audio-text').getAttribute('aria-invalid')==='true'")
    js("change('text','海面风声','input');startPick();startPick();q('#audio-add').click()")
    test("选择文件时锁定登记", "chosen===1 && !writes.length && q('#audio-add').disabled")
    js("q('#audio-add-file-input').dispatchEvent(new Event('cancel'))")
    test("取消选择保留草稿", "visible(q('#audio-add')) && !writes.length && q('#audio-text').value==='海面风声'")
    js("startPick()")
    bc.choose_file(c, picker, bad)
    test("伪装文件不登记", "visible(q('#audio-add-file')) && !writes.length && notices.some(n=>n.includes('扩展名'))")
    js(f"startPick();change('shot',{shot});change('shot','')")
    choose()
    test("切镜再切回也需重选", "!writes.length && visible(q('#audio-add-file')) && notices.at(-1).includes('已变化')")
    js("""(async()=>{
        const {store}=await import('/js/store.js');
        window.can=store.can.bind(store); window.account=store;
        startPick();store.can=k=> k!=='audio:write' && can(k)
    })()""")
    choose()
    test("收回写权限不登记", "!writes.length && q('#audio-add').disabled && notices.filter(n=>n.includes('已变化')).length===2")
    js("account.can=can;change('kind','music');window.hold=true;startPick()")
    choose()
    test("等待写入回执", "typeof window.release==='function' && writes.length===1")
    js("startPick();q('#audio-add').click();change('text','下一条素材','input');window.hold=false;release()")
    test("旧回执不上传也不清新稿", """q('.bar.bad')?.textContent.includes('补传') && writes.length===1 &&
        visible(q('[data-audio-edit]')) && q('#audio-text').value==='下一条素材'""")
    row, = clips()
    assert row["status"] == "draft" and row["text"] == "海面风声" and row["episode_id"] == eid
    bc.choose_file(c, f'[data-audio-upload="{row["id"]}"]', sample)
    test("保留分步补传", "!!q('[data-au-row] audio') && writes.length===2 && !q('.bar.bad')")
    js("window.stopUpload=true;startPick()")
    choose()
    test("上传中断提示原条目补传", """q('.bar.bad')?.textContent.includes('补传') && writes.length===4 &&
        qa('[data-audio-upload]').length===1 && !q('#audio-text').value""")
    assert len(clips()) == 2
    js("stopUpload=false;window.corrupt=true;change('text','另一首','input');startPick()")
    choose()
    test("错集回执不绑定文件", """visible(q('#audio-add-file')) && writes.length===5 &&
        notices.at(-1).includes('回执与原输入不符') && q('#audio-text').value==='另一首'""")
    js("window.corrupt=false;change('text','本集配乐','input');startPick()")
    choose()
    test("整集音乐一次导入", "qa('[data-au-row] audio').length===2 && writes.length===7 && !q('#audio-text').value")
    music, = [row for row in clips() if row["text"] == "本集配乐"]
    assert music["shot_id"] is None and music["kind"] == "music" and music["status"] == "ready"
    assert not js("window.__errs") and not js("writes.some(x=>/submit|jobs|tts/.test(x))")
    visit(3)
    js(f"change('shot',{shot});change('text','落水','input');startPick()")
    choose()
    test("音效指定原镜", "!!q('[data-au-row] audio') && writes.length===2 && !q('#audio-text').value")
    sfx, = [row for row in clips() if row["kind"] == "sfx"]
    assert sfx["episode_id"] == eid and sfx["shot_id"] == shot and sfx["status"] == "ready"
    assert sfx["text"] == "落水" and not sfx["job_id"]
    js(f"""change('text','另一个镜头','input');startPick();
      window.oldFile=q('#audio-add-file-input');change('ep',{data["episodes"][0]})""")
    test("切集换表单", f"!oldFile.isConnected && +q('#audio-ep').value==={data['episodes'][0]}")
    js("window.wav=" + json.dumps(base64.b64encode(sample.read_bytes()).decode()))
    js("""(async()=>{const dt=new DataTransfer();dt.items.add(new File([Uint8Array.from(atob(wav), c=>c.charCodeAt(0))],'old.wav'));
      oldFile.files=dt.files;await oldFile.onchange()})()""")
    test("切集后旧选框作废", "writes.length===2 && !window.__errs.length")
    assert len(clips()) == 5


MUTATIONS = [
    ("request.changed || ", "", "切镜再切回也需重选"),
    ("!matches(created) || ", "", "错集回执不绑定文件"),
    ("!same(fields(),original)", "false", "旧回执不上传也不清新稿"),
    ("!!picking || registering.has(key())", "registering.has(key())", "选择文件时锁定登记"),
    ("onImport(d.clip, d.uploaded)", "onImport(d.clip, d.uploaded || same(fields(),d.original))", "上传中断提示原条目补传"),
]


def exercise(mutation=None, pictures=None):
    os.environ.update(FASTVIDEO_PILOT_DESKTOP_PREPARATION="0", FASTVIDEO_PILOT_DESKTOP_WORKSPACE="0")
    context = bc.mutated_frontend("js/views/audio-target.js", *mutation[:2]) if mutation else nullcontext()
    with tempfile.TemporaryDirectory() as tmp, context as frontend, bc.isolated_browser(
        SETUP, frontend=frontend
    ) as (c, token), closing(c.s):
        try:
            run(c, token, Path(tmp), pictures)
        except AssertionError as err:
            if not mutation or err.args[0] != mutation[2]:
                raise
            print("精确拦截", mutation[2], flush=True)
        else:
            assert not mutation, mutation


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutations", action="store_true")
    parser.add_argument("--case", type=int, choices=range(len(MUTATIONS)), help=argparse.SUPPRESS)
    parser.add_argument("--pictures", type=Path)
    args = parser.parse_args()
    if args.mutations:
        for i in range(len(MUTATIONS)):
            subprocess.run([sys.executable, "-B", __file__, "--case", str(i)], check=True)
    exercise(mutation=MUTATIONS[args.case] if args.case is not None else None, pictures=args.pictures)
