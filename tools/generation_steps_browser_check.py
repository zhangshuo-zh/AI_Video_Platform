"""隔离空库 + 无头 Chrome 验收定妆照补视角。只创建批次，不启动 Worker 或调用供应商。"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import urllib.request

import production_browser_check as bc

PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4"
                    "890000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082")
RECORDER = """
window.q = s => document.querySelector(s);
window.choose = (s, v) => {
  const el = q(s);
  el.value = v;
  if (el.value !== v) throw new Error(s + ' 缺少 ' + v + ' / ' + el.innerHTML);
  el.dispatchEvent(new Event('change', {bubbles: true}));
};
window.notices = [];
addEventListener('app:toast', e => notices.push(e.detail.text));
"""


def wait(c, expr):
    assert bc.wait_for(c, f"Boolean({expr})", timeout=6), (expr, c.eval(
        "[location.hash, window.__errs, notices, document.body.innerText.slice(-550)]"))


def click(c, selector):
    code = json.dumps(selector)
    wait(c, f"q({code})?.offsetWidth && !q({code}).disabled")
    c.eval(f"q({code}).click()")


def seed(token, name):
    project = bc.api("/api/projects", token, "POST", {"name": name})["id"]
    aid = bc.api(f"/api/projects/{project}/assets", token, "POST", {"kind": "character", "name": name})["id"]
    url = f"/api/assets/{aid}"
    payload = (b'--fvtest\r\nContent-Disposition: form-data; name="file"; filename="cover.png"\r\n'
               b'Content-Type: image/png\r\n\r\n' + PNG + b'\r\n--fvtest--\r\n')
    request = urllib.request.Request(bc.BASE + url + "/images", data=payload,
                                     headers={"Content-Type": "multipart/form-data; boundary=fvtest",
                                              "Cookie": f"fv_session={token}"})
    with urllib.request.urlopen(request, timeout=8) as response:
        path = json.load(response)["ref_images"][0]
    bc.api(url + "/image-purpose", token, "PUT", {"path": path, "purpose": "封面定妆"})
    bc.api("/api/context", token, "PUT", {"project_id": project})
    return aid, f"/api/projects/{project}/assets/{aid}/generation-steps", path


def open_draft(c, aid):
    bc.mc.go(c, bc.BASE + f"/#assets/0/a{aid}")
    click(c, '[data-ad-tab="refs"]')
    wait(c, "q('[data-complete-from-cover]')?.offsetWidth")
    click(c, '[data-step-template]')
    wait(c, "q('[data-step-style]')")
    assert c.eval("q('.generation-steps details').open") is False
    click(c, '.generation-steps summary')
    c.eval("""choose('.generation-steps .emp-engine', 'cloud|gemini');
              choose('[data-cc-model]', 'cloud|gemini|gemini-2.5-flash-image');""")
    assert c.eval("q('[data-step-budget]').value === '' && q('[data-step-currency]').innerText === 'USD'")


def check(frontend=None):
    os.environ["FASTVIDEO_PILOT_GENERATION_STEPS"] = "1"
    with bc.isolated_browser(RECORDER, frontend=frontend) as (c, token):
        bc.api("/api/models", token, "POST", {"capability": "image", "backend": "cloud",
                                              "provider": "gemini", "model_code": "gemini-2.5-flash-image"})
        aid, url, reference = seed(token, "甲组角色")
        open_draft(c, aid)
        c.eval("choose('[data-step-style]', '3d'); choose('[data-step-budget]', '0.077999')")
        click(c, '[data-cc-submit]')
        wait(c, "q('[data-cc-estimate]').innerText.includes('超过预算')")
        assert bc.api(url, token) == []
        c.eval("choose('[data-step-budget]', '0.078')")
        click(c, '[data-cc-submit]')
        wait(c, "q('.gs-receipt img')?.naturalWidth")
        text = c.eval("q('.gs-receipt').innerText")
        assert "2 条作业" in text and "0.078 USD" in text and "3D 动画" in text, "确认单须显示真实作业数、币种、费用及风格"
        assert c.eval("q('.gs-receipt img').getAttribute('src')").split("?")[0] == "/files/" + reference
        assert hashlib.sha256(PNG).hexdigest()[:12] in text
        click(c, '.gs-receipt summary')
        assert "3D animation render" in c.eval("q('.gs-receipt details').innerText")
        click(c, '[data-d-cancel]')
        assert bc.api(url, token) == []
        click(c, '[data-cc-submit]')
        click(c, '[data-d-ok]')
        wait(c, "!q('dialog[open]')")
        wait(c, "q('[data-ad-durable-watch]')?.innerText.includes('补侧背面 v1')")
        steps = bc.api(url, token)
        assert [s["purpose"] for s in steps] == ["侧面90°", "背面180°"]
        assert all(s["template"]["version"] == 1 and s["template"]["budgets_micros"] == {"USD": 78000}
                   and s["template"]["style"] == "3d" for s in steps)
        assert not c.eval("window.__errs")
        print("甲组通过：定妆照、预算和精确金额、取消不入队、确认后仅两条作业。", flush=True)

        c.cmd("Emulation.setDeviceMetricsOverride", width=390, height=844, deviceScaleFactor=1, mobile=False)
        other_id, other_url, _ = seed(token, "乙组角色")
        open_draft(c, other_id)
        assert c.eval("q('[data-step-style]').value !== '3d'")
        assert c.eval("q('dialog[open]').scrollWidth <= q('dialog[open]').clientWidth + 1"), "窄屏模板不应横向溢出"
        click(c, '[data-cc-purpose="侧面90°"]')
        click(c, '[data-cc-purpose="背面180°"]')
        assert c.eval("q('[data-cc-submit]').disabled")
        click(c, '[data-cc-purpose="背面180°"]')
        c.eval("choose('[data-step-budget]', '0.039')")
        click(c, '[data-cc-submit]')
        wait(c, "q('.gs-receipt')?.innerText.includes('1 条作业')")
        assert c.eval("q('[data-d-ok]').getBoundingClientRect().right <= innerWidth"), "窄屏确认按钮不可被裁切"
        click(c, '[data-d-ok]')
        wait(c, "!q('dialog[open]')")
        second = bc.api(other_url, token)
        assert len(second) == 1 and second[0]["purpose"] == "背面180°"
        assert bc.api(url, token) == steps
        assert not c.eval("window.__errs")
        print("乙组通过：预算和画风隔离、空选禁用、仅背面一张、甲组历史不变。", flush=True)


MUTATIONS = {
    "amount": ("js/views/generation-steps.js", "amount(micros)} ${escapeHtml(currency)}", "amount(0)} ${escapeHtml(currency)}",
               "确认单须显示真实作业数、币种、费用及风格"),
}

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--mutation", choices=list(MUTATIONS))
    args = parser.parse_args()
    if args.mutation:
        path, old, new, expected = MUTATIONS[args.mutation]
        with bc.mutated_frontend(path, old, new) as temp:
            try:
                check(temp)
            except AssertionError as exc:
                if str(exc) != expected:
                    raise
                print("变异命中", expected)
            else:
                raise AssertionError("变异未被门禁发现")
    else:
        check()
