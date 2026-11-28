"""Download the real screenshots an H agent saw during a session, with cursor position, URL and reasoning text.

Usage: uv run --env-file .env python video/fetch_frames.py <label> <session_id> [<label> <session_id> ...]
Writes video/out/frames/<label>/NNN.png and index.json (one entry per observation, in order).
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script from video/, not as a package
from agent.screens import events, get, observations  # noqa: E402

OUT = Path(__file__).parent / "out" / "frames"


def fetch(label: str, session_id: str) -> int:
    folder = OUT / label
    folder.mkdir(parents=True, exist_ok=True)
    index = []
    for n, obs in enumerate(observations(events(session_id))):
        (folder / f"{n:03d}.png").write_bytes(get(obs.pop("image")))
        index.append({"file": f"{n:03d}.png", **obs})
    (folder / "index.json").write_text(json.dumps(index, indent=1))
    return len(index)


if __name__ == "__main__":
    args = sys.argv[1:]
    assert args and len(args) % 2 == 0, __doc__
    for label, sid in zip(args[::2], args[1::2]):
        print(label, fetch(label, sid), "frames")
