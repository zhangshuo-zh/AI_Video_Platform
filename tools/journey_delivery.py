"""隔离产线共用的交付核验和《雨夜旧码头》回执复查。"""
import hashlib
import json
import re
import subprocess
import zipfile
from collections import Counter
from xml.etree import ElementTree

MUTATIONS = {
    "mix": ("js/composition-settings.js", "el.value = params.audio_gains_db?.[el.dataset.cpGain] ?? 0;",
            "el.value = 0;", "混音继承"),
    "receipt": ("js/composition-receipt.js", "if (item && typeof item.key", "if (false && item && typeof item.key",
                "刷新后保留请求号"),
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def file_digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def verify_export(output, stem, detail, text, media, replacements):
    """逐件核对下载物、冻结时间线和输入文件，完整解码视频与音轨。"""
    mp4 = output / f"{stem}.mp4"
    archive = output / f"{stem}.zip"
    assert file_digest(mp4) == detail["sha256"]
    timeline = detail["timeline"]
    hashes = {}
    with zipfile.ZipFile(archive) as z:
        assert not z.testzip() and len(set(z.namelist())) == len(z.namelist())
        draft = json.loads(z.read("draft_content.json"))
        xml = ElementTree.fromstring(z.read("timeline.fcpxml"))
        paths = {v["path"] for v in draft["materials"]["videos"]}
        refs = {a.get("src") for a in xml.findall("./resources/asset")}
        assert len(paths) == len(timeline["shots"])
        for shot in timeline["shots"]:
            seq = shot["seq"]
            path = replacements.get(seq, media / f"{seq:02d}.mp4")
            name = f"media/S01E01_Shot{seq:03d}.mp4"
            assert "./" + name in paths & refs
            hashes[seq] = file_digest(path)
            assert hashes[seq] == shot["video"]["sha256"] == digest(z.read(name)), f"第 {seq} 镜入片来源不符"
        audio = Counter(digest(z.read(n)) for n in z.namelist() if n.startswith("audio/") and n.endswith(".wav"))
        assert audio == Counter(row["sha256"] for row in timeline["audio"])
        srt = z.read("subtitles/S01E01.srt")
        assert srt.decode("utf-8-sig").strip() == text.strip()
        if replacements:
            (output / f"{stem}.srt").write_bytes(srt)
    streams = json.loads(subprocess.check_output([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,nb_frames,avg_frame_rate",
        "-of", "json", str(mp4)]))["streams"]
    video, = [s for s in streams if s["codec_type"] == "video"]
    assert (video["width"], video["height"]) == (detail["width"], detail["height"])
    if audio:
        assert any(s["codec_type"] == "audio" for s in streams)
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(mp4), "-f", "null", "-"], check=True)
    return {"sha256": detail["sha256"], "archive_sha256": file_digest(archive), "streams": streams,
            "shots": hashes, "srt_sha256": digest(srt)}



def compare_rain_delivery(output, detail, replaced, *, stem="delivery"):
    """同长度、同帧率、直切的旧码头样例。工程源文件按摘要核验，另查交付片的实际音画。"""
    before, after = [str(output / f"{name}.mp4") for name in ("review", stem)]

    def decode(path, *args):
        return subprocess.check_output(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", path, *args, "-"])

    def frame_hashes(path):
        lines = decode(path, "-map", "0:v", "-f", "framemd5").splitlines()
        return [line.rsplit(b",", 1)[-1].strip() for line in lines if not line.startswith(b"#")]

    audio_args = ("-map", "0:a", "-f", "s16le")
    pcm = decode(before, *audio_args)
    assert pcm and pcm == decode(after, *audio_args), "返工不应移动或替换音轨"
    left, right = frame_hashes(before), frame_hashes(after)
    scores = [float(v) for v in re.findall(rb"All:([0-9.]+)", decode(
        before, "-i", after, "-filter_complex", "[0:v][1:v]ssim=stats_file=-[s]", "-map", "[s]", "-f", "null"))]
    assert len(left) == len(right) == len(scores) == 682
    assert detail["params"]["fps"] == 16
    rows = []
    end = 0
    for shot in detail["timeline"]["shots"]:
        seq = shot["seq"]
        start = round(shot["start_ms"] * 16 / 1000)
        assert start == end
        end = round((shot["start_ms"] + shot["duration_ms"]) * 16 / 1000)
        changed = sum(left[i] != right[i] for i in range(start, end))
        minimum = min(scores[start:end])
        if seq in replaced:
            assert changed, f"第 {seq} 镜交付画面没有变化"
        else:
            # 本样例两版均重新压制，允许切点附近轻微量化差异。该下限只用来检测误换片和错位。
            assert minimum >= .99, (seq, minimum)
        rows.append({"seq": seq, "start": start, "end": end, "changed": changed,
                     "min_ssim": minimum, "replaced": seq in replaced})
    assert end == len(right)
    return {"pcm_sha256": digest(pcm), "frames": len(right), "shots": rows}


RAIN_USED = {"06a", "07b", "08a", "08b", "08c", "10c"}


def check_cost_report(c, read, click, wait, choose, path, *, used, count, total, jobs=None):
    """重复导入同一回执，仅关联核对过的作业。单版本样例要求每镜恰有一个导入作业。"""
    for expected in (f"新增 {count} 条", f"复用 {count} 条"):
        choose("#pcost-file", path)
        click("#pcost-confirm")
        wait(f"q('#pcost-status').textContent.includes('{expected}')", "确认回执")
        assert c.eval("q('[data-pcost-total]')?.textContent") == total, "确切生成总金额"
    data = read()
    rows = [r for r in data["rows"] if r["source"] == "external"]
    assert len(rows) == count
    if jobs is None:
        jobs = {i["shot_id"]: i["job_id"] for i in data["imports"]}
        assert len(jobs) == len(data["imports"])
        jobs = {r["shot_id"]: jobs[r["shot_id"]] for r in rows}
    assert {r["shot_id"] for r in rows} == set(jobs)
    for row in rows:
        rid = row["receipt_id"]
        job = jobs[row["shot_id"]] if row["take"] in used else 0
        c.eval(f"""(()=>{{let el=q('[data-pcost-link="{rid}"]');el.value='{job}';
                  el.dispatchEvent(new Event('change',{{bubbles:true}}))}})()""")
        click(f'[data-pcost-save="{rid}"]')
        wait("q('#pcost-status').textContent.includes('素材关联已更新')", "保存采用关系")
    data = read()
    assert data["summary"]["outcomes"] == {"used": len(used), "unused": count - len(used)}
    assert c.eval("qa('[data-pcost-state=used]').length") == len(used)
    return data
