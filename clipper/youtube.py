"""YouTube Shorts: the post for a clip, and publishing it to the person's own YouTube channel.

Not part of upstream. Two separate jobs:

* ``shorts_post`` turns the copy CLIPPER already wrote for a clip into what YouTube's upload form asks for: a title, a description with
  the hashtags in it, and tags. Each is cut to the limits in Google's published YouTube Data API description (``snippet.title`` 100
  characters, ``snippet.description`` 5,000, ``snippet.tags`` 500 in all, and no ``<`` or ``>`` in the title or description). Google's
  description of the API has no field that makes a video a Short (it only mentions Shorts for thumbnails), so whether YouTube shows it
  as one is YouTube's own decision about the video. Every clip CLIPPER makes is vertical and 58 to 120 seconds; AutoClip's table of
  platform limits (MIT, checked December 2026) gives up to three minutes for Shorts. YouTube's own help pages were not reachable when
  this was written, so that length is not confirmed against them.

* ``Uploader`` sends a finished clip with the API's *resumable* upload: one call that starts it and gives back an address, then the video
  in pieces. A piece that fails is asked about ("how much do you have?") and sent again from there, so a dropped connection costs one
  piece and not the whole video. Signing in is oauth.py (the ``youtube.upload`` permission).

Safeguards, because CLIPPER cannot take back a post to somebody's channel:

* Nothing is uploaded unless the person asks for that clip by name (``clipper youtube upload``, or the app's Publish button). No other
  part of CLIPPER imports this module's uploader.
* The privacy setting is always sent. Google's description says a video uploaded without one is public, so leaving it out is not an
  option; CLIPPER's default is private, and public takes a separate, explicit confirmation from whoever calls this.
* A clip that was uploaded is recorded (``youtube/clip_NNN.json`` in its session) and is not uploaded again unless asked.
* The token is only ever sent to Google's own hosts: the address the upload continues at is checked before it is used, and no redirect
  is followed (google_http.py).
* The privacy YouTube reports back is what is recorded and shown, not the one that was asked for.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
import unicodedata
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from . import google_http
from .google_http import GoogleHTTPError
from .oauth import GoogleAuthError

# From the discovery document Google publishes for the API (the ``resumable`` upload path of ``videos.insert``).
UPLOAD_URL = "https://www.googleapis.com/resumable/upload/youtube/v3/videos"
WATCH_URL = "https://www.youtube.com/watch?v="  # the address that opens any video; /shorts/<id> is not promised to work for one YouTube does not call a Short
STUDIO_URL = "https://studio.youtube.com/video/{}/edit"

# Limits, all from the same description of the API. Lengths are counted in UTF-16 units (see ``_units``).
TITLE_MAX = 100
DESCRIPTION_MAX = 5000
TAGS_MAX = 500  # all the tags together, with the separators and quotation marks that are counted too
TAG_MAX = 100

PRIVACY = ("private", "unlisted", "public")
DEFAULT_PRIVACY = "private"

CHUNK = 8 * 1024 * 1024
CHUNK_UNIT = 256 * 1024  # Google asks for every piece but the last to be a whole multiple of this
UPLOAD_TIMEOUT = 300  # seconds for one piece to go out (a socket's timeout covers the whole send): slow home upload speeds are real
RETRIES = 8  # failed tries in a row before giving up; the wait doubles from a second up to a minute
RETRY_STATUSES = frozenset({500, 502, 503, 504})
RECORD_DIRNAME = "youtube"

LogFn = Callable[[str], None]
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{6,20}")
_RANGE = re.compile(r"bytes=0-(\d+)")


class YouTubeError(RuntimeError):
    """Something went wrong publishing to YouTube. The message is written for the person, so it is safe to show."""

    def __init__(self, message: str, status: int | None = None, reason: str = "", *, signed_out: bool = False):
        super().__init__(message)
        self.status = status  # Google's HTTP status, when Google answered
        self.reason = reason  # and its short code for what was wrong, e.g. "quotaExceeded"
        self.signed_out = signed_out  # the saved sign-in is no good any more: connect again


class _Transient(Exception):
    """A try that failed in a way that is worth trying again (no answer, or a server error)."""


# --- the post: what YouTube's upload form asks for ---------------------------------------------------------------------------------------


def _units(text: str) -> int:
    """Length in UTF-16 code units. Google does not say how it counts "characters", and this is the largest of the usual ways (an emoji
    is two units but one code point), so a text that fits here fits however it is counted there."""
    return len(text.encode("utf-16-le")) // 2


def _cut(text: str, limit: int) -> str:
    if _units(text) <= limit:
        return text
    kept, used = [], 0
    for char in text:
        step = 2 if ord(char) > 0xFFFF else 1
        if used + step > limit:
            break
        kept.append(char)
        used += step
    return "".join(kept).rstrip()


_ANGLES = str.maketrans({"<": " ", ">": " "})


def _plain(text: str) -> str:
    """Without ``<`` and ``>`` (the API refuses both in a title or description) and without control characters, newlines aside."""
    return "".join(c for c in text.translate(_ANGLES) if c == "\n" or unicodedata.category(c) != "Cc")


def clean_line(text: object) -> str:
    """One line of text: whitespace (newlines too) collapsed to single spaces, nothing the API refuses."""
    return " ".join(_plain(str(text if text is not None else "")).split())


def clean_description(text: object) -> str:
    """Text that may have line breaks: lines tidied, at most one empty line in a row, none at either end, cut to the limit."""
    raw = str(text if text is not None else "").replace("\r\n", "\n").replace("\r", "\n")
    lines: list[str] = []
    for line in _plain(raw).split("\n"):
        line = " ".join(line.split())
        if line or (lines and lines[-1]):
            lines.append(line)
    return _cut("\n".join(lines).strip(), DESCRIPTION_MAX)


def clean_tags(candidates: Sequence[object], limit: int = TAGS_MAX) -> list[str]:
    """The tags YouTube will keep, in order of importance, within the budget.

    Google's description of ``snippet.tags``: a tag may contain spaces; the total is at most 500 characters, checked before filtering, with
    one for each separator between tags and two more for a tag that has a space in it (it counts as wrapped in quotation marks); tags
    longer than 100 characters, single-character ASCII or Latin-1 tags, and duplicates are dropped without an error. Those are left out
    here, so what is counted is what is kept.
    """
    kept: list[str] = []
    seen: set[str] = set()
    used = 0
    for raw in candidates:
        tag = clean_line(raw).lstrip("#").strip()
        key = tag.casefold()
        if not tag or key in seen or _units(tag) > TAG_MAX or (len(tag) == 1 and ord(tag) <= 0xFF):
            continue
        cost = _units(tag) + (2 if " " in tag else 0) + (1 if kept else 0)
        if used + cost > limit:
            continue  # a shorter one further down may still fit
        kept.append(tag)
        seen.add(key)
        used += cost
    return kept


def _items(value: Any) -> list[Any]:
    if isinstance(value, str):
        return [value]
    return list(value) if isinstance(value, (list, tuple)) else []


def check_privacy(value: object) -> str:
    text = str(value if value is not None else "").strip().lower()
    if text not in PRIVACY:
        raise YouTubeError("Privacy has to be private, unlisted or public.")
    return text


@dataclass(frozen=True)
class ShortsPost:
    title: str
    description: str
    tags: tuple[str, ...]

    def view(self) -> dict[str, Any]:
        """For the app and the per-clip notes: plain data only."""
        return {"title": self.title, "description": self.description, "tags": list(self.tags)}

    def metadata(self, privacy: str) -> dict[str, Any]:
        """The body of the call that starts the upload. ``privacyStatus`` is always in it: left out, Google makes the video public."""
        snippet: dict[str, Any] = {"title": self.title, "description": self.description}
        if self.tags:
            snippet["tags"] = list(self.tags)
        return {"snippet": snippet, "status": {"privacyStatus": check_privacy(privacy)}}


def shorts_post(copy: Mapping[str, Any] | None, highlight: Mapping[str, Any] | None = None, index: int = 0) -> ShortsPost:
    """The title, description and tags for one clip, from its post copy (social.py) and, where there is none yet, from the clip's own text.

    The hashtags go at the end of the description (YouTube reads them from the title or description), and ``#Shorts`` is not added: nothing
    in Google's API description asks for it, and a tag that is not about the video is not wanted. The search keywords become tags first.
    """
    copy, highlight = copy or {}, highlight or {}
    title = _cut(clean_line(copy.get("title") or highlight.get("title")), TITLE_MAX) or f"Clip {index + 1}"
    caption = clean_line(copy.get("caption") or highlight.get("description"))
    hashtags = [clean_line(h).lstrip("#").replace(" ", "") for h in _items(copy.get("hashtags"))]
    hashtags = [h for h in hashtags if h]
    line = " ".join(f"#{h}" for h in hashtags)
    description = clean_description("\n\n".join(part for part in (caption, line) if part))
    tags = clean_tags([*_items(copy.get("keywords")), *hashtags])
    return ShortsPost(title, description, tuple(tags))


# --- the clip and what was done with it --------------------------------------------------------------------------------------------------


def clip_file(session_dir: str | Path, index: int) -> Path:
    return Path(session_dir) / "clips" / f"clip_{index:03d}" / "master.mp4"


def clip_post(session_dir: str | Path, index: int) -> ShortsPost:
    """The post for clip ``index`` (counting from 0) of a session."""
    from .review import load_session_data
    from .social import load_social

    highlights = load_session_data(session_dir).get("highlights") or []
    highlight = highlights[index] if 0 <= index < len(highlights) and isinstance(highlights[index], Mapping) else {}
    return shorts_post(load_social(session_dir, index), highlight, index)


@dataclass(frozen=True)
class Upload:
    video_id: str
    privacy: str  # what YouTube says the video is, which is not always what was asked for
    title: str
    uploaded_at: str

    @property
    def url(self) -> str:
        return WATCH_URL + self.video_id

    @property
    def studio_url(self) -> str:
        return STUDIO_URL.format(self.video_id)

    def record(self) -> dict[str, str]:
        return {
            "video_id": self.video_id, "privacy": self.privacy, "title": self.title, "uploaded_at": self.uploaded_at,
            "url": self.url, "studio_url": self.studio_url,
        }


def record_path(session_dir: str | Path, index: int) -> Path:
    return Path(session_dir) / RECORD_DIRNAME / f"clip_{index:03d}.json"


def load_record(session_dir: str | Path, index: int) -> dict[str, Any] | None:
    """What was uploaded for this clip before, or None. A record that doesn't look right counts as none: it is only a safeguard."""
    try:
        data = json.loads(record_path(session_dir, index).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    video_id = str(data.get("video_id") or "") if isinstance(data, dict) else ""
    if not _VIDEO_ID.fullmatch(video_id):
        return None
    return {  # the links are made again from the id, never taken from the file: they end up on a page
        "video_id": video_id, "privacy": str(data.get("privacy")) if data.get("privacy") in PRIVACY else "", "title": str(data.get("title") or ""),
        "uploaded_at": str(data.get("uploaded_at") or ""), "url": WATCH_URL + video_id, "studio_url": STUDIO_URL.format(video_id),
    }


def save_record(session_dir: str | Path, index: int, upload: Upload) -> Path:
    path = record_path(session_dir, index)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".record-")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as out:
            json.dump(upload.record(), out, indent=2, ensure_ascii=False)
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return path


