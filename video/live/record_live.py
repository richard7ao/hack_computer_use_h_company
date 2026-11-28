"""Record one REAL live run of the Overturn dashboard with a visible cursor, plus a JSON timeline.

  uv run --env-file .env --with playwright python video/live/record_live.py          real run (spends H credit)
  uv run --env-file .env --with playwright python video/live/record_live.py --mock   dry run on ?mock= states (free)

Outputs (video/out/live/, or video/out/live/mock/ for --mock): raw.webm (Playwright video), timeline.json.
Timeline times are seconds from video start (t0 = page creation, when Playwright starts recording).
"""
import json
import math
import os
import shutil
import sys
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

MOCK = "--mock" in sys.argv
FULL = "--full" in sys.argv  # hands-off flow: policies, accident form, claim, watch, denial, appeal
DASH = "http://127.0.0.1:8702"
OUT = Path(__file__).resolve().parents[1] / "out" / ("live_full" if FULL else "live") / ("mock" if MOCK else "")
W, H = 1920, 1080
RUN_TIMEOUT = 60 if MOCK else 25 * 60  # per wait; a real appeal run takes ~5.5 min, the full flow ~10-12

CURSOR_JS = """
(() => {
  const mk = () => {
    if (document.getElementById('__cur')) return;
    const c = document.createElement('div');
    c.id = '__cur';
    c.innerHTML = '<svg width="30" height="30" viewBox="0 0 24 24"><path d="M4 2 L4 19 L8.5 14.8 L11.6 21.6 L14.3 20.4 L11.3 13.7 L17.5 13.7 Z" fill="#1d1d1b" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
    Object.assign(c.style, {position:'fixed', left:'0', top:'0', zIndex:2147483647, pointerEvents:'none',
      transform:'translate(-100px,-100px)', filter:'drop-shadow(0 2px 3px rgba(0,0,0,.28))'});
    const r = document.createElement('div');
    r.id = '__ring';
    Object.assign(r.style, {position:'fixed', left:'0', top:'0', width:'44px', height:'44px', marginLeft:'-22px', marginTop:'-22px',
      borderRadius:'50%', background:'rgba(31,94,70,.28)', zIndex:2147483646, pointerEvents:'none', opacity:'0',
      transform:'translate(-100px,-100px) scale(.3)'});
    document.documentElement.append(r, c);
    let x = -100, y = -100;
    addEventListener('mousemove', e => { x = e.clientX; y = e.clientY; c.style.transform = `translate(${x - 4}px,${y - 2}px)`; }, true);
    addEventListener('mousedown', () => {
      r.animate([{opacity: .9, transform: `translate(${x}px,${y}px) scale(.3)`}, {opacity: 0, transform: `translate(${x}px,${y}px) scale(1.4)`}],
                {duration: 550, easing: 'cubic-bezier(.2,.7,.3,1)'});
      c.animate([{scale: 1}, {scale: .82}, {scale: 1}], {duration: 220});
    }, true);
  };
  if (document.readyState === 'loading') addEventListener('DOMContentLoaded', mk); else mk();
})();
"""


class Timeline:
    def __init__(self) -> None:
        self.t0 = time.monotonic()
        self.events = []
        self.lock = threading.Lock()

    def now(self) -> float:
        return round(time.monotonic() - self.t0, 3)

    def log(self, kind: str, **data) -> None:
        with self.lock:
            self.events.append({"t": self.now(), "kind": kind, **data})
        print(f"[{self.now():7.1f}] {kind} {json.dumps(data)[:160]}", flush=True)


def summary(state: dict) -> dict:
    return {"steps": {k: v["status"] for k, v in state["steps"].items()},
            "errors": {k: v["error"] for k, v in state["steps"].items() if v["error"]},
            "confirmation": state["confirmation"], "appeal_status": state["appeal_status"],
            "claim_number": (state.get("claim") or {}).get("claim_number"), "claim_status": state.get("claim_status"),
            "watch": state.get("watch"), "outcome": state.get("outcome"),
            "agent_seconds": round(state.get("agent_seconds") or 0)}


