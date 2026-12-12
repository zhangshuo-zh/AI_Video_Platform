"""图片清理以完整路径为准，索引只缩小复查范围。"""
import json
import sqlite3

import pytest

import db
import migrate
from repositories.content import assets


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    monkeypatch.setattr(migrate, "DB_PATH", path)
    monkeypatch.setattr(db, "DB_PATH", path)
    migrations = migrate._discover()
    with monkeypatch.context() as patch:
        patch.setattr(migrate, "_discover", lambda: [(v, p) for v, p in migrations if v <= 80])
        migrate.migrate(verbose=False)
    with db.get_conn() as conn:
        conn.execute("INSERT INTO app_user(username,display_name,password_hash) VALUES('owner','Owner','test')")
        conn.execute("INSERT INTO project(name,owner_id) VALUES('Old',1)")
        conn.execute("INSERT INTO asset(kind,name,ref_images) VALUES('prop','旧图',?)",
                     (json.dumps(["old/图.png", "old/图.png"]),))
        conn.execute("INSERT INTO asset_variant(asset_id,variant_type,name,ref_images) VALUES(1,'prop_form','旧形态',?)",
                     (json.dumps(["v/" + "x" * 60]),))
        conn.execute("""INSERT INTO job(project_id, capability, kind, execution_mode, provider_code, model_code,
                        params_json) VALUES(1,'video','video_local','local','mock','mock',?)""",
                     (json.dumps({"nested": [{"file": "/api/files/ref/一.png"}]}),))
    assert migrate.migrate(verbose=False) >= 1
    assert migrate.migrate(verbose=False) == 0
    return path


def test_index_upgrade_and_collision(catalog):
    assert assets.image_reference_state("old/图.png") is True
    assert assets.image_reference_state("v/" + "x" * 60) is True
    assert assets.image_reference_state("other/" + "x" * 60) is False
    assert assets.image_reference_state("ref/一.png") is True
    with db.get_conn() as conn:
        conn.execute("DELETE FROM asset WHERE id=1")
        conn.execute("DELETE FROM job WHERE id=1")
        assert conn.execute("SELECT count(*) FROM image_reference").fetchone()[0] == 0
    assert assets.image_reference_state("old/图.png") is False


def test_index_invalid_and_rollback(catalog):
    with pytest.raises(RuntimeError, match="rollback"):
        with db.transaction() as conn:
            conn.execute("UPDATE asset SET ref_images='broken'")
            assert assets.image_reference_state("old/图.png") is None
            assert assets.image_reference_state("v/" + "x" * 60) is True
            raise RuntimeError("rollback")
    assert assets.image_reference_state("old/图.png") is True
    with db.get_conn() as conn:
        conn.execute("UPDATE asset_variant SET ref_images='{}'")
    assert assets.image_reference_state("missing/file.png") is None
    with db.get_conn() as conn:
        conn.execute("UPDATE asset_variant SET ref_images=?", (json.dumps(["other/1.png"]),))
    assert assets.image_reference_state("missing/file.png") is False
    assert assets.image_reference_state("other/1.png") is True


def test_index_step_and_job_transitions(catalog):
    with db.get_conn() as conn:
        conn.execute("""INSERT INTO asset_generation_batch(project_id,asset_id,request_key,request_json)
                        VALUES(1,1,'key','{}')""")
        conn.execute("""INSERT INTO asset_generation_step(batch_id,position,purpose,label,depends_on_first,request_json)
                        VALUES(1,0,'a','a',0,?)""", (json.dumps({"params": {"image": "step/a.png"}}),))
        conn.execute("UPDATE job SET params_json=?,resources_json=?",
                     (json.dumps({"file": "bare.png"}), json.dumps({"private": {"last_frame_image": "end/a.png"}})))
    assert assets.image_reference_state("step/a.png") is True
    assert assets.image_reference_state("bare.png") is True
    assert assets.image_reference_state("ref/一.png") is False
    assert assets.image_reference_state("end/a.png") is False
    with db.get_conn() as conn:
        conn.execute("UPDATE asset_generation_step SET job_id=1")
        conn.execute("UPDATE job SET status='succeeded'")
    assert assets.image_reference_state("step/a.png") is False
    assert assets.image_reference_state("end/a.png") is True
    with db.get_conn() as conn:
        conn.execute("UPDATE job SET resources_json='{}'")
        conn.execute("UPDATE asset_generation_step SET request_json=?",
                     (json.dumps({"params": {"image": "step/new.png"}}),))
        conn.execute("UPDATE asset_generation_step SET job_id=NULL")
    assert assets.image_reference_state("step/new.png") is True
    with db.get_conn() as conn:
        conn.execute("UPDATE asset_generation_step SET status='superseded'")
    assert assets.image_reference_state("step/new.png") is False
    with db.get_conn() as conn:
        conn.execute("UPDATE asset_generation_step SET status='failed'")
    assert assets.image_reference_state("end/a.png") is False
    assert assets.image_reference_state("step/new.png") is True


def test_index_lookup_has_bounded_sql_work(catalog):
    # 固定 SQLite 指令预算同时拦住全表扫描和逐行送回 Python 的退化。
    with db.get_conn() as conn:
        conn.executemany("INSERT INTO asset(kind,name,ref_images) VALUES('prop',?,?)",
                         [(f"p{i}", json.dumps([f"refs/{i}.png"])) for i in range(2000)])
        conn.executemany("""INSERT INTO job(project_id, capability, kind, execution_mode, provider_code, model_code,
                            params_json) VALUES(1,'video','video_local','local','mock','mock',?)""",
                         [(json.dumps({"file": f"jobs/{i}.png"}),) for i in range(2000)])
    with db.transaction() as conn:
        conn.set_progress_handler(lambda: 1, 10000)
        try:
            assert assets.image_reference_state("refs/missing.png") is False
            assert assets.image_reference_state("jobs/1999.png") is True
        except sqlite3.OperationalError as exc:
            pytest.fail(f"引用查询超出指令预算或执行失败 {exc}")
        finally:
            conn.set_progress_handler(None, 0)
