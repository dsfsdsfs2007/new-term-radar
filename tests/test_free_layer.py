"""The free layer: no paid key, unofficial Trends, consumer feeds, entity merge, early score."""
import json
from datetime import date, datetime, timedelta, timezone

from radar import __main__ as cli
from radar import aisa, consumer, early, entities, feeds, i18n, notify, opportunity_score, report, review, snap, sources, store, trends_free, usecases


def _row(term, **more):
    base = {"term": term, "kinds": [], "signals": [term], "examples": [], "variants": [], "posts": [], "families": []}
    base.update(more)
    return base


def test_spellings_of_one_meme_merge_and_unrelated_names_do_not():
    cfg = {"entities": {"enabled": True, "llm_confirm": False}}
    merged = entities.merge([
        _row("hotel lobby ai", kinds=["x"], examples=["said on x"]),
        _row("#hotellobby", kinds=["sitemap"]),
        _row("hotellobbytrend", families=["short"]),
    ], cfg)
    assert len(merged) == 1
    assert merged[0]["term"] == "hotel lobby ai"
    assert "x" in merged[0]["kinds"] and "sitemap" in merged[0]["kinds"]

    versions = entities.merge([_row("opus 4.5", kinds=["hf"]), _row("opus 4.6", kinds=["x"])], cfg)
    assert len(versions) == 1 and versions[0]["term"] == "opus 4.5"

    kept = entities.merge([_row("dashboard"), _row("remotion skill"), _row("hyperframes")], cfg)
    assert [r["term"] for r in kept] == ["dashboard", "remotion skill", "hyperframes"]
    assert entities.merge(_row("solo") and [_row("solo")], {"entities": {"enabled": False}})[0]["term"] == "solo"


def test_early_score_gates_the_keyword_table(cfg, tmp_path):
    today = date(2026, 11, 30)
    meme = _row("hotel lobby", families=["short", "reddit", "search"], examples=["a", "b"], named=0.9)
    quiet = _row("quiet word", kinds=["sitemap"], examples=["once"], named=0.2)
    breakout = _row("strata", kinds=["breakout"], examples=["repo"], named=0.95)
    for row in (meme, quiet, breakout):
        row["early"] = early.score_row(row, cfg, [], None, today)

    assert breakout["early"]["velocity"] == 0.45
    assert breakout["early"]["score"] < 0.6 and not early.qualifies(breakout, cfg)
    assert quiet["early"]["score"] < 0.6
    assert meme["early"]["breadth"] >= 0.8

    short = _row("hotel lobby filter", families=["short"], examples=["one clip"])
    short["early"] = early.score_row(short, cfg, [], None, today)
    assert short["early"]["velocity"] == 0.75 and early.qualifies(short, cfg)
    news = _row("boss", families=["search"], examples=["a headline"])
    news["early"] = early.score_row(news, cfg, [], None, today)
    assert not early.qualifies(news, cfg)

    weights = cfg["early"]["weights"]
    e = meme["early"]
    expect = (weights["breadth"] * e["breadth"] + weights["velocity"] * e["velocity"] + weights["novelty"] * e["novelty"]
              + weights["intent"] * e["intent"] + weights["name"] * e["name"])
    assert abs(e["score"] - round(expect, 3)) < 0.02

    opened = dict(cfg)
    opened["early"] = dict(cfg["early"], velocity_cap={"github": 1.0})
    opened["breakout"] = dict(cfg["breakout"], velocity_min=200)
    fast = _row("fast repo", kinds=["breakout"], stars_per_day=100)
    assert early.score_row(fast, opened, [], None, today)["velocity"] == 0.5

    chosen = early.select(["quiet word", "from yesterday"], [quiet, meme, short], cfg)
    assert chosen[0] == "hotel lobby"
    assert "quiet word" not in chosen and "hotel lobby filter" in chosen and "from yesterday" in chosen

    conn = store.connect(tmp_path)
    scored = early.apply(cfg, tmp_path, [breakout], conn, today)
    assert scored["enabled"] and scored["rows"][0]["early"]["velocity"] == 0.45


