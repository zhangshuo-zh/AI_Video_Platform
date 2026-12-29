"""用真实文件选择器在单镜工作台验收原件导入，清单和签字仍走原有读写路径。"""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc
from nav_keyboard_browser_check import press

RECORDER = bc.FORM_RECORDER + """
// 仅跟踪本地文件，避免把其他组件的 Blob 计入预览。
window.liveFiles = new Set();
const create = URL.createObjectURL.bind(URL), revoke = URL.revokeObjectURL.bind(URL);
URL.createObjectURL = file => {
  const url = create(file);
  if (file instanceof File) liveFiles.add(url);
  return url;
};
URL.revokeObjectURL = url => { liveFiles.delete(url); revoke(url); };
"""
MUTATIONS = {
    "target": ("shot-media.js", "selectVersion(result.job_id);", "selectVersion(result.job_id + 1);", "定位新导入版本"),
    "leak": ("media-preview.js", "if (url) URL.revokeObjectURL(url);", "", "取消和重选回收所有文件"),
    "frame": ("media-preview.js", "media.currentTime = duration / 2;", "media.currentTime = 0.1;", "中间帧应为蓝色"),
    "blank": ("video-frames.js", "if (!data[i + 3]) continue;", "if (!data[i + 3]) return ready(canvas, data);",
              "首绘异常须原位恢复"),
    "black": ("video-frames.js", "if (painted) {", "if (false) {", "真实黑场不可跳过"),
    "cut": ("video-frames.js", "const pad = Math.min(80, span / 4);", "const pad = 0;", "切点前后应分别为红蓝帧"),
    "luma": ("video-frames.js", "const luma = meanLuma(data);", "const luma = 120;", "亮度须取自画面"),
    "release": ("video-frames.js", "releaseMedia(media);", "", "采样后须解除解码器和事件"),
}


def check_thumbnail(c):
    """复用文件选择器刚选的真实视频，单独核对缩略图接口和资源回收。"""
    data = c.eval("""(async () => {
      const {videoThumbnail, mediaKind} = await import('/js/media-preview.js');
      const result = await videoThumbnail(selectedFile);
      const image = new Image();
      image.src = result.thumbnail;
      await image.decode();
      const ctx = document.createElement('canvas').getContext('2d');
      ctx.drawImage(image, 0, 0);
      const pixel = Array.from(ctx.getImageData(10,10,1,1).data);
      const attempt = p => p.then(() => '错误地成功', e => e.name === 'AbortError' ? e.name : e.message);
      const aborted = new AbortController();
      const loading = attempt(videoThumbnail(selectedFile, aborted.signal));
      aborted.abort();
      const failures = await Promise.all([
        loading, attempt(videoThumbnail(selectedFile, aborted.signal)),
        attempt(videoThumbnail(new File([], '空.mp4'))),
        attempt(videoThumbnail(new File(['bad'], '损坏.mp4'))),
        attempt(videoThumbnail(new File(['image'], '关键帧.png'))),
        attempt(videoThumbnail({name:'太大.mp4', size:128 * 1024 ** 2 + 1})),
      ]);
      // 让读取超时先于浏览器的媒体事件触发，无需等待真实的 15 秒。
      const original = window.setTimeout;
      let expire, late;
      try {
        window.setTimeout = fn => { expire = fn; };
        late = attempt(videoThumbnail(selectedFile));
      } finally { window.setTimeout = original; }
      expire();
      return {pixel, source:[result.width, result.height, result.duration],
        jpeg:result.thumbnail.startsWith('data:image/jpeg;base64,'),
        size:[image.width,image.height], failures, timeout:await late, live:liveFiles.size,
        kinds:['a.MP4','b.PNG','c.jpg','d.webp','e.mp3'].map(name=>mediaKind({name}))};
    })()""")
    assert data["kinds"] == ["video", "image", "image", "image", None], data
    assert data["source"] == [640, 360, 2] and data["size"] == [240, 135] and data["jpeg"], data
    assert data["pixel"][2] > 220 and data["pixel"][0] < 30, ("中间帧应为蓝色", data)
    assert data["failures"][:2] == ["AbortError", "AbortError"], data
    assert all(want in msg for want, msg in zip(
        ("空", "无法预览", "MP4", "128 MiB"), data["failures"][2:], strict=True)), data
    assert "超时" in data["timeout"] and data["live"] == 0, data
    print("通过 · 缩略图中间帧、尺寸、取消、超时、损坏和超限文件均可回收", flush=True)


