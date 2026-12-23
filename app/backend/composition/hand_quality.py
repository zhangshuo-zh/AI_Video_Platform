"""Project hand QC. Separate measured evidence from the user's issue description."""

from __future__ import annotations
import base64
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from PIL import Image
import access
import media_upload
from prop_motion import joint_runtime
from repositories import hand_samples
from prop_motion import landmark_runtime

LIMIT = 6 * 1024**2
CODES = ("reversal", "wrist", "grip", "switch")


def _image(data, small=False):
    if not data or len(data) > (LIMIT // 3 if small else LIMIT):
        raise ValueError("全图与参考分别限 6 MiB，局部图限 2 MiB")
    try:
        with Image.open(BytesIO(data)) as im:
            if (
                im.format != "PNG"
                or getattr(im, "is_animated", False)
                or min(im.size) < (32 if small else 256)
                or im.width * im.height > (1200000 if small else 4200000)
                or max(im.size) > 3072
                or data[24] > 8
            ):
                raise ValueError(
                    "请选择不透明的 8 位静态 PNG，全图短边至少 256 像素，最多 420 万像素"
                )
            if (
                im.getexif().get(274, 1) != 1
                or im.convert("RGBA").getchannel("A").getextrema()[0] != 255
            ):
                raise ValueError("请先固定图片方向并移除透明区")
            return im.size
    except (OSError, Image.DecompressionBombError, IndexError, SyntaxError) as exc:
        raise ValueError("图片解码失败") from exc


def _read(upload, small=False):
    data = upload.file.read(LIMIT + 1)
    _image(data, small)
    return data


@contextmanager
def _workspace():
    if not joint_runtime.installed():
        raise ValueError("请配置持剑人姿态及手部跟踪环境")
    if not landmark_runtime.SLOT.acquire(blocking=False):
        raise ValueError("已有动作检查正在运行，请稍后重试")
    try:
        with TemporaryDirectory(prefix="fv-hand-qc-") as temp:
            folder = Path(temp)
            if shutil.disk_usage(folder).free < 900 * 1024**2:
                raise ValueError("临时目录需要 900 MiB 空间")
            yield folder
    finally:
        landmark_runtime.SLOT.release()


def _verified(folder, size, count):
    try:
        raw = (folder / "quality.json").read_bytes()
        if len(raw) > 2 * 1024**2:
            raise ValueError
        r = json.loads(raw)
        json.dumps(r, allow_nan=False)
        rows = r["rows"]
        if (
            r["engine"] != "hand-qc-1"
            or r["size"] != list(size)
            or len(rows) != count
            or not 1 <= count <= 121
        ):
            raise ValueError
        if (
            not isinstance(r["repairs"], dict)
            or r["cuts"] != sorted(set(r["cuts"]))
            or r["cuts"][0] != 0
            or r["cuts"][-1] >= count
        ):
            raise ValueError
        for group in rows:
            if not isinstance(group, list) or len(group) > 5:
                raise ValueError
            for hand in group:
                if (
                    hand["arm"] not in ("Left", "Right")
                    or hand["hand"] not in ("Left", "Right", None)
                    or not set(hand["issues"]) <= set(CODES)
                ):
                    raise ValueError
                if not all(0 <= v < d for v, d in zip(hand["center"], size, strict=True)):
                    raise ValueError
        counts = {
            code: sum(any(code in h["issues"] for h in group) for group in rows) for code in CODES
        }
        if r["counts"] != counts or r["unknown"] != sum(not g for g in rows):
            raise ValueError
        for key, change in r["repairs"].items():
            i = int(key)
            if not 0 <= i < count or str(i) != key or not any(h["issues"] for h in rows[i]):
                raise ValueError
            src = change["source"]
            if src == "reference":
                if not (folder / "reference.png").is_file():
                    raise ValueError
            elif (
                type(src) != int
                or src == i
                or not 0 <= src < count
                or abs(i - src) > 8
                or any(min(i, src) < c <= max(i, src) for c in r["cuts"])
            ):
                raise ValueError
            if (
                not change["after"]
                or len(change["after"]) != len(rows[i])
                or any(q["issues"] for q in change["after"])
            ):
                raise ValueError
            if not 0 < change["pixels"] <= size[0] * size[1] * 0.095:
                raise ValueError
        return r
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        AttributeError,
    ) as exc:
        raise ValueError("手部质检回执与输入不符") from exc


