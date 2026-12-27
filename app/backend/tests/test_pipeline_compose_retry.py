"""成片重试须同时建立版本与作业，验收只认重试作业自己的成片。"""

from concurrent.futures import ThreadPoolExecutor
import json
import uuid

import pytest

import pipeline
import worker
from composition import ffmpeg_runner, service
from repositories.compositions import compositions
from repositories.content import shots
from repositories.jobs import jobs
from test_composition import _clip, _has_ffmpeg
from test_pipeline import V2_MINI, _nodes, _project, _sign_job, _template

pytestmark = pytest.mark.skipif(not _has_ffmpeg(), reason="成片重试需要本机 FFmpeg")


@pytest.fixture
def failed_export(people, clean_queue, monkeypatch, tmp_path):
    setup = _project(people, n_shots=1)
    pid, eid, user = setup["project_id"], setup["episode_id"], people["editor"]["id"]
    clip = _clip(pid, eid, setup["shot_ids"][0], user, "teal")
    _sign_job(clip["id"], setup, people)
    run = pipeline.create_run(pid, eid, _template(V2_MINI), user)
    job_id = _nodes(run)["compose"]["job_id"]
    with monkeypatch.context() as patch:
        patch.setattr(ffmpeg_runner, "FFMPEG_BIN", str(tmp_path / "ffmpeg-offline"))
        assert worker.run_once("w-compose-missing") == job_id
    assert jobs.get(job_id)["status"] == "failed"
    node = _nodes(pipeline.advance_run(run["id"]))["compose"]
    assert node["status"] == "failed" and node["retryable"]
    return setup, user, run["id"], node, compositions.by_job(job_id)


@pytest.mark.parametrize("entry", ["pipeline", "single", "batch"])
def test_合成失败重试保留旧版并验收新版本(failed_export, people, entry, as_role):
    setup, user, run_id, node, prior = failed_export
    original = jobs.get(node["job_id"])
    client = as_role("editor")
    retry_url = f"/api/jobs/{original['id']}/retry"
    submitted = None
    if entry == "single":
        response = client.post(retry_url)
        assert response.status_code == 202, response.text
        submitted = response.json()["id"]
    if entry == "batch":
        response = client.post(f"/api/projects/{setup['project_id']}/jobs/retry-failed",
                               json={"job_ids": [original["id"]]})
        assert response.status_code == 200, response.text
        submitted, = response.json()["job_ids"]
    retried = _nodes(pipeline.retry_node(node["id"], user))["compose"]
    jid = retried["job_id"]
    assert jid != original["id"]
    if submitted:
        assert jid == submitted
    assert client.post(retry_url).json()["id"] == jid
    assert worker.run_once("w-compose-retry") == jid
    assert jobs.get(jid)["status"] == "succeeded"
    result = pipeline.advance_run(run_id)
    nodes = _nodes(result)
    assert nodes["check_composition"]["status"] == "completed", nodes["check_composition"]["error_message"]
    assert nodes["review_composition"]["status"] == "waiting_review"
    assert nodes["review_composition"]["review_job_id"] == jid
    comp = compositions.by_job(jid)
    assert comp["id"] == nodes["check_composition"]["output"]["composition_id"]
    assert comp["version"] == prior["version"] + 1
    assert f"v{comp['version']}：" in jobs.get(jid)["prompt_snapshot"]
    assert comp["sha256"] == nodes["check_composition"]["output"]["sha256"]
    for key in ("project_id", "episode_id", "pipeline_run_id", "timeline_json", "params_json"):
        assert comp[key] == prior[key]
    assert json.loads(jobs.get(jid)["params_json"])["composition_id"] == comp["id"]
    assert len(compositions.list_for_project(setup["project_id"], setup["episode_id"])) == 2
    assert dict(compositions.by_job(original["id"])) == dict(prior)
    assert jobs.get(original["id"])["superseded_by_job_id"] == jid
    _sign_job(jid, setup, people)
    assert pipeline.advance_run(run_id)["status"] == "completed_with_errors"


