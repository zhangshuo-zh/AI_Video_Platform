"""Pixel-level repair evidence is a read-only, three-image contract."""
from io import BytesIO

from PIL import Image
import pytest

from services.training_pkg import repair_evidence as evidence, training_images as images


def encoded(image, fmt='PNG', **options):
    data = BytesIO()
    image.save(data, fmt, **options)
    return data.getvalue()


def pair():
    before = Image.new('RGB', (320, 256))
    after = before.copy()
    mask = Image.new('L', before.size)
    # Two disconnected parts. The bounding box spans the full canvas.
    mask.paste(255, (0, 0, 2, 1))
    mask.putpixel((319, 255), 255)
    after.putpixel((0, 0), (0, 0, 1))
    after.putpixel((319, 255), (2, 3, 3))
    return before, after, mask


def test_proofs_anchor_all_inputs_and_count_each_changed_pixel_once():
    before, after, mask = pair()
    assert evidence.compare(before, after, mask) == dict(
        before_proof=images.image_digest(before), after_proof=images.image_digest(after),
        mask_proof=images.image_digest(mask), width=320, height=256, box=[0, 0, 320, 256],
        mask_pixels=3, changed=2, inside_changed=2, outside_changed=0, inside_mae=1.0, status='review',
    )
    result = evidence.compare(before, before, mask)
    assert result['changed'] == result['inside_mae'] == 0 and result['status'] == 'unchanged'
    mask.putpixel((1, 0), 0)
    changed = evidence.compare(before, after, mask)
    assert changed['mask_proof'] != result['mask_proof'] and changed['inside_mae'] == 1.5


@pytest.mark.parametrize('also_inside', [True, False])
def test_dark_one_channel_edits_inside_the_box_but_outside_the_mask_are_leaks(also_inside):
    before, after, mask = pair()
    if not also_inside:
        after = before.copy()
    after.putpixel((2, 0), (0, 1, 0))
    result = evidence.compare(before, after, mask)
    assert result['status'] == 'leak' and result['outside_changed'] == 1
    assert result['inside_changed'] == 2 * also_inside
    assert result['inside_mae'] == int(also_inside)


def test_edit_limit_is_applied_to_pixels_not_mask_bounds():
    a, b, mask = pair()
    with pytest.raises(ValueError, match='画幅'):
        evidence.compare(a, b, mask.transpose(Image.Transpose.ROTATE_90))
    with pytest.raises(ValueError, match='灰度'):
        evidence.compare(a, b, mask.convert('RGB'))
    with pytest.raises(ValueError, match='不能为空'):
        evidence.compare(a, b, Image.new('L', a.size))
    mask.paste(255, (0, 0, 80, 256))
    mask.putpixel((319, 255), 0)
    assert evidence.compare(a, b, mask)['box'] == [0, 0, 80, 256]
    mask.putpixel((80, 0), 255)
    with pytest.raises(ValueError, match='四分之一'):
        evidence.compare(a, b, mask)


def test_three_file_api_requires_opaque_binary_mask_and_preserves_the_project(as_role, fresh_project, monkeypatch):
    project = fresh_project()
    endpoint = f'/api/workbench/{project}/training'
    url = endpoint + '/repair-evidence'
    a, b, mask = pair()
    files = {name: (name + '.png', encoded(image.convert('RGBA')))
             for name, image in [('before', a), ('after', b), ('mask', mask)]}
    monkeypatch.setattr(images, 'recognize', lambda *a: pytest.fail('unexpected inference'))
    with as_role('viewer') as c:
        assert c.post(url, files=files).status_code == 403
    with as_role('admin') as c:
        assert c.post(url, files=dict(before=files['before'], after=files['after'])).status_code == 422
        expected = evidence.compare(a, b, mask)
        response = c.post(url, files=files)
        assert response.status_code == 200 and response.json() == expected
        assert c.post(url.replace(str(project) + '/training', '999999999/training'), files=files).status_code == 404

        for name, content in [
            ('before', b'not an image'),
            ('before', encoded(Image.new('RGBA', a.size, (255, 255, 255, 254)))),
            ('after', encoded(Image.new('RGB', (256, 256)))),
            ('after', encoded(Image.new('RGB', (255, 256)))),
            ('mask', encoded(mask, transparency=0)),
            ('mask', encoded(Image.new('RGB', a.size, (0, 0, 1)))),
            ('mask', encoded(mask, 'JPEG')),
            ('mask', encoded(mask.convert('I;16'))),
            ('mask', encoded(mask.point(lambda p: 254 if p else 0))),
        ]:
            error = c.post(url, files={**files, name: ('opaque.png', content)})
            assert error.status_code == 409, error.text
        assert c.get(endpoint).json()['supplements'] == []
