"""Optional real MP4 path for training_browser_check.py --motion-video (isolated DB)."""

import subprocess
import time


def check_video(cdp, scratch, check):
    video = scratch / "motion.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x256:rate=16",
            "-frames:v",
            "12",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(video),
        ],
        check=True,
        timeout=20,
    )
    js = cdp.eval

    def wait(test):
        for _ in range(300):
            if js(test):
                return
            time.sleep(0.1)
        raise AssertionError((test, js("motion('note').textContent")))

    js("""window.motion=k=>rp('[data-mv-'+k+']');
        rp('.wb-motion').open=true;
        window.markPart=(x,y)=>{
          const svg=rp('.wb-motion svg'),r=svg.getBoundingClientRect();
          svg.dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:r.left+x*r.width/320,clientY:r.top+y*r.height/256}));
        };""")
    cdp.cmd("DOM.enable")
    root = cdp.cmd("DOM.getDocument")["root"]["nodeId"]
    node = cdp.cmd("DOM.querySelector", nodeId=root, selector="[data-mv-file]")
    cdp.cmd("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(video)])
    wait("motion('raw').readyState>1&&!motion('ref').hidden")
    js("markPart(79,80);markPart(80,161);rp('[data-op=fill-track]').click()")
    wait("!motion('result').hidden&&motion('review').readyState>1")
    check(
        "真实短片逐帧输出并保留候选审核",
        js("""motion('frame').max==='11' && !!motion('export').href
        && rp('[data-op=fill-approve]').disabled && motion('stats').textContent.includes(' / 12')"""),
    )
    js("""motion('view').value='raw';motion('view').dispatchEvent(new Event('change'));
        motion('frame').value='6';motion('frame').dispatchEvent(new Event('input'))""")
    wait("!motion('raw').seeking && Math.abs(motion('raw').currentTime*16-6)<.25")
    js("markPart(83,83);markPart(83,166)")
    check(
        "补帧标记使视频与下载同时失效",
        js("""motion('keys').children.length===2 && motion('result').hidden
        && !motion('review').hasAttribute('src') && !motion('export').hasAttribute('href')"""),
    )
    js("rp('[data-op=fill-track]').click()")
    wait("!motion('result').hidden")
    check(
        "修正后回执包含新旧两个锚点",
        js("""fetch(motion('log').href).then(r=>r.json()).then(r=>
        r.tracks.hilt.marks.join(',')==='0,6' && r.frames.every(f=>!f.outside))"""),
    )
    js("motion('reset').click();rp('.wb-motion').open=false")
    check(
        "手动清空后禁止空提交",
        js("rp('[data-op=fill-track]').disabled&&!motion('log').hasAttribute('href')"),
    )
