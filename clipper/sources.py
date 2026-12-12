"""Where a video comes from: a link, a file on this computer, or a file in Google Drive.

Not part of upstream, which only ever started from a YouTube link. A streamer's long recording is usually a file (OBS writes
mkv, mp4, flv, mov or ts), so every step that used to assume "a YouTube link" now asks this module what it has been given:

* ``youtube`` / ``url``: a link. Captions come from YouTube, and clips are cut out with yt-dlp (needs the cookies file).
* ``file``: a video file on this computer. Nothing is downloaded: it is listened to (speech-to-text, see transcribe.py) and the
  clips are cut straight out of it (local_media.py).
* ``drive``: ``drive:<file id>``, a video in the person's Google Drive. It is downloaded once (drive.py) and then treated as a file.

A file is checked with ffprobe before anything slow or paid for starts: it must really contain video, and sound to listen to.
"""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

# What streaming software and phones write. The check that matters is ffprobe's, not the extension: this only keeps a folder
# of documents from being offered as videos, and gives uploads a sensible name.
VIDEO_SUFFIXES = (".mp4", ".mov", ".mkv", ".webm", ".avi", ".flv", ".ts", ".m4v", ".mpg", ".mpeg", ".wmv", ".mts", ".m2ts")
YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"})
DRIVE_PREFIX = "drive:"
DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{10,128}")
PROBE_TIMEOUT = 90


class SourceError(ValueError):
    """The video cannot be used. The message is written for the person, so it is safe to show."""


@dataclass(frozen=True)
class Source:
    kind: str  # "youtube", "url", "file" or "drive"
    ref: str  # the link, the absolute path of the file, or the Drive file id
    name: str  # what to call it

    @property
    def is_file(self) -> bool:
        return self.kind == "file"

    @property
    def needs_cookies(self) -> bool:
        """Only links go through yt-dlp, and for those the logged-in YouTube cookies file is needed."""
        return self.kind in ("youtube", "url")


@dataclass(frozen=True)
class MediaInfo:
    duration: float  # seconds
    width: int
    height: int
    fps: float
    has_audio: bool
    size_bytes: int
    video_codec: str
    container: str

    def describe(self) -> str:
        total = int(round(self.duration))
        clock = f"{total // 3600}h{total % 3600 // 60:02d}m" if total >= 3600 else f"{total // 60}m{total % 60:02d}s"
        text = f"{clock}, {self.width}x{self.height} at {self.fps:.0f} fps"
        return text + (f", {self.size_bytes / 1e9:.1f} GB" if self.size_bytes >= 1e8 else "")


def has_video_suffix(name: str) -> bool:
    return Path(name).suffix.lower() in VIDEO_SUFFIXES


def safe_filename(name: str) -> str:
    """A file name that can be written anywhere: no folders, no odd characters, a known video suffix kept."""
    base = Path(str(name).replace("\\", "/")).name  # whatever folders a browser or Windows sends along are dropped
    stem, suffix = Path(base).stem, Path(base).suffix.lower()
    stem = re.sub(r"[^\w .()\-]+", "_", stem, flags=re.UNICODE).strip(" ._") or "video"
    return stem[:100] + (suffix if suffix in VIDEO_SUFFIXES else "")


def _drive_link(parts) -> Source:
    """``drive.google.com/file/d/<id>/view``, ``/open?id=<id>`` and ``/uc?id=<id>`` are all one file; a folder is not."""
    segments = [p for p in parts.path.split("/") if p]
    file_id = ""
    if "d" in segments[:-1] and segments[:1] == ["file"]:
        file_id = segments[segments.index("d") + 1]
    elif segments[:1] in (["open"], ["uc"]):
        file_id = (parse_qs(parts.query).get("id") or [""])[0]
    elif "folders" in segments:
        raise SourceError("That Google Drive link is a folder. Open the folder, pick one video, and use that video's link.")
    if not DRIVE_ID.fullmatch(file_id):
        raise SourceError("That Google Drive link isn't a link to one video file. Use Share, then Copy link, on the video itself.")
    return Source("drive", file_id, f"Drive file {file_id[:8]}…")


def classify(text: Any) -> Source:
    """Decide what ``text`` (a link, a ``drive:<id>``, or a path) is. Raises ``SourceError`` if it is none of them."""
    given = ("" if text is None else str(text)).strip().strip("'\"")  # a path dragged into a terminal arrives quoted
    if not given:
        raise SourceError("Say which video to clip: paste a YouTube link, or give the location of a video file.")

    if given.lower().startswith(DRIVE_PREFIX):
        file_id = given[len(DRIVE_PREFIX):].strip()
        if not DRIVE_ID.fullmatch(file_id):
            raise SourceError("That Google Drive file id doesn't look right.")
        return Source("drive", file_id, f"Drive file {file_id[:8]}…")

    if "://" in given or given.lower().startswith("www."):
        link = given if "://" in given else "https://" + given
        parts = urlparse(link)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise SourceError("That link doesn't look right. It should start with https://")
        host = parts.hostname.lower()
        if host == "drive.google.com":
            return _drive_link(parts)
        return Source("youtube" if host in YOUTUBE_HOSTS else "url", given, host)

    path = Path(given).expanduser()
    try:
        path = path.resolve(strict=False)
    except OSError:
        raise SourceError("That location isn't something I can open.") from None
    if path.is_dir():
        raise SourceError(f"That is a folder, not a video file: {path}")
    if not path.is_file():
        raise SourceError(f"I can't find a video file at {path}")
    return Source("file", str(path), path.name)


def probe(path: str | Path) -> MediaInfo:
    """What is in the file, from ffprobe. Raises ``SourceError`` if it is not a video that can be clipped."""
    path = str(path)
    try:
        done = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams", path],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT,
        )
    except FileNotFoundError:
        raise SourceError("ffprobe is missing (it comes with ffmpeg). Install ffmpeg, then try again.") from None
    except subprocess.TimeoutExpired:
        raise SourceError("Reading that file took too long. Is it on a disk that is still connected?") from None
    if done.returncode != 0:
        raise SourceError("That file isn't a video I can read. It may be damaged, or still being written.")
    try:
        data = json.loads(done.stdout or "{}")
    except ValueError:
        raise SourceError("That file isn't a video I can read.") from None

    streams = data.get("streams") or []
    video = next(
        (s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None
    )
    if video is None:
        raise SourceError("There is no picture in that file, so there is nothing to make clips from.")
    fmt = data.get("format") or {}
    try:
        duration = float(fmt.get("duration") or video.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise SourceError("I can't tell how long that video is. If it is still being recorded, stop the recording first.")

    rate = str(video.get("avg_frame_rate") or video.get("r_frame_rate") or "0/1")
    try:
        num, _, den = rate.partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
    except ValueError:
        fps = 0.0
    try:
        size = int(fmt.get("size") or Path(path).stat().st_size)
    except (OSError, ValueError):
        size = 0
    return MediaInfo(
        duration=duration,
        width=int(video.get("width") or 0),
        height=int(video.get("height") or 0),
        fps=fps,
        has_audio=any(s.get("codec_type") == "audio" for s in streams),
        size_bytes=size,
        video_codec=str(video.get("codec_name") or ""),
        container=str(fmt.get("format_name") or ""),
    )


def require_sound(info: MediaInfo) -> None:
    """The clips are found by listening, so a video with no sound track cannot be used."""
    if not info.has_audio:
        raise SourceError(
            "That video has no sound, and CLIPPER finds the best moments by listening to what is said. "
            "If the sound is in a separate file, put the two together first."
        )
