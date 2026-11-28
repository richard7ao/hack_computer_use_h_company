"""Burn timed captions into a video. This ffmpeg has no libass/drawtext, so captions are rendered with Pillow as
transparent 1920x1080 PNGs, turned into one timed image stream (concat demuxer) and overlaid once.

Usage:
  uv run --with pillow python video/captions.py lines   <video> <out> <vo.json> <vo_dir> [offset_s]
  uv run --with pillow python video/captions.py segments <video> <out> <monologue.json> <marks.json> [offset_s]
lines: per-line VO (vo.json + NN-barX.mp3 clips; line starts at its bar). segments: one-take monologue with segment
start marks. Each line/segment is split into short phrases timed in proportion to their length.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FONT = ImageFont.truetype("/System/Library/Fonts/HelveticaNeue.ttc", 46, index=10)  # Helvetica Neue Medium
MAX_CHARS = 44
Cue = tuple[float, float, str]


def duration(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True)
    return float(out.stdout)


def phrases(text: str) -> list[str]:
    """Split on sentence/clause punctuation first, then wrap long pieces to MAX_CHARS."""
    out: list[str] = []
    for part in re.split(r"(?<=[.:;?!,])\s+", text.strip()):
        line = ""
        for word in part.split():
            if line and len(line) + 1 + len(word) > MAX_CHARS:
                out.append(line)
                line = word
            else:
                line = f"{line} {word}".strip()
        if line:
            out.append(line)
    merged: list[str] = []  # fold one- or two-word fragments into the previous phrase so captions don't flash
    for p in out:
        if merged and len(p.split()) <= 2 and len(merged[-1]) + len(p) + 1 <= MAX_CHARS + 8:
            merged[-1] = f"{merged[-1]} {p}"
        else:
            merged.append(p)
    return merged


def split_cue(start: float, end: float, text: str) -> list[Cue]:
    parts = phrases(text)
    total = sum(len(p) for p in parts)
    cues, t = [], start
    for p in parts:
        d = (end - start) * len(p) / total
        cues.append((t, t + d, p))
        t += d
    return cues


def cues_from_lines(spec_path: Path, clip_dir: Path) -> list[Cue]:
    spec = json.loads(spec_path.read_text())
    bar = 4 * 60 / spec["bpm"]
    cues: list[Cue] = []
    starts_file = clip_dir / "starts.json"  # written by make_vo.py when lines are placed back to back
    starts = json.loads(starts_file.read_text()) if starts_file.exists() else None
    for i, line in enumerate(spec["lines"]):
        clip = clip_dir / f"{i:02d}-bar{line['bar']}.mp3"
        start = starts[i] if starts else (line["bar"] - 1) * bar
        cues += split_cue(start, start + duration(clip), re.sub(r"\[[^\]]*\]\s*", "", line["text"]))
    return cues


def cues_from_segments(spec_path: Path, marks_path: Path) -> list[Cue]:
    segs = json.loads(spec_path.read_text())["segments"]
    marks = json.loads(marks_path.read_text())
    starts = [marks[s["id"]] for s in segs] + [marks["_total"]]
    cues: list[Cue] = []
    for s, a, b in zip(segs, starts, starts[1:]):
        cues += split_cue(a, b - 0.15, re.sub(r"\[[^\]]*\]\s*", "", s["text"]))  # drop v3 emotion tags  # small gap before the next segment's first phrase
    return cues


def render(text: str, path: Path) -> None:
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x0, y0, x1, y1 = d.textbbox((0, 0), text, font=FONT)
    tw, th = x1 - x0, y1 - y0
    pad_x, pad_y, bottom = 30, 18, 70
    box = ((W - tw) // 2 - pad_x, H - bottom - th - 2 * pad_y, (W + tw) // 2 + pad_x, H - bottom)
    d.rounded_rectangle(box, radius=22, fill=(23, 24, 26, 215))
    d.text(((W - tw) // 2 - x0, box[1] + pad_y - y0), text, font=FONT, fill=(255, 255, 255, 255))
    img.save(path)


def burn(video: Path, out: Path, cues: list[Cue], offset: float = 0.0) -> None:
    work = out.resolve().with_suffix("")  # absolute: ffconcat resolves relative paths against its own folder
    work.mkdir(parents=True, exist_ok=True)
    blank = work / "blank.png"
    Image.new("RGBA", (W, H), (0, 0, 0, 0)).save(blank)
    total = duration(video)
    lines, t = ["ffconcat version 1.0"], 0.0
    for i, (a, b, text) in enumerate(sorted(cues)):
        a, b = a + offset, min(b + offset, total)
        if a > t:
            lines += [f"file '{blank}'", f"duration {a - t:.3f}"]
        png = work / f"cap_{i:03d}.png"
        render(text, png)
        lines += [f"file '{png}'", f"duration {b - a:.3f}"]
        t = b
    lines += [f"file '{blank}'", f"duration {max(total - t, 0.05):.3f}", f"file '{blank}'"]
    concat = work / "captions.ffconcat"
    concat.write_text("\n".join(lines) + "\n")
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video), "-f", "concat", "-safe", "0",
                    "-i", str(concat), "-filter_complex", "[1:v]format=rgba[c];[0:v][c]overlay=0:0:eof_action=pass[v]",
                    "-map", "[v]", "-map", "0:a?", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
                    "-c:a", "copy", str(out)], check=True)
    print(f"{len(cues)} captions -> {out}")


def main() -> None:
    mode, video, out, a, b = sys.argv[1:6]
    offset = float(sys.argv[6]) if len(sys.argv) > 6 else 0.0
    cues = cues_from_lines(Path(a), Path(b)) if mode == "lines" else cues_from_segments(Path(a), Path(b))
    burn(Path(video), Path(out), cues, offset)


if __name__ == "__main__":
    main()
