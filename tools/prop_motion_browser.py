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


def check_auto(cdp, scratch, check):
    """Register two more components and submit the same short MP4 without a marker."""
    js = cdp.eval
    for component, version in (("guard", 2), ("sheath", 3)):
        js(f"""fitChange('[data-component]','{component}');
            fitChange('[data-board=guide] [data-points]','30,40 123,40 123,144 30,144');
            fitChange('[data-contour]','31,41 122,41 121,143 31,143');
            rp('[data-op=fill-repair-template]').click()""")
        for _ in range(120):
            if js(
                f"motion('template')?.selectedOptions[0]?.textContent.includes('v{version}')"
            ):
                break
            time.sleep(0.05)
        else:
            raise AssertionError(js("rp('[data-fill-status]').textContent"))
    check(
        "主视角已登记后可补充鞘口端面",
        js("""rp('[data-part-view]').length===3 &&
            !rp('[data-aspect-picker]').hidden && rp('[data-part-view]').value==='main'"""),
    )
    js("""fitChange('[data-part-view]','end');
        fitChange('[data-board=guide] [data-points]','40,40 98,40 98,97 40,97');
        rp('[data-op=fill-repair-template]').click()""")
    for _ in range(120):
        if js("motion('template')?.selectedOptions[0]?.textContent.includes('v4')"):
            break
        time.sleep(0.05)
    else:
        raise AssertionError(js("rp('[data-fill-status]').textContent"))
    check(
        "端面独立回填且正确展示已登记视角",
        js("""rp('[data-part-view]').value==='end' &&
        rp('[data-board=guide] [data-points]').value.startsWith('40,40') &&
        motion('registered').textContent.includes('剑鞘端面')"""),
    )
    js("fitChange('[data-part-view]','main')")
    check(
        "切回主视角保留原四角",
        js("rp('[data-board=guide] [data-points]').value.startsWith('30,40')"),
    )
    js("rp('.wb-motion').open=true")
    root = cdp.cmd("DOM.getDocument")["root"]["nodeId"]
    node = cdp.cmd("DOM.querySelector", nodeId=root, selector="[data-mv-file]")
    cdp.cmd(
        "DOM.setFileInputFiles",
        nodeId=node["nodeId"],
        files=[str(scratch / "motion.mp4")],
    )
    for _ in range(100):
        if js("motion('raw').readyState>1"):
            break
        time.sleep(0.08)
    check(
        "无标记也能发起自动跟踪，默认拔剑",
        js("""motion('mode').value==='draw'
        && !rp('[data-op=fill-track]').disabled && rp('[data-mv-manual]').hidden"""),
    )
    for action in ("draw", "swing"):
        js(f"fitChange('[data-mv-mode]','{action}')")
        if action == "draw":
            js("motion('sample').click()")
        js("rp('[data-op=fill-track]').click()")
        for _ in range(360):
            if js("!motion('result').hidden && motion('review').readyState>1"):
                break
            time.sleep(0.08)
        else:
            raise AssertionError(js("motion('note').textContent"))
        check(
            "自动跟踪轨迹无手工标记 " + action,
            js(f"""fetch(motion('log').href).then(r=>r.json()).then(r=>
           r.engine==='flow-9'&&r.auto.mode==='{action}' && r.auto.mounts.length===12 &&
           Object.values(r.tracks).every(t=>!t.marks.length) && r.frames.every(f=>!f.outside) &&
           motion('stats').textContent.includes('腰带挂点') &&
           ('{action}'!=='swing' || motion('stats').textContent.includes('剑格纹样')))"""),
        )
        check(
            "按动作绑定已登记视角和试配选项 " + action,
            js(f"""fetch(motion('log').href).then(r=>r.json()).then(r=>
              r.request.sample_views===('{action}'==='draw') &&
              (r.auto.views.sheath||[]).join(',')===('{action}'==='draw'?'end':'') &&
              !r.auto.views.guard.length)"""),
        )
        check(
            "回执显示逐帧解码摘要 " + action,
            js("""fetch(motion('log').href).then(r=>r.json()).then(r=>
           r.video.raster.frames.length===12 && r.video.raster.profile[3]==='planar8-q14-v1' &&
           motion('stats').textContent.includes(r.video.raster.sha256.slice(0,12)))"""),
        )
    js("motion('sample').click()")
    check(
        "切换试配清除旧结果",
        js("motion('result').hidden && !motion('log').hasAttribute('href')"),
    )
    js("fitChange('[data-mv-mode]','')")
    check(
        "切回手动模式清空旧回执并等待标记",
        js("""rp('[data-op=fill-track]').disabled &&
        !rp('[data-mv-manual]').hidden && !motion('export').hasAttribute('href') && motion('result').hidden"""),
    )
    js("rp('.wb-motion').open=false;fitChange('[data-component]','hilt')")