class Poller(threading.Thread):
    """GET /api/state every 1 s; logs every change (agent_seconds ticks alone are not a change)."""

    def __init__(self, tl: Timeline) -> None:
        super().__init__(daemon=True)
        self.tl, self.state, self.stop = tl, None, threading.Event()

    def run(self) -> None:
        last = None
        while not self.stop.is_set():
            try:
                with urllib.request.urlopen(f"{DASH}/api/state", timeout=5) as r:
                    s = summary(json.loads(r.read()))
                self.state = s
                key = {k: v for k, v in s.items() if k != "agent_seconds"}
                if key != last:
                    self.tl.log("state", **s)
                    last = key
            except Exception as exc:  # keep polling; a blip is logged, not fatal
                self.tl.log("poll_error", error=repr(exc))
            self.stop.wait(1.0)


class Driver:
    def __init__(self, page, tl: Timeline) -> None:
        self.page, self.tl = page, tl
        self.x, self.y = W * 0.55, H * 0.6

    def move(self, x: float, y: float, dur: float = 0.8) -> None:
        """Ease-in-out cursor glide in ~60 Hz steps."""
        x0, y0 = self.x, self.y
        n = max(2, int(dur * 60))
        for i in range(1, n + 1):
            e = 0.5 - 0.5 * math.cos(math.pi * i / n)
            self.page.mouse.move(x0 + (x - x0) * e, y0 + (y - y0) * e)
            time.sleep(dur / n * 0.5)  # mouse.move itself takes a few ms
        self.x, self.y = x, y

    def box(self, sel: str) -> dict:
        el = self.page.locator(sel).first
        el.wait_for(state="visible", timeout=30_000)
        return el.bounding_box()

    def scroll_into_view(self, sel: str, block: float = 0.45) -> None:
        """Smoothly scroll so sel sits at `block` of the viewport height (no jump scrolls on camera)."""
        target = self.page.evaluate("""([sel, block]) => {
            const r = document.querySelector(sel).getBoundingClientRect();
            const max = document.documentElement.scrollHeight - innerHeight;
            return Math.max(0, Math.min(max, scrollY + r.top + r.height / 2 - innerHeight * block)); }""", [sel, block])
        self.scroll_to(target)

    def scroll_to(self, y: float, dur: float | None = None) -> None:
        start = self.page.evaluate("scrollY")
        dist = abs(y - start)
        if dist < 4:
            return
        dur = dur or min(2.4, 0.6 + dist / 900)
        self.tl.log("scroll", from_y=round(start), to_y=round(y), dur=round(dur, 2))
        self.page.evaluate("""([y0, y1, ms]) => new Promise(res => {
            const t0 = performance.now();
            const f = now => { const k = Math.min(1, (now - t0) / ms), e = k < .5 ? 4*k*k*k : 1 - Math.pow(-2*k + 2, 3) / 2;
              scrollTo(0, y0 + (y1 - y0) * e); k < 1 ? requestAnimationFrame(f) : res(); };
            requestAnimationFrame(f); })""", [start, y, dur * 1000])

    def click(self, sel: str, label: str) -> None:
        self.scroll_into_view(sel)
        b = self.box(sel)
        cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        self.move(cx, cy, 0.9)
        time.sleep(0.35)
        self.tl.log("click", target=label, selector=sel, x=round(cx), y=round(cy),
                    box=[round(b["x"]), round(b["y"]), round(b["width"]), round(b["height"])])
        self.page.mouse.down()
        time.sleep(0.08)
        self.page.mouse.up()
        time.sleep(0.4)

    def region(self, sel: str) -> list[int] | None:
        """Log where an element is on screen, for the composer's zoom targets."""
        b = self.page.evaluate("""sel => { const e = document.querySelector(sel);
            if (!e || !e.offsetParent) return null; const r = e.getBoundingClientRect();
            return [Math.round(r.x), Math.round(r.y), Math.round(r.width), Math.round(r.height)]; }""", sel)
        if b:
            self.tl.log("region", selector=sel, box=b)
        return b

    def idle_life(self, k: int) -> None:
        """A gentle hover over the live screen or the journey bar, so a waiting stretch is not frozen."""
        live = self.region("#live")
        self.region("#journey")
        if live and k % 3 != 2:
            x = live[0] + live[2] * (0.3 + 0.4 * ((k * 37) % 10) / 10)
            y = live[1] + min(live[3], H - live[1]) * (0.35 + 0.3 * ((k * 53) % 10) / 10)
        else:
            j = self.box("#journey")
            x, y = j["x"] + j["width"] * (0.15 + 0.7 * ((k * 29) % 10) / 10), j["y"] + j["height"] * 0.45
        self.move(x, min(y, H - 40), 1.6)


