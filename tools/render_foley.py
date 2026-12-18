#!/usr/bin/env python3
"""Render editable foley tracks and a stereo master from a JSON manifest."""
import argparse
import json
import subprocess
import wave
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app" / "backend"))
from composition.foley_recipe import groups_for  # noqa: E402

RATE = 48000


def write_wave(path, signal):
    if not np.isfinite(signal).all() or np.max(np.abs(signal)) > 1:
        raise ValueError(f"Invalid or clipping audio: {path}")
    with wave.open(str(path), "wb") as output:
        output.setparams((2, 2, RATE, len(signal), "NONE", ""))
        output.writeframes((signal * 32767).astype("<i2").tobytes())


def render(manifest, destination):
    recipe = json.loads(manifest.read_text())
    groups = groups_for(recipe)
    duration = recipe["duration"]
    count = round(duration * RATE)
    if count < 1200:
        raise ValueError("Duration must be at least 25 ms")
    time = np.arange(count) / RATE
    fade = lambda value: np.clip(value, 0, 1)[:, None]
    tracks = {}
    for name, settings in recipe["tracks"].items():
        with wave.open(str(manifest.parent / settings["file"]), "rb") as source:
            if (source.getnchannels(), source.getsampwidth(), source.getframerate(),
                    source.getnframes()) != (2, 2, RATE, count):
                raise ValueError(f"{name}: expected stereo PCM16, 48 kHz and manifest duration")
            signal = np.frombuffer(source.readframes(count), "<i2").reshape(-1, 2) / 32768
        padded = np.pad(signal, ((0, (-count) % 1200), (0, 0)))
        peak = np.sqrt(np.mean(padded.reshape(-1, 1200, 2)**2, axis=(1, 2))).max()
        if peak:
            signal *= 10**(settings["level_db"]/20) / peak
        if "width" in settings:
            delay, spread = settings["width"]
            mono = signal.mean(axis=1)
            side = spread * (mono - np.pad(mono, (delay, 0))[:count])
            signal = np.stack((mono + side, mono - side), axis=1)
        tracks[name] = signal

    originals = {name: signal.copy() for name, signal in tracks.items()}
    moved = []
    for cue in recipe["cues"]:
        offset = cue["at"] - cue["original_at"]
        if not offset:
            continue
        name = cue["track"]
        start, end = [round(point * RATE) for point in cue["source"]]
        target = start + round(offset * RATE)
        if not (0 <= start < end <= count and 0 <= target <= count - (end - start)):
            raise ValueError(f"{cue['id']}: cue would exceed the timeline")
        tracks[name][start:end] = 0
        moved.append((name, start, end, target))
    for name, start, end, target in moved:
        clip = originals[name][start:end].copy()
        ramp = np.linspace(0, 1, min(120, len(clip)//2))[:, None]
        if len(ramp):
            clip[:len(ramp)] *= ramp
            clip[-len(ramp):] *= ramp[::-1]
        tracks[name][target:target + len(clip)] += clip

    start, release, end, attack, depth = recipe["ambience_dip"]
    ambience_gain = 1-depth*fade((time-start)/attack)*fade((end-time)/release)
    duck_db = np.zeros(count)
    for cue in recipe["cues"]:
        if "duck" not in cue:
            continue
        depth, *shape = cue["duck"]
        relative = time-(cue["at"]+cue.get("duck_offset", 0))
        if len(shape) == 1:
            duck_db += depth*np.exp(-.5*(relative/shape[0])**2)
        else:
            length, attack, release = shape
            duck_db += depth*np.clip(relative/attack, 0, 1)*np.clip((length-relative)/release, 0, 1)
    ambience_gain *= 10**(-duck_db[:,None]/20)
    stems = {}
    for name, group in groups.items():
        stem = sum(tracks[key] for key in group["members"])
        if group.get("duck"):
            stem *= ambience_gain
        if "tail" in group:
            tail_at, tail_duration = group["tail"]
            tail = np.clip((time-tail_at)/tail_duration, 0, 1)
            stem *= ((.5+.5*np.cos(np.pi*tail))**.8)[:,None]
        stems[group.get("output", name)] = stem
    master = sum(stems.values())
    edges = fade(time/.025)*fade((duration-time)/.4)
    master *= edges
    peak = np.max(np.abs(master))
    gain = recipe.get("preview_gain", .72/peak if peak else 1)
    destination.mkdir(parents=True, exist_ok=True)
    write_wave(destination/"master.wav", master*gain)
    for name, signal in stems.items():
        write_wave(destination/f"{name}.wav", signal*edges*gain)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("output_directory", type=Path)
    parser.add_argument("--video", type=Path, help="Mux the mix with a picture-locked video")
    parser.add_argument("--ffmpeg", default="ffmpeg")
    args = parser.parse_args()
    render(args.manifest, args.output_directory)
    if args.video:
        recipe = json.loads(args.manifest.read_text())
        # Browser snapshots already include the master trim in the reference gain.
        gain = 0 if "preview_gain" in recipe else recipe.get("master_gain_db", 0)
        subprocess.run([
            args.ffmpeg, "-v", "error", "-y", "-i", str(args.video),
            "-i", str(args.output_directory / "master.wav"), "-map", "0:v", "-map", "1:a",
            "-c:v", "copy", "-af", f"volume={gain}dB", "-c:a", "aac", "-b:a", "256k",
            "-movflags", "+faststart", str(args.output_directory / "review.mp4"),
        ], check=True)


if __name__ == "__main__":
    main()
