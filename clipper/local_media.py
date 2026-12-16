"""Cut a clip out of a video file on this computer (the counterpart of video_processor.download_video_section for files).

Not part of upstream. The cut is exact: it starts on the frame asked for, which the word-by-word captions depend on (they are timed from
the first frame of the cut). It is written with the same fast encoder settings as the YouTube cut (see encoding.CUT_ARGS), and a source
taller than ``max_height`` is scaled down while it is cut, so the three encodes after it have fewer pixels to work on.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Callable

from . import encoding
from .constants import SUBPROCESS_FLAGS
from .helpers import get_ffmpeg_path
from .srt_parser import parse_timestamp

LogFn = Callable[[str], None]
AUDIO_ARGS = ("-c:a", "aac", "-b:a", "160k", "-ac", "2")


def cut_command(
    ffmpeg: str, source_path: str, start: float, end: float, output_path: str, max_height: int | None
) -> list[str]:
    """The ffmpeg command for one cut. Seeking before the input is exact here because the video is re-encoded."""
    duration = max(0.04, end - start)
    scale = f"scale=-2:'min(ih,{int(max_height)})'" if max_height else None
    return [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}", "-i", source_path, "-t", f"{duration:.3f}",
        "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn",
        *(["-vf", scale] if scale else []),
        *encoding.CUT_ARGS, *AUDIO_ARGS,
        "-movflags", "+faststart",
        output_path,
    ]


def cut_local_section(
    source_path: str,
    start_time: str,
    end_time: str,
    output_path: str,
    log: LogFn | None = None,
    max_height: int = 1080,
) -> str:
    """Cut ``start_time`` to ``end_time`` (``HH:MM:SS,mmm``) out of the video file. Returns ``output_path``."""
    log = log or (lambda m: None)
    source = Path(source_path)
    if not source.is_file():
        raise RuntimeError(f"The video file is no longer at {source}. Has it been moved or deleted?")
    start, end = parse_timestamp(start_time), parse_timestamp(end_time)
    if end <= start:
        raise RuntimeError(f"The clip would end ({end_time}) before it starts ({start_time}).")

    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    log(f"Cutting {start_time} -> {end_time} out of {source.name}...")
    command = cut_command(get_ffmpeg_path(), str(source), start, end, output_path, max_height)
    done = subprocess.run(command, capture_output=True, text=True, creationflags=SUBPROCESS_FLAGS)
    if done.returncode != 0 or not Path(output_path).is_file() or Path(output_path).stat().st_size == 0:
        tail = " | ".join([ln.strip() for ln in (done.stderr or "").splitlines() if ln.strip()][-3:])
        raise RuntimeError(f"Could not cut that part out of the video file: {tail or 'ffmpeg gave no reason'}")
    return output_path
