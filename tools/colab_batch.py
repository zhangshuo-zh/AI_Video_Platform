"""Launch a run/kit.zip experiment on a dedicated, reusable Colab GPU."""
import argparse
import concurrent.futures
import hashlib
import json
import logging
import secrets
import sys
import time
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
OWNER = BASE.parent / ".out/colab-video/owner.json"
REMOTE = "zhuying-video"
GPU = {"L4", "G4", "A100", "H100"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def choose(assignments, owner, *, new=False):
    cards = [a for a in assignments if a.accelerator.value.upper() != "NONE"]
    if len(cards) != 1 or cards[0].accelerator.value not in GPU:
        raise RuntimeError("需要唯一一台指定的实验 GPU")
    a = cards[0]
    if not new and sha(a.endpoint.encode()) != owner.get("server"):
        raise RuntimeError("发现其他会话，未接管")
    return a


def connection(owner, new=False):
    from colab_cli.common import state
    from colab_cli.contents import ContentsClient
    from colab_cli.state import SessionState
    a = choose(state.client.list_assignments(), owner, new=new)
    proxy = a.runtime_proxy_info
    s = SessionState(name="video-batches", url=proxy.url, token=proxy.token,
                     endpoint=a.endpoint, token_expires_at=proxy.expires_at(),
                     accelerator=a.accelerator.value, variant=a.variant.name,
                     machine_shape=a.machine_shape.name)
    return s, ContentsClient(s)


def execute(session, code):
    from colab_cli.runtime import ColabRuntime
    client = ColabRuntime(session.url, session.token)
    try:
        for msg in client.execute_code("exec(" + repr(code) + ",{'__name__':'batch'})", timeout=100):
            if "ename" in msg:
                raise RuntimeError("云端拒绝了操作，请检查批次和空闲状态")
    finally:
        client.stop()


def prefix(files):
    try:
        files.list_dir("content")
    except FileNotFoundError:
        return ""
    return "content/"


def download(files, remote, path, digest=None):
    tmp = path.with_suffix(path.suffix + ".partial")
    files.download(remote, str(tmp))
    if digest and sha(tmp.read_bytes()) != digest:
        raise ValueError("下载文件校验不通过")
    tmp.replace(path)


def complete(status, jobs):
    expected = {item["name"] for item in jobs}
    received = [item["name"] for item in status["done"]]
    return (bool(expected) and len(expected) == len(jobs) and status.get("finished") and not status["errors"]
            and len(received) == len(expected) and set(received) == expected)


def collect(owner, folder, jobs):
    session, files = connection(owner)
    root = prefix(files) + REMOTE + "/" + owner["job"] + "/"
    allowed = {j["name"] for j in jobs}
    attempts = 0
    next_check = 0
    while True:
        try:
            download(files, root + "status.json", folder / "status.json")
            status = json.loads((folder / "status.json").read_text())
            print(status["phase"], flush=True)
            for item in status["done"]:
                if item["name"] not in allowed:
                    raise ValueError("批次不匹配")
                path = folder / (item["name"] + ".mp4")
                if not path.exists() or sha(path.read_bytes()) != item["sha256"]:
                    download(files, root + path.name, path, item["sha256"])
            if status.get("finished"):
                if not complete(status, jobs):
                    raise ValueError("生成失败或结果不完整")
                print(f"{len(jobs)} 条已校验。云端任务结束后空闲 60 分钟自动释放。")
                return
            if time.monotonic() >= next_check:
                next_check = time.monotonic() + 60
                listing = files.list_dir(root.rstrip("/"))
                if any(f["name"] == "failed.txt" for f in listing["content"]):
                    raise ValueError("渲染进程异常退出，云端将按空闲规则释放")
            attempts = 0
        except ValueError:
            raise
        except Exception:
            attempts += 1
            if attempts >= 10:
                raise RuntimeError("暂时无法回收结果。请用 collect 重连当前批次")
            if attempts % 3 == 0:
                session, files = connection(owner)
        time.sleep(8)


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value))
    tmp.replace(path)


def check_package(folder):
    kit = folder / "kit.zip"
    with zipfile.ZipFile(kit) as z:
        manifest = json.loads(z.read("manifest.json"))
        z.getinfo("render.py")
        if manifest != json.loads((folder.parent / "manifest.json").read_text()):
            raise ValueError("实验清单与启动包不同")
    parts = []
    with kit.open("rb") as source:
        while data := source.read(3500000):
            part = folder / ("sword" + str(len(parts)))
            if part.read_bytes() != data:
                raise ValueError("分片与实验包不匹配")
            parts.append(part)
    return manifest, parts, sha(kit.read_bytes())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["check", "probe", "new", "reuse", "collect", "stop", "status"])
    parser.add_argument("--gpu", choices=sorted(GPU))
    args = parser.parse_args()
    folder = Path("run")
    if args.action == "check":
        check_package(folder)
        return 0
    from colab_cli.common import state
    owner = json.loads(OWNER.read_text()) if OWNER.exists() else {}
    if args.action == "probe":
        active = [a for a in state.client.list_assignments() if a.accelerator.value.upper() != "NONE"]
        if not active:
            return 2
        a = choose(active, owner)
        if args.gpu and args.gpu != a.accelerator.value:
            raise RuntimeError("现有实例与所选卡型不同，未改动")
        print("已找到本项目的", a.accelerator.value)
        return 0

    if args.action == "collect":
        owner = json.loads(Path("run/batch.json").read_text())
        collect(owner, Path("run"), json.loads(Path("manifest.json").read_text())["jobs"])
        return 0

    new = args.action == "new"
    session, files = connection(owner, new)
    if args.gpu and args.gpu != session.accelerator:
        raise RuntimeError("实际卡型不匹配")
    root = prefix(files) + REMOTE
    cloud = (BASE / "colab_idle.py").read_text()
    cloud += f"\nroot=Path('/content/{REMOTE}')\n"
    previous = None if new else owner["job"]
    if args.action == "status":
        path = OWNER.with_name("status.json")
        download(files, root + "/session.json", path)
        cur = json.loads(path.read_text())
        if cur["job"] != previous:
            raise RuntimeError("当前批次已变化")
        print(session.accelerator, cur["phase"], "状态更新时间", time.ctime(cur["updated"]))
        return 0
    if args.action == "stop":
        try:
            execute(session, cloud + f"step(root,{previous!r},force=True)")
        except RuntimeError:
            raise
        except Exception:
            # Colab may close the socket before returning the execution result.
            pass
        for _ in range(10):
            if not any(a.endpoint == session.endpoint for a in state.client.list_assignments()):
                print("已确认实验实例释放")
                return 0
            time.sleep(2)
        raise RuntimeError("尚未确认实例释放，请核对 Colab 会话")

    manifest, parts, digest = check_package(folder)
    job = secrets.token_hex(12)
    code = cloud + f"""
root.mkdir(exist_ok=True)
script=root/'{job}.py'
script.write_text({cloud!r})
start(root,'{job}',{previous!r},script)
"""
    execute(session, code)
    receipt = {"server": sha(session.endpoint.encode()), "job": job}
    save(OWNER, receipt)
    save(folder / "batch.json", receipt)
    def put(i):
        files.upload(str(parts[i]), f"{root}/{job}/part{i}")

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        list(pool.map(put, range(len(parts))))
    execute(session, cloud + f"submit(root,'{job}','{digest}',{len(parts)})")
    print("已提交", session.accelerator, job, flush=True)
    collect(receipt, folder, manifest["jobs"])
    return 0


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        sys.exit(main())
    except Exception as exc:
        print(str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__, file=sys.stderr)
        sys.exit(1)
