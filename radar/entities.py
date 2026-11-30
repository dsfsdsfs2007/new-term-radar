"""Merge spellings of one thing into a single lead.

Rules, in order: the same compact form (case, hashtag, camelCase, spaces, a trailing
version, and consumer suffixes such as "ai" / "trend"), token Jaccard at least 0.8,
or an edit distance of at most 2 on compact forms of length 6 or more. An optional
model pass can reject a pair and can attach an English search phrase for a term
written in another script. The model is off unless entities.llm_confirm is set and
an OpenAI-compatible endpoint (or AIsa) is configured.
"""
from __future__ import annotations

import json
import re
import unicodedata

_VERSION = re.compile(r"^(?:v|version)?\d+(?:\.\d+){0,2}$")
_TRAILING_NUM = re.compile(r"(?:v|version)?\d+(?:\.\d+){0,2}$")
_SUFFIXES = ("trends", "trend", "challenge", "template", "filter", "effect", "video", "capcut", "shorts", "ai")
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]")

SYSTEM_SAME = (
    "You decide whether two surface forms are the SAME new product, meme, template or effect, "
    "not merely related words. Answer JSON only: [{\"i\": 0, \"same\": true}, ...]"
)
SYSTEM_EN = (
    "For each term, give the short English phrase an ordinary person would type into Google. "
    "If the term is already English, repeat it in lowercase. Answer JSON only: "
    "[{\"i\": 0, \"en\": \"hotel lobby ai\"}, ...]"
)


def normalize(text: str) -> str:
    """Lower case, half-width, no hashtag, camelCase split, punctuation to spaces."""
    text = unicodedata.normalize("NFKC", text or "").replace("#", " ")
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", text)
    text = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", text)
    text = text.lower()
    text = re.sub(r"[^a-z0-9\u3040-\u30ff\u3400-\u9fff]+", " ", text)
    return " ".join(text.split())


def compact(text: str) -> str:
    """A key that equates 'hotel lobby ai', '#hotellobby' and 'hotellobbytrend'."""
    kept = []
    for part in normalize(text).split():
        if _VERSION.fullmatch(part):
            continue
        part = _TRAILING_NUM.sub("", part)
        if part:
            kept.append(part)
    key = "".join(kept)
    changed = True
    while changed and key:
        changed = False
        for suffix in _SUFFIXES:
            if key.endswith(suffix) and len(key) - len(suffix) >= 5:
                key = key[: -len(suffix)]
                changed = True
                break
    return key


def tokens(text: str) -> set[str]:
    return set(normalize(text).split())


def jaccard(a: str, b: str) -> float:
    left, right = tokens(a), tokens(b)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 99
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def same(a: str, b: str) -> bool:
    """Whether two surface forms should be one entity under the rules alone."""
    if not a or not b or a == b:
        return a == b and bool(a)
    left, right = compact(a), compact(b)
    if left and left == right and len(left) >= 4:
        return True
    if jaccard(a, b) >= 0.8:
        return True
    if left and right and min(len(left), len(right)) >= 6 and edit_distance(left, right) <= 2:
        return True
    return False


def _prefer(rows: list[dict]) -> dict:
    """The row whose wording should be the canonical name: more words, then more signals."""
    return max(rows, key=lambda r: (len(str(r.get("term") or "").split()), len(r.get("kinds") or []), len(r.get("examples") or [])))


def _combine(rows: list[dict]) -> dict:
    head = dict(_prefer(rows))
    kinds, signals, examples, variants, posts, families = [], [], [], [], [], []
    for row in rows:
        for item, bucket in ((row.get("kinds") or [], kinds), (row.get("signals") or [], signals),
                             (row.get("examples") or [], examples), (row.get("variants") or [], variants),
                             (row.get("posts") or [], posts), (row.get("families") or [], families)):
            for value in item:
                if value not in bucket:
                    bucket.append(value)
        term = row.get("term") or ""
        if term and term not in variants:
            variants.append(term)
        if row.get("repo") and not head.get("repo"):
            head["repo"] = row["repo"]
        if row.get("about") and not head.get("about"):
            head["about"] = row["about"]
        if row.get("family") and row["family"] not in families:
            families.append(row["family"])
    aliases = [v for v in variants if v != head.get("term")]
    head.update(kinds=kinds, signals=signals, examples=examples[:8], variants=variants, posts=posts[:6], families=families)
    if aliases:
        head["aliases"] = aliases
    head["entity_type"] = _kind(head)
    return head


def _kind(row: dict) -> str:
    families = set(row.get("families") or [])
    if "short" in families:
        return "template"
    if "github" in families:
        return "project"
    if "domain" in families:
        return "product"
    if "reddit" in families or "search" in families:
        return "meme"
    return "unknown"


