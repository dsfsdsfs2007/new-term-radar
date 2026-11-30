"""Opportunity = Demand × Momentum × Room × Money × Lifespan.

The keyword table keeps its rule decision (prioritize / watch / skip). This score adds
the tier from the design: do now, watch, skip. Thresholds live in config["opportunity"].

Paid inputs are used when a lookup actually ran. With no key, demand is a stand-in
from the free Trends shape (rising versus flat, not a search count), room and money
are stand-ins, and the do-now line drops to do_now_free. A curve that could not be
read stays on watch. A fading curve is skip.
"""
from __future__ import annotations

import math

_DEV = ("project",)


def _block(cfg: dict) -> dict:
    return cfg.get("opportunity") or {}


def _life(row: dict, cfg: dict) -> float:
    table = (_block(cfg).get("lifespan") or {})
    if row.get("kind") == "generic":
        return float(table.get("generic", 1.0))
    kind = row.get("entity_type") or ""
    if kind in table:
        return float(table[kind])
    families = set(row.get("families") or [])
    if "short" in families:
        return float(table.get("template", 0.6))
    if "github" in families or "breakout" in (row.get("kinds") or []):
        return float(table.get("project", 0.8))
    return float(table.get("unknown", 0.8))


def _kd_factor(row: dict) -> float | None:
    """A boost when Ads volume is real and keyword difficulty is low. A high score shrinks room."""
    kd = row.get("kd")
    if not isinstance(kd, (int, float)) or int(row.get("volume") or 0) <= 0:
        return None
    if kd <= 30:
        return 1.25
    if kd >= 70:
        return 0.7
    return None


def _demand(row: dict, cfg: dict) -> tuple[float, bool]:
    """(value, measured). A known per_day is measured. A missing volume is a stand-in.

    A DataForSEO zero on a term younger than 30 days is not evidence of no demand:
    new names often have no Ads history yet, so the stand-in stays.
    """
    block = _block(cfg)
    stand = block.get("stand_in") or {}
    anchor = float(block.get("demand_anchor") or 3000) or 3000.0
    per = row.get("per_day")
    if row.get("dfs_young") and not per:
        per = None
    if per is not None:
        per = int(per)
        if per <= 0:
            return 0.05, True
        return min(math.log10(per) / math.log10(anchor), 1.0), True
    if row.get("no_data"):
        return float(stand.get("demand_unknown", 0.55)), False
    if row.get("rose"):
        return float(stand.get("demand_rose", 0.85)), False
    return float(stand.get("demand_flat", 0.45)), False


def _momentum(row: dict, cfg: dict) -> float:
    table = (_block(cfg).get("momentum") or {})
    now = row.get("now") if not row.get("no_data") else None
    value = float(table.get(now or "unknown", table.get("unknown", 0.4)))
    ratio = row.get("momentum")
    if isinstance(ratio, (int, float)) and ratio > 2:
        value = min(value * 1.2, 1.0)
    return value


def _room(row: dict, cfg: dict) -> tuple[float, bool]:
    block = _block(cfg)
    stand = block.get("stand_in") or {}
    table = block.get("room") or {}
    comp = row.get("competition") or {}
    serp = row.get("serp") or {}
    label = comp.get("verdict") or serp.get("verdict")
    factor = _kd_factor(row)
    if not label or label not in table:
        base = float(stand.get("room", 0.75))
        if factor is None:
            return base, False
        return min(base * factor, 1.0), True
    value = float(table[label])
    kgr = comp.get("kgr")
    if isinstance(kgr, (int, float)):
        if kgr < 0.25:
            value *= 1.2
        elif kgr > 1:
            value *= 0.5
    features = [str(f) for f in (comp.get("features") or [])]
    if any(f == "ai_overview" or "ai_overview" in f for f in features):
        value *= 0.8
    if factor is not None:
        value *= factor
    return min(value, 1.0), True


def _money(row: dict, cfg: dict) -> tuple[float, bool]:
    """Base 0.2, plus ads, a tool already on page one, and AdSense advertisers. Cap 1.

    Without a page-one lookup the value is a stand-in: lower for a developer project.
    """
    stand = (_block(cfg).get("stand_in") or {})
    comp = row.get("competition") or {}
    if not comp.get("verdict"):
        dev = (row.get("entity_type") in _DEV) or ("github" in set(row.get("families") or []))
        key = "money_dev" if dev else "money_consumer"
        return float(stand.get(key, 0.55 if not dev else 0.25)), False
    value = 0.2
    if comp.get("ads"):
        value += 0.3
    if "tool" in (comp.get("kinds") or []):
        value += 0.3
    if comp.get("paid"):
        value += 0.2
    return min(value, 1.0), True


def _tier(score: float, momentum: float, row: dict, demand_known: bool, cfg: dict) -> str:
    block = _block(cfg)
    if row.get("no_data") or not row.get("now"):
        return "watch"
    if row.get("now") == "fading":
        return "skip"
    line = float(block.get("do_now", 0.35) if demand_known else block.get("do_now_free", 0.18))
    if score >= line and momentum >= float(block.get("momentum_now", 0.7)):
        return "do"
    # A low product with a measured demand is a skip. Without a search count, a low
    # stand-in is not evidence enough to drop a term that is still rising.
    if score < float(block.get("watch", 0.15)):
        return "skip" if demand_known else "watch"
    return "watch"


def score(row: dict, cfg: dict) -> dict:
    """One row's five factors, the product, and the tier. Does not change `decision`."""
    demand, demand_known = _demand(row, cfg)
    momentum = _momentum(row, cfg)
    room, room_known = _room(row, cfg)
    money, money_known = _money(row, cfg)
    life = _life(row, cfg)
    total = demand * momentum * room * money * life
    boost = 1.0
    if row.get("autocomplete"):
        boost = float((_block(cfg).get("autocomplete_boost")) or (cfg.get("autocomplete") or {}).get("boost") or 1.08)
        total *= boost
    return {
        "score": round(total, 3),
        "demand": round(demand, 3),
        "momentum": round(momentum, 3),
        "room": round(room, 3),
        "money": round(money, 3),
        "lifespan": round(life, 3),
        "known": {"demand": demand_known, "room": room_known, "money": money_known},
        "partial": not (demand_known and room_known and money_known),
        "tier": _tier(total, momentum, row, demand_known, cfg),
        "autocomplete": bool(row.get("autocomplete")),
    }


def apply(rows: list[dict], cfg: dict) -> None:
    """Sets row['opportunity'] when the block is enabled."""
    if (_block(cfg).get("enabled", True)) is False:
        return
    for row in rows:
        row["opportunity"] = score(row, cfg)
