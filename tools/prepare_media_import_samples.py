"""用本机十镜素材和修订包生成 media_import_benchmark.py 的 260 个固定样本。"""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encode(source, target, width, height, *, grain=False):
    filters = f"scale={width}:{height}:flags=bicubic,setsar=1"
    if grain:
        filters += ",noise=alls=6:allf=t:all_seed=23619"
    # 固定时长、噪声种子、GOP 和编码线程，保持与首轮 FFmpeg 样本同一配方。
    # fmt: off
    command = [
        "ffmpeg", "-v", "error", "-nostdin", "-stream_loop", "-1", "-i", str(source),
        "-t", "8" if grain else "4", "-an", "-vf", filters, "-c:v", "libx264",
        "-profile:v", "high", "-pix_fmt", "yuv420p", "-preset", "veryfast",
        "-threads", "4", "-crf", "17" if grain else "24", "-g", "32",
        "-maxrate", "102M" if grain else "11M", "-bufsize", "8M" if grain else "4M",
        "-movflags", "+faststart", str(target),
    ]
    # fmt: on
    subprocess.run(command, check=True)
    print(target.name, target.stat().st_size, flush=True)


def metainfo(path):
    probe = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=codec_name,width,height,duration,nb_frames",
            "-of",
            "json",
            str(path),
        ]
    )
    info = json.loads(probe)["streams"][0]
    assert info["codec_name"] == "h264", path
    return {**info, "size": path.stat().st_size, "hash": digest(path)}


def variants(folder, source, count, size=None):
    """追加 MP4 free 盒。保持视频流不变，仅改变逻辑字节数和每镜标识。"""
    folder.mkdir()
    info = metainfo(source)
    extra = 32 if size is None else size - info["size"]
    if extra < 16:
        raise ValueError(f"{source} 无法放入 {size} 字节的测试档，请核对输入素材")
    entries = {}
    for i in range(1, count + 1):
        path = folder / f"Shot{i:03}.mp4"
        with source.open("rb") as original, path.open("xb") as stream:
            shutil.copyfileobj(original, stream)
            stream.write(extra.to_bytes(4, "big") + b"free" + i.to_bytes(8, "big"))
            stream.truncate(info["size"] + extra)
        entries[i] = {
            **info,
            "size": path.stat().st_size,
            "hash": digest(path),
            "base_hash": info["hash"],
        }
    assert metainfo(folder / "Shot001.mp4") == {
        k: v for k, v in entries[1].items() if k != "base_hash"
    }
    print(folder.name, count, entries[1]["size"], flush=True)
    return entries


def prepare(source, rework, output, proof, templates=None):
    from long_review_browser_check import materialize

    history = json.loads(proof.read_text(encoding="utf-8-sig")) if proof else None
    if proof and (not isinstance(history, list) or len(history) != 100):
        raise ValueError("--proof 需要百镜长片实测的 proof.json")
    # 固定噪声种子不能保证多线程编码逐字节相同。复跑用原编码母片和整份清单。
    expected_manifest = (
        (templates / "样本.json").read_text(encoding="utf-8") if templates else None
    )
    output.mkdir(exist_ok=False, parents=True)
    origin = source / "media/06.mp4"

    def base_video(name, width, height, *, grain=False):
        path = output / name
        if templates:
            shutil.copyfile(templates / name, path)
        else:
            encode(origin, path, width, height, grain=grain)
        return path

    index = {}
    for height, width in [(720, 1280), (1080, 1920), (2160, 3840)]:
        path = base_video(f"{height}.mp4", width, height)
        label = f"{height}p-8"
        count = 100 if height == 1080 else 12
        index[label] = variants(output / label, path, count, 8 << 20)
        if height == 1080:
            for size in (1, 32, 128):
                label = f"1080p-{size}"
                index[label] = variants(output / label, path, 4, size << 20)
    high = base_video("high.mp4", 3840, 2160, grain=True)
    index["高码流"] = variants(output / "高码流", high, 4)

    rows = materialize(source, rework, 100, output)
    for stage in ("初剪", "修订"):
        index[stage] = {}
        for row in rows:
            if stage not in row["media"]:
                continue
            seq = row["seq"]
            data = row["media"][stage]
            if history is not None:
                expected = history[seq - 1]["media"][stage]["sha256"]
                assert data["sha256"] == expected, (stage, seq, "与历史样本摘要不符")
            index[stage][seq] = {
                "size": (output / stage / data["file"]).stat().st_size,
                "hash": data["sha256"],
                "duration": row["duration"],
            }
    if history is not None:
        print("与历史实测全部 120 个文件的 SHA-256 一致")
    for label, entries in index.items():
        assert len({x["hash"] for x in entries.values()}) == len(entries), label
    assert sum(map(len, index.values())) == 260
    manifest = output / "样本.json"
    payload = json.dumps(index, indent=2, ensure_ascii=False)
    if expected_manifest is not None and json.loads(payload) != json.loads(
        expected_manifest
    ):
        raise ValueError("样本与原始清单不一致，请核对母片、十镜来源和修订包")
    manifest.write_text(payload, encoding="utf-8")
    print("已生成 260 个样本", manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--source", type=Path, required=True, help="含 source 和 media 的十镜目录"
    )
    parser.add_argument(
        "--rework", type=Path, required=True, help="含第六、十镜修订视频的交付 ZIP"
    )
    parser.add_argument("--output", type=Path, required=True, help="尚不存在的样本目录")
    parser.add_argument(
        "--templates",
        type=Path,
        help="复用原样本目录中的 720、1080、2160、high.mp4 并核验样本.json",
    )
    parser.add_argument(
        "--proof", type=Path, help="可选的百镜实测 proof.json，核对初剪和修订摘要"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("必须开启断言")
    if args.output.exists() or args.output.is_symlink():
        parser.error("--output 已存在，请指定新目录")
    if not args.source.is_dir() or not args.rework.is_file():
        parser.error("请核对 --source 目录和 --rework 交付包路径")
    prepare(args.source, args.rework, args.output, args.proof, args.templates)
