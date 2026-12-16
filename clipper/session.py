"""Session orchestration for the find-highlights phase."""

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from . import drive, sources, transcribe
from .constants import resolve_output_language
from .helpers import debug_log
from .highlight_finder import parse_requested_ranges
from .windowing import DEFAULT_OVERLAP_SECONDS, DEFAULT_WINDOW_SECONDS, find_highlights_windowed
from .srt_parser import extract_transcript_for_highlight, parse_srt
from .subtitle_downloader import download_caption_words, download_subtitle_only

LogFn = Callable[[str], None]

NO_CAPTIONS_HELP = (
    "Try another subtitle language or a video that has subtitles. A video file works without any: give CLIPPER the file "
    "instead of the link and it listens to it."
)


def readable_title(file_name: str) -> str:
    """A recording's file name as a title, or "" when it is only a date and a counter ("2026-11-20 14-33-02").

    The title seeds the trend search, so a name that says nothing is better left out than searched for.
    """
    text = " ".join(re.sub(r"[_.\-]+", " ", Path(file_name).stem).split())
    letters = sum(c.isalpha() for c in text)
    digits = sum(c.isdigit() for c in text)
    return text if letters >= 6 and digits <= letters else ""


def _from_youtube(
    url: str, subtitle_language: str, session_dir: Path, temp_dir: Path, cookies_path: str, log: LogFn
) -> tuple[str, dict[str, Any], str | None, str, dict[str, Any]]:
    """The captions YouTube already has: ``(srt, video info, word-timing file, subtitle language, source)``."""
    log(f"Downloading {subtitle_language.upper()} subtitle (no video)...")
    srt_path, video_info = download_subtitle_only(
        url=url,
        subtitle_language=subtitle_language,
        temp_dir=temp_dir,
        cookies_path=cookies_path,
        log=log,
    )

    if not srt_path:
        raise RuntimeError(f"No subtitle available for language: {subtitle_language.upper()}. {NO_CAPTIONS_HELP}")

    if video_info.get("title"):
        log(f"Video: {video_info['title']}")
    if video_info.get("channel"):
        log(f"Channel: {video_info['channel']}")
    log(f"Subtitle download success: {srt_path}")

    # Step 1b: original-language caption word-timing (for word-by-word captions).
    # Independent of the highlight subtitle language; skipped silently if the
    # video has no original auto-caption track.
    caption_words_path: str | None = None
    try:
        caption_words_path = download_caption_words(
            url=url,
            temp_dir=session_dir,
            cookies_path=cookies_path,
            log=log,
        )
    except Exception as e:
        log(f"Caption word-timing unavailable: {str(e)[:200]}")
    return srt_path, video_info, caption_words_path, subtitle_language, {"kind": "youtube", "name": video_info.get("title", "")}


def _from_file(
    source: sources.Source, media: sources.MediaInfo, session_dir: Path, temp_dir: Path, cache_dir: Path, log: LogFn
) -> tuple[str, dict[str, Any], str | None, str, dict[str, Any]]:
    """Listen to a video file: the same outputs as ``_from_youtube``, made by speech-to-text (see transcribe.py)."""
    name = source.name
    srt_path, words_path, language = transcribe.transcribe_to_files(
        source.ref, session_dir=session_dir, temp_dir=temp_dir, cache_dir=cache_dir, log=log, duration=media.duration
    )
    video_info = {"title": readable_title(name), "description": "", "channel": "", "tags": [], "duration": round(media.duration, 1)}
    if video_info["title"]:
        log(f"Video: {video_info['title']}")
    shown = {"kind": "file", "name": name, "duration": round(media.duration, 1), "width": media.width, "height": media.height}
    return srt_path, video_info, words_path, language, shown


