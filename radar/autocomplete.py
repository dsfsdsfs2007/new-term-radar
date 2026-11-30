"""Google's free autocomplete, as enrichment for names that already passed the early score.

Not a discovery source. Each shortlisted name is queried as itself and with a few
modifiers. Results are cached for a week. A phrase Google offers back exactly is a
small lift on the opportunity score.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from datetime import date, timedelta
from pathlib import Path

from . import UA

MODIFIERS = ("{term}", "{term} ai", "{term} app", "how to {term}", "{term} free")
STATE_NAME = "autocomplete.json"


def fetch(url: str, timeout: int = 12) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json, text/plain, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as res:
        return res.read(200_000).decode("utf-8", "replace")


def suggestions_for(query: str) -> list[str]:
    """The firefox suggest endpoint: [query, [suggestions]]. Empty when the body is not that."""
    url = "https://suggestqueries.google.com/complete/search?" + urllib.parse.urlencode({"client": "firefox", "q": query})
    data = json.loads(fetch(url))
    rows = data[1] if isinstance(data, list) and len(data) > 1 else []
    out = []
    for item in rows:
        if isinstance(item, str):
            text = " ".join(item.split())
            if text:
                out.append(text)
    return out[:8]


def _load(path: Path) -> dict:
    if not path.exists():
        return {"queries": {}}
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {"queries": {}}
    data.setdefault("queries", {})
    return data


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def _fresh(entry: dict | None, today: date, days: int) -> bool:
    if not entry:
        return False
    try:
        seen = date.fromisoformat(str(entry.get("at") or ""))
    except ValueError:
        return False
    return (today - seen).days < days


def _hit(term: str, by_query: dict[str, list[str]]) -> bool:
    """True when Google offers the term, or one of the modifier phrases, as a whole suggestion."""
    exact = {term.lower()}
    exact.update(query.lower() for query in by_query)
    for suggestions in by_query.values():
        for suggestion in suggestions:
            if suggestion.lower() in exact:
                return True
    return False


def enrich(names: list[str], block: dict, state: Path, today: date | None = None) -> dict:
    """Suggestions for the shortlisted names. One name failing does not stop the next."""
    today = today or date.today()
    if block.get("enabled", True) is False:
        return {"off": True}
    pause = float(block.get("pause") if block.get("pause") is not None else 0.4)
    days = int(block.get("cache_days") or 7)
    cap = int(block.get("per_day") or 12)
    path = state / STATE_NAME
    book = _load(path)
    terms: dict[str, dict] = {}
    errors = []
    cached = 0
    queried = 0
    for name in list(dict.fromkeys(n for n in names if n))[:cap]:
        by_query: dict[str, list[str]] = {}
        failed = False
        for pattern in MODIFIERS:
            query = " ".join(pattern.format(term=name).split())
            key = query.lower()
            entry = book["queries"].get(key)
            if _fresh(entry, today, days):
                by_query[query] = list(entry.get("suggestions") or [])
                cached += 1
                continue
            if queried and pause:
                time.sleep(pause)
            try:
                got = suggestions_for(query)
            except Exception as exc:  # noqa: BLE001 — HTTPException included
                errors.append(f"{name}: {type(exc).__name__}: {exc}"[:160])
                failed = True
                break
            queried += 1
            book["queries"][key] = {"at": today.isoformat(), "suggestions": got}
            by_query[query] = got
        if not by_query:
            continue
        seen = []
        for suggestions in by_query.values():
            for suggestion in suggestions:
                if suggestion.lower() not in {s.lower() for s in seen}:
                    seen.append(suggestion)
        terms[name] = {"suggestions": seen[:8], "hit": _hit(name, by_query), "partial": failed}
    _save(path, book)
    return {"off": False, "terms": terms, "errors": errors[:8], "cached": cached, "queried": queried}


def attach(rows: list[dict], cfg: dict, state: Path, today: date, names: list[str]) -> dict:
    """Sets suggestions and autocomplete on the shortlisted name rows. Disabled stays silent."""
    block = cfg.get("autocomplete") or {}
    if block.get("enabled", True) is False:
        return {"off": True}
    found = enrich(names, block, state, today)
    by = {name.lower(): item for name, item in (found.get("terms") or {}).items()}
    for row in rows:
        if row.get("kind") != "name":
            continue
        item = by.get(str(row.get("phrase") or "").lower())
        if not item:
            continue
        row["suggestions"] = item["suggestions"][:5]
        if item.get("hit"):
            row["autocomplete"] = True
    return found
