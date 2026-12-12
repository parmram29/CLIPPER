"""Videos in a person's Google Drive: look through them, and download one so it can be clipped like any other file.

Not part of upstream. The video is downloaded once, in full, to ``<out>/uploads``, because everything after it (listening, cutting) needs
the whole file on this computer. A download that stops carries on from where it reached, and what arrives is checked against the size
and MD5 checksum Google reports, so a file that was cut short or damaged on the way is never clipped without notice.

Signing in is oauth.py; only ``drive.readonly`` is asked for, so nothing here can change or delete anything in Drive.
"""

from __future__ import annotations

import hashlib
import http.client
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from . import google_http, sources
from .google_http import GoogleHTTPError

API = "https://www.googleapis.com/drive/v3"
LIST_FIELDS = "nextPageToken,files(id,name,mimeType,size,modifiedTime,ownedByMe,shared,videoMediaMetadata(durationMillis,width,height))"
FILE_FIELDS = "id,name,mimeType,size,md5Checksum,modifiedTime,trashed,capabilities/canDownload,videoMediaMetadata(durationMillis,width,height)"
VIDEO_QUERY = "mimeType contains 'video/' and trashed = false"
# The same question without ``contains``, in case Drive refuses it: the video types people really upload.
VIDEO_TYPES = (
    "video/mp4", "video/quicktime", "video/x-matroska", "video/webm", "video/x-msvideo", "video/x-flv", "video/mpeg", "video/mp2t",
    "video/x-ms-wmv", "video/3gpp", "video/x-m4v",
)
FALLBACK_QUERY = "(" + " or ".join(f"mimeType = '{t}'" for t in VIDEO_TYPES) + ") and trashed = false"
PAGE_SIZE = 50
CHUNK = 1 << 20
READ_TIMEOUT = 60
ATTEMPTS = 4  # tries at one download; each carries on from the bytes already saved
SPARE_BYTES = 500_000_000  # room to keep free beyond the video itself: the sound pieces and the clips are written next to it
GOOGLE_APPS = "application/vnd.google-apps."

LogFn = Callable[[str], None]


class DriveError(RuntimeError):
    """Something went wrong with Drive. The message is written for the person, so it is safe to show."""

    def __init__(self, message: str, status: int | None = None, reason: str = ""):
        super().__init__(message)
        self.status = status  # Google's HTTP status, when Google answered
        self.reason = reason  # and its short code for what was wrong, e.g. "invalidQuery"


@dataclass(frozen=True)
class DriveFile:
    id: str
    name: str
    mime_type: str
    size: int | None
    modified: str
    duration: float | None
    width: int | None
    height: int | None
    md5: str = ""
    can_download: bool = True

    def view(self) -> dict[str, Any]:
        """What the app's file list shows: plain data only."""
        return {
            "id": self.id, "name": self.name, "size": self.size, "modified": self.modified[:10],
            "duration": self.duration, "width": self.width, "height": self.height,
        }


def _int(value: Any) -> int | None:
    try:
        number = int(str(value))
    except (TypeError, ValueError):
        return None
    return number if number >= 0 else None


def parse_file(item: Mapping[str, Any]) -> DriveFile:
    video = item.get("videoMediaMetadata") if isinstance(item.get("videoMediaMetadata"), Mapping) else {}
    millis = _int(video.get("durationMillis"))
    caps = item.get("capabilities") if isinstance(item.get("capabilities"), Mapping) else {}
    return DriveFile(
        id=str(item.get("id") or ""),
        name=str(item.get("name") or "video"),
        mime_type=str(item.get("mimeType") or ""),
        size=_int(item.get("size")),
        modified=str(item.get("modifiedTime") or ""),
        duration=millis / 1000 if millis is not None else None,
        width=_int(video.get("width")),
        height=_int(video.get("height")),
        md5=str(item.get("md5Checksum") or "").lower(),
        can_download=bool(caps.get("canDownload", True)),
    )


def quote(text: str) -> str:
    """Text inside a Drive search: a backslash and a single quote each need a backslash in front."""
    return text.replace("\\", "\\\\").replace("'", "\\'")


