"""Local storage primitives shared by test runs, downloads and artifact retention."""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import math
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
        return any(tree or line != str(os.getpid()).encode() for line in result.stdout.splitlines())
    if not Path('/proc/self/fd').is_dir():
        return True
    target = path.resolve()
    for proc in Path('/proc').glob('[0-9]*'):
        try:
            if proc.stat().st_uid != os.getuid() or (not tree and proc.name == str(os.getpid())):
                continue
            handles = list((proc / 'fd').iterdir())
            if tree:
                handles.append(proc / 'cwd')
            for fd in handles:
                try:
                    link = Path(os.readlink(fd))
                except FileNotFoundError:
                    continue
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


def _scope():
    # 系统临时目录由多个工作树、会话共享。不要保存原始路径或会话 ID。
    root = Path(__file__).resolve().parents[2]
    st = root.stat()
    key = f'{root}\0{st.st_dev}:{st.st_ino}\0' + os.environ.get('CODEX_THREAD_ID', '')
    return hashlib.sha256(os.fsencode(key)).hexdigest()


def _registry(base, *, create=True):
    root = Path(base or tempfile.gettempdir()).resolve()
    folder = root / ('.fv-owned-' + str(os.getuid()))
    if create:
        folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    elif not folder.exists():
        return folder
    if (folder.is_symlink() or folder.stat().st_uid != os.getuid()
            or folder.stat().st_mode & 0o077):
        raise ValueError('测试登记目录不安全')
    return folder


def _token(path):
    return hashlib.sha256(path.name.encode()).hexdigest() + '.run'


def _registered(record, data):
    if (not isinstance(data, dict) or data.get('owner') != 'fv-test-v2'
            or data.get('scope') != _scope() or type(data.get('keep')) is not bool
            or not isinstance(data.get('name'), str)
            or not re.fullmatch('[0-9a-f]{32}', data['nonce'])
            or not all(type(data[k]) in (int, float) and math.isfinite(data[k]) for k in ('at', 'hours'))
            or data['at'] <= 0 or data['hours'] < 0
            or not all(isinstance(data[k], list) and all(type(n) is int for n in data[k])
                       for k in ('identity', 'marker'))):
        return False
    name = data['name']
    path = record.parent.parent / name
    if Path(name).name != name or name in ('', '.', '..') or record.name != _token(path):
        return False
    st = path.lstat()
    return (stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
            and [st.st_dev, st.st_ino] == data['identity']
            and identity(path / ('.fv-run-' + data['nonce'])) == data['marker'])


def _retire(record, data, verify, dry=False):
    if not _registered(record, data) or data['keep'] or os.getenv('FASTVIDEO_KEEP_TMP') == '1':
        return None
    base = record.parent.parent
    name = data['name']
    path = base / name
    marker = path / ('.fv-run-' + data['nonce'])
    before = path.lstat()

    def unchanged():
        verify()
        return (identity(marker) == data['marker'] and stamp(path.lstat()) == stamp(before) and not os.path.lexists(path / 'KEEP')
                and not os.path.lexists(base / 'KEEP'))

    if not unchanged():
        return None

    def inventory():
        # Path.rglob can silently ignore inaccessible subdirectories. Fail closed.
        pending = [path]
        snapshot = {}
        owned = {marker}
        markers = set()
        size = 0
        while pending:
            current = pending.pop()
            with os.scandir(current) as entries:
                for item in entries:
                    st = item.stat(follow_symlinks=False)
                    if st.st_dev != before.st_dev or item.name.casefold() in {'keep', '.keep', 'keep_tmp'} or st.st_uid != os.getuid():
                        return None
                    if item.name.startswith('.fv-run-'):
                        markers.add(Path(item.path))
                    if item.name.startswith('.fv-owned-'):
                        if item.name != '.fv-owned-' + str(os.getuid()) or not stat.S_ISDIR(st.st_mode):
                            return None
                        # A parent may only retire child runs explicitly delegated by --run.
                        with os.scandir(item.path) as children:
                            for entry in children:
                                if not entry.name.endswith('.run'):
                                    continue
                                with locked(Path(item.path), entry.name, exclusive=False) as (_, stream, check):
                                    child = json.load(stream, object_pairs_hook=_unique_keys)
                                    if (not _registered(Path(entry.path), child)
                                            or child.get('group') != data['nonce']):
                                        return None
                                    owned.add(Path(current) / child['name'] / ('.fv-run-' + child['nonce']))
                                    check()
                    snapshot[item.path] = stamp(st)
                    if stat.S_ISDIR(st.st_mode):
                        pending.append(item.path)
                    elif stat.S_ISREG(st.st_mode) and st.st_nlink == 1:
                        size += st.st_size
        return (snapshot, size) if markers == owned else None

    initial = inventory()
    if initial is None or occupied(path, tree=True) or not unchanged() or initial != inventory():
        return None
    size = initial[1]
    if not dry:
        audit(record.parent, 'reap-intent', name=name, bytes=size)
        if (not unchanged() or initial != inventory() or occupied(path, tree=True)
                or not unchanged() or initial != inventory() or not unchanged()):
            return None
        shutil.rmtree(path)
        record.unlink()
        audit(record.parent, 'reap', name=name, bytes=size)
    return size


