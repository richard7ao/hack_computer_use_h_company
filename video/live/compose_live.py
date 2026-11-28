"""Compose the live recording into a ~60 s Screen Studio style edit timed to video/vo_live/vo_track.wav.

  uv run --with numpy --with opencv-python-headless python video/live/compose_live.py [--mock] [--monologue]

Reads video/out/live/{raw.webm,timeline.json}; writes overturn_live.mp4 + stills/ there, or with --monologue
overturn_live_monologue.mp4 + stills_monologue/ timed to video/vo_live/monologue.mp3.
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
FULL_VO = "--full-vo" in sys.argv  # the full flow re-timed to video/vo_live_full/monologue.mp3
FULL = FULL_VO or "--full" in sys.argv  # the hands-off full-flow recording in video/out/live_full
LIVE = VIDEO / "out" / ("live_full" if FULL else "live") / ("mock" if MOCK else "")
W, H, FPS, DUR = 1920, 1080, 60, 60.0
PAD = 0.06  # inset padding as a fraction of the frame
IW, IH = round(W * (1 - 2 * PAD)), round(H * (1 - 2 * PAD))
IX, IY = (W - IW) // 2, (H - IH) // 2 + 6
RADIUS, CLICK_ZOOM = 18, 1.7
# Source times read off this recording's frames (real run APL-302517); not used for --mock.
# both_aetna: just before both hero panes show aetna.com; filing_form: the portal sign-in appears;
# inbox_open: the agent reaches the mailbox sign-in (the inbox list follows at ~62 s).
# Full-flow run APL-233789: both_aetna = first frame where one pane is on aetna.com (the other is still on Bing).
MARKS = {} if MOCK else {"both_aetna": 420.0} if FULL else {"both_aetna": 138.0, "filing_form": 207.0, "inbox_open": 52.0}
MONO = "--monologue" in sys.argv


def cut() -> dict:
    """The two edits of the same recording: gapped VO lines, or one continuous monologue."""
    if FULL_VO:
        mk = json.loads((VIDEO / "vo_live_full" / "monologue_marks.json").read_text())
        ids = [k for k in mk if not k.startswith("_")]
        ends = [mk[k] for k in ids[1:]] + [61.5]
        return dict(vo=VIDEO / "vo_live_full" / "monologue.mp3", out=LIVE / "overturn_live_full_vo.mp4", dur=61.5,
                    stills_dir=LIVE / "stills_vo", stills=[round((mk[k] + e) / 2, 1) for k, e in zip(ids, ends)],
                    anchors=anchors_full_vo, live_zooms=((10.0, 13.0, 1.3), (19.0, 22.6, 1.2), (27.6, 30.6, 1.3),
                                                         (32.3, 37.4, 1.2), (46.4, 50.4, 1.2)),
                    intro=(0.3, 4.3, 1.1), result=(56.2, 61.5, 1.25, True))
    if FULL:
        return dict(vo=None, out=LIVE / "overturn_live_full.mp4", stills_dir=LIVE / "stills",
                    stills=[2, 6, 12, 17, 21, 25, 29, 34, 41, 45, 49, 54, 58], anchors=anchors_full,
                    live_zooms=((11.2, 13.8, 1.3), (27.0, 30.6, 1.3), (31.6, 36.6, 1.2)),
                    intro=None, result=(55.8, 60.0, 1.25, True))
    if MONO:
        return dict(vo=VIDEO / "vo_live" / "monologue.mp3", out=LIVE / "overturn_live_monologue.mp4",
                    stills_dir=LIVE / "stills_monologue", stills=[3, 7.5, 15, 25, 33, 38, 42, 48, 52, 58],
                    anchors=anchors_monologue, live_zooms=((11.6, 21.4, 1.3), (23.5, 28.8, 1.2)),
                    intro=(0.3, 6.2, 1.12), result=(50.3, 60.0, 1.3, True))
    return dict(vo=VIDEO / "vo_live" / "vo_track.wav", out=LIVE / "overturn_live.mp4", stills_dir=LIVE / "stills",
                stills=[2, 6, 12, 20, 28, 33, 40, 46, 54], anchors=anchors_vo,
                live_zooms=((9.0, 13.5, 1.35), (18.0, 22.8, 1.2)), intro=None, result=(51.5, 57.5, 1.3, False))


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


def marks(ev: list[dict], clicks: dict[str, dict]) -> dict[str, float]:
    """Source times of everything the edit is pinned to."""
    m = {k: clicks[name]["t"] for k, name in (("approve", "Approve and file"),
                                              ("overturn", "Reviewer decides (demo)"), ("recheck", "Check status again"))}
    m["fight"] = (clicks.get("Fight this denial") or clicks["Start the claim with the agent"])["t"]  # full flow starts there
    phase = lambda n: first(ev, lambda e: e["kind"] == "phase" and e["name"] == n)["t"]
    m["load"] = first(ev, lambda e: e["kind"] == "page_load")["t"]
    m["review"], m["overturned"] = phase("review"), phase("overturned")
    mid_inv, mid_file = (m["fight"] + m["review"]) / 2, (m["approve"] + m["overturn"]) / 2
    m["parallel"] = state_t(ev, lambda e: e["steps"].get("criteria") == "running", mid_inv)
    m["rules_done"] = state_t(ev, lambda e: e["steps"].get("rules") == "done", mid_inv)
    m["file_done"] = state_t(ev, lambda e: e["steps"].get("file") == "done", mid_file)
    m["end"] = first(ev, lambda e: e["kind"] in ("end", "error"))["t"]
    # the final scroll back to the top, so the result headline is in view when the result line starts
    m["at_top"] = next((e["t"] + e["dur"] for e in ev if e["kind"] == "scroll" and e["t"] > m["overturned"]
                        and e["to_y"] == 0), m["overturned"])
    m["both_aetna"] = MARKS.get("both_aetna", m["parallel"])
    m["filing_form"] = MARKS.get("filing_form", m["approve"] + 0.8)
    m["inbox_open"] = MARKS.get("inbox_open", m["fight"] + 1.0)
    return m


def anchors_vo(m: dict[str, float]) -> list[tuple[float, float]]:
    """Gapped VO lines (vo_track.wav): line starts at 0, 4, 8, 16, 24, 32, 36, 44, 48 s."""
    tail = min(m["end"], m["overturned"] + (DUR - 48.3))
    return [
        (0.0, m["load"] + 0.3), (5.0 - (m["fight"] - m["load"] - 0.3), m["load"] + 0.3),  # hold, then real time
        (5.0, m["fight"]), (6.0, m["fight"] + 1.0),                    # click at 1x
        (16.0, m["parallel"]),                                         # inbox and portal
        (17.5, m["both_aetna"]),                                       # blank browsers and search, fast
        (23.0, m["rules_done"]),                                       # both aetna.com screens, slower
        (24.0, m["review"]),                                           # one screen left, letter drafting
        (31.6, m["approve"] - 1.6), (33.2, m["approve"]), (34.0, m["approve"] + 0.8),  # Approve at 1x
        (35.0, m["filing_form"]),                                      # browser start, fast
        (42.0, m["file_done"]),                                        # agent fills the portal form
        (43.0, m["overturn"] - 1.4), (47.2, m["recheck"] + 0.6),       # both reviewer clicks, near real time
        (48.3, m["overturned"]),                                       # agent re-checks the portal
        (48.3 + (tail - m["overturned"]), tail), (DUR, tail),
    ]


def anchors_monologue(m: dict[str, float]) -> list[tuple[float, float]]:
    """One continuous take (monologue.mp3); segment starts from video/vo_live/monologue_marks.json."""
    mk = json.loads((VIDEO / "vo_live" / "monologue_marks.json").read_text())
    fight_at, approve_at = mk["fight"] + 0.5, 38.0  # just after "I hit Fight this denial"; on the word "Approved."
    hold = fight_at - (m["fight"] - m["load"] - 0.3)
    tail = min(m["end"], m["at_top"] + (DUR - mk["result"]))
    return [
        (0.0, m["load"] + 0.3), (hold, m["load"] + 0.3),               # idle dashboard, held under the intro
        (fight_at, m["fight"]), (fight_at + 1.0, m["fight"] + 1.0),    # Fight at 1x
        (mk["inbox"], m["inbox_open"]),                                # agent's browser starting, fast
        (mk["aetna"], m["parallel"]),                                  # inbox, email, portal, denial
        (mk["aetna"] + 1.2, m["both_aetna"]),                          # browsers starting, fast
        (mk["evidence"] - 0.4, m["rules_done"]),                       # both aetna.com screens
        (mk["evidence"], m["review"]),                                 # one screen left, letter drafting
        (approve_at - 1.6, m["approve"] - 1.6), (approve_at, m["approve"]),  # evidence and letter, then Approve
        (mk["file"], m["approve"] + (mk["file"] - approve_at)),        # after the click at 1x
        (mk["file"] + 0.8, m["filing_form"]),                          # browser start, fast
        (mk["check"] - 1.05, m["file_done"]),                          # agent fills the portal form
        (mk["check"], m["overturn"] - 1.4),                            # agent's status check, fast
        (mk["check"] + 1.4, m["overturn"]), (mk["check"] + 1.8, m["overturn"] + 0.4),  # reviewer click at 1x
        (mk["result"] - 1.08, m["recheck"]),                           # move to Check status again
        (mk["result"], m["at_top"]),                                   # agent re-checks; page back at the top
        (mk["result"] + (tail - m["at_top"]), tail), (DUR, tail),
    ]


def step_changes(ev: list[dict]) -> dict[str, list[tuple[float, str]]]:
    """Per step, every (t, status) change seen by the 1 s /api/state poll."""
    out, last = {}, {}
    for e in ev:
        if e["kind"] != "state":
            continue
        for k, v in e["steps"].items():
            if last.get(k) != v:
                out.setdefault(k, []).append((e["t"], v))
                last[k] = v
    return out


def when(ch: dict, key: str, status: str, nth: int = 0) -> float | None:
    hits = [t for t, v in ch.get(key, []) if v == status]
    return hits[nth] if len(hits) > nth else None


def full_marks(ev: list[dict], clicks: dict[str, dict]) -> dict[str, float]:
    m = marks(ev, clicks)
    ch = step_changes(ev)
    m["create"], m["start"] = clicks["Create a claim"]["t"], clicks["Start the claim with the agent"]["t"]
    m["claim_go"] = clicks["Approve and file claim"]["t"]
    m["claim_review"] = when(ch, "claim_review", "running")
    m["submit_done"] = when(ch, "claim_submit", "done")
    m["email_done"] = when(ch, "email", "done")
    m["denied"] = next(e["t"] for e in ev if e["kind"] == "state" and e.get("claim_status") == "Denied")
    m["read_start"] = when(ch, "read", "running")
    return m


def anchors_full(m: dict[str, float]) -> list[tuple[float, float]]:
    """First cut of the full flow (no VO yet): policies to Overturned in 60 s."""
    tail = min(m["end"], m["at_top"] + 4.5)
    return [
        (0.0, m["load"] + 0.3), (4.5 - (m["create"] - m["load"] - 0.3), m["load"] + 0.3),  # policies, held
        (4.5, m["create"]), (4.5 + m["start"] - m["create"] + 0.5, m["start"] + 0.5),  # accident form at 1x
        (14.0, m["claim_review"]),                                     # intake: agent reads the bill email
        (17.3, m["claim_go"] - 1.6), (18.9, m["claim_go"]),           # extracted claim, then approve at 1x
        (19.4, m["claim_go"] + 0.5),
        (22.0, m["submit_done"]), (23.0, m["email_done"]),            # files the claim, emails confirmation
        (26.5, m["denied"]),                                           # watches until the insurer denies
        (31.0, m["parallel"]),                                         # reads the denial
        (32.0, m["both_aetna"]),                                       # browsers starting, fast
        (37.5, m["review"]),                                           # the two agents on Bing and aetna.com
        (43.4, m["approve"] - 1.6), (45.0, m["approve"]), (45.8, m["approve"] + 0.8),
        (51.0, m["file_done"]), (52.0, m["overturn"] - 1.4),           # filing, first status check
        (53.4, m["overturn"]), (53.8, m["overturn"] + 0.4), (54.6, m["recheck"]),
        (55.5, m["at_top"]),                                           # agent re-checks; back at the top
        (55.5 + (tail - m["at_top"]), tail), (DUR, tail),
    ]


def anchors_full_vo(m: dict[str, float]) -> list[tuple[float, float]]:
    """Full flow on the one-take monologue. Word times inside segments come from pauses in monologue.mp3
    (ffmpeg silencedetect): "hit start" 8.2-8.8, "and approve" 16.9-17.5, "denied" 26.0-26.5, "Approved." 44.8-45.4."""
    mk = json.loads((VIDEO / "vo_live_full" / "monologue_marks.json").read_text())
    create_at, start_at, claim_at, denied_at, approve_at = 5.2, 8.6, 17.2, 26.1, 45.0
    tail = min(m["end"], m["at_top"] + (DUR - mk["result"]))
    return [
        (0.0, m["load"] + 0.3), (create_at - (m["create"] - m["load"] - 0.3), m["load"] + 0.3),  # policies, held
        (create_at, m["create"]),                                      # "Create a claim" at 1x
        (start_at, m["start"]), (mk["intake"], m["start"] + mk["intake"] - start_at),  # form, then "hit start"
        (mk["review"], m["claim_review"]),                             # agent reads the bill email
        (claim_at - 1.6, m["claim_go"] - 1.6), (claim_at, m["claim_go"]),  # extracted claim, click on "approve"
        (mk["submit"], m["claim_go"] + mk["submit"] - claim_at),
        (21.0, m["submit_done"]), (mk["watch"], m["email_done"]),     # files the claim, emails a confirmation
        (denied_at - 0.4, m["denied"] - 0.4), (denied_at + 0.6, m["denied"] + 0.6),  # watch; Denied on "denied"
        (mk["aetna"], m["parallel"]),                                  # reads the denial
        (mk["aetna"] + 1.0, m["both_aetna"]), (mk["letter"], m["review"]),  # browsers start; the two agents
        (approve_at - 1.6, m["approve"] - 1.6), (approve_at, m["approve"]),  # evidence, letter; click on "Approved."
        (mk["file"], m["approve"] + mk["file"] - approve_at),
        (50.6, m["file_done"]), (mk["check"], m["overturn"] - 1.4),   # filing, first status check
        (mk["check"] + 1.4, m["overturn"]), (mk["check"] + 1.8, m["overturn"] + 0.4),
        (mk["check"] + 2.8, m["recheck"]),                             # reviewer, then Check status again
        (mk["result"], m["at_top"]),                                   # agent re-checks; page back at the top
        (mk["result"] + (tail - m["at_top"]), tail), (DUR, tail),
    ]


def segments_real(ev: list[dict], clicks: dict[str, dict], a: list[tuple[float, float]]) -> dict:
    """Real start/end (s from recording start) of each phase, plus where it lands in the cut."""
    ch, m = step_changes(ev), full_marks(ev, clicks)
    out_of = lambda st: round(float(np.interp(st, [p[1] for p in a], [p[0] for p in a])), 2)
    span = lambda k, n=0: (when(ch, k, "running", n), next((t for t, v in ch.get(k, []) if v in ("done", "failed")
                                                            and t > (when(ch, k, "running", n) or 0)), None))
    watch_ts = []
    for e in ev:  # each new entry in state["watch"] is one finished claim check
        if e["kind"] == "state" and len(e.get("watch") or []) > len(watch_ts):
            watch_ts += [(e["t"], w["status"]) for w in e["watch"][len(watch_ts):]]
    rows = [
        ("policies", m["load"], m["create"]), ("accident_form", m["create"], m["start"]),
        ("intake", *span("intake")), ("claim_review", m["claim_review"], m["claim_go"]),
        ("claim_approve_click", m["claim_go"], m["claim_go"]), ("claim_submit", *span("claim_submit")),
        ("email", *span("email")), ("watch", *span("watch")),
        *[(f"watch_check_{i + 1}_{st}", t, t) for i, (t, st) in enumerate(watch_ts)],
        ("denied", m["denied"], m["denied"]), ("appeal_read", *span("read")),
        ("aetna_parallel", when(ch, "criteria", "running"), max(when(ch, "criteria", "done") or 0, when(ch, "rules", "done") or 0)),
        ("draft", *span("draft")), ("review_letter", m["review"], m["approve"]),
        ("approve_click", m["approve"], m["approve"]), ("filing", *span("file")), ("status_check", *span("status")),
        ("reviewer_and_check", m["overturn"], m["recheck"]), ("recheck", *span("status", 1)),
        ("overturned", m["overturned"], m["end"]),
    ]
    return {"note": "real_* = seconds from recording start (raw.webm); out_* = seconds in overturn_live_full.mp4",
            "phases": [{"phase": n, "real_start": s0, "real_end": s1,
                        "out_start": out_of(s0) if s0 is not None else None,
                        "out_end": out_of(s1) if s1 is not None else None} for n, s0, s1 in rows]}


def anchors(m: dict[str, float]) -> list[tuple[float, float]]:
    """(out_t, src_t) pairs; between pairs the map is linear. A pair with equal src_t holds a frame."""
    out = []
    for o, src in CUT["anchors"](m):  # a too-short real gap (mock runs) becomes a hold, never a backwards jump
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
    """(out_start, out_end, zoom, cx, cy[, ramp]) in source pixels; outside them the camera is at 1x.
    A ramp target glides there across its whole window (slow push-in) instead of arriving at once."""
    out_of = lambda st: float(np.interp(st, [p[1] for p in a], [p[0] for p in a]))
    tg = []
    for c in clicks.values():
        to = out_of(c["t"])
        # zoom out before the result segment so its headline is fully in view when it starts
        tg.append((to - 0.9, min(to + 0.9, CUT["result"][0] - 0.8), CLICK_ZOOM, c["x"], c["y"]))
    hover = next((e for e in ev if e["kind"] == "hover"), None)
    if hover:
        th = out_of(hover["t"])
        tg.append((th - 0.5, th + 1.4, 1.45, hover["x"], hover["y"]))
    for o0, o1, z in CUT["live_zooms"]:
        b = nearest_region(ev, "#live", src_time(a, o0))
        if b:
            vis_h = min(b[3], H - b[1])
            tg.append((o0, o1, z, b[0] + b[2] / 2, b[1] + vis_h / 2))
    if CUT["intro"]:  # slow push-in on the idle dashboard
        o0, o1, z = CUT["intro"]
        tg.append((o0, o1, z, W * 0.55, H * 0.42, True))
    r0, r1, rz, ramp = CUT["result"]
    rt = src_time(a, (r0 + r1) / 2)
    took, head = nearest_region(ev, "#took", rt), nearest_region(ev, "#head", rt)
    if took and head:  # frame the result headline and the "agent work · N clicks from you" line together
        x0, x1, y0, y1 = head[0], max(head[0] + head[2], took[0] + took[2]), head[1], took[1] + took[3]
        rz = min(rz, W / (x1 - x0 + 160), H / (y1 - y0 + 160))  # never zoom so far that either edge is cut
        tg.append((r0, r1, rz, (x0 + x1) / 2, (y0 + y1) / 2, ramp))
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
        rest = np.array([1.0, W / 2, H / 2])
        goal = rest
        if cur:
            g = cur[-1]
            goal = np.array(g[2:5])
            if len(g) > 5 and g[5]:
                k = (t - g[0]) / (g[1] - g[0])
                goal = rest + (goal - rest) * (k * k * (3 - 2 * k))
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
    r = subprocess.run(["ffmpeg", "-nostats", "-i", str(CUT["vo"]), "-af", f"{COMP},ebur128", "-f", "null", "-"],
                       capture_output=True, text=True, check=True)
    lufs = float(r.stderr.rsplit("I:", 1)[1].split("LUFS")[0])
    return target - lufs


def audio_args() -> list[str]:
    if CUT["vo"] is None:  # first cut without a voice-over yet
        return ["-an"]
    return ["-i", str(CUT["vo"]), "-filter:a", f"apad,{COMP},volume={vo_gain_db():.2f}dB,alimiter=limit=0.85:level=false",
            "-ar", "48000", "-c:a", "aac", "-b:a", "192k"]


def main() -> None:
    tl, ev, clicks = load()
    a = anchors(full_marks(ev, clicks) if FULL else marks(ev, clicks))
    if FULL and not FULL_VO:
        (LIVE / "segments_real.json").write_text(json.dumps(segments_real(ev, clicks, a), indent=1))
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
    (CUT["out"].with_suffix(".segments.json")).write_text(json.dumps({"anchors": a, "segments": segs}, indent=1))
    enc = subprocess.Popen(
        ["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", str(FPS),
         "-i", "-", *audio_args(),
         "-c:v", "libx264", "-preset", "medium", "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
         "-t", str(DUR), str(CUT["out"])], stdin=subprocess.PIPE)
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
    stills = CUT["stills_dir"]
    stills.mkdir(exist_ok=True)
    for s in CUT["stills"]:
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", str(s), "-i", str(CUT["out"]), "-frames:v", "1",
                        str(stills / f"t{s:04.1f}.png")], check=True)
    print("->", CUT["out"])


CUT = cut()
DUR = CUT.get("dur", DUR)

if __name__ == "__main__":
    main()