@pytest.mark.parametrize("change", ["binding", "revision"])
def test_合成重试核验冻结快照及发布条件(failed_export, as_role, change):
    setup, user, run_id, node, prior = failed_export
    jid = node["job_id"]
    if change == "binding":
        compositions.bind_job(jid, {"composition_id": prior["id"] + 1})
    else:
        shots.update(setup["shot_ids"][0], "新镜头", "镜头已修改", 4.0, [])
    with pytest.raises(pipeline.PipelineConflict, match="快照|镜头"):
        pipeline.retry_node(node["id"], user)
    client = as_role("editor")
    assert client.post(f"/api/jobs/{jid}/retry").status_code == 409
    response = client.post(f"/api/projects/{setup['project_id']}/jobs/retry-failed", json={"job_ids": [jid]})
    assert response.json()["skipped_count"] == 1
    assert jobs.get(jid)["superseded_by_job_id"] is None
    assert len(compositions.list_for_project(setup["project_id"])) == 1
    assert _nodes(pipeline.run_view(run_id))["compose"]["status"] == "failed"


def test_合成重试回填失败整笔回滚(failed_export, monkeypatch):
    setup, user, run_id, node, prior = failed_export

    def crash(*args):
        raise RuntimeError("模拟成片回填失败")

    monkeypatch.setattr(compositions, "bind_job", crash)
    with pytest.raises(RuntimeError, match="回填失败"):
        pipeline.retry_node(node["id"], user)
    assert jobs.get(node["job_id"])["superseded_by_job_id"] is None
    assert jobs.retry_count(node["job_id"]) == 0
    assert dict(compositions.by_job(node["job_id"])) == dict(prior)
    assert len(compositions.list_for_project(setup["project_id"])) == 1
    assert _nodes(pipeline.run_view(run_id))["compose"]["retry_count"] == 0


@pytest.mark.parametrize("case", ["legacy", "binding"])
def test_旧版孤立重试及关联失配(failed_export, as_role, case):
    setup, user, run_id, node, prior = failed_export
    client = as_role("editor")
    retry_url = f"/api/jobs/{node['job_id']}/retry"
    if case == "legacy":
        jid = jobs.retry(jobs.get(node["job_id"]), user, composition_prompt="旧记录")["id"]
        assert not compositions.by_job(jid)
    else:
        jid = client.post(retry_url).json()["id"]
        compositions.bind_job(jid, {"composition_id": prior["id"]})
    assert client.post(retry_url).status_code == 409
    with pytest.raises(pipeline.PipelineConflict, match="匹配"):
        pipeline.retry_node(node["id"], user)
    assert jobs.retry_count(node["job_id"]) == 1
    assert jobs.get(node["job_id"])["superseded_by_job_id"] == jid


def test_手工成片_并发重试只建一版(failed_export, as_role):
    setup, user, run_id, node, prior = failed_export
    key = "manual-test-" + uuid.uuid4().hex
    pid, eid = setup["project_id"], setup["episode_id"]
    original = service.create(pid, eid, user, idempotency_key=key)
    jid = original["job_id"]
    assert jobs.request_cancel(jid)["status"] == "cancelled"

    def retry(_):
        client = as_role("editor")
        result = client.post(f"/api/jobs/{jid}/retry")
        assert result.status_code == 202, result.text
        return result.json()["id"]

    with ThreadPoolExecutor(max_workers=4) as executor:
        ids = list(executor.map(retry, range(4)))
    assert len(set(ids)) == 1
    new_jid = ids[0]
    assert worker.run_once("w-retry") == new_jid
    assert jobs.get(new_jid)["status"] == "succeeded"
    assert compositions.by_job(new_jid)["pipeline_run_id"] is None
    assert compositions.by_job(new_jid)["version"] == original["version"] + 1
    assert service.create(pid, eid, user, idempotency_key=key)["job_id"] == jid
    assert len(compositions.list_for_project(pid, eid)) == 3
