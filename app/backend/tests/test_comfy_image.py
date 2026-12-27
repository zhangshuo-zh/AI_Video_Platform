"""参考图必须参与成图，收件必须取回成图。只替代 ComfyUI 的 HTTP 传输。"""
import io
import json
from urllib.parse import parse_qs, urlsplit

import pytest

import adapters
import engine_http_run as engine


def node(kind, **inputs):
    return {"class_type": kind, "inputs": inputs}


def errors(workflow, **params):
    adapter = adapters.find("image", "local", "comfyui")
    return adapters.validate_params(adapter, "comfyui-workflow", {
        "workflow_json": json.dumps(workflow), "image": "ref.png", **params})


@pytest.mark.parametrize("token", ["{{image}}", "__UPLOADED_IMAGE__", "legacy.png"])
def test_upload_only_reaches_preview(token):
    workflow = {
        "a": node("LoadImage", image=token),
        "b": node("PreviewImage", images=["a", 0]),
        "c": node("EmptyImage"),
        "d": node("SaveImage", images=["c", 0], filename_prefix=["a", 0]),
    }
    assert errors(workflow) == ["工作流参考图 image 未连接到 SaveImage 的成图路径"]
    workflow["c"] = node("ImageScale", image=["a", 0])
    assert not errors(workflow)


def test_distinct_slots_reach_any_save_image_and_duplicates_are_allowed():
    workflow = {
        "1": node("LoadImage", image="{{image}}"),
        "2": node("LoadImage", image="__UPLOADED_IMAGE2__"),
        "3": node("LoadImage", image="static.png"),
        "4": node("LoadImage", image="{{image}}"),
        "5": node("CustomComposite", one=["4", 0], two=["3", 0]),
        "6": node("SaveImage", images=["5", 0]),
        "7": node("SaveImage", images=["3", 0]),
    }
    assert errors(workflow, image2="two.png") == ["工作流参考图 image2 未连接到 SaveImage 的成图路径"]
    workflow["7"]["inputs"]["images"] = ["2", 0]
    assert not errors(workflow, image2="two.png")


def test_only_real_links_count_and_cycles_terminate():
    workflow = {
        "ref": node("LoadImage", image="{{image}}"),
        "loop": node("Custom", other=["loop", 0], text=["ref", "0"], options=[{}, 0]),
        "save": node("SaveImage", images=["loop", 0]),
    }
    assert errors(workflow) == ["工作流参考图 image 未连接到 SaveImage 的成图路径"]


def test_custom_output_without_save_image_retains_contract():
    workflow = {"a": node("LoadImage", image="{{image}}"), "b": node("CustomOutput")}
    assert not errors(workflow)
    assert any("未绑定 image2" in message for message in errors(workflow, image2="extra.png"))


WORKFLOW = {"1": node("EmptyImage"), "11": node("SaveImage", images=["1", 0]),
            "12": node("PreviewImage", images=["1", 0])}
PREVIEW = {"filename": "temp.png", "type": "temp"}
FINAL = {"filename": "final.png", "type": "output"}
OTHER = {"filename": "other.png", "type": "output"}


def collect(tmp_path, monkeypatch, history, workflow=WORKFLOW, *, resume=False, expected="final.png",
            upload_refs=False):
    sent = []
    entries = iter(history)
    png = b"\x89PNG\r\n\x1a\n" + bytes(64)

    def reply(req, timeout):
        url = urlsplit(req.full_url)
        sent.append(url.path)
        if url.path == "/upload/image":
            return io.BytesIO(json.dumps({"name": f"ref-{len(sent)}.png"}).encode())
        if url.path == "/prompt":
            assert not resume
            assert json.loads(req.data)["prompt"] == workflow
            if upload_refs:
                assert workflow["1"]["inputs"]["image"] == "ref-1.png"
                assert workflow["2"]["inputs"]["image"] == "ref-2.png"
            return io.BytesIO(b'{"prompt_id":"task"}')
        if url.path == "/history/task":
            return io.BytesIO(json.dumps({"task": next(entries)}).encode())
        assert url.path == "/view"
        assert expected and parse_qs(url.query)["filename"] == [expected]
        assert parse_qs(url.query)["type"] == ["output"]
        return io.BytesIO(png)

    monkeypatch.setattr(engine.safenet, "safe_urlopen", reply)
    spec = {"workflow": workflow, "poll_interval": 0.02, "poll_timeout": 1}
    if upload_refs:
        image = tmp_path / "ref.png"
        second = tmp_path / "second.png"
        image.write_bytes(png)
        second.write_bytes(png)
        spec.update(init_image=str(image), reference_images={"image2": str(second)})
    if resume:
        spec["resume_prompt_id"] = "task"
    out, receipt = tmp_path / "out.png", tmp_path / "receipt.json"
    code = engine._run_comfyui(spec, "http://127.0.0.1:8188", out, receipt)
    result = json.loads(receipt.read_text())
    assert result["prompt_id"] == "task"
    assert sent.count("/history/task") == len(history)
    if expected:
        assert (code, result["filename"], out.read_bytes()) == (0, expected, png)
    else:
        assert (code, result["error"]) == (1, "comfyui_image_output")
        assert "正式成图" in result["message"]
        assert not out.exists() and "/view" not in sent


@pytest.mark.parametrize("early", [PREVIEW, OTHER, {"filename": "legacy.png"}])
def test_collect_single_save_image_even_if_other_node_first(tmp_path, monkeypatch, early):
    collect(tmp_path, monkeypatch, [{"status": {"completed": True},
        "outputs": {"12": {"images": [early]}, "11": {"images": [FINAL]}}}])


