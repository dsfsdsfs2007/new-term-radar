"""Paid sources are optional. A missing key is a skip, not a failed run.

Glasser, AIsa, GoAnyAPI, TikHub and TrustMRR all stay off until their environment
variables are set. Callers match the error text with is_no_key() and either skip the
signal or fall back to a free source. Skip is raised by a feed that should vanish from
the report instead of being recorded as an error.
"""
from __future__ import annotations


class Skip(Exception):
    """This source is off because its key is missing. The run continues."""


_MARKERS = (
    "no key",
    "no aisa key",
    "no glasser",
    "glasser_api_key",
    "aisa_api_key",
    "no goanyapi",
    "goanyapi_api_key",
    "trustmrr_api_key",
    "youtube_api_key",
)


def is_no_key_text(text: str) -> bool:
    folded = (text or "").lower()
    return any(marker in folded for marker in _MARKERS)


def is_no_key(exc: BaseException) -> bool:
    return is_no_key_text(str(exc))


def all_no_key(errors: list[str]) -> bool:
    """True when every error is a missing key and there is at least one."""
    return bool(errors) and all(is_no_key_text(item) for item in errors)


def quiet(exc: BaseException, label: str) -> list[str]:
    """[] when the failure is a missing key, otherwise one short error line."""
    if is_no_key(exc):
        return []
    return [f"{label}: {exc}"]
