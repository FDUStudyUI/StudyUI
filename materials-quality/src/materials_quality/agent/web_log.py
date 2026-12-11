"""Public URL and log formatting for the WebUI launcher."""

import re
from urllib.parse import urlsplit


def parse_ready_url(line: str) -> str | None:
    marker = "dsh web:"
    if not line.startswith(marker):
        return None
    url = line[len(marker) :].strip()
    return url or None


def redact_token(url: str) -> str:
    """Hide the launch token before printing or logging a ready URL."""
    parts = urlsplit(url)
    if not parts.query:
        return url
    pairs = []
    for pair in parts.query.split("&"):
        key, sep, _value = pair.partition("=")
        pairs.append("token=***" if key == "token" and sep else pair)
    return parts._replace(query="&".join(pairs)).geturl()


def redact_line(line: str) -> str:
    """Mask any launch token embedded in a whole stdout/log line."""
    return re.sub(r"(token=)[^&\s\"']+", r"\1***", line)