@pytest.mark.parametrize("outputs", [
    {"12": {"images": [PREVIEW]}},
    {"12": {"images": [OTHER]}},
    {"12": {"images": [OTHER]}, "11": {"images": [PREVIEW]}},
    {"99": {"images": [OTHER]}},
])
def test_missing_final_never_publishes_other_node(tmp_path, monkeypatch, outputs):
    collect(tmp_path, monkeypatch, [{"status": {"completed": True},
        "prompt": [1, "task", WORKFLOW, {}, ["11", "12"]], "outputs": outputs}], expected=None)


def test_resume_uses_original_graph_and_waits_for_completion(tmp_path, monkeypatch):
    prompt = [1, "task", WORKFLOW, {}, ["11", "12"]]
    collect(tmp_path, monkeypatch, [
        {"prompt": prompt, "status": {"completed": False}, "outputs": {"11": {"images": [OTHER]}}},
        {"prompt": prompt, "status": {"completed": True},
         "outputs": {"12": {"images": [OTHER]}, "11": {"images": [FINAL]}}},
    ], {"12": node("SaveImage")}, resume=True)


@pytest.mark.parametrize("outputs", [
    {"12": {"images": [OTHER]}},
    {"99": {"images": [PREVIEW, OTHER]}},
])
def test_known_node_or_preview_never_uses_legacy_fallback(tmp_path, monkeypatch, outputs):
    collect(tmp_path, monkeypatch, [{"status": {"status_str": "success"}, "outputs": outputs}], expected=None)


def test_custom_output_never_publishes_temp(tmp_path, monkeypatch):
    collect(tmp_path, monkeypatch, [{"status": {"completed": True}, "outputs": {
        "12": {"images": [PREVIEW]}}}], {"12": node("CustomSave")}, expected=None)


def test_single_save_image_skips_temp_in_same_batch(tmp_path, monkeypatch):
    collect(tmp_path, monkeypatch, [{"outputs": {"11": {"images": [PREVIEW, FINAL]}}}])


@pytest.mark.parametrize("case", ["all", "missing-all", "split", "equal"])
def test_multi_save_keeps_best_reference_coverage_after_upload(tmp_path, monkeypatch, case):
    workflow = {
        "1": node("LoadImage", image="__UPLOADED_IMAGE__"),
        "2": node("LoadImage", image="__UPLOADED_IMAGE2__"),
        "3": node("LoadImage", image="static.png"),
        "4": node("CustomComposite", source=["1", 0], destination=["2", 0]),
        "10": node("SaveImage", images=["3", 0]),
        "11": node("SaveImage", images=["4" if case == "equal" else "1", 0]),
        "12": node("SaveImage", images=["2" if case == "split" else "4", 0]),
    }
    assert not errors(workflow, image2="second.png")
    outputs = {"10": {"images": [OTHER]}, "11": {"images": [OTHER]}, "12": {"images": [FINAL]}}
    if case == "missing-all":
        outputs["12"] = {"images": [PREVIEW]}
    elif case in ("split", "equal"):
        # 无法唯一确定时，取覆盖相同的首个正式输出，不能收与上传无关的 10。
        outputs["11"], outputs["12"] = outputs["12"], outputs["11"]
    collect(tmp_path, monkeypatch, [{"status": {"completed": True}, "outputs": outputs}], workflow,
            upload_refs=True, expected=None if case == "missing-all" else "final.png")


@pytest.mark.parametrize("case", ["same", "renumbered", "tokens", "partial-overlap"])
def test_resume_multi_save_never_guesses_from_partial_node_overlap(tmp_path, monkeypatch, case):
    current = {"1": node("LoadImage", image="__UPLOADED_IMAGE__"),
               "2": node("LoadImage", image="__UPLOADED_IMAGE2__"),
               "8": node("SaveImage", images=["1", 0]), "9": node("SaveImage", images=["2", 0])}
    original = {
        "1": node("LoadImage", image="a.png"),
        "2": node("LoadImage", image="b.png"),
        "3": node("CustomComposite", source=["1", 0], destination=["2", 0]),
        "10": node("SaveImage", images=["1", 0]),
        "11": node("SaveImage", images=["3", 0]),
    }
    if case == "renumbered":
        del current["2"], original["2"]
        current["9"]["inputs"]["images"] = ["1", 0]
        original["1"] = node("EmptyImage")
        original["3"] = node("LoadImage", image="uploaded.png")
    elif case in ("tokens", "partial-overlap"):
        original["7"] = original.pop("2")
        original["3"]["inputs"]["destination"] = ["7", 0]
        if case == "tokens":
            original["1"] = current["1"]
            original["7"] = current["2"]
    entry = {"status": {"completed": True}, "prompt": [1, "task", original, {}, ["10", "11"]],
             "outputs": {"10": {"images": [OTHER]}, "11": {"images": [FINAL]}}}
    collect(tmp_path, monkeypatch, [entry], current, resume=True,
            expected=None if case == "partial-overlap" else "final.png")


@pytest.mark.parametrize("workflow", [
    {"12": node("CustomSave")},
    {"12": node("SaveImage"), "11": node("SaveImage")},
])
def test_ambiguous_nodes_prefer_explicit_output_over_untyped_and_temp(tmp_path, monkeypatch, workflow):
    collect(tmp_path, monkeypatch, [{"outputs": {
        "12": {"images": [{"filename": "legacy.png"}]}, "11": {"images": [PREVIEW, FINAL]}}}], workflow)


def test_custom_untyped_legacy_receipt_preserves_order(tmp_path, monkeypatch):
    collect(tmp_path, monkeypatch, [{"outputs": {
        "12": {"images": [{"filename": "legacy.png"}, {"filename": "second.png"}]}}}],
        {"12": node("CustomSave")}, expected="legacy.png")