def wait_until(drv: Driver, tl: Timeline, pred, what: str, life: bool = True, timeout: float = RUN_TIMEOUT) -> None:
    tl.log("wait_start", what=what)
    t_end, k, next_life = time.monotonic() + timeout, 0, time.monotonic() + 3
    while not pred():
        if time.monotonic() > t_end:
            raise TimeoutError(f"timed out waiting for: {what}")
        if life and time.monotonic() >= next_life:
            drv.idle_life(k)
            k += 1
            next_life = time.monotonic() + 10
        time.sleep(0.25)
    tl.log("wait_end", what=what)


def full_start(drv: Driver, tl: Timeline, page, st, step, failed) -> None:
    """Policies, accident form, intake, claim approval, then watch until the denial hands over to the appeal."""
    tl.log("phase", name="policies")
    drv.region("#policies")
    time.sleep(1.0)
    drv.click("#policies [data-act=newClaim]", "Create a claim")
    tl.log("phase", name="accident_form")
    drv.region("#accident")
    a = drv.box("#aIncident")
    drv.move(a["x"] + a["width"] * 0.6, a["y"] + a["height"] * 0.5, 1.0)
    time.sleep(2.0)
    drv.click("#aGo", "Start the claim with the agent")
    tl.log("phase", name="intake")
    time.sleep(1.5)
    drv.scroll_to(0, 0.8)

    def ok() -> None:
        if failed():
            raise RuntimeError(f"step failed: {st().get('errors')}")
    if not MOCK:
        wait_until(drv, tl, lambda: (ok(), step("claim_review") == "running")[1], "claim_review running")
        time.sleep(1.5)
    tl.log("phase", name="claim_review")
    # two markups carry the button (hero card, claim panel); click the first visible one
    # (re-tagged before each use: a re-render can replace the node)
    tag = """() => { const b = [...document.querySelectorAll('[data-act=claimGo]')].find(e => e.offsetParent);
        if (b) b.id = '__claimgo'; return !!b; }"""
    page.wait_for_function(tag, timeout=60_000)
    drv.scroll_into_view("#__claimgo", 0.45)
    drv.region("#billPanel")
    time.sleep(1.5)
    page.evaluate(tag)
    drv.click("#__claimgo", "Approve and file claim")
    tl.log("phase", name="claim_submit")
    time.sleep(1.0)
    drv.scroll_to(0, 0.8)


