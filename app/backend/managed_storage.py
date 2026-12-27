"""Local storage primitives shared by test runs, downloads and artifact retention."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path


def stamp(st):
    return [st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns]


def checked(root: Path, relative: str) -> Path:
    part = Path(relative)
    root = root.absolute()
    if (part.is_absolute() or not part.parts or '..' in part.parts or '\\' in relative
            or root.is_symlink() or not root.is_dir()):
        raise ValueError('目录边界无效')
    path = root / part
    if path.resolve() != root.resolve() / part:
        raise ValueError('跳过符号链接')
    return path


def identity(path):
    st = path.lstat()
    if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1:
        raise ValueError('跳过非普通文件或多重链接')
    return stamp(st)


def occupied(path, *, tree=False):
    """Conservatively check other processes, including readers without advisory locks."""
    cmd = shutil.which('lsof')
    if cmd:
        result = subprocess.run([cmd, '-nP', '-t', *(['+D'] if tree else []), str(path)],
                                capture_output=True, timeout=15)
        if result.returncode not in (0, 1) or result.stderr:
            return True
        return any(line != str(os.getpid()).encode() for line in result.stdout.splitlines())
    if not Path('/proc/self/fd').is_dir():
        return True
    target = path.resolve()
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if proc.stat().st_uid != os.getuid() or proc.name == str(os.getpid()):
                continue
            for fd in (proc / 'fd').iterdir():
                link = Path(os.readlink(fd))
                if link == target or (tree and target in link.parents):
                    return True
        except FileNotFoundError:
            continue
        except OSError:
            return True
    return False


@contextlib.contextmanager
def locked(root, relative, expected=None, *, exclusive=True):
    path = checked(root, relative)
    before = identity(path)
    if expected is not None and before != expected:
        raise ValueError('文件已变化，请重新预览')
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as stream:
        fcntl.flock(stream, (fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH) | fcntl.LOCK_NB)

        def verify():
            if (stamp(os.fstat(stream.fileno())) != before or identity(checked(root, relative)) != before
                    or (exclusive and occupied(path))):
                raise ValueError('文件变化或正在使用')
        verify()
        yield path, stream, verify


# 普通作业也可能携带权重。通用 .bin 仅在配置的模型目录中当作权重统计。
WEIGHT_SUFFIXES = {'.safetensors', '.ckpt', '.gguf', '.pt', '.pth', '.onnx', '.mlpackage'}


def category(name):
    if re.match(r'^(tmp|temp)[_.-]', name) or name.endswith(('.tmp', '.partial')):
        return 'temp'
    if re.match(r'^(preview|thumb)[_.-]', name):
        return 'preview'
    if re.match(r'^(intermediate|draft)[_.-]', name):
        return 'intermediate'
    return 'delivery'


def policy():
    return {k: max(1, int(os.getenv('FASTVIDEO_' + k.upper() + '_DAYS', default)))
            for k, default in [('temp', 2), ('preview', 14), ('intermediate', 30)]}


def expired(timestamp, hours):
    return hours >= 0 and time.time() - timestamp >= hours * 3600


def summary(rows):
    return dict(items=rows, eligible=sum(not item.get('reason') for item in rows),
                bytes=sum(item['bytes'] for item in rows if not item.get('reason')))


def audit(root, action, **details):
    payload = json.dumps(dict(at=time.time(), action=action, **details), ensure_ascii=False)
    dest = root / '.storage-audit.jsonl'
    fd = os.open(dest, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'ab') as stream:
        if os.fstat(fd).st_nlink != 1:
            raise ValueError('审计文件异常')
        stream.write((payload + '\n').encode())
        stream.flush()
        os.fsync(fd)


def _registry(base):
    root = Path(base or tempfile.gettempdir()).resolve()
    folder = root / ('.fv-owned-' + str(os.getuid()))
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    if (folder.is_symlink() or folder.stat().st_uid != os.getuid()
            or folder.stat().st_mode & 0o077):
        raise ValueError('测试登记目录不安全')
    return folder


def _token(path):
    return hashlib.sha256(path.name.encode()).hexdigest() + '.run'


def _retire(record, data, dry=False):
    base = record.parent.parent
    name = data['name']
    path = base / name
    if (Path(name).name != name or name in ('', '.', '..') or record.name != _token(path)
            or path.is_symlink() or not path.is_dir() or path.stat().st_uid != os.getuid()
            or [path.stat().st_dev, path.stat().st_ino] != data['identity']):
        return None
    size = 0
    for f in path.rglob('*'):
        st = f.lstat()
        if st.st_dev != data['identity'][0]:
            return None
        if stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
            size += st.st_size
    if occupied(path, tree=True):
        return None
    if not dry:
        if [path.lstat().st_dev, path.lstat().st_ino] != data['identity']:
            return None
        audit(record.parent, 'reap', name=name, bytes=size)
        shutil.rmtree(path)
        record.unlink()
    return size


def reap(base=None, *, dry_run=False, keep_prefix=''):
    count = total = 0
    for record in _registry(base).glob('*.run'):
        try:
            with locked(record.parent, record.name, exclusive=False) as (_, fp, verify):
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                data = json.load(fp)
                if data.get('owner') != 'fv-test-v1' or (keep_prefix and data['name'].startswith(keep_prefix)):
                    continue
                if data.get('keep') or not expired(data['at'], data['hours']):
                    continue
                verify()
                size = _retire(record, data, dry_run)
                if size is not None:
                    count += 1
                    total += size
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired):
            continue
    return count, total // 1048576


class TestRun:
    __test__ = False

    def __init__(self, prefix='fvtest-', base=None):
        if not prefix or Path(prefix).name != prefix:
            raise ValueError('临时目录前缀无效')
        registry = _registry(base)
        reap(base)
        self.path = Path(tempfile.mkdtemp(prefix=prefix, dir=registry.parent))
        self.record = registry / _token(self.path)
        self.file = self.record.open('xb')
        fcntl.flock(self.file, fcntl.LOCK_EX)
        st = self.path.stat()
        self.data = dict(owner='fv-test-v1', identity=[st.st_dev, st.st_ino], name=self.path.name,
                         at=time.time(), hours=max(0, float(os.getenv('FASTVIDEO_TEST_KEEP_HOURS', '24'))),
                         keep=os.getenv('FASTVIDEO_KEEP_TMP') == '1')
        self._save()

    def _save(self):
        self.file.seek(0)
        self.file.truncate()
        self.file.write(json.dumps(self.data).encode())
        self.file.flush()

    def finish(self, failed=False):
        if self.file.closed:
            return
        try:
            self.data['at'] = time.time()
            self._save()
            if not failed and not self.data['keep']:
                _retire(self.record, self.data)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass  # Leave the marker for a later recovery pass.
        finally:
            self.file.close()
