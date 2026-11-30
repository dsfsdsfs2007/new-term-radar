"""Direct DataForSEO: credentials, the shortlist, the budget, and the 7-day cache."""
import json
import urllib.error
from datetime import date, timedelta

from radar import dataforseo, i18n, opportunity_score, report


TODAY = date(2026, 11, 30)


def _row(phrase, tier, **more):
    base = {"phrase": phrase, "term": phrase, "kind": "name", "decision": "watch",
            "opportunity": {"tier": tier, "score": 0.4}, "now": "rising", "rose": True}
    base.update(more)
    return base


def _cfg(**over):
    block = {"daily_budget_usd": 0.10, "location_code": 2840, "language_code": "en",
             "cache_days": 7, "trends": "fallback"}
    block.update(over)
    return {"dataforseo": block, "opportunity": {}}


def _login(monkeypatch, password="s3cret"):
    monkeypatch.setenv("DATAFORSEO_LOGIN", "user")
    monkeypatch.setenv("DATAFORSEO_PASSWORD", password)


def _volume(phrase, volume=2400):
    return {"cost": 0.09, "status_code": 20000, "tasks": [{"status_code": 20000, "cost": 0.09, "result": [{
        "keyword": phrase, "search_volume": volume,
        "monthly_searches": [{"year": 2026, "month": 10, "search_volume": volume}],
    }]}]}


def _kd(phrase, kd=12):
    return {"cost": 0.01212, "status_code": 20000, "tasks": [{"status_code": 20000, "cost": 0.01212, "result": [{
        "items": [{"keyword": phrase, "keyword_difficulty": kd}],
    }]}]}


def _trends(phrase):
    start = TODAY - timedelta(days=70)
    data = [{"date_from": (start + timedelta(days=7 * i)).isoformat(), "missing_data": False, "values": [10 + i * 8]}
            for i in range(8)]
    return {"cost": 0.011, "status_code": 20000, "tasks": [{"status_code": 20000, "cost": 0.011, "result": [{
        "items": [{"type": "google_trends_graph", "keywords": [phrase], "data": data}],
    }]}]}


def _install(monkeypatch, answers):
    calls = []

    def fake(path, task, timeout=60):
        calls.append((path, task))
        return answers(path, task)

    monkeypatch.setattr(dataforseo, "post", fake)
    return calls


def test_missing_password_skips_without_a_request(monkeypatch, tmp_path):
    monkeypatch.setenv("DATAFORSEO_LOGIN", "user")
    monkeypatch.delenv("DATAFORSEO_PASSWORD", raising=False)
    calls = _install(monkeypatch, lambda path, task: {})
    rows = [_row("hotel lobby", "do")]
    assert dataforseo.enrich(rows, _cfg(), tmp_path, TODAY) == {"off": True}
    assert calls == [] and rows[0].get("dfs_volume") is None
    assert not (tmp_path / "dataforseo.json").exists()


def test_only_do_and_watch_are_batched(monkeypatch, tmp_path):
    _login(monkeypatch)
    calls = _install(monkeypatch, lambda path, task: _volume(task["keywords"][0]) if "search_volume" in path else _kd(task["keywords"][0]))
    rows = [
        _row("hotel lobby", "do"),
        _row("capcut template", "watch"),
        _row("old library", "skip"),
        _row("never scored", ""),
    ]
    rows[3]["opportunity"] = {}
    summary = dataforseo.enrich(rows, _cfg(), tmp_path, TODAY)
    assert summary["terms"] == 2 and summary["off"] is False
    sent = [task["keywords"] for _path, task in calls]
    assert sent == [["hotel lobby", "capcut template"], ["hotel lobby", "capcut template"]]
    assert all(task["location_code"] == 2840 and task["language_code"] == "en" for _path, task in calls)
    assert rows[0]["dfs_volume"] == 2400 and rows[0]["kd"] == 12
    assert rows[2].get("dfs_volume") is None and rows[3].get("kd") is None
    raw = (tmp_path / "dataforseo.json").read_text()
    assert "s3cret" not in raw and "user" not in raw
    assert json.loads(raw)["spend"]["2026-11-30"] == 0.10212


def test_budget_stops_the_difficulty_call(monkeypatch, tmp_path):
    _login(monkeypatch)
    calls = _install(monkeypatch, lambda path, task: _volume("hotel lobby"))
    summary = dataforseo.enrich([_row("hotel lobby", "do")], _cfg(daily_budget_usd=0.05), tmp_path, TODAY)
    assert [path for path, _task in calls] == [dataforseo.VOLUME_PATH]
    assert summary["stopped"] is True
    assert json.loads((tmp_path / "dataforseo.json").read_text())["spend"]["2026-11-30"] == 0.09


def test_no_shortlist_still_writes_a_zero_spend_day(monkeypatch, tmp_path):
    _login(monkeypatch)
    calls = _install(monkeypatch, lambda path, task: (_ for _ in ()).throw(AssertionError("no call")))
    summary = dataforseo.enrich([_row("old library", "skip")], _cfg(), tmp_path, TODAY)
    assert calls == [] and summary["terms"] == 0 and summary["off"] is False
    book = json.loads((tmp_path / "dataforseo.json").read_text())
    assert book["spend"]["2026-11-30"] == 0 and book["terms"] == {}


