"""Speech-to-text: find out what is said in a video that has no captions.

Not part of upstream, which read YouTube's own caption track and failed ("No subtitle available") on anything without one. A streamer's
recording, a file from Google Drive, or a video with its captions turned off has none, so CLIPPER listens instead. The result is
exactly what the YouTube path produced, so nothing after this step knows the difference: an SRT file (the highlight finder reads it)
and word timings (the word-by-word captions are burned in from them).

Two ways to listen, chosen by ``CLIPPER_STT`` (default ``auto``):

* ``api``: any OpenAI-compatible transcription service (OpenAI, Groq, or a server of your own). Fast and nothing to install, but the service bills for it (its
  prices are on its own site; they were not checked when this was written). Needs its own key, ``CLIPPER_STT_API_KEY``: the Claude key is never sent to a speech service.
* ``local``: Whisper running on this computer through the optional ``faster-whisper`` package. Free and private, but slower on a laptop.

Long recordings are split into chunks of audio. Each finished chunk is saved, so a four-hour recording that stops at 90% carries on
from there and is never paid for twice, and the whole transcript is kept for the next run on the same file.
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from .constants import SUBPROCESS_FLAGS
from .helpers import get_ffmpeg_path
from .srt_parser import format_timestamp

LogFn = Callable[[str], None]

API_CHUNK_SECONDS = 600  # ten minutes of 48 kbit/s mono mp3 is about 3.6 MB, far below the 25 MB most services accept per request
LOCAL_CHUNK_SECONDS = 1800  # thirty minutes: modest memory for a long recording, and a place to resume from
API_WORKERS = 3
CACHE_VERSION = 1
DEFAULT_API_BASE = "https://api.openai.com/v1"
API_MODELS = {"openai.com": "whisper-1", "groq.com": "whisper-large-v3-turbo"}  # by the service's host
DEFAULT_LOCAL_MODEL = "base"  # multilingual; "small" or "large-v3" are better on a fast computer or a graphics card

MIN_PIECE_SECONDS = 0.5  # services refuse sound shorter than about a tenth of a second; a video can end just past a piece boundary

# Whisper writes these when it is given silence or music. They are dropped only when the model itself also says it heard no speech.
NO_SPEECH_ABOVE = 0.8
DOUBTFUL_NO_SPEECH = 0.6
DOUBTFUL_LOGPROB = -1.0

# Services report the language as a name ("spanish"); the rest of CLIPPER wants a code ("es"). These are Whisper's own languages.
LANGUAGE_CODES = {
    "afrikaans": "af", "arabic": "ar", "armenian": "hy", "azerbaijani": "az", "belarusian": "be", "bosnian": "bs", "bulgarian": "bg",
    "catalan": "ca", "chinese": "zh", "croatian": "hr", "czech": "cs", "danish": "da", "dutch": "nl", "english": "en", "estonian": "et",
    "finnish": "fi", "french": "fr", "galician": "gl", "german": "de", "greek": "el", "hebrew": "he", "hindi": "hi", "hungarian": "hu",
    "icelandic": "is", "indonesian": "id", "italian": "it", "japanese": "ja", "kannada": "kn", "kazakh": "kk", "korean": "ko",
    "latvian": "lv", "lithuanian": "lt", "macedonian": "mk", "malay": "ms", "marathi": "mr", "maori": "mi", "nepali": "ne",
    "norwegian": "no", "persian": "fa", "polish": "pl", "portuguese": "pt", "romanian": "ro", "russian": "ru", "serbian": "sr",
    "slovak": "sk", "slovenian": "sl", "spanish": "es", "swahili": "sw", "swedish": "sv", "tagalog": "tl", "tamil": "ta", "thai": "th",
    "turkish": "tr", "ukrainian": "uk", "urdu": "ur", "vietnamese": "vi", "welsh": "cy",
}

MAX_CUE_SECONDS = 6.0
MAX_CUE_CHARS = 90
CUE_GAP_SECONDS = 0.8


class STTError(RuntimeError):
    """Listening to the video failed. The message is written for the person, so it is safe to show."""


@dataclass(frozen=True)
class Settings:
    mode: str  # "api" or "local"
    model: str
    base_url: str | None = None
    api_key: str | None = None
    language: str | None = None  # a hint such as "en"; None lets the model decide
    device: str = "auto"  # local only: auto, cpu or cuda
    audio_track: int = 0  # which sound track of the file to listen to (OBS can record several)

    @property
    def chunk_seconds(self) -> int:
        return API_CHUNK_SECONDS if self.mode == "api" else LOCAL_CHUNK_SECONDS

    @property
    def cache_key(self) -> str:
        return f"{self.mode}-{re.sub(r'[^A-Za-z0-9._-]+', '_', self.model)}-{self.language or 'auto'}"

    @property
    def where(self) -> str:
        return (urlparse(self.base_url or "").hostname or "the speech service") if self.mode == "api" else "this computer"


@dataclass
class Transcript:
    words: list[dict[str, Any]]  # {"word", "start", "end"} in seconds from the start of the video
    language: str
    duration: float
    backend: str


# --- which way to listen -------------------------------------------------------------------------------------------------------


def _clean(value: object) -> str:
    return str(value or "").strip().strip("'\"").strip()


def local_available() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def _api_model_for(base_url: str, given: str) -> str:
    if given:
        return given
    host = (urlparse(base_url).hostname or "").lower()
    for domain, model in API_MODELS.items():
        if host == domain or host.endswith("." + domain):
            return model
    raise STTError(
        f"CLIPPER_STT_MODEL is not set. Name the transcription model that {host or 'that service'} should use "
        f"(for example whisper-1 on OpenAI)."
    )


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """How to listen, from ``CLIPPER_STT*``. Raises ``STTError`` that says what to set when nothing can listen."""
    env = os.environ if env is None else env
    mode = _clean(env.get("CLIPPER_STT")).lower() or "auto"
    if mode not in ("auto", "api", "local", "off"):
        raise STTError(f"CLIPPER_STT must be auto, api, local or off, not {mode!r}.")
    if mode == "off":
        raise STTError("Listening to videos is switched off (CLIPPER_STT=off), so a video without captions can't be used.")

    language = _clean(env.get("CLIPPER_LANGUAGE")).lower() or None
    try:
        track = int(_clean(env.get("CLIPPER_AUDIO_TRACK")) or 0)
    except ValueError:
        raise STTError("CLIPPER_AUDIO_TRACK must be a number: 0 for the first sound track, 1 for the second.") from None
    if not 0 <= track <= 15:
        raise STTError("CLIPPER_AUDIO_TRACK must be between 0 and 15.")

    api_key = _clean(env.get("CLIPPER_STT_API_KEY"))
    if mode == "api" or (mode == "auto" and api_key):
        if not api_key:
            raise STTError("CLIPPER_STT_API_KEY is not set. Put the key of your speech-to-text service in the .env file.")
        base_url = _clean(env.get("CLIPPER_STT_BASE_URL")) or DEFAULT_API_BASE
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise STTError(f"CLIPPER_STT_BASE_URL is not a valid http(s) address: {base_url!r}")
        return Settings("api", _api_model_for(base_url, _clean(env.get("CLIPPER_STT_MODEL"))), base_url, api_key, language, "auto", track)

    if mode == "local" or (mode == "auto" and local_available()):
        if not local_available():
            raise STTError(
                "Speech-to-text on this computer needs the faster-whisper package. Install it with:  pip install faster-whisper  "
                "(or set CLIPPER_STT_API_KEY to use an online service instead)."
            )
        return Settings(
            "local", _clean(env.get("CLIPPER_STT_LOCAL_MODEL")) or DEFAULT_LOCAL_MODEL, None, None, language,
            _clean(env.get("CLIPPER_STT_DEVICE")).lower() or "auto", track,
        )

    raise STTError(
        "Nothing is set up to listen to videos, and a video file has no captions to read instead. Either put a speech-to-text key in the "
        ".env file (CLIPPER_STT_API_KEY, for OpenAI or Groq: quick, and billed by them), or install the free local option with:  pip install faster-whisper"
    )


def status(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """For the setup check and the app: can CLIPPER listen to a video, and how."""
    try:
        s = load_settings(env)
    except STTError as exc:
        return {"ok": False, "mode": None, "message": str(exc)}
    if s.mode == "api":
        return {"ok": True, "mode": "api", "message": f"speech-to-text: {s.model} on {s.where}"}
    return {"ok": True, "mode": "local", "message": f"speech-to-text: Whisper '{s.model}' on this computer"}


# --- turning words into subtitle cues ------------------------------------------------------------------------------------------


def cues_from_words(words: list[dict[str, Any]]) -> list[tuple[float, float, str]]:
    """Group words into subtitle lines: a new line at a pause, at the end of a sentence once there is something to read, or when a
    line gets long. The highlight finder reads these lines with their times, so they should be short enough to place a moment."""
    cues: list[tuple[float, float, str]] = []
    group: list[dict[str, Any]] = []

    def flush() -> None:
        if group:
            start, end = group[0]["start"], max(group[-1]["end"], group[0]["start"] + 0.1)
            cues.append((start, end, " ".join(w["word"] for w in group)))
            group.clear()

    for word in words:
        if group:
            gap = word["start"] - group[-1]["end"]
            chars = sum(len(w["word"]) + 1 for w in group)
            if gap >= CUE_GAP_SECONDS or word["end"] - group[0]["start"] > MAX_CUE_SECONDS or chars + len(word["word"]) > MAX_CUE_CHARS:
                flush()
        group.append(word)
        if word["word"].endswith((".", "?", "!")) and group[-1]["end"] - group[0]["start"] >= 2.0:
            flush()
    flush()
    return cues


def language_code(name: str | None) -> str:
    """``"spanish"`` or ``"es"`` or ``"Spanish"`` becomes ``"es"``. Anything unknown becomes English rather than an invented code."""
    text = (name or "").strip().lower()
    if re.fullmatch(r"[a-z]{2,3}", text) and text not in LANGUAGE_CODES:
        return text  # already a code
    return LANGUAGE_CODES.get(text, "en")


def write_srt(cues: list[tuple[float, float, str]], path: str | Path) -> str:
    blocks = [f"{i}\n{format_timestamp(start)} --> {format_timestamp(end)}\n{text}\n" for i, (start, end, text) in enumerate(cues, 1)]
    Path(path).write_text("\n".join(blocks), encoding="utf-8")
    return str(path)


def write_words(words: list[dict[str, Any]], path: str | Path) -> str:
    Path(path).write_text(json.dumps(words, ensure_ascii=False), encoding="utf-8")
    return str(path)


# --- what the services send back ---------------------------------------------------------------------------------------------------


def _get(obj: Any, name: str, default: Any = None) -> Any:
    return obj.get(name, default) if isinstance(obj, Mapping) else getattr(obj, name, default)


def _spread(text: str, start: float, end: float) -> list[dict[str, Any]]:
    """Words for a stretch of speech whose service gave only the line: evenly spread, which is close enough to caption."""
    pieces = text.split()
    if not pieces:
        return []
    step = max(0.05, (end - start) / len(pieces))
    return [{"word": w, "start": start + i * step, "end": start + (i + 1) * step} for i, w in enumerate(pieces)]


def words_from_response(response: Any, offset: float) -> tuple[list[dict[str, Any]], str, float]:
    """(words with absolute times, language, length of the chunk) from a ``verbose_json`` transcription response."""
    segments = _get(response, "segments") or []
    raw_words = _get(response, "words") or []
    quiet = []  # stretches the model itself says are not speech
    for seg in segments:
        silent = float(_get(seg, "no_speech_prob", 0) or 0)
        logprob = float(_get(seg, "avg_logprob", 0) or 0)
        if silent > NO_SPEECH_ABOVE or (silent > DOUBTFUL_NO_SPEECH and logprob < DOUBTFUL_LOGPROB):
            quiet.append((float(_get(seg, "start", 0)), float(_get(seg, "end", 0))))

    words: list[dict[str, Any]] = []
    if raw_words:
        for w in raw_words:
            text = str(_get(w, "word", "")).strip()
            start, end = float(_get(w, "start", 0)), float(_get(w, "end", 0))
            if text:
                words.append({"word": text, "start": start, "end": max(end, start + 0.02)})
    else:  # a service without word timing: spread each line over its own time
        for seg in segments:
            words += _spread(str(_get(seg, "text", "")), float(_get(seg, "start", 0)), float(_get(seg, "end", 0)))

    words = [w for w in words if not any(a <= (w["start"] + w["end"]) / 2 <= b for a, b in quiet)]
    for w in words:
        w["start"] = round(w["start"] + offset, 3)
        w["end"] = round(w["end"] + offset, 3)
    return words, str(_get(response, "language", "") or ""), float(_get(response, "duration", 0) or 0)


# --- extracting the sound -----------------------------------------------------------------------------------------------------------


def _has_encoder(ffmpeg: str, name: str) -> bool:
    try:
        out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=30, creationflags=SUBPROCESS_FLAGS)
    except (OSError, subprocess.SubprocessError):
        return False
    return name in (out.stdout or "")


def extract_chunks(media_path: str, work_dir: Path, seconds: int, track: int, log: LogFn) -> list[tuple[float, Path]]:
    """The sound of the video as mono 16 kHz pieces of ``seconds`` each: ``[(start second, file), ...]``."""
    work_dir.mkdir(parents=True, exist_ok=True)
    for old in work_dir.glob("part_*"):
        old.unlink()
    ffmpeg = get_ffmpeg_path()
    mp3 = _has_encoder(ffmpeg, "libmp3lame")
    codec = ["-c:a", "libmp3lame", "-b:a", "48k"] if mp3 else ["-c:a", "pcm_s16le"]
    suffix = "mp3" if mp3 else "wav"
    # Without an mp3 encoder the pieces are uncompressed (about 2 MB a minute), so they are shorter to stay under upload limits.
    per_piece = seconds if mp3 else min(seconds, 300)
    command = [
        ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", media_path, "-vn", "-sn", "-dn",
        "-map", f"0:a:{track}", "-ac", "1", "-ar", "16000", *codec,
        "-f", "segment", "-segment_time", str(per_piece), "-reset_timestamps", "1", str(work_dir / f"part_%05d.{suffix}"),
    ]
    done = subprocess.run(command, capture_output=True, text=True, creationflags=SUBPROCESS_FLAGS)
    pieces = sorted(work_dir.glob(f"part_*.{suffix}"))
    if done.returncode != 0 or not pieces:
        tail = " | ".join([ln.strip() for ln in (done.stderr or "").splitlines() if ln.strip()][-2:])
        if f"0:a:{track}" in (done.stderr or "") or "matches no streams" in (done.stderr or ""):
            raise STTError(f"That video has no sound track number {track + 1}. Check CLIPPER_AUDIO_TRACK.")
        raise STTError(f"Could not get the sound out of the video: {tail or 'ffmpeg gave no reason'}")
    starts = [(i * per_piece, p) for i, p in enumerate(pieces)]
    length = _seconds_of(starts[-1][1])
    if length is not None and length < MIN_PIECE_SECONDS:  # only the last piece can be short; half a second of it holds no usable speech
        starts.pop()[1].unlink(missing_ok=True)
        if not starts:
            raise STTError("That video has less than half a second of sound, so there is nothing to listen to.")
    return starts


def _seconds_of(path: Path) -> float | None:
    """How long a sound file is, or None if that can't be told (the piece is then used as it is)."""
    try:
        out = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True, timeout=30, creationflags=SUBPROCESS_FLAGS,
        )
        return float(out.stdout.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


# --- the two ways to listen ------------------------------------------------------------------------------------------------------


def _api_chunk(settings: Settings, path: Path, offset: float) -> dict[str, Any]:
    from openai import APIConnectionError, APIStatusError, AuthenticationError, OpenAI, OpenAIError

    client = OpenAI(api_key=settings.api_key, base_url=settings.base_url, timeout=600, max_retries=3)
    kwargs: dict[str, Any] = {
        "model": settings.model, "response_format": "verbose_json", "timestamp_granularities": ["word", "segment"],
    }
    if settings.language:
        kwargs["language"] = settings.language
    try:
        with open(path, "rb") as audio:
            response = client.audio.transcriptions.create(file=audio, **kwargs)
    except AuthenticationError:
        raise STTError(f"{settings.where} rejected the speech-to-text key (401). Check CLIPPER_STT_API_KEY in the .env file.") from None
    except APIStatusError as exc:
        if exc.status_code == 413:
            raise STTError(f"{settings.where} refused a piece of sound as too large (413).") from None
        if exc.status_code == 402 or "quota" in str(exc).lower() or "billing" in str(exc).lower():
            raise STTError(f"Your account at {settings.where} is out of credit or over its limit.") from None
        raise STTError(f"{settings.where} could not transcribe part of the video (HTTP {exc.status_code}).") from None
    except APIConnectionError:
        raise STTError(f"Could not reach {settings.where}. Check the internet connection, then run it again: the parts already done are kept.") from None
    except OpenAIError as exc:
        raise STTError(f"The speech-to-text service did not answer properly: {str(exc)[:200]}") from None
    words, language, length = words_from_response(response, offset)
    return {"words": words, "language": language, "length": length}


def _local_model(settings: Settings):
    from faster_whisper import WhisperModel

    device, compute = settings.device, "int8"
    if device == "auto":
        try:
            import ctranslate2

            device = "cuda" if ctranslate2.get_cuda_device_count() > 0 else "cpu"
        except Exception:  # noqa: BLE001 - no graphics card or an older build: the processor does it
            device = "cpu"
    if device == "cuda":
        compute = "float16"
    return WhisperModel(settings.model, device=device, compute_type=compute)


def _local_chunk(model: Any, settings: Settings, path: Path, offset: float) -> dict[str, Any]:
    segments, info = model.transcribe(
        str(path), language=settings.language, word_timestamps=True, vad_filter=True, beam_size=1, condition_on_previous_text=False
    )
    words: list[dict[str, Any]] = []
    for seg in segments:
        for w in getattr(seg, "words", None) or []:
            text = str(w.word).strip()
            if text:
                words.append({"word": text, "start": round(float(w.start) + offset, 3), "end": round(max(float(w.end), float(w.start) + 0.02) + offset, 3)})
    return {"words": words, "language": str(getattr(info, "language", "") or ""), "length": float(getattr(info, "duration", 0) or 0)}


# --- the whole video ----------------------------------------------------------------------------------------------------------------


def fingerprint(media_path: str, track: int) -> str:
    stat = Path(media_path).stat()
    # Only a short name for a saved transcript, not a security measure; usedforsecurity=False says so.
    text = f"{CACHE_VERSION}|{Path(media_path).resolve()}|{stat.st_size}|{stat.st_mtime_ns}|{track}"
    return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()[:16]


def transcribe_media(
    media_path: str, *, cache_dir: Path, settings: Settings, log: LogFn, duration: float | None = None
) -> Transcript:
    """Listen to the whole video. Finished pieces and the finished transcript are kept in ``cache_dir``."""
    if not Path(media_path).is_file():
        raise STTError(f"The video file is no longer at {media_path}. Has it been moved or deleted?")
    cache = Path(cache_dir) / fingerprint(media_path, settings.audio_track)
    cache.mkdir(parents=True, exist_ok=True)
    final = cache / f"transcript-{settings.cache_key}.json"
    if final.is_file():
        try:
            data = json.loads(final.read_text(encoding="utf-8"))
            log("Using the transcript saved from the last time this video was listened to.")
            return Transcript(data["words"], data["language"], float(data.get("duration") or 0), settings.mode)
        except (OSError, ValueError, KeyError):
            final.unlink(missing_ok=True)

    log(f"Listening to the video ({'on ' + settings.where if settings.mode == 'api' else 'Whisper ' + settings.model + ' on this computer'})...")
    log("Getting the sound out of the video (a minute or two for a long recording)...")
    chunks = extract_chunks(media_path, cache / "audio", settings.chunk_seconds, settings.audio_track, log)
    total = len(chunks)
    log(f"Transcribing 0/{total} parts")

    results: dict[int, dict[str, Any]] = {}
    todo: list[tuple[int, float, Path]] = []
    for index, (offset, path) in enumerate(chunks):
        saved = cache / f"part-{settings.cache_key}-{index:05d}.json"
        try:
            results[index] = json.loads(saved.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            todo.append((index, offset, path))
    if results:
        log(f"Transcribing {len(results)}/{total} parts (already done in an earlier run)")

    def save(index: int, data: dict[str, Any]) -> None:
        results[index] = data
        (cache / f"part-{settings.cache_key}-{index:05d}.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        log(f"Transcribing {len(results)}/{total} parts")

    if settings.mode == "api":
        first_error: Exception | None = None
        with ThreadPoolExecutor(max_workers=API_WORKERS) as pool:
            futures = {pool.submit(_api_chunk, settings, path, offset): index for index, offset, path in todo}
            for future in as_completed(futures):
                try:
                    data = future.result()
                except Exception as exc:  # noqa: BLE001 - kept to be raised below; cancelled pieces are not errors
                    if first_error is None and not isinstance(exc, CancelledError):
                        first_error = exc
                        for pending in futures:
                            pending.cancel()  # pieces not started yet are skipped; pieces already running still finish and are saved
                    continue
                save(futures[future], data)
        if first_error is not None:
            raise first_error
    else:
        model = _local_model(settings) if todo else None
        for index, offset, path in todo:
            save(index, _local_chunk(model, settings, path, offset))

    words = [w for index in sorted(results) for w in results[index]["words"]]
    words.sort(key=lambda w: (w["start"], w["end"]))
    languages = [results[i]["language"] for i in sorted(results) if results[i].get("language")]
    language = max(set(languages), key=languages.count) if languages else (settings.language or "en")
    if not words:
        raise STTError(
            "No speech was found in that video, so there is nothing to base clips on. If it is a game with no commentary, "
            "CLIPPER can't pick moments from sound alone yet."
        )
    transcript = Transcript(words, language, float(duration or 0), settings.mode)
    final.write_text(json.dumps({"words": words, "language": language, "duration": transcript.duration}, ensure_ascii=False), encoding="utf-8")
    shutil.rmtree(cache / "audio", ignore_errors=True)  # the sound pieces are large and no longer needed
    log(f"Transcript ready: {len(words)} words, language {language}")
    return transcript


def transcribe_to_files(
    media_path: str, *, session_dir: Path, temp_dir: Path, cache_dir: Path, log: LogFn, duration: float | None = None,
    env: Mapping[str, str] | None = None,
) -> tuple[str, str, str]:
    """Listen to the video and write what the rest of the pipeline reads: ``(srt path, words.json path, language code)``."""
    settings = load_settings(env)
    transcript = transcribe_media(media_path, cache_dir=cache_dir, settings=settings, log=log, duration=duration)
    language = language_code(transcript.language)
    temp_dir.mkdir(parents=True, exist_ok=True)
    srt = write_srt(cues_from_words(transcript.words), temp_dir / f"source.{language}.srt")
    words = write_words(transcript.words, Path(session_dir) / "words.json")
    return srt, words, language
