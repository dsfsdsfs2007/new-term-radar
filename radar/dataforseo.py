"""Direct DataForSEO calls, with no Glasser or AIsa in the middle.

Off unless both DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD are set. Those values are
sent as HTTP Basic auth and never written into errors, the report, or the state file.

Only shortlisted rows are queried: opportunity tier ``do`` (the score cleared
``do_now`` or ``do_now_free``), ``do_now``, ``do_now_free``, or ``watch``. A skip,
and every term that never reached the opportunity table, stays off this client.

Search volume and keyword difficulty go out as one batch each. Google Trends is
used only when ``dataforseo.trends`` is ``fallback`` (the default) and the free
client already failed or was rate-limited for that term. Spend is the ``cost``
field of each response, kept per day in ``state/dataforseo.json``. A term's
numbers are reused for ``cache_days`` (7).
"""
from __future__ import annotations

import base64
import json
import os
import urllib.error
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from . import opportunity_score, review

BASE = "https://api.dataforseo.com"
VOLUME_PATH = "/v3/keywords_data/google_ads/search_volume/live"
KD_PATH = "/v3/dataforseo_labs/google/bulk_keyword_difficulty/live"
TRENDS_PATH = "/v3/keywords_data/google_trends/explore/live"
VOLUME_BATCH = 1000
KD_BATCH = 1000
TRENDS_BATCH = 5
STATE_NAME = "dataforseo.json"
_SHORT = {"do", "watch", "do_now", "do_now_free"}
_FAIL = ("rate", "429", "pytrends", "trends:")


class DataForSEOError(Exception):
    """A direct call failed. The message never includes the login or the password."""


def _public(text: str) -> str:
    """Drop the login and the password if a message ever contains them."""
    cleaned = text
    for name in ("DATAFORSEO_LOGIN", "DATAFORSEO_PASSWORD"):
        secret = os.environ.get(name) or ""
        if secret:
            cleaned = cleaned.replace(secret, "***")
    return cleaned


def credentials() -> tuple[str, str] | None:
    """(login, password) when both are set, else None. Does not log either value."""
    login = os.environ.get("DATAFORSEO_LOGIN") or ""
    password = os.environ.get("DATAFORSEO_PASSWORD") or ""
    if not login or not password:
        return None
    return login, password


def block(cfg: dict) -> dict:
    return cfg.get("dataforseo") or {}


def phrase_of(row: dict) -> str:
    return " ".join(str(row.get("phrase") or row.get("term") or "").split())


def shortlisted(rows: list[dict]) -> list[dict]:
    """Rows whose opportunity tier is do-now or watch. Skip stays out."""
    out = []
    for row in rows:
        tier = str((row.get("opportunity") or {}).get("tier") or "")
        if tier in _SHORT and phrase_of(row):
            out.append(row)
    return out


def usable(phrase: str) -> bool:
    """Google Ads rejects an empty keyword, more than 80 characters, or more than 10 words."""
    words = phrase.split()
    return 1 < len(phrase) <= 80 and 0 < len(words) <= 10


def _key(phrase: str, loc: int, lang: str) -> str:
    return f"{loc}|{lang}|{phrase.lower()}"


def _load(path: Path) -> dict:
    if not path.exists():
        return {"spend": {}, "terms": {}}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"spend": {}, "terms": {}}
    data.setdefault("spend", {})
    data.setdefault("terms", {})
    return data


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def _spent(book: dict, today: date) -> float:
    return float((book.get("spend") or {}).get(today.isoformat()) or 0)


def _add_spend(book: dict, today: date, cost: float) -> None:
    key = today.isoformat()
    book["spend"][key] = round(_spent(book, today) + float(cost), 6)


def _fresh(entry: dict | None, today: date, days: int) -> bool:
    if not entry:
        return False
    try:
        seen = date.fromisoformat(str(entry.get("at") or ""))
    except ValueError:
        return False
    return (today - seen).days < days


def response_cost(payload: dict) -> float:
    """The dollars DataForSEO billed, from the response ``cost`` field."""
    cost = payload.get("cost") if isinstance(payload, dict) else None
    if isinstance(cost, (int, float)):
        return float(cost)
    total = 0.0
    for task in (payload or {}).get("tasks") or []:
        if isinstance(task, dict) and isinstance(task.get("cost"), (int, float)):
            total += float(task["cost"])
    return total