def rule_merge(rows: list[dict]) -> list[dict]:
    """Cluster rows that name one thing. Order of the first member of each cluster is kept."""
    parent = list(range(len(rows)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            if same(str(rows[i].get("term") or ""), str(rows[j].get("term") or "")):
                parent[find(j)] = find(i)
    groups: dict[int, list[dict]] = {}
    order: list[int] = []
    for i, row in enumerate(rows):
        root = find(i)
        if root not in groups:
            order.append(root)
            groups[root] = []
        groups[root].append(row)
    return [_combine(groups[i]) if len(groups[i]) > 1 else dict(groups[i][0], entity_type=_kind(groups[i][0])) for i in order]


def _parse_objects(answer: str) -> list[dict]:
    match = re.search(r"\[.*\]", answer or "", re.S)
    try:
        items = json.loads(match.group(0)) if match else []
    except ValueError:
        return []
    return [item for item in items if isinstance(item, dict)]


def confirm_pairs(pairs: list[tuple[str, str]], model: str) -> set[int]:
    """Indexes of pairs the model says are the same thing. A failed call keeps every pair."""
    from . import aisa, backend

    if not pairs:
        return set()
    user = json.dumps([{"i": i, "a": a, "b": b} for i, (a, b) in enumerate(pairs)], ensure_ascii=False)
    try:
        answer = backend.chat(model, SYSTEM_SAME, user, max_tokens=600)
    except aisa.AisaError:
        return set(range(len(pairs)))
    agreed = set()
    seen = set()
    for item in _parse_objects(answer):
        try:
            i = int(item["i"])
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(pairs):
            seen.add(i)
            if item.get("same") in (True, "true", 1, "yes"):
                agreed.add(i)
    return agreed if seen else set(range(len(pairs)))


def english_aliases(terms: list[str], model: str) -> dict[str, str]:
    """{term: english phrase} for terms the model rewrote. Empty when the call fails."""
    from . import aisa, backend

    if not terms:
        return {}
    user = json.dumps([{"i": i, "term": term} for i, term in enumerate(terms)], ensure_ascii=False)
    try:
        answer = backend.chat(model, SYSTEM_EN, user, max_tokens=600)
    except aisa.AisaError:
        return {}
    out = {}
    for item in _parse_objects(answer):
        try:
            i = int(item["i"])
            phrase = " ".join(str(item.get("en") or "").lower().split())
        except (KeyError, TypeError, ValueError):
            continue
        if 0 <= i < len(terms) and phrase and phrase != terms[i]:
            out[terms[i]] = phrase
    return out


def _llm_pass(rows: list[dict], model: str) -> list[dict]:
    """Split rule-merges the model rejects, then fold in English aliases of non-Latin terms."""
    split: list[dict] = []
    for row in rows:
        aliases = [a for a in row.get("aliases") or [] if a != row.get("term")]
        if len(aliases) < 1 or not row.get("aliases"):
            split.append(row)
            continue
        pairs = [(str(row.get("term")), alias) for alias in aliases]
        agreed = confirm_pairs(pairs, model)
        if len(agreed) == len(pairs):
            split.append(row)
            continue
        # The model rejected at least one alias: keep only the canonical row's own term
        # and the accepted aliases. Rejected aliases become their own rows again, with
        # whatever we still have on the combined row (examples are shared; that is enough
        # to judge them). A rejected alias is rare and still better than a wrong merge.
        kept = [pairs[i][1] for i in sorted(agreed)]
        own = dict(row)
        own["variants"] = [row.get("term"), *kept]
        own["aliases"] = kept
        split.append(own)
        for alias in aliases:
            if alias not in kept:
                split.append({"term": alias, "kinds": list(row.get("kinds") or []), "signals": list(row.get("signals") or []),
                              "examples": list(row.get("examples") or [])[:3], "variants": [alias], "posts": [], "families": list(row.get("families") or [])})
    cjk = [str(r.get("term")) for r in split if _CJK.search(str(r.get("term") or ""))]
    aliases = english_aliases(cjk, model)
    for row in split:
        phrase = aliases.get(str(row.get("term") or ""))
        if phrase and phrase not in (row.get("variants") or []):
            row.setdefault("variants", [row.get("term")])
            row["variants"].append(phrase)
            row["en"] = phrase
    return rule_merge(split)


def merge(rows: list[dict], cfg: dict | None = None) -> list[dict]:
    """The leads after entity merging. `cfg['entities']['enabled']` defaults to on."""
    cfg = cfg or {}
    block = cfg.get("entities") or {}
    if block.get("enabled", True) is False:
        return rows
    merged = rule_merge(rows)
    if block.get("llm_confirm"):
        from . import backend

        if backend.llm():
            merged = _llm_pass(merged, (cfg.get("judge") or {}).get("model") or "gpt-4.1-mini")
    return merged
