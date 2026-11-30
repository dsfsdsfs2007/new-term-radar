"""Free Google Trends when no paid Trends key is set.

Uses pytrends when that package is installed, and otherwise the unofficial
trends.google.com explore widget. Both are unofficial and can break or rate-limit.
A failure returns an empty series and a short reason; it does not raise.

The last two days of a daily series are not settled (they come back as 0 then 100
for unrelated terms). This module returns the raw series. Callers drop those days
with review.settled(), the same way the paid series is read.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone

PAUSE = 1.2
_CACHE: dict[tuple, tuple[list[tuple[date, list[int]]], str]] = {}
_BLOCKED = False


def clear() -> None:
    """Drop the in-process cache. Tests call this between cases."""
    global _BLOCKED
    _CACHE.clear()
    _BLOCKED = False


def _rate(exc: BaseException) -> bool:
    text = str(exc).lower()
    return "429" in text or "rate" in text or "too many" in text


def _stamp(day: date) -> str:
    return day.isoformat()


def parse_timeline(payload: dict) -> list[tuple[date, list[int]]]:
    """[(day, values per keyword)] from a widget multiline body or a pytrends-like dict."""
    default = payload.get("default", payload) if isinstance(payload, dict) else {}
    rows = default.get("timelineData") or default.get("timeline_data") or []
    out = []
    for point in rows:
        if not isinstance(point, dict):
            continue
        if point.get("hasData") == [False] or point.get("hasData") is False:
            continue
        try:
            when = int(point.get("time") or point.get("timestamp") or 0)
            day = datetime.fromtimestamp(when, timezone.utc).date() if when else date.fromisoformat(str(point["formattedTime"])[:10])
            values = [int(v or 0) for v in (point.get("value") or point.get("values") or [])]
        except (KeyError, TypeError, ValueError, OSError):
            continue
        if values:
            out.append((day, values))
    return out


def _pytrends(keywords: list[str], start: date, end: date) -> list[tuple[date, list[int]]]:
    from pytrends.request import TrendReq

    pt = TrendReq(hl="en-US", tz=0, timeout=(8, 25), retries=0)
    pt.build_payload(list(keywords), timeframe=f"{_stamp(start)} {_stamp(end)}")
    frame = pt.interest_over_time()
    if frame is None or getattr(frame, "empty", True):
        return []
    out = []
    for idx, row in frame.iterrows():
        day = idx.date() if hasattr(idx, "date") else date.fromisoformat(str(idx)[:10])
        values = []
        for word in keywords:
            try:
                values.append(int(row[word]))
            except (KeyError, TypeError, ValueError):
                values.append(0)
        out.append((day, values))
    return out


def _read(url: str) -> str:
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; new-term-radar; +https://github.com/zhuyansen/new-term-radar)",
        "Accept": "application/json,text/plain,*/*",
    })
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            raw = res.read(1_500_000).decode("utf-8", "replace")
            code = getattr(res, "status", 200)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise RuntimeError("429 rate limited") from None
        raise RuntimeError(f"HTTP {exc.code}") from None
    if code == 429:
        raise RuntimeError("429 rate limited")
    if raw.startswith(")]}'"):
        raw = raw.split("\n", 1)[-1]
    return raw


def _widget(keywords: list[str], start: date, end: date) -> list[tuple[date, list[int]]]:
    body = {
        "comparisonItem": [{"keyword": word, "geo": "", "time": f"{_stamp(start)} {_stamp(end)}"} for word in keywords],
        "category": 0,
        "property": "",
    }
    explore = "https://trends.google.com/trends/api/explore?" + urllib.parse.urlencode({
        "hl": "en-US", "tz": "0", "req": json.dumps(body, separators=(",", ":")),
    })
    widgets = json.loads(_read(explore)).get("widgets") or []
    widget = next((item for item in widgets if item.get("id") == "TIMESERIES"), None)
    if not widget:
        raise RuntimeError("no timeseries widget")
    query = urllib.parse.urlencode({
        "hl": "en-US", "tz": "0",
        "req": json.dumps(widget.get("request") or {}, separators=(",", ":")),
        "token": widget.get("token") or "",
    })
    payload = json.loads(_read("https://trends.google.com/trends/api/widgetdata/multiline?" + query))
    return parse_timeline(payload)


def interest(keywords: list[str], start: date, end: date) -> tuple[list[tuple[date, list[int]]], str]:
    """One series for `keywords` on a shared 0-100 scale. ("", reason) when it cannot be read."""
    global _BLOCKED
    key = (tuple(keywords), start, end)
    if key in _CACHE:
        return _CACHE[key]
    if _BLOCKED:
        return [], "rate limited"
    reason = ""
    rows: list[tuple[date, list[int]]] = []
    try:
        rows = _pytrends(keywords, start, end)
    except ImportError:
        pass
    except Exception as exc:  # noqa: BLE001 — pytrends fails in many incompatible ways
        if _rate(exc):
            _BLOCKED = True
            _CACHE[key] = ([], "rate limited")
            return _CACHE[key]
        reason = f"pytrends: {str(exc)[:80]}"
    if not rows:
        try:
            if PAUSE:
                time.sleep(PAUSE)
            rows = _widget(keywords, start, end)
            reason = ""
        except Exception as exc:  # noqa: BLE001
            if _rate(exc):
                _BLOCKED = True
                reason = "rate limited"
            else:
                extra = f"trends: {str(exc)[:80]}"
                reason = "; ".join(part for part in (reason, extra) if part)
    result = (rows, reason[:180])
    _CACHE[key] = result
    return result


def daily(keyword: str, start: date, end: date) -> tuple[list[tuple[date, int]], str]:
    """[(day, value)] for one keyword, or ([], reason)."""
    rows, err = interest([keyword], start, end)
    return [(day, values[0] if values else 0) for day, values in rows], err


def for_keywords(keywords: list[str], benchmark: str, today: date, days: int = 90) -> tuple[dict[str, dict], list[str]]:
    """{keyword: {"solo": [(day, value)], "pair": [(day, value, benchmark)]}} for the free table.

    Stops asking after a rate limit. The caller still drops the unsettled tail.
    """
    global _BLOCKED
    _BLOCKED = False
    start = today - timedelta(days=days)
    out: dict[str, dict] = {}
    errors: list[str] = []
    for word in keywords:
        if _BLOCKED:
            errors.append(f"{word}: rate limited")
            out[word] = {"solo": [], "pair": []}
            continue
        solo, err = daily(word, start, today)
        if err:
            errors.append(f"{word}: {err}")
        if _BLOCKED:
            out[word] = {"solo": solo, "pair": []}
            continue
        pair_rows, err2 = interest([word, benchmark], start, today)
        if err2:
            errors.append(f"{word} vs {benchmark}: {err2}")
        pair = [(day, values[0] if values else 0, values[1] if len(values) > 1 else 0) for day, values in pair_rows]
        out[word] = {"solo": solo, "pair": pair}
    return out, errors
