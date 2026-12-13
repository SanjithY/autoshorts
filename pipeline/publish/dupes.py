"""Duplicate guard: before uploading, look at what was already posted and refuse to post it again.

Checks two places:
  1. state/history.json (every past post's title and queue file)
  2. the channel's latest uploads on YouTube itself (public RSS feed, no extra API scope needed),
     so a video that went up but never made it into history (e.g. the history commit failed) is still caught.
"""
from __future__ import annotations

import re
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET

UA = {"User-Agent": "Mozilla/5.0 (autoshorts duplicate check)"}


def norm(title: str) -> str:
    """Title reduced to plain lowercase words: no hashtags, emoji or punctuation."""
    t = unicodedata.normalize("NFKD", title or "").lower()
    t = re.sub(r"#\w+", " ", t)
    t = re.sub(r"[^a-z0-9 ]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def same(a: str, b: str) -> bool:
    a, b = norm(a), norm(b)
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 20 and short in long_


def _get(url: str, timeout: int = 20) -> str:
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def channel_id(cfg: dict, st: dict) -> str | None:
    """The YouTube channel id: config.yaml "youtube_channel_id", else remembered in state, else looked up
    from the page of the most recent video this bot uploaded."""
    cid = cfg.get("youtube_channel_id") or st.get("yt_channel_id")
    if cid:
        return cid
    vids = [r["id"] for p in reversed(st.get("posts", [])) for r in p.get("results", [])
            if r.get("platform") == "youtube" and r.get("id")]
    for vid in vids[:3]:
        try:
            html = _get(f"https://www.youtube.com/watch?v={vid}")
        except Exception as ex:
            print(f"[dupes] couldn't open video {vid}: {ex}")
            continue
        m = re.search(r'"(?:channelId|externalChannelId|externalId)":"(UC[\w-]{22})"', html) or \
            re.search(r'youtube\.com/channel/(UC[\w-]{22})', html)
        if m:
            st["yt_channel_id"] = m.group(1)
            return m.group(1)
    return None


def channel_titles(cfg: dict, st: dict) -> list[tuple[str, str]] | None:
    """(video id, title) for the channel's latest ~15 uploads, newest first. None if it couldn't be checked."""
    cid = channel_id(cfg, st)
    if not cid:
        print("[dupes] couldn't work out the channel id; set youtube_channel_id in config.yaml")
        return None
    try:
        xml = _get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
        root = ET.fromstring(xml)
    except Exception as ex:
        print(f"[dupes] couldn't read the channel's upload feed: {ex}")
        return None
    ns = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
    out = []
    for e in root.findall("a:entry", ns):
        out.append(((e.findtext("yt:videoId", "", ns) or ""), e.findtext("a:title", "", ns) or ""))
    return out


def already_posted(meta: dict, cfg: dict, st: dict, queue_file: str | None = None) -> str | None:
    """Reason string if this video was already posted, else None."""
    title = meta.get("title", "")
    for p in st.get("posts", []):
        if not any(r.get("id") for r in p.get("results", [])):
            continue
        if queue_file and p.get("queue_file") == queue_file:
            return f"queue file {queue_file} was already posted at {p['time']}"
        if same(title, p.get("title", "")):
            return f"history already has '{p.get('title')}' (posted {p['time']})"
    if cfg.get("platforms", {}).get("youtube"):
        live = channel_titles(cfg, st)
        if live:
            print(f"[dupes] latest upload on the channel: {live[0][1]} ({live[0][0]})")
            for vid, t in live:
                if same(title, t):
                    return f"the channel already has '{t}' (youtube.com/shorts/{vid})"
    return None
