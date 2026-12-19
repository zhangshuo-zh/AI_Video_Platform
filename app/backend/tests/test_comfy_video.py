"""分槽绑定、视频结果与重试的故障边界。"""
import io
import json
from pathlib import Path

import pytest

import adapters
import comfy_media
import engine_http_run as engine
from comfy_contract import SLOTS
from runners_pkg.comfyui_workflow import _comfyui_workflow_payload as graph

ENDPOINT = "http://127.0.0.1:8188"


def errors(params, capability="video"):
    adapter = adapters.find(capability, "local", "comfyui")
    return adapters.validate_params(adapter, adapter.models[0].code, params)


def loaders(*tokens):
    return json.dumps({str(i): {"class_type": "LoadImage", "inputs": {"image": token}}
                       for i, token in enumerate(tokens)})


def test_first_and_last_frames():
    p = dict(image="a", last_frame_image="b", seed=121104, frames=33)
    assert not errors(p)
    workflow = graph("回眸", p, init_filename=SLOTS["image"], video=True)
    assert workflow["5"]["inputs"]["end_image"] == ["7", 0]
    assert workflow["5"]["inputs"]["start_image"] == ["6", 0]
    assert workflow["11"]["inputs"]["noise_seed"] == workflow["12"]["inputs"]["noise_seed"] == 121104
    assert workflow["18"]["class_type"] == "SaveVideo"
    assert "end_image" not in graph("海岸", {"image": "a"}, video=True)["5"]["inputs"]
    for invalid in [dict(image=""), dict(image2="b"), dict(frames=32), dict(width=808), dict(output_node="17")]:
        assert errors({**p, **invalid})


def test_ltx_av_template():
    path = Path(__file__).resolve().parents[2] / "frontend/workflows/ltx-av.json"
    p = dict(image="x", workflow_json=path.read_text(), frames=89, fps=24, seed=121104, output_node="42")
    assert not errors(p)
    flow = graph("雨夜", p, init_filename=SLOTS["image"], video=True)
    create = flow[flow["42"]["inputs"]["video"][0]]["inputs"]
    assert create["fps"] == 24 and create["audio"]
    assert "{{" not in json.dumps(flow)
    assert errors({**p, "last_frame_image": "y"})


def test_qwen_and_unbound_inputs():
    p = {"image": "one", "image2": "two", "image3": "three", "checkpoint": "qwen_image_2.1_x"}
    assert not errors(p, "image")
    workflow = graph("人设", p, init_filename=SLOTS["image"])
    for i, name in enumerate(("image", "image2", "image3"), 1):
        key = workflow["5"]["inputs"][f"images.image_{i}"][0]
        assert workflow[key]["inputs"]["image"] == SLOTS[name]
    assert errors({**p, "checkpoint": "unsupported"}, "image")
    assert errors({"workflow_json": loaders("a.png", "b.png"), "image": "x"})
    assert errors({"workflow_json": loaders("{{image}}", "{{image2}}"), "image": "x"})
    assert errors({"workflow_json": loaders("{{image4}}")})
    assert errors({"workflow_json": loaders("{{image}}.png"), "image": "x"})
    assert graph("legacy", {"workflow_json": loaders("a.png")}, init_filename="x")["0"]["inputs"]["image"] == "x"


def test_multiple_uploads_and_static_nodes(monkeypatch, tmp_path):
    params = dict(workflow_json=loaders("{{image2}}", "{{image}}", "static.png", "{{last_frame_image}}",
                                       "{{image3}}", "{{image}}"))
    refs = {}
    for k in SLOTS:
        (tmp_path / k).write_bytes(b"x")
        refs[k] = str(tmp_path / k)
    params.update(refs)
    assert not errors(params)
    init = refs.pop("image")
    uploads = []
    prompt = {}

    def upload(endpoint, path, headers, timeout):
        uploads.append(path.name)
        return path.name + ".png"

    def submit(req, timeout):
        prompt.update(json.loads(req.data)["prompt"])
        return io.BytesIO(b'{"prompt_id": "task"}')

    monkeypatch.setattr(engine, "_comfyui_upload_image", upload)
    monkeypatch.setattr(engine.safenet, "safe_urlopen", submit)
    wf = graph("pose", params, init_filename=SLOTS["image"], video=True)
    assert engine._submit_comfyui({"init_image": init, "reference_images": refs}, wf, ENDPOINT,
                                  tmp_path / "r", {}, 5) == ("task", [])
    assert sorted(uploads) == sorted(SLOTS)
    assert [v["inputs"]["image"] for v in prompt.values()] == [
        "image2.png", "image.png", "static.png", "last_frame_image.png", "image3.png", "image.png"]


@pytest.mark.parametrize("field", ["videos", "images", "gifs"])
def test_choose_final_output(field):
    entry = {"outputs": {"1": {field: [{"filename": "thumb.png"}, {"filename": "a.mp4"}]},
                         "2": {field: [{"filename": "tmp.mp4", "type": "temp"}, {"filename": "b.mp4"}]}}}
    with pytest.raises(ValueError):
        comfy_media.select_video(entry, "")
    assert comfy_media.select_video(entry, "2")["filename"] == "b.mp4"


@pytest.mark.parametrize("lost", [False, True])
def test_resume_video_never_reposts(tmp_path, monkeypatch, lost):
    queries = []

    def reply(req, timeout):
        assert req.get_method() == "GET"
        queries.append(req.selector)
        if req.selector == "/queue":
            return io.BytesIO(b'{"queue_running": [], "queue_pending": []}')
        if req.selector.startswith("/view?"):
            assert "good.mp4" in req.selector
            return io.BytesIO(b"test")
        if lost or len(queries) == 1:
            return io.BytesIO(b"{}")
        partial = len(queries) == 3
        return io.BytesIO(json.dumps({"old": {"status": {"completed": not partial},
            "outputs": {"1": {"images": [{"filename": "early.mp4" if partial else "good.mp4"}]}}}}).encode())

    monkeypatch.setattr(engine.safenet, "safe_urlopen", reply)
    monkeypatch.setattr(comfy_media, "receive_video", lambda path, blob: {})
    receipt = tmp_path / "receipt.json"
    spec = {"media": "video", "workflow": {"1": {}}, "resume_prompt_id": "old",
            "poll_interval": .02, "poll_timeout": 1}
    assert engine._run_comfyui(spec, ENDPOINT, tmp_path / "out.mp4", receipt) == int(lost)
    data = json.loads(receipt.read_text())
    assert data["prompt_id"] == "old"
    assert data["error"] == ("comfyui_resume_lost" if lost else "")


def test_invalid_video_never_published(tmp_path):
    out = tmp_path / "out.mp4"
    with pytest.raises(ValueError):
        comfy_media.receive_video(out, b"not a video")
    assert not out.exists()