def check_frames(c, image_id):
    """在已上传视频上划两个连续片段，核对取帧位置、画面和实际展示的播放器。"""
    c.eval(f"window.frameImageId = {image_id}")
    data = c.eval("""(async () => {
      const {sampleImageFrame, sampleVideoFrame} = await import('/js/video-frames.js');
      const {api} = await import('/js/api.js');
      const player = q('#sw-review-target video');
      player.pause();
      const url = player.src, current = player.currentTime;
      const probe = async p => {
        const {thumbnail,timeMs,durationMs,luma} = await p;
        const img = new Image();
        img.src = thumbnail;
        await img.decode();
        const ctx = document.createElement('canvas').getContext('2d');
        ctx.drawImage(img,0,0);
        return {pixel:Array.from(ctx.getImageData(4,4,1,1).data),luma,timeMs,durationMs,
          jpeg:thumbnail.startsWith('data:image/jpeg;base64,'),size:[img.width,img.height]};
      };
      const attempt = p => p.then(() => '错误地成功', e => e.name === 'AbortError' ? e.name : e.message);
      const nodes = [], create = document.createElement;
      document.createElement = function(tag, ...args) {
        const el = create.call(this,tag,...args);
        if (tag==='video' || tag==='img') nodes.push(el);
        return el;
      };
      try {
        const still = await probe(sampleImageFrame(api.jobArtifactUrl(frameImageId,0)));
        // 左右黑白各占一半，应测整幅亮度。横竖大图分别验证等比缩小的两个边界。
        const split = async (width,height) => {
          const canvas = document.createElement('canvas');
          canvas.width = width; canvas.height = height;
          const ctx = canvas.getContext('2d');
          ctx.fillRect(0,0,width,height);
          ctx.fillStyle = 'white';
          ctx.fillRect(width/2,0,width/2,height);
          const url = URL.createObjectURL(await new Promise(resolve => canvas.toBlob(resolve)));
          try { return await probe(sampleImageFrame(url)); }
          finally { URL.revokeObjectURL(url); }
        };
        const wide = await split(1280,720), tall = await split(480,960);
        const left = await probe(sampleVideoFrame(url,{startMs:100,endMs:500,position:1}));
        const right = await probe(sampleVideoFrame(url,{startMs:500,position:0}));
        const short = await probe(sampleVideoFrame(url,{startMs:400,endMs:500,position:1}));
        const quarter = await probe(sampleVideoFrame(url,{startMs:200,endMs:1000,position:.25}));
        const ctrl = new AbortController(), opts = {signal:ctrl.signal};
        const aborting = attempt(sampleVideoFrame(url,opts));
        ctrl.abort();
        const failures = await Promise.all([
          aborting, attempt(sampleVideoFrame(url,opts)), attempt(sampleImageFrame(url,opts)),
          attempt(sampleVideoFrame(url,{startMs:2000})), attempt(sampleVideoFrame(url,{endMs:2050})),
          attempt(sampleVideoFrame(url,{startMs:1000,endMs:500})), attempt(sampleVideoFrame(url,{position:NaN})),
          attempt(sampleVideoFrame('https://invalid.example/media.mp4')), attempt(sampleImageFrame(url))
        ]);
        const original = window.setTimeout;
        let expire, late;
        try {
          window.setTimeout = fn => { expire = fn; };
          late = attempt(sampleVideoFrame(url));
        } finally { window.setTimeout = original; }
        expire();
        return {still,wide,tall,left,right,short,quarter,failures,timeout:await late,
          released:nodes.length>=12 && nodes.every(el=>!el.hasAttribute('src') && !el.onerror &&
            !el.onloadedmetadata && !el.onseeked && !el.onload && (el.tagName==='IMG'||el.paused)),
          stable:player.isConnected && player.src===url && player.currentTime===current};
      } finally { document.createElement = create; }
    })()""")
    left, right = data["left"], data["right"]
    assert left["pixel"][0] > 220 and right["pixel"][2] > 220, ("切点前后应分别为红蓝帧", data)
    assert 50 <= left["luma"] <= 58 and 15 <= right["luma"] <= 22, ("亮度须取自画面", data)
    assert data["wide"]["size"] == [720, 405] and data["tall"]["size"] == [210, 420], data
    assert all(126 <= data[k]["luma"] <= 129 for k in ("wide", "tall")), data
    assert data["still"]["durationMs"] == 0 and data["still"]["pixel"][0] > 220, data
    for name, ms in [("left", 420), ("right", 580), ("short", 475), ("quarter", 400)]:
        sample = data[name]
        assert sample["timeMs"] == ms and sample["durationMs"] == 2000, data
        assert sample["jpeg"] and sample["size"] == [640, 360], data
    assert data["short"]["pixel"][0] > 220 and data["quarter"]["pixel"][0] > 220, data
    assert data["failures"][:3] == ["AbortError"] * 3 and "超时" in data["timeout"], data
    assert all(want in msg for want, msg in zip(
        ("超出", "超出", "无效", "无效", "本站", "无法读取"), data["failures"][3:], strict=True)), data
    assert data["stable"] and data["released"], ("采样后须解除解码器和事件", data)
    print("通过 · 成片切点两侧、短片段、相对位置、明暗、静帧、错误、越界和取消清理", flush=True)