def check_atlas(cdp, scratch, check, aid):
    """Import in a fresh lab. Exercise publication and the independent preview route."""
    import base64
    import json
    from io import BytesIO

    from PIL import Image

    def layer(i):
        f = BytesIO()
        Image.new("RGB", (80, 80), (70, 83 + i, 61)).save(f, format="PNG")
        q = [[1, 1], [78, 1], [78, 78], [1, 78]]
        return {
            "png": base64.b64encode(f.getvalue()).decode(),
            "corners": q,
            "outline": q,
            "origin": "illustrated" if i > 2 else "original",
        }

    sample = scratch / "six.fvprop"
    sample.write_text(
        json.dumps(
            {
                "name": "玉剑",
                "format": "prop-atlas-1",
                "views": {
                    name: layer(i)
                    for i, name in enumerate(
                        ["guard", "sheath", "grip", "side", "end", "reverse"]
                    )
                },
            }
        )
    )
    js = cdp.eval

    def wait(expr, *, timeout=40):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if js(expr):
                return
            time.sleep(0.08)
        raise AssertionError(
            (
                expr,
                js("at('note')?.textContent"),
                js("at('content')?.innerText.slice(-350)"),
            )
        )

    def attach(selector, file):
        root = cdp.cmd("DOM.getDocument")["root"]["nodeId"]
        node = cdp.cmd("DOM.querySelector", nodeId=root, selector=selector)
        cdp.cmd("DOM.setFileInputFiles", nodeId=node["nodeId"], files=[str(file)])

    js(
        """window.at=k=>document.querySelector('[data-atlas-'+k+']');at('open').click()"""
    )
    wait("at('note').textContent.includes('还没有')")
    js("at('import').closest('details').open=true;at('owner').selectedIndex=1")
    attach("[data-atlas-file]", sample)
    js("at('import').click()")
    wait(
        "at('sign') && [...at('content').querySelectorAll('button img')].filter(x=>x.naturalWidth).length===6"
    )
    check(
        "六视角按来源展示，初次导入待复核",
        js("""at('content').innerText.includes('待复核')
      && at('content').querySelectorAll('button[data-atlas-enlarge]').length===6
      && [...at('content').querySelectorAll('button small')].filter(n=>n.innerText==='补绘').length===3"""),
    )
    js("""at('content').querySelector('[data-atlas-enlarge=end]').click()""")
    check(
        "展开鞘口端面",
        js(
            "!at('detail').hidden && at('detail').querySelector('img').alt==='鞘口端面'"
        ),
    )
    js("at('sign').click()")
    wait("!!document.querySelector('.ui-confirm:not([hidden]) [data-d-ok]')")
    js("document.querySelector('.ui-confirm:not([hidden]) [data-d-ok]').click()")
    wait("at('sign')?.innerText==='退回试用'")
    js(
        """window.ma=k=>at('content').querySelector('[data-mv-'+k+']');at('content').querySelector('.wb-motion').open=true;"""
    )
    check(
        "确认后版本递增并限制自动跟踪",
        js(
            "ma('mode').options.length===2 && at('content').innerText.includes('v2') && !ma('result').textContent.includes('手动')"
        ),
    )
    attach("[data-atlas-content] [data-mv-file]", scratch / "motion.mp4")
    wait(
        "ma('raw').readyState>1 && !at('content').querySelector('[data-op=fill-track]').disabled"
    )
    js("at('content').querySelector('[data-op=fill-track]').click()")
    wait("!ma('result').hidden && ma('review').readyState>1")
    check(
        "标准库无需待审模板即可复用六视角",
        js("""fetch(ma('log').href).then(r=>r.json()).then(r=>
        r.atlas.approved && r.atlas.version===2 && r.auto.ownership.length===12 &&
        r.auto.views.sheath.join() === 'end,reverse' && r.auto.views.guard.join()==='side')"""),
    )
    check(
        "缺少定妆图明确禁用角色绑定",
        js(
            "ma('holder').disabled && !ma('holder').checked && ma('identity').textContent.includes('封面定妆')"
        ),
    )
    import os

    if os.getenv("FV_TEST_HOLDER_VIDEO"):
        import shutil
        from pathlib import Path

        from db import get_conn

        portrait = f"{aid}/cover-holder.png"
        shutil.copyfile(
            os.environ["FV_TEST_HOLDER_COVER"], scratch / "files" / portrait
        )
        with get_conn() as c:
            c.execute(
                "UPDATE asset SET ref_images=?,image_purposes=? WHERE id=?",
                (json.dumps([portrait]), json.dumps({portrait: "封面定妆"}), aid),
            )
        js("at('refresh').click()")
        wait("at('sign') && !ma('holder').disabled")
        js("at('content').querySelector('.wb-motion').open=true")
        check(
            "按角色默认启用手部骨骼",
            js("ma('holder').checked && ma('identity').textContent.includes('21')"),
        )
        js("ma('mode').value='swing';ma('mode').dispatchEvent(new Event('change'))")
        attach(
            "[data-atlas-content] [data-mv-file]",
            Path(os.environ["FV_TEST_HOLDER_VIDEO"]),
        )
        wait(
            "ma('raw').readyState>1 && !at('content').querySelector('[data-op=fill-track]').disabled"
        )
        js("at('content').querySelector('[data-op=fill-track]').click()")
        # The real 81-frame holder run has a 190 s client deadline.
        wait("!ma('result').hidden && ma('review').readyState>1", timeout=190)
        check(
            "绑定回执含手与持剑人并出现停笔",
            js("""fetch(ma('log').href).then(r=>r.json()).then(r=>
          r.engine==='flow-10' && r.request.holder.length===64 && r.auto.holder.some(o=>o.hand?.length===21) &&
          r.auto.holder.some(o=>o.reason==='absent') && ma('binding').textContent.includes('未确认角色'))"""),
        )
        check(
            "返回区间标明重新找回", js("ma('binding').textContent.includes('重新找回')")
        )
        js("ma('binding').querySelectorAll('button')[1].click()")
        check(
            "骨骼区间定位分层",
            js("ma('view').value==='review' && Number(ma('frame').value)>0"),
        )
        js("ma('holder').click()")
        check(
            "取消角色绑定清除旧回执",
            js(
                "ma('result').hidden && !ma('log').hasAttribute('href') && ma('identity').textContent.includes('同款剑')"
            ),
        )
        with get_conn() as c:
            c.execute(
                "UPDATE asset SET ref_images=?,image_purposes='{}' WHERE id=?",
                (json.dumps([f"{aid}/0.png", f"{aid}/1.png"]), aid),
            )
    js("at('open').click()")
    check(
        "关闭图库释放原片与回执",
        js(
            "at('content')===null && at('open').getAttribute('aria-expanded')==='false'"
        ),
    )


