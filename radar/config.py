"""config.json: what to watch. Copy config.example.json and edit it.

Everything has a default except the X accounts and the sitemaps, which only you can
choose. Secrets are never read from this file; they come from the environment. With no
config.json at all, the radar runs on the example it ships with (EXAMPLE) and says so.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from . import i18n, terms

# The repository's config.example.json, copied into the package so an installed radar
# (uvx, pip) runs without a clone. A test keeps the two files identical.
EXAMPLE = Path(__file__).with_name("config.example.json")
DEFAULT = Path("config.json")

DEFAULTS = {
    "lang": "en",
    "x_accounts": {"labs": [], "bloggers": [], "consumer": []},
    # Empty: read state/x_posts.jsonl. RADAR_X_POSTS_FILE overrides this.
    "x_posts_file": "",
    "sitemaps": {},
    "topics": {},
    "known_terms": [],
    "stop_words": [],
    "judge": {"model": "gpt-4.1-mini", "min_score": 0.5},
    # Spellings of one thing ("hotel lobby ai", "#hotellobby") become one lead. llm_confirm asks the
    # model (RADAR_LLM_* or AIsa) before keeping a merge, and to attach an English search phrase.
    "entities": {"enabled": True, "llm_confirm": False},
    # Free funnel. Only terms at min_score, or with breadth_pass, are sent to the keyword table.
    # Intent outweighs velocity, and a GitHub-only lead cannot use a velocity of 1.
    # velocity_floor is the credit a consumer list gets on the day it appears.
    "early": {"enabled": True, "min_score": 0.6, "breadth_pass": 0.8, "push_score": 0.8,
              "push_families": ["short"], "per_day": 5, "llm_intent": True,
              "dev_families": ["github"],
              "velocity_cap": {"github": 0.45},
              "velocity_floor": {"short": 0.75, "search": 0.75, "reddit": 0.75,
                                "tiktok": 0.8, "civitai": 0.6, "bsky": 0.55, "wiki": 0.4},
              "weights": {"breadth": 0.25, "velocity": 0.15, "novelty": 0.15, "intent": 0.35, "name": 0.10}},
    # Demand × momentum × SERP room × monetization × lifespan. The rule decision stays on the row.
    "opportunity": {"enabled": True, "do_now": 0.35, "do_now_free": 0.18, "watch": 0.15, "momentum_now": 0.7,
                    "demand_anchor": 3000,
                    "lifespan": {"template": 0.6, "meme": 0.6, "product": 0.8, "project": 0.8, "generic": 1.0, "unknown": 0.8},
                    "momentum": {"rising": 1.0, "holding": 0.7, "fading": 0.2, "flat": 0.4, "unknown": 0.4},
                    "room": {"open": 1.0, "mixed": 0.6, "crowded": 0.2, "beatable": 1.0, "contested": 0.6, "platform-held": 0.2},
                    "stand_in": {"demand_rose": 0.85, "demand_flat": 0.45, "demand_unknown": 0.55, "room": 0.75,
                                 "money_consumer": 0.55, "money_dev": 0.25}},
    # Direct DataForSEO. Off until DATAFORSEO_LOGIN and DATAFORSEO_PASSWORD are both set.
    # trends=fallback asks Google Trends only after the free client failed for that term.
    "dataforseo": {"daily_budget_usd": 0.10, "location_code": 2840, "language_code": "en",
                   "cache_days": 7, "trends": "fallback"},
    "tiktok_creative": {"enabled": True, "region": "US", "period": 7, "limit": 20, "retries": 2, "pause": 0.4},
    "civitai_models": {"enabled": True, "limit": 15, "nsfw": False, "retries": 1, "pause": 0.3},
    "wikipedia": {"enabled": True, "lang": "en", "top": 50, "spike": 3.0, "min_views": 20000,
                  "new_limit": 30, "min_bytes": 1500, "min_edits": 2},
    "bluesky": {"enabled": True, "limit": 20, "pause": 0.3},
    "autocomplete": {"enabled": True, "cache_days": 7, "pause": 0.4, "per_day": 12, "boost": 1.08},
    "breakout": {"window_days": 14, "min_stars": 300, "velocity_min": 200, "delta_min": 400,
                 "min_age_days": 2},
    "new_sites": {"queries": {"ai": "%ai%"}, "weekday": 0, "window_days": 90, "min_etv": 1000, "min_keywords": 20,
                  "words": 10},
    "review": {"after_days": 14, "per_day": 5},
    "usecases": {"per_day": 5, "model": "claude-sonnet-4-6", "min_volume": 50, "trends_max": 10, "recheck_days": 3,
                 "location_code": 2840, "benchmark": "gpts", "min_daily": 300, "related": True, "related_geo": "US",
                 "country_trends": True, "country_min_volume": 1000, "country_max": 8,
                 "consumer_templates": False, "suggest": False},
    "competition": {"max_rows": 8, "weak_dr": 30, "location_code": 2840, "page_age": True},
    # for the keyword table's prioritize and watch rows (radar/wordage.py, markets.py, serpshape.py)
    "word_age": {"enabled": True, "time_range": "past_5_years", "new_days": 180},
    "markets": {"enabled": True, "codes": ["US", "DE", "FR", "JP"], "difficulty": True, "top_region": True, "locations": {}},
    "serp_shape": {"enabled": True, "location_code": 2840, "language_code": "en", "device": "desktop",
                   "platforms": ["github.com", "medium.com", "sites.google.com", "*.github.io", "reddit.com", "youtube.com", "wikipedia.org"]},
    # 0.7: your own rank and the twelve months (acted-on rows), the exact-match .com (prioritized rows),
    # and what AI answers recommend for ⑦'s asks (radar/yours.py, curve.py, dotcom.py, ai_answers.py)
    "yours": {"enabled": True, "domains": [], "days": 28},
    "year_curve": {"enabled": True},
    "dot_com": {"enabled": True, "max_rows": 8},
    "ai_answers": {"enabled": False, "engines": ["chatgpt"], "max_rows": 6, "prompt": "What is the best tool to {job}?",
                   "location_code": 2840, "language_code": "en"},
    "revenue": {"weekday": 0, "pages_growth": 3, "pages_new": 3, "min_revenue_usd": 500, "category": "", "max_leads": 10},
    "asks": {"extra_sources": ["x", "stackexchange", "freelancer"],
             "x_query": '("is there a tool" OR "is there an app" OR "any tool that" OR "looking for a tool" OR "wish there was an app")',
             "x_min_likes": 10, "stack_all": ["softwarerecs"], "max_age_days": 14, "stack_sites": ["stackoverflow", "superuser", "webapps"], "stack_titles": ["automate"],
             "freelancer_queries": ["automate", "automation", "scrape", "bulk", "data entry"],
             "weekday": 0, "time": "week", "min_score": 2, "model": "gpt-4.1-mini", "min_volume": 50, "max_leads": 12,
             "location_code": 2840, "patterns": [
                 '"is there an ai tool"', '"is there an ai that"', '"is there a tool that"', '"any ai tool for"',
                 '"looking for an ai tool"', '"i wish there was a tool"', '"is there a way to automatically"',
                 '"how do i automate"', '"tool that can automatically"', '"recommend an ai"', '"best ai tool for"',
                 '"ai tool that can"']},
    "pains": {"model": "gpt-4.1-mini", "extensions": 5, "review_pages": 2, "max_stars": 3, "reddit_time": "year", "videos": 3, "apps": 3,
              "reddit_queries": ["{k} alternative", "{k} frustrating", '"{k}" "doesn\'t work"', "{k} wish there was"]},
    "tutorials": {"max_leads": 3, "videos": 3, "model": "gpt-4.1-mini"},
    "sellers": {"weekday": 0, "platforms": ["stripe", "polar", "lemonsqueezy", "gumroad", "creem", "paddle", "dodo", "waffo"],
                "per_platform": 100,
                "max_leads": 12, "visits": True, "rank_max": 350, "max_visits": 300000, "pool": 60, "model": "gpt-4.1-mini"},
    "builders": {"weekday": 0, "platforms": ["lovable", "v0", "beehiiv"], "per_platform": 100, "rank_max": 350, "pool": 40,
                 "max_leads": 12},
    "feeds": {"enabled": ["producthunt", "hn", "openrouter", "appstore", "awesome", "taaft", "google_new", "trending", "rising",
                          "youtube", "trending_now", "reddit_hot", "crtsh"],   # civitai: anime checkpoints, mostly
              "weekly": ["google_new", "rising"], "weekday": 0, "max_per_feed": 10, "hn_points": 30,
              # strict: the TOOLISH list. loose: also trend/meme/viral. off: keep every trending phrase, including memes.
              "toolish": "strict",
              "youtube_queries": ["ai trend", "ai filter", "ai video effect", "capcut template"],
              "youtube_hours": 48,
              "reddit_subs": ["aivideo", "ChatGPT", "StableDiffusion", "singularity", "TikTokCringe"],
              "crtsh_patterns": ["ai-video", "ai-filter", "ai-effect"],
              "trending_geo": "US",
              "app_genres": [6007, 6008, 6027, 6002],      # Productivity, Photo & Video, Graphics & Design, Utilities
              "awesome": ["https://raw.githubusercontent.com/punkpeye/awesome-mcp-servers/main/README.md"],
              "google_new": ["figma.com/community/plugin", "theresanaiforthat.com/ai/", "chromewebstore.google.com/detail"],
              "trending": ["douyin", "tiktok", "tiktok_tags", "reddit"],
              "seeds": ["ai generator", "ai detector", "ai converter", "ai maker", "ai checker", "ai editor", "ai translator", "ai agent"]},
    "money": {"weekday": 0, "portfolio_sites": 12, "max_dr": 60, "max_sisters": 30,
              "ad_terms": ["ai ppt", "claude skills", "mcp server", "claude powerpoint"]},
    "sidelights": {"names": 5, "whois_names": 2, "whois_days": 30, "products": 8, "min_volume": 50, "location_code": 2840},
    "gsc": {},
}


def load(path: Path | None = None) -> dict:
    """`path`, or with None ./config.json, or the shipped example when there is none."""
    raw, base = _read(path)
    cfg = {}
    for k, default in DEFAULTS.items():
        v = raw.get(k, default)
        cfg[k] = {**default, **v} if isinstance(default, dict) and default and isinstance(v, dict) else v
    cfg["_dir"] = base
    i18n.set_lang(cfg["lang"])
    terms.add_stop(cfg["stop_words"])
    return cfg


def _read(path: Path | None) -> tuple[dict, Path]:
    """The raw settings and the directory files named in them are relative to. A path given
    must exist; only the default falls back to the example, with a note on stderr."""
    if path is None and not DEFAULT.exists():
        print(f"No config.json here: using the example list of X accounts and sitemaps that ships with "
              f"the radar. Write a config.json in {Path.cwd()} to use your own.", file=sys.stderr)
        return json.loads(EXAMPLE.read_text()), Path.cwd()
    path = path or DEFAULT
    if not path.exists():
        raise SystemExit(f"{path} not found: copy config.example.json to {path.name} and edit it")
    return json.loads(path.read_text()), path.resolve().parent


def known(cfg: dict, term: str) -> str:
    """The entry of known_terms that already covers this term, if any: what you have a
    page for, or never want reported."""
    for k in cfg["known_terms"]:
        k = k.lower()
        if k and (k in term or term in k):
            return k
    return ""
