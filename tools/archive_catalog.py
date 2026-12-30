"""Index local evidence, preserving originals. Optional private APFS media archive."""
import argparse
import ctypes
import gzip
import hashlib
import html
import json
import os
from pathlib import Path
import posixpath
import re
import stat
import sys
import subprocess
from urllib.parse import unquote, urlsplit

ROOTS = ("deliverables", ".out")
MEDIA = set(".zip .mp4 .mov .mkv .wav .m4a .mp3 .jpg .jpeg .png .webp .svg .glb .srt .safetensors".split())
REPORTS = set(".html .htm .md .css .csv .txt .woff .woff2 .pdf".split())
LINK = re.compile(r"""(?:\b(?:src|href|poster)\s*=\s*["']([^"']{1,4096})["']|(?:\]\(|url\()\s*["']?([^)"'\n]{1,4096})["']?\s*\))""", re.I)
DIRECT = re.compile(r"""(?<![\w.-])((?:deliverables|\.out)/[^\s"'<>）)\x60】。，；]{1,1024})""")


def sha(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("归档文件类型变化")
        return hashlib.file_digest(f, "sha256").hexdigest()


def targets(source, text, root):
    def links():
        for match in LINK.finditer(text):
            yield (match[1] or match[2]).strip()
        for match in re.finditer(r"""\bsrcset\s*=\s*["']([^"']{1,16384})["']""", text, re.I):
            for entry in match[1].split(","):
                if entry.strip():
                    yield entry.split()[0]
    for raw in links():
        try:
            url = urlsplit(html.unescape(raw))
        except ValueError:
            continue
        if url.scheme not in ("", "file") or url.netloc or not url.path:
            continue
        path = unquote(url.path)
        if path.startswith(str(root) + "/"):
            path = path[len(str(root)) + 1:]
        elif path.startswith("/"):
            path = path[1:]
        else:
            path = posixpath.join(posixpath.dirname(source), path)
        yield posixpath.normpath(path)
    if "deliverables/" not in text and ".out/" not in text:
        return
    for match in DIRECT.finditer(text):
        yield posixpath.normpath(unquote(match[1].split("?")[0].split("#")[0]))


def clone(source, target):
    if sys.platform != "darwin":
        raise RuntimeError("归档副本需要 macOS APFS")
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lib = ctypes.CDLL(None, use_errno=True)
    if lib.clonefile(os.fsencode(source), os.fsencode(target), 1):
        raise OSError(ctypes.get_errno(), "APFS 克隆失败")
    if target.is_symlink() or os.path.samefile(source, target):
        raise ValueError("归档副本不独立")


def fail(error):
    raise error


def listing(root):
    files = {}
    protected = set()
    for name in ROOTS:
        base = root / name
        if base.resolve() != base or not base.is_dir():
            raise ValueError("源目录缺失或为链接")
        for folder, dirs, names in os.walk(base, onerror=fail):
            parent = Path(folder)
            for k in dirs + names:
                p = parent / k
                s = p.lstat()
                key = p.relative_to(root).as_posix()
                if k in ("KEEP", ".KEEP", "KEEP_TMP", ".git") or not (
                        stat.S_ISREG(s.st_mode) or stat.S_ISDIR(s.st_mode)):
                    protected.add("/".join(key.split("/")[:2]))
                if not stat.S_ISDIR(s.st_mode):
                    files[key] = (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns, s.st_mode)
    return files, protected


def build(root, dest, copy=False):
    if (root.resolve() != root or dest.resolve() != dest or dest.is_relative_to(root)
            or dest.parent.stat().st_uid != os.getuid() or dest.parent.stat().st_mode & 0o077):
        raise ValueError("归档需在项目外、本人私有且无链接的目录中新建")
    if not (root / ".git").exists():
        raise ValueError("需要项目工作树")
    files, protected = listing(root)
    dest.mkdir(mode=0o700)
    record, edges = {}, set()

    def scan(key):
        p = root / key
        if p.suffix.lower() not in (".md", ".html", ".htm", ".css", ".py", ".js", ".json", ".mjs"):
            return
        if p.stat().st_size > 64 * 1024**2:
            return
        text = p.read_text(encoding="utf-8", errors="replace")
        if not any(k in text for k in ("deliverables/", ".out/", "src", "href", "](", "url(", "poster", "HREF", "SRC")):
            return
        for target in targets(key, text, root):
            if target.startswith(("deliverables/", ".out/")):
                edges.add((key, target))

    for key, info in files.items():
        p = root / key
        group = "/".join(key.split("/")[:2])
        ext = p.suffix.lower()
        if not stat.S_ISREG(info[-1]):
            record[key] = {"kind": "link-or-special", "copy": False}
            continue
        if p.resolve() != p:
            raise ValueError("源路径漂移")
        digest = sha(p)
        kind = "media" if ext in MEDIA else "report" if ext in REPORTS else "support"
        archive = (copy and key.startswith("deliverables/") and group not in protected
                   and kind != "support" and not any(i.startswith(".") for i in Path(key).parts))
        if archive:
            q = dest / key
            clone(p, q)
            if sha(q) != digest:
                raise ValueError("归档摘要不一致")
        record[key] = {"sha256": digest, "size": info[2], "kind": kind, "copy": archive}
        if ".git" not in p.parts:
            scan(key)
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=root)
    for raw in paths.split(b"\0"):
        if raw:
            key = os.fsdecode(raw)
            p = root / key
            if p.resolve() == p and p.is_file():
                scan(key)
    if listing(root) != (files, protected):
        raise ValueError("源数据有变动，请保留现场重新核实")
    for _, target in edges:
        if target in record:
            record[target]["referenced"] = True
    result = {"policy": "retain-all", "protected_groups": sorted(protected), "files": record,
              "references": sorted(edges)}
    manifest = dest / "catalog.json.gz"
    with gzip.open(manifest, "xt", encoding="utf-8") as out:
        json.dump(result, out, ensure_ascii=False)
    with (dest / "COMPLETE").open("x", encoding="ascii") as done:
        done.write(sha(manifest) + "\n")
    print("原位保护", len(record), "克隆", sum(i["copy"] for i in record.values()),
          "引用边", len(edges), "命中文件", sum("referenced" in i for i in record.values()))


