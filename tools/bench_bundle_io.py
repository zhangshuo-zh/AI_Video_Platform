"""用合成媒体验证真实 ZIP 写入函数的内存和内容完整性。独立进程运行。"""
import argparse
import hashlib
import resource
import sys
import tempfile
import time
import tracemalloc
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app/backend"))
from composition.exporter import write_media


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mib", type=int, default=32)
    args = parser.parse_args()
    if args.mib <= 0:
        parser.error("mib must be positive")
    scale = 1024**2 if sys.platform == "darwin" else 1024
    with tempfile.TemporaryDirectory() as folder:
        src = Path(folder) / "synthetic.mp4"
        with src.open("wb") as f:
            f.truncate(args.mib * 1024**2)
        target = src.with_suffix(".zip")
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        tracemalloc.start()
        start = time.perf_counter()
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            write_media(zf, src, src.name)
        elapsed = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1] / 1024**2
        tracemalloc.stop()
        delta = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) / scale
        with zipfile.ZipFile(target) as zf, zf.open(src.name) as archived, src.open("rb") as original:
            assert zf.getinfo(src.name).compress_type == zipfile.ZIP_STORED
            assert hashlib.file_digest(archived, "sha256").digest() == hashlib.file_digest(original, "sha256").digest()
        print(f"{args.mib} MiB, write={elapsed:.3f}s, Python peak={peak:.2f} MiB, RSS high-water delta={delta:.2f} MiB")
        assert delta < 128 and peak < 128


if __name__ == "__main__":
    main()