# --- what Google says when it refuses ----------------------------------------------------------------------------------------------------

_PERMISSION = "CLIPPER doesn't have permission to upload to this YouTube channel. Connect YouTube again and leave the upload permission ticked."
_NOT_SWITCHED_ON = (
    "The YouTube Data API is not switched on for your Google Cloud project. In the console open APIs & Services, Library, "
    "YouTube Data API v3, and press Enable."
)
_REASONS = {
    "accessNotConfigured": _NOT_SWITCHED_ON,
    "SERVICE_DISABLED": _NOT_SWITCHED_ON,
    "quotaExceeded": "YouTube says the upload limit of your Google Cloud project has been used up for now (the default is 100 uploads a day). Try again later.",
    "rateLimitExceeded": "Google says CLIPPER is asking too often. Wait a minute, then try again.",
    "userRateLimitExceeded": "Google says CLIPPER is asking too often. Wait a minute, then try again.",
    "uploadLimitExceeded": "YouTube says this channel has reached the number of videos it may upload for now. Try again later.",
    "youtubeSignupRequired": "This Google account has no YouTube channel yet. Create one on youtube.com (your picture, then Create a channel), then try again.",
    "insufficientPermissions": _PERMISSION,
    "ACCESS_TOKEN_SCOPE_INSUFFICIENT": _PERMISSION,
    "forbidden": _PERMISSION,
}


