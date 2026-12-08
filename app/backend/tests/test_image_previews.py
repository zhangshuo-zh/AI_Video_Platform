from io import BytesIO

from PIL import Image

from config import FILES_DIR
from test_asset_studio import _make_job


def _original(color: str) -> bytes:
    with BytesIO() as out:
        Image.new("RGB", (1600, 1200), color).save(out, "PNG", compress_level=0)
        return out.getvalue()


def test_private_thumbnails_keep_original_and_revalidate_both_sources(as_role, fresh_project):
    client = as_role("editor")
    project = fresh_project("editor")
    asset = client.post(f"/api/projects/{project}/assets", json={"kind": "prop", "name": "预览测试"}).json()
    image = _original("orange")
    saved = client.post(f"/api/assets/{asset['id']}/images", files={"file": ("ref.png", image, "image/png")})
    assert saved.status_code == 200, saved.text
    [path] = saved.json()["ref_images"]
    job = _make_job(project, "image", ["op:asset_image"], files={"candidate.png": image})
    current = client.get(f"/files/{path}?thumb=true")
    for source in (f"/files/{path}", f"/api/jobs/{job['id']}/artifacts/0"):
        thumb = client.get(source, params={"thumb": "true"})
        assert thumb.headers["content-type"] == "image/webp"
        assert len(thumb.content) < len(image) / 10
        with Image.open(BytesIO(thumb.content)) as small:
            assert small.size == (320, 240)
        headers = {"If-None-Match": thumb.headers["ETag"]}
        assert client.get(source, params={"thumb": "true"}, headers=headers).status_code == 304
        assert as_role("outsider").get(source, params={"thumb": "true"}, headers=headers).status_code == 404
        assert client.get(source).content == image
    (FILES_DIR / path).write_bytes(_original("blue"))
    updated = client.get(f"/files/{path}", params={"thumb": "true"},
                         headers={"If-None-Match": current.headers["ETag"]})
    assert updated.status_code == 200
    assert updated.headers["ETag"] != current.headers["ETag"]
    assert updated.content != current.content
