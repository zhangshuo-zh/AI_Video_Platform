"""加密仓库的本地操作。只向全新临时目录恢复；调度器没有远端地址和网络凭据。"""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import tempfile

if __package__:
    from . import backup_patrol as patrol
else:
    import backup_patrol as patrol

site = patrol.site
DATA = site.BACKEND / "data"
DEFAULT = DATA / "backups/.automatic-v1"
KEYS = Path.home() / "Library/Application Support/FastVideoRecovery/keys"
TAG = "fastvideo-site-v2"
HEX = re.compile("[a-f0-9]{64}")
GIB = 1024**3


class Failure(RuntimeError):
    pass


def private(folder: Path):
    if folder.resolve() != folder or folder.is_symlink():
        raise Failure("私有目录存在链接或路径漂移")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = folder.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise Failure("目录必须仅当前用户可访问")
    return folder


def restricted(path: Path):
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
            or info.st_mode & 0o077 or info.st_size == 0 or path.resolve() != path):
        raise Failure("密钥或状态文件权限、归属或类型异常")
    return path


def write_json(path: Path, record):
    """同目录替换，落盘前不改变上次有效状态。"""
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write((json.dumps(record, ensure_ascii=False, indent=2) + "\n").encode())
            f.flush()
            os.fsync(f.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def read_json(path: Path):
    return json.loads(restricted(path).read_bytes())


def environment():
    # 绝不传入进程里的 RESTIC_*、代理、平台主密钥和远端服务令牌。
    return {"PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "HOME": str(Path.home()), "GOMAXPROCS": "2", "LANG": "en_US.UTF-8"}


def executable(name: str):
    program = shutil.which(name, path=environment()["PATH"])
    if not program:
        raise Failure(f"找不到 {name}")
    return program


def identity(*, create=False):
    """手工异地导出专用。仅初始化时调用，密钥遗失不得静默换钥。"""
    key = private(KEYS) / "drive.agekey"
    if not create and not key.exists():
        raise Failure("找不到异地密钥，请先找回原件。仅首次部署可用 --init-key")
    if create:
        if key.exists() or key.is_symlink():
            raise Failure("已有异地密钥，拒绝重复创建")
        subprocess.run([executable("age-keygen"), "-o", key], env=environment(),
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
    return restricted(key)


def preflight(folder: Path, needed: int):
    if shutil.disk_usage(folder).free < needed + 12 * GIB:
        raise Failure("剩余空间不足，已保留 12 GiB 安全余量")


def footprint():
    size = site.backup.DB_PATH.stat().st_size
    for root in site.backup._layout().values():
        if root.is_symlink():
            raise Failure("数据根目录为链接")
        if root.is_file():
            size += root.stat().st_size
        else:
            for path in root.rglob("*"):
                if path.is_symlink():
                    raise Failure("待备份文件含链接")
                if path.is_file():
                    size += path.stat().st_size
    return size + GIB


class Vault:
    def __init__(self, base=DEFAULT, keys=KEYS, scratch=None):
        self.base = base
        self.repo = self.base / "repository"
        self.keys = keys
        self.password = keys / "restic.key"
        self.scratch = scratch or site.ROOT / ".out/backup-work"
        self.config = base / "vault.json"
        self.baseline = base / "baseline.json"

    @contextmanager
    def lock(self):
        folder = private(self.base)
        fd = os.open(folder / "operation.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise Failure("另一项备份或演练正在运行") from error
            yield
        finally:
            os.close(fd)

    def run(self, *args, cwd=None, timeout=7200):
        private(self.keys)
        restricted(self.password)
        if self.repo.is_symlink() or self.repo.resolve() != self.repo:
            raise Failure("仓库目录为链接")
        if args[0] != "init":
            private_existing = self.repo.is_dir() and (self.repo / "config").is_file()
            if not private_existing or (self.repo / "config").is_symlink():
                raise Failure("指定仓库缺少配置")
            if site.payload.sha256(self.repo / "config") != read_json(self.config)["config_sha256"]:
                raise Failure("仓库身份不一致")
        cmd = [executable("restic"), "--repo", str(self.repo), "--password-file", str(self.password),
               "--no-cache", *args]
        result = subprocess.run(cmd, cwd=cwd or self.base, capture_output=True, env=environment(),
                                stdin=subprocess.DEVNULL, timeout=timeout)
        if result.returncode:
            raise Failure(f"restic {args[0]} 失败，退出码 {result.returncode}")
        return result.stdout

    def initialize(self, source: Path, expected: str):
        """仅能从明确指定的已验收套件建立基线。不得在每日运行中重置。"""
        if (self.config.exists() or self.baseline.exists() or self.repo.exists()
                or self.repo.is_symlink() or self.password.exists() or self.password.is_symlink()):
            raise Failure("已有仓库、基线或密钥，禁止重新初始化")
        if not HEX.fullmatch(expected) or site.payload.sha256(source / "manifest.json") != expected:
            raise Failure("基线套件摘要不匹配")
        if "site_sha256" not in site.backup.verify(source)["manifest"]:
            raise Failure("基线必须是已验证的整站套件")
        baseline = patrol.frozen(source)
        private(self.keys)
        with os.fdopen(os.open(self.password, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(48) + "\n")
        private(self.repo)
        self.run("init", "--repository-version", "2")
        write_json(self.baseline, baseline)
        write_json(self.config, {"format": 1, "config_sha256": site.payload.sha256(self.repo / "config"),
                                 "source": expected, "baseline_sha256": site.payload.sha256(self.baseline)})

    def trusted_baseline(self):
        record = read_json(self.config)
        data = read_json(self.baseline)
        if record["baseline_sha256"] != site.payload.sha256(self.baseline):
            raise Failure("固定巡检基线已变化")
        return data

    def snapshots(self):
        return json.loads(self.run("snapshots", "--json", "--tag", TAG))

    def check(self):
        self.run("check", "--read-data")

    def store(self, folder: Path):
        report = site.backup.verify(folder)
        if "site_sha256" not in report["manifest"]:
            raise Failure("拒绝存储不完整套件")
        digest = site.payload.sha256(folder / "manifest.json")
        summary = json.loads(self.run("backup", "--json", "--force", "--host", "fastvideo",
                                      "--tag", TAG, "--tag", digest, ".", cwd=folder).splitlines()[-1])
        ident = summary["snapshot_id"]
        if not HEX.fullmatch(ident):
            raise Failure("未生成有效的完整快照编号")
        result = {"id": ident, "sha256": digest, "files": summary["total_files_processed"],
                  "bytes": summary["total_bytes_processed"], "added": summary["data_added_packed"]}
        # 每个恢复点先读回并重验全部内容；任何失败均不能推进“上次已验收”的记录。
        with self.restored(result):
            pass
        return result

    @contextmanager
    def restored(self, item):
        ident, digest = item["id"], item["sha256"]
        if not HEX.fullmatch(ident) or not HEX.fullmatch(digest):
            raise Failure("无效的快照或清单摘要")
        with tempfile.TemporaryDirectory(prefix="unseal-", dir=private(self.scratch)) as tmp:
            folder = Path(tmp) / "site-copy"
            self.run("restore", ident, "--verify", "--target", str(folder))
            if site.payload.sha256(folder / "manifest.json") != digest:
                raise Failure("解密后清单与封存摘要不符")
            if "site_sha256" not in site.backup.verify(folder)["manifest"]:
                raise Failure("缺少配套程序")
            yield folder

    def capture(self):
        private(self.scratch)
        preflight(self.scratch, 3 * footprint())
        with tempfile.TemporaryDirectory(prefix="seal-", dir=self.scratch) as tmp:
            folder = site.create(base=Path(tmp))
            return self.store(folder)

    def drill(self, item):
        private(self.scratch)
        preflight(self.scratch, 6 * item["bytes"] + GIB)
        self.check()
        with self.restored(item) as folder:
            site.drill(folder, scratch=self.scratch)
        return {"id": item["id"], "rounds": 3, "read_data": True}
