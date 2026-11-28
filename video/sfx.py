"""Sound design + callout graphics for a finished cut, written to a NEW file (the input stays as a backup).

Usage: uv run --with pillow python video/sfx.py <video> <out> <events.json>
events.json: {"sfx": [[t, "click"|"typing"|"whoosh"|"ping"|"stamp"|"chime"|"send"|"riser", gain_db?], ...],
              "callouts": [[start, end, "text"], ...]}
SFX are mixed under the existing voice track; callouts are animated-in chips at the top-left (rendered with Pillow,
since this ffmpeg has no drawtext/libass), overlaid as one timed image stream.
"""

import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).parent
SFX_DIR = HERE / "sfx"
W, H = 1920, 1080
FONT = ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", 27, index=10)
ACCENT = (31, 92, 70, 255)
DEFAULT_DB = {"click": -6, "typing": -14, "whoosh": -12, "ping": -8, "stamp": -4, "chime": -6, "send": -10, "riser": -14}
FRAMES_IN = 6  # chip slides/fades in over 6 frames at 60 fps


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def chip(text: str, progress: float, path: Path) -> None:
    """A dark chip with a green dot; progress 0..1 animates it sliding in from the left and fading up."""
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=FONT)
    tw, th = x1 - x0, y1 - y0
    ease = 1 - (1 - progress) ** 3
    chip_w = tw + 80
    left, top = (W - chip_w) // 2, int(10 - 24 * (1 - ease))  # in the top margin above the framed recording
    alpha = int(235 * ease)
    box = (left, top, left + chip_w, top + th + 26)
    d.rounded_rectangle(box, radius=(th + 26) // 2, fill=(23, 24, 26, alpha))
    cy = top + (th + 26) // 2
    d.ellipse((left + 22, cy - 7, left + 36, cy + 7), fill=(ACCENT[0], ACCENT[1], ACCENT[2], alpha))
    d.text((left + 50 - x0, top + 13 - y0), text, font=FONT, fill=(255, 255, 255, int(255 * ease)))
    img.save(path)


def callout_stream(callouts: list, total: float, work: Path) -> Path:
    work.mkdir(parents=True, exist_ok=True)
    blank = work / "blank.png"
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
    lines, t = ["ffconcat version 1.0"], 0.0
    for i, (a, b, text) in enumerate(sorted(callouts)):
        if a > t:
            lines += [f"file '{blank}'", f"duration {a - t:.4f}"]
        for f in range(FRAMES_IN):  # slide-in frames, then hold the settled chip
            p = work / f"co_{i:02d}_{f}.png"
            chip(text, (f + 1) / FRAMES_IN, p)
            lines += [f"file '{p}'", f"duration {1 / 60:.4f}"]
        held = work / f"co_{i:02d}_hold.png"
        chip(text, 1.0, held)
        lines += [f"file '{held}'", f"duration {max(b - a - FRAMES_IN / 60, 0.05):.4f}"]
        t = b
    lines += [f"file '{blank}'", f"duration {max(total - t, 0.05):.4f}", f"file '{blank}'"]
    concat = work / "callouts.ffconcat"
    concat.write_text("\n".join(lines) + "\n")
    return concat


def main() -> None:
    video, out, events_path = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    events = json.loads(events_path.read_text())
    total = duration(video)
    work = out.resolve().with_suffix("")
    concat = callout_stream(events.get("callouts", []), total, work)
    inputs = ["-i", str(video), "-f", "concat", "-safe", "0", "-i", str(concat)]
    parts, labels = [], []
    for i, ev in enumerate(events.get("sfx", [])):
        t, name = ev[0], ev[1]
        gain = ev[2] if len(ev) > 2 else DEFAULT_DB[name]
        inputs += ["-i", str(SFX_DIR / f"{name}.mp3")]
        ms = int(t * 1000)
        parts.append(f"[{i + 2}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain}dB,adelay={ms}|{ms}[s{i}]")
        labels.append(f"[s{i}]")
    voice = "[0:a]aresample=48000,aformat=channel_layouts=stereo[v0]"
    mix = f"[v0]{''.join(labels)}amix=inputs={len(labels) + 1}:normalize=0:duration=first,alimiter=limit=0.95[a]"
    video_graph = "[1:v]format=rgba[co];[0:v][co]overlay=0:0:eof_action=pass[v]"
    graph = ";".join([video_graph, voice, *parts, mix])
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]",
                    "-map", "[a]", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-c:a", "aac",
                    "-b:a", "192k", "-t", f"{total:.3f}", str(out)], check=True)
    print(f"{len(labels)} sfx, {len(events.get('callouts', []))} callouts -> {out}")


if __name__ == "__main__":
    main()
