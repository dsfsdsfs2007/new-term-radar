"""Mail a report (Markdown) through Resend. Optional.

Environment: RESEND_API_KEY, EMAIL_FROM (an address on a domain you verified in Resend),
RADAR_EMAIL_TO (comma-separated for several). Without RADAR_EMAIL_TO it says so and does
nothing: a missing recipient must not fail the run that produced the report.
Needs the `markdown` package (pip install markdown).
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

from . import UA

# Inline styles: Gmail drops a <style> block that sits outside <head>, which leaves
# tables unbordered with centred headers. Every tag carries its own.
FONT = "-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif"
INLINE = {
    "h2": "font-size:18px;margin:0 0 12px;color:#1f2328",
    "h3": "font-size:15px;margin:24px 0 8px;color:#1f2328",
    "p": "margin:8px 0",
    "table": "border-collapse:collapse;margin:8px 0;width:100%",
    "th": "border:1px solid #d0d7de;padding:6px 10px;font-size:13px;background:#f6f8fa;text-align:left;white-space:nowrap",
    "td": "border:1px solid #d0d7de;padding:6px 10px;font-size:13px;vertical-align:top",
    "ul": "padding-left:0;margin:8px 0;list-style:none",
    "li": "margin:0 0 10px;padding:8px 12px;border-left:3px solid #d0d7de;background:#f6f8fa;font-size:13px",
    "a": "color:#0969da",
}
TAG = re.compile(r"<(" + "|".join(INLINE) + r")(\s[^>]*)?>")
_ADDRESS = re.compile(r"^[^@\s<>\"']+@[^@\s<>\"']+\.[a-z]{2,}$", re.I)


def _inline(m: re.Match) -> str:
    attrs = m.group(2) or ""
    if m.group(1) == "td" and 'style="text-align' in attrs:   # markdown's own column alignment
        return f"<td{attrs}>"
    return f'<{m.group(1)} style="{INLINE[m.group(1)]}"{attrs}>'


def html(md_text: str) -> str:
    import markdown
    body = TAG.sub(_inline, markdown.markdown(md_text, extensions=["tables"]))
    return f'<div style="font:14px/1.6 {FONT};color:#1f2328;max-width:900px">{body}</div>'


def recipients(raw: str) -> list[str]:
    """RADAR_EMAIL_TO as people type it: commas (also full-width), semicolons or spaces
    between addresses; quotes and angle brackets around them are dropped."""
    parts = re.split(r"[,，;；\s]+", raw.strip().strip("\"'"))
    return [p.strip("\"'<>") for p in parts if p.strip("\"'<>")]


def _post_json(url: str, payload: dict, headers: dict | None = None) -> str:
    body = json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(url, data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": UA, **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=20) as res:
            return f"sent ({res.status})"
    except urllib.error.HTTPError as exc:
        return f"failed HTTP {exc.code}"
    except OSError as exc:
        return f"failed {type(exc).__name__}"


def _alert_text(subject: str, alerts: list[dict]) -> str:
    lines = [subject, ""]
    for item in alerts[:8]:
        score = f"{item['score']:.2f}" if isinstance(item.get("score"), (int, float)) else item.get("why") or ""
        where = ", ".join(item.get("families") or [])
        ideas = "; ".join(item.get("suggestions") or [])
        lines.append(f"- {item.get('term')}  {score}  {where}")
        if ideas:
            lines.append(f"  {ideas}")
    return "\n".join(lines)[:3500]


def push(subject: str, alerts: list[dict] | None = None) -> str:
    """Push strong signals to Telegram and/or Feishu. Quiet when nothing is configured.

    Telegram: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID. Feishu: FEISHU_WEBHOOK_URL
    (a custom bot webhook). A failed post is reported and does not raise.
    """
    alerts = alerts or []
    if not alerts:
        return ""
    notes = []
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if token and chat:
        url = f"https://api.telegram.org/bot{token}/sendMessage"
        notes.append("telegram " + _post_json(url, {"chat_id": chat, "text": _alert_text(subject, alerts)}))
    elif token or chat:
        notes.append("telegram skipped: set both TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
    hook = os.environ.get("FEISHU_WEBHOOK_URL", "").strip()
    if hook:
        notes.append("feishu " + _post_json(hook, {"msg_type": "text", "content": {"text": _alert_text(subject, alerts)}}))
    return "; ".join(notes)


def send(subject: str, md_text: str) -> str:
    to = recipients(os.environ.get("RADAR_EMAIL_TO", ""))
    if not to:
        return "mail skipped: RADAR_EMAIL_TO not set"
    bad = [i + 1 for i, a in enumerate(to) if not _ADDRESS.match(a)]
    if bad:   # the address itself stays out of the log
        raise SystemExit(f"RADAR_EMAIL_TO: {len(to)} address(es), number {bad} is not an email address")
    missing = [k for k in ("RESEND_API_KEY", "EMAIL_FROM") if not os.environ.get(k)]
    if missing:
        raise SystemExit(f"mail requires {', '.join(missing)}")
    body = json.dumps({"from": os.environ["EMAIL_FROM"], "to": to, "subject": subject, "html": html(md_text)}).encode()
    # Resend sits behind Cloudflare, which answers Python's default User-Agent with 403 "error code: 1010".
    req = urllib.request.Request("https://api.resend.com/emails", data=body, method="POST", headers={
        "Authorization": f"Bearer {os.environ['RESEND_API_KEY']}", "Content-Type": "application/json", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as res:
            return f"mail sent ({res.status})"
    except urllib.error.HTTPError as exc:
        raise SystemExit(f"Resend {exc.code}: {exc.read().decode('utf-8', 'replace')[:300]}") from exc
