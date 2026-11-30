"""TikTok, Civitai, Wikipedia, Bluesky and Google autocomplete. HTTP is mocked."""
import json
import urllib.parse
from datetime import date
from http.client import IncompleteRead

from radar import autocomplete, early, opportunity_score, public_signals, report, snap

DAY = date(2026, 11, 30)


def _router(monkeypatch, fn):
    monkeypatch.setattr(public_signals, "fetch", fn)


def test_tiktok_first_run_is_silent_and_a_truncated_song_list_stays_isolated(tmp_path, monkeypatch):
    calls = {"n": 0}

    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        assert "Chrome" in (headers or {}).get("User-Agent", "")
        if "sound" in url:
            raise IncompleteRead(b"partial")
        calls["n"] += 1
        rows = [{"hashtag_name": "CapCut Glow", "hashtag_id": "1"},
                {"hashtag_name": "original sound", "hashtag_id": "x"}]
        if calls["n"] > 1:
            rows.append({"hashtag_name": "Glass Skin", "hashtag_id": "2"})
        return json.dumps({"data": {"list": rows}})

    _router(monkeypatch, fetch)
    block = {"region": "US", "period": 7, "limit": 20, "retries": 0, "pause": 0}
    first = public_signals.tiktok(block, tmp_path, DAY)
    assert first["terms"] == [] and first["first_run"]
    assert any("IncompleteRead" in e for e in first["errors"])
    seen = snap.load(tmp_path / "signal_tiktok.json.gz")
    assert seen["tag:1"] == "2026-11-30" and "tag:x" not in seen
    second = public_signals.tiktok(block, tmp_path, DAY)
    assert [t["term"] for t in second["terms"]] == ["glass skin"]
    assert second["terms"][0]["family"] == "tiktok"


def test_tiktok_permission_error_is_a_skip_without_a_snapshot(tmp_path, monkeypatch):
    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        return json.dumps({"code": 40101, "msg": "no permission"})

    _router(monkeypatch, fetch)
    got = public_signals.tiktok({"retries": 0, "pause": 0}, tmp_path, DAY)
    assert got["terms"] == [] and not got.get("first_run")
    assert any("permission" in e for e in got["errors"])
    assert not (tmp_path / "signal_tiktok.json.gz").exists()


def test_one_source_raising_does_not_drop_the_other(tmp_path, monkeypatch):
    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        if "civitai.com" in url:
            raise IncompleteRead(b"partial")
        if "hashtag" in url:
            return json.dumps({"data": {"list": [{"hashtag_name": "Seedance", "hashtag_id": "9"}]}})
        if "sound" in url:
            return json.dumps({"data": {"list": []}})
        raise AssertionError(url)

    _router(monkeypatch, fetch)
    cfg = {
        "tiktok_creative": {"enabled": True, "pause": 0, "retries": 0},
        "civitai_models": {"enabled": True, "pause": 0, "retries": 0},
        "wikipedia": {"enabled": False},
        "bluesky": {"enabled": False},
    }
    public_signals.collect(cfg, tmp_path, DAY)
    again = public_signals.collect(cfg, tmp_path, DAY)
    assert again["civitai"]["terms"] == []
    assert any("IncompleteRead" in e for e in again["civitai"]["errors"])
    assert again["tiktok"]["terms"] == []  # the hashtag was snapshotted on the first collect
    assert "tag:9" in snap.load(tmp_path / "signal_tiktok.json.gz")


def test_civitai_drops_generic_and_nsfw_and_reports_only_new_ids(tmp_path, monkeypatch):
    seen_urls = []
    phase = {"n": 0}

    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        seen_urls.append(url)
        phase["n"] += 1
        items = [
            {"id": 1, "name": "Flux Portrait XL", "type": "LORA", "nsfw": False},
            {"id": 2, "name": "lora", "type": "LORA", "nsfw": False},
            {"id": 3, "name": "Midnight City", "type": "Checkpoint", "nsfw": True},
            {"id": 4, "name": "test", "type": "Checkpoint", "nsfw": False},
        ]
        if phase["n"] > 4:
            items.append({"id": 5, "name": "Glass Skin LoRA", "type": "LORA", "nsfw": False})
        return json.dumps({"items": items})

    _router(monkeypatch, fetch)
    block = {"limit": 5, "nsfw": False, "retries": 0, "pause": 0}
    first = public_signals.civitai(block, tmp_path, DAY)
    assert first["terms"] == [] and first["first_run"]
    assert all("nsfw=false" in url for url in seen_urls)
    second = public_signals.civitai(block, tmp_path, DAY)
    assert [t["term"] for t in second["terms"]] == ["glass skin lora"]
    assert second["terms"][0]["family"] == "civitai"


