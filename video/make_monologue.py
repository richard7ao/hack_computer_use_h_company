"""Generate the live-demo monologue as ONE ElevenLabs take with character timestamps, and write segment start times.

Usage: uv run --env-file .env python video/make_monologue.py
Writes video/vo_live/monologue.mp3 and video/vo_live/monologue_marks.json ({segment id: start seconds}, plus total).
Paid: one call, about 1,000 characters.
"""

import base64
import json
import os
import subprocess
import urllib.request
from pathlib import Path

HERE = Path(__file__).parent
SPEC = json.loads((HERE / os.environ.get("MONO_SPEC", "live_monologue.json")).read_text())
OUT = HERE / os.environ.get("MONO_OUT", "vo_live")
API = "https://api.elevenlabs.io/v1/text-to-speech/{voice}/with-timestamps?output_format=mp3_44100_128"
SETTINGS = {"stability": 0.45, "similarity_boost": 0.8, "style": 0.3, "use_speaker_boost": True, "speed": 1.0}
MAX_S = 60.0


def main() -> None:
    texts = [s["text"] for s in SPEC["segments"]]
    full = " ".join(texts)
    starts, pos = [], 0
    for t in texts:  # character offset where each segment begins in the joined text
        starts.append(pos)
        pos += len(t) + 1
    model = SPEC.get("model", "eleven_multilingual_v2")
    settings = {"stability": 0.0, "similarity_boost": 0.8, "style": 0.6, "use_speaker_boost": True} \
        if model == "eleven_v3" else SETTINGS  # v3: Creative stability, reads inline emotion tags
    body = json.dumps({"text": full, "model_id": model, "voice_settings": settings}).encode()
    req = urllib.request.Request(API.format(voice=SPEC["voice_id"]), body, {
        "xi-api-key": os.environ["ELEVENLABS_API_KEY"], "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = json.loads(resp.read())
    OUT.mkdir(exist_ok=True)
    audio = OUT / "monologue.mp3"
    audio.write_bytes(base64.b64decode(data["audio_base64"]))
    times = data["alignment"]["character_start_times_seconds"]
    marks = {s["id"]: round(times[min(c, len(times) - 1)], 3) for s, c in zip(SPEC["segments"], starts)}
    total = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                  str(audio)], capture_output=True, text=True, check=True).stdout)
    marks["_total"] = round(total, 3)
    (OUT / "monologue_marks.json").write_text(json.dumps(marks, indent=1))
    for k, v in marks.items():
        print(f"{k:>9} {v:6.2f}s")
    assert total <= MAX_S, f"monologue is {total:.1f}s, over {MAX_S}s: shorten the script"


if __name__ == "__main__":
    main()