def find_highlights_only(
    url: str,
    num_clips: int,
    subtitle_language: str,
    output_dir: str | Path,
    cookies_path: str,
    ai: dict[str, Any],
    user_direction: str | None = None,
    output_language: str | None = None,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """Phase 1: download subtitle, run AI highlight detection, save session.

    Args:
        ai: dict with keys api_key, base_url, model, system_message (optional),
            temperature (optional).
        user_direction: optional free-text steer from the Create page (time
            range, topic to chase, things to avoid) injected into the prompt.
        output_language: language code for titles/hooks, or "auto"/None to
            follow the video's subtitle language.

    Returns session data dict.
    """
    log = log or debug_log

    # CLIPPER: the video can be a link or a file. A file is looked at before anything is created or paid for.
    source = sources.classify(url)
    output_dir = Path(output_dir)
    drive_file = None
    media = None
    if source.kind == "drive" or source.is_file:
        transcribe.load_settings()  # if nothing can listen, say so now, before anything is downloaded, read or made
    if source.kind == "drive":
        # The video is in Google Drive: bring it here first, then it is a file like any other.
        path, drive_file = drive.fetch_to_uploads(source.ref, output_dir / "uploads", log)
        source = sources.Source("file", str(path), drive_file.name)
        url = str(path)
    if source.is_file:
        media = sources.probe(source.ref)
        sources.require_sound(media)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    session_dir = output_dir / "sessions" / timestamp
    session_dir.mkdir(parents=True, exist_ok=True)
    temp_dir = session_dir / "_temp"
    temp_dir.mkdir(parents=True, exist_ok=True)

    log(f"Session directory: {session_dir}")

    # Step 1: the transcript, from YouTube's own captions or by listening to the file
    if media is not None:
        log(f"Video file: {Path(source.ref).name} ({media.describe()})")
        srt_path, video_info, caption_words_path, subtitle_language, shown_source = _from_file(
            source, media, session_dir, temp_dir, output_dir / "cache" / "transcripts", log
        )
        if drive_file is not None:
            shown_source.update({"kind": "drive", "name": drive_file.name, "drive_id": drive_file.id})
    else:
        srt_path, video_info, caption_words_path, subtitle_language, shown_source = _from_youtube(
            url, subtitle_language, session_dir, temp_dir, cookies_path, log
        )

    # Step 2: AI highlights
    transcript = parse_srt(srt_path)
    transcript_lines = transcript.count("\n") + 1 if transcript else 0
    log(f"Parsed transcript: {transcript_lines} lines, {len(transcript)} chars")

    # find_highlights() logs the model, endpoint and temperature itself.
    resolved_language = resolve_output_language(output_language, subtitle_language)
    log(f"Writing titles and hooks in {resolved_language}")
    log("Finding highlights with AI...")
    log(f"Requesting {num_clips} clips (AI may return extra for filtering)...")
    if (user_direction or "").strip():
        log(f"Applying AI direction: {' '.join(user_direction.split())[:200]}")
        exact = parse_requested_ranges(user_direction)
        if exact:
            spans = ", ".join(f"{a:.0f}s-{b:.0f}s" for a, b in exact)
            log(f"Exact time range(s) requested, exempt from the 58-120s rule: {spans}")
    # CLIPPER change: long videos are split into overlapping windows (see windowing.py);
    # short ones still go through find_highlights() in a single call, as upstream did.
    overlap = ai.get("overlap_seconds")
    highlights, token_usage = find_highlights_windowed(
        transcript=transcript,
        video_info=video_info,
        num_clips=num_clips,
        api_key=ai["api_key"],
        base_url=ai.get("base_url", "https://api.openai.com/v1"),
        model=ai["model"],
        system_prompt=ai.get("system_message") or None,
        # None lets find_highlights pick: colder when a direction must be obeyed.
        temperature=ai.get("temperature"),
        user_direction=user_direction,
        output_language=resolved_language,
        log=log,
        window_seconds=ai.get("window_seconds") or DEFAULT_WINDOW_SECONDS,
        overlap_seconds=DEFAULT_OVERLAP_SECONDS if overlap is None else overlap,
        rerank=ai.get("rerank", True),
        # None keeps the plain behaviour; a number turns on the drama check (see drama.py)
        drama_share=ai.get("drama_share"),
        # CLIPPER: which service the key belongs to, and (Claude only) how hard it thinks
        provider=ai.get("provider"),
        effort=ai.get("effort"),
    )

    if not highlights:
        raise RuntimeError(
            "No valid highlights found. The AI may have failed, or the transcript "
            "is too short. Try a different model or a longer video."
        )

    if token_usage:
        log(
            f"AI token usage: {token_usage.get('prompt_tokens', 0)} prompt + "
            f"{token_usage.get('completion_tokens', 0)} completion"
        )

    log("Extracting transcript text for each highlight...")
    for h in highlights:
        h["transcript_text"] = extract_transcript_for_highlight(
            srt_path, h["start_time"], h["end_time"]
        )

    log(f"Found {len(highlights)} valid highlights")

    session_data = {
        "session_dir": str(session_dir),
        "url": url,
        "source": shown_source,
        "srt_path": srt_path,
        "subtitle_language": subtitle_language,
        "user_direction": (user_direction or "").strip() or None,
        "output_language": (output_language or "auto").strip().lower(),
        "output_language_name": resolved_language,
        "caption_words_path": caption_words_path,
        "caption_available": bool(caption_words_path),
        "highlights": highlights,
        "video_info": video_info,
        "token_usage": token_usage,
        "created_at": datetime.now().isoformat(),
        "status": "highlights_found",
    }

    session_data_file = session_dir / "session_data.json"
    with open(session_data_file, "w", encoding="utf-8") as f:
        json.dump(session_data, f, indent=2, ensure_ascii=False)

    log(f"Session data saved to: {session_data_file}")

    return session_data