def test_wikipedia_flags_risers_and_new_articles_that_survive(tmp_path, monkeypatch):
    phase = {"views": 0, "news": 0}

    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        if "pageviews" in url:
            phase["views"] += 1
            if phase["views"] == 1:
                articles = [
                    {"article": "Main_Page", "views": 9_000_000},
                    {"article": "Ordinary_Topic", "views": 30_000},
                    {"article": "Rising_Topic", "views": 8_000},
                ]
            else:
                articles = [
                    {"article": "Main_Page", "views": 9_000_000},
                    {"article": "Ordinary_Topic", "views": 32_000},
                    {"article": "Rising_Topic", "views": 40_000},
                    {"article": "Fresh_Spike", "views": 25_000},
                    {"article": "Deaths_in_2026", "views": 80_000},
                ]
            return json.dumps({"items": [{"articles": articles}]})
        if "recentchanges" in url:
            phase["news"] += 1
            rows = [{"title": "Tiny Note", "newlen": 40}, {"title": "Kept Article", "newlen": 4000}]
            if phase["news"] > 1:
                rows.append({"title": "Second Article", "newlen": 5000})
            return json.dumps({"query": {"recentchanges": rows}})
        if "revisions" in url:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
            titles = query.get("titles", [""])[0]
            if "|" in titles and "rvlimit" in query:
                return json.dumps({"error": {
                    "code": "invalidparammix",
                    "info": "The parameter rvlimit can not be used with multiple titles.",
                }})
            title = urllib.parse.unquote_plus(titles)
            revs = [{"revid": 1}, {"revid": 2}] if title == "Second Article" else [{"revid": 1}]
            return json.dumps({"query": {"pages": {"1": {"title": title, "revisions": revs}}}})
        raise AssertionError(url)

    _router(monkeypatch, fetch)
    block = {"lang": "en", "top": 50, "spike": 3, "min_views": 20000, "new_limit": 10,
             "min_bytes": 1500, "min_edits": 2, "pause": 0}
    first = public_signals.wikipedia(block, tmp_path, DAY)
    assert first["terms"] == [] and first["first_run"]
    second = public_signals.wikipedia(block, tmp_path, DAY)
    names = [t["term"] for t in second["terms"]]
    assert "rising topic" in names and "fresh spike" in names
    assert "ordinary topic" not in names and "main page" not in names and "deaths in 2026" not in names
    assert "kept article" not in names and "tiny note" not in names
    assert "second article" in names
    assert all(t["family"] == "wiki" for t in second["terms"])


def test_invalidparammix_is_reported_and_does_not_save_an_empty_snapshot(tmp_path, monkeypatch):
    """Several titles plus rvlimit is invalidparammix. That used to count as zero edits and save {}."""
    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        if "pageviews" in url:
            return json.dumps({"items": [{"articles": [{"article": "Ordinary_Topic", "views": 1000}]}]})
        if "recentchanges" in url:
            return json.dumps({"query": {"recentchanges": [
                {"title": "Kept Article", "newlen": 4000},
                {"title": "Second Article", "newlen": 5000},
            ]}})
        if "revisions" in url:
            return json.dumps({"error": {
                "code": "invalidparammix",
                "info": "The parameter rvlimit can not be used with multiple titles.",
            }})
        raise AssertionError(url)

    _router(monkeypatch, fetch)
    got = public_signals.wikipedia(
        {"lang": "en", "top": 10, "spike": 3, "min_views": 20000, "pause": 0, "min_bytes": 1500, "min_edits": 2},
        tmp_path, DAY)
    assert any("invalidparammix" in err for err in got["errors"])
    assert not (tmp_path / "signal_wiki_new.json.gz").exists()
    assert [t["term"] for t in got["terms"]] == []


