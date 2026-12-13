"""Local HTTP origin checks shared by scientific service routers."""

from urllib.parse import urlsplit

from fastapi import HTTPException


def require_local_request(request):
    host = urlsplit("http://" + request.headers.get("host", ""))
    origin = request.headers.get("origin")
    source = urlsplit(origin) if origin else None
    if host.hostname not in {"localhost", "127.0.0.1", "::1"} or (
        source and (source.scheme != "http" or source.hostname != host.hostname or source.port != host.port)
    ):
        raise HTTPException(403, "Cross-origin requests are not accepted")