def test_toolish_off_keeps_a_meme(cfg, tmp_path, monkeypatch):
    cfg["feeds"]["enabled"] = ["trending"]
    cfg["feeds"]["trending"] = ["tiktok"]
    cfg["feeds"]["toolish"] = "off"
    monkeypatch.setattr(feeds.backend, "call", lambda calls: ({"tiktok": {"data": {"trending_search_words": [
        {"trendingSearchWord": "Mayor Arrested"}]}}}, 0))
    got = feeds.feeds(cfg, tmp_path, today=date(2026, 10, 14))
    assert [t["term"] for t in got["terms"]] == ["mayor arrested"]
    assert feeds.accept_trending("Mayor Arrested", "strict") is False
    assert feeds.accept_trending("Mayor Arrested", "off") is True
    assert feeds.accept_trending("capcut trend", "loose") is True
    assert feeds.accept_trending("Chair", "loose") is False


def _no_key(*a, **k):
    raise aisa.AisaError("no key for the paid data: set GLASSER_API_KEY, or AISA_API_KEY")


CONSUMER_WATCHLIST = [
    "usesummrs", "noiz_ai", "icreatelife", "GlitterPixely", "PrometheanAIX", "YourAlphaMom",
    "minchoi", "EHuanglu", "CharaspowerAI", "apob_ai", "makeugc", "junwatu",
    "0xAIlabs", "FramiaPro", "Bored2AI", "yohirakun", "veoseebot", "heizzai",
    "OscarBaftaAi", "alikbilyalov999", "VivaReelai", "aitrendvideo_io",
]


def test_shipped_consumer_watchlist_is_twenty_two_english_accounts(tmp_path, capsys):
    from pathlib import Path

    from radar import config

    root = Path(__file__).resolve().parents[1]
    example = json.loads((root / "config.example.json").read_text())
    accounts = example["x_accounts"]
    assert accounts["consumer"] == CONSUMER_WATCHLIST
    assert accounts["labs"][0] == "AnthropicAI" and accounts["labs"][-1] == "krea_ai" and len(accounts["labs"]) == 27
    assert accounts["bloggers"][0] == "dotey" and accounts["bloggers"][-1] == "rowancheung" and len(accounts["bloggers"]) == 8
    assert cli.main(["x-accounts", "--config", str(root / "config.example.json"), "--state", str(tmp_path)]) == 0
    printed = capsys.readouterr().out.splitlines()
    assert printed[-22:] == CONSUMER_WATCHLIST
    assert len(printed) == 27 + 8 + 22


def test_x_without_a_key_is_a_skip(tmp_path, monkeypatch):
    monkeypatch.setattr(sources.backend, "call_all", _no_key)
    out = sources.x_new({"x_accounts": {"labs": ["openai"], "bloggers": []}}, tmp_path)
    assert out["no_key"] is True and out["terms"] == [] and out["skipped"] is True
    assert out["file_note"] == "missing" and out["file"].endswith("x_posts.jsonl")


def _xline(post_id, handle, text, likes=0, hours_ago=1):
    when = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return json.dumps({"id": post_id, "handle": handle, "text": text, "created_at": when,
                       "like_count": likes, "url": f"https://x.com/{handle}/status/{post_id}"})


