"""Read the screenshots an H agent saw from the H Agents API session events (shared by the dashboard and video/)."""

import json
import os
import urllib.error
import urllib.request
from typing import Any

API = "https://agp.eu.hcompany.ai/api/v2"
PAGE = 100


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: object, **kwargs: object) -> None:
        return None


def get(url: str, timeout: float = 60) -> bytes:
    """Screenshots redirect to a pre-signed S3 URL that rejects our auth header, so follow redirects bare."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {os.environ['HAI_API_KEY']}"})
    try:
        with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as err:
        if err.code not in (301, 302, 303, 307, 308):
            raise
        with urllib.request.urlopen(err.headers["Location"], timeout=timeout) as resp:
            return resp.read()


def events(session_id: str, known: list[dict] | None = None, timeout: float = 60) -> list[dict]:
    """All events of a session. Pass the list from an earlier call to fetch only the pages after it."""
    page = len(known or []) // PAGE + 1
    out = (known or [])[: (page - 1) * PAGE]
    while True:  # the API pages from 1 and rejects pages past the end, so stop on its reported total
        batch = json.loads(get(f"{API}/sessions/{session_id}/events?size={PAGE}&page={page}", timeout))
        out += batch["items"]
        if not batch["items"] or len(out) >= batch["total"]:
            return out
        page += 1


def observations(evts: list[dict]) -> list[dict[str, Any]]:
    """One entry per screenshot, in order: image URL, page URL and title, cursor, and the agent's last thought."""
    out, thought = [], ""
    for e in evts:
        data = e.get("data") or {}
        if data.get("kind") == "policy_event" and isinstance(data.get("text"), str):
            thought = data["text"].strip()
        image = data.get("image") or {}
        if data.get("kind") != "observation_event" or image.get("type") != "url":
            continue
        meta = data.get("metadata") or {}
        out.append({"image": image["source"], "t": e.get("timestamp"), "url": meta.get("url"), "title": meta.get("title"),
                    "cursor": meta.get("cursor_position"), "viewport": meta.get("viewport_size"),
                    "thought_before": thought})
    return out