def _reference(folder, project, reference, reuse):
    if reference is not None and reuse is not None:
        raise ValueError("参考图与入库候选只能选择一项")
    data = None
    if reuse is not None:
        sample = hand_samples.get(project, reuse)
        if not sample or not sample["proposal"]:
            raise ValueError("项目内没有该修复候选")
        data = sample["proposal"]
    elif reference is not None:
        data = _read(reference)
    if data is not None:
        (folder / "reference.png").write_bytes(data)
    return data


def record(project, user, title, file, focus=None, reference=None, reuse=None):
    title = title.strip()
    if not 1 <= len(title) <= 100:
        raise ValueError("请填写 1 至 100 字的样本名称")
    with _workspace() as folder:
        source = _read(file)
        size = _image(source)
        (folder / "input.png").write_bytes(source)
        crop = _read(focus, True) if focus else None
        if crop:
            (folder / "focus.png").write_bytes(crop)
        ref = _reference(folder, project, reference, reuse)
        landmark_runtime.run(folder, [("anatomy_preview", [])])
        report = _verified(folder, size, 1)
        proposal = None
        if report["repairs"]:
            proposal = (folder / "proposal.png").read_bytes()
            if _image(proposal) != size:
                raise ValueError("局部候选尺寸已变化")
            _verify_mask(source, proposal, report["repairs"]["0"])
        report["hashes"] = {
            k: sha256(blob).hexdigest()
            for k, blob in (
                ("source", source),
                ("focus", crop),
                ("reference", ref),
                ("proposal", proposal),
            )
            if blob
        }
        digest = sha256(
            "".join(report["hashes"].get(k, "-") for k in ("source", "focus", "reference")).encode()
        ).hexdigest()
        if user is not None:
            access.ensure(user, project, "write")
        return hand_samples.add(
            project, user["id"] if user else None, title, digest, source, crop, proposal, report
        )


def _verify_mask(source, proposal, change):
    from PIL import ImageChops

    with Image.open(BytesIO(source)) as a, Image.open(BytesIO(proposal)) as b:
        diff = ImageChops.difference(a.convert("RGB"), b.convert("RGB"))
        mask = ImageChops.lighter(ImageChops.lighter(*diff.split()[:2]), diff.split()[2])
        x0, y0, x1, y1 = change["box"]
        bounds = mask.getbbox()
        if (
            not bounds
            or not (
                0 <= x0 <= bounds[0] < bounds[2] <= x1 <= a.width
                and 0 <= y0 <= bounds[1] < bounds[3] <= y1 <= a.height
            )
            or sum(mask.histogram()[1:]) != change["pixels"]
        ):
            raise ValueError("候选图改动超出回执范围")


def check_video(project, user, file, reference=None, reuse=None):
    with _workspace() as folder:
        digest = media_upload.save_upload(
            file, folder / "input.mp4", 32 * 1024**2, "短片最大 32 MiB"
        )
        _reference(folder, project, reference, reuse)
        landmark_runtime.run(folder, [("codec", ["decode"]), ("anatomy_preview", [])])
        m = json.loads((folder / "meta.json").read_text())
        report = _verified(folder, (m["width"], m["height"]), m["count"])
        if m["sha256"] != digest or report["fps"] != m["fps"]:
            raise ValueError("原片时基或摘要已变化")
        video = None
        if report["repairs"]:
            landmark_runtime.run(folder, [("codec", ["candidate"])])
            data = (folder / "fixed.mp4").read_bytes()
            if not 0 < len(data) <= 24 * 1024**2 or data[4:8] != b"ftyp":
                raise ValueError("预览输出过大或错误")
            encoded = folder / "encoded"
            encoded.mkdir()
            (folder / "fixed.mp4").rename(encoded / "input.mp4")
            landmark_runtime.run(encoded, [("codec", ["decode"]), ("anatomy_preview", ["verify"])])
            validation = json.loads((encoded / "validation.json").read_text())
            if set(validation) != set(report["repairs"]):
                raise ValueError("视频复核帧数不符")
            report["unconfirmed"] = [int(k) for k, v in validation.items() if v["ok"] is not True]
            if report["unconfirmed"]:
                report["repairs"] = {}
            else:
                video = base64.b64encode(data).decode("ascii")
        access.ensure(user, project, "write")
        return dict(report=report, video=video, digest=digest)