def test_x_file_feeds_the_existing_name_rules(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(sources.backend, "call_all", _no_key)
    cfg = {"x_accounts": {"labs": ["OpenAI"], "bloggers": ["dotey"], "consumer": ["usesummrs"]}}
    path = tmp_path / "x_posts.jsonl"
    # duplicate id keeps the later text; a stale line, an off-list handle and a broken line are dropped
    path.write_text("\n".join([
        _xline("1", "OpenAI", "ignore this draft"),
        _xline("1", "@OpenAI", "Strata is fast"),
        _xline("2", "usesummrs", "Tried Strata today", likes=4),
        _xline("old", "dotey", "Strata last week", hours_ago=48),
        _xline("3", "someone_else", "Strata elsewhere"),
        "{not json",
        "",
    ]) + "\n")
    first = sources.x_new(cfg, tmp_path)
    assert first["source"] == "file" and first["first_run"] and first["terms"] == [] and first["posts"] == 2
    assert first["bad"] == 1 and first["stale"] == 1 and first["off_list"] == 1
    path.write_text(_xline("9", "usesummrs", "Qwen3.9 is the one", likes=150) + "\n")
    second = sources.x_new(cfg, tmp_path)
    assert [row["term"] for row in second["terms"]] == ["qwen3.9"]
    assert second["terms"][0]["family"] == "consumer" and second["terms"][0]["likes"] == 150

    empty = tmp_path / "empty.jsonl"
    empty.write_text("\n")
    monkeypatch.setenv("RADAR_X_POSTS_FILE", str(empty))
    skipped = sources.x_new(cfg, tmp_path / "other")
    assert skipped["file_note"] == "empty" and skipped["terms"] == []

    row = {"term": "hotel lobby", "kinds": ["x"], "families": ["consumer"], "examples": ["@usesummrs: hi"], "named": 0.5}
    assert early.score_row(row, {"early": {}}, [], None, date(2026, 11, 30))["intent"] == 0.75

    listed = tmp_path / "watch.json"
    listed.write_text(json.dumps(cfg))
    assert cli.main(["x-accounts", "--config", str(listed), "--state", str(tmp_path / "s")]) == 0
    assert capsys.readouterr().out.splitlines() == ["OpenAI", "dotey", "usesummrs"]


def test_paid_x_is_used_when_the_call_succeeds(tmp_path, monkeypatch):
    stamp = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S +0000 %Y")

    def paid(calls):
        return {call["arguments"]["userName"]: {"data": {"tweets": [
            {"text": "Qwen3.9 is out", "likeCount": 5, "createdAt": stamp, "url": "https://x.com/p/1"}]}}
            for call in calls}, 9

    monkeypatch.setattr(sources.backend, "call_all", paid)
    (tmp_path / "x_posts.jsonl").write_text(_xline("1", "OpenAI", "Strata is fast") + "\n" + _xline("2", "dotey", "Tried Strata today") + "\n")
    out = sources.x_new({"x_accounts": {"labs": ["OpenAI"], "bloggers": ["dotey"], "consumer": []}}, tmp_path)
    assert out.get("source") != "file" and out["cost_micros"] == 9
    vocab = snap.load(tmp_path / "x_vocab.json.gz")
    assert "qwen3.9" in vocab and "strata" not in vocab


def _days(start, end, value):
    pts, day = [], start
    while day <= end:
        pts.append((day, value(day)))
        day += timedelta(days=1)
    return pts


def test_free_review_ignores_the_unsettled_tail(cfg, tmp_path, monkeypatch):
    today = date(2026, 11, 30)
    first = today - timedelta(days=20)
    conn = store.connect(tmp_path)
    store.record(conn, [{"term": "lobby", "kinds": ["x"], "signals": ["s"], "variants": ["lobby"]}], today=first)
    monkeypatch.setattr(review.backend, "call_all", _no_key)

    def spike(keyword, start, end):
        return _days(start, end, lambda d: 100 if d >= today - timedelta(days=1) else 8), ""

    monkeypatch.setattr(review.trends_free, "daily", spike)
    missed = review.review(cfg, conn, today)
    assert missed["source"] == "free" and missed["checked"][0]["verdict"] == "miss"

    conn2 = store.connect(tmp_path / "hit")
    store.record(conn2, [{"term": "lobby", "kinds": ["x"], "signals": ["s"], "variants": ["lobby"]}], today=first)

    def rose(keyword, start, end):
        return _days(start, end, lambda d: 100 if d >= today - timedelta(days=1) else 40 if d >= first else 2), ""

    monkeypatch.setattr(review.trends_free, "daily", rose)
    hit = review.review(cfg, conn2, today)
    assert hit["checked"][0]["verdict"] == "hit" and hit["checked"][0]["source"] == "free"


def test_keyword_table_falls_back_and_drops_the_unsettled_spike(monkeypatch):
    today = date(2026, 11, 30)
    monkeypatch.setattr(usecases.backend, "call_all", _no_key)

    def free(keywords, benchmark, today, days=90):
        series = {}
        for word in keywords:
            pts = _days(today - timedelta(days=40), today, lambda d: 100 if d >= today - timedelta(days=1) else 10)
            series[word] = {"solo": pts, "pair": [(d, v, 10) for d, v in pts]}
        return series, []

    monkeypatch.setattr(usecases.trends_free, "for_keywords", free)
    got, cost = usecases.fetch_series(["lobby"], "gpts", today)
    assert cost == 0 and usecases.fetch_series.meta["source"] == "free"
    assert usecases.shape(got["lobby"]["solo"], today)["rose"] is False

    monkeypatch.setattr(usecases.backend, "call", _no_key)
    assert usecases.volumes(["lobby ai"], 2840) == ({}, 0)
    assert usecases.volumes.meta["source"] == "skipped"


def test_consumer_parsers(monkeypatch):
    xml = "<rss><channel><title>Trending</title><item><title><![CDATA[Hotel Lobby AI]]></title></item></channel></rss>"
    monkeypatch.setattr(consumer, "get", lambda url: xml.encode())
    rows = consumer.trending_now({"trending_geo": "US"})
    assert rows[0]["name"] == "Hotel Lobby AI" and rows[0]["family"] == "search"

    payload = {"data": {"children": [
        {"data": {"stickied": True, "title": "Read the rules", "id": "1", "permalink": "/r/a/1", "over_18": False}},
        {"data": {"title": "Hotel Lobby AI Filter", "id": "2", "permalink": "/r/aivideo/2", "score": 12, "over_18": False}},
    ]}}
    monkeypatch.setattr(consumer, "get", lambda url: json.dumps(payload).encode())
    hot = consumer.reddit_hot({"reddit_subs": ["aivideo"]})
    assert hot and hot[0]["family"] == "reddit" and "rules" not in hot[0]["name"].lower()

    today = datetime(2026, 11, 30, tzinfo=timezone.utc)
    certs = [{"common_name": "hotellobby.ai", "not_before": "2026-11-28T00:00:00"},
             {"common_name": "ancient-effect.ai", "not_before": "2020-01-01"}]
    monkeypatch.setattr(consumer, "get", lambda url: json.dumps(certs).encode())
    domains = consumer.crtsh({"crtsh_patterns": ["ai"]}, today)
    assert [r["name"] for r in domains] == ["hotellobby"] and domains[0]["family"] == "domain"

    phrases = [p["phrase"] for p in usecases.consumer_phrases("hotel lobby")]
    assert "hotel lobby template" in phrases and "hotel lobby" not in phrases


def test_push_goes_to_telegram_and_feishu(monkeypatch):
    sent = []

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=20):
        sent.append((req.full_url, json.loads(req.data.decode())))
        return Resp()

    monkeypatch.setattr(notify.urllib.request, "urlopen", fake)
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "tok")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "99")
    monkeypatch.setenv("FEISHU_WEBHOOK_URL", "https://hook.example/bot")
    note = notify.push("radar", [{"term": "hotel lobby", "score": 0.91, "families": ["short"], "suggestions": ["hotel lobby template"]}])
    assert "telegram sent" in note and "feishu sent" in note
    assert sent[0][0].startswith("https://api.telegram.org/bot") and sent[0][1]["chat_id"] == "99"
    assert sent[1][1]["msg_type"] == "text" and "hotel lobby" in sent[1][1]["content"]["text"]
    assert notify.push("radar", []) == ""

    monkeypatch.delenv("TELEGRAM_CHAT_ID")
    assert "skipped" in notify.push("radar", [{"term": "x", "score": 0.9, "families": []}])


