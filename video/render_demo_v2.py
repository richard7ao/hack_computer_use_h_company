"""Render demo_v2.html (window.seek(t), window.DURATION) to stills or a motion-blurred 60 fps video.

  uv run --with playwright python render_demo_v2.py stills        one still per bar (t = k*2 + 1) -> out/demo_v2_stills/
  uv run --with playwright python render_demo_v2.py at 2.0 9.7    single frames -> out/demo_v2_stills/at_2.000.png
  uv run --with playwright python render_demo_v2.py video [n]     n workers (default 4) -> out/demo_v2.mp4

Video: every 60 fps frame is the average of 4 subframes rendered at 240 fps timestamps (ffmpeg tmix=frames=4),
then decimated to 60 fps. Adapted from the making-ui-motion-videos skill's render.py.
"""
import os
import math
import subprocess
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
PAGE = HERE / 'demo_v2.html'
OUT = HERE / 'out'
STILLS = OUT / 'demo_v2_stills'
FPS, BAR = 60, 2.0
SUB = int(os.environ.get('SUB', 8))  # subframes per frame; 8 removes ghosting on fast zooms
NAME = os.environ.get('NAME', 'demo_v2')  # output name, so a re-render never overwrites a file in use


def open_page(p):
    browser = p.chromium.launch()
    page = browser.new_page(viewport={'width': 1920, 'height': 1080}, device_scale_factor=1)
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto(PAGE.as_uri())
    page.evaluate('window.READY')
    if errors:
        raise RuntimeError(f'page errors: {errors}')
    return browser, page


def shot(page, t):
    page.evaluate('t => window.seek(t)', t)
    return page.screenshot(type='png')


def stills():
    STILLS.mkdir(parents=True, exist_ok=True)
    for f in STILLS.glob('b*.png'):
        f.unlink()
    with sync_playwright() as p:
        browser, page = open_page(p)
        n = round(page.evaluate('window.DURATION') / BAR)
        for k in range(n):
            (STILLS / f'b{k:02d}.png').write_bytes(shot(page, k * BAR + 1.0))
        browser.close()
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-framerate', '1', '-i', str(STILLS / 'b%02d.png'),
                    '-vf', f'scale=480:-2,tile=6x{math.ceil(n / 6)}:padding=6:color=white',
                    '-frames:v', '1', str(OUT / 'demo_v2_stills_sheet.png')], check=True)
    print(f'{n} stills -> {STILLS}, sheet -> {OUT / "demo_stills_sheet.png"}')


def at(times):
    STILLS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser, page = open_page(p)
        for t in times:
            (STILLS / f'at_{t:.3f}.png').write_bytes(shot(page, t))
        browser.close()
    print('wrote', ', '.join(f'at_{t:.3f}.png' for t in times))


def render_chunk(job):
    k, f0, f1 = job
    path = OUT / f'{NAME}_chunk_{k:02d}.mp4'
    # tmix output m averages subframes m-3..m; keep every 4th so each frame = exactly its own 4 subframes
    enc = subprocess.Popen(['ffmpeg', '-v', 'error', '-y', '-f', 'image2pipe', '-framerate', str(FPS * SUB), '-c:v', 'png',
                            '-i', '-', '-vf', f'tmix=frames={SUB},select=eq(mod(n\\,{SUB})\\,{SUB - 1}),setpts=N/({FPS}*TB)',
                            '-r', str(FPS), '-c:v', 'libx264', '-preset', 'medium', '-crf', '14', '-pix_fmt', 'yuv420p',
                            str(path)], stdin=subprocess.PIPE)
    with sync_playwright() as p:
        browser, page = open_page(p)
        for n in range(f0, f1):
            for j in range(SUB):
                enc.stdin.write(shot(page, (n * SUB + j) / (FPS * SUB)))
        browser.close()
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError(f'ffmpeg failed on chunk {k}')
    return path


def video(workers):
    OUT.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser, page = open_page(p)
        T = page.evaluate('window.DURATION')
        browser.close()
    n = round(T * FPS)
    step = -(-n // workers)
    jobs = [(k, f0, min(n, f0 + step)) for k, f0 in enumerate(range(0, n, step))]
    with ProcessPoolExecutor(workers) as ex:
        chunks = list(ex.map(render_chunk, jobs))
    lst = OUT / f'{NAME}_chunks.txt'
    lst.write_text(''.join(f"file '{c}'\n" for c in chunks))
    final = OUT / f'{NAME}.mp4'
    subprocess.run(['ffmpeg', '-v', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', str(lst), '-c', 'copy', '-an',
                    '-movflags', '+faststart', str(final)], check=True)
    for c in chunks:
        c.unlink()
    lst.unlink()
    print(f'{final}  ({n} frames at {FPS} fps, {T}s)')


if __name__ == '__main__':
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == 'stills':
        stills()
    elif cmd == 'at':
        at([float(a) for a in args])
    elif cmd == 'video':
        video(int(args[0]) if args else 4)
    else:
        sys.exit(__doc__)
