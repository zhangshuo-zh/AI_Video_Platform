"""Private CUDA node entry point. No network downloads, paths or graph execution from clients."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parent


def check(ok):
    if not ok:
        raise ValueError("unverified training input")


def digest(file):
    with file.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def write(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def gpu(*args):
    return subprocess.check_output(["nvidia-smi", *args, "--format=csv,noheader,nounits"],
                                   text=True, timeout=8).strip().splitlines()


def probe(config):
    port = config.get("guard_port")
    count = 0
    if port:
        with urllib.request.urlopen(f"http://127.0.0.1:{int(port)}/queue", timeout=5) as response:
            queue = json.load(response)
        count = sum(len(queue[k]) for k in ("queue_running", "queue_pending"))
    name, total, free = gpu("--query-gpu=name,memory.total,memory.free")[0].split(", ")
    base = Path(config["base"])
    stat = base.stat()
    cached = ROOT / "base-check.json"
    identity = [stat.st_size, stat.st_mtime_ns, stat.st_ino]
    if not cached.exists() or json.loads(cached.read_text())[:3] != identity:
        write(cached, [*identity, digest(base)])
    return dict(name=name, total=int(total), free=int(free), queued=count,
                base=json.loads(cached.read_text())[3],
                ready=not count and int(free) >= config["min_free_mib"])


def unpack(folder, signature):
    with zipfile.ZipFile(folder / "input.zip") as src:
        check(sum(f.file_size for f in src.infolist()) < 256 * 1024**2)
        raw = src.read("request.json")
        check(hashlib.sha256(raw).hexdigest() == signature)
        req = json.loads(raw)
        adaptive = req["version"] == 2
        check(req["version"] in (1, 2) and req["steps"] == 300)
        check(req["marks"] == ([200, 300] if adaptive else [100, 200, 300]))
        check(req.get("strengths") == ([50, 65, 80] if adaptive else None))
        check(len(req["probes"]) == (6 if adaptive else 3))
        check(sorted(src.namelist()) == sorted(["request.json", *req["hashes"]]))
        for name, expected in req["hashes"].items():
            check(re.fullmatch(r"images/[1-9][0-9]?_subject/[0-9]{3}\.(png|txt)", name))
            data = src.read(name)
            check(hashlib.sha256(data).hexdigest() == expected)
            dest = folder / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    opts = req["options"]
    shape = ("--train_data_dir images --caption_extension .txt --output_dir weights --output_name adapter "
             "--save_model_as safetensors --network_module networks.lora --network_dim # --network_alpha # "
             "--max_train_steps 300 --resolution # --learning_rate # --train_batch_size 1 --seed # "
             "--optimizer_type AdamW --network_train_unet_only --gradient_checkpointing "
             f"--max_data_loader_n_workers 0 --save_every_n_steps {req['marks'][0]}").split()
    check(len(shape) == len(opts) and all(
        re.fullmatch(r"[0-9]+(?:\.[0-9]+)?(?:e-?[0-9]+)?", v) if k == "#" else k == v
        for k, v in zip(shape, opts)))
    return req


def weight(step):
    return "adapter.safetensors" if step == 300 else f"adapter-step{step:08d}.safetensors"


def train(folder, config, req, info, signature):
    cmd = [sys.executable, str(ROOT / "sd/upstream/sdxl_train_network.py"),
           "--pretrained_model_name_or_path", config["base"], *req["options"],
           "--tokenizer_cache_dir", str(ROOT / "sd/tokenizers"), "--mixed_precision", "bf16",
           "--no_half_vae", "--save_precision", "fp16", "--cache_latents", "--cache_text_encoder_outputs",
           "--sdpa", "--enable_bucket", "--min_bucket_reso", "320", "--max_bucket_reso", "1536",
           "--bucket_reso_steps", "64"]
    env = dict(os.environ, PYTHONPATH=str(ROOT / "deps"), HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
               TOKENIZERS_PARALLELISM="false", OMP_NUM_THREADS="4")
    started = time.time()
    peak = 0
    marks = {}
    with (folder / "train.log").open("w") as log, (folder / "gpu.jsonl").open("w") as trace:
        child = subprocess.Popen(cmd, cwd=folder, stdout=log, stderr=log, env=env)
        try:
            while child.poll() is None:
                if (folder / "stop").exists():
                    raise InterruptedError
                samples = gpu("--query-compute-apps=pid,used_memory")
                amount = max([int(s.split(", ")[1]) for s in samples if s.startswith(f"{child.pid}, ")] or [0])
                peak = max(peak, amount)
                trace.write(json.dumps([round(time.time()-started, 3), amount]) + "\n")
                trace.flush()
                for step in req["marks"]:
                    path = folder / "weights" / weight(step)
                    if path.exists() and step not in marks:
                        marks[step] = peak
                time.sleep(.45)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=12)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    if child.returncode:
        raise RuntimeError("training failed")
    ended = time.time()
    rows = []
    for step in req["marks"]:
        path = folder / "weights" / weight(step)
        rows.append(dict(step=step, seconds=round(path.stat().st_mtime-started, 3),
                         peak_mib=marks.get(step, peak), sha256=digest(path)))
    write(folder / "train.json", dict(signature=signature, device=info, started=started, ended=ended,
                                      seconds=round(ended-started, 3), peak_mib=peak, rows=rows))


def render(folder, config, req, signature):
    """Fixed native ComfyUI nodes. Share the unmodified baseline across checkpoints."""
    train_result = json.loads((folder / "train.json").read_text())
    check(train_result["signature"] == signature)
    started = time.time()
    sys.path.insert(0, config["comfy"])
    sys.argv = sys.argv[:1]
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    import folder_paths
    import nodes
    import numpy as np
    from PIL import Image
    import torch

    base = Path(config["base"])
    output = folder / "results"
    output.mkdir(exist_ok=True)
    folder_paths.folder_names_and_paths["checkpoints"] = ([str(base.parent)], {".safetensors"})
    folder_paths.folder_names_and_paths["loras"] = ([str(folder / "weights")], {".safetensors"})
    files, rows = {}, []
    with torch.inference_mode():
        model, clip, vae = nodes.CheckpointLoaderSimple().load_checkpoint(base.name)
        levels = req.get("strengths", [80])
        runs = [(mark, pct) for mark in train_result["rows"] for pct in levels]
        for mark, pct in [(None, 0), *runs]:
            step = mark["step"] if mark else "base"
            if mark:
                path = folder / "weights" / weight(step)
                check(digest(path) == mark["sha256"])
                files[path.name] = path
                current, text = nodes.LoraLoader().load_lora(model, clip, path.name, pct / 100, pct / 100)
            else:
                current, text = model, clip
            for i, probe in enumerate(req["probes"]):
                if (folder / "stop").exists():
                    raise InterruptedError
                start = time.time()
                pos, neg = [nodes.CLIPTextEncode().encode(text, probe[k]["inputs"]["text"])[0]
                            for k in ("3", "4")]
                params = probe["6"]["inputs"]
                width = probe["5"]["inputs"]["width"]
                check(width == 512)
                latent = nodes.EmptyLatentImage().generate(width, width, 1)[0]
                out = nodes.KSampler().sample(current, params["seed"], params["steps"], params["cfg"],
                                              params["sampler_name"], params["scheduler"], pos, neg, latent,
                                              denoise=params["denoise"])[0]
                rgb = nodes.VAEDecode().decode(vae, out)[0][0].cpu().numpy()
                check(np.isfinite(rgb).all() and rgb.std() > 0.005)
                suffix = f"-w{pct}" if mark and pct != 80 else ""
                path = output / f"{step}{suffix}-{i}.png"
                Image.fromarray(np.clip(255*rgb, 0, 255).astype(np.uint8)).save(path)
                files[path.name] = path
                rows.append(dict(name=path.name, seed=params["seed"], seconds=round(time.time()-start, 3)))
                write(folder / "progress.json", rows)
    ended = time.time()
    result = dict(signature=signature, train=train_result,
                  render=dict(started=started, ended=ended, seconds=round(ended-started, 3), rows=rows,
                              reserved_mib=torch.cuda.max_memory_reserved() // 1048576,
                              allocated_mib=torch.cuda.max_memory_allocated() // 1048576),
                  hashes={k: digest(v) for k, v in files.items()})
    with zipfile.ZipFile(folder / "output.tmp", "w") as archive:
        archive.writestr("receipt.json", json.dumps(result))
        for name, path in files.items():
            archive.write(path, name)
    (folder / "output.tmp").replace(folder / "output.zip")
    write(folder / "result.json", result)


def main(action, token, signature):
    check(re.fullmatch("[a-f0-9]{32}", token) and re.fullmatch("[a-f0-9]{64}", signature))
    folder = ROOT / "jobs" / token
    config = json.loads((ROOT / "node.json").read_text())
    with (ROOT / "gpu.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        req = unpack(folder, signature)
        info = probe(config)
        check(info["ready"] and info["base"] == req["base"] and not (folder / "stop").exists())
        if action in {"train", "run"}:
            check(not (folder / "train.json").exists())
            train(folder, config, req, info, signature)
        if action in {"render", "run"}:
            check(not (folder / "result.json").exists())
            render(folder, config, req, signature)


def status(folder, signature):
    if not folder.exists():
        return dict(state="absent")
    if (folder / "result.json").exists():
        check(json.loads((folder / "result.json").read_text())["signature"] == signature)
        return dict(state="done", sha256=digest(folder / "output.zip"))
    check((folder / "signature").read_text() == signature)
    if (folder / "stop").exists():
        return dict(state="cancelled")
    if (folder / "failure").exists():
        return dict(state="failed")
    pid = int((folder / "pid").read_text())
    proc = Path(f"/proc/{pid}/cmdline")
    if not proc.is_file() or signature.encode() not in proc.read_bytes().split(b"\0"):
        return dict(state="interrupted")
    if (folder / "progress.json").exists():
        count = len(json.loads((folder / "progress.json").read_text()))
        total = 42 if len(json.loads((folder / "train.json").read_text())["rows"]) == 2 else 12
        return dict(state="render", percent=80 + int(15 * count / total))
    if (folder / "train.json").exists():
        return dict(state="render", percent=80)
    log = folder / "train.log"
    steps = re.findall(rb"steps:\s*(\d+)%", log.read_bytes()[-4096:]) if log.exists() else []
    return dict(state="training", percent=int(int(steps[-1]) * .8) if steps else 0)


def cli(action, token="", signature=""):
    config = json.loads((ROOT / "node.json").read_text())
    if action == "probe":
        result = probe(config)
        with (ROOT / "gpu.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                result["ready"] = False
        print(json.dumps(result))
        return
    check(re.fullmatch("[a-f0-9]{32}", token) and re.fullmatch("[a-f0-9]{64}", signature))
    folder = ROOT / "jobs" / token
    if action == "run":
        try:
            main(action, token, signature)
        except Exception:
            (folder / "failure").touch()
            raise
        return
    with (ROOT / "request.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current = status(folder, signature)
        if action == "start" and current["state"] == "absent":
            # The directory is the one-shot claim. Never overwrite it on retry.
            data = sys.stdin.buffer.read(256 * 1024**2)
            check(0 < len(data) < 256 * 1024**2)
            folder.mkdir(parents=True)
            (folder / "input.zip").write_bytes(data)
            (folder / "signature").write_text(signature)
            with (folder / "agent.log").open("wb") as log:
                proc = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run", token, signature],
                                        stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
                (folder / "pid").write_text(str(proc.pid))
            current = dict(state="training", percent=0)
        if action == "cancel" and current["state"] in {"training", "render"}:
            (folder / "stop").touch()
        if action == "fetch":
            check(current["state"] == "done")
            import shutil
            with (folder / "output.zip").open("rb") as stream:
                shutil.copyfileobj(stream, sys.stdout.buffer)
            return
        print(json.dumps(current))


if __name__ == "__main__":
    os.umask(0o077)
    cli(*sys.argv[1:])