def check_frame_recovery(c):
    """只干扰离屏视频的画布写入。播放器、定位、解码、JPEG 及亮度计算都走实际路径。"""
    data = c.eval("""(async () => {
      const {sampleVideoFrame} = await import('/js/video-frames.js');
      const {videoThumbnail} = await import('/js/media-preview.js');
      const player = q('#sw-review-target video'), url = player.src, position = player.currentTime;
      const proto = CanvasRenderingContext2D.prototype, draw = proto.drawImage, timer = window.setTimeout;
      async function probe(mode, atMs=420) {
        const ctrl = new AbortController(), times = [];
        const cancel = window.clearTimeout;
        let source, expire, pending;
        proto.drawImage = function(media, ...args) {
          if (!(media instanceof HTMLVideoElement) || media.isConnected) return draw.call(this,media,...args);
          source = media;
          times.push(Math.round(media.currentTime*1000));
          if (mode==='lost' || (mode==='late' && times.length<=5)) return;
          if (mode==='opaque' && times.length<=3) return this.fillRect(0,0,this.canvas.width,this.canvas.height);
          if (times.length===1) {
            if (mode==='abort' || mode==='thumbAbort') queueMicrotask(()=>ctrl.abort());
            if (mode==='timeout') queueMicrotask(()=>expire());
            if (mode==='invalid') throw new DOMException('未就绪','InvalidStateError');
            if (mode!=='real') return;
          }
          return draw.call(this,media,...args);
        };
        if (['abort','timeout','thumbAbort'].includes(mode)) {
          window.setTimeout = (fn,ms,...args) => {
            if (ms===15000) expire=fn;
            const id = timer(fn,ms,...args);
            if (source) pending=id;
            return id;
          };
          window.clearTimeout = id => {
            if (pending===id) pending=undefined;
            cancel(id);
          };
        }
        try {
          const result = mode.startsWith('thumb') ? await videoThumbnail(selectedFile,ctrl.signal)
            : await sampleVideoFrame(url,{atMs,signal:ctrl.signal});
          const img = new Image();
          img.src = result.thumbnail;
          await img.decode();
          const ctx = document.createElement('canvas').getContext('2d');
          ctx.drawImage(img,0,0);
          return {times,pixel:Array.from(ctx.getImageData(4,4,1,1).data),luma:result.luma,time:result.timeMs};
        } catch(e) {
          return {times,error:e.name==='AbortError'?e.name:e.message};
        } finally {
          window.setTimeout = timer;
          window.clearTimeout = cancel;
          proto.drawImage = draw;
          if (pending!==undefined) throw Error('重试计时器未回收 '+mode);
          if (!source || source.hasAttribute('src') || source.onseeked || !source.paused)
            throw Error('离屏视频未回收 '+mode);
        }
      }
      const empty=await probe('empty'), opaque=await probe('opaque'), thumb=await probe('thumb');
      const black=await probe('real',1750), zero=await probe('real',0), lost=await probe('lost');
      const abort=await probe('abort'), timeout=await probe('timeout');
      const invalid=await probe('invalid'), late=await probe('late',1750), thumbAbort=await probe('thumbAbort');
      return {empty,opaque,thumb,black,zero,lost,abort,timeout,invalid,late,thumbAbort,
        stable:player.isConnected && player.paused && player.src===url && player.currentTime===position && !liveFiles.size};
    })()""")
    for key in ("empty", "opaque", "invalid"):
        sample = data[key]
        assert (sample.get("time") == 420 and sample["pixel"][0] > 220 and 50 <= sample["luma"] <= 58
                and len(sample["times"]) >= 2 and set(sample["times"]) == {420}), ("首绘异常须原位恢复", key, data)
    thumb = data["thumb"]
    assert (thumb.get("pixel", [0, 0, 0])[2] > 220 and len(thumb["times"]) >= 2
            and set(thumb["times"]) == {1000}), ("缩略图须原位恢复", data)
    for key in ("black", "late"):
        black = data[key]
        assert (black.get("time") == 1750 and max(black["pixel"][:3]) < 8 and black["luma"] < 4
                and set(black["times"]) == {1750}), ("真实黑场不可跳过", key, data)
    assert data["zero"]["time"] == 0 and data["zero"]["pixel"][0] > 220, data
    assert ("无法提取" in data["lost"].get("error", "") and 1 < len(data["lost"]["times"]) <= 8
            and set(data["lost"]["times"]) == {420}), ("持续未绘制应在原位有限失败", data)
    assert data["abort"].get("error") == "AbortError" and "超时" in data["timeout"].get("error", ""), data
    assert data["thumbAbort"].get("error") == "AbortError" and data["thumbAbort"]["times"] == [1000], data
    assert data["abort"]["times"] == data["timeout"]["times"] == [420] and data["stable"], data
    print("通过 · 首绘无像素或短暂黑帧时原位恢复，保留真实黑场，持续未绘制、取消和超时均释放", flush=True)


