"""Early score: a free funnel in front of paid lookups.

EarlyScore = 0.25·Breadth + 0.15·Velocity + 0.15·Novelty + 0.35·Intent + 0.10·NameScore

Breadth counts source families seen on the lead (short video, X, Reddit, GitHub,
charts, sitemap, new domain, search). Velocity is today's count against the previous
14 days. A GitHub-only lead is scaled by stars per day over the breakout bar, then
capped (velocity_cap, default 0.45) so a repo cannot clear min_score on velocity
alone. A short-video, trending or Reddit lead with little history takes a floor
(velocity_floor) because being on today's list is the speed. Novelty is 1 for a
term the database has not kept, and falls off over 60 days. Intent is a small model
when one is configured, otherwise a keyword heuristic, and it is the heaviest weight.
NameScore is the judge's score, or 0.5 when the judge did not run.

Only terms at or above min_score, or with breadth at or above breadth_pass, are
returned for the keyword table (the paid lookups, when a key exists). A term from
a push family at or above push_score is a strong signal for Telegram / Feishu.
"""
from __future__ import annotations

import json
import re
import statistics
from datetime import date, timedelta
from pathlib import Path

from . import snap

WEIGHTS = {"breadth": 0.25, "velocity": 0.15, "novelty": 0.15, "intent": 0.35, "name": 0.10}
BREADTH = {0: 0.0, 1: 0.2, 2: 0.5, 3: 0.8}
KIND_FAMILY = {
    "x": "x", "hf": "github", "breakout": "github", "sitemap": "sitemap", "newsite": "domain",
    "ask": "reddit", "seller": "charts", "builder": "charts", "revenue": "charts", "money": "charts",
    "usecase": "search", "cosearch": "search", "watch": "charts",
    "tiktok": "tiktok", "civitai": "civitai", "wiki": "wiki", "bsky": "bsky",
}
_CONSUMER = re.compile(r"video|filter|effect|template|trend|meme|capcut|shorts|滤镜|特效|模板|梗|视频", re.I)
_INTENT = (
    "Score from 0.0 to 1.0 how likely an ordinary person, seeing this name, would search for how to make it, "
    "where to do it, or a free version. A meme, filter, template or video effect scores high. A new 7B model "
    "or a library scores low. Answer JSON only: [{\"i\": 0, \"intent\": 0.8}, ...]"
)


def families_of(row: dict) -> list[str]:
    found: list[str] = []
    for name in row.get("families") or []:
        if name and name not in found:
            found.append(name)
    for kind in row.get("kinds") or []:
        family = KIND_FAMILY.get(kind)
        if family and family not in found:
            found.append(family)
    return found


def breadth_score(n: int) -> float:
    if n >= 4:
        return 1.0
    return BREADTH.get(n, 0.0)


def velocity_score(row: dict, history: list[int], cfg: dict) -> float:
    """Speed on this lead's own scale, then a per-family cap.

    Consumer lists (short video, trending, Reddit) with fewer than three history days
    take velocity_floor: showing up today is the speed. A lead that is only from a
    dev family (GitHub) is stars-per-day / the breakout bar, and then velocity_cap.
    """
    block = cfg.get("early") or {}
    families = families_of(row)
    dev = set(block.get("dev_families") or ["github"])
    caps = {k: float(v) for k, v in (block.get("velocity_cap") or {"github": 0.45}).items()}
    floors = {k: float(v) for k, v in (block.get("velocity_floor") or {
        "short": 0.75, "search": 0.75, "reddit": 0.75, "tiktok": 0.8, "civitai": 0.6, "bsky": 0.55, "wiki": 0.4,
    }).items()}
    only_dev = bool(families) and all(f in dev for f in families)
    today_count = max(1, len(row.get("examples") or []) or 1)
    if only_dev:
        stars = row.get("stars_per_day")
        if stars is None:
            raw = 1.0
        else:
            bar = float((cfg.get("breakout") or {}).get("velocity_min") or 200) or 200.0
            raw = max(0.0, min(float(stars) / bar, 1.0))
        cap = min((caps[f] for f in families if f in caps), default=min(caps.values(), default=0.45))
        return max(0.0, min(raw, cap))
    if len(history) < 3:
        base = 0.35 if today_count <= 1 else min(1.0, 0.35 + 0.15 * (today_count - 1))
        floor = max((floors[f] for f in families if f in floors), default=0.0)
        return max(base, floor)
    mean = statistics.mean(history)
    std = statistics.pstdev(history) or 1.0
    z = (today_count - mean) / std
    return max(0.0, min(z / 5.0, 1.0))


def novelty_score(first_seen: date | None, today: date) -> float:
    if first_seen is None:
        return 1.0
    age = (today - first_seen).days
    if age <= 1:
        return 1.0
    if age >= 60:
        return 0.15
    return round(1 - 0.85 * (age / 60), 3)


def intent_heuristic(row: dict) -> float:
    families = set(families_of(row))
    found = []
    if "short" in families or "consumer" in families:
        found.append(0.75)
    if "tiktok" in families:
        found.append(0.85)
    if "civitai" in families:
        found.append(0.65)
    if "wiki" in families or "bsky" in families:
        found.append(0.55)
    if found:
        return max(found)
    if _CONSUMER.search(str(row.get("term") or "")):
        return 0.7
    if "github" in families:
        return 0.35
    return 0.45


def suggestions(term: str) -> list[str]:
    """Three landing-page phrases for a strong signal. Not a keyword-table lookup."""
    return [f"{term} video", f"{term} template", f"how to make {term}"]


def _weights(cfg: dict) -> dict[str, float]:
    raw = (cfg.get("early") or {}).get("weights") or {}
    return {k: float(raw.get(k, v)) for k, v in WEIGHTS.items()}