def post(path: str, task: dict, timeout: int = 60) -> dict:
    """One live task. Raises DataForSEOError without the credentials in the text."""
    creds = credentials()
    if not creds:
        raise DataForSEOError("no dataforseo credentials")
    login, password = creds
    token = base64.b64encode(f"{login}:{password}".encode()).decode("ascii")
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps([task]).encode(),
        headers={"Authorization": "Basic " + token, "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            payload = json.loads(res.read().decode("utf-8", "replace"))
    except urllib.error.HTTPError as exc:
        raise DataForSEOError(f"HTTP {exc.code}") from None
    except urllib.error.URLError:
        raise DataForSEOError("network error") from None
    except (OSError, ValueError):
        raise DataForSEOError("unreadable response") from None
    code = payload.get("status_code") if isinstance(payload, dict) else None
    if code not in (None, 20000):
        raise DataForSEOError(f"status {code}")
    return payload


def _rows(payload: dict) -> list[dict]:
    found = []
    for task in payload.get("tasks") or []:
        if not isinstance(task, dict) or task.get("status_code") not in (None, 20000):
            continue
        for item in task.get("result") or []:
            if not isinstance(item, dict):
                continue
            if item.get("keyword"):
                found.append(item)
            for nested in item.get("items") or []:
                if isinstance(nested, dict) and (nested.get("keyword") or nested.get("type") == "google_trends_graph"):
                    found.append(nested)
    return found


def _volume_map(payload: dict) -> dict[str, dict]:
    out = {}
    for row in _rows(payload):
        word = str(row.get("keyword") or "").lower()
        if not word or "search_volume" not in row:
            continue
        months = sorted(
            (f"{m['year']}-{int(m['month']):02d}", int(m.get("search_volume") or 0))
            for m in row.get("monthly_searches") or []
            if isinstance(m, dict) and m.get("year") and m.get("month"))
        out[word] = {"volume": int(row.get("search_volume") or 0), "month": months[-1][0] if months else ""}
    return out


def _kd_map(payload: dict) -> dict[str, int]:
    out = {}
    for row in _rows(payload):
        word = str(row.get("keyword") or "").lower()
        if word and row.get("keyword_difficulty") is not None:
            out[word] = int(row["keyword_difficulty"])
    return out


def _graphs(payload: dict) -> list[tuple[list[str], list[tuple[date, list[int]]]]]:
    out = []
    for row in _rows(payload):
        if row.get("type") != "google_trends_graph":
            continue
        words = [str(w) for w in row.get("keywords") or []]
        points = []
        for point in row.get("data") or []:
            if not isinstance(point, dict) or point.get("missing_data"):
                continue
            try:
                day = date.fromisoformat(str(point.get("date_from"))[:10])
                values = [int(v or 0) for v in (point.get("values") or [])]
            except (TypeError, ValueError):
                continue
            points.append((day, values))
        if words and points:
            out.append((words, points))
    return out


def _failed(phrase: str, errors: str) -> bool:
    needle = phrase.lower()
    for part in (errors or "").split(";"):
        folded = part.strip().lower()
        if folded.startswith(needle) and any(mark in folded for mark in _FAIL):
            return True
    return False


def age_days(row: dict, today: date) -> int | None:
    """Days since the term was first seen, when the row carries a date. A name with no date is new."""
    for key in ("born", "first_seen"):
        raw = row.get(key)
        if isinstance(raw, str) and len(raw) >= 10:
            try:
                return (today - date.fromisoformat(raw[:10])).days
            except ValueError:
                continue
    if row.get("kind") == "name":
        return 0
    return None


def _apply_volume(row: dict, volume: int, month: str, today: date) -> None:
    row["dfs_volume"] = volume
    row["volume"] = volume
    if month:
        row["month"] = month
    young = age_days(row, today)
    row["dfs_young"] = volume <= 0 and (young is None or young < 30)
    if volume > 0:
        row["per_day"] = max(round(volume / 30), 1)
    elif not row["dfs_young"]:
        row["per_day"] = 0


def _remember(entry: dict, today: date, **fields) -> dict:
    kept = dict(entry or {})
    kept["at"] = today.isoformat()
    kept.update(fields)
    return kept


def enrich(rows: list[dict], cfg: dict, state: Path, today: date | None = None,
           trend_errors: str = "", trends_source: str = "") -> dict:
    """Fill shortlisted rows from DataForSEO. No credentials: an empty skip, rows unchanged."""
    if not credentials():
        return {"off": True}
    today = today or date.today()
    opts = block(cfg)
    budget = float(opts.get("daily_budget_usd", 0.10))
    loc = int(opts.get("location_code", 2840))
    lang = str(opts.get("language_code") or "en")
    days = int(opts.get("cache_days", 7))
    picks = [row for row in shortlisted(rows) if usable(phrase_of(row))]
    summary = {"off": False, "terms": len(picks), "cached": 0, "queried": 0, "spent_usd": 0.0,
               "spent_today": 0.0, "budget": budget, "stopped": False, "error": ""}
    path = state / STATE_NAME
    book = _load(path)
    book["spend"].setdefault(today.isoformat(), 0.0)
    if not picks:
        _save(path, book)
        summary["spent_today"] = _spent(book, today)
        return summary
    by_phrase: dict[str, dict] = {}
    for row in picks:
        by_phrase.setdefault(phrase_of(row).lower(), row)

    def entry_for(phrase: str) -> dict | None:
        entry = (book.get("terms") or {}).get(_key(phrase, loc, lang))
        return entry if _fresh(entry, today, days) else None

    need_volume = []
    for phrase, row in by_phrase.items():
        entry = entry_for(phrase)
        if entry and "volume" in entry:
            _apply_volume(row, int(entry.get("volume") or 0), str(entry.get("month") or ""), today)
            if entry.get("kd") is not None:
                row["kd"] = int(entry["kd"])
            summary["cached"] += 1
        else:
            need_volume.append(phrase)
    # A cached volume with no difficulty is still a difficulty lookup. A fresh term needs both.
    need_kd = [phrase for phrase, row in by_phrase.items()
               if row.get("kd") is None and (entry_for(phrase) or {}).get("kd") is None]

    def room() -> bool:
        if _spent(book, today) >= budget:
            summary["stopped"] = True
            return False
        return True

    def buy(endpoint: str, task: dict) -> dict | None:
        if not room():
            return None
        try:
            payload = post(endpoint, task)
        except DataForSEOError as exc:
            summary["error"] = _public(str(exc))
            summary["stopped"] = True
            return None
        cost = response_cost(payload)
        _add_spend(book, today, cost)
        summary["spent_usd"] = round(summary["spent_usd"] + cost, 6)
        if _spent(book, today) >= budget:
            summary["stopped"] = True
        return payload

    if need_volume and room():
        for chunk in _chunks(need_volume, VOLUME_BATCH):
            payload = buy(VOLUME_PATH, {"keywords": chunk, "location_code": loc, "language_code": lang})
            if not payload:
                break
            summary["queried"] += len(chunk)
            found = _volume_map(payload)
            for phrase in chunk:
                got = found.get(phrase, {"volume": 0, "month": ""})
                book["terms"][_key(phrase, loc, lang)] = _remember(
                    book["terms"].get(_key(phrase, loc, lang)), today, volume=got["volume"], month=got["month"])
                _apply_volume(by_phrase[phrase], got["volume"], got["month"], today)
            if summary["stopped"]:
                break

    if need_kd and room():
        for chunk in _chunks(need_kd, KD_BATCH):
            payload = buy(KD_PATH, {"keywords": chunk, "location_code": loc, "language_code": lang})
            if not payload:
                break
            summary["queried"] += len(chunk)
            found = _kd_map(payload)
            for phrase in chunk:
                if phrase not in found:
                    continue
                book["terms"][_key(phrase, loc, lang)] = _remember(
                    book["terms"].get(_key(phrase, loc, lang)), today, kd=found[phrase])
                by_phrase[phrase]["kd"] = found[phrase]
            if summary["stopped"]:
                break

    if str(opts.get("trends") or "fallback") == "fallback" and trends_source == "free":
        for phrase, row in by_phrase.items():
            entry = entry_for(phrase)
            cached = (entry or {}).get("series")
            if cached and _failed(phrase, trend_errors):
                _apply_series(row, [(date.fromisoformat(day), int(value)) for day, value in cached], today)
        pending = [phrase for phrase in by_phrase
                   if _failed(phrase, trend_errors)
                   and not (entry_for(phrase) or {}).get("series")]
        for chunk in _chunks(pending, TRENDS_BATCH):
            if not room():
                break
            payload = buy(TRENDS_PATH, {
                "keywords": chunk, "location_code": loc, "language_code": lang,
                "type": "web", "item_types": ["google_trends_graph"],
                "date_from": (today - timedelta(days=90)).isoformat(), "date_to": today.isoformat(),
            })
            if not payload:
                break
            for words, points in _graphs(payload):
                for index, word in enumerate(words):
                    series = [(day, values[index] if index < len(values) else 0) for day, values in points]
                    key = word.lower()
                    book["terms"][_key(key, loc, lang)] = _remember(
                        book["terms"].get(_key(key, loc, lang)), today,
                        series=[[day.isoformat(), value] for day, value in series])
                    row = by_phrase.get(key)
                    if row:
                        _apply_series(row, series, today)
            if summary["stopped"]:
                break

    _save(path, book)
    summary["spent_today"] = _spent(book, today)
    touched = [row for row in picks if row.get("dfs_volume") is not None or row.get("dfs_trends")]
    if touched:
        opportunity_score.apply(touched, cfg)
    return summary


def _chunks(items: list[str], size: int) -> list[list[str]]:
    return [items[i:i + size] for i in range(0, len(items), size)]


def _apply_series(row: dict, series: list[tuple[date, int]], today: date) -> None:
    points = review.settled(series, today)
    if not points:
        return
    from . import usecases  # local: usecases imports this module

    shaped = usecases.shape(points, today)
    if shaped.get("no_data"):
        return
    row.update(shaped)
    row["dfs_trends"] = True
    if (row.get("volume") or 0) > 0 and row.get("month"):
        own = usecases.own_per_day(points, int(row["volume"]), str(row["month"]), today)
        if own is not None:
            row["per_day"] = own
