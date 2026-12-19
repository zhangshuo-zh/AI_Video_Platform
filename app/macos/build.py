"""Build and verify the native launcher using Apple's local command-line tools."""

from __future__ import annotations

import argparse
from hashlib import sha256
import os
from pathlib import Path
import platform
import plistlib
import subprocess
import sys
import tempfile

SOURCE = Path(__file__).resolve().parent
SCRIPT = SOURCE.parent / "run.sh"
DEFAULT = Path.home() / "Applications" / "AI 视频生产平台.app"


def run(*args):
    subprocess.run(args, check=True)


def compile_swift(target, cache, testing=False):
    sources = [SOURCE / "LauncherModel.swift", SOURCE / "Launcher.swift"]
    if testing:
        sources.extend(["-D", "LAUNCHER_TEST", SOURCE / "tests/PanelSmoke.swift"])
    run(
        "/usr/bin/xcrun",
        "swiftc",
        "-parse-as-library",
        "-target",
        f"{platform.machine()}-apple-macosx13.0",
        "-module-cache-path",
        cache,
        *sources,
        "-o",
        target,
    )


def build(destination, port, lan):
    if sys.platform != "darwin":
        raise SystemExit("请在装有 Command Line Tools 的 Mac 上构建启动器。")
    if destination.suffix != ".app" or destination.is_symlink():
        raise SystemExit("请指定普通 .app 目标，不能覆盖替身或链接。")
    if not os.access(SCRIPT, os.X_OK):
        raise SystemExit("请检查 app/run.sh 是否可执行。")
    bundle_id = (
        "local.fastvideo.launcher." + sha256(os.fsencode(SCRIPT)).hexdigest()[:16]
    )
    if destination.exists():
        existing = destination / "Contents/Info.plist"
        if (
            not existing.is_file()
            or plistlib.loads(existing.read_bytes()).get("CFBundleIdentifier")
            != bundle_id
        ):
            raise SystemExit("该位置已有其他应用。请指定空闲的 .app 路径。")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        dir=destination.parent, prefix=".launcher-"
    ) as tmp:
        root = Path(tmp)
        product = root / destination.name
        contents = product / "Contents"
        binary = contents / "MacOS/PlatformLauncher"
        binary.parent.mkdir(parents=True)
        resources = contents / "Resources"
        resources.mkdir()
        info = dict(
            CFBundleIdentifier=bundle_id,
            CFBundleName="AI 视频生产平台",
            CFBundleExecutable=binary.name,
            CFBundlePackageType="APPL",
            CFBundleIconFile="Platform.icns",
            CFBundleDevelopmentRegion="zh_CN",
            CFBundleShortVersionString="1.0",
            CFBundleVersion="1",
            NSHighResolutionCapable=True,
            LSMinimumSystemVersion="13.0",
            PlatformScript=str(SCRIPT),
            PlatformPort=port,
            PlatformLAN=lan,
        )
        (contents / "Info.plist").write_bytes(plistlib.dumps(info))
        cache = root / "swift-cache"
        compile_swift(binary, cache)
        icons = root / "Platform.iconset"
        icons.mkdir()
        run(
            "/usr/bin/xcrun",
            "swift",
            "-module-cache-path",
            cache,
            SOURCE / "Icon.swift",
            icons,
        )
        run("/usr/bin/iconutil", "-c", "icns", "-o", resources / "Platform.icns", icons)
        run("/usr/bin/plutil", "-lint", contents / "Info.plist")
        run("/usr/bin/codesign", "--force", "--sign", "-", "--timestamp=none", product)
        run("/usr/bin/codesign", "--verify", "--strict", product)
        old = root / "previous.app"
        if destination.exists():
            destination.rename(old)
        try:
            product.rename(destination)
        except BaseException:
            if old.exists():
                old.rename(destination)
            raise
    print(destination)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT, help="目标 .app 路径")
    parser.add_argument("--lan", action="store_true", help="初次打开时允许局域网访问")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    if not 0 < args.port < 65536:
        parser.error("端口必须为 1 到 65535 的整数")
    build(args.dest.expanduser().absolute(), args.port, args.lan)


if __name__ == "__main__":
    main()
