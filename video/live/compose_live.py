"""Compose the live recording into a ~60 s Screen Studio style edit timed to video/vo_live/vo_track.wav.

  uv run --with numpy --with opencv-python-headless python video/live/compose_live.py [--mock]

Reads video/out/live/{raw.webm,timeline.json}; writes overturn_live.mp4 and stills/ there.
The edit is a piecewise-linear map from output time to source time, pinned at anchors taken from the
timeline (clicks, state changes) and the VO marks in video/live_vo.json. Each piece's speed is shown in a pill.
"""
import json
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

MOCK = "--mock" in sys.argv
VIDEO = Path(__file__).resolve().parents[1]
LIVE = VIDEO / "out" / "live" / ("mock" if MOCK else "")
OUT = LIVE / "overturn_live.mp4"
VO = VIDEO / "vo_live" / "vo_track.wav"
W, H, FPS, DUR = 1920, 1080, 60, 60.0
PAD = 0.06  # inset padding as a fraction of the frame
IW, IH = round(W * (1 - 2 * PAD)), round(H * (1 - 2 * PAD))
IX, IY = (W - IW) // 2, (H - IH) // 2 + 6
RADIUS, CLICK_ZOOM = 18, 1.7
# Source times read off this recording's frames (real run APL-302517); not used for --mock.
# both_aetna: just before both hero panes show aetna.com; filing_form: the portal sign-in appears.
MARKS = {} if MOCK else {"both_aetna": 138.0, "filing_form": 207.0}
STILL_TIMES = [2, 6, 12, 20, 28, 33, 40, 46, 54]  # one per VO line


def load() -> tuple[dict, list[dict], dict[str, dict]]:
    tl = json.loads((LIVE / "timeline.json").read_text())
    ev = tl["events"]
    clicks = {e["target"]: e for e in ev if e["kind"] == "click"}
    return tl, ev, clicks


def first(ev: list[dict], pred) -> dict:
    return next(e for e in ev if pred(e))


def state_t(ev: list[dict], pred, default: float) -> float:
    """Time of the first state event matching pred (real runs); default for mock runs."""
    return next((e["t"] for e in ev if e["kind"] == "state" and pred(e)), default)


def anchors(ev: list[dict], clicks: dict[str, dict]) -> list[tuple[float, float]]:
    """(out_t, src_t) pairs; between pairs the map is linear. A pair with equal src_t holds a frame."""
    fight, approve = clicks["Fight this denial"]["t"], clicks["Approve and file"]["t"]
    overturn, recheck = clicks["Reviewer decides (demo)"]["t"], clicks["Check status again"]["t"]
    load = first(ev, lambda e: e["kind"] == "page_load")["t"]
    phase = lambda n: first(ev, lambda e: e["kind"] == "phase" and e["name"] == n)["t"]
    review, overturned = phase("review"), phase("overturned")
    parallel = state_t(ev, lambda e: e["steps"].get("criteria") == "running", (fight + review) / 2)
    rules_done = state_t(ev, lambda e: e["steps"].get("rules") == "done", (fight + review) / 2)
    file_done = state_t(ev, lambda e: e["steps"].get("file") == "done", (approve + overturn) / 2)
    end = first(ev, lambda e: e["kind"] in ("end", "error"))["t"]
    a = [
        (0.0, load + 0.3), (5.0 - (fight - load - 0.3), load + 0.3),  # hold the idle dashboard, then real time
        (5.0, fight), (6.0, fight + 1.0),                              # click at 1x
        (16.0, parallel),                                              # inbox and portal
        (17.5, MARKS.get("both_aetna", parallel)),                     # blank browsers and search, fast
        (23.0, rules_done),                                            # both aetna.com screens, slower
        (24.0, review),                                                # one screen left, letter drafting
        (33.2 - 1.6, approve - 1.6), (33.2, approve), (34.0, approve + 0.8),  # Approve at 1x
        (35.0, MARKS.get("filing_form", approve + 0.8)),                # browser start, fast
        (42.0, file_done),                                             # agent fills the portal form
        (43.0, overturn - 1.4), (47.2, recheck + 0.6),                  # both reviewer clicks, near real time
        (48.3, overturned),                                            # agent re-checks the portal
    ]
    tail = min(end, overturned + (DUR - 48.3))
    a += [(48.3 + (tail - overturned), tail), (DUR, tail)]
    out = []
    for o, src in a:  # a too-short real gap (mock runs) becomes a hold, never a backwards jump
        out.append((o, max(src, out[-1][1]) if out else src))
    for (o0, s0), (o1, s1) in zip(out, out[1:]):
        assert o1 > o0 - 1e-9 and s1 >= s0 - 1e-9, f"anchors not monotonic at out {o0}->{o1}: src {s0}->{s1}"
    return out


def src_time(a: list[tuple[float, float]], t: float) -> float:
    o = [p[0] for p in a]
    s = [p[1] for p in a]
    return float(np.interp(t, o, s))


