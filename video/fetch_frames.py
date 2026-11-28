"""Download the real screenshots an H agent saw during a session, with cursor position, URL and reasoning text.

Usage: uv run --env-file .env python video/fetch_frames.py <label> <session_id> [<label> <session_id> ...]
Writes video/out/frames/<label>/NNN.png and index.json (one entry per observation, in order).
"""

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://agp.eu.hcompany.ai/api/v2"
OUT = Path(__file__).parent / "out" / "frames"


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def get(url: str) -> bytes:
    """Screenshots redirect to a pre-signed S3 URL that rejects our auth header, so follow redirects bare."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ['HAI_API_KEY']}"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=60) as resp:
            return resp.read()
    except urllib.error.HTTPError as err:
        if err.code not in (301, 302, 303, 307, 308):
            raise
        with urllib.request.urlopen(err.headers["Location"], timeout=60) as resp:
            return resp.read()


def events(session_id: str) -> list[dict]:
    out: list[dict] = []
    page = 1
    while True:  # the API pages from 1 and rejects pages past the end, so stop on its reported total
        batch = json.loads(get(f"{API}/sessions/{session_id}/events?size=100&page={page}"))
        out += batch["items"]
        if not batch["items"] or len(out) >= batch["total"]:
            return out
        page += 1


def fetch(label: str, session_id: str) -> int:
    folder = OUT / label
    folder.mkdir(parents=True, exist_ok=True)
    index, thought = [], ""
    for e in events(session_id):
        data = e.get("data") or {}
        if data.get("kind") == "policy_event" and isinstance(data.get("text"), str):
            thought = data["text"].strip()
        image = data.get("image") or {}
        if data.get("kind") != "observation_event" or image.get("type") != "url":
            continue
        n = len(index)
        (folder / f"{n:03d}.png").write_bytes(get(image["source"]))
        meta = data.get("metadata") or {}
        index.append({"file": f"{n:03d}.png", "t": e["timestamp"], "url": meta.get("url"), "title": meta.get("title"),
                      "cursor": meta.get("cursor_position"), "viewport": meta.get("viewport_size"),
                      "thought_before": thought})
    (folder / "index.json").write_text(json.dumps(index, indent=1))
    return len(index)


if __name__ == "__main__":
    args = sys.argv[1:]
    assert args and len(args) % 2 == 0, __doc__
    for label, sid in zip(args[::2], args[1::2]):
        print(label, fetch(label, sid), "frames")
