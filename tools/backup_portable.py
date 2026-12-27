"""一次性离线导出和回读。只生成分卷密文，传输单独授权；定时服务不调用本模块。"""
from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

if __package__:
    from . import backup_vault as v
else:
    import backup_vault as v


def _tar_member(info):
    if not (info.isfile() or info.isdir()):
        raise v.Failure("不接受特殊文件")
    info.uid = info.gid = 0
    info.uname = info.gname = ""
    return info


def seal(folder, key, output):
    """age 标准流封装整个 tar，目录和文件名都在加密范围内。"""
    if "site_sha256" not in v.site.backup.verify(folder)["manifest"]:
        raise v.Failure("仅支持已经核验的整站套件")
    names = {"platform.db", "manifest.json", "payload.jsonl", "site", *v.site.backup._layout()}
    if any(p.name not in names for p in folder.iterdir()):
        raise v.Failure("套件根目录有额外内容，停止导出")
    recipient = subprocess.check_output([v.executable("age-keygen"), "-y", v.restricted(key)],
                                        env=v.environment(), stderr=subprocess.DEVNULL, timeout=30)
    with output.open("xb") as fh, subprocess.Popen(
        [v.executable("age"), "-r", recipient.strip().decode("ascii")], env=v.environment(),
        stdin=subprocess.PIPE, stdout=fh, stderr=subprocess.DEVNULL,
    ) as proc:
        assert proc.stdin is not None
        with proc.stdin, tarfile.open(fileobj=proc.stdin, mode="w|", bufsize=1024**2) as archive:
            for p in sorted(folder.iterdir()):
                archive.add(p, arcname=p.name, filter=_tar_member)
        if proc.wait(timeout=60):
            raise v.Failure("加密失败，禁止发布")


def split(source, target, size):
    if size < 1:
        raise ValueError("分卷大小无效")
    target.mkdir(mode=0o700)
    records = []
    with source.open("rb") as stream:
        while block := stream.read(size):
            name = f"site.tar.age.{len(records)+1:05d}"
            with (target / name).open("xb") as f:
                f.write(block)
            records.append({"name": name, "size": len(block), "sha256": hashlib.sha256(block).hexdigest()})
    if not records:
        raise v.Failure("没有生成密文")
    return records


def join(parts, records, target):
    digest = hashlib.sha256()
    if not records:
        raise v.Failure("缺少分卷清单")
    if parts.is_symlink() or {p.name for p in parts.glob("site.tar.age.*")} != {r["name"] for r in records}:
        raise v.Failure("分卷目录存在链接、缺卷或多余卷")
    with target.open("xb") as out:
        for n, row in enumerate(records, 1):
            if row["name"] != f"site.tar.age.{n:05d}":
                raise v.Failure("密文分卷顺序错误")
            part = parts / row["name"]
            if part.is_symlink() or not part.is_file() or part.stat().st_size != row["size"]:
                raise v.Failure("密文分卷缺失或尺寸不符")
            checksum = hashlib.sha256()
            with part.open("rb") as f:
                for chunk in iter(lambda: f.read(1024**2), b""):
                    checksum.update(chunk)
                    digest.update(chunk)
                    out.write(chunk)
            if checksum.hexdigest() != row["sha256"]:
                raise v.Failure("密文分卷摘要不符")
    return digest.hexdigest()


def extract(cipher, key, target, digest):
    # 先等 age 验完结尾，再解包。解密结果只留在本次新建的私有目录。
    raw = target.parent / "site.tar"
    with raw.open("xb") as out:
        code = subprocess.run([v.executable("age"), "-d", "-i", v.restricted(key), cipher],
                              stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.DEVNULL,
                              env=v.environment(), timeout=3600).returncode
    if code:
        raise v.Failure("密文解密或完整性校验失败")
    target.mkdir(mode=0o700)
    with tarfile.open(raw, mode="r:") as archive:
        for entry in archive:
            path = Path(entry.name)
            if (path.is_absolute() or not path.parts or ".." in path.parts
                    or not (entry.isdir() or entry.isfile())):
                raise v.Failure("归档目录越界、链接或特殊文件")
            final = target / path
            if entry.isdir():
                final.mkdir(mode=0o700)
            else:
                with final.open("xb") as f, archive.extractfile(entry) as content:
                    shutil.copyfileobj(content, f, 1024**2)
                final.chmod(entry.mode & 0o777)
    if v.site.payload.sha256(target / "manifest.json") != digest:
        raise v.Failure("回读清单摘要不匹配")
    if "site_sha256" not in v.site.backup.verify(target)["manifest"]:
        raise v.Failure("回读套件缺少程序")


def export(vault, target: Path, size: int, *, init_key=False):
    item = v.read_json(vault.base / "state.json")["backup"]["success"]
    target = target.absolute()
    if target.exists() or target.is_symlink() or not 1 <= size <= 128:
        raise v.Failure("请选择空白新目录和 1–128 MiB 分卷")
    if target.parent.resolve() != target.parent or not target.parent.is_dir():
        raise v.Failure("导出父目录应已存在且不包含链接")
    v.preflight(v.private(vault.scratch), 5 * item["bytes"] + v.GIB)
    key = v.identity(create=init_key)
    with tempfile.TemporaryDirectory(dir=vault.scratch) as tmp:
        work = Path(tmp)
        cipher = work / "site.tar.age"
        with vault.restored(item) as folder:
            seal(folder, key, cipher)
        extract(cipher, key, work / "check", item["sha256"])
        publish = work / "export"
        publish.mkdir(mode=0o700)
        parts = split(cipher, publish / "ciphertext", size * 1024**2)
        info = {"snapshot": item["id"], "manifest_sha256": item["sha256"],
                "archive_sha256": v.site.payload.sha256(cipher), "parts": parts}
        v.write_json(publish / "local.json", info)
        publish.rename(target)
        print(f"导出并解密回读通过，{len(parts)} 卷，仅可传输 ciphertext 内的有序密文。")


def verify(vault, parts: Path, receipt: Path, drill: bool):
    # CLI 支持相对回执路径。保留路径分量，让 restricted 逐项拒绝链接和路径漂移。
    info = v.read_json(receipt.absolute())
    v.preflight(v.private(vault.scratch), 9 * sum(r["size"] for r in info["parts"]) + v.GIB)
    with tempfile.TemporaryDirectory(dir=vault.scratch) as tmp:
        work = Path(tmp)
        cipher = work / "site.tar.age"
        if join(parts, info["parts"], cipher) != info["archive_sha256"]:
            raise v.Failure("拼接密文摘要不一致")
        extract(cipher, v.KEYS / "drive.agekey", work / "readback", info["manifest_sha256"])
        print(f"分卷、整包、解密、整站清单全部通过，{len(info['parts'])} 卷。", flush=True)
        if drill:
            v.site.drill(work / "readback", scratch=vault.scratch)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("export")
    make.add_argument("destination", type=Path)
    make.add_argument("--mib", type=int, default=48)
    make.add_argument("--init-key", action="store_true", help="仅首次部署时生成异地密钥")
    check = commands.add_parser("verify")
    check.add_argument("parts", type=Path)
    check.add_argument("receipt", type=Path)
    check.add_argument("--drill", action="store_true")
    args = parser.parse_args()
    vault = v.Vault()
    with vault.lock():
        if args.command == "export":
            export(vault, args.destination, args.mib, init_key=args.init_key)
        else:
            verify(vault, args.parts, args.receipt, args.drill)


if __name__ == "__main__":
    main()