def test_bluesky_falls_back_and_reports_only_a_new_topic(tmp_path, monkeypatch):
    phase = {"n": 0}

    def fetch(url, headers=None, retries=2, pause=0.4, timeout=20):
        if url.endswith("getTrendingTopics"):
            raise IncompleteRead(b"partial")
        phase["n"] += 1
        topics = [{"topic": "glass skin"}, {"displayName": "capcut"}]
        if phase["n"] > 1:
            topics.append({"topic": "seedance"})
        return json.dumps({"topics": topics})

    _router(monkeypatch, fetch)
    block = {"limit": 20, "pause": 0}
    first = public_signals.bluesky(block, tmp_path, DAY)
    assert first["terms"] == [] and first["first_run"] and first["errors"] == []
    second = public_signals.bluesky(block, tmp_path, DAY)
    assert [t["term"] for t in second["terms"]] == ["seedance"]
    assert second["terms"][0]["family"] == "bsky"


def test_disabled_and_skipped_sources_do_not_fetch(tmp_path, monkeypatch):
    def fetch(*a, **k):
        raise AssertionError("fetched")

    _router(monkeypatch, fetch)
    cfg = {key: {"enabled": False} for key in ("tiktok_creative", "civitai_models", "wikipedia", "bluesky")}
    off = public_signals.collect(cfg, tmp_path, DAY)
    assert all(b["skipped"] and b["terms"] == [] for b in off.values())
    cfg["tiktok_creative"]["enabled"] = True
    skipped = public_signals.collect(cfg, tmp_path, DAY, skip={"tiktok"})
    assert skipped["tiktok"]["skipped"]


def test_new_families_count_toward_breadth_and_intent(cfg):
    blocks = {
        "tiktok": {"terms": [{"term": "glass skin", "recent": 1, "family": "tiktok", "note": "TikTok", "variants": ["glass skin"]}]},
        "wiki": {"terms": [{"term": "glass skin", "recent": 1, "family": "wiki", "note": "Wikipedia", "variants": ["glass skin"]}]},
    }
    rows, _ = report.leads(cfg, blocks)
    assert rows[0]["kinds"] == ["tiktok", "wiki"]
    assert early.breadth_score(len(early.families_of(rows[0]))) == 0.5
    assert early.intent_heuristic({"term": "glass skin", "families": ["tiktok"]}) == 0.85
    assert early.intent_heuristic({"term": "x", "families": ["civitai"]}) == 0.65
    assert early.intent_heuristic({"term": "x", "families": ["wiki"]}) == 0.55
    assert early.intent_heuristic({"term": "x", "families": ["bsky"]}) == 0.55
    assert early.intent_heuristic({"term": "x", "families": ["short"]}) == 0.75


def test_autocomplete_hits_boost_the_score_and_cache_for_a_week(tmp_path, monkeypatch, cfg):
    calls = []

    def fetch(url, timeout=12):
        calls.append(url)
        query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
        if query == "glass skin":
            body = ["glass skin", ["glass skin", "glass skin filter"]]
        else:
            body = [query, [query + " ideas"]]
        return json.dumps(body)

    monkeypatch.setattr(autocomplete, "fetch", fetch)
    monkeypatch.setattr(autocomplete.time, "sleep", lambda s: calls.append(("sleep", s)))
    block = {"enabled": True, "pause": 0.4, "cache_days": 7, "per_day": 12, "boost": 1.08}
    rows = [{"phrase": "glass skin", "kind": "name"}, {"phrase": "glass skin", "kind": "generic"}]
    found = autocomplete.attach(rows, {"autocomplete": block}, tmp_path, DAY, ["glass skin"])
    assert rows[0]["autocomplete"] is True and "glass skin filter" in rows[0]["suggestions"]
    assert "autocomplete" not in rows[1]
    assert found["terms"]["glass skin"]["hit"] is True
    assert calls.count(("sleep", 0.4)) == 4
    bare = opportunity_score.score({"term": "glass skin", "families": ["tiktok"]}, cfg)
    boosted = opportunity_score.score({"term": "glass skin", "families": ["tiktok"], "autocomplete": True}, cfg)
    assert abs(boosted["score"] - round(bare["score"] * 1.08, 3)) < 0.002
    before = len([c for c in calls if isinstance(c, str)])
    autocomplete.enrich(["glass skin"], block, tmp_path, DAY)
    assert len([c for c in calls if isinstance(c, str)]) == before


def test_autocomplete_off_does_not_fetch(tmp_path, monkeypatch):
    monkeypatch.setattr(autocomplete, "fetch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("fetched")))
    got = autocomplete.enrich(["glass skin"], {"enabled": False}, tmp_path, DAY)
    assert got["off"] is True