def speed_at(a: list[tuple[float, float]], t: float) -> float:
    for (o0, s0), (o1, s1) in zip(a, a[1:]):
        if o0 <= t < o1:
            return (s1 - s0) / (o1 - o0) if o1 > o0 else 0.0
    return 0.0


def pill_label(sp: float) -> str | None:
    if sp < 1.1:  # anything visibly faster than real time is labelled
        return None
    return f"{sp:.0f}x" if sp >= 3 else f"{sp:.1f}x".replace(".0x", "x")


def nearest_region(ev: list[dict], sel: str, t: float) -> list[int] | None:
    rs = [e for e in ev if e["kind"] == "region" and e["selector"] == sel]
    return min(rs, key=lambda e: abs(e["t"] - t))["box"] if rs else None


def camera_targets(a: list[tuple[float, float]], ev: list[dict], clicks: dict[str, dict]) -> list[tuple]:
    """List of (out_start, out_end, zoom, cx, cy) in source pixels; outside them the camera is at 1x."""
    out_of = lambda st: float(np.interp(st, [p[1] for p in a], [p[0] for p in a]))
    tg = []
    for c in clicks.values():
        to = out_of(c["t"])
        tg.append((to - 0.9, to + 0.9, CLICK_ZOOM, c["x"], c["y"]))
    hover = next((e for e in ev if e["kind"] == "hover"), None)
    if hover:
        th = out_of(hover["t"])
        tg.append((th - 0.5, th + 1.4, 1.45, hover["x"], hover["y"]))
    for o0, o1, z in ((9.0, 13.5, 1.35), (18.0, 22.8, 1.2)):
        b = nearest_region(ev, "#live", src_time(a, o0))
        if b:
            vis_h = min(b[3], H - b[1])
            tg.append((o0, o1, z, b[0] + b[2] / 2, b[1] + vis_h / 2))
    took, head = nearest_region(ev, "#took", src_time(a, 52)), nearest_region(ev, "#head", src_time(a, 52))
    if took and head:  # frame the result headline and the "agent work · 1 click from you" line together
        tg.append((51.5, 57.5, 1.3, (head[0] + took[0] + took[2]) / 2, (head[1] + took[1] + took[3]) / 2))
    return tg


def camera_path(tg: list[tuple], n: int) -> list[np.ndarray]:
    """Critically damped spring toward the active target: smooth, no overshoot."""
    omega, dt = 7.0, 1 / FPS
    pos = np.array([1.0, W / 2, H / 2])
    vel = np.zeros(3)
    path = []
    for i in range(n):
        t = i * dt
        cur = [g for g in tg if g[0] <= t < g[1]]
        goal = np.array(cur[-1][2:5]) if cur else np.array([1.0, W / 2, H / 2])
        acc = omega * omega * (goal - pos) - 2 * omega * vel
        vel += acc * dt
        pos += vel * dt
        path.append(pos.copy())
    return path


def background() -> tuple[np.ndarray, np.ndarray]:
    y, x = np.mgrid[0:H, 0:W].astype(np.float32)
    k = np.clip((x / W) * 0.55 + (y / H) * 0.45, 0, 1)[..., None]
    warm, sage = np.array([0xF6, 0xF5, 0xF2], np.float32), np.array([0xE4, 0xEB, 0xE2], np.float32)
    bg = warm * (1 - k) + sage * k
    glow = np.exp(-(((x - W * 0.25) / (W * 0.5)) ** 2 + ((y - H * 0.1) / (H * 0.6)) ** 2))[..., None]
    bg = bg + (255 - bg) * glow * 0.35
    mask = np.zeros((H, W), np.float32)
    rr(mask, IX, IY + 14, IW, IH, RADIUS)  # shadow, offset down
    sh = cv2.GaussianBlur(mask, (0, 0), 26)[..., None] * 0.26
    bg = bg * (1 - sh) + np.array([40, 46, 40], np.float32) * sh
    inset = np.zeros((IH, IW), np.float32)
    rr(inset, 0, 0, IW, IH, RADIUS)
    inset = cv2.GaussianBlur(inset, (3, 3), 0)[..., None]
    return bg.astype(np.float32), inset


def rr(img: np.ndarray, x: int, y: int, w: int, h: int, r: int) -> None:
    cv2.rectangle(img, (x + r, y), (x + w - r, y + h), 1, -1)
    cv2.rectangle(img, (x, y + r), (x + w, y + h - r), 1, -1)
    for cx, cy in ((x + r, y + r), (x + w - r, y + r), (x + r, y + h - r), (x + w - r, y + h - r)):
        cv2.circle(img, (cx, cy), r, 1, -1, cv2.LINE_AA)


