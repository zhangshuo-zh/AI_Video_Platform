"""ComfyUI 图像编辑。真实 Chrome 与隔离空库，拦截送单后用平台解析器核对节点图。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
from contextlib import closing, nullcontext
from pathlib import Path

import production_browser_check as bc


SIZES = ((1440, 900), (390, 844), (768, 1024))
CHECKPOINT = "v1-5-pruned-emaonly-fp16.safetensors"
PANEL = "#jm-params [data-image-edit]"
APPLY = "[data-edit-apply]"
RESTORE = "[data-edit-restore]"
WORKFLOW = "#jm-workflow"
PREVIEW = "[data-edit-preview] img"
MUTATIONS = {
    "mask": (
        "js/image-workflows.js",
        "const mask = [canvas[0], 1];",
        "const mask = [canvas[0], 0];",
        "扩图没有同时绑定外沿掩码",
    ),
    "lock": (
        "js/image-workflows.js",
        "save(paste(image, edit, x, y, feather))",
        "save(paste(patch, edit, x, y, feather))",
        "局部编辑没有贴回原图",
    ),
    "stale": (
        "js/views/generate.js",
        "if (imageEditor?.blocksSubmit()) return;",
        "if (false) return;",
        "换图后仍提交了旧工作流",
    ),
}

RECORDER = (
    bc.FORM_RECORDER
    + """
