"""Videos the person gives the app, and the copies of Drive videos it keeps.

A web page is never told where a file lives on the person's disk, so "choose a video" has to copy it: the browser streams the file to
this program, which keeps it in ``<out>/uploads/<id>/``. The copy is checked as it arrives (room on the disk, the whole file received)
and then with ffprobe, so something that isn't a video, or has no sound to listen to, is turned away before anything else sees it.

The page only ever holds the ``id``. The path of the file is found here, so a page can't ask for any other file on the computer.
Videos downloaded from Google Drive live in the same folder (``drive-<id>``), and are listed and removed the same way.
"""

from __future__ import annotations

import errno
import json
import os
import re
import secrets
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Callable
from urllib.parse import unquote

from .. import sources

UPLOAD_ID = re.compile(r"[A-Za-z0-9_-]{12}")
FOLDER = re.compile(r"(?:[A-Za-z0-9_-]{12}|drive-[A-Za-z0-9_-]{10})")
CHUNK = 1 << 20
SPARE_BYTES = 1_000_000_000  # room to keep free beyond the video itself: the sound pieces and the clips are written next to it
MAX_UPLOAD = 200 * 1024**3
MAX_NAME = 255


class UploadError(ValueError):
    """The upload can't be used. The message is written for the person, so it is safe to show."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def gigabytes(size: float) -> str:
    return f"{size / 1e9:.1f} GB" if size >= 1e8 else f"{size / 1e6:.0f} MB"


def clean_name(raw: str | None) -> str:
    """The file name the browser sent (percent-encoded), made safe to write. Raises ``UploadError`` unless it is a known video type."""
    if not raw or len(raw) > MAX_NAME * 3:
        raise UploadError(400, "The file has no name that CLIPPER can use.")
    name = sources.safe_filename(unquote(raw))
    if not sources.has_video_suffix(name):
        kinds = ", ".join(s.lstrip(".") for s in sources.VIDEO_SUFFIXES[:6])
        raise UploadError(400, f"That doesn't look like a video file. CLIPPER takes {kinds} and similar recordings.")
    return name


@dataclass
class Uploader:
    root: Path  # <out>/uploads
    free_bytes: Callable[[Path], int] = lambda folder: shutil.disk_usage(folder).free
    probe: Callable[[Path], object] = sources.probe

    # --- receiving ---------------------------------------------------------------------------------------------------------------

    def receive(self, stream: BinaryIO, length: int, raw_name: str | None) -> dict:
        """Read exactly ``length`` bytes from ``stream`` into a new upload and return what the page shows about it."""
        name = clean_name(raw_name)
        if length <= 0:
            raise UploadError(400, "That file is empty.")
        if length > MAX_UPLOAD:
            raise UploadError(413, f"That file is bigger than CLIPPER takes ({gigabytes(MAX_UPLOAD)}).")
        self.root.mkdir(parents=True, exist_ok=True)
        free = self.free_bytes(self.root)
        if free < length + SPARE_BYTES:
            raise UploadError(507, f"There isn't room for that video on this computer: it needs about {gigabytes(length + SPARE_BYTES)} and {gigabytes(free)} is free.")

        upload_id = secrets.token_urlsafe(9)
        folder = self.root / upload_id
        folder.mkdir()
        part, final = folder / (name + ".part"), folder / name
        try:
            left = length
            with open(part, "wb") as out:
                while left > 0:
                    block = stream.read(min(CHUNK, left))
                    if not block:
                        raise UploadError(400, "The upload stopped part-way, so nothing was kept.")
                    out.write(block)
                    left -= len(block)
            os.replace(part, final)
            info = self.probe(final)
            sources.require_sound(info)
        except sources.SourceError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            raise UploadError(400, str(exc)) from None
        except OSError as exc:
            shutil.rmtree(folder, ignore_errors=True)
            if exc.errno == errno.ENOSPC:
                raise UploadError(507, "The disk filled up while the video was being copied, so nothing was kept.") from None
            raise
        except BaseException:  # the upload stopped, or the person cancelled: leave nothing half-written behind
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return {
            "id": upload_id, "name": name, "size": length, "duration": getattr(info, "duration", None),
            "width": getattr(info, "width", None), "height": getattr(info, "height", None),
        }

    def sweep(self) -> None:
        """Remove what a stopped program left behind: an upload folder holding only a half-copied file. (A Drive download's partial file is
        kept: it is carried on from next time.)"""
        try:
            folders = [p for p in self.root.iterdir() if p.is_dir() and not p.is_symlink() and UPLOAD_ID.fullmatch(p.name)]
        except OSError:
            return
        for folder in folders:
            try:
                finished = [p for p in folder.iterdir() if not p.name.endswith(".part")]
            except OSError:
                continue
            if not finished:  # nothing but half-copied files (or nothing at all)
                shutil.rmtree(folder, ignore_errors=True)

    # --- finding and removing --------------------------------------------------------------------------------------------------------

    def _folder(self, folder_id: object) -> Path | None:
        text = str(folder_id or "")
        if not FOLDER.fullmatch(text):
            return None
        folder = self.root / text
        return folder if folder.is_dir() and not folder.is_symlink() else None

    @staticmethod
    def _video_in(folder: Path) -> Path | None:
        try:
            files = [p for p in folder.iterdir() if p.is_file() and not p.is_symlink() and not p.name.endswith(".part") and sources.has_video_suffix(p.name)]
        except OSError:
            return None
        return files[0] if len(files) == 1 else None

    def path_for(self, upload_id: object) -> Path | None:
        """The video an id stands for, or None. Only ids this program made are accepted: no id can point anywhere else."""
        if not UPLOAD_ID.fullmatch(str(upload_id or "")):
            return None
        folder = self._folder(upload_id)
        return self._video_in(folder) if folder else None

    def listing(self, sessions_dir: Path | None = None) -> list[dict]:
        """Every video kept here, newest first, with how much room it takes and which sessions were made from it."""
        used = _sessions_using(sessions_dir) if sessions_dir else {}
        out: list[dict] = []
        try:
            folders = [p for p in self.root.iterdir() if p.is_dir() and not p.is_symlink() and FOLDER.fullmatch(p.name)]
        except OSError:
            return []
        for folder in folders:
            video = self._video_in(folder)
            if video is None:
                continue
            stat = video.stat()
            out.append(
                {
                    "id": folder.name, "name": video.name, "size": stat.st_size, "kind": "drive" if folder.name.startswith("drive-") else "upload",
                    "added": time.strftime("%Y-%m-%d", time.localtime(stat.st_mtime)), "when": stat.st_mtime, "sessions": used.get(str(video), []),
                }
            )
        out.sort(key=lambda item: item["when"], reverse=True)
        for item in out:
            del item["when"]
        return out

    def remove(self, folder_id: object) -> bool:
        folder = self._folder(folder_id)
        if folder is None:
            return False
        shutil.rmtree(folder, ignore_errors=True)
        return not folder.exists()


def _sessions_using(sessions_dir: Path) -> dict[str, list[str]]:
    """``{video path: [session ids]}`` from the saved sessions, so the page can say what a deletion would affect."""
    used: dict[str, list[str]] = {}
    try:
        folders = sorted(p for p in sessions_dir.iterdir() if p.is_dir())
    except OSError:
        return used
    for folder in folders:
        try:
            data = json.loads((folder / "session_data.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        url = data.get("url") if isinstance(data, dict) else None
        if isinstance(url, str) and url.startswith("/"):
            used.setdefault(url, []).append(folder.name)
    return used
