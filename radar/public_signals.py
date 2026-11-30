"""Free public signals. No key. Each source is isolated, including HTTPException.

The first run only writes a snapshot. Later runs report names that were not in it.
TikTok Creative Center is unofficial and often blocked; a failure is a log line.
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from . import UA, snap

BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36")
_GENERIC_MODEL = {
    "model", "lora", "locon", "checkpoint", "ckpt", "untitled", "test", "style", "portrait",
    "realistic", "detail", "embedding", "textual inversion", "new", "asdf", "sample",
}
_PERENNIAL = {
    "main_page", "special:search", "wikipedia", "undefined", "404.php", "wiki",
    "united_states", "youtube", "google", "facebook", "amazon", "covid-19", "world_war_ii",
}
_DATEISH = re.compile(
    r"^(january|february|march|april|may|june|july|august|september|october|november|december)_\d|"
    r"^(deaths_in|list_of|portal:|wikipedia:|file:|category:|draft:|template:)",
    re.I,
)


def fetch(url: str, headers: dict | None = None, retries: int = 2, pause: float = 0.4, timeout: int = 20) -> str:
    """GET text. Retries, then raises the last error. The caller decides what a block means."""
    last: BaseException | None = None
    hdrs = {"User-Agent": UA, "Accept": "application/json, text/plain, */*"}
    if headers:
        hdrs.update(headers)
    for attempt in range(max(retries, 0) + 1):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=timeout) as res:
                return res.read(2_000_000).decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001 — HTTPException, timeouts, blocks
            last = exc
            if attempt < retries and pause:
                time.sleep(pause * (attempt + 1))
    assert last is not None
    raise last


def _diff(state: Path, filename: str, keys: list[str], today: date, keep_days: int = 90) -> tuple[bool, list[str]]:
    """(first_run, keys not in the previous snapshot). The first run reports nothing."""
    path = state / filename
    existed = path.exists()
    seen = snap.load(path) or {}
    if not isinstance(seen, dict):
        seen = {}
    first = not existed
    fresh = [key for key in keys if str(key) not in seen]
    day = today.isoformat()
    for key in keys:
        seen[str(key)] = day
    cutoff = (today - timedelta(days=keep_days)).isoformat()
    snap.save(path, {k: v for k, v in seen.items() if isinstance(v, str) and v >= cutoff})
    return first, [] if first else fresh


def _term(name: str, family: str, note: str, example: str) -> dict:
    term = " ".join(name.lower().split())
    return {"term": term[:80], "recent": 1, "variants": [term[:80]], "family": family,
            "examples": [example[:180]], "note": note}


def _json(text: str) -> dict:
    data = json.loads(text)
    return data if isinstance(data, dict) else {}


def _tiktok_rows(payload: dict, kind: str) -> list[tuple[str, str]]:
    data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
    rows = data.get("list") or data.get("sound_list") or payload.get("list") or []
    out = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        if kind == "tag":
            name = row.get("hashtag_name") or row.get("challenge_name") or row.get("name") or ""
            key = row.get("hashtag_id") or row.get("challenge_id") or name
        else:
            name = row.get("title") or row.get("song_title") or row.get("music_title") or row.get("sound_title") or ""
            key = row.get("song_id") or row.get("clip_id") or row.get("music_id") or name
        name = " ".join(str(name).replace("#", " ").split())
        if not name or name.lower() in {"original sound", "unknown", "original"}:
            continue
        out.append((f"{kind}:{key}", name))
    return out


def tiktok(block: dict, state: Path, today: date) -> dict:
    """Trending hashtags and songs. Either list can fail without dropping the other."""
    region = str(block.get("region") or "US").upper()
    period = int(block.get("period") or 7)
    limit = int(block.get("limit") or 20)
    retries = int(block.get("retries") if block.get("retries") is not None else 2)
    headers = {
        "User-Agent": BROWSER,
        "Referer": "https://ads.tiktok.com/business/creativecenter/inspiration/popular/hashtag/pc/en",
        "Accept-Language": "en-US,en;q=0.9",
    }
    queries = {
        "tag": "https://ads.tiktok.com/creative_radar_api/v1/popular_trend/hashtag/list?" + urllib.parse.urlencode(
            {"page": 1, "limit": limit, "period": period, "country_code": region, "sort_by": "popular"}),
        "song": "https://ads.tiktok.com/creative_radar_api/v1/popular_trend/sound/rank_list?" + urllib.parse.urlencode(
            {"page": 1, "limit": limit, "period": period, "country_code": region, "rank_type": "popular"}),
    }
    found: list[tuple[str, str, str]] = []
    errors = []
    for kind, url in queries.items():
        try:
            text = fetch(url, headers, retries=retries, pause=float(block.get("pause") or 0.4))
            payload = _json(text)
            if str(payload.get("code") or "0") not in {"0", "None"} and not (
                    isinstance(payload.get("data"), dict) and (payload["data"].get("list") or payload["data"].get("sound_list"))):
                raise RuntimeError(str(payload.get("msg") or payload.get("code") or "blocked"))
            rows = _tiktok_rows(payload, kind)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{kind}: {type(exc).__name__}: {exc}"[:160])
            continue
        found += [(key, name, kind) for key, name in rows]
    if not found and errors:
        return {"terms": [], "errors": errors, "read": 0, "region": region}
    first, fresh = _diff(state, "signal_tiktok.json.gz", [key for key, _, _ in found], today)
    wanted = set(fresh)
    terms = [_term(name, "tiktok", f"TikTok {kind} ({region})", f"TikTok {kind}: {name}")
             for key, name, kind in found if key in wanted]
    return {"terms": terms, "errors": errors, "read": len(found), "first_run": first, "region": region, "new": len(terms)}


def _keep_model(name: str) -> bool:
    folded = " ".join(name.lower().split())
    if not folded or len(folded) < 3 or len(folded) > 60:
        return False
    if folded in _GENERIC_MODEL or folded.rstrip("s") in _GENERIC_MODEL:
        return False
    if re.fullmatch(r"[\d\W_]+", folded):
        return False
    return True


def _civitai_rows(payload: dict) -> list[tuple[str, str, str]]:
    out = []
    for item in payload.get("items") or []:
        if not isinstance(item, dict) or item.get("nsfw") is True:
            continue
        name = " ".join(str(item.get("name") or "").split())
        if not _keep_model(name):
            continue
        out.append((str(item.get("id") or name), name, str(item.get("type") or "model")))
    return out


def civitai(block: dict, state: Path, today: date) -> dict:
    limit = int(block.get("limit") or 15)
    nsfw = "true" if block.get("nsfw") else "false"
    lists = [
        ("newest", {"limit": limit, "nsfw": nsfw, "sort": "Newest", "types": "LORA"}),
        ("newest", {"limit": limit, "nsfw": nsfw, "sort": "Newest", "types": "Checkpoint"}),
        ("downloaded", {"limit": limit, "nsfw": nsfw, "sort": "Most Downloaded", "period": "Day", "types": "LORA"}),
        ("downloaded", {"limit": limit, "nsfw": nsfw, "sort": "Most Downloaded", "period": "Week", "types": "Checkpoint"}),
    ]
    found: list[tuple[str, str, str]] = []
    errors = []
    seen = set()
    for label, query in lists:
        url = "https://civitai.com/api/v1/models?" + urllib.parse.urlencode(query)
        try:
            rows = _civitai_rows(_json(fetch(url, retries=int(block.get("retries") or 1), pause=float(block.get("pause") or 0.3))))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{label}: {type(exc).__name__}: {exc}"[:160])
            continue
        for key, name, kind in rows:
            if key in seen:
                continue
            seen.add(key)
            found.append((key, name, kind))
    if not found and errors:
        return {"terms": [], "errors": errors, "read": 0}
    first, fresh = _diff(state, "signal_civitai.json.gz", [key for key, _, _ in found], today)
    wanted = set(fresh)
    terms = [_term(name, "civitai", f"Civitai {kind}", f"Civitai {kind}: {name}")
             for key, name, kind in found if key in wanted]
    return {"terms": terms, "errors": errors, "read": len(found), "first_run": first, "new": len(terms)}


def perennial(title: str) -> bool:
    folded = title.replace(" ", "_").strip("_")
    key = folded.lower()
    if not key or key in _PERENNIAL or ":" in folded:
        return True
    return bool(_DATEISH.search(folded))


def _pageviews(lang: str, day: date) -> dict[str, int]:
    url = (f"https://wikimedia.org/api/rest_v1/metrics/pageviews/top/{lang}.wikipedia/all-access/"
           f"{day.year}/{day.month:02d}/{day.day:02d}")
    payload = _json(fetch(url, retries=1, pause=0.2))
    articles = ((payload.get("items") or [{}])[0] or {}).get("articles") or []
    out = {}
    for row in articles:
        if not isinstance(row, dict):
            continue
        title = str(row.get("article") or "").replace("_", " ")
        if not title or perennial(title):
            continue
        try:
            out[title] = int(row.get("views") or 0)
        except (TypeError, ValueError):
            continue
    return out


def _wiki_views(block: dict, state: Path, today: date) -> tuple[list[dict], bool, list[str]]:
    lang = str(block.get("lang") or "en")
    spike = float(block.get("spike") or 3)
    minimum = int(block.get("min_views") or 20000)
    limit = int(block.get("top") or 20)
    views: dict[str, int] = {}
    errors = []
    for ago in (1, 2):
        try:
            views = _pageviews(lang, today - timedelta(days=ago))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"views: {type(exc).__name__}: {exc}"[:160])
            views = {}
            continue
        if views:
            break
    views = dict(list(views.items())[:limit])
    path = state / "signal_wiki_views.json.gz"
    prev = snap.load(path) or {}
    if not isinstance(prev, dict):
        prev = {}
    if not views:
        return [], not prev, errors
    if not prev:
        snap.save(path, {"day": today.isoformat(), "views": views})
        return [], True, errors
    old = prev.get("views") or {}
    snap.save(path, {"day": today.isoformat(), "views": views})
    risers = []
    for title, count in views.items():
        before = old.get(title)
        if before is None:
            risen = count >= minimum
        else:
            risen = count >= minimum and count >= spike * max(int(before), 1)
        if risen:
            risers.append((count, title))
    risers.sort(reverse=True)
    terms = [_term(title, "wiki", "Wikipedia pageviews", f"Wikipedia views: {title} ({count})")
             for count, title in risers[:limit]]
    return terms, False, errors


def _mediawiki_error(payload: dict) -> str:
    """MediaWiki puts a fatal error in the body (`invalidparammix` included) and still answers."""
    err = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(err, dict):
        return ""
    code = str(err.get("code") or "").strip()
    info = " ".join(str(err.get("info") or "").split())
    if not code and not info:
        return ""
    return f"{code}: {info}".strip(": ")[:160]


def _failure(exc: BaseException) -> str:
    """Exception text, plus the API code when the body is a MediaWiki error."""
    body = ""
    read = getattr(exc, "read", None)
    if callable(read):
        try:
            raw = read(2000)
            body = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else str(raw)
        except Exception:  # noqa: BLE001
            body = ""
    if body:
        try:
            detail = _mediawiki_error(json.loads(body))
        except ValueError:
            detail = ""
        if detail:
            return f"{type(exc).__name__}: {detail}"[:160]
    return f"{type(exc).__name__}: {exc}"[:160]


def _new_articles(block: dict, state: Path, today: date) -> tuple[list[dict], bool, list[str]]:
    lang = str(block.get("lang") or "en")
    limit = int(block.get("new_limit") or 30)
    min_bytes = int(block.get("min_bytes") or 1500)
    min_edits = int(block.get("min_edits") or 2)
    pause = float(block.get("pause") if block.get("pause") is not None else 0.2)
    url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
        "action": "query", "list": "recentchanges", "rctype": "new", "rcnamespace": 0,
        "rcshow": "!redirect", "rclimit": limit, "rcprop": "title|ids|timestamp|sizes", "format": "json",
    })
    try:
        payload = _json(fetch(url, retries=1, pause=0))
    except Exception as exc:  # noqa: BLE001
        return [], False, [f"new: {_failure(exc)}"]
    api_err = _mediawiki_error(payload)
    if api_err:
        return [], False, [f"new: {api_err}"]
    changes = (payload.get("query") or {}).get("recentchanges") or []
    sized = []
    for row in changes:
        if not isinstance(row, dict):
            continue
        title = " ".join(str(row.get("title") or "").split())
        if not title or perennial(title):
            continue
        if int(row.get("newlen") or 0) < min_bytes:
            continue
        sized.append(title)
    counts, count_errors = _edit_counts(lang, sized, min_edits, pause) if sized else ({}, [])
    errors = [f"new: {err}" for err in count_errors]
    # A failed edit lookup is not "zero edits". An empty snapshot here would hide the
    # titles and make the next successful run look like the baseline.
    if count_errors and not counts:
        return [], False, errors
    kept = [title for title in sized if counts.get(title, 0) >= min_edits]
    if not kept and errors:
        return [], False, errors
    first, fresh = _diff(state, "signal_wiki_new.json.gz", kept, today)
    if first:
        return [], True, errors
    terms = [_term(title, "wiki", "Wikipedia new article", f"Wikipedia new: {title}") for title in fresh]
    return terms, False, errors


def _edit_counts(lang: str, titles: list[str], min_edits: int, pause: float) -> tuple[dict[str, int], list[str]]:
    """Revision counts, one title per request.

    `rvlimit` above 1 together with several titles is `invalidparammix`. A missing
    page is a real zero. An API error is returned and that title is left uncounted.
    """
    out: dict[str, int] = {}
    errors: list[str] = []
    rvlimit = min(max(int(min_edits), 1), 5)
    for index, title in enumerate(titles):
        if index and pause:
            time.sleep(pause)
        url = f"https://{lang}.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "query", "prop": "revisions", "rvlimit": rvlimit, "rvprop": "ids",
            "titles": title, "format": "json",
        })
        try:
            payload = _json(fetch(url, retries=1, pause=0))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{title}: {_failure(exc)}")
            continue
        api_err = _mediawiki_error(payload)
        if api_err:
            errors.append(f"{title}: {api_err}")
            continue
        pages = (payload.get("query") or {}).get("pages") or {}
        found: int | None = None
        for page in pages.values() if isinstance(pages, dict) else []:
            if not isinstance(page, dict):
                continue
            if page.get("missing") is not None or page.get("invalid") is not None:
                found = 0
                continue
            found = len(page.get("revisions") or [])
            name = " ".join(str(page.get("title") or "").split())
            if name:
                out[name] = found
        if found is None:
            errors.append(f"{title}: no pages")
            continue
        out[title] = found
    return out, errors


def wikipedia(block: dict, state: Path, today: date) -> dict:
    views, views_first, view_errors = _wiki_views(block, state, today)
    new, new_first, new_errors = _new_articles(block, state, today)
    first = views_first or new_first
    return {"terms": views + new, "errors": view_errors + new_errors, "read": len(views) + len(new),
            "first_run": first and not (views or new), "new": len(views) + len(new)}


def _bsky_names(payload: dict) -> list[tuple[str, str]]:
    rows = payload.get("topics") or payload.get("trends") or payload.get("subjects") or []
    out = []
    for row in rows if isinstance(rows, list) else []:
        if isinstance(row, str):
            name = row
        elif isinstance(row, dict):
            name = row.get("displayName") or row.get("name") or ""
            topic = " ".join(str(row.get("topic") or "").split())
            if not name and topic and not re.fullmatch(r"[0-9a-f]{8,}", topic):
                name = topic
        else:
            continue
        name = " ".join(str(name).replace("#", " ").split())
        if len(name) < 2 or len(name) > 60:
            continue
        out.append((name.lower(), name))
    return out


def bluesky(block: dict, state: Path, today: date) -> dict:
    limit = int(block.get("limit") or 20)
    urls = [
        "https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrendingTopics",
        "https://public.api.bsky.app/xrpc/app.bsky.unspecced.getTrends",
    ]
    errors = []
    found: list[tuple[str, str]] = []
    for url in urls:
        try:
            found = _bsky_names(_json(fetch(url, retries=1, pause=float(block.get("pause") or 0.3))))
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{type(exc).__name__}: {exc}"[:160])
            found = []
        if found:
            errors = []
            break
    found = found[:limit]
    if not found:
        return {"terms": [], "errors": errors or ["empty"], "read": 0}
    first, fresh = _diff(state, "signal_bsky.json.gz", [key for key, _ in found], today)
    wanted = set(fresh)
    terms = [_term(name, "bsky", "Bluesky trending", f"Bluesky: {name}") for key, name in found if key in wanted]
    return {"terms": terms, "errors": errors, "read": len(found), "first_run": first, "new": len(terms)}


_SPECS = (
    ("tiktok", "tiktok_creative", tiktok),
    ("civitai", "civitai_models", civitai),
    ("wiki", "wikipedia", wikipedia),
    ("bsky", "bluesky", bluesky),
)


def collect(cfg: dict, state: Path, today: date | None = None, skip: set | None = None) -> dict[str, dict]:
    """One block per source. A raised error, including HTTPException, stays inside that block."""
    today = today or date.today()
    skip = skip or set()
    out = {}
    for key, cfg_key, fn in _SPECS:
        block = cfg.get(cfg_key) or {}
        if key in skip or block.get("enabled", True) is False:
            out[key] = {"skipped": True, "terms": []}
            continue
        try:
            out[key] = fn(block, state, today)
        except Exception as exc:  # noqa: BLE001
            out[key] = {"terms": [], "errors": [f"{type(exc).__name__}: {exc}"[:160]], "read": 0}
    return out
