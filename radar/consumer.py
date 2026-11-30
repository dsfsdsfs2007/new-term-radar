"""Free consumer signals. Each one is isolated: a failure raises, and the feed runner records it.

- YouTube Shorts: Data API v3 search (videoDuration=short, last 48 hours). Needs YOUTUBE_API_KEY,
  a free quota key. Without it the feed is skipped.
- Google Trending Now: the unofficial RSS, then the dailytrends endpoint. Either can break.
- Reddit hot posts: the public .json listing. No key. Reddit may answer 403.
- crt.sh: newly issued certificates whose names match configured fragments. Rate limits are strict.
"""
from __future__ import annotations

import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from . import UA
from .paid import Skip
from .terms import STOP, names

TIMEOUT = 15


def get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, application/atom+xml, application/xml, */*"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as res:
        return res.read(2_000_000)


def _titles(text: str) -> list[str]:
    """Name-like phrases in a title, longest first, at most three."""
    found = [n for n in names(text) if len(n) >= 3]
    return sorted(found, key=len, reverse=True)[:3]


def youtube(c: dict) -> list[dict]:
    key = os.environ.get("YOUTUBE_API_KEY", "").strip()
    if not key:
        raise Skip("no YOUTUBE_API_KEY")
    after = (datetime.now(timezone.utc) - timedelta(hours=int(c.get("youtube_hours") or 48))).strftime("%Y-%m-%dT%H:%M:%SZ")
    out = []
    seen = set()
    for query in c.get("youtube_queries") or ["ai trend", "ai filter", "ai video effect"]:
        url = "https://www.googleapis.com/youtube/v3/search?" + urllib.parse.urlencode({
            "part": "snippet", "type": "video", "videoDuration": "short", "order": "viewCount",
            "publishedAfter": after, "maxResults": 10, "q": query, "key": key,
        })
        payload = json.loads(get(url) or b"{}")
        if payload.get("error"):
            message = (payload["error"].get("message") if isinstance(payload.get("error"), dict) else "") or "youtube error"
            raise OSError(str(message)[:120])
        for item in payload.get("items") or []:
            video = (item.get("id") or {}).get("videoId") or ""
            title = ((item.get("snippet") or {}).get("title") or "").strip()
            if not video or video in seen:
                continue
            seen.add(video)
            label = _titles(title) or ([title[:80]] if 0 < len(title.split()) <= 6 else [])
            for name in label[:1]:
                out.append({"key": f"{video}:{name.lower()}", "name": name[:80], "url": f"https://www.youtube.com/shorts/{video}",
                            "about": title[:180], "where": query, "fresh": True, "family": "short"})
    return out


def _rss_titles(xml: str) -> list[str]:
    titles = re.findall(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", xml, re.S)
    # The first title is the feed's own name.
    return [" ".join(re.sub(r"<[^>]+>", " ", t).split()) for t in titles[1:] if t.strip()]


def trending_now(c: dict) -> list[dict]:
    geo = (c.get("trending_geo") or "US").upper()
    errors = []
    titles: list[str] = []
    try:
        titles = _rss_titles(get(f"https://trends.google.com/trending/rss?geo={geo}").decode("utf-8", "replace"))
    except (OSError, ValueError) as exc:
        errors.append(str(exc)[:80])
    if not titles:
        try:
            raw = get(f"https://trends.google.com/trends/api/dailytrends?hl=en-US&tz=0&geo={geo}&ns=15").decode("utf-8", "replace")
            if raw.startswith(")]}'"):
                raw = raw.split("\n", 1)[-1]
            days = ((json.loads(raw).get("default") or {}).get("trendingSearchesDays")) or []
            for day in days[:1]:
                for item in day.get("trendingSearches") or []:
                    title = ((item.get("title") or {}).get("query") or "").strip()
                    if title:
                        titles.append(title)
        except (OSError, ValueError, KeyError) as exc:
            errors.append(str(exc)[:80])
    if not titles and errors:
        raise OSError("; ".join(errors))
    return [{"key": f"{geo}:{title.lower()}", "name": title[:80], "url": "https://trends.google.com/trending?geo=" + geo,
             "about": "", "where": geo, "fresh": True, "family": "search"} for title in titles[:25]]


def reddit_hot(c: dict) -> list[dict]:
    subs = c.get("reddit_subs") or ["aivideo", "ChatGPT", "StableDiffusion", "singularity"]
    out, errors = [], []
    for sub in subs:
        url = f"https://www.reddit.com/r/{sub}/hot.json?limit=25&raw_json=1"
        try:
            payload = json.loads(get(url) or b"{}")
        except (OSError, ValueError) as exc:
            errors.append(f"{sub}: {str(exc)[:60]}")
            continue
        posts = ((payload.get("data") or {}).get("children")) or []
        for post in posts:
            data = post.get("data") or {}
            if data.get("stickied") or data.get("over_18"):
                continue
            title = " ".join(str(data.get("title") or "").split())
            link = "https://www.reddit.com" + str(data.get("permalink") or "")
            for name in _titles(title):
                out.append({"key": f"{data.get('id')}:{name}", "name": name[:80], "url": link, "about": title[:180],
                            "where": "r/" + sub, "fresh": True, "family": "reddit", "score": int(data.get("score") or 0)})
    if not out and errors:
        raise OSError("; ".join(errors)[:160])
    return out


def _domain_term(name: str) -> str:
    host = name.lower().lstrip("*.").split("/")[0]
    if host.startswith("www."):
        host = host[4:]
    label = host.split(".")[0]
    words = [w for w in re.split(r"[-_]+", label) if w and w not in STOP and not w.isdigit() and len(w) >= 4]
    return " ".join(words)[:80]


def crtsh(c: dict, today: datetime | None = None) -> list[dict]:
    """Certificate names issued in the last 7 days that match a configured fragment."""
    today = today or datetime.now(timezone.utc)
    since = (today - timedelta(days=7)).date().isoformat()
    out, errors, seen = [], [], set()
    for pattern in c.get("crtsh_patterns") or ["ai-video", "ai-filter"]:
        query = pattern if "%" in pattern else f"%{pattern}%"
        url = "https://crt.sh/?" + urllib.parse.urlencode({"q": query, "output": "json", "exclude": "expired"})
        try:
            rows = json.loads(get(url) or b"[]")
        except (OSError, ValueError) as exc:
            errors.append(f"{pattern}: {str(exc)[:60]}")
            continue
        if not isinstance(rows, list):
            errors.append(f"{pattern}: not a list")
            continue
        for row in rows[:400]:
            if str(row.get("not_before") or "")[:10] < since:
                continue
            common = str(row.get("common_name") or "")
            term = _domain_term(common)
            if not term or term in seen:
                continue
            seen.add(term)
            out.append({"key": common.lower(), "name": term, "url": "https://" + common.lower().lstrip("*."),
                        "about": common[:120], "where": "crt.sh", "fresh": True, "family": "domain"})
            if len(out) >= 30:
                return out
    if not out and errors:
        raise OSError("; ".join(errors)[:160])
    return out
