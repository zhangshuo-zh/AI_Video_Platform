"""本地镜头细查。只保存时间、位置与量化结果，不保存人脸向量和抽帧。"""
from __future__ import annotations

import base64
import hashlib
import importlib
import subprocess
from functools import lru_cache
from statistics import median
from threading import BoundedSemaphore

import config

MODELS = {
    "face_detection_yunet_2023mar.onnx": "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "face_recognition_sface_2021dec.onnx": "0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79",
}
SLOTS = BoundedSemaphore(2)
STEP = 125
LIMIT = 96


@lru_cache(maxsize=8)
def _verified(path, digest, stamp):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest() == digest


def _networks(cv):
    paths = []
    for name, expected in MODELS.items():
        path = config.SHOT_DETAIL_DIR / name
        if not path.is_file() or path.is_symlink():
            return None
        stat = path.stat()
        if stat.st_size > 48*1024*1024 or not _verified(path, expected, (stat.st_ino, stat.st_size, stat.st_mtime_ns)):
            return None
        paths.append(str(path))
    return (cv.FaceDetectorYN.create(paths[0], "", (320, 320), .82),
            cv.FaceRecognizerSF.create(paths[1], ""))


def _sample(path, info, start, end, np):
    # FFmpeg 按原容器及本地文件协议解码，固定帧数和输出字节数，不把外部文件交给 OpenCV 探测。
    width, height = int(info["width"]), int(info["height"])
    scale = 640 / max(width, height)
    w, h = max(2, round(width*scale)), max(2, round(height*scale))
    demux = "matroska" if path.suffix.lower() in (".webm", ".mkv") else "mov"
    cmd = [config.FFMPEG_BIN, "-nostdin", "-v", "error", "-threads", "2", "-filter_threads", "1",
           "-protocol_whitelist", "file", "-f", demux, "-ss", str(start/1000), "-i", str(path),
           "-map", "0:v:0", "-an", "-sn", "-t", str((end-start)/1000), "-vf",
           f"fps=8:round=up,scale={w}:{h}:flags=area,format=bgr24", "-frames:v", str(LIMIT),
           "-f", "rawvideo", "pipe:1"]
    raw = subprocess.run(cmd, timeout=24, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, h, w, 3)


def _face(pair, frame, np):
    detector, recognizer = pair
    h, w = frame.shape[:2]
    detector.setInputSize((w, h))
    boxes = detector.detect(frame)[1]
    if boxes is None or len(boxes) != 1:
        return None
    b = boxes[0]
    x, y, width, height = b[:4]
    eye = abs(b[6]-b[4])
    # 正侧脸的分数不可直接比较。过滤小脸、裁切脸和明显偏转，再做五点对齐。
    if (min(width, height) < 42 or b[-1] < .86 or x < 1 or y < 1 or x+width > w-1 or y+height > h-1
            or eye < .23*width or abs(b[8]-(b[4]+b[6])/2) > .52*eye):
        return None
    vector = recognizer.feature(recognizer.alignCrop(frame, b)).reshape(-1).copy()
    norm = float(np.linalg.norm(vector))
    if not np.isfinite(norm) or norm < 1e-6:
        return None
    return vector/norm, [round(float(v), 4) for v in (x/w, y/h, width/w, height/h)]


def _events(samples, end):
    events: list[dict] = []
    for item in samples:
        if not item["suspect"]:
            continue
        t = item["ms"]
        if events and events[-1]["end_ms"] == t:
            events[-1]["end_ms"] = min(t+STEP, end)
        else:
            events.append({"start_ms": t, "end_ms": min(t+STEP, end)})
    return [event for event in events if event["end_ms"]-event["start_ms"] >= 2*STEP]


def _identity(pair, masters, frames, start, end, cv, np):
    if not pair:
        return {"state": "unclear", "evidence": "本机人脸模型未安装或校验失败"}
    vectors = []
    for image in masters:
        mat = cv.imdecode(np.frombuffer(base64.b64decode(image), np.uint8), cv.IMREAD_COLOR)
        if mat is not None:
            face = _face(pair, mat, np)
            if face is not None:
                vectors.append(face[0])
    if not vectors:
        return {"state": "unclear", "evidence": "未取得单人、清晰且角度可比的角色母版"}
    samples = []
    features = []
    for i, mat in enumerate(frames):
        face = _face(pair, mat, np)
        if face is None:
            continue
        vector, box = face
        score = max(float(ref @ vector) for ref in vectors)
        samples.append(dict(ms=start+i*STEP, score=round(score, 3), box=box, suspect=False))
        features.append(vector)
    if len(samples) < 3:
        return dict(state="unclear", evidence=f"有效正脸 {len(samples)}/{len(frames)} 帧，侧脸、遮挡、小脸或多人不判定", samples=samples)
    strongest = sorted(range(len(samples)), key=lambda k: samples[k]["score"], reverse=True)[:3]
    peak = samples[strongest[0]]["score"]
    for item, f in zip(samples, features, strict=True):
        # 单个低分不作换脸依据。既要远离母版，也要远离本镜中与母版相符的面孔。
        local = median(float(f @ features[k]) for k in strongest)
        item["local_score"] = round(local, 3)
        item["suspect"] = bool(peak < .24 or (
            peak >= .46 and local < .40 and item["score"] < peak-.09))
    events = _events(samples, end)
    mid = median(s["score"] for s in samples)
    good = mid >= .43 and len(samples) >= .55*len(frames) and not any(s["suspect"] for s in samples)
    state = "risk" if events else "clear" if good else "unclear"
    note = {"clear": "可比帧未见明显漂移", "risk": "连续低匹配，核对角度与身份", "unclear": "证据不足，请对照母版"}[state]
    return dict(state=state, samples=samples, events=events, references=len(vectors),
                evidence=f"正脸 {len(samples)}/{len(frames)} 帧，母版余弦中位数 {mid:.2f}。{note}")