def _unique_keys(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError('登记字段重复')
    return fields


def reap(base=None, *, dry_run=False, keep_prefix=''):
    count = total = 0
    for record in _registry(base, create=False).glob('*.run'):
        try:
            with locked(record.parent, record.name, exclusive=False) as (_, fp, verify):
                if os.fstat(fp.fileno()).st_uid != os.getuid():
                    continue
                fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
                data = json.load(fp, object_pairs_hook=_unique_keys)
                if (not _registered(record, data) or (keep_prefix and data['name'].startswith(keep_prefix))
                        or not expired(data['at'], data['hours'])):
                    continue
                size = _retire(record, data, verify, dry_run)
                if size is not None:
                    count += 1
                    total += size
        except (OSError, ValueError, KeyError, TypeError, RuntimeError, OverflowError, subprocess.TimeoutExpired):
            continue
    return count, total // 1048576


class TestRun:
    __test__ = False

    def __init__(self, prefix='fvtest-', base=None):
        if not prefix or Path(prefix).name != prefix:
            raise ValueError('临时目录前缀无效')
        hours = float(os.getenv('FASTVIDEO_TEST_KEEP_HOURS', '168'))
        if not math.isfinite(hours) or hours < 0:
            raise ValueError('测试保留时长无效')
        registry = _registry(base)
        reap(base)
        self.path = Path(tempfile.mkdtemp(prefix=prefix, dir=registry.parent))
        self.record = registry / _token(self.path)
        self.file = self.record.open('xb')
        fcntl.flock(self.file, fcntl.LOCK_EX)
        st = self.path.stat()
        nonce = os.urandom(16).hex()
        marker = self.path / ('.fv-run-' + nonce)
        marker.touch(mode=0o600, exist_ok=False)
        self.data = dict(group=os.getenv('FASTVIDEO_CHECK_GROUP'), nonce=nonce, marker=identity(marker), owner='fv-test-v2', scope=_scope(), identity=[st.st_dev, st.st_ino],
                         name=self.path.name, at=time.time(), hours=hours,
                         keep=os.getenv('FASTVIDEO_KEEP_TMP') == '1')
        self._save()

    def _save(self):
        self.file.seek(0)
        self.file.truncate()
        self.file.write(json.dumps(self.data).encode())
        self.file.flush()
        self._stamp = stamp(os.fstat(self.file.fileno()))

    def _verify(self):
        if identity(checked(self.record.parent, self.record.name)) != self._stamp:
            raise ValueError('临时目录登记已变化')

    def finish(self, failed=False):
        if self.file.closed:
            return
        try:
            self._verify()
            self.data['at'] = time.time()
            if not failed:
                self.data['hours'] = 0  # 暂时占用时，下次空闲即重试。
            self._save()
            if not failed:
                _retire(self.record, self.data, self._verify)
        except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.TimeoutExpired):
            pass  # Leave the marker for a later recovery pass.
        finally:
            self.file.close()
