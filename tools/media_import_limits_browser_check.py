"""隔离 Chromium 真实 multipart 验收。传入 --sample 指定 128 MiB 的 4 秒 H.264 MP4。
示例：python3 tools/media_import_limits_browser_check.py --sample .out/media-bulk-20261227/samples/1080p-128/Shot001.mp4
"""
import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import production_browser_check as bc

LIMIT = 128 * 1024**2

# 捕获界面真实提交的表单，重放时仍由浏览器发 multipart，绝不合成响应。
RECORDER = bc.FORM_RECORDER + r"""
window.posts = [];
const send = window.fetch;
window.fetch = async (input, init) => {
  const url = new URL(input.url || input, location.href);
  if (!/^\/api\/shots\/\d+\/media$/.test(url.pathname)) return send(input, init);
  const data = Object.fromEntries(init.body);
  const post = {path:url.pathname, size:data.file.size};
  posts.push(post);
  if (!window.first) window.first = data;
  const response = await send(input, init);
  post.body = await response.clone().json();
  post.status = response.status;
  return response;
};
window.replay = (source, key) => {
  const data = {...first};
  if (source) data.file = q('#probe').files[0];
  if (key) data.request_key = key;
  const body = new FormData();
  for (const [k,v] of Object.entries(data)) body.append(k,v);
  fetch(posts[0].path,{method:'POST',body}).catch(e=>window.probeError=String(e));
};
"""


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def corrupt_tail(source, dest):
    """只破坏最后一个视频包，保留可正常探测的头信息和原文件大小。"""
    packets = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-protocol_whitelist", "file", "-f", "mov", "-select_streams", "v:0",
        "-show_entries", "packet=pos,size", "-of", "json", str(source),
    ]))["packets"]
    assert len(packets) > 1
    packet = packets[-1]
    offset, size = int(packet["pos"]), int(packet["size"])
    assert 0 < offset < offset + size <= LIMIT and size >= 4
    shutil.copyfile(source, dest)
    with dest.open("r+b") as stream:
        stream.seek(offset)
        stream.write(b"\xff" * 4)


def check(sample, screenshots):
    assert sample.stat().st_size == LIMIT, "请传入恰好 128 MiB 的 MP4"
    sha = digest(sample)
    print("样本", sample, "sha256", sha)
    with TemporaryDirectory() as folder, bc.isolated_browser(RECORDER) as (c, token):
        from config import JOBS_DIR
        from repositories.jobs import jobs

        assert JOBS_DIR.resolve() == bc.mc.TMP.resolve() / "jobs"
        exact = Path(folder) / "Shot001.mp4"
        shutil.copyfile(sample, exact)
        over = Path(folder) / "over" / "Shot001.mp4"
        over.parent.mkdir()
        shutil.copyfile(sample, over)
        with over.open("ab") as stream:
            stream.write(b"\0")
        damaged = Path(folder) / "damaged.mp4"
        corrupt_tail(sample, damaged)

        pid = bc.api("/api/projects", token, "POST", {"name": "导入边界验收"})["id"]
        eid = bc.api(f"/api/projects/{pid}/episodes", token, "POST", {"title": "边界"})["id"]
        shot = bc.api(f"/api/episodes/{eid}/shots", token, "POST",
                      {"summary": "海岸", "duration": 4, "prompt": "海岸"})
        bc.api("/api/context", token, "PUT", {"project_id": pid, "episode_id": eid})

        def wait(expr):
            assert bc.wait_for(c, expr, timeout=100) is True, (expr, c.eval(
                "[q('#batch-media')?.innerText,posts,window.__errs,window.probeError]"))

        def click(selector):
            wait(f"visible(q('{selector}'))")
            c.eval(f"q('{selector}').click()")

        bc.viewport(c, 1440, 960)
        bc.mc.go(c, bc.BASE + "/#writing/2")
        click("#shot-batch-media")
        bc.choose_file(c, "#bm-files", over)
        wait("q('.bm-status')?.innerText.includes('文件过大，最大 128 MiB')")
        assert c.eval("""q('[data-bm-pick]').disabled && !q('[data-bm-pick]').checked &&
            q('#bm-submit').disabled && !q('[data-bm-map]') && !posts.length""")
        assert not jobs.ids_for_project(pid)
        bc.capture(c, screenshots, "over-limit")
        print("通过 · 134217729 字节本机预览拒绝，禁止勾选和导入，零上传")
        click("#bm-close")
        click("#shot-batch-media")
        bc.choose_file(c, "#bm-files", exact)
        wait("q('[data-bm-pick]')?.checked && !!q('.bm-thumb img')")
        assert not c.eval("posts")
        click("#bm-submit")
        wait("!!q('[data-bm-review]') && posts[0]?.status===201")
        bc.capture(c, screenshots, "exact-limit")
        first, = c.eval("posts")
        print("上限实传", first)
        assert first["size"] == LIMIT and first["path"] == f"/api/shots/{shot['id']}/media"
        jid = first["body"]["job_id"]
        assert first["body"]["reused"] is False and c.eval("!!first.request_key")
        assert c.eval("Number(q('[data-bm-review]').dataset.bmReview)") == jid
        params = json.loads(jobs.get(jid)["params_json"])
        assert (params["sha256"], params["bytes"]) == (sha, LIMIT)
        original = JOBS_DIR / str(jid) / "outputs" / "original.mp4"
        assert original.resolve() == JOBS_DIR.resolve() / str(jid) / "outputs" / "original.mp4"
        assert not original.samefile(sample) and not original.samefile(exact)
        assert digest(original) == sha
        c.eval("""const probe=document.createElement('input'); probe.type='file'; probe.id='probe';
            probe.hidden=true; document.body.append(probe); void 0""")

        def clean():
            assert jobs.ids_for_project(pid) == [jid]
            assert set(JOBS_DIR.rglob("*")) == {original.parent.parent, original.parent, original}

        def replay(label, status, *, source=None, key=None, detail=None):
            if source:
                bc.choose_file(c, "#probe", source)
            index = c.eval("posts.length")
            c.eval(f"replay({json.dumps(bool(source))},{json.dumps(key)})")
            wait(f"!!posts[{index}]?.status || !!window.probeError")
            post = c.eval("posts.at(-1)")
            print(label, post)
            assert not c.eval("window.probeError") and c.eval("posts.length") == index + 1
            assert post["size"] == (source or sample).stat().st_size and post["status"] == status
            if detail:
                assert detail in post["body"]["detail"]
            else:
                assert post["body"]["job_id"] == jid and post["body"]["reused"] is True
            clean()

        clean()
        replay("多一字节", 413, source=over, detail="最大 128 MiB")
        replay("同键重复", 201)
        replay("同内容新键", 201, key="boundary-content-reuse")
        replay("同键视频末包损坏", 422, source=damaged, detail="画面解码失败")
        assert digest(original) == sha
        # 仅改隔离库内的已登记原件，内容长度不变，验证复用时确实核对原件字节。
        with original.open("r+b") as stream:
            stream.seek(-1, 2)
            last = stream.read(1)
            stream.seek(-1, 2)
            stream.write(bytes([last[0] ^ 1]))
        replay("等长原件被替换", 409, key="boundary-storage-change", detail="原件缺失或损坏")
        assert digest(original) != sha and digest(sample) == sha
        assert not c.eval("window.__errs")
        print("通过 · 仅一个作业及其原件，未遗留临时目录，输入样本摘要未变")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("验收需启用 Python 断言")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample", type=Path, required=True)
    parser.add_argument("--screenshots", type=Path)
    args = parser.parse_args()
    check(args.sample, args.screenshots)