def test_new_copy_has_both_languages():
    for key in ("early_h", "early_gate", "uc_trends_free", "uc_volume_off", "paid_skipped", "feeds_skip_key"):
        assert len(i18n.T[key]) == 2 and all(i18n.T[key])
    i18n.set_lang("zh")
    assert i18n.t("early_h").startswith("###")


def test_daily_runs_in_chinese_with_no_paid_keys(tmp_path, monkeypatch):
    def down(*a, **k):
        raise OSError("network is down")

    monkeypatch.setattr(cli.sources, "hf_new", down)
    monkeypatch.setattr(cli.breakout, "breakouts", down)
    monkeypatch.setattr(cli.sitemaps, "diff", down)
    cfg = tmp_path / "config.json"
    cfg.write_text(json.dumps({"lang": "en", "x_accounts": {"labs": ["openai"], "bloggers": []}}))
    out = tmp_path / "report.md"
    assert cli.main(["daily", "--config", str(cfg), "--state", str(tmp_path / "s"), "--out", str(out),
                     "--lang", "zh", "--skip", "hf,breakout,sitemaps,newsites,review,feeds"]) == 0
    text = out.read_text()
    assert "## 新词雷达" in text and "已跳过的付费源" in text
    assert out.with_suffix(".json").exists()


def test_opportunity_uses_the_product_and_free_stand_ins(cfg):
    rising = {"phrase": "hotel lobby template", "kind": "name", "entity_type": "template", "now": "rising", "rose": True}
    free = opportunity_score.score(rising, cfg)
    assert free["partial"] and free["tier"] == "do" and free["score"] >= cfg["opportunity"]["do_now_free"]
    assert abs(free["demand"] * free["momentum"] * free["room"] * free["money"] * free["lifespan"] - free["score"]) < 0.02

    project = {"phrase": "strata", "kind": "name", "entity_type": "project", "now": "rising", "rose": True}
    assert opportunity_score.score(project, cfg)["tier"] == "watch"

    paid = {"phrase": "ai image detector", "kind": "generic", "now": "rising", "rose": True, "per_day": 3000,
            "competition": {"verdict": "open", "ads": True, "kinds": ["tool"], "kgr": 0.1, "features": []}}
    got = opportunity_score.score(paid, cfg)
    assert got["tier"] == "do" and not got["partial"] and got["demand"] == 1.0
    assert got["room"] == 1.0    # open, and kgr < 0.25 would exceed 1, then the cap holds it

    small = {"phrase": "rare tool", "kind": "generic", "now": "rising", "per_day": 10,
             "competition": {"verdict": "open", "kinds": []}}
    assert opportunity_score.score(small, cfg)["tier"] == "skip"

    fading = {"phrase": "old meme", "kind": "name", "entity_type": "meme", "now": "fading", "rose": True, "per_day": 3000,
              "competition": {"verdict": "open", "ads": True, "kinds": ["tool"]}}
    assert opportunity_score.score(fading, cfg)["tier"] == "skip"
    unread = {"phrase": "unread", "kind": "name", "no_data": True}
    assert opportunity_score.score(unread, cfg)["tier"] == "watch"

    i18n.set_lang("zh")
    text = "\n".join(report._opportunity_lines([
        {"phrase": rising["phrase"], "decision": "watch", "opportunity": free}]))
    assert "立即做" in text and "观察" in text and "~" in text


def test_trends_widget_timeline_parses_and_a_failure_does_not_raise():
    when = int(datetime(2026, 11, 1, tzinfo=timezone.utc).timestamp())
    payload = {"default": {"timelineData": [
        {"time": when, "value": [12, 4]},
        {"time": when + 86400, "value": [0]},
        {"time": "nope", "value": [1]},
    ]}}
    rows = trends_free.parse_timeline(payload)
    assert rows[0] == (date(2026, 11, 1), [12, 4]) and rows[1] == (date(2026, 11, 2), [0])
