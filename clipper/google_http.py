"""The few HTTP calls CLIPPER makes to Google, with the care a sign-in token needs.

Not part of upstream. Two rules, both enforced here rather than left to each caller:

* Only https addresses (and ``http`` on this computer's own loopback, which is where the tests and the sign-in redirect live).
* A redirect never carries the sign-in token to another host. Python's own redirect handling copies every header, the token included,
  to wherever the redirect points. Here the token is dropped unless the redirect stays on the same host, and a redirect to a host
  that isn't Google's is refused.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Mapping, NamedTuple

TIMEOUT = 30
MAX_JSON_BYTES = 2_000_000
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# Where Google may legitimately send a download to (the file itself is often served from a different host than the API).
REDIRECT_DOMAINS = ["googleapis.com", "googleusercontent.com", "google.com"]


class GoogleHTTPError(RuntimeError):
    """A call to Google failed. The message is written for the person, so it is safe to show."""

    def __init__(self, message: str, status: int | None = None, reason: str = ""):
        super().__init__(message)
        self.status = status
        self.reason = reason  # Google's own short code, e.g. "invalid_grant" or "downloadQuotaExceeded"


def check_url(url: str) -> str:
    parts = urllib.parse.urlparse(url)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" and host:
        return url
    if parts.scheme == "http" and host in LOOPBACK_HOSTS:
        return url
    raise GoogleHTTPError("CLIPPER will only talk to Google over https.")


def _host_allowed(host: str) -> bool:
    host = host.lower()
    return any(host == d or host.endswith("." + d) for d in REDIRECT_DOMAINS)


def check_google_url(url: str) -> str:
    """``check_url``, and the host has to be Google's too (this computer's own address is allowed: that is where the tests' stand-in is).
    For an address Google hands back, such as where a resumable upload goes on, before the token is sent to it."""
    check_url(url)
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host not in LOOPBACK_HOSTS and not _host_allowed(host):
        raise GoogleHTTPError("Google sent CLIPPER to an address that isn't Google's, so CLIPPER stopped.")
    return url


class SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Follow a redirect only to Google (or to the same host), and never hand the token to a different host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - urllib API
        target = urllib.parse.urlparse(newurl)
        origin = urllib.parse.urlparse(req.full_url)
        same_host = target.netloc.lower() == origin.netloc.lower()
        try:
            check_url(newurl)
        except GoogleHTTPError:
            raise urllib.error.HTTPError(req.full_url, code, "redirected somewhere that is not https", headers, fp) from None
        if not same_host and not _host_allowed(target.hostname or ""):
            raise urllib.error.HTTPError(req.full_url, code, "redirected to a host that is not Google's", headers, fp)
        new = super().redirect_request(req, fp, code, msg, headers, newurl)
        if new is not None and not same_host:
            for name in [h for h in new.headers if h.lower() == "authorization"]:
                del new.headers[name]
            for name in [h for h in new.unredirected_hdrs if h.lower() == "authorization"]:
                del new.unredirected_hdrs[name]
        return new


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 - urllib API
        raise urllib.error.HTTPError(req.full_url, code, "unexpected redirect", headers, fp)


def opener(follow_redirects: bool) -> urllib.request.OpenerDirector:
    return urllib.request.build_opener(SafeRedirect() if follow_redirects else _NoRedirect())


def json_body(raw: bytes) -> dict[str, Any]:
    try:
        data = json.loads(raw.decode("utf-8") or "{}")
    except (ValueError, UnicodeDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def error_from(status: int, body: Mapping[str, Any]) -> tuple[str, str]:
    """``(Google's short code, its message)`` from either shape of error body Google sends."""
    err = body.get("error")
    if isinstance(err, Mapping):  # the Drive API: {"error": {"code": 403, "message": "...", "errors": [{"reason": "..."}]}}
        reasons = err.get("errors") if isinstance(err.get("errors"), list) else []
        reason = str((reasons[0] or {}).get("reason") or "") if reasons and isinstance(reasons[0], Mapping) else ""
        return reason or str(err.get("status") or ""), str(err.get("message") or "")
    # the sign-in endpoints: {"error": "invalid_grant", "error_description": "..."}
    return str(err or ""), str(body.get("error_description") or "")


def request_json(
    url: str, *, data: Mapping[str, str] | None = None, headers: Mapping[str, str] | None = None, timeout: float = TIMEOUT, follow: bool = False
) -> dict[str, Any]:
    """GET (or, with ``data``, POST a form) and read the JSON answer. Raises ``GoogleHTTPError`` with Google's own reason attached."""
    check_url(url)
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, headers={"Accept": "application/json", **(headers or {})})
    if body is not None:
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with opener(follow).open(request, timeout=timeout) as response:
            return json_body(response.read(MAX_JSON_BYTES))
    except urllib.error.HTTPError as exc:
        parsed = json_body(exc.read(MAX_JSON_BYTES)) if exc.fp is not None else {}
        reason, message = error_from(exc.code, parsed)
        raise GoogleHTTPError(message or f"Google answered {exc.code}.", exc.code, reason) from None
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise GoogleHTTPError("Could not reach Google. Check the internet connection and try again.") from exc


class Reply(NamedTuple):
    status: int
    headers: dict[str, str]  # names in lower case
    body: bytes


def send(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = TIMEOUT,
    max_body: int = MAX_JSON_BYTES,
) -> Reply:
    """One call to Google, whatever the answer: a 308 ("keep going") or an error comes back as a ``Reply`` for the caller to read, because
    a resumable upload has to look at the status and headers of each one. Only a failure to reach Google raises (``GoogleHTTPError`` with
    no status). Never follows a redirect, so the token in ``headers`` cannot be handed to another host."""
    check_url(url)
    request = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    try:
        with opener(False).open(request, timeout=timeout) as response:
            return Reply(response.status, {k.lower(): v for k, v in response.headers.items()}, response.read(max_body))
    except urllib.error.HTTPError as exc:  # 308 and every error status end up here
        body = exc.read(max_body) if exc.fp is not None else b""
        return Reply(exc.code, {k.lower(): v for k, v in exc.headers.items()}, body)
    except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as exc:
        raise GoogleHTTPError("Could not reach Google. Check the internet connection and try again.") from exc