def check(frontend=None, screenshots=None):
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token), TemporaryDirectory() as tmp:
        from repositories.jobs import jobs
        pid = bc.api("/api/projects", token, "POST", {"name": "镜头原件验收"})["id"]
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "海边"})["id"]
        sid = bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                     {"summary": "海面亮起微光", "duration": 2, "prompt": "黄昏日落"})["id"]
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})
        folder = Path(tmp)
        image = folder / "定帧.png"
        video = folder / "海面.mp4"
        wrong = folder / "错误.png"
        wrong.write_bytes(b"not a picture")
        # 首帧红色，中段蓝色，避免只读第一帧的错误实现也能通过。
        for target, opts in [(image, ["-frames:v", "1"]),
                             (video, ["-vf", "drawbox=c=blue:t=fill:enable='gte(t,0.5)',"
                                      "drawbox=c=black:t=fill:enable='gte(t,1.5)'",
                                      "-c:v", "libx264", "-pix_fmt", "yuv420p"])]:
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360:d=2:r=24",
                            *opts, str(target)], check=True)

        def wait(expr, reason):
            assert bc.wait_for(c, expr, timeout=8), (reason, c.eval("q('#sw-media-error')?.textContent"),
                                                     c.eval("window.__errs"))

        def click(selector):
            wait(f"visible(q('{selector}'))", selector)
            c.eval(f"q('{selector}').click()")

        def choose(path):
            bc.choose_file(c, "#sw-media-file", path)

        c.cmd("Page.navigate", url=f"{bc.BASE}/#shot/0/a{sid}")
        click("#sw-import-media")
        choose(wrong)
        wait("!!q('#sw-media-error').textContent && q('#sw-media-submit').disabled", "拒绝损坏文件")
        c.eval("""q('#sw-media-file').addEventListener('change', e=>{window.selectedFile=e.target.files[0]},
                  {capture:true,once:true})""")
        choose(video)
        wait("visible(q('#sw-media-submit'))", "视频可预览")
        assert c.eval("liveFiles.size > 0")
        c.eval("window.previousPreview = q('#sw-media-preview video'); true")
        press(c, "Escape")
        wait("q('#sw-media-modal').hidden && !q('#sw-media-preview video')", "取消时释放预览")
        assert c.eval("!liveFiles.size && previousPreview.paused && !previousPreview.getAttribute('src')"), "取消和重选回收所有文件"
        check_thumbnail(c)
        assert not jobs.ids_for_project(pid)
        print("通过 · 损坏文件、重选和取消均不创建作业", flush=True)
        previous = None
        for width, height, path, media, section in [
            (1440, 900, image, "img", "keyframes"), (390, 844, video, "video", "videos")
        ]:
            c.cmd("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1,
                  mobile=width == 390)
            if width == 390:
                click("[data-theme-toggle]")
            click("#sw-import-media")
            choose(path)
            wait("visible(q('#sw-media-submit')) && q('#sw-media-info').textContent.includes('640 × 360')", "画面预览")
            assert c.eval("q('.sw-media-chooser span').textContent.includes('更换')")
            assert c.eval("q('#sw-media-audio').hidden") == (media == "img")
            assert c.eval("""[document.documentElement,q('#view-root'),q('.sd-head'),q('#sw-media-modal .modal-box')]
              .every(e=>e.scrollWidth<=e.clientWidth+1) && q('#sw-media-submit').getBoundingClientRect().right<=innerWidth""")
            bc.capture(c, screenshots, f"media-{width}")
            c.eval("q('#sw-media-submit').click();q('#sw-media-submit').click()")
            wait("q('#sw-media-modal').hidden", "导入完成")
            assert c.eval("!liveFiles.size"), "导入后应回收预览"
            ids = jobs.ids_for_project(pid)
            assert len(ids) == (1 if not previous else 2), "重复点击只能新增一条"
            job_id = max(ids)
            wait(f"""q('#sw-review-target')?.dataset.reviewJob==='{job_id}' &&
                visible(q('#sw-review-target {media}'))""", "定位新导入版本")
            assert c.eval(f"q('#sw-review-version').selectedOptions[0].textContent.includes('{path.name}')")
            row = jobs.get(job_id)
            assert row["shot_id"] == sid and row["provider_code"] == "local-import"
            if media == "video":
                check_frames(c, previous)
                check_frame_recovery(c)
            assert c.eval("q('[data-jsign=approved]').disabled")
            assert not bc.api(f"/api/jobs/{job_id}/review", token)["signatures"]
            for code in c.eval("Array.from(document.querySelectorAll('#sw-checks [data-state=pass]'),e=>e.dataset.check)"):
                selector = f'[data-check="{code}"][data-state=pass]'
                click(selector)
                wait(f"q('{selector}').classList.contains('primary')", code)
            click("[data-jsign=approved]")
            wait("q('.sd-version .chip')?.textContent==='通过' && !q('#sw-review-target')?.inert", "签字完成")
            state = bc.api(f"/api/shots/{sid}/workbench", token)
            assert state[section]["formal_job_id"] == job_id
            if previous:
                assert state["keyframes"]["formal_job_id"] == previous
            previous = job_id
            print(f"通过 · {width}px 导入 {media} 精确送审，清单完成后签字且保留旧版", flush=True)
        assert not c.eval("window.__errs"), c.eval("window.__errs")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mutation", choices=list(MUTATIONS))
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    if not args.mutation:
        check(screenshots=args.screenshots)
    else:
        module, original, change, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend(f"js/{module}", original, change) as copy:
            try:
                check(frontend=copy)
            except AssertionError as error:
                assert expected in str(error), error
                print("已拦截 ·", expected)
            else:
                raise AssertionError(f"未拦截变异 {args.mutation}")
