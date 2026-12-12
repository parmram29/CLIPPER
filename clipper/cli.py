"""Headless command-line interface for CLIPPER.

    clipper doctor [--check-ai]
    clipper drive login|ls|get|status|logout   connect Google Drive and download your videos from it
    clipper youtube login|status|logout|preview|upload   publish a finished clip to your YouTube channel as a Short (private unless you say)
    clipper find LINK_OR_FILE [--clips N] [--profile viral|podcast] [--direction TEXT] ...
    clipper process SESSION_DIR [--pick 1,3-4 | --top N] [--reframe ...] [--export] ...
    clipper run LINK_OR_FILE [--clips N] [--top N] ...      (a YouTube link, or a video file such as a stream recording)
    clipper social SESSION_DIR      write a title, 3 caption angles and hashtags for each clip
    clipper trends [--refresh]      the trend list the captions draw on (web research is experimental, off by default)
    clipper me [--niches ...]       who you are (niche, topics, country, hashtags per clip) so everything fits you
    clipper plan                    your plan: what to clip, how to write each post, what a week looks like
    clipper review SESSION_DIR      write a review sheet (CSV) to rate the picks
    clipper export SESSION_DIR      gather finished clips into one folder (for AirDrop)
    clipper eval review.csv         compare the model's scores with your ratings

Not part of the upstream yt-short-clipper code, which drives these same pipeline
functions from a desktop GUI over a JSON-lines sidecar protocol.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib
import importlib.util
import json
import os
import shlex
import ssl
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable, Mapping

from . import config, diagnostics, drama, profiles, sources
from .windowing import DEFAULT_OVERLAP_SECONDS, DEFAULT_WINDOW_SECONDS

DEFAULT_OUT = "out"
DEFAULT_TOP = 3
# Without {transcript} the model never sees the video; without {num_clips} the
# count it is asked for is undefined. Both are filled in by str.replace upstream.
REQUIRED_PROMPT_PLACEHOLDERS = ("{transcript}", "{num_clips}")
FACE_INSTALL_HINT = (
    "Face tracking needs MediaPipe, which is not installed. Install it with "
    "`pip install 'clipper[face]'` (it has no build for every Python/CPU, e.g. Intel "
    "Macs on Python 3.13+), or use `--reframe centered`."
)


def _log(message: str) -> None:
    print(message, flush=True)


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested; no network, no heavy imports)
# ---------------------------------------------------------------------------


def parse_pick(spec: str, total: int) -> list[int]:
    """Turn a 1-based selection like ``"1,3-4"`` into 0-based indices.

    Order is preserved and duplicates are dropped. Raises ValueError on
    unreadable or out-of-range input.
    """
    picked: list[int] = []
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                lo_text, hi_text = part.split("-", 1)
                lo, hi = int(lo_text), int(hi_text)
            else:
                lo = hi = int(part)
        except ValueError:
            raise ValueError(f"cannot read {part!r} as a clip number or range") from None
        if lo > hi:
            raise ValueError(f"empty range {part!r}")
        for n in range(lo, hi + 1):
            if not 1 <= n <= total:
                raise ValueError(f"clip {n} is out of range (this session has 1-{total})")
            if n - 1 not in picked:
                picked.append(n - 1)
    if not picked:
        raise ValueError("no clips selected")
    return picked


def _score(highlight: Mapping[str, Any]) -> float:
    try:
        return float(highlight.get("virality_score", 0))
    except (TypeError, ValueError):
        return 0.0


def top_indices(highlights: list[Mapping[str, Any]], n: int) -> list[int]:
    """Indices of the ``n`` best highlights, best first (ties keep order).

    Picks judged to be drama scenes come first, then by how dramatic and how strong their opening
    is (see drama.py); picks that were never judged rank on their score alone.
    """
    if n < 1:
        raise ValueError("--top must be at least 1")
    order = sorted(
        range(len(highlights)), key=lambda i: (tuple(-x for x in drama.rank_key(highlights[i])), i)
    )
    return order[:n]


_CA_FALLBACK: str | None = None


def ensure_ca_certificates() -> str | None:
    """Point Python's TLS at certifi's CA bundle when it has no usable one of its own.

    Python installed from python.org on macOS ships without root certificates, so every
    HTTPS request (yt-dlp's included) fails with "CERTIFICATE_VERIFY_FAILED: unable to
    get local issuer certificate". The usual fix is a one-off `Install Certificates.command`.
    This does the equivalent automatically, but never overrides an explicit SSL_CERT_FILE /
    SSL_CERT_DIR, and does nothing when the interpreter already has a bundle.

    Returns the bundle path if it was applied, else None.
    """
    if os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
        return None
    paths = ssl.get_default_verify_paths()  # cafile/capath are None when the path is missing
    if paths.cafile or paths.capath:
        return None
    try:
        import certifi
    except ImportError:
        return None
    os.environ["SSL_CERT_FILE"] = certifi.where()
    return certifi.where()


def mediapipe_available() -> bool:
    """True if MediaPipe is installed (checked without importing it)."""
    try:
        return importlib.util.find_spec("mediapipe") is not None
    except (ImportError, ValueError):
        return False


def resolve_reframe(mode: str, available: bool | None = None) -> str:
    """Turn ``auto`` into ``face`` or ``centered``; reject ``face`` without MediaPipe.

    Failing here, before any download, beats failing after minutes of work.
    """
    available = mediapipe_available() if available is None else available
    if mode == "auto":
        return "face" if available else "centered"
    if mode == "face" and not available:
        raise RuntimeError(FACE_INSTALL_HINT)
    return mode


def load_session(session_dir: str | Path) -> dict[str, Any]:
    path = Path(session_dir) / "session_data.json"
    if not path.is_file():
        raise FileNotFoundError(
            f"{path} not found. Pass a session folder created by `clipper find` "
            f"(look under {DEFAULT_OUT}/sessions/)."
        )
    return json.loads(path.read_text(encoding="utf-8"))


def select_highlights(
    session: Mapping[str, Any],
    *,
    pick: str | None = None,
    top: int | None = None,
) -> list[dict[str, Any]]:
    """Choose highlights from a session; default is all of them.

    Each returned copy carries ``_highlight_index`` (its position in the session),
    which the upstream processor uses to name ``clip_NNN`` folders and to skip
    clips that were already rendered.
    """
    highlights = session.get("highlights") or []
    if not highlights:
        raise ValueError("this session has no highlights")
    if pick:
        indices = parse_pick(pick, len(highlights))
    elif top is not None:
        indices = top_indices(highlights, top)
    else:
        indices = list(range(len(highlights)))
    chosen = []
    for i in indices:
        h = dict(highlights[i])
        h["_highlight_index"] = i
        chosen.append(h)
    return chosen


def build_options(*, reframe: str, background: str, captions: bool, hook: bool) -> dict[str, Any]:
    """The ``options`` dict upstream's ``process_selected_highlights`` reads."""
    return {
        "reframeMode": reframe,
        "centeredBackground": background,
        "addCaptions": captions,
        "addHook": hook,
        "addWatermark": False,
        "addCreditWatermark": False,
    }


def load_prompt_file(path: str | Path) -> str:
    text = Path(path).read_text(encoding="utf-8")
    missing = [p for p in REQUIRED_PROMPT_PLACEHOLDERS if p not in text]
    if missing:
        raise ValueError(
            f"prompt file {path} is missing required placeholder(s): {', '.join(missing)}. "
            "Without {transcript} the model never sees the video."
        )
    return text


def format_highlights(highlights: list[Mapping[str, Any]]) -> str:
    lines = []
    for i, h in enumerate(highlights, 1):
        judged = drama.drama_score(h)
        drama_note = "" if judged is None else f" drama {judged}"
        lines.append(
            f"{i:>2}. [{h.get('virality_score', '?')}/10{drama_note}] "
            f"{h.get('start_time', '?')} -> {h.get('end_time', '?')} "
            f"({h.get('duration_seconds', '?')}s)  {h.get('title', 'Untitled')}"
        )
        if h.get("hook_text"):
            lines.append(f"      hook: {h['hook_text']}")
    return "\n".join(lines)


def resolve_cookies(cli_value: str | None, env: Mapping[str, str] | None = None) -> str:
    """Validate the cookies file and export it as CLIPPER_COOKIES.

    The section downloader discovers cookies on its own (cwd / app dir), so
    exporting the resolved path makes every stage use the file that was validated.
    """
    env = os.environ if env is None else env
    candidate = cli_value or env.get("CLIPPER_COOKIES") or "cookies.txt"
    from .cookies import validate_cookies

    ok, error = validate_cookies(candidate)
    if not ok:
        raise config.ConfigError(f"{error}\n(looked for: {candidate})")
    resolved = str(Path(candidate).resolve())
    os.environ["CLIPPER_COOKIES"] = resolved
    return resolved


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def prompt_and_window_settings(args: argparse.Namespace) -> dict[str, Any]:
    """The highlight prompt plus the long-video windowing options, as the ``ai`` dict keys
    upstream's session code reads."""
    if args.window_minutes <= 0 or args.overlap_minutes < 0 or args.overlap_minutes >= args.window_minutes:
        raise ValueError("--window-minutes must be positive and larger than --overlap-minutes")
    return {
        # --prompt-file wins over --profile
        "system_message": (
            load_prompt_file(args.prompt_file)
            if args.prompt_file
            else profiles.get_profile_prompt(args.profile)
        ),
        "window_seconds": args.window_minutes * 60,
        "overlap_seconds": args.overlap_minutes * 60,
        "rerank": not args.no_rerank,
        "drama_share": resolve_drama_share(args),
    }


DRAMA_SHARE_HELP = (
    "how many of the kept clips must be drama scenes: 6/8, 75%% or 0.75 (default 75%%, so 6 of 8, for the "
    "viral profile; also $CLIPPER_DRAMA_SHARE). The rest may be anything. 0 turns the drama check off"
)


def resolve_drama_share(args: argparse.Namespace, env: Mapping[str, str] | None = None) -> float | None:
    """The share of kept clips that must be drama scenes, or None when the drama check is off.

    On by default (75%, so 6 of 8) for the ``viral`` profile with its own prompt, because that is
    what this account is for. ``--drama-share`` or $CLIPPER_DRAMA_SHARE turns it on elsewhere, sets
    a different bar (6/8, 75% or 0.75), or switches it off with 0.
    """
    env = os.environ if env is None else env
    raw = getattr(args, "drama_share", None)
    if raw is None or str(raw).strip() == "":
        raw = (env.get("CLIPPER_DRAMA_SHARE") or "").strip() or None
    if raw is None:
        own_viral_prompt = (
            getattr(args, "profile", profiles.DEFAULT_PROFILE) == "viral" and not getattr(args, "prompt_file", None)
        )
        return drama.DEFAULT_SHARE if own_viral_prompt else None
    return drama.parse_share(raw) or None


def _find(args: argparse.Namespace) -> dict[str, Any]:
    cfg = config.load_ai_config()
    for note in cfg.notes:  # settings left over from another service, ignored: say so once per run
        _log(f"Note: {note}")
    _log(f"AI: {cfg.describe()}")
    ai = cfg.as_dict()
    ai.update(prompt_and_window_settings(args))
    source = sources.classify(args.url)  # a video file needs no YouTube login, so its cookies are not asked for
    cookies = resolve_cookies(args.cookies) if source.needs_cookies else ""

    from .session import find_highlights_only

    session = find_highlights_only(
        url=args.url,
        num_clips=args.clips,
        subtitle_language=args.sub_lang,
        output_dir=args.out,
        cookies_path=cookies,
        ai=ai,
        user_direction=args.direction,
        output_language=args.out_language,
        log=_log,
    )
    print("\nHighlights:")
    print(format_highlights(session["highlights"]))
    share = ai.get("drama_share")
    if share is not None:
        print("\n" + drama.format_report(drama.check(session["highlights"], share)))
    return session


def _process(
    session_dir: str | Path,
    *,
    cookies: str | None,
    pick: str | None,
    top: int | None,
    reframe: str,
    background: str,
    captions: bool,
    hook: bool,
    lead_in: float | None,
    tail_out: float | None,
    social: bool = True,
    export: bool = False,
    export_to: str | None = None,
    open_after: bool = False,
    niche: str | None = None,
    trends_file: str | None = None,
    region: str | None = None,
    auto_trends: bool = True,
    refresh_trends: bool = False,
    creator: Any = None,
) -> dict[str, Any]:
    session = load_session(session_dir)
    chosen = select_highlights(session, pick=pick, top=top)
    # Read these before rendering, so a mistyped --trends path fails now, not after the render.
    niche_text = resolve_niche(niche, creator=creator)
    trends = (
        load_trends_for_run(
            trends_file,
            niche=niche_text,
            region=region,
            auto=auto_trends,
            refresh=refresh_trends,
            video_info=session.get("video_info"),
            creator=creator,
        )
        if social
        else None
    )
    requested_reframe = reframe
    reframe = resolve_reframe(requested_reframe)
    if requested_reframe == "auto" and reframe == "centered":
        _log("MediaPipe not installed: using --reframe centered (no face tracking)")
    source = sources.classify(session["url"])  # raises now, not after the first clip, if the video file has been moved away
    if source.needs_cookies:
        resolve_cookies(cookies)

    result = render_clips(
        url=session["url"],
        highlights=chosen,
        session_dir=session_dir,
        options=build_options(
            reframe=reframe, background=background, captions=captions, hook=hook
        ),
        # None falls back to upstream's defaults (1.5s lead-in, 2.5s tail-out).
        ai={"clip_padding": {"lead_in": lead_in, "tail_out": tail_out}},
    )
    print("\nClips:")
    for r in result["results"]:
        note = "  (already rendered, skipped)" if r.get("skipped") else ""
        print(f"  {r['output_path']}{note}")

    failed = result["failed"]
    if failed:
        print("\nNot rendered:")
        for f in failed:
            print(f"  {f['title']}: {f['error'][:200]}")
        hints = {h for h in (diagnostics.explain(f["error"]) for f in failed) if h}
        for hint in sorted(hints):
            print(f"  {hint}")
        print("Run the same command again to retry just these. Clips that are finished are skipped.")

    if social:
        failed_indexes = {f["clip_index"] for f in failed}
        rendered = [h for h in chosen if h.get("_highlight_index") not in failed_indexes]
        _generate_social(session_dir, session, rendered, niche=niche_text, trends=trends, creator=creator)
    if export or export_to or open_after:
        _export(session_dir, export_to, open_after)
    return result


def _numbered(log: Callable[[str], None], k: int, total: int) -> Callable[[str], None]:
    """The renderer numbers clips from 1 on every call. Given one clip at a time, number them properly."""

    def numbered(message: str) -> None:
        if k > 1 and message.startswith(("Clip padding:", "Reframe mode:")):
            return  # already said for the first clip
        if message.startswith("All 1 clips processed"):
            return
        log(message.replace("[1/1]", f"[{k}/{total}]").replace("Processing clip 1/1:", f"Processing clip {k}/{total}:"))

    return numbered


def _rendered_master(session_dir: str | Path, highlight: Mapping[str, Any]) -> Path | None:
    master = Path(session_dir) / "clips" / f"clip_{highlight['_highlight_index']:03d}" / "master.mp4"
    return master if master.is_file() else None


def render_clips(
    *,
    url: str,
    highlights: list[dict[str, Any]],
    session_dir: str | Path,
    options: dict[str, Any],
    ai: dict[str, Any],
) -> dict[str, Any]:
    """Render the chosen clips. If one fails, keep the others instead of losing the whole run.

    Normally this is one call to the renderer, exactly as upstream does it. If that call stops with an
    error, the clips before the failing one are already on disk, so the rest are rendered one at a time:
    the failing clip gets one more try only when the error looks like a problem with the download setup
    (and then with yt-dlp's full debug output, plus a printout of what it needs), and a failure never
    stops the clips after it. Returns ``{"results": [...], "failed": [...]}``.
    """
    from .clip_processor import process_selected_highlights

    def render(batch: list[dict[str, Any]], log: Callable[[str], None]) -> dict[str, Any]:
        return process_selected_highlights(
            url=url, highlights=batch, session_dir=str(session_dir), options=options, ai=ai, log=log
        )

    try:
        return {"results": render(highlights, _log)["results"], "failed": []}
    except Exception as exc:  # Ctrl-C is not an Exception, so it still stops everything
        stopped = exc

    message = str(stopped)
    _log(f"Rendering stopped: {message[:300]}")
    environment_error = diagnostics.looks_like_environment_error(message)
    if environment_error:
        for line in diagnostics.describe_environment(work_dir=str(session_dir)):
            _log(line)
        if diagnostics.certifi_problem() and diagnostics.repair_certifi():
            _log("certifi's certificate file had been forgotten in memory; it has been found again.")
        _log("Trying that clip once more, with yt-dlp's full debug output switched on.")

    def failure(highlight: Mapping[str, Any], error: Exception) -> dict[str, Any]:
        return {
            "clip_index": highlight["_highlight_index"],
            "title": highlight.get("title", "Untitled"),
            "error": str(error),
        }

    total = len(highlights)
    first_pending = next((h for h in highlights if _rendered_master(session_dir, h) is None), None)
    results: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for k, h in enumerate(highlights, 1):
        master = _rendered_master(session_dir, h)
        if master:  # finished before the failure
            results.append(
                {"clip_index": h["_highlight_index"], "output_path": str(master), "title": h.get("title", "")}
            )
            continue
        is_retry = h is first_pending
        if is_retry and not environment_error:
            failed.append(failure(h, stopped))  # it failed for its own reasons; running it again would fail the same way
            continue
        try:
            with _ytdlp_verbose(is_retry):
                results.extend(render([h], _numbered(_log, k, total))["results"])
        except Exception as exc:
            _log(f"Clip {k}/{total} failed: {str(exc)[:300]}")
            failed.append(failure(h, exc))
    return {"results": results, "failed": failed}


@contextlib.contextmanager
def _ytdlp_verbose(enabled: bool):
    """Switch on yt-dlp's full debug output (and error tracebacks) for the duration of the block."""
    previous = os.environ.get("CLIPPER_YTDLP_VERBOSE")
    if enabled:
        os.environ["CLIPPER_YTDLP_VERBOSE"] = "1"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("CLIPPER_YTDLP_VERBOSE", None)
        else:
            os.environ["CLIPPER_YTDLP_VERBOSE"] = previous


def resolve_niche(cli_value: str | None, env: Mapping[str, str] | None = None, creator: Any = None) -> str | None:
    """What the account is about: the option or ``CLIPPER_NICHE`` if given, else what the saved profile says (see creator.py)."""
    env = os.environ if env is None else env
    return (cli_value or env.get("CLIPPER_NICHE") or "").strip() or (creator.search_text() if creator else "") or None


def resolve_region(cli_value: str | None, env: Mapping[str, str] | None = None, creator: Any = None) -> str | None:
    env = os.environ if env is None else env
    return (cli_value or env.get("CLIPPER_REGION") or "").strip() or (creator.region if creator else "") or None


def saved_creator() -> Any:
    """The saved profile of the person using CLIPPER (empty if they never made one). Never raises."""
    from . import creator

    return creator.load()


def auto_trends_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Automatic trend research is experimental and OFF unless ``CLIPPER_AUTO_TRENDS`` is switched on.

    On the one account it was tried on, Alibaba's search returned only Chinese-language pages about
    TikTok in general, so by default nothing is researched and no failed attempts clutter a run.
    """
    env = os.environ if env is None else env
    return (env.get("CLIPPER_AUTO_TRENDS") or "").strip().lower() in ("1", "true", "yes", "on")


def live_trends_enabled(env: Mapping[str, str] | None = None) -> bool:
    """Live public feeds (see trend_feeds.py) are ON unless ``CLIPPER_LIVE_TRENDS`` is 0, false, no or off.

    They need no key and no login, are read at most every few hours, and a failure never stops a run.
    """
    env = os.environ if env is None else env
    return (env.get("CLIPPER_LIVE_TRENDS") or "1").strip().lower() not in ("0", "false", "no", "off")


def search_ai_config(env: Mapping[str, str] | None = None) -> dict[str, str] | None:
    """The AI settings for trend research: same key and endpoint, optionally a different model
    (``CLIPPER_SEARCH_MODEL``) in case the chat model does not support web search."""
    env = os.environ if env is None else env
    try:
        cfg = config.load_ai_config(env)
    except config.ConfigError:
        return None
    if cfg.is_claude:
        return None  # the search switches are other providers' (see search_problem)
    ai = cfg.as_dict()
    ai["model"] = (env.get("CLIPPER_SEARCH_MODEL") or "").strip() or ai["model"]
    return ai


def search_problem(env: Mapping[str, str] | None = None) -> str:
    """Why AI web research cannot run right now, in a sentence (for when ``search_ai_config`` is None)."""
    from . import llm

    try:
        cfg = config.load_ai_config(env)
    except config.ConfigError as exc:
        return str(exc)
    return llm.NO_CLAUDE_SEARCH if cfg.is_claude else "AI web research is not available with these settings."


def search_api(env: Mapping[str, str] | None = None) -> str:
    """Which route to use for web search: ``dashscope`` (Alibaba's native API) or ``compat``.

    ``CLIPPER_SEARCH_API`` can force either. Left unset, an Alibaba endpoint uses the native API,
    which returns the sources a search used (the OpenAI-compatible endpoint never does, per
    Alibaba's docs) and was confirmed to run searches on a real account; any other provider uses
    the OpenAI-compatible route. (Claude has no route: see ``search_problem``.)
    """
    from urllib.parse import urlparse

    env = os.environ if env is None else env
    value = (env.get("CLIPPER_SEARCH_API") or "auto").strip().lower() or "auto"
    if value not in ("auto", "compat", "dashscope"):
        raise config.ConfigError(f"CLIPPER_SEARCH_API must be 'auto', 'compat' or 'dashscope', not {value!r}")
    if value != "auto":
        return value
    host = urlparse(env.get("CLIPPER_BASE_URL") or "").hostname or ""
    return "dashscope" if host.endswith("aliyuncs.com") else "compat"


def load_trends_for_run(
    cli_value: str | None,
    env: Mapping[str, str] | None = None,
    *,
    niche: str | None = None,
    region: str | None = None,
    auto: bool = True,
    refresh: bool = False,
    video_info: Mapping[str, Any] | None = None,
    creator: Any = None,
):
    """Work out which trends the captions should use, and say what was found.

    In order: a file you named (``--trends`` / ``$CLIPPER_TRENDS``), then ``./trends.txt`` if you
    have filled it in, then the live public feeds (on by default; refreshed on their own every few
    hours), then the experimental AI web research if you switched it on. A path you asked for that
    does not exist is an error; nothing found is just a note, and captions are still written.
    """
    from . import trend_research
    from . import trends as trends_mod

    env = os.environ if env is None else env
    explicit = cli_value or env.get("CLIPPER_TRENDS")
    if explicit and not Path(explicit).is_file():
        raise FileNotFoundError(f"trends file not found: {explicit}")

    loaded = trends_mod.load_trends(explicit)
    if trends_mod.is_unedited_template(loaded):
        _log(f"{loaded.path} is still the unedited template, so it is being ignored.")
        loaded = None
    if loaded:
        _log(trends_mod.describe(loaded, explicit))
        return loaded

    # Live public feeds: on by default, cached for a few hours, and never able to stop a run.
    # --no-auto-trends turns them off for this run.
    if auto and live_trends_enabled(env):
        from . import trend_feeds

        found = trend_feeds.auto_feeds(
            niche=niche, region=resolve_region(region, env, creator), video_info=video_info, force=refresh, log=_log, env=env,
            topics=creator.topics if creator else (), category=creator.news_category() if creator else None,
        )
        if found:
            _log(trends_mod.describe(found))
            return found

    # The experimental AI web research runs if it is switched on (CLIPPER_AUTO_TRENDS=1), or if you
    # asked for a refresh right now and the live sources gave nothing; --no-auto-trends beats both.
    if auto and (refresh or auto_trends_enabled(env)):
        ai = search_ai_config(env)
        if ai:
            found = trend_research.auto_trends(
                ai,
                niche=niche,
                region=resolve_region(region, env, creator),
                force=refresh,
                log=_log,
                api=search_api(env),
            )
            _log(trends_mod.describe(found))
            return found
        _log(search_problem(env))  # wanted, but it cannot be done (no key, or Claude, which has no search route)
        _log(trends_mod.describe(None, explicit))
        return None
    return None  # research is off and there is no list: nothing to report on every run


def _generate_social(
    session_dir: str | Path,
    session: Mapping[str, Any],
    chosen: list[dict[str, Any]],
    *,
    ai: Mapping[str, Any] | None = None,
    force: bool = False,
    niche: str | None = None,
    trends: Any = None,
    creator: Any = None,
) -> int:
    """Write a title, caption and hashtags for each chosen clip. Returns how many were written.

    A failure here never fails the run: the clips are already rendered by this point.
    """
    from . import social as social_mod

    if ai is None:
        try:
            ai = config.load_ai_config().as_dict()
        except config.ConfigError:
            _log("Skipping titles and captions: no AI key configured (set CLIPPER_API_KEY).")
            return 0

    language = session.get("output_language_name") or "the same language as the transcript"
    written = 0
    for h in chosen:
        index = h["_highlight_index"]
        if not force and social_mod.load_social(session_dir, index):
            continue
        try:
            copy = social_mod.generate_social_copy(h, ai, language=language, niche=niche, trends=trends, creator=creator)
        except Exception as exc:  # noqa: BLE001
            _log(f"Could not write a caption for clip {index + 1}: {str(exc)[:200]}")
            continue
        social_mod.save_social(session_dir, index, copy)
        written += 1
        _log(f"Clip {index + 1}: {copy['title']}\n   {social_mod.caption_line(copy)}")
        for variant in copy.get("variants", [])[1:]:
            _log(f"   alt ({variant['style']}): {variant['caption']}")
        if copy.get("pinned_comment"):
            _log(f"   pinned comment: {copy['pinned_comment']}")
        if copy.get("trend_tags_used"):
            _log(f"   uses trending tag(s): {', '.join('#' + t for t in copy['trend_tags_used'])}")
    return written


def _export(session_dir: str | Path, dest: str | None, open_after: bool) -> None:
    from . import export as export_mod

    result = export_mod.export_clips(session_dir, dest)
    print(f"\nExported {len(result.clips)} clip(s) to: {result.dest}")
    print("   Each clip has a matching .txt (same name) with its caption and hashtags; captions.txt has them all.")
    print("   review.csv is the review sheet.")
    if sys.platform == "darwin":
        print("   To AirDrop: select the clips in Finder, then Share > AirDrop.")
    if open_after and not export_mod.reveal(result.dest):
        print(f"   (could not open the folder automatically; it is at {result.dest})")


def _cmd_find(args: argparse.Namespace) -> int:
    session = _find(args)
    print(f"\nSession: {session['session_dir']}")
    print(f"Next:    clipper process {session['session_dir']} --top {DEFAULT_TOP}")
    return 0


def _process_options(args: argparse.Namespace) -> dict[str, Any]:
    """The rendering and delivery options shared by `process` and `run`."""
    return dict(
        cookies=args.cookies,
        reframe=args.reframe,
        background=args.background,
        captions=not args.no_captions,
        hook=not args.no_hook,
        lead_in=args.lead_in,
        tail_out=args.tail_out,
        social=not args.no_social,
        export=args.export,
        export_to=args.export_to,
        open_after=args.open,
        niche=args.niche,
        trends_file=args.trends,
        region=args.region,
        auto_trends=not args.no_auto_trends,
        refresh_trends=args.refresh_trends,
    )


def _cmd_process(args: argparse.Namespace) -> int:
    result = _process(args.session_dir, pick=args.pick, top=args.top, creator=saved_creator(), **_process_options(args))
    return 1 if result["failed"] else 0


def _cmd_run(args: argparse.Namespace) -> int:
    session = _find(args)
    result = _process(session["session_dir"], pick=None, top=args.top, creator=saved_creator(), **_process_options(args))
    return 1 if result["failed"] else 0


def _cmd_social(args: argparse.Namespace) -> int:
    session = load_session(args.session_dir)
    chosen = select_highlights(session, pick=args.pick, top=args.top)
    ai = config.load_ai_config().as_dict()
    creator = saved_creator()
    niche = resolve_niche(args.niche, creator=creator)
    written = _generate_social(
        args.session_dir,
        session,
        chosen,
        ai=ai,
        force=args.force,
        niche=niche,
        creator=creator,
        trends=load_trends_for_run(
            args.trends,
            niche=niche,
            region=args.region,
            auto=not args.no_auto_trends,
            refresh=args.refresh_trends,
            video_info=session.get("video_info"),
            creator=creator,
        ),
    )
    if written == 0:
        print("Nothing new to write (use --force to regenerate existing captions).")
    return 0


def _cmd_trends(args: argparse.Namespace) -> int:
    from . import trends as trends_mod

    path = args.file or os.environ.get("CLIPPER_TRENDS") or trends_mod.DEFAULT_TRENDS_FILE
    if args.init_sites:
        from . import trend_sites

        created = trend_sites.init_template()
        print(f"Created {created}.")
        print("Open it, add the trend or virality websites you use (one address per line), and save.")
        print("Then `clipper trends --live` shows whether each one could be read.")
        return 0
    if args.init:
        created = trends_mod.init_template(path)
        print(f"Created {created}.")
        print("Open it, replace the examples with what is trending right now, and save.")
        print("Where to look: TikTok Creative Center > Trends")
        print("  https://ads.tiktok.com/help/article/how-to-use-trends")
        print("(You do not need this file: captions are written without trends too.)")
        return 0

    from . import trend_research

    creator = saved_creator()
    niche = resolve_niche(args.niche, creator=creator)
    region = resolve_region(args.region, creator=creator)

    if args.diagnose:
        ai = search_ai_config()
        if ai is None:
            raise config.ConfigError(search_problem())
        for line in trend_research.diagnose(ai, niche=niche, region=region, api=search_api()):
            print(line)
        return 0

    if args.live:
        from . import trend_feeds

        found = trend_feeds.auto_feeds(
            niche=niche, region=region, force=True, log=_log, topics=creator.topics, category=creator.news_category()
        )
        if found is None:
            print("Nothing could be read. Check your internet connection and try again; the lines above say which source failed.")
            return 1
        print(trends_mod.describe(found))
        print(found.text)
        return 0

    manual = trends_mod.load_trends(path)
    if trends_mod.is_unedited_template(manual):
        manual = None
    if manual:
        print(trends_mod.describe(manual, path))
        print(f"Hashtags it will offer the model: {', '.join(f'#{t}' for t in manual.hashtags) or '(none)'}")
        print("(A trends file you wrote takes priority over automatic research.)")
        return 0

    cache_file = trend_research.cache_path(niche, region)
    if args.refresh:
        ai = search_ai_config()
        if ai is None:
            raise config.ConfigError(search_problem())
        trend_research.auto_trends(ai, niche=niche, region=region, force=True, log=_log, api=search_api())
    report = trend_research.load_cache(cache_file)
    if report is None:
        print(trends_mod.describe(None, path))
        return 1 if args.refresh else 0
    print(trends_mod.describe(trend_research.to_trends(report)))
    _print_report(report)
    return 0


ME_OPTIONS = {
    "niches": "niches", "about": "about", "topics": "topics", "country": "region", "platforms": "platforms", "hashtags": "hashtags",
    "brand_tag": "brand_tag", "voice": "voice", "avoid": "avoid", "cta": "call_to_action", "posts_per_week": "posts_per_week",
}


def _cmd_me(args: argparse.Namespace) -> int:
    from . import creator, niches

    if args.list:
        group = ""
        for niche in niches.PACKS:
            if niche.group != group:
                group = niche.group
                print(f"\n{group}")
            print(f"  {niche.id:20} {niche.label}: {niche.blurb}")
        print("\nExample: clipper me --niches gaming-funny --topics \"GTA 6, Fortnite\" --country \"United States\"")
        return 0
    given = {key: getattr(args, name) for name, key in ME_OPTIONS.items() if getattr(args, name) is not None}
    if args.clear:
        try:
            had = creator.forget()
        except OSError as exc:
            raise ValueError(f"could not delete {creator.path()}: {exc.strerror or exc}") from None
        print("Forgot everything saved." if had else "Nothing was saved.")
        return 0
    current = creator.load()
    if given:
        merged = {**current.as_dict(), **given}
        if "about" in given and "niches" not in given and not current.niches:
            merged["niches"] = [n.id for n in niches.match(given["about"])[: niches.MAX_NICHES]]  # a match to start from, shown below
        try:
            current = creator.clean(merged)
        except creator.CreatorError as exc:
            raise ValueError(str(exc)) from None
        try:
            where = creator.save(current)
        except OSError as exc:
            raise ValueError(f"could not save to {creator.path()}: {exc.strerror or exc}") from None
        print(f"Saved to {where}")
    packs = current.packs()
    print("Niches:         " + (" / ".join(f"{p.label} [{p.id}]" for p in packs) or "none chosen (clipper me --list shows the choices)"))
    print(f"About:          {current.about or '-'}")
    print(f"Topics:         {', '.join(current.topics) or '-'}")
    print(f"Country:        {current.region or '- (trends are read for the United States)'}")
    print("Posts to:       " + ", ".join(creator.PLATFORMS[k] for k in current.platforms))
    print(f"Hashtags/clip:  {current.hashtags}" + (f", plus your own #{current.brand_tag}" if current.brand_tag else ""))
    print(f"Voice:          {current.voice or '-'}")
    print(f"Never use:      {', '.join(current.avoid) or '-'}")
    print(f"Call to action: {current.call_to_action or '-'}")
    print(f"Posts per week: {current.posts_per_week}")
    if not current.saved:
        print("\nNothing saved yet. Try: clipper me --niches gaming-funny --topics \"GTA 6\"   (or use My plan in the app)")
    return 0


def _cmd_plan(args: argparse.Namespace) -> int:
    from . import plan

    print(plan.build(saved_creator()).as_text())
    return 0


def _print_report(report: Any) -> None:
    print(f"\nResearched with {report.model or 'the configured model'} for: "
          f"{report.niche or 'general entertainment'}, {report.region or 'worldwide'}")
    if report.hashtags:
        print("  hashtags: " + " ".join(f"#{t}" for t in report.hashtags))
    for label, items in (("formats", report.formats), ("topics", report.topics)):
        for item in items:
            print(f"  {label[:-1]}: {item}")
    if report.refused:
        print("  request forms refused first (a simpler one was used):")
        for entry in report.refused:
            print(f"    - {entry}")
    if report.n_sources:
        print(f"  sources returned by the search: {report.n_sources}; items kept: matched to them; "
              f"dropped as unverifiable: {report.dropped}")
        for url in report.source_urls[:5]:
            print(f"    - {url}")
    else:
        print("  The search returned NO sources, so nothing could be checked and these items are "
              "UNVERIFIED. If they look wrong, keep CLIPPER_AUTO_TRENDS at 0 (the default) and write "
              "your own list with `clipper trends --init`.")


def _rejudge(session_dir: str | Path, session: dict[str, Any]) -> list[dict[str, Any]]:
    """Score a session's saved picks with the separate drama judgement and save the scores.

    One AI call. It reads the subtitle file the session kept, or else the text saved with each pick.
    """
    from . import windowing
    from .srt_parser import parse_srt

    picks = [dict(h) for h in session.get("highlights") or []]
    ai = config.load_ai_config().as_dict()
    lines: list[Any] = []
    srt_files = sorted((Path(session_dir) / "_temp").glob("source.*.srt"))
    if srt_files:
        lines = windowing.parse_lines(parse_srt(str(srt_files[0])))
    if not lines:  # no subtitle file kept: the text saved with each pick is all there is
        for h in picks:
            start, end = windowing._span(h)
            text = " ".join(str(h.get("transcript_text") or "").split())
            lines.append(windowing.Line(start, end, text, text))
    judged, _ = windowing.rerank_candidates(picks, lines, ai, log=_log, with_drama=True)
    session["highlights"] = judged
    (Path(session_dir) / "session_data.json").write_text(
        json.dumps(session, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    _log("Saved the scores to session_data.json (clipper process --top now picks the most dramatic first).")
    return judged


def _cmd_check(args: argparse.Namespace) -> int:
    session = load_session(args.session_dir)
    raw = args.drama_share or os.environ.get("CLIPPER_DRAMA_SHARE")
    share = drama.parse_share(raw) if raw else drama.DEFAULT_SHARE
    highlights = _rejudge(args.session_dir, session) if args.rejudge else session.get("highlights") or []
    report = drama.check(highlights, share)
    print(drama.format_report(report))
    return 0 if report.passed else 1


def _cmd_review(args: argparse.Namespace) -> int:
    from . import review

    path = review.write_review_csv(args.session_dir, args.out)
    print(f"Review sheet: {path}")
    print("\nTo rate the picks in Google Sheets:")
    print("  1. Go to sheets.google.com and choose File > Import > Upload, then pick this file.")
    print("  2. Fill the my_rating column (1-10) for the clips you have judged.")
    print("  3. File > Download > Comma-separated values, then run:  clipper eval <that file>")
    return 0


def _drive_file_id(text: str) -> str:
    """The Drive file id in a share link, ``drive:<id>`` or a bare id."""
    if sources.DRIVE_ID.fullmatch(text.strip()):
        return text.strip()
    source = sources.classify(text)
    if source.kind != "drive":
        raise ValueError("That isn't a Google Drive file. Give a Drive link, drive:<id>, or the file id that `clipper drive ls` shows.")
    return source.ref


def _cmd_drive(args: argparse.Namespace) -> int:
    from . import drive as drive_module, oauth

    store = oauth.TokenStore(oauth.default_store_path())
    action = args.drive_action
    if action == "status":
        print(oauth.status(store)["message"])
        return 0
    if action == "logout":
        print(oauth.disconnect(store))
        return 0

    client = oauth.load_client()  # says how to set it up if the client ID and secret are missing
    if action == "login":
        import webbrowser

        tokens = oauth.login_in_browser(
            oauth.Logins(client, store), open_url=(lambda address: False) if args.no_browser else webbrowser.open, log=_log
        )
        print(f"Connected{' as ' + tokens.email if tokens.email else ''}. See your videos with:  clipper drive ls")
        return 0

    drive = drive_module.Drive(oauth.GoogleSession(client, store))
    if action == "ls":
        files, more = drive.list_videos(search=args.search or "", page_size=args.limit)
        if not files:
            print("No videos found in your Google Drive" + (f" matching '{args.search}'." if args.search else "."))
            return 0
        for f in files:
            length = f"{int(f.duration) // 3600}h{int(f.duration) % 3600 // 60:02d}m" if f.duration and f.duration >= 3600 else (f"{int(f.duration) // 60}m{int(f.duration) % 60:02d}s" if f.duration else "")
            size = f"{f.size / 1e9:.1f} GB" if f.size and f.size >= 1e8 else (f"{(f.size or 0) / 1e6:.0f} MB")
            print(f"  {f.id}  {size:>8}  {length:>7}  {f.modified[:10]}  {f.name}")
        print("\nClip one with:  clipper run drive:<id>" + ("   (more videos match: use --search to narrow them down)" if more else ""))
        return 0
    path = drive.download(_drive_file_id(args.file), Path(args.out) / "uploads", _log)
    print(f"\nSaved: {path}\nClip it with:  clipper run {shlex.quote(str(path))}")
    return 0


def _show_shorts_post(post: Any) -> None:
    print(f"Title:       {post.title}")
    if post.description:
        print("Description:")
        for line in post.description.splitlines():
            print(f"  {line}" if line else "")
    if post.tags:
        print(f"Tags:        {', '.join(post.tags)}")


def _cmd_youtube(args: argparse.Namespace) -> int:
    """Connect YouTube and publish one finished clip as a Short. This is the only place that builds the uploader: nothing is posted unless
    this command is run for that clip, and it is private unless the person says otherwise and confirms it."""
    from . import oauth, youtube as yt

    service = oauth.YOUTUBE
    store = oauth.TokenStore(oauth.default_store_path(service=service))
    action = args.youtube_action
    if action == "status":
        print(oauth.status(store, service=service)["message"])
        return 0
    if action == "logout":
        print(oauth.disconnect(store, service))
        return 0
    if action == "login":
        import webbrowser

        client = oauth.load_client(service=service)  # says how to set it up if the client ID and secret are missing
        oauth.login_in_browser(
            oauth.Logins(client, store, service=service), open_url=(lambda address: False) if args.no_browser else webbrowser.open, log=_log
        )
        print("Connected to YouTube. Publish a clip with:  clipper youtube upload <session folder> --clip 1")
        return 0

    index = args.clip - 1
    if index < 0:
        raise ValueError("--clip counts from 1: the number at the start of the clip's file name.")
    post = yt.clip_post(args.session_dir, index)
    if action == "preview":
        _show_shorts_post(post)
        print("\nNothing was uploaded. Upload it with:  clipper youtube upload " + f"{shlex.quote(str(args.session_dir))} --clip {args.clip}")
        return 0

    video = yt.clip_file(args.session_dir, index)
    if not video.is_file():
        raise ValueError(f"Clip {args.clip} isn't made yet. Make it with: clipper process {shlex.quote(str(args.session_dir))} --pick {args.clip}")
    privacy = yt.check_privacy(args.privacy)
    if privacy == "public" and not args.confirm_public:
        raise ValueError("Public means anyone can watch it straight away. Add --confirm-public to say that is what you want, or leave --privacy out to upload it as private.")
    before = yt.load_record(args.session_dir, index)
    if before and not args.again:
        raise ValueError(
            f"Clip {args.clip} was already uploaded ({before['privacy']}): {before['url']}\nAdd --again to upload it a second time."
        )
    _show_shorts_post(post)
    print()
    session = oauth.GoogleSession(oauth.load_client(service=service), store, service=service)
    result = yt.Uploader(session).upload(video, post, privacy=privacy, notify=args.notify, log=_log)
    try:
        yt.save_record(args.session_dir, index, result)
    except OSError as exc:  # the video is up; only the note that says so could not be written
        print(f"(Could not write the note that this clip was uploaded: {exc})", file=sys.stderr)
    print(f"\nUploaded as {result.privacy}: {result.url}")
    if result.privacy != privacy:
        print(f"YouTube made it {result.privacy}, not {privacy}.")
    if result.privacy != "public":
        print(f"Check it, and make it public when you are happy with it, in YouTube Studio: {result.studio_url}")
    return 0


def _cmd_export(args: argparse.Namespace) -> int:
    _export(args.session_dir, args.to, args.open)
    return 0


def _cmd_eval(args: argparse.Namespace) -> int:
    from . import evaluation

    rated = evaluation.load_rated(args.csv)
    print(evaluation.format_report(evaluation.evaluate(rated, good=args.good, k=args.k)))
    return 0

def _cmd_gui(args: argparse.Namespace) -> int:
    from .gui import server

    return server.serve(Path.cwd(), args.out, port=args.port, open_browser=not args.no_browser)


def _ffmpeg_install_hint(platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return "Install it with: brew install ffmpeg"
    if platform.startswith("linux"):
        return "Install it with: sudo apt install ffmpeg (or your distro's package)"
    return "Install it from https://ffmpeg.org/download.html and put it on your PATH."


def _libass_hint(platform: str | None = None) -> str:
    platform = sys.platform if platform is None else platform
    if platform == "darwin":
        return (
            "Some Homebrew builds lack libass: try `brew install ffmpeg-full` and put its bin "
            "directory first on your PATH."
        )
    return "Install an ffmpeg build with libass enabled (most distro packages have it)."


def _face_model_path() -> Path | None:
    """The MediaPipe face model if it is already on disk (bundled or cached), else None."""
    from .helpers import _find_bundled, _get_app_dir

    bundled = _find_bundled("models/face_landmarker.task")
    if bundled:
        return Path(bundled)
    cached = _get_app_dir() / "models" / "face_landmarker.task"
    return cached if cached.exists() else None


def _probe_face_landmarker(model_path: Path) -> None:
    """Create and close a FaceLandmarker; raises if MediaPipe's native libs can't load."""
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision

    options = vision.FaceLandmarkerOptions(
        base_options=mp_python.BaseOptions(model_asset_path=str(model_path)),
        running_mode=vision.RunningMode.IMAGE,
        num_faces=1,
    )
    vision.FaceLandmarker.create_from_options(options).close()


def _cmd_doctor(args: argparse.Namespace) -> int:
    rows: list[tuple[str, str]] = []

    def ok(msg: str) -> None:
        rows.append(("ok", msg))

    def warn(msg: str) -> None:
        rows.append(("WARN", msg))

    def fail(msg: str) -> None:
        rows.append(("FAIL", msg))

    if sys.version_info >= (3, 11):
        ok(f"Python {sys.version.split()[0]}")
    else:
        fail(f"Python {sys.version.split()[0]}: 3.11+ required")

    from .helpers import get_deno_path, get_ffmpeg_path

    ffmpeg = get_ffmpeg_path()
    try:
        version = subprocess.run([ffmpeg, "-version"], capture_output=True, text=True, timeout=15)
        ok((version.stdout.splitlines() or ["ffmpeg"])[0])
        filters = subprocess.run(
            [ffmpeg, "-hide_banner", "-filters"], capture_output=True, text=True, timeout=15
        ).stdout
        if " ass " in filters or " subtitles " in filters:
            ok("ffmpeg has libass (captions can be burned in)")
        else:
            fail(f"ffmpeg has no libass, so captions cannot be burned in. {_libass_hint()}")
    except (OSError, subprocess.SubprocessError) as exc:
        fail(f"ffmpeg not runnable ({ffmpeg}): {exc}. {_ffmpeg_install_hint()}")

    # CLIPPER: which encoder every render step will use (see encoding.py). On a laptop the hardware one is what makes
    # a clip take a minute instead of many; tried with a test frame, so this says what will really happen.
    from . import encoding

    encoder = encoding.choose()
    if encoder.hardware:
        ok(f"video encoder: {encoder.name}, built into this computer ({encoder.reason})")
    else:
        warn(f"video encoder: libx264 on the CPU, which is slow on a laptop ({encoder.reason})")

    for module, purpose in (
        ("yt_dlp", "downloads"),
        ("cv2", "video frames"),
        ("numpy", "arrays"),
        ("PIL", "hook text"),
        ("openai", "LLM client"),
    ):
        try:
            mod = importlib.import_module(module)
            if module == "yt_dlp":
                ok(f"yt-dlp {mod.version.__version__}")
            else:
                ok(f"{module} imports ({purpose})")
        except Exception as exc:  # noqa: BLE001 - report any import-time failure
            fail(f"{module} failed to import ({purpose}): {exc}")

    if _CA_FALLBACK:
        ok(f"TLS: this Python has no CA bundle, so CLIPPER is using certifi's ({_CA_FALLBACK})")
    else:
        paths = ssl.get_default_verify_paths()
        if paths.cafile or paths.capath or os.environ.get("SSL_CERT_FILE") or os.environ.get("SSL_CERT_DIR"):
            ok("TLS: CA certificates available")
        else:
            warn("TLS: no CA certificates found and certifi is missing; HTTPS downloads will fail. "
                 "Run: pip install certifi")

    if get_deno_path():
        ok("deno found")
    else:
        warn("deno not found; upstream logs that some YouTube formats may be unavailable without it")

    model_path = _face_model_path()
    if not mediapipe_available():
        warn(
            "mediapipe not installed: face tracking is off and `--reframe auto` uses centered. "
            "To enable it: pip install 'clipper[face]' (Apple Silicon, or Python 3.9-3.12 on "
            "Intel Macs)"
        )
    elif model_path is None:
        warn(
            "MediaPipe face model not cached; `--reframe face` downloads it on first use "
            "from storage.googleapis.com (`--reframe centered` needs no model)"
        )
    else:
        try:
            # Importing mediapipe succeeds without its native libraries; only creating
            # the landmarker loads them, so this is the check that matters.
            _probe_face_landmarker(model_path)
            ok("face tracking runtime works (MediaPipe face model loads)")
        except Exception as exc:  # noqa: BLE001
            warn(
                f"face tracking unavailable: {str(exc)[:200]}. `--reframe centered` still works. "
                "On Debian/Ubuntu this is usually: apt install libegl1 libgles2"
            )

    cfg = None
    try:
        cfg = config.load_ai_config()
        ok(f"AI: {cfg.describe()}")
        for note in cfg.notes:
            warn(note)
    except config.ConfigError as exc:
        warn(str(exc))

    from . import transcribe

    listening = transcribe.status()
    (ok if listening["ok"] else warn)(listening["message"])

    from . import oauth

    google = oauth.status(oauth.TokenStore(oauth.default_store_path()))
    ok(google["message"] if google["configured"] else "Google Drive: not set up (optional, for clipping videos straight from Drive; the README has the steps)")
    shorts_link = oauth.status(oauth.TokenStore(oauth.default_store_path(service=oauth.YOUTUBE)), service=oauth.YOUTUBE)
    ok(shorts_link["message"] if shorts_link["configured"] else "YouTube: not set up (optional, for publishing clips to your channel as Shorts; the README has the steps)")

    if args.check_ai and cfg and cfg.is_claude:
        try:
            from . import claude_client

            text, usage = claude_client.from_ai(cfg.as_dict(), "Reply with the single word: ok", max_tokens=5)
            ok(f"Claude answered: {text!r} ({usage['prompt_tokens']} tokens in, {usage['completion_tokens']} out)")
        except Exception as exc:  # noqa: BLE001
            fail(f"AI endpoint call failed: {str(exc)[:500]}")
    elif args.check_ai and cfg:
        try:
            from openai import OpenAI

            client = OpenAI(api_key=cfg.api_key, base_url=cfg.base_url, timeout=30, max_retries=1)
            reply = client.chat.completions.create(
                model=cfg.model,
                messages=[{"role": "user", "content": "Reply with the single word: ok"}],
                max_tokens=5,
            )
            ok(f"AI endpoint answered: {reply.choices[0].message.content!r}")
        except Exception as exc:  # noqa: BLE001
            fail(f"AI endpoint call failed: {str(exc)[:300]}")
    elif args.check_ai:
        warn("--check-ai skipped: no AI config")

    cookies = os.environ.get("CLIPPER_COOKIES") or "cookies.txt"
    if Path(cookies).is_file():
        from .cookies import validate_cookies

        valid, error = validate_cookies(cookies)
        (ok if valid else fail)(f"cookies: {cookies}" if valid else f"cookies: {error}")
    else:
        warn(f"cookies file not found ({cookies}); `find` and `process` need one")

    for level, msg in rows:
        print(f"  [{level:<4}] {msg}")
    return 1 if any(level == "FAIL" for level, _ in rows) else 0


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clipper",
        description="Turn long videos into vertical 9:16 short-form clips.",
        epilog="Built on top of yt-short-clipper by Aji Prakoso (jipraks), MIT licensed: "
        "https://github.com/jipraks/yt-short-clipper",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    def add_cookies(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--cookies",
            help="YouTube cookies.txt (default: $CLIPPER_COOKIES, then ./cookies.txt)",
        )

    def add_social_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--niche",
            help="what your account is about, e.g. 'reality TV drama' (default: $CLIPPER_NICHE); "
            "keeps hashtags and wording consistent",
        )
        sp.add_argument(
            "--trends",
            metavar="FILE",
            help="your own file of what is trending (default: $CLIPPER_TRENDS, then ./trends.txt). "
            "Without one, captions use general best practice unless you switch on the experimental "
            "web research (CLIPPER_AUTO_TRENDS=1); see `clipper trends`",
        )
        sp.add_argument(
            "--region",
            help="where your audience is, e.g. 'United States' or 'UK' (default: $CLIPPER_REGION, "
            "else worldwide English-language); used when researching trends",
        )
        sp.add_argument(
            "--no-auto-trends",
            action="store_true",
            help="do not research trends this run, even if CLIPPER_AUTO_TRENDS=1",
        )
        sp.add_argument(
            "--refresh-trends",
            action="store_true",
            help="read the live trend feeds now, instead of using the result saved in the last few hours",
        )

    def add_find_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "url",
            metavar="LINK_OR_FILE",
            help="a YouTube link, or a video file on this computer (a stream recording, say). A file is listened to, "
            "so it needs speech-to-text: see CLIPPER_STT_API_KEY in .env.example",
        )
        sp.add_argument("--clips", type=int, default=5, help="how many highlights to request (default 5)")
        sp.add_argument("--sub-lang", default="en", help="subtitle language to fetch (default en)")
        sp.add_argument(
            "--direction",
            help="free-text steer for the highlight model, e.g. 'skip the intro; use 12:30 - 13:40'",
        )
        sp.add_argument(
            "--out-language", default="auto", help="language for titles/hooks (default: follow the video)"
        )
        sp.add_argument(
            "--profile",
            choices=profiles.PROFILE_NAMES,
            default=profiles.DEFAULT_PROFILE,
            help="what to look for: viral = drama, arguments, scandal, wild/WTF moments, funny "
            "punchlines, roasts, spicy-but-appropriate, emotion (default); podcast = upstream's prompt",
        )
        sp.add_argument(
            "--prompt-file",
            help="custom highlight prompt (overrides --profile); must contain {transcript} and {num_clips}",
        )
        sp.add_argument(
            "--window-minutes",
            type=float,
            default=DEFAULT_WINDOW_SECONDS / 60,
            help="long videos are scored in windows of this length (default 30)",
        )
        sp.add_argument(
            "--overlap-minutes",
            type=float,
            default=DEFAULT_OVERLAP_SECONDS / 60,
            help="overlap between windows, so a moment on a boundary is not cut in half (default 2)",
        )
        sp.add_argument(
            "--no-rerank",
            action="store_true",
            help="skip the final call that re-scores all windows' picks on one shared scale "
            "(ignored while the drama check is on, because that call is what judges the drama)",
        )
        sp.add_argument("--drama-share", metavar="SHARE", help=DRAMA_SHARE_HELP)
        sp.add_argument("--out", default=DEFAULT_OUT, help=f"output folder (default ./{DEFAULT_OUT})")
        add_cookies(sp)

    def add_process_args(sp: argparse.ArgumentParser) -> None:
        sp.add_argument(
            "--reframe",
            choices=["auto", "face", "centered", "original"],
            default="auto",
            help="auto = face tracking if MediaPipe is installed, else centered (default)",
        )
        sp.add_argument(
            "--background",
            choices=["black", "blurred"],
            default="blurred",
            help="behind the video when --reframe centered: a blurred copy of it (default) or black bars",
        )
        sp.add_argument("--no-captions", action="store_true", help="skip word-by-word captions")
        sp.add_argument("--no-hook", action="store_true", help="skip the hook text overlay")
        sp.add_argument(
            "--no-social", action="store_true", help="skip the title, caption and hashtags for each clip"
        )
        add_social_args(sp)
        sp.add_argument(
            "--export",
            action="store_true",
            help="afterwards copy the clips into one folder (default ~/Desktop/clipper-exports/<session>)",
        )
        sp.add_argument("--export-to", metavar="DIR", help="like --export, into this folder")
        sp.add_argument("--open", action="store_true", help="after exporting, open the folder in Finder")
        sp.add_argument("--lead-in", type=float, help="seconds added before each clip (default 1.5)")
        sp.add_argument("--tail-out", type=float, help="seconds added after each clip (default 2.5)")

    doctor = sub.add_parser("doctor", help="check ffmpeg, libraries, and configuration")
    doctor.add_argument("--check-ai", action="store_true", help="make one tiny call to the AI endpoint")
    doctor.set_defaults(func=_cmd_doctor)

    find = sub.add_parser("find", help="download subtitles and ask the AI for highlights")
    add_find_args(find)
    find.set_defaults(func=_cmd_find)

    process = sub.add_parser("process", help="render clips from a session made by `find`")
    process.add_argument("session_dir")
    group = process.add_mutually_exclusive_group()
    group.add_argument("--pick", help="1-based clip numbers, e.g. 1,3-4 (default: all)")
    group.add_argument("--top", type=int, help="render only the N highest-scoring clips")
    add_cookies(process)
    add_process_args(process)
    process.set_defaults(func=_cmd_process)

    run = sub.add_parser("run", help="find highlights, then render the top ones")
    add_find_args(run)
    run.add_argument(
        "--top", type=int, default=DEFAULT_TOP, help=f"render the N best clips (default {DEFAULT_TOP})"
    )
    add_process_args(run)
    run.set_defaults(func=_cmd_run)

    social = sub.add_parser("social", help="write a title, caption and hashtags for each clip")
    social.add_argument("session_dir")
    social_group = social.add_mutually_exclusive_group()
    social_group.add_argument("--pick", help="1-based clip numbers, e.g. 1,3-4 (default: all)")
    social_group.add_argument("--top", type=int, help="only the N highest-scoring clips")
    social.add_argument("--force", action="store_true", help="regenerate captions that already exist")
    add_social_args(social)
    social.set_defaults(func=_cmd_social)

    trends = sub.add_parser(
        "trends", help="show or create the file of current trends that captions draw on"
    )
    trends.add_argument("--init", action="store_true", help="create a template for your own trends file")
    trends.add_argument(
        "--refresh", action="store_true", help="research trends now (web search) and show what it found and how well it checked out"
    )
    trends.add_argument(
        "--diagnose",
        action="store_true",
        help="test each web-search request form on its own and show exactly what came back "
        "(a few small AI calls; writes nothing)",
    )
    trends.add_argument(
        "--init-sites",
        action="store_true",
        help="create trend_sites.txt, where you list trend or virality websites for CLIPPER to read as well",
    )
    trends.add_argument(
        "--live",
        action="store_true",
        help="read the live public feeds now (Google Trends, Wikipedia, search suggestions), say how each "
        "one went, and save the result. This is what runs on its own every few hours",
    )
    trends.add_argument("--niche", help="what your account is about (default: $CLIPPER_NICHE)")
    trends.add_argument("--region", help="where your audience is (default: $CLIPPER_REGION)")
    trends.add_argument("--file", metavar="FILE", help="your own file (default: $CLIPPER_TRENDS, then ./trends.txt)")
    trends.set_defaults(func=_cmd_trends)

    me = sub.add_parser("me", help="see or change who you are (niche, topics, country, hashtags) so captions and trends fit you")
    me.add_argument("--niches", help="up to three, comma separated; `clipper me --list` shows the choices")
    me.add_argument("--list", action="store_true", help="list the niches you can pick")
    me.add_argument("--about", help="what your account is about, in your words")
    me.add_argument("--topics", help="the games, shows or people you cover, comma separated (up to 6)")
    me.add_argument("--country", help="where your audience is, e.g. 'United States' or 'uk'")
    me.add_argument("--platforms", help="where you post: tiktok, reels, shorts (comma separated)")
    me.add_argument("--hashtags", help="hashtags per clip, 3 to 5 (default 4)")
    me.add_argument("--brand-tag", help="your own hashtag, put on every clip")
    me.add_argument("--voice", help="how you talk, in a sentence, so captions sound like you")
    me.add_argument("--avoid", help="words or tags to never use, comma separated")
    me.add_argument("--cta", help="what your pinned comment can point to, e.g. 'Full stream on my channel'")
    me.add_argument("--posts-per-week", help="how many clips a week you want to post (default 5)")
    me.add_argument("--clear", action="store_true", help="forget everything saved")
    me.set_defaults(func=_cmd_me)

    plan = sub.add_parser("plan", help="print your plan: what to clip, how to write each post, what a week looks like")
    plan.set_defaults(func=_cmd_plan)

    check = sub.add_parser(
        "check",
        help="check that most of a session's picks are drama scenes (6 of 8 by default); exit status 1 if not",
    )
    check.add_argument("session_dir")
    check.add_argument("--drama-share", metavar="SHARE", help=DRAMA_SHARE_HELP)
    check.add_argument(
        "--rejudge",
        action="store_true",
        help="score the saved picks with the separate drama judgement first (one AI call) and save the scores",
    )
    check.set_defaults(func=_cmd_check)

    review = sub.add_parser("review", help="write a review sheet (CSV) to rate the picks")
    review.add_argument("session_dir")
    review.add_argument("--out", metavar="FILE", help="where to write it (default: <session>/review.csv)")
    review.set_defaults(func=_cmd_review)

    export = sub.add_parser("export", help="gather finished clips into one folder, ready to AirDrop")
    export.add_argument("session_dir")
    export.add_argument("--to", metavar="DIR", help="destination (default ~/Desktop/clipper-exports/<session>)")
    export.add_argument("--open", action="store_true", help="open the folder in Finder afterwards")
    export.set_defaults(func=_cmd_export)

    evaluate = sub.add_parser(
        "eval", help="compare the model's virality scores with your own ratings from a review sheet"
    )
    evaluate.add_argument("csv", help="a review sheet with the my_rating column filled in")
    evaluate.add_argument("--good", type=float, default=7.0, help="your rating that counts as a good clip (default 7)")
    evaluate.add_argument("--k", type=int, default=3, help="check the model's top K picks (default 3)")
    evaluate.set_defaults(func=_cmd_eval)

    drive = sub.add_parser("drive", help="connect Google Drive, then list and download your videos from it")
    drive_sub = drive.add_subparsers(dest="drive_action", required=True)
    login = drive_sub.add_parser("login", help="sign in to Google in your browser and allow CLIPPER to read your Drive videos")
    login.add_argument("--no-browser", action="store_true", help="print the sign-in address instead of opening the browser")
    drive_sub.add_parser("logout", help="disconnect Google Drive and have Google forget the permission")
    drive_sub.add_parser("status", help="say whether Google Drive is set up and connected (no internet needed)")
    ls = drive_sub.add_parser("ls", help="list the videos in your Drive, newest first")
    ls.add_argument("--search", help="only videos whose name contains these words")
    ls.add_argument("--limit", type=int, default=20, help="how many to list (default 20)")
    get = drive_sub.add_parser("get", help="download one video from Drive (clipper run drive:<id> does this by itself)")
    get.add_argument("file", metavar="LINK_OR_ID", help="a Drive share link, drive:<id>, or the id from `clipper drive ls`")
    get.add_argument("--out", default=DEFAULT_OUT, help=f"output folder; the video goes in its uploads folder (default ./{DEFAULT_OUT})")
    drive.set_defaults(func=_cmd_drive)

    shorts = sub.add_parser("youtube", help="publish finished clips to your own YouTube channel as Shorts (private unless you say otherwise)")
    shorts_sub = shorts.add_subparsers(dest="youtube_action", required=True)
    shorts_login = shorts_sub.add_parser("login", help="sign in to Google in your browser and allow CLIPPER to upload videos to your YouTube channel")
    shorts_login.add_argument("--no-browser", action="store_true", help="print the sign-in address instead of opening the browser")
    shorts_sub.add_parser("logout", help="disconnect YouTube and have Google forget the permission")
    shorts_sub.add_parser("status", help="say whether YouTube is set up and connected (no internet needed)")
    for name, text in (
        ("preview", "show the title, description and tags that would be sent for a clip, and upload nothing"),
        ("upload", "upload one finished clip to your channel (private unless you add --privacy)"),
    ):
        each = shorts_sub.add_parser(name, help=text)
        each.add_argument("session_dir")
        each.add_argument("--clip", type=int, required=True, metavar="N", help="which clip, counting from 1 (the number at the start of its file name)")
        if name == "upload":
            each.add_argument("--privacy", choices=("private", "unlisted", "public"), default="private", help="who can watch it (default private: only you)")
            each.add_argument("--confirm-public", action="store_true", help="needed with --privacy public: it says you mean it")
            each.add_argument("--notify", action="store_true", help="tell your channel's subscribers about the video (off by default)")
            each.add_argument("--again", action="store_true", help="upload the clip even though it was uploaded before")
    shorts.set_defaults(func=_cmd_youtube)

    gui = sub.add_parser(
        "gui",
        help="open the point-and-click app in your browser (the same commands, no typing)",
    )
    gui.add_argument("--port", type=int, default=8765, help="where to listen on this computer (default 8765)")
    gui.add_argument("--no-browser", action="store_true", help="do not open the browser; print the address instead")
    gui.add_argument("--out", default=DEFAULT_OUT, help=f"where sessions are kept (default ./{DEFAULT_OUT})")
    gui.set_defaults(func=_cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    global _CA_FALLBACK
    args = build_parser().parse_args(argv)
    if args.command != "gui":  # the app re-reads .env for every job instead, so edits to it take effect
        config.load_dotenv_if_present()
    _CA_FALLBACK = ensure_ca_certificates()
    try:
        return args.func(args)
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    except (config.ConfigError, ValueError, FileNotFoundError, FileExistsError, RuntimeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
