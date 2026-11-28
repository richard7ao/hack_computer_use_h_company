"""Assemble the 60 s Overturn video: problem half (24 s) + demo half (36 s), music under the voice-over.

  python3 video/assemble.py          -> video/out/overturn_demo.mp4 (+ 6 stills in video/out/final_stills/)

Waits up to 30 min for out/problem_sub8.mp4; if it never appears, assembles the demo half alone and says so.
Music: trimmed 0.464 s so a beat lands on t=0, -14 dB, ducked further under the voice (sidechain), faded out at the end.
Loudness: two-pass loudnorm to -14 LUFS integrated, -1 dBTP.
"""
import os
import json
import subprocess
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / 'out'
PROBLEM = OUT / os.environ.get('PROBLEM', 'problem_sub8.mp4')
DEMO = OUT / os.environ.get('DEMO', 'demo.mp4')
VO = HERE / os.environ.get('VO', 'vo/vo_track.wav')
MUSIC = HERE / os.environ.get('MUSIC', 'vo/music.mp3')
FINAL = OUT / os.environ.get('FINAL', 'overturn_demo.mp4')
STILLS = OUT / os.environ.get('STILLS', 'final_stills')
BEAT0 = float(os.environ.get('BEAT0', 0.464))
MUSIC_DB, LUFS, WAIT_S = -14, -14, 30 * 60
STILL_T = [2, 14, 25, 38, 47, 58]


def run(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, check=True, capture_output=True, text=True)


def duration(path: Path) -> float:
    return float(run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)]).stdout)


def wait_for(path: Path) -> bool:
    t0 = time.time()
    while not path.exists():
        if time.time() - t0 > WAIT_S:
            return False
        print(f'waiting for {path.name} ...', flush=True)
        time.sleep(30)
    return True


def audio_graph(mi: int, vi: int, video_s: float, offset_s: float, loudnorm: str) -> str:
    # input mi = music, vi = voice; the voice track is laid out on the full 60 s grid, so trim it when the problem half is absent
    return (f'[{mi}:a]atrim=start={BEAT0},asetpts=PTS-STARTPTS,apad,atrim=0:{video_s},volume={MUSIC_DB}dB,'
            f'afade=t=out:st={video_s - 2}:d=2,aformat=sample_rates=48000:channel_layouts=stereo[m];'
            f'[{vi}:a]atrim=start={offset_s},asetpts=PTS-STARTPTS,apad,atrim=0:{video_s},'
            f'aformat=sample_rates=48000:channel_layouts=stereo,asplit=2[v][vs];'
            f'[m][vs]sidechaincompress=threshold=0.03:ratio=4:attack=20:release=350[md];'
            f'[md][v]amix=inputs=2:normalize=0:duration=first,{loudnorm}[a]')


def main() -> None:
    have_problem = wait_for(PROBLEM)
    assert DEMO.exists(), f'missing {DEMO}; run render_demo.py video first'
    parts = ([PROBLEM] if have_problem else []) + [DEMO]
    video_s = sum(duration(p) for p in parts)
    offset_s = 0.0 if have_problem else 24.0
    if not have_problem:
        print(f'WARNING: {PROBLEM.name} never appeared; assembling the demo half alone ({video_s:.1f} s)')

    n = len(parts)
    vin = []
    for p in parts:
        vin += ['-i', str(p)]
    concat = ''.join(f'[{i}:v]' for i in range(n)) + f'concat=n={n}:v=1:a=0[vv]'
    ain = ['-i', str(MUSIC), '-i', str(VO)]
    def graph(loudnorm: str) -> str:  # video inputs come first, then music and voice
        return audio_graph(n, n + 1, video_s, offset_s, loudnorm)

    # pass 1: measure loudness of the mix
    measure = run(['ffmpeg', '-hide_banner', '-y', *vin, *ain, '-filter_complex',
                   graph(f'loudnorm=I={LUFS}:TP=-1:LRA=11:print_format=json'), '-map', '[a]', '-f', 'null', '-']).stderr
    m = json.loads(measure[measure.rindex('{'):measure.rindex('}') + 1])
    ln = (f"loudnorm=I={LUFS}:TP=-1:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,"
          f"aresample=48000")
    # pass 2: final encode
    run(['ffmpeg', '-hide_banner', '-v', 'error', '-y', *vin, *ain, '-filter_complex', f'{concat};{graph(ln)}',
         '-map', '[vv]', '-map', '[a]', '-t', f'{video_s:.3f}', '-r', '60',
         '-c:v', 'libx264', '-preset', 'slow', '-crf', '16', '-pix_fmt', 'yuv420p',
         '-c:a', 'aac', '-b:a', '192k', '-ar', '48000', '-movflags', '+faststart', str(FINAL)])

    # verify
    info = json.loads(run(['ffprobe', '-v', 'error', '-show_entries',
                           'format=duration:stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate',
                           '-of', 'json', str(FINAL)]).stdout)
    dur = float(info['format']['duration'])
    kinds = sorted(s['codec_type'] for s in info['streams'])
    print(json.dumps(info, indent=1))
    lufs = run(['ffmpeg', '-hide_banner', '-i', str(FINAL), '-af', 'ebur128', '-f', 'null', '-']).stderr
    print('loudness:', lufs[lufs.rindex('I:'):].split('\n')[0].strip())
    assert kinds == ['audio', 'video'], kinds
    assert abs(dur - (60.0 if have_problem else 36.0)) <= 0.1, dur

    STILLS.mkdir(exist_ok=True)
    for t in STILL_T:
        if t < dur:
            run(['ffmpeg', '-v', 'error', '-y', '-ss', str(t), '-i', str(FINAL), '-frames:v', '1', str(STILLS / f't{t:02d}.png')])
    print(f'{FINAL}  {dur:.3f} s  problem half: {"yes" if have_problem else "MISSING"}')


if __name__ == '__main__':
    main()