def reset_portal() -> None:
    url = os.environ["PORTAL_URL"].rstrip("/") + "/reviewer/reset"
    data = urllib.parse.urlencode({"key": os.environ["REVIEWER_KEY"], **({"mode": "full"} if FULL else {})}).encode()
    with urllib.request.urlopen(url, data, timeout=20) as r:
        print("portal reset:", r.read().decode())


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    vids = OUT / "video_tmp"
    shutil.rmtree(vids, ignore_errors=True)
    if not MOCK:
        reset_portal()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        ctx = browser.new_context(viewport={"width": W, "height": H}, device_scale_factor=1,
                                  record_video_dir=str(vids), record_video_size={"width": W, "height": H})
        ctx.add_init_script(CURSOR_JS)
        page = ctx.new_page()
        tl = Timeline()  # video recording starts with the page
        errors = []
        page.on("pageerror", lambda e: (errors.append(str(e)), tl.log("pageerror", error=str(e))))
        poller = Poller(tl)
        drv = Driver(page, tl)
        st = lambda: poller.state or {"steps": {}}
        step = lambda k: st()["steps"].get(k)
        dom = lambda js: (lambda: page.evaluate(js))
        failed = lambda: any(v == "failed" for v in st()["steps"].values())
        result = "ok"
        try:
            page.goto(DASH + (("/?mock=policies" if FULL else "/?mock=investigating") if MOCK else "/"))
            page.wait_for_load_state("networkidle")
            tl.log("page_load", url=page.url)
            if not MOCK:
                poller.start()
            page.mouse.move(drv.x, drv.y)
            drv.region("#fight")
            time.sleep(2.0)

            if FULL:
                full_start(drv, tl, page, st, step, failed)
                if MOCK:
                    tl.log("end")
                    return
            else:
                # b) Fight
                drv.click("#fight", "Fight this denial")
            tl.log("phase", name="agent_investigate")
            if MOCK and not FULL:  # the mock's Fight button is disabled while "investigating"; arrow keys step mock states
                time.sleep(6)
                page.keyboard.press("ArrowRight")
            time.sleep(1.5)
            drv.region("#live")

            # c) wait for the approve step, with gentle life every ~10 s
            def approve_ready():
                if failed():
                    raise RuntimeError(f"step failed: {st().get('errors')}")
                return step("approve") == "running"
            wait_until(drv, tl, dom("!!document.getElementById('approve').offsetParent") if MOCK else approve_ready,
                       "approve step running")
            tl.log("phase", name="review")
            time.sleep(1.5)
            drv.scroll_to(0, 0.8)
            time.sleep(1.2)

            # d) evidence cards + letter (citation chips), then approve
            drv.scroll_into_view("#grid", 0.3)
            drv.region("#grid")
            g = drv.box("#grid")
            drv.move(g["x"] + g["width"] * 0.55, g["y"] + 160, 1.0)
            time.sleep(1.0)
            y0 = page.evaluate("scrollY")
            drv.scroll_to(y0 + 420, 2.2)
            time.sleep(0.6)
            chip = page.locator("#preview a.cite").first
            if chip.count():
                drv.scroll_into_view("#preview a.cite", 0.5)
                b = chip.bounding_box()
                drv.move(b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, 1.0)
                drv.region("#page")
                tl.log("hover", target="citation chip", x=round(b["x"] + b["width"] / 2), y=round(b["y"] + b["height"] / 2))
                time.sleep(1.8)
            drv.click("#approve", "Approve and file")
            tl.log("phase", name="filing")
            time.sleep(1.0)
            drv.scroll_to(0, 1.0)

            # e) filing until "Under review"
            def under_review():
                if failed():
                    raise RuntimeError(f"step failed: {st().get('errors')}")
                s = st()
                busy = any(v == "running" for v in s["steps"].values())
                return (s.get("appeal_status") or "").lower() == "under review" and not busy
            wait_until(drv, tl, dom("/under review/i.test(document.getElementById('astatus').textContent)") if MOCK
                       else under_review, "status Under review")
            tl.log("phase", name="reviewer")
            time.sleep(1.5)

            # f) reviewer decides, then check status again
            drv.click("#overturn", "Reviewer decides (demo)")
            time.sleep(2.0)
            if not MOCK:
                drv.click("#recheck", "Check status again")
                tl.log("phase", name="recheck")

                def overturned():
                    if failed():
                        raise RuntimeError(f"step failed: {st().get('errors')}")
                    return st().get("appeal_status") == "Overturned - claim approved"
                wait_until(drv, tl, overturned, "Overturned")
            else:
                drv.click("#recheck", "Check status again")
            tl.log("phase", name="overturned")
            time.sleep(1.0)
            # g) result
            drv.scroll_to(0, 1.2)
            drv.region("#head")
            drv.region("#took")
            time.sleep(3.0)
            t = drv.box("#took")
            drv.move(t["x"] + t["width"] * 0.5, t["y"] + t["height"] / 2 + 24, 1.2)
            drv.region("#conf")
            time.sleep(3.0)
            tl.log("end")
        except Exception as exc:
            result = f"{type(exc).__name__}: {exc}"
            tl.log("error", error=result)
            page.screenshot(path=str(OUT / "error.png"))
        finally:
            poller.stop.set()
            final = None
            if not MOCK:
                try:
                    with urllib.request.urlopen(f"{DASH}/api/state", timeout=5) as r:
                        final = json.loads(r.read())
                except Exception as exc:
                    final = {"error": repr(exc)}
            video = page.video
            ctx.close()
            browser.close()
            shutil.move(video.path(), OUT / "raw.webm")
            shutil.rmtree(vids, ignore_errors=True)
            (OUT / "timeline.json").write_text(json.dumps(
                {"mock": MOCK, "result": result, "viewport": [W, H], "page_errors": errors,
                 "events": tl.events, "final_state": final}, indent=1))
            print("result:", result, "->", OUT)


if __name__ == "__main__":
    main()