def check_anatomy(cdp, check, root):
    """Opt-in real image and clip. Read fixture files from a private local directory."""
    from pathlib import Path

    fixtures = Path(root)
    js = cdp.eval
    cdp.cmd("DOM.enable")

    def wait(expr):
        for _ in range(1200):
            if js(expr):
                return
            time.sleep(0.1)
        raise AssertionError((expr, js("hq('status')?.textContent")))

    def attach(field, path):
        file = (fixtures / path).resolve(strict=True)
        node = cdp.cmd("DOM.getDocument")["root"]["nodeId"]
        target = cdp.cmd(
            "DOM.querySelector", nodeId=node, selector="[data-hq-" + field + "]"
        )["nodeId"]
        cdp.cmd("DOM.setFileInputFiles", nodeId=target, files=[str(file)])

    js("""window.hq=k=>document.querySelector('[data-hq-'+k+']');hq('open').click()""")
    wait("hq('tools')&&!hq('tools').disabled")
    check(
        "手部质检按需加载且空表禁止提交",
        js("hq('run').disabled && !hq('list').children.length"),
    )
    for key, name in (("file", "input"), ("focus", "focus"), ("ref", "reference")):
        attach(key, "still/" + name + ".png")
    js("hq('run').click()")
    wait("!hq('tools').disabled")
    if not js("hq('delete')!=null"):
        raise AssertionError(js("hq('status').textContent"))
    check("手型冲突明确计数", js("hq('result').textContent.includes('左右手不符 1')"))
    check(
        "原图和候选同步显示局部及复测证据",
        js("""hq('result').querySelectorAll('svg image').length===2
        && hq('result').innerText.includes('右臂 · 左手') && hq('result').querySelector('details').textContent.includes('右臂 · 右手')
        && hq('list').children.length===1"""),
    )
    js(
        """hq('reuse').selectedIndex=1;hq('reuse').dispatchEvent(new Event('change',{bubbles:true}))"""
    )
    check("同项目参考候选与上传互斥", js("hq('ref').disabled"))
    js("""hq('reuse').selectedIndex=0;hq('ref').value=''""")
    attach("file", "fetch/pass2/splice/review.mp4")
    check(
        "短片不写库并隐藏静态截图",
        js(
            """hq('run').textContent.includes('不入库')&&hq('focus').closest('label').hidden"""
        ),
    )
    js("hq('run').click()")
    wait("!hq('tools').disabled")
    if not js("!!hq('jump')"):
        raise AssertionError(js("hq('status').textContent"))
    check(
        "连续换手与编码复核后候选",
        js("""hq('result').textContent.includes('手型突变 2') &&
        hq('result').textContent.includes('候选改动 6 帧') && hq('result').querySelectorAll('video').length===2"""),
    )
    wait("Array.from(hq('result').querySelectorAll('video')).every(v=>v.readyState>=1)")
    js("hq('jump').click()")
    check(
        "逐帧同步定位异常区间",
        js("""hq('result').querySelector('output').textContent.includes('第 6 帧')
         && Array.from(hq('result').querySelectorAll('video')).every(v=>Math.abs(v.currentTime-0.38)<.05)"""),
    )
    js("hq('open').click()")
    check(
        "关闭释放短片视图",
        js("""!hq('result')&&hq('open').getAttribute('aria-expanded')==='false'"""),
    )
    js("hq('open').click()")
    wait("hq('tools')&&!hq('tools').disabled")
    check("视频未登记成第二张样本", js("hq('list').children.length===1"))
    js("hq('open').click()")
