"""Browser links from a configured origin; never derive them from caller headers."""

from __future__ import annotations

import os
from urllib.parse import urlsplit


def resolve_public_origin(value=None):
    value = os.environ.get("STUDYUI_KERNEL_URL", "") if value is None else value
    if not value:
        return ""
    error = "WebUI origin must be HTTP(S) without credentials, path, query or fragment"
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except (TypeError, ValueError) as exc:
        raise ValueError(error) from exc
    if (
        any(char.isspace() for char in value)
        or parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or port == 0
    ):
        raise ValueError(error)
    return f"{parsed.scheme}://{parsed.netloc}"


def browser_url(path, *, public_origin=None):
    return resolve_public_origin(public_origin) + path
