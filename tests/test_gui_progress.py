import re
from pathlib import Path

import pytest

from clipper.gui import progress

ROOT = Path(__file__).resolve().parents[1]


def test_progress_follows_a_real_run_from_start_to_finish(gui_real_run):
    _, _, lines = gui_real_run
    percents = [progress.summarize(lines[: i + 1], "run")["percent"] for i in range(len(lines))]
    assert percents == sorted(percents)  # never goes backwards
    assert percents[0] < 5 and percents[-1] == 100
    final = progress.summarize(lines, "run")
    assert [s["state"] for s in final["steps"]] == ["done"] * 5
    assert re.fullmatch(r"\d{8}_\d{6}", final["session"])
    assert final["clip"] == {"index": 2, "total": 2} and final["found"] == 4
    assert final["exported_to"] and final["exported_to"].endswith(final["session"])


def test_the_headline_and_steps_say_where_a_run_is(gui_real_run):
    _, _, lines = gui_real_run
    after_find = lines[: next(i for i, l in enumerate(lines) if l.startswith("Session data saved to"))] + [next(l for l in lines if l.startswith("Session data saved to"))]
    found = progress.summarize(after_find, "run")
    assert found["headline"] == "Found 4 moments."
    assert [s["state"] for s in found["steps"]] == ["done", "done", "todo", "todo", "todo"]
    mid = progress.summarize(lines[: next(i for i, l in enumerate(lines) if "[2/2] Portrait conversion complete" in l) + 1], "run")
    assert mid["headline"] == "Clip 2 of 2: making it vertical…"
    assert [s["state"] for s in mid["steps"]] == ["done", "done", "active", "todo", "todo"]
    writing = progress.summarize(lines[: next(i for i, l in enumerate(lines) if l.startswith("Clips:")) + 1], "run")
    assert writing["headline"] == "Writing titles and hashtags…" and writing["steps"][2]["state"] == "done"


def test_lines_from_the_live_trend_sources_do_not_confuse_it(gui_real_run):
    _, _, lines = gui_real_run
    assert any("Google Trends:" in l for l in lines)  # the live trend step really did run in this log
    with_noise = ["Reading what's trending right now (public sources)...", "   Google Trends: 2 names", "   Bluesky trending: FAILED, took too long"]
    assert progress.summarize(lines + with_noise, "run")["percent"] == 100


def test_each_kind_of_job_counts_its_own_steps():
    process = progress.summarize(["Clip padding: 1.5s", "Processing clip 1/2: A", "[1/2] Clip saved: x", "Processing clip 2/2: B"], "process")
    assert [s["key"] for s in process["steps"]] == ["clips", "words", "export"] and 0 < process["percent"] < 80
    export = progress.summarize(["Exported 2 clip(s) to: /tmp/x/20261105_130426"], "export")
    assert export["percent"] == 100 and export["steps"][0]["state"] == "done"
    find = progress.summarize(["Session data saved to: out/sessions/20261105_130426/session_data.json"], "find")
    assert find["percent"] == 100 and find["session"] == "20261105_130426"
    assert progress.summarize([], "no-such-kind")["steps"][0]["key"] == "captions"  # an unknown kind is treated as a full run


def test_a_long_video_reports_which_part_it_is_reading():
    lines = ["Session directory: x", "Finding highlights with AI...", "Window 2/5: 00:28:00 to 00:58:00"]
    result = progress.summarize(lines, "find")
    assert result["headline"] == "Reading part 2 of 5 of the video…"
    assert result["percent"] > progress.summarize(lines[:2], "find")["percent"]


def test_a_failed_clip_still_moves_the_bar_on():
    lines = ["Processing clip 1/2: A", "Clip 1/2 failed: boom", "Processing clip 2/2: B", "[2/2] Clip saved: y"]
    assert progress.summarize(lines, "process")["percent"] >= progress.summarize(lines[:2], "process")["percent"] > 0


