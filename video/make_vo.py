"""Generate the voice-over line by line with ElevenLabs, then lay each line on its bar into one 60 s track.

Usage: uv run --env-file .env python video/make_vo.py [--one]   (--one renders only the first line, as a pilot)
Paid: about 600 characters total. Each line is cached in video/vo/, so reruns only pay for changed lines.
"""

import json
import os
import subprocess
import sys
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
SPEC = HERE / os.environ.get("VO_SPEC", "vo.json")  # live_vo.json for the live-demo voice-over
OUT = HERE / os.environ.get("VO_OUT", "vo")
API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128"
TOTAL_S = 60
SETTINGS = {"stability": 0.4, "similarity_boost": 0.8, "style": 0.35, "use_speaker_boost": True,
            "speed": float(os.environ.get("VO_SPEED", "1.15"))}


def synth(text: str, voice: str, path: Path) -> None:
    model = os.environ.get("VO_MODEL", "eleven_multilingual_v2")
    key = f"{voice}\n{model}\n{text}"
    if path.exists() and path.with_suffix(".txt").exists() and path.with_suffix(".txt").read_text() == key:
        return  # cached: same voice and text already paid for
    # v3 reads inline emotion tags like [excited]; its stability only takes 0.0 (Creative), 0.5 or 1.0
    settings = {"stability": 0.0, "similarity_boost": 0.8, "style": 0.6, "use_speaker_boost": True} \
        if model == "eleven_v3" else SETTINGS
    body = json.dumps({"text": text, "model_id": model, "voice_settings": settings}).encode()
    req = urllib.request.Request(API.format(voice=voice), body, {
        "xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Content-Type": "application/json", "Accept": "audio/mpeg"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        path.write_bytes(resp.read())
    path.with_suffix(".txt").write_text(key)


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def main() -> None:
    spec = json.loads(SPEC.read_text())
    beat = 60 / spec["bpm"]
    lines = spec["lines"][:1] if "--one" in sys.argv else spec["lines"]
    OUT.mkdir(exist_ok=True)
    clips = []
    for i, line in enumerate(lines):
        path = OUT / f"{i:02d}-bar{line['bar']}.mp3"
        synth(line["text"], os.environ.get("VO_VOICE_ID", spec["voice_id"]), path)
        d = duration(path)
        status = "OK" if d <= line["slot_s"] else "TOO LONG"
        print(f"bar {line['bar']:>2}  {d:4.2f}s / {line['slot_s']}s  {status}  {line['text']}")
        # a line starts on its bar, or just after the previous line if that one ran long: never overlap
        start = (line["bar"] - 1) * 4 * beat
        if clips:
            start = max(start, clips[-1][1] + clips[-1][2] + 0.1)
        clips.append((path, start, d))
    (OUT / "starts.json").write_text(json.dumps([round(t, 3) for _, t, _ in clips]))
    assert clips[-1][1] + clips[-1][2] <= TOTAL_S, "voice-over runs past the end; shorten a line"
    inputs = sum((["-i", str(p)] for p, _, _ in clips), [])
    delays = "".join(f"[{i}]adelay={int(t * 1000)}|{int(t * 1000)}[a{i}];" for i, (_, t, _) in enumerate(clips))
    mix = "".join(f"[a{i}]" for i in range(len(clips))) + f"amix=inputs={len(clips)}:normalize=0,apad=whole_dur={TOTAL_S}"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", *inputs, "-filter_complex", delays + mix,
                    "-t", str(TOTAL_S), str(OUT / "vo_track.wav")], check=True)
    print("wrote", OUT / "vo_track.wav")


if __name__ == "__main__":
    main()
