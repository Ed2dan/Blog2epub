#!/usr/bin/env python3
"""Example TubeAlfred command hook for fetch_playlist_subs.py.

Usage:
  export TUBEALFRED_CMD='python3 examples/tubealfred_hook.py'
  export TUBEALFRED_API_URL='https://your-tubealfred-rest-base'
  export TUBEALFRED_API_KEY='...'

The downloader invokes: python3 examples/tubealfred_hook.py <video_id>
This sample calls the URL configured in TUBEALFRED_API_URL; it does not hardcode
an unauthenticated public endpoint.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.parse
import urllib.request


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: tubealfred_hook.py <video_id>")
    video_id = sys.argv[1]
    base = (os.environ.get("TUBEALFRED_API_URL") or "").strip()
    if not base:
        raise SystemExit("Set TUBEALFRED_API_URL to your TubeAlfred REST base or URL template")
    if "{video_id}" in base:
        url = base.format(video_id=urllib.parse.quote(video_id))
    else:
        url = base.rstrip("/") + f"/v1/youtube/video/{urllib.parse.quote(video_id)}/transcript/fast"
    headers = {"Accept": "application/json"}
    key = (os.environ.get("TUBEALFRED_API_KEY") or "").strip()
    if key:
        headers["Authorization"] = f"Bearer {key}"
        headers["X-API-Key"] = key
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=40) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    json.dump(payload, sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