def explain(status: int | None, body: Mapping[str, Any]) -> YouTubeError:
    reason, message = google_http.error_from(status or 0, body)
    if reason in _REASONS:
        return YouTubeError(_REASONS[reason], status, reason, signed_out=reason in ("insufficientPermissions", "ACCESS_TOKEN_SCOPE_INSUFFICIENT"))
    if "has not been used in project" in message or "API has not been" in message:
        return YouTubeError(_NOT_SWITCHED_ON, status, "accessNotConfigured")
    if status == 401:
        return YouTubeError("YouTube no longer accepts CLIPPER's sign-in. Connect YouTube again.", status, reason, signed_out=True)
    if reason.startswith("invalid") or status == 400:
        return YouTubeError(f"YouTube didn't accept the video or its details: {message[:200] or 'no reason given'}", status, reason)
    if status is not None and status >= 500:
        return YouTubeError("YouTube is having trouble right now. Try again in a few minutes.", status, reason)
    return YouTubeError(f"YouTube refused the upload ({status}): {message[:200] or 'no reason given'}", status, reason)


# --- uploading ---------------------------------------------------------------------------------------------------------------------------


def _backoff(failures: int) -> float:
    return min(60.0, 2.0 ** (failures - 1))


def _received(header: str | None, size: int) -> int:
    """How many bytes YouTube holds, from the ``Range`` of a 308 ("bytes=0-42" is the first 43). No header means none yet."""
    if not header:
        return 0
    match = _RANGE.fullmatch(header.strip())
    if not match:
        raise YouTubeError(f"YouTube answered in a way CLIPPER doesn't understand (Range: {header.strip()[:40]}). Try again.")
    return min(int(match.group(1)) + 1, size)