def verify(root, dest):
    manifest = dest / "catalog.json.gz"
    if (dest.resolve() != dest or dest.stat().st_uid != os.getuid() or dest.stat().st_mode & 0o077
            or manifest.is_symlink() or (dest / "COMPLETE").is_symlink()
            or (dest / "COMPLETE").read_text().strip() != sha(manifest)):
        raise ValueError("归档未完成或清单变化")
    with gzip.open(manifest, "rt", encoding="utf-8") as f:
        catalog = json.load(f)
    files, protected = listing(root)
    if (catalog["policy"] != "retain-all" or set(files) != catalog["files"].keys()
            or sorted(protected) != catalog["protected_groups"]):
        raise ValueError("原位范围已变化")
    for key, info in files.items():
        rec = catalog["files"][key]
        if not stat.S_ISREG(info[-1]):
            if rec["kind"] != "link-or-special":
                raise ValueError("源文件类型变化")
            continue
        p = root / key
        if p.resolve() != p or sha(p) != rec.get("sha256"):
            raise ValueError("原件已变化")
        if rec["copy"]:
            q = dest / key
            if q.resolve() != q or q.samefile(p) or sha(q) != rec["sha256"]:
                raise ValueError("副本异常")
    if listing(root) != (files, protected):
        raise ValueError("复验期间源数据变化")
    print("原件与归档校验通过", len(files))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("dest", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--verify", action="store_true")
    modes.add_argument("--clone", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    if args.verify:
        verify(args.root.absolute(), args.dest.absolute())
    else:
        build(args.root.absolute(), args.dest.absolute(), args.clone)