window.requests = [];
window.trusted = 0;
document.addEventListener('click', e => { if (e.isTrusted) trusted++; }, true);
const original = window.fetch;
window.fetch = (input,init) => {
  const url = new URL(input.url || input, location.href);
  const method = init?.method || input.method || 'GET';
  const reply = (data,status=200) => Promise.resolve(new Response(JSON.stringify(data), {
    status, headers:{'Content-Type':'application/json'}
  }));
  if (url.origin !== location.origin) throw new Error('禁止访问外部服务');
  if (url.pathname === '/api/engines/comfyui/checkpoints')
    return reply({ok:true, checkpoints:['v1-5-pruned-emaonly-fp16.safetensors'], loras:['example.safetensors']});
  if (url.pathname === '/api/engines/comfyui/preflight') return reply({ok:true,node_count:0});
  if (method === 'POST' && url.pathname === '/api/jobs') {
    requests.push(JSON.parse(init.body));
    return reply({detail:'隔离测试已截获送单'},422);
  }
  return original(input,init);
};
window.fill = (selector,value) => {
  const el = q(selector);
  el.value = value;
  for(const event of ['input','change']) el.dispatchEvent(new Event(event,{bubbles:true}));
};
"""
)


def seed(token, fixtures):
    from config import DB_PATH, FILES_DIR
    from repositories.engine_instances import engine_instances
    from repositories.projects import projects

    assert DB_PATH.resolve() == (bc.mc.TMP / "platform.db").resolve()
    assert FILES_DIR.resolve() == (bc.mc.TMP / "files").resolve()
    assert os.environ["FASTVIDEO_AUTO_START_WORKER"] == "0"
    project = bc.api("/api/projects", token, "POST", {"name": "参考图局部编辑回归"})["id"]
    projects.mark_opened(project)
    for name in ("甲", "乙"):
        engine_instances.create(
            {
                "engine_code": "comfyui",
                "display_name": name,
                "endpoint": f"http://127.0.0.1:{bc.mc.H.free_port()}",
            }
        )
    folder = FILES_DIR / "shots" / str(project)
    folder.mkdir(parents=True, exist_ok=True)
    # CI 使用仓库内静态素材。--fixtures 可对同一组 256 和 1024 实测图验证。
    for name, src in (("base", "fixture.png"), ("pot", "a/1-mflux.png")):
        image = fixtures / src if fixtures else bc.mc.H.FRONTEND / "img/brand-mascot.png"
        shutil.copyfile(image, folder / f"{name}.png")
    return project


def param(name):
    return f"#jm-params [data-param={name}]"


def check_workflow(body, path, side, box=None):
    import adapters
    from runners_pkg.comfyui_workflow import _comfyui_workflow_payload

    assert (
        body["capability"],
        body["execution_mode"],
        body["provider_code"],
        body["model_code"],
    ) == ("image", "local", "comfyui", "comfyui-workflow")
    p = body["params"]
    assert p["image"] == path and p["width"] == p["height"] == side
    assert p["checkpoint"] == CHECKPOINT and p["seed"] == 92517
    errors = adapters.validate_params(
        adapters.find("image", "local", "comfyui"), body["model_code"], p
    )
    assert not errors, errors
    flow = _comfyui_workflow_payload(body["prompt"], p, init_filename="source.png")

    def one(name):
        (node,) = [k for k, val in flow.items() if val["class_type"] == name]
        return node

    def args(key):
        return flow[key]["inputs"]

    image = one("LoadImage")
    assert args(image)["image"] == "source.png"
    target, port = args(one("SaveImage"))["images"]
    assert port == 0 and flow[target]["class_type"] == "ImageCompositeMasked"
    paste = args(target)
    sampler = args(one("KSampler"))
    assert sampler["seed"] == p["seed"] and sampler["denoise"] == p["denoise"]
    assert args(sampler["positive"][0])["text"] == body["prompt"]
    assert args(one("CheckpointLoaderSimple"))["ckpt_name"] == CHECKPOINT
    assert args(one("VAEDecode"))["samples"] == [one("KSampler"), 0]
    if box:
        x, y, size = box
        assert paste["destination"] == [image, 0], "局部编辑没有贴回原图"
        assert (paste["x"], paste["y"]) == (x, y)
        crop = args(one("ImageCrop"))
        assert crop["image"] == [image, 0] and (
            crop["x"],
            crop["y"],
            crop["width"],
            crop["height"],
        ) == (x, y, size, size)
        assert paste["mask"] == [one("FeatherMask"), 0]
        assert args(one("FeatherMask"))["mask"] == [one("SolidMask"), 0]
        assert args(one("SolidMask"))["width"] == args(one("SolidMask"))["height"] == size
        assert args(one("SolidMask"))["value"] == 1
        assert sampler["latent_image"] == [one("VAEEncode"), 0]
        patch = args(args(one("VAEEncode"))["pixels"][0])
        assert patch["image"] == [one("ImageCrop"), 0] and patch["width"] == patch["height"] == 512
        resized = args(paste["source"][0])
        assert (
            resized["image"] == [one("VAEDecode"), 0]
            and resized["width"] == resized["height"] == size
        )
    else:
        canvas = one("ImagePadForOutpaint")
        assert all(args(canvas)[edge] == 128 for edge in ("left", "right", "top", "bottom"))
        assert args(canvas)["feathering"] == 40
        scaled = args(args(canvas)["image"][0])
        assert scaled["image"] == [image, 0] and scaled["width"] == scaled["height"] == 768
        assert paste["destination"] == [canvas, 0] and paste["source"] == [one("VAEDecode"), 0]
        noise = one("SetLatentNoiseMask")
        assert sampler["latent_image"] == [noise, 0]
        assert args(noise)["mask"] == paste["mask"] == [canvas, 1], "扩图没有同时绑定外沿掩码"
        assert args(noise)["samples"] == [one("VAEEncode"), 0]
        # 反向追踪堆叠的四次贴边。只统计节点数，断路的引导条也能通过。
        guide = args(one("VAEEncode"))["pixels"]
        foreground = args(guide[0])
        assert (foreground["x"], foreground["y"]) == (0, 896)
        feather = args(one("FeatherMask"))
        assert foreground["mask"] == [one("FeatherMask"), 0] and feather["top"] == 43
        texture = args(foreground["source"][0])
        assert (texture["width"], texture["height"]) == (1024, 128)
        assert flow[texture["image"][0]]["class_type"] == "ImageCrop"
        band = args(texture["image"][0])
        assert (band["x"], band["y"], band["width"], band["height"]) == (0, 832, 1024, 64)
        guide = foreground["destination"]
        for x, y, w, h in (
            (0, 896, 1024, 128),
            (0, 0, 1024, 128),
            (896, 128, 128, 768),
            (0, 128, 128, 768),
        ):
            extend = args(guide[0])
            assert (extend["x"], extend["y"]) == (x, y)
            strip = args(extend["source"][0])
            assert (strip["width"], strip["height"]) == (w, h)
            flipped = strip["image"][0]
            assert flow[flipped]["class_type"] == "ImageFlip"
            crop = args(args(flipped)["image"][0])
            if w == 1024:
                assert (crop["x"], crop["y"]) == (0, 894 if y else 128)
                assert (crop["width"], crop["height"]) == (1024, 2)
                assert crop["image"] == band["image"]
            else:
                assert (crop["x"], crop["y"]) == (894 if x else 128, 128)
                assert (crop["width"], crop["height"]) == (2, 768)
            guide = extend["destination"]
        assert guide == [canvas, 0]


def verify_viewport(c, pid, width, height, options):
    from repositories.jobs import jobs

    js = c.eval
    touch = width < 1000
    c.cmd(
        "Emulation.setDeviceMetricsOverride",
        width=width,
        height=height,
        deviceScaleFactor=1,
        mobile=touch,
    )
    c.cmd("Emulation.setTouchEmulationEnabled", enabled=touch, maxTouchPoints=5)
    c.cmd("Page.navigate", url=bc.BASE + f"/?image_edit={width}#generate")
    base, pot = (f"shots/{pid}/{name}.png" for name in ("base", "pot"))
    side = 1024 if options.fixtures else 256

    def wait(expr):
        assert bc.wait_for(c, expr, 8) is True, (
            expr,
            js(
                "[window.__errs,document.body.innerText.slice(-440),q('#jm-error')?.textContent,q('[data-edit-hint]')?.textContent,q('[data-image-edit]')?.open]"
            ),
        )

    def click(selector, fx=0.5, fy=0.5):
        el = f"q({json.dumps(selector)})"
        wait(f"visible({el})")
        point = js(f"""(async()=>{{
          const el={el};
          const panel=el.closest('.ui-confirm,.modal');
          if(panel) await Promise.allSettled(panel.getAnimations({{subtree:true}})
            .filter(a=>a.effect.getTiming().iterations!==Infinity).map(a=>a.finished));
          el.scrollIntoView({{block:'center',behavior:'instant'}});
          await new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)));
          const rect=el.getBoundingClientRect();
          const x=rect.left+rect.width*{fx},y=rect.top+rect.height*{fy};
          return el.contains(document.elementFromPoint(x,y))?{{x,y}}:null;
        }})()""")
        assert point, (width, selector, "被遮挡")
        old = js("trusted")
        if touch:
            c.cmd("Input.dispatchTouchEvent", type="touchStart", touchPoints=[point])
            c.cmd("Input.dispatchTouchEvent", type="touchEnd", touchPoints=[])
        else:
            for event in ("mousePressed", "mouseReleased"):
                c.cmd("Input.dispatchMouseEvent", type=event, button="left", clickCount=1, **point)
        wait(f"trusted>{old}")

    def fill(selector, value):
        js(f"fill({json.dumps(selector)},{json.dumps(value)})")

    def dimensions(w, h, denoise, locked):
        for name, value in (("width", w), ("height", h), ("denoise", denoise)):
            field = f"q('{param(name)}')"
            assert js(f"Number({field}.value)") == value, name
            if name != "denoise":
                assert js(f"{field}.readOnly") is locked, name

    def submit(expected, blocked=None):
        click("#jm-submit")
        wait("!q('#jm-submit').disabled && !!q('#jm-error').textContent")
        assert js("requests.length") == expected, blocked or js("q('#jm-error').textContent")
        err = js("q('#jm-error').textContent")
        assert ("请重新加载" if blocked else "隔离测试已截获送单") in err, err
        if not blocked:
            body = js("requests.at(-1)")
            assert str(body["engine_instance_id"]) == instance
            return body

    wait(f"location.search==='?image_edit={width}' && visible(q('[data-new-job]'))")
    click("[data-new-job]")
    wait("q('#jm-capability').options.length>0")
    fill("#jm-capability", "image")
    fill("#jm-mode", "local")
    fill("#jm-engine", "comfyui")
    wait("!!q('#jm-comfy-instance')?.options[1]")
    instance = js("q('#jm-comfy-instance').options[1].value")
    fill("#jm-comfy-instance", instance)
    fill("#jm-prompt", "白瓷壶上绘一朵粉色梅花")
    for name, value in (
        ("image", base),
        ("seed", 92517),
        ("width", 768),
        ("height", 512),
        ("denoise", 0.6),
    ):
        fill(param(name), value)
    wait(f"""!!q('{param("checkpoint")} option[value="{CHECKPOINT}"]')""")
    fill(param("checkpoint"), "")
    wait("q('#jm-reference-preview img')?.naturalWidth === 256")
    click(PANEL + " > summary")
    wait(
        "q('[data-edit-hint]').textContent.includes('checkpoint') && q('[data-edit-apply]').disabled"
    )
    fill(param("checkpoint"), CHECKPOINT)
    wait("visible(q('[data-edit-apply]'))")
    for key, value, reason in (("lora", "example.safetensors", "LoRA"), ("image2", pot, "参考图")):
        fill(param(key), value)
        assert js(
            f"q('[data-edit-apply]').disabled && q('[data-edit-hint]').textContent.includes('{reason}')"
        )
        fill(param(key), "")
        wait("visible(q('[data-edit-apply]'))")
    fill("[data-edit-pad]", 127)
    assert js("q('[data-edit-apply]').disabled")
    fill("[data-edit-pad]", 128)
    custom = '{"1":{"class_type":"LoadImage","inputs":{"image":"{{image}}"}}}'
    fill(WORKFLOW, custom)
    click(APPLY)
    click("[data-d-cancel]")
    wait("!visible(q('[data-d-cancel]'))")
    assert js("q('#jm-workflow').value") == custom
    dimensions(768, 512, 0.6, False)
    click(APPLY)
    click("[data-d-ok]")
    wait("q('[data-edit-hint]').textContent.includes('已加载')")
    dimensions(1024, 1024, 0.3, True)
    bc.capture(c, options.screenshots, f"edit-{width}-outpaint", delay=80)
    check_workflow(submit(1), base, 1024)
    fill(param("image"), pot)
    wait("q('[data-edit-hint]').textContent.includes('请重新加载')")
    submit(1, "换图后仍提交了旧工作流")

    fill("[data-edit-mode]", "local")
    wait(f"visible(q('{PREVIEW}')) && q('{PREVIEW}').naturalWidth==={side}")
    click(PREVIEW, 0.65, 0.6)
    x, y, size = js("['x','y','size'].map(k=>q('[data-edit-'+k+']').valueAsNumber)")
    assert abs((x + size / 2) / side - 0.65) < 0.02 and abs((y + size / 2) / side - 0.6) < 0.02, (
        x,
        y,
        size,
    )
    fill("[data-edit-x]", side - 1)
    assert js(
        "q('[data-edit-apply]').disabled && q('[data-edit-box]').hidden && q('[data-edit-hint]').textContent.includes('选区')"
    )
    box = (416 * side // 1024, 536 * side // 1024, side // 4)
    for key, val in zip(("x", "y", "size"), box):
        fill(f"[data-edit-{key}]", val)
    click(APPLY)
    dimensions(side, side, 0.8, True)
    actual = js("""(()=>{
        const r=q('[data-edit-preview] img').getBoundingClientRect();
        const b=q('[data-edit-box]').getBoundingClientRect();
        const body=q('#job-modal .modal-body');
        return [(b.x-r.x)/r.width,(b.y-r.y)/r.height,b.width/r.width,b.height/r.height,body.scrollWidth-body.clientWidth];
    })()""")
    assert (
        all(abs(a - b / side) < 0.01 for a, b in zip(actual[:4], (*box, box[2]))) and actual[4] <= 1
    ), actual
    # Chrome 序列化 color(srgb … / alpha) 或 rgba(…, alpha)。实色会挡住局部纹理。
    color = js("getComputedStyle(q('[data-edit-box]')).backgroundColor")
    assert color.startswith("rgba(") or " / " in color, ("选框遮住底图", color)
    bc.capture(c, options.screenshots, f"edit-{width}-local", delay=80)
    check_workflow(submit(2), pot, side, box)
    old_graph = js("q('#jm-workflow').value")
    fill(param("denoise"), 0.65)
    fill("[data-edit-x]", box[0] + 1)
    submit(2, "修改坐标后仍提交了旧工作流")
    click(APPLY)
    dimensions(side, side, 0.65, True)
    assert js("!q('#jm-error').textContent && q('[data-edit-hint]').textContent.includes('已加载')")
    # 撤销或重新粘贴上一次选区的 JSON，不能冒充刚核对的节点图。
    fill(WORKFLOW, old_graph)
    submit(2, "粘贴旧选区工作流后未复核即送单")
    click(RESTORE)
    click("[data-d-ok]")
    wait("!q('#jm-workflow').value && !q('#jm-error').textContent")
    dimensions(768, 512, 0.6, False)
    assert not js("__errs") and not c.dialogs, (js("__errs"), c.dialogs)
    assert jobs.ids_for_project(pid) == []
    print(
        f"OK {width}×{height} {'触摸' if touch else '鼠标'} {js('trusted')} 次点击，拦截 2 次送单，换图、选区变更、粘贴旧图均阻止提交，同模式保留重绘强度，恢复默认通过，横向溢出 {actual[4]} px，队列为空",
        flush=True,
    )


def main():
    if not __debug__:
        raise SystemExit("需要启用断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--fixtures", type=Path, help="含 fixture.png 和 a/1-mflux.png 的 flux 目录"
    )
    parser.add_argument("--mutation", choices=MUTATIONS)
    parser.add_argument("--screenshots", type=Path)
    options = parser.parse_args()
    os.environ.update(FASTVIDEO_AUTO_START_WORKER="0", FASTVIDEO_PILOT_DESKTOP_PREPARATION="0")
    mutation = MUTATIONS.get(options.mutation)
    patch = bc.mutated_frontend(*mutation[:3]) if mutation else nullcontext(None)
    with (
        patch as frontend,
        bc.isolated_browser(RECORDER, frontend=frontend) as (c, token),
        closing(c.s),
    ):
        pid = seed(token, options.fixtures)
        try:
            for width, height in SIZES[:1] if mutation else SIZES:
                verify_viewport(c, pid, width, height, options)
        except AssertionError as exc:
            if not mutation or str(exc) != mutation[3]:
                raise
            print("按预期检出变异", options.mutation, exc)
        else:
            assert not mutation, "未检出指定变异"
            print("扩图与局部编辑浏览器回归通过")


if __name__ == "__main__":
    main()