def _gigabytes(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{size / 1e6:.0f} MB"


_REASONS = {
    "downloadQuotaExceeded": "Google has stopped downloads of this file for now: it has been downloaded too many times. Try again tomorrow, or ask its owner for a copy.",
    "cannotDownloadFile": "The owner of that file has turned off downloading, so CLIPPER can't get it.",
    "cannotDownloadAbusiveFile": "Google has flagged that file, so it can't be downloaded.",
    "insufficientPermissions": "CLIPPER doesn't have permission to read your Drive files. Connect again and leave the Drive permission ticked.",
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": "CLIPPER doesn't have permission to read your Drive files. Connect again and leave the Drive permission ticked.",
    "rateLimitExceeded": "Google says CLIPPER is asking too often. Wait a minute, then try again.",
    "userRateLimitExceeded": "Google says CLIPPER is asking too often. Wait a minute, then try again.",
    "accessNotConfigured": "The Google Drive API is not switched on for your Google Cloud project. In the console open APIs & Services, Library, Google Drive API, and press Enable.",
    "SERVICE_DISABLED": "The Google Drive API is not switched on for your Google Cloud project. In the console open APIs & Services, Library, Google Drive API, and press Enable.",
    "notFound": "Google can't find that file, or your account isn't allowed to see it.",
}


def explain(exc: GoogleHTTPError) -> DriveError:
    status, reason = exc.status, exc.reason
    if reason in _REASONS:
        return DriveError(_REASONS[reason], status, reason)
    if "has not been used in project" in str(exc) or "API has not been" in str(exc):
        return DriveError(_REASONS["accessNotConfigured"], status, "accessNotConfigured")
    if status == 404:
        return DriveError(_REASONS["notFound"], status, "notFound")
    if status == 401:
        return DriveError("Google keeps refusing CLIPPER's sign-in. Connect again.", status, reason)
    if status is not None and status >= 500:
        return DriveError("Google Drive is having trouble right now. Try again in a few minutes.", status, reason)
    if status is None:
        return DriveError(str(exc))
    return DriveError(f"Google Drive refused the request ({status}): {str(exc)[:200]}", status, reason)


class _Retry(Exception):
    """The connection failed part-way. The bytes saved so far are kept and the download carries on from them."""


class Drive:
    """Calls to Drive. ``session`` provides ``token()`` and ``refresh()`` (oauth.GoogleSession)."""

    def __init__(self, session: Any, *, api: str | None = None, sleep: Callable[[float], None] = time.sleep,
                 free_bytes: Callable[[Path], int] | None = None):
        self.session, self.api, self.sleep = session, (api or API).rstrip("/"), sleep
        self.free_bytes = free_bytes or (lambda folder: shutil.disk_usage(folder).free)

    # --- asking about files -----------------------------------------------------------------------------------------------------

    def _get_json(self, path: str, params: Mapping[str, str]) -> dict[str, Any]:
        url = f"{self.api}/{path}?" + urllib.parse.urlencode(params)
        for refreshed in (False, True):
            try:
                return google_http.request_json(url, headers={"Authorization": f"Bearer {self.session.token() if not refreshed else self.session.refresh()}"})
            except GoogleHTTPError as exc:
                if exc.status == 401 and not refreshed:
                    continue  # the token was refused: get a new one and ask once more
                raise explain(exc) from None
        raise DriveError("Google keeps refusing CLIPPER's sign-in. Connect again.")  # pragma: no cover - the loop always returns or raises

    def list_videos(self, search: str = "", page_token: str = "", page_size: int = PAGE_SIZE) -> tuple[list[DriveFile], str]:
        """One page of the person's videos, newest first, and the token for the next page ("" at the end)."""
        words = " ".join(str(search or "").split())[:100]
        extra = f" and name contains '{quote(words)}'" if words else ""

        def ask(base: str) -> dict[str, Any]:
            params = {
                "q": base + extra, "pageSize": str(max(1, min(int(page_size), 200))), "orderBy": "modifiedTime desc", "fields": LIST_FIELDS,
                "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            return self._get_json("files", params)

        try:
            reply = ask(VIDEO_QUERY)
        except DriveError as first:
            if first.status != 400:  # only a refused question is asked again, in the longer form
                raise
            reply = ask(FALLBACK_QUERY)
        files = [parse_file(f) for f in reply.get("files") or [] if isinstance(f, Mapping) and f.get("id")]
        return files, str(reply.get("nextPageToken") or "")

    def get(self, file_id: str) -> DriveFile:
        if not sources.DRIVE_ID.fullmatch(file_id or ""):
            raise DriveError("That Google Drive file id doesn't look right.")
        item = self._get_json(f"files/{urllib.parse.quote(file_id, safe='')}", {"fields": FILE_FIELDS, "supportsAllDrives": "true"})
        if item.get("trashed"):
            raise DriveError("That file is in Drive's bin.")
        return parse_file(item)

    # --- downloading ---------------------------------------------------------------------------------------------------------------

    def download(self, file_id: str, into: str | Path, log: LogFn, meta: DriveFile | None = None) -> Path:
        """Download the file into its own folder under ``into`` and return the path. Does nothing if it is already there and intact."""
        meta = meta or self.get(file_id)
        if not meta.can_download:
            raise DriveError(_REASONS["cannotDownloadFile"])
        if meta.mime_type.startswith(GOOGLE_APPS):
            raise DriveError("That is a Google Docs, Sheets or Slides file, not a video.")
        if not meta.mime_type.startswith("video/") and not sources.has_video_suffix(meta.name):
            raise DriveError(f"'{meta.name}' doesn't look like a video ({meta.mime_type or 'unknown type'}).")

        folder = Path(into) / f"drive-{file_id[:10]}"
        folder.mkdir(parents=True, exist_ok=True)
        final = folder / sources.safe_filename(meta.name)
        part = final.with_name(final.name + ".part")

        if final.is_file() and self._intact(final, meta):
            log(f"Google Drive: '{meta.name}' is already on this computer")
            return final

        have = part.stat().st_size if part.is_file() else 0
        if meta.size is not None and have > meta.size:
            part.unlink()
            have = 0
        need = (meta.size or 0) - have + SPARE_BYTES
        free = self.free_bytes(folder)
        if free < need:
            raise DriveError(f"There isn't room for that video on this computer: it needs about {_gigabytes(need)} and {_gigabytes(free)} is free.")

        size_text = f" ({_gigabytes(meta.size)})" if meta.size else ""
        log(f'Google Drive: downloading "{meta.name}"{size_text}...')
        if have:
            log(f"Google Drive: resuming at {int(100 * have / meta.size)}%" if meta.size else "Google Drive: resuming")

        refreshed = False
        restarts = 0
        failures = 0
        while True:
            try:
                have = self._stream(file_id, part, have, meta, log)
                break
            except _Retry as why:
                have = part.stat().st_size if part.is_file() else 0
                reason = str(why)
                if reason == "done":  # asked for bytes past the end because it was all there already
                    break
                if reason == "refresh" and not refreshed:
                    refreshed = True
                    self.session.refresh()
                    continue
                if reason == "range" and restarts < 2:  # Google's answer did not fit what was asked for: start the file again
                    restarts += 1
                    part.unlink(missing_ok=True)
                    have = 0
                    continue
                failures += 1
                if failures >= ATTEMPTS:
                    where = f" at {int(100 * have / meta.size)}%" if meta.size else ""
                    raise DriveError(f"The connection to Google dropped{where}. Run it again to carry on from there.") from None
                self.sleep(2 ** failures)

        if meta.md5 and self._md5(part) != meta.md5:
            part.unlink(missing_ok=True)
            raise DriveError("What arrived doesn't match Google's checksum for the file, so it was thrown away. Run it again.")
        if meta.size is not None and have != meta.size:
            if have > meta.size:  # more arrived than Google says the file holds: what is here can't be trusted
                part.unlink(missing_ok=True)
                raise DriveError("More bytes arrived than Google says the video holds, so it was thrown away. Run it again.")
            raise DriveError("The video arrived incomplete. Run it again to carry on from there.")
        os.replace(part, final)
        log(f"Google Drive: downloaded to {final}")
        return final

    @staticmethod
    def _md5(path: Path) -> str:
        digest = hashlib.md5(usedforsecurity=False)  # Google reports MD5; it checks the download for damage and defends against nothing
        with open(path, "rb") as source:
            for block in iter(lambda: source.read(CHUNK), b""):
                digest.update(block)
        return digest.hexdigest()

    def _intact(self, path: Path, meta: DriveFile) -> bool:
        if meta.size is not None and path.stat().st_size != meta.size:
            return False
        return not meta.md5 or self._md5(path) == meta.md5

    def _stream(self, file_id: str, part: Path, have: int, meta: DriveFile, log: LogFn) -> int:
        """Fetch the bytes from ``have`` on, appending to ``part``. Returns the size on disk when the stream ends."""
        url = f"{self.api}/files/{urllib.parse.quote(file_id, safe='')}?" + urllib.parse.urlencode({"alt": "media", "supportsAllDrives": "true"})
        headers = {"Authorization": f"Bearer {self.session.token()}"}
        if have:
            headers["Range"] = f"bytes={have}-"
        request = urllib.request.Request(url, headers=headers)
        try:
            response = google_http.opener(follow_redirects=True).open(request, timeout=READ_TIMEOUT)
        except urllib.error.HTTPError as exc:
            self._raise_for(exc, have, meta, part)
            raise  # pragma: no cover - _raise_for always raises
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
            raise _Retry("connection") from None

        with response:
            status = getattr(response, "status", 200)
            if have and status == 206:
                start = _content_range_start(response.headers.get("Content-Range", ""))
                if start != have:
                    raise _Retry("range")  # not where it was asked to start: begin again from nothing
                mode = "ab"
            else:
                have, mode = 0, "wb"  # asked from the start, or the server ignored the range and is sending everything
            if mode == "wb" and part.exists():
                part.unlink()
            last_logged, last_time = -1, time.monotonic()
            try:
                with open(part, mode) as out:
                    while True:
                        block = response.read(CHUNK)
                        if not block:
                            break
                        out.write(block)
                        have += len(block)
                        if meta.size:
                            percent = int(100 * have / meta.size)
                            if percent >= last_logged + 5 or time.monotonic() - last_time > 10:
                                log(f"Google Drive: {percent}% ({_gigabytes(have)} of {_gigabytes(meta.size)})")
                                last_logged, last_time = percent, time.monotonic()
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException):
                raise _Retry("connection") from None
        size_now = part.stat().st_size if part.is_file() else 0
        if meta.size is not None and size_now < meta.size:
            raise _Retry("short")  # the connection closed early
        return size_now

    def _raise_for(self, exc: urllib.error.HTTPError, have: int, meta: DriveFile, part: Path) -> None:
        """Turn Google's answer to a download request into a retry or a plain-words error."""
        if exc.code == 401:
            raise _Retry("refresh") from None
        if exc.code == 416:  # the range starts at or past the end
            if meta.size is not None and have == meta.size:
                raise _Retry("done") from None
            part.unlink(missing_ok=True)
            raise _Retry("range") from None
        if exc.code >= 500 or exc.code == 429:
            raise _Retry("busy") from None
        if 300 <= exc.code < 400:
            raise DriveError("Google sent the download to somewhere CLIPPER does not follow, so it was stopped for safety.") from None
        parsed = google_http.json_body(exc.read(google_http.MAX_JSON_BYTES)) if exc.fp is not None else {}
        reason, message = google_http.error_from(exc.code, parsed)
        raise explain(GoogleHTTPError(message or f"Google answered {exc.code}.", exc.code, reason)) from None


def _content_range_start(header: str) -> int | None:
    """``bytes 1000-1999/5000`` -> 1000."""
    try:
        return int(header.split()[1].split("-")[0])
    except (IndexError, ValueError):
        return None


def fetch_to_uploads(file_id: str, uploads: str | Path, log: LogFn, env: Mapping[str, str] | None = None) -> tuple[Path, DriveFile]:
    """Everything a run needs to turn ``drive:<id>`` into a file: sign in from the saved token, download, return the path."""
    from . import oauth

    store = oauth.TokenStore(oauth.default_store_path(env))
    client = oauth.load_client(env)
    drive = Drive(oauth.GoogleSession(client, store))
    meta = drive.get(file_id)
    return drive.download(file_id, uploads, log, meta), meta
