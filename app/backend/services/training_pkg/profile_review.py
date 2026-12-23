"""Blind, one-image evidence. Evaluate against the requested screen side only afterwards."""
import time

from services.asset_vision_transport import _VisionError
from . import character_constraints as constraints, pose_control, profile_shape, training_images as images

FIELDS = {
    'people': ('one', 'multiple', 'none', 'unknown'),
    'view': ('left', 'right', 'front', 'other', 'unknown'),
    'body': ('left', 'right', 'other', 'unknown'),
    'sword': ('belt', 'hand', 'floating', 'multiple', 'absent', 'hidden', 'unknown'),
    'contact': ('visible', 'hidden', 'unknown'),
    'parts': ('both', 'partial', 'none', 'unknown'),
}
INSTRUCTION = """Count full or partial human figures in this picture, including repeated images of the same person.
people: one for a single person, multiple for two or more. If not one, set everything else to unknown.
view: the direction the nose points on screen. In profile the nose is left (or right) of the ear and hair, not front. Both eyes facing the viewer means front. body: use the direction the shoes point.
sword: belt only if a sheathed sword is fastened on the visible side of the waist. Distinguish a belt tassel from a weapon. Use hand for a hand grip, floating if detached, multiple for duplicates, absent for a clear empty hip, hidden for occlusion.
contact: visible only if you can trace the scabbard attachment to the belt.
parts: both if you see a hilt AND scabbard, partial for fragments, none if missing. Never guess hidden details."""


def verdict(evidence, side, hip):
    near = constraints.near_hip(side) == hip
    people = {'one': 'match', 'unknown': 'uncertain'}.get(evidence['people'], 'mismatch')
    view, body = evidence['view'], evidence['body']
    direction = mount = 'uncertain'
    if people == 'match':
        if view == body == side:
            direction = 'match'
        elif view in ('other', 'front') or body == 'other' or view == body != 'unknown':
            direction = 'mismatch'
        sword = evidence['sword']
        if sword in ('hand', 'floating', 'multiple'):
            mount = 'mismatch'
        elif direction == 'match':
            if sword == 'absent' and near:
                mount = 'mismatch'
            elif sword == 'belt' and evidence['contact'] == 'visible' and evidence['parts'] == 'both':
                mount = 'match' if near else 'mismatch'
    checks = dict(people=people, direction=direction, mount=mount)
    return dict(side=side, hip=hip, near=near, evidence=evidence, checks=checks)


def inspect(address, encoded, side, hip, deadline):
    try:
        evidence = images.recognize(address, [encoded], INSTRUCTION, FIELDS, deadline)
    except _VisionError as exc:
        raise ValueError('本机视觉模型暂时无法完成专项审核，请重试') from exc
    return verdict(evidence, side, hip)


def align(report, image, depth):
    metric = profile_shape.alignment(image, depth)
    report['shape'] = metric
    report['depth_proof'] = images.image_digest(depth)
    if metric and (metric['iou'] < .65 or metric['mirror'] > metric['iou'] + .08):
        for k in ('direction', 'mount'):
            if report['checks'][k] == 'match':
                report['checks'][k] = 'uncertain'


def review(stream, model, side, hip, depth_stream=None):
    """Transient experiment, never auto-promote an uploaded image or change a checkpoint score."""
    image = images.decode(stream, remaining=16_000_000)
    depth = pose_control.depth_map(depth_stream) if depth_stream is not None else None
    address = images.resolve(model)
    report = inspect(address, images.jpeg(image), side, hip, time.monotonic() + 110)
    if depth is not None:
        align(report, image, depth)
    return dict(report, model=address[1], proof=images.image_digest(image))


def merge(dims, report):
    """An inconclusive blind check can only lower confidence in a paired verdict."""
    severity = ('match', 'uncertain', 'mismatch')
    checks = report['checks']
    for key, field in [('people', 'pose'), ('direction', 'pose'), ('mount', 'prop')]:
        dims[field] = max((dims[field], checks[key]), key=severity.index)
