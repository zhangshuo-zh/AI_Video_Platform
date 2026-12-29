"""Ubuntu Actions 媒体环境。缓存只存下载包，安装始终由 APT 根据当前索引决定。"""

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import unquote


def sources():
    # 新版 runner 提供 Ubuntu 专用 DEB822 源。仅刷新和使用这一套索引。
    ubuntu = Path("/etc/apt/sources.list.d/ubuntu.sources")
    if ubuntu.is_file() and ubuntu.stat().st_size:
        return ["-o", f"Dir::Etc::sourcelist={ubuntu}", "-o", "Dir::Etc::sourceparts=-"]
    return []


def output(*args):
    return subprocess.check_output(args, text=True, timeout=45)


def ready(*args, pattern=r"\S"):
    if not shutil.which(args[0]):
        return False
    try:
        result = output(*args)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return False
    return re.search(pattern, result, re.M) is not None


def missing(display):
    packages = []
    if not (
        ready("ffmpeg", "-hide_banner", "-filters", pattern=r"^\s*[TSC.]{0,4}\s+subtitles\s")
        and ready("ffprobe", "-version")
    ):
        packages.append("ffmpeg")
    if not ready("fc-list", ":lang=zh", "family"):
        packages.extend(["fontconfig", "fonts-noto-cjk"])
    if display:
        if not (shutil.which("xvfb-run") and shutil.which("Xvfb")):
            packages.append("xvfb")
        if not shutil.which("xauth"):
            packages.append("xauth")
    return packages


def retry_download(*args, seconds):
    # 只重试索引和下载。遇到慢速但未断流的镜像也有总时限。
    for attempt in (1, 2):
        try:
            subprocess.run(
                [
                    "sudo",
                    "timeout",
                    "-k",
                    "10",
                    str(seconds),
                    "apt-get",
                    "-o",
                    "Acquire::Retries=1",
                    "-o",
                    "Acquire::http::Timeout=15",
                    "-o",
                    "Acquire::https::Timeout=15",
                    *args,
                ],
                check=True,
            )
            return
        except subprocess.CalledProcessError as exc:
            if attempt == 2 or exc.returncode not in (100, 124, 137):
                raise
            print(
                f"APT 下载阶段退出 {exc.returncode}，保留已下载的包，3 秒后再试一次",
                flush=True,
            )
            time.sleep(3)


def candidate_hashes(names):
    # 只接受本次由 APT 解析出的文件名及当前软件源提供的 SHA256。
    packages = sorted({n.split("_", 1)[0] for n in names})
    if not packages:
        return {}
    paragraphs = output("apt-cache", *sources(), "show", *packages).split("\n\n")
    result = {}
    for paragraph in paragraphs:
        fields = dict(re.findall(r"^(Package|Architecture|Version|SHA256): (\S+)$", paragraph, re.M))
        if len(fields) == 4 and re.fullmatch("[a-f0-9]{64}", fields["SHA256"]):
            key = "{Package}_{Version}_{Architecture}.deb".format(**fields)
            result[key] = fields["SHA256"]
    return result


def restore(cache, archives, plan):
    names = set()
    for line in plan.splitlines():
        row = line.split()
        if (
            len(row) == 4
            and row[0].startswith("'")
            and re.fullmatch(r"[a-z0-9][a-z0-9+.-]*_[A-Za-z0-9+.~:%-]+_[a-z0-9-]+\.deb", row[1])
        ):
            names.add(row[1])
    found = [n for n in names if (cache / n).is_file() and not (cache / n).is_symlink()]
    digests = candidate_hashes(found)
    hits = 0
    for name in sorted(found):
        src = cache / name
        dst = archives / name
        if src.stat().st_size > 256 * 1024**2:
            continue
        shutil.copyfile(src, dst)
        with dst.open("rb") as stream:
            actual = hashlib.file_digest(stream, "sha256").hexdigest()
        if actual != digests.get(unquote(name)):
            dst.unlink()
            continue
        hits += 1
    return hits


def install(packages, cache):
    print("缺少组件", *packages, flush=True)
    retry_download(*sources(), "-o", "APT::Update::Error-Mode=any", "update", "-qq", seconds=60)
    # APT 会把 partial 子目录交给 _apt。私有下载区放在一次性 runner 的 /tmp，
    # 不放入 Actions 缓存，也不以 root 身份递归删除。
    archives = Path(tempfile.mkdtemp(prefix="apt-media-", dir="/tmp"))
    archives.chmod(0o755)
    (archives / "partial").mkdir()
    opts = [*sources(), "-o", f"Dir::Cache::archives={archives}/", "--no-install-recommends", "-y"]
    hits = 0
    if cache.is_dir() and cache.resolve() == cache and not cache.is_symlink():
        try:
            plan = output(
                "sudo", "apt-get", *opts, "--print-uris", "--download-only", "install", *packages
            )
            hits = restore(cache, archives, plan)
        except (OSError, subprocess.SubprocessError) as exc:
            print("::warning::跳过安装包缓存", type(exc).__name__)
            # 可能只有部分文件写入过，全部交由 APT 重新取回。
            for file in archives.glob("*.deb"):
                file.unlink()
    print(f"已核验并复用 {hits} 个安装包", flush=True)
    retry_download(*opts, "--download-only", "install", *packages, seconds=100)
    if os.environ["GITHUB_JOB"] == "backend":
        try:
            cache.mkdir(exist_ok=True)
            if cache.resolve() != cache or cache.is_symlink():
                raise RuntimeError("缓存路径不安全")
            for file in archives.glob("*.deb"):
                dest = cache / file.name
                if not dest.exists() and not dest.is_symlink():
                    with file.open("rb") as src, dest.open("xb") as out:
                        shutil.copyfileobj(src, out)
        except (OSError, RuntimeError) as exc:
            print("::warning::安装包缓存写入失败，使用已下载的包继续安装", type(exc).__name__)
    # 不在 dpkg 写入阶段做进程级重试或强制超时。
    subprocess.run(["sudo", "apt-get", *opts, "--no-download", "install", *packages], check=True)


def main():
    if os.getenv("GITHUB_ACTIONS") != "true" or os.getenv("RUNNER_OS") != "Linux":
        raise SystemExit("仅在 GitHub Linux runner 上准备媒体环境")
    display = os.environ["GITHUB_JOB"] in {"pipeline", "writing", "review", "desktop"}
    packages = missing(display)
    if packages:
        install(packages, Path(os.environ["RUNNER_TEMP"]) / "avp-media-debs")
        failed = missing(display)
        if failed:
            raise SystemExit(f"媒体能力验证失败 {failed}")
    else:
        print("媒体环境已就绪，跳过 APT")
    print(output("ffmpeg", "-version").splitlines()[0])


if __name__ == "__main__":
    main()