def _anchor(image, box):
    h, w = image.shape[:2]
    return [round(box[k]*n) for k, n in zip(("x", "y", "width", "height"), (w, h, w, h), strict=True)]


def _follow(cv, np, gray, anchor, rect, end, start):
    """双向光流估计平移，多尺度搜索；按局部纹理比对初始帧。丢失时只尝试局部重新捕获。"""
    x, y, tw, th = rect
    w, h = tw, th
    template = gray[anchor][y:y+h, x:x+w]
    if min(template.shape) < 14 or template.std() < 9:
        return []
    rows: list[dict] = []
    height, width = gray[anchor].shape
    for direction in (1, -1):
        left, top, w, h = x, y, tw, th
        lost = 0
        for i in range(anchor if direction == 1 else anchor-1, len(gray) if direction == 1 else -1, direction):
            t = start + STEP*i
            if t >= end:
                continue
            orig = gray[i]
            if i != anchor and not lost:
                prev = gray[i-direction]
                pts = cv.goodFeaturesToTrack(prev[top:top+h, left:left+w], 40, .015, 4)
                if pts is not None and len(pts) >= 5:
                    pts += np.array([left, top], np.float32)
                    nxt, status, _ = cv.calcOpticalFlowPyrLK(prev, orig, pts, None)
                    back, valid, _ = cv.calcOpticalFlowPyrLK(orig, prev, nxt, None)
                    ok = (status.ravel() & valid.ravel()).astype(bool) & (np.linalg.norm((back-pts)[:, 0], axis=1) < 2.)
                    if ok.sum() >= 4:
                        dx, dy = np.median((nxt-pts)[ok, 0], axis=0)
                        if abs(dx) < w and abs(dy) < h:
                            left += round(float(dx))
                            top += round(float(dy))
            pad = max(6, round(min(w, h)*(.7 if lost else .25)))
            left, top = max(0, min(width-w, left)), max(0, min(height-h, top))
            x0, y0 = max(0, left-pad), max(0, top-pad)
            search = orig[y0:top+h+pad, x0:left+w+pad]
            score = -1.
            best = (left, top, w, h)
            for k in (1., .93, 1.07, .85, 1.15):
                sw, sh = round(w*k), round(h*k)
                if not (.62*tw <= sw <= 1.60*tw and .62*th <= sh <= 1.60*th):
                    continue
                if min(sw, sh) < 12 or sw > search.shape[1] or sh > search.shape[0]:
                    continue
                scaled = cv.resize(template, (sw, sh))
                _, value, _, loc = cv.minMaxLoc(cv.matchTemplate(search, scaled, cv.TM_CCOEFF_NORMED))
                if value > score:
                    score, best = value, (x0+loc[0], y0+loc[1], sw, sh)
                if score > .88:
                    break
            if score >= .50:
                left, top, w, h = best
                lost = 0
            else:
                lost += 1
            if lost > 0 and i != anchor:
                # 重捕前保留最后一次可靠框作为搜索中心，不把无关背景锁成新目标。
                if rows and rows[-1].get("reliable") and rows[-1]["ms"] == t-direction*STEP:
                    left, top = [round(a*b) for a, b in zip(rows[-1]["box"][:2], (width, height), strict=True)]
            box = [round(a, 4) for a in (left/width, top/height, w/width, h/height)]
            rows.append(dict(ms=t, score=round(score, 3), box=box, reliable=not lost, suspect=bool(lost and (score < .38 or orig[top:top+h, left:left+w].std() < 8))))
    return sorted(rows, key=lambda s: s["ms"])