def test_cache_skips_a_repeat_inside_seven_days(monkeypatch, tmp_path):
    _login(monkeypatch)
    calls = _install(monkeypatch, lambda path, task: _volume("hotel lobby") if "search_volume" in path else _kd("hotel lobby"))
    rows = [_row("hotel lobby", "watch")]
    dataforseo.enrich(rows, _cfg(), tmp_path, TODAY)
    again = [_row("hotel lobby", "watch")]
    second = dataforseo.enrich(again, _cfg(), tmp_path, TODAY + timedelta(days=6))
    assert len(calls) == 2 and second["cached"] == 1 and second["spent_usd"] == 0
    assert again[0]["volume"] == 2400 and again[0]["kd"] == 12
    third = [_row("hotel lobby", "watch")]
    dataforseo.enrich(third, _cfg(), tmp_path, TODAY + timedelta(days=8))
    assert len(calls) == 4 and third[0]["dfs_volume"] == 2400


def test_young_zero_volume_does_not_crush_demand_and_low_kd_boosts_room(cfg):
    rising = {"phrase": "hotel lobby", "kind": "name", "now": "rising", "rose": True,
              "volume": 0, "dfs_volume": 0, "dfs_young": True}
    young = opportunity_score.score(rising, cfg)
    assert young["demand"] == 0.85 and young["known"]["demand"] is False

    old = {"phrase": "steady tool", "kind": "generic", "now": "rising", "rose": True,
           "volume": 0, "dfs_volume": 0, "dfs_young": False, "per_day": 0}
    assert opportunity_score.score(old, cfg)["demand"] == 0.05

    plain = {"phrase": "hotel lobby", "kind": "name", "now": "rising", "rose": True,
             "volume": 2400, "dfs_volume": 2400, "per_day": 80}
    boosted = dict(plain, kd=10)
    base, high = opportunity_score.score(plain, cfg), opportunity_score.score(boosted, cfg)
    assert high["room"] > base["room"] and high["score"] > base["score"]
    assert high["known"]["demand"] is True and high["demand"] > 0.5

    crowded = dict(boosted, kd=80)
    assert opportunity_score.score(crowded, cfg)["room"] < base["room"]


def test_report_shows_volume_and_kd_only_for_the_shortlist():
    scored = opportunity_score.score(
        {"phrase": "hotel lobby", "kind": "name", "now": "rising", "rose": True,
         "volume": 2400, "dfs_volume": 2400, "per_day": 80, "kd": 12}, {"opportunity": {}})
    text = "\n".join(report._opportunity_lines([
        {"phrase": "hotel lobby", "decision": "watch", "volume": 2400, "dfs_volume": 2400, "kd": 12,
         "opportunity": scored},
        {"phrase": "skip me", "decision": "skip", "opportunity": {"tier": "skip", "score": 0.01, "demand": 0.05,
         "momentum": 0.2, "room": 0.2, "money": 0.2, "lifespan": 0.8, "known": {"demand": True, "room": True, "money": True}}},
    ]))
    assert "| 2,400 | 12 |" in text
    assert "skip me" in text and "| — | — |" in text
    note = "\n".join(report._dfs_lines({"off": False, "terms": 1, "cached": 0, "spent_today": 0.10212, "budget": 0.10}))
    assert "0.1021" in note and "0.10" in note
    assert report._dfs_lines({"off": True}) == []


def test_trends_fallback_runs_only_after_the_free_client_fails(monkeypatch, tmp_path):
    _login(monkeypatch)

    def answer(path, task):
        if "search_volume" in path:
            return _volume(task["keywords"][0], 0)
        if "bulk_keyword_difficulty" in path:
            return _kd(task["keywords"][0], 20)
        return _trends(task["keywords"][0])

    calls = _install(monkeypatch, answer)
    row = _row("hotel lobby", "do", no_data=True)
    dataforseo.enrich([row], _cfg(daily_budget_usd=1), tmp_path, TODAY,
                      trend_errors="hotel lobby: rate limited", trends_source="free")
    assert [path for path, _task in calls][-1] == dataforseo.TRENDS_PATH
    assert row.get("dfs_trends") is True and row.get("no_data") is not True

    quiet = _install(monkeypatch, answer)
    dataforseo.enrich([_row("hotel lobby", "do")], _cfg(trends="off"), tmp_path / "off", TODAY,
                      trend_errors="hotel lobby: pytrends: boom", trends_source="free")
    assert dataforseo.TRENDS_PATH not in [path for path, _task in quiet]

    held = _install(monkeypatch, answer)
    dataforseo.enrich([_row("other name", "watch")], _cfg(), tmp_path / "ok", TODAY,
                      trend_errors="", trends_source="free")
    assert dataforseo.TRENDS_PATH not in [path for path, _task in held]


def test_auth_header_is_basic_and_the_password_stays_out_of_errors(monkeypatch):
    _login(monkeypatch, password="s3cret")
    seen = {}

    def urlopen(req, timeout=60):
        seen["auth"] = req.get_header("Authorization")
        raise urllib.error.HTTPError(req.full_url, 401, "s3cret unauthorized", None, None)

    monkeypatch.setattr(dataforseo.urllib.request, "urlopen", urlopen)
    try:
        dataforseo.post(dataforseo.VOLUME_PATH, {"keywords": ["hotel lobby"]})
    except dataforseo.DataForSEOError as exc:
        assert "s3cret" not in str(exc) and "user" not in str(exc)
    else:
        raise AssertionError("expected DataForSEOError")
    import base64
    assert base64.b64decode(seen["auth"].split()[1]).decode() == "user:s3cret"
    i18n.set_lang("en")