def _history(state: Path) -> dict[str, dict[str, int]]:
    data = snap.load(state / "early_counts.json.gz") or {}
    return data if isinstance(data, dict) else {}


def _remember(state: Path, rows: list[dict], today: date) -> dict[str, dict[str, int]]:
    data = _history(state)
    day = today.isoformat()
    cutoff = (today - timedelta(days=30)).isoformat()
    for row in rows:
        term = row.get("term") or ""
        if not term:
            continue
        series = {k: int(v) for k, v in (data.get(term) or {}).items() if k >= cutoff and k != day}
        series[day] = max(1, len(row.get("examples") or []) or 1)
        data[term] = series
    snap.save(state / "early_counts.json.gz", data)
    return data


def _first_seen(conn, term: str) -> date | None:
    if conn is None:
        return None
    row = conn.execute("SELECT first_seen FROM leads WHERE term = ?", (term,)).fetchone()
    if not row:
        return None
    try:
        return date.fromisoformat(row[0])
    except ValueError:
        return None


def _intent_model(rows: list[dict], model: str) -> dict[int, float]:
    from . import aisa, backend

    if not rows or not backend.llm():
        return {}
    user = json.dumps([{"i": i, "term": r.get("term"), "examples": (r.get("examples") or [])[:2]}
                       for i, r in enumerate(rows[:25])], ensure_ascii=False)
    try:
        answer = backend.chat(model, _INTENT, user, max_tokens=500)
    except aisa.AisaError:
        return {}
    match = re.search(r"\[.*\]", answer or "", re.S)
    try:
        items = json.loads(match.group(0)) if match else []
    except ValueError:
        return {}
    out = {}
    for item in items if isinstance(items, list) else []:
        try:
            i, score = int(item["i"]), float(item["intent"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(rows) and 0.0 <= score <= 1.0:
            out[i] = score
    return out


def score_row(row: dict, cfg: dict, history: list[int], first: date | None, today: date, intent: float | None = None) -> dict:
    weights = _weights(cfg)
    families = families_of(row)
    breadth = breadth_score(len(families))
    velocity = velocity_score(row, history, cfg)
    novelty = novelty_score(first, today)
    intent_value = intent_heuristic(row) if intent is None else intent
    name = row.get("named")
    name_value = 0.5 if name is None else max(0.0, min(float(name), 1.0))
    total = (weights["breadth"] * breadth + weights["velocity"] * velocity + weights["novelty"] * novelty
             + weights["intent"] * intent_value + weights["name"] * name_value)
    return {"score": round(total, 3), "breadth": round(breadth, 3), "velocity": round(velocity, 3),
            "novelty": round(novelty, 3), "intent": round(intent_value, 3), "name": round(name_value, 3),
            "families": families}


def qualifies(row: dict, cfg: dict) -> bool:
    block = cfg.get("early") or {}
    early = row.get("early") or {}
    if not early:
        return False
    return early.get("score", 0) >= float(block.get("min_score", 0.6)) or early.get("breadth", 0) >= float(block.get("breadth_pass", 0.8))


def apply(cfg: dict, state: Path, rows: list[dict], conn, today: date | None = None) -> dict:
    """Sets row['early'] from free signals and remembers today's counts. Never raises into the report."""
    block = cfg.get("early") or {}
    if block.get("enabled", True) is False:
        return {"rows": [], "enabled": False}
    today = today or date.today()
    counts = _remember(state, rows, today)
    day = today.isoformat()
    intents = _intent_model(rows, (cfg.get("judge") or {}).get("model") or "") if block.get("llm_intent", True) else {}
    scored = []
    for i, row in enumerate(rows):
        series = [v for k, v in sorted((counts.get(row.get("term")) or {}).items()) if k < day]
        # A term recorded earlier today (this same run) is still new: novelty reads first_seen,
        # which is today, and that stays at 1.
        row["early"] = score_row(row, cfg, series, _first_seen(conn, row.get("term") or ""), today, intents.get(i))
        scored.append({"term": row.get("term"), "early": row["early"], "entity_type": row.get("entity_type") or ""})
    scored.sort(key=lambda r: -r["early"]["score"])
    return {"rows": scored, "enabled": True}


def select(names: list[str], rows: list[dict], cfg: dict) -> list[str]:
    """Names worth a keyword-table read, highest early score first, capped at early.per_day.

    A name that was not scored today (it came from an earlier sources run) is kept.
    """
    block = cfg.get("early") or {}
    if block.get("enabled", True) is False:
        return names
    by = {r.get("term"): r for r in rows}
    pool = list(dict.fromkeys(names))
    for row in rows:
        term = row.get("term")
        if term and term not in pool and not row.get("known") and qualifies(row, cfg):
            pool.append(term)
    qualified = [n for n in pool if n not in by or qualifies(by[n], cfg)]
    unscored = [n for n in names if n not in by and n not in qualified]
    qualified.sort(key=lambda n: -((by.get(n) or {}).get("early") or {}).get("score", 0))
    cap = int(block.get("per_day") or (cfg.get("usecases") or {}).get("per_day") or 5)
    return (qualified + unscored)[:cap]


def strong(rows: list[dict], cfg: dict) -> list[dict]:
    """Leads that should be pushed now: early score at the push line, from a push family."""
    block = cfg.get("early") or {}
    line = float(block.get("push_score", 0.8))
    wanted = set(block.get("push_families") or ["short"])
    out = []
    for row in rows:
        early = row.get("early") or {}
        families = set(early.get("families") or families_of(row))
        if early.get("score", 0) >= line and (not wanted or families & wanted):
            out.append({"term": row.get("term"), "score": early.get("score"), "families": sorted(families),
                        "suggestions": suggestions(str(row.get("term") or "")), "why": "early"})
    return out
