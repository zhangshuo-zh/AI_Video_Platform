"""Run the exact Git tree in a disposable checkout with independent state."""

import hashlib
import subprocess as sp
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path

GIT = "/opt/homebrew/bin/git"
BASE = globals().get("BASE", Path(__file__).resolve().parents[1])
PY = BASE / "app/backend/.venv/bin/python"
PATH = "/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"

FOCUS_GROUPS = ("static", "docs", "backend", "preview", "cleanup")
SERIAL = ("test_isolated_checks", "test_navigation_contract", "test_stage4_trial")


def fingerprint(tree, base):
    deps = PY.parent.parent / "lib/python3.12/site-packages"
    packages = sorted((p.name, p.stat().st_mtime_ns) for p in deps.glob("*.dist-info"))
    assert_env = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    if not packages or not PY.is_file():
        raise SystemExit("无法核实测试环境")
    return dict(
        tree=tree,
        base=base,
        suite=assert_env,
        python=str(PY.resolve()),
        env=hashlib.sha256(str(packages).encode()).hexdigest(),
    )


@contextmanager
def _timed(label):
    started = time.monotonic()
    print(f"[{label}] 开始", flush=True)
    status = "失败"
    try:
        yield
        status = "通过"
    finally:
        print(
            f"[{label}] {status}，耗时 {time.monotonic() - started:.2f} 秒", flush=True
        )


def _environment(tmp):
    home = tmp / "home"
    home.mkdir(parents=True)
    return dict(
        HOME=str(home),
        PATH=PATH,
        TMPDIR=str(tmp),
        LANG="en_US.UTF-8",
        PYTHONDONTWRITEBYTECODE="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_NO_REPLACE_OBJECTS="1",
        XDG_CACHE_HOME=str(tmp / "cache"),
        MYPY_CACHE_DIR=str(tmp / "mypy"),
        RUFF_CACHE_DIR=str(tmp / "ruff"),
        FASTVIDEO_CHECK_TMP=str(tmp),
        FASTVIDEO_PYTEST_TMPDIR=str(tmp),
        FASTVIDEO_WORKER_STATE_DIR=str(tmp / "worker"),
        FASTVIDEO_DB=str(tmp / "temp.db"),
        FASTVIDEO_FILES=str(tmp / "files"),
        FASTVIDEO_WORKSPACE=str(tmp / "workspace"),
        FASTVIDEO_JOBS=str(tmp / "jobs"),
        FASTVIDEO_AUTO_START_WORKER="0",
    )


def _call(*args, cwd, env, log=None):
    sp.run(args, cwd=cwd, check=True, env=env, timeout=2400, stdout=log)


def _snapshot(repo, tree, tmp):
    env = _environment(tmp)
    root = tmp / "src"
    root.mkdir()

    def read(*args, cwd=root):
        return sp.check_output(
            [GIT, "--no-replace-objects", *args], cwd=cwd, env=env, text=True
        ).strip()

    modes = read("ls-tree", "-rz", tree, cwd=repo).split("\0")
    if not all(
        not row or row.startswith(("100644 blob ", "100755 blob ")) for row in modes
    ):
        raise SystemExit("快照含特殊文件，请单独审查")
    temp_index = dict(env, GIT_INDEX_FILE=str(tmp / "index"))
    _call(GIT, "read-tree", tree, cwd=repo, env=temp_index)
    _call(
        GIT,
        "checkout-index",
        "-a",
        "--prefix=" + str(root) + "/",
        cwd=repo,
        env=temp_index,
    )
    _call(GIT, "init", "-q", "-b", "snapshot", cwd=root, env=env)
    _call(GIT, "add", "-f", ".", cwd=root, env=env)
    if read("write-tree") != tree:
        raise SystemExit("测试快照与暂存区不符")
    _call(
        GIT,
        "-c",
        "user.name=Local Test",
        "-c",
        "user.email=test@localhost",
        "commit",
        "-qm",
        "snapshot",
        cwd=root,
        env=env,
    )
    return root


def _stage(name, root, tmp):
    env = _environment(tmp / name)
    backend = root / "app/backend"

    def call(*args, cwd=root, log=None):
        _call(*args, cwd=cwd, env=env, log=log)

    with _timed(name):
        if name == "static":
            call(
                "/opt/homebrew/bin/uv",
                "pip",
                "check",
                "--offline",
                "--no-cache",
                "--python",
                PY,
                cwd=backend,
            )
            call(PY, "-m", "ruff", "check", ".", cwd=backend)
            call(
                PY,
                "-m",
                "ruff",
                "check",
                "--config",
                "app/backend/pyproject.toml",
                *sorted((root / "tools").glob("*.py")),
            )
        elif name == "mypy":
            call(PY, "-m", "mypy", cwd=backend)
        elif name == "docs":
            call(PY, "tools/doc_structure_check.py")
        elif name == "backend":
            log = tmp / "pytest.log"
            try:
                with log.open("x") as out:
                    call(
                        PY,
                        "-m",
                        "pytest",
                        "-q",
                        "-rs",
                        "--tb=short",
                        cwd=backend,
                        log=out,
                    )
            finally:
                print(log.read_text()[-1400:], flush=True)
            lines = log.read_text().strip().splitlines()
            if not lines:
                raise SystemExit("pytest 未输出验收摘要")
            return lines[-1]
        elif name == "preview":
            for test in ("manager", "data", "web"):
                call(PY, f"tools/test_preview_{test}.py")
        elif name == "cleanup":
            for test in ("cleanup", "preview"):
                call("/usr/bin/python3", "-IB", f"tools/test_deploy_{test}.py")
        elif name == "baseline":
            call(
                PY,
                "tools/make_release_baseline.py",
                "--check",
                "--pytest-log",
                tmp / "pytest.log",
            )
        elif name in SERIAL:
            call(PY, f"tools/{name}.py")
        else:
            raise SystemExit("未知验收步骤")


def _run(repo, tree, group):
    full = group is None
    stages = (
        ("static", "mypy", "docs", "backend")
        if full
        else (("static", "mypy") if group == "static" else (group,))
    )
    print("隔离快照", tree, "完整回归" if full else f"开发专项 {group}", flush=True)
    with tempfile.TemporaryDirectory(prefix="avp-p0-", dir="/private/tmp") as directory:
        tmp = Path(directory)
        with _timed("snapshot"):
            root = _snapshot(repo, tree, tmp / "main")
            # test_infra deliberately writes invalid source files for its mypy probe.
            # Keep read-only checks off pytest's tree, even if they run unusually slowly.
            checks = _snapshot(repo, tree, tmp / "checks") if full else root
        with ThreadPoolExecutor(max_workers=len(stages)) as pool:
            jobs = {
                name: pool.submit(
                    _stage, name, root if name == "backend" else checks, tmp
                )
                for name in stages
            }
            for future in as_completed(jobs.values()):
                future.result()
        if full:
            for name in (*SERIAL, "baseline"):
                _stage(name, root, tmp)
        return jobs["backend"].result() if "backend" in jobs else f"{group} 通过"


def regression(repo, tree):
    with _timed("regression"):
        return _run(repo, tree, None)


def focus(repo, tree, group):
    if group not in FOCUS_GROUPS:
        raise SystemExit("未知开发专项")
    with _timed(f"focus {group}"):
        return _run(repo, tree, group)