def pill(label: str) -> np.ndarray:
    font, scale, th = cv2.FONT_HERSHEY_DUPLEX, 1.0, 2
    (tw, tht), _ = cv2.getTextSize(label, font, scale, th)
    icon = 34
    w, h = tw + icon + 44, 52
    img = np.zeros((h, w, 4), np.uint8)
    m = np.zeros((h, w), np.float32)
    rr(m, 0, 0, w - 1, h - 1, h // 2)
    img[..., :3] = (31, 94, 70)[::-1]
    img[..., 3] = (m * 235).astype(np.uint8)
    x0 = 20  # fast-forward glyph: two triangles
    for dx in (0, 14):
        pts = np.array([[x0 + dx, 16], [x0 + dx, 36], [x0 + dx + 14, 26]], np.int32)
        cv2.fillPoly(img, [pts], (255, 255, 255, 255), cv2.LINE_AA)
    cv2.putText(img, label, (x0 + icon + 6, h // 2 + tht // 2), font, scale, (255, 255, 255, 255), th, cv2.LINE_AA)
    return img


def frames() -> tuple:
    p = subprocess.Popen(["ffmpeg", "-v", "error", "-i", str(LIVE / "raw.webm"), "-f", "rawvideo",
                          "-pix_fmt", "bgr24", "-"], stdout=subprocess.PIPE)
    i = -1
    frame = None

    def get(k: int) -> np.ndarray:
        nonlocal i, frame
        while i < k:
            buf = p.stdout.read(W * H * 3)
            if len(buf) < W * H * 3:
                break  # past the end: keep the last frame
            frame, i = np.frombuffer(buf, np.uint8).reshape(H, W, 3), i + 1
        return frame
    return get, p


def probe_fps() -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=r_frame_rate",
                        "-of", "csv=p=0", str(LIVE / "raw.webm")], capture_output=True, text=True, check=True)
    num, den = r.stdout.strip().split("/")
    return float(num) / float(den)


COMP = "acompressor=threshold=0.08:ratio=4:attack=5:release=120"  # tames peaks so the gain is not eaten by the limiter


def vo_gain_db(target: float = -14.0) -> float:
    """Gain that brings the compressed VO to target loudness (loudnorm's dynamic mode undershoots on sparse speech)."""
    r = subprocess.run(["ffmpeg", "-nostats", "-i", str(VO), "-af", f"{COMP},ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    lufs = float(r.stderr.rsplit("I:", 1)[1].split("LUFS")[0])
    return target - lufs


def main() -> None:
    tl, ev, clicks = load()
    a = anchors(ev, clicks)
    n = int(DUR * FPS)
    path = camera_path(camera_targets(a, ev, clicks), n)
    bg, inset_mask = background()
    fps_src = probe_fps()
    get, dec = frames()
    pills, segs = {}, []
    for (o0, s0), (o1, s1) in zip(a, a[1:]):
        if o1 > o0:
            segs.append((round(o0, 2), round(o1, 2), round((s1 - s0) / (o1 - o0), 2)))
    print("segments (out_start, out_end, speed):", json.dumps(segs))
    (LIVE / "segments.json").write_text(json.dumps({"anchors": a, "segments": segs}, indent=1))
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", "-i", str(VO), "-filter:a", f"{COMP},volume={vo_gain_db():.2f}dB,alimiter=limit=0.85:level=false", "-ar", "48000",
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
         "-c:a", "aac", "-b:a", "192k", "-t", str(DUR), str(OUT)], stdin=subprocess.PIPE)
    bg_u8 = bg.astype(np.uint8)
    for i in range(n):
        t = i / FPS
        src = get(int(src_time(a, t) * fps_src))
        z, cx, cy = path[i]
        cw, ch = W / z, H / z
        x0 = min(max(cx - cw / 2, 0), W - cw)
        y0 = min(max(cy - ch / 2, 0), H - ch)
        M = np.array([[IW / cw, 0, -x0 * IW / cw], [0, IH / ch, -y0 * IH / ch]], np.float32)
        view = cv2.warpAffine(src, M, (IW, IH), flags=cv2.INTER_AREA if z < 1.05 else cv2.INTER_CUBIC)
        out = bg_u8.copy()
        reg = out[IY:IY + IH, IX:IX + IW].astype(np.float32)
        out[IY:IY + IH, IX:IX + IW] = (view * inset_mask + reg * (1 - inset_mask)).astype(np.uint8)
        label = pill_label(speed_at(a, t))
        if label:
            p = pills.setdefault(label, pill(label))
            ph, pw = p.shape[:2]
            px, py = IX + IW - pw - 22, IY + IH - ph - 22
            al = p[..., 3:4] / 255.0
            roi = out[py:py + ph, px:px + pw].astype(np.float32)
            out[py:py + ph, px:px + pw] = (p[..., :3] * al + roi * (1 - al)).astype(np.uint8)
        enc.stdin.write(out.tobytes())
    enc.stdin.close()
    enc.wait()
    dec.kill()
    stills = LIVE / "stills"
    stills.mkdir(exist_ok=True)
    for s in STILL_TIMES:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(s), "-i", str(OUT), "-frames:v", "1",
                        str(stills / f"t{s:02d}.png")], check=True)
    print("->", OUT)


if __name__ == "__main__":
    main()