def _track(cv, np, frames, gray, box, start, end):
    anchor = min(len(gray)-1, round((box["at_ms"]-start)/STEP))
    if not start <= box["at_ms"] < min(end, start+len(gray)*STEP) or anchor < 0:
        return dict(state="unclear", evidence="起点不在抽查区间内")
    samples = _follow(cv, np, gray, anchor, _anchor(gray[anchor], box), end, start)
    if len(samples) < 3:
        return dict(state="unclear", evidence="局部过小、纹理不足或有效帧过少，请换一帧框选")
    def chroma(s):
        frame = frames[(s["ms"]-start)//STEP]
        h, w = frame.shape[:2]
        x, y, a, b = [round(val*n) for val, n in zip(s["box"], (w, h, w, h), strict=True)]
        tile = cv.resize(frame[y:y+b, x:x+a], (12, 12))
        return cv.cvtColor(tile, cv.COLOR_BGR2Lab)[:, :, 1:].astype(np.float32)
    ref = chroma(samples[anchor])
    for s in samples:
        if s["reliable"]:
            delta = np.linalg.norm(chroma(s)-ref, axis=2)
            s["color_delta"] = round(float(np.median(delta)), 1)
            s["suspect"] = s["color_delta"] > 32
    n = sum(s["reliable"] for s in samples)
    events = _events(samples, end)
    # 只有两端可回到同一特征，才将中间断裂作为异常候选。持续遮挡、转身均交给人工。
    reliable = [s["ms"] for s in samples if s["reliable"] and not s["suspect"]]
    bounded = [e for e in events if reliable and min(reliable) < e["start_ms"] and max(reliable) >= e["end_ms"]]
    state = "risk" if bounded else "clear" if n >= .85*len(samples) and not events else "unclear"
    note = {"clear": "纹理连续", "risk": "局部纹理中断或色差突变，请排除遮挡、光效", "unclear": "跟踪不稳定，请检查遮挡和转动"}[state]
    return dict(state=state, evidence=f"稳定跟踪 {n}/{len(samples)} 帧。{note}", samples=samples, events=bounded)


def _camera(cv, np, gray, start, end):
    """只在声明固定机位时检查两侧背景是否同向移动，忽略单侧人物/波浪。"""
    height, width = gray[0].shape
    side = round(width*.26)
    mask = np.zeros_like(gray[0])
    mask[:, :side] = mask[:, -side:] = 255
    x = y = 0.
    rows: list[dict] = []
    valid = 0
    for i, (a, b) in enumerate(zip(gray, gray[1:]), 1):
        pts = cv.goodFeaturesToTrack(a, 160, .012, 6, mask=mask)
        if pts is None or len(pts) < 12:
            continue
        moved, ok, _ = cv.calcOpticalFlowPyrLK(a, b, pts, None)
        back, ret, _ = cv.calcOpticalFlowPyrLK(b, a, moved, None)
        keep = (ok & ret).ravel().astype(bool) & (np.linalg.norm((back-pts)[:, 0], axis=1) < 1.5)
        delta = (moved-pts)[:, 0]
        left = delta[keep & (pts[:, 0, 0] < side)]
        right = delta[keep & (pts[:, 0, 0] >= width-side)]
        if min(len(left), len(right)) < 6:
            continue
        l, r = np.median(left, axis=0), np.median(right, axis=0)
        if np.linalg.norm(l-r) > max(3., .5*float(np.linalg.norm(l+r))):
            continue
        dx, dy = (l+r)*.5
        x += float(dx)
        y += float(dy)
        valid += 1
        shift = max(abs(x)/width, abs(y)/height)
        rows.append(dict(ms=start+i*STEP, shift=round(shift, 4), suspect=bool(shift > .04)))
    events = _events(rows, end)
    peak = max((s["shift"] for s in rows), default=0)
    state = "risk" if events else "clear" if valid >= max(4, (len(gray)-1)*.75) and peak < .02 else "unclear"
    hint = {"risk": "疑似跟拍或背景漂移", "clear": "未见明显平移", "unclear": "证据不足"}[state]
    return dict(state=state, samples=rows, events=events, peak=peak,
                evidence=f"两侧背景有效匹配 {valid}/{len(gray)-1} 次，累计偏移峰值 {peak:.1%}。{hint}，请核对固定景物")


def analyze(path, info, start, end, masters, boxes, fixed=False):
    if not SLOTS.acquire(blocking=False):
        return dict(note="细查任务较多，请稍后重试")
    try:
        cv = importlib.import_module("cv2")
        np = importlib.import_module("numpy")
        cv.setNumThreads(1)
        try:
            frames = _sample(path, info, start, end, np)
            if len(frames) == 0:
                return dict(note="未读到有效画面")
            checks = {}
            if masters:
                checks["identity"] = _identity(_networks(cv), masters, frames, start, end, cv, np)
            if boxes or fixed:
                gray = [cv.cvtColor(mat, cv.COLOR_BGR2GRAY) for mat in frames]
                if fixed:
                    checks["camera"] = _camera(cv, np, gray, start, end)
                for box in boxes:
                    checks[box["kind"]] = _track(cv, np, frames, gray, box, start, end)
            return dict(checks=checks, samples=len(frames), step_ms=STEP, start_ms=start,
                        end_ms=min(end, start+STEP*len(frames)))
        except cv.error:
            return dict(note="本机特征分析失败，检查权重与图像")
    except (ImportError, OSError, ValueError, subprocess.SubprocessError):
        return dict(note="本机细查组件不可用，请检查 OpenCV、NumPy 和解码器")
    finally:
        SLOTS.release()
