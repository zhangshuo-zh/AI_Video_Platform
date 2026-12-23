"""Run training or local A/B comparison under the regular worker lease."""
import hashlib
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

import access
import jobfiles
from repositories.jobs import jobs
from services.training_pkg import checkpoints, cloud_bundle, cloud_training, lora_audit, lora_compare, lora_training, sample_fill, sample_repair
from . import process_groups
from .rss import _RssWatch
from .helpers import JobFailure, _child_env, _write


def _step_progress(jid, wid):
    """Read only sd-scripts' overall optimization bar. Cache bars also reach 100%."""
    # Simple adapters can also report an entire line containing only a percentage.
    bar = re.compile(rb'[\r\n](?:steps:[ \t]{0,8}([0-9]{1,3})%|([0-9]{1,3})%(?=[\r\n]))')
    tail = b'\n'
    last = 0

    def capture(chunk):
        nonlocal tail, last
        data = tail + chunk
        # A pipe read can split both the label and the number across chunks.
        tail = data[-24:]
        for match in bar.finditer(data):
            percentage = int(match[1] or match[2])
            if percentage > 100:
                continue
            value = min(98, percentage)
            if value > last:
                jobs.splice_progress(jid, wid, value / 100)
                last = value

    return capture


def run(job, wid, outputs, log, pump, check, terminate, deadline):
    # Retry and batch replay can originate outside the training page.
    if not job['created_by']:
        raise JobFailure('bad_params', '缺少训练发起人')
    access.recheck_permission(job['created_by'], 'system:config')
    access.recheck_permission(job['created_by'], 'job:submit')
    extra: dict[str, object] = {}
    started = time.monotonic()
    progress = _step_progress(job['id'], wid) if job['provider_code'] == lora_training.PROVIDER else None

    def execute(argv):
        check()
        env = dict(_child_env(None), HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
        with process_groups.spawn(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, cwd=str(Path(argv[1]).parent), env=env) as proc:
            # Only training owns its model process. The comparison client talks to a separate ComfyUI.
            watch = None
            try:
                if job['provider_code'] == lora_training.PROVIDER:
                    watch = _RssWatch(proc.pid).start()
                pump(proc, log, job, wid, deadline=deadline, capture=progress)
            finally:
                try:
                    if proc.poll() is None:
                        terminate(proc)
                finally:
                    if watch is not None:
                        extra['child_peak_rss_sampled_kb'] = watch.stop()
        if proc.returncode:
            raise JobFailure('adapter_failed', '训练或本地对照失败，检查日志后重试', proc.returncode)

    try:
        with tempfile.TemporaryDirectory(dir=outputs, prefix='.training-') as tmp:
            folder = Path(tmp)
            if job['provider_code'] == lora_training.PROVIDER:
                _write(log, '复核训练集与 SDXL 底模，正在准备隔离目录')
                if 'cloud' in json.loads(job['params_json']):
                    _write(log, '核对云端实验编号、底模和训练包，留出图仅在本机评分')
                    extra['cloud_run'] = cloud_training.run(job, folder, check,
                        lambda percent: jobs.splice_progress(job['id'], wid, percent / 100), deadline)
                else:
                    execute(lora_training.command(job, folder))
                files, weights = checkpoints.outputs(folder, json.loads(job['params_json'])['plan'],
                                                        lora_training.validate)
                if 'cloud_run' in extra:
                    adaptive = json.loads(job['params_json'])['cloud'].get('adaptive', False)
                    files.extend(folder / name for name in cloud_bundle.view_names(adaptive))
                extra.update(weights)
                from services.training_pkg.studio import mps_peak
                if peak := mps_peak(job['id']):
                    extra['mps_driver_peak_bytes'] = peak
            elif job['provider_code'] == sample_fill.PROVIDER:
                if 'repair' in json.loads(job['params_json']):
                    _write(log, '校验局部选区，重绘后复核选区外像素')
                    sample, extra['sample_proof'], extra['repair_stats'] = sample_repair.generate(job, folder, execute)
                else:
                    _write(log, '核对参考图与底模，生成一张训练候选')
                    sample, extra['sample_proof'] = sample_fill.generate(job, folder, execute)
                files = [sample]
            else:
                files, extra['candidate_sha256'] = lora_compare.run_comparison(job, folder, execute)
                spec = json.loads(job['params_json']).get('audit')
                if spec:
                    if (folder / 'strength').is_dir():
                        from services.training_pkg import strength_review
                        _write(log, '三档强度、两组种子，按视角在本机审核 18 张对照图')
                        extra['audit'] = strength_review.review(job, folder, spec, check,
                            lambda done: jobs.splice_progress(job['id'], wid, done / 19))
                    else:
                        _write(log, '六张对照图已完成，开始本机留出图审核')
                        extra['audit'] = lora_audit.review_outputs(spec, folder, files, check)
                extra['comparison'] = [hashlib.sha256(f.read_bytes()).hexdigest() for f in files]
            check()
            results = []
            for file in files:
                dest = outputs / file.name
                os.link(file, dest)
                file.unlink()
                results.append(jobfiles.relative(dest))
            jobs.splice_progress(job['id'], wid, 1)
            return results, int((time.monotonic() - started) * 1000), extra
    except (OSError, ValueError, KeyError) as exc:
        raise JobFailure('bad_params', str(exc) if isinstance(exc, ValueError) else '训练文件或环境不可用，请重新预检') from exc