def test_a_session_name_that_is_not_a_session_folder_is_not_believed():
    assert progress.find_session_id(["Session data saved to: out/sessions/../../etc/session_data.json"]) is None
    assert progress.find_session_id(["Session data saved to: out/sessions/20261105_130426/session_data.json"]) == "20261105_130426"


@pytest.mark.parametrize(
    "line, expected",
    [
        ("error: No subtitle available for this video", "no captions on YouTube"),
        ("RuntimeError: No subtitle file produced", "no captions on YouTube"),
        ("error: No API key configured. Set CLIPPER_API_KEY", "No AI key is set"),
        ("openai.PermissionDeniedError: AllocationQuota.FreeTierOnly", "CLIPPER_MODEL=qwen-flash"),
        ("ERROR: Sign in to confirm you're not a bot", "fresh login"),
        ("YouTube rejected access (HTTP 403). Your cookies may have expired.", "fresh login"),
        ("FileNotFoundError: Unable to handle request: 2 unexpected errors", "security certificates"),
        ("error: ffmpeg not found on PATH", "ffmpeg is missing"),
    ],
)
def test_known_failures_get_a_plain_sentence(line, expected):
    assert expected in progress.friendly_error(["some earlier line", line, "last line"])


def test_an_unknown_failure_falls_back_to_its_own_error_line_or_to_nothing():
    assert progress.friendly_error(["ok", "error: something specific broke", "more"]) == "something specific broke"
    assert progress.friendly_error(["ok", "just noise"]) is None
    assert progress.friendly_error(["error: " + "x" * 500])[:5] == "xxxxx" and len(progress.friendly_error(["error: " + "x" * 500])) == 300


# Every message the progress bar relies on must still exist in the real pipeline's source. If someone
# rewords one, this fails, instead of the bar silently freezing.
PIPELINE_MESSAGES = [
    ("clipper/session.py", 'Session directory: '),
    ("clipper/session.py", "subtitle (no video)"),
    ("clipper/session.py", "Subtitle download success"),
    ("clipper/session.py", "Parsed transcript"),
    ("clipper/session.py", "Finding highlights with AI"),
    ("clipper/session.py", "valid highlights"),
    ("clipper/session.py", "Session data saved to: "),
    ("clipper/windowing.py", "Window {label}:"),
    ("clipper/windowing.py", "Re-scored"),
    ("clipper/windowing.py", "Kept "),
    ("clipper/clip_processor.py", "Processing clip {i}/{total}:"),
    ("clipper/clip_processor.py", "Downloading video section"),
    ("clipper/clip_processor.py", "Section downloaded"),
    ("clipper/clip_processor.py", "Portrait conversion"),
    ("clipper/clip_processor.py", "Hook generation"),
    ("clipper/clip_processor.py", "Caption generation"),
    ("clipper/clip_processor.py", "Clip saved:"),
    ("clipper/clip_processor.py", "Already processed"),
    ("clipper/clip_processor.py", "clips processed"),
    ("clipper/cli.py", 'print("\\nClips:")'),
    ("clipper/cli.py", "Clip {k}/{total} failed:"),
    ("clipper/cli.py", "Exported {len(result.clips)} clip(s) to:"),
    ("clipper/cli.py", "Clip {index + 1}: {copy['title']}"),
    ("clipper/youtube.py", 'YouTube: uploading "'),
    ("clipper/youtube.py", "YouTube: {percent}% ("),
    ("clipper/youtube.py", "YouTube: uploaded {upload.url}"),
]


@pytest.mark.parametrize("path, text", PIPELINE_MESSAGES)
def test_the_progress_bar_only_relies_on_messages_the_pipeline_really_prints(path, text):
    assert text in (ROOT / path).read_text(encoding="utf-8"), f"{path} no longer contains {text!r}"


# --- a video that comes from Google Drive ------------------------------------------------------------------------------------