def _human(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{size / 1e6:.0f} MB"


class Uploader:
    """Sends one finished clip to YouTube. ``session`` provides ``token()`` and ``refresh()`` (oauth.GoogleSession)."""

    def __init__(
        self, session: Any, *, url: str | None = None, chunk: int | None = None, sleep: Callable[[float], None] = time.sleep, timeout: float = UPLOAD_TIMEOUT
    ):
        chunk = chunk or CHUNK  # looked up now, not when this file was read, so a test can make the pieces small
        if chunk <= 0 or chunk % CHUNK_UNIT:
            raise ValueError("The size of a piece has to be a multiple of 256 KiB.")
        self.session, self.chunk, self.sleep, self.timeout = session, chunk, sleep, timeout
        self.url = google_http.check_url(url or UPLOAD_URL)

    def upload(
        self, video: str | Path, post: ShortsPost, *, privacy: str = DEFAULT_PRIVACY, notify: bool = False, log: LogFn = lambda message: None
    ) -> Upload:
        """Send ``video`` with ``post``. ``notify`` tells the channel's subscribers about it (off unless asked for: it cannot be undone)."""
        privacy = check_privacy(privacy)
        path = Path(video)
        try:
            size = path.stat().st_size
        except OSError:
            raise YouTubeError("CLIPPER can't read that clip's video file. Make the clip first.") from None
        if size <= 0:
            raise YouTubeError("That clip's video file is empty.")
        log(f'YouTube: uploading "{post.title}" ({_human(size)}) as {privacy}...')
        try:
            location = self._start(post, privacy, size, notify)
            result = self._send_all(path, location, size, log)
        except GoogleAuthError as exc:
            raise YouTubeError(str(exc), signed_out=exc.signed_out) from None
        data = google_http.json_body(result.body)
        video_id = str(data.get("id") or "")
        if not _VIDEO_ID.fullmatch(video_id):
            raise YouTubeError("YouTube said the upload was done but didn't say which video it is. Look in YouTube Studio.")
        status = data.get("status") if isinstance(data.get("status"), Mapping) else {}
        actual = str(status.get("privacyStatus") or "").lower()
        upload = Upload(video_id, actual if actual in PRIVACY else privacy, post.title, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        log(f"YouTube: uploaded {upload.url}")
        return upload

    # -- one call, with the sign-in -------------------------------------------------------------------------------------------------

    def _call(self, url: str, *, method: str, data: bytes, headers: Mapping[str, str]) -> google_http.Reply | None:
        """One call with the token (a 401 gets a new token and one more try). ``None`` means Google could not be reached."""
        for refreshed in (False, True):
            token = self.session.refresh() if refreshed else self.session.token()
            try:
                reply = google_http.send(url, method=method, data=data, headers={**headers, "Authorization": f"Bearer {token}"}, timeout=self.timeout)
            except GoogleHTTPError:
                return None
            if reply.status != 401 or refreshed:
                return reply
        raise AssertionError("unreachable")  # pragma: no cover - the loop always returns

    # -- starting -------------------------------------------------------------------------------------------------------------------

    def _start(self, post: ShortsPost, privacy: str, size: int, notify: bool) -> str:
        """Ask YouTube for an upload and get the address its pieces go to. Nothing exists on the channel yet, so this is safe to repeat."""
        query = urllib.parse.urlencode({"uploadType": "resumable", "part": "snippet,status", "notifySubscribers": "true" if notify else "false"})
        body = json.dumps(post.metadata(privacy), ensure_ascii=False).encode("utf-8")
        headers = {
            "Content-Type": "application/json; charset=UTF-8",
            "Accept": "application/json",
            "X-Upload-Content-Length": str(size),
            "X-Upload-Content-Type": "video/mp4",
        }
        failures = 0
        while True:
            reply = self._call(f"{self.url}?{query}", method="POST", data=body, headers=headers)
            if reply is not None and reply.status == 200:
                location = reply.headers.get("location", "")
                if not location:
                    raise YouTubeError("YouTube didn't say where to send the video. Try again.")
                try:
                    return google_http.check_google_url(location)  # the token goes to this address next: it has to be Google's
                except GoogleHTTPError as exc:
                    raise YouTubeError(str(exc)) from None
            if reply is not None and reply.status not in RETRY_STATUSES:
                raise explain(reply.status, google_http.json_body(reply.body))
            failures += 1
            if failures > RETRIES:
                raise YouTubeError("YouTube isn't answering. Check the internet connection and try again in a few minutes.")
            self.sleep(_backoff(failures))

    # -- sending ------------------------------------------------------------------------------------------------------------------

    def _put(self, location: str, data: bytes, content_range: str) -> google_http.Reply:
        """One piece (or, with no data, the question "how much do you have?"). Raises ``_Transient`` when it should be tried again."""
        reply = self._call(location, method="PUT", data=data, headers={"Content-Type": "video/mp4", "Content-Range": content_range})
        if reply is None or reply.status in RETRY_STATUSES:
            raise _Transient
        if reply.status == 401:
            raise YouTubeError("YouTube no longer accepts CLIPPER's sign-in. Connect YouTube again.", 401, signed_out=True)
        return reply

    def _where(self, location: str, size: int) -> tuple[int, google_http.Reply | None]:
        """How much YouTube already has: ``(bytes, None)``, or ``(size, reply)`` if the upload had in fact finished."""
        reply = self._put(location, b"", f"bytes */{size}")
        if reply.status in (200, 201):
            return size, reply
        if reply.status == 308:
            return _received(reply.headers.get("range"), size), None
        if reply.status in (404, 410):
            raise YouTubeError("YouTube no longer has this upload (it expired). Start it again.", reply.status)
        raise explain(reply.status, google_http.json_body(reply.body))

    def _send_all(self, path: Path, location: str, size: int, log: LogFn) -> google_http.Reply:
        offset, failures, stalled, last_percent = 0, 0, 0, -1
        with path.open("rb") as handle:
            while True:
                handle.seek(offset)
                data = handle.read(min(self.chunk, size - offset))
                if len(data) != min(self.chunk, size - offset):
                    raise YouTubeError("The clip's video file changed while it was being uploaded. Try again.")
                try:
                    reply = self._put(location, data, f"bytes {offset}-{offset + len(data) - 1}/{size}")
                except _Transient:
                    while True:  # ask how much YouTube has, and carry on from there
                        failures += 1
                        if failures > RETRIES:
                            raise YouTubeError("The connection to YouTube kept failing, so the upload stopped. Try again.") from None
                        self.sleep(_backoff(failures))
                        try:
                            offset, finished = self._where(location, size)
                        except _Transient:
                            continue
                        break
                    if finished is not None:
                        return finished
                    continue
                if reply.status in (200, 201):
                    return reply
                if reply.status != 308:
                    raise explain(reply.status, google_http.json_body(reply.body))
                held = _received(reply.headers.get("range"), size)
                if held > offset:
                    failures = stalled = 0
                else:  # asked to go on without taking anything more: wait a little, and give up if it never moves
                    stalled += 1
                    if stalled > RETRIES:
                        raise YouTubeError("YouTube keeps answering without taking more of the video, so the upload stopped. Try again.")
                    self.sleep(_backoff(stalled))
                offset = held
                percent = int(offset * 100 / size)
                if percent != last_percent:
                    last_percent = percent
                    log(f"YouTube: {percent}% ({_human(offset)} of {_human(size)})")