def test_a_download_from_google_drive_moves_the_bar_and_says_what_is_happening():
    start = progress.summarize(['Google Drive: downloading "Friday stream.mp4" (3.2 GB)...'], "find")
    assert start["headline"] == "Getting your video from Google Drive…" and 0 < start["percent"] < 5
    half = progress.summarize(['Google Drive: downloading "Friday stream.mp4" (3.2 GB)...', "Google Drive: 50% (1.6 GB of 3.2 GB)"], "find")
    assert half["headline"] == "Getting your video from Google Drive: 50%…" and half["percent"] > start["percent"]
    assert [s["label"] for s in half["steps"]][0] == "Listening to the video"  # a Drive video is listened to, not read from captions


def test_a_download_that_carries_on_never_moves_the_bar_backwards():
    lines = ['Google Drive: downloading "a.mp4" (3.2 GB)...', "Google Drive: resuming at 40%", "Google Drive: 45% (1.4 GB of 3.2 GB)", "Google Drive: 100% (3.2 GB of 3.2 GB)",
             "Google Drive: downloaded to /x/out/uploads/drive-1AbCdEfGhI/a.mp4", "Video file: a.mp4 (1 h 30 min, 1920x1080)"]
    percents = [progress.summarize(lines[: i + 1], "find")["percent"] for i in range(len(lines))]
    assert percents == sorted(percents) and percents[-1] >= 4


def test_a_video_already_downloaded_goes_straight_on():
    lines = ["Google Drive: 'a.mp4' is already on this computer", "Video file: a.mp4 (1 h 30 min, 1920x1080)", "Transcribing 1/3 parts"]
    assert progress.summarize(lines, "find")["headline"] == "Listening to the video: part 2 of 3…"


# --- sending a clip to YouTube -------------------------------------------------------------------------------------------------

YOUTUBE_LINES = [
    'YouTube: uploading "He did not see that coming" (24.0 MB) as private...',
    "YouTube: 25% (6.0 MB of 24.0 MB)",
    "YouTube: 50% (12.0 MB of 24.0 MB)",
    "YouTube: 100% (24.0 MB of 24.0 MB)",
    "YouTube: uploaded https://www.youtube.com/watch?v=abc123",
]


def test_sending_a_clip_to_youtube_moves_the_bar_and_says_what_is_happening():
    views = [progress.summarize(YOUTUBE_LINES[: i + 1], "youtube") for i in range(len(YOUTUBE_LINES))]
    assert [v["percent"] for v in views] == [0, 25, 50, 100, 100]
    assert [v["headline"] for v in views] == [
        "Sending the clip to YouTube…",
        "Sending the clip to YouTube: 25%…",
        "Sending the clip to YouTube: 50%…",
        "Sending the clip to YouTube: 100%…",
        "Uploaded to YouTube.",
    ]
    assert [[s["state"] for s in v["steps"]] for v in views] == [["active"], ["active"], ["active"], ["done"], ["done"]]
    assert [s["label"] for s in views[0]["steps"]] == ["Sending the clip to YouTube"]


def test_nothing_is_shown_as_sent_before_the_upload_has_started():
    view = progress.summarize([], "youtube")
    assert view["percent"] == 0 and [s["state"] for s in view["steps"]] == ["todo"]
    assert progress.summarize(["Session directory: x", "Clip 1: a title"], "youtube")["percent"] == 0


def test_an_upload_that_carries_on_after_a_hiccup_never_moves_the_bar_backwards():
    lines = YOUTUBE_LINES[:3] + ["YouTube: 20% (4.8 MB of 24.0 MB)", "YouTube: 60% (14.4 MB of 24.0 MB)"]
    percents = [progress.summarize(lines[: i + 1], "youtube")["percent"] for i in range(len(lines))]
    assert percents == [0, 25, 50, 50, 60]


def test_the_youtube_lines_mean_nothing_to_a_job_that_is_not_sending_a_clip():
    # A run that finds and makes clips has no upload step, so a stray YouTube line cannot add to its bar.
    assert progress.summarize(YOUTUBE_LINES, "run")["percent"] == 0
    assert [s["key"] for s in progress.summarize(YOUTUBE_LINES, "run")["steps"]] == ["captions", "moments", "clips", "words", "export"]

