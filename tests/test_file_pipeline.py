"""A video file all the way through: listened to, picked from, cut out of the file. No YouTube, no cookies, nothing downloaded.

Real ffmpeg, the real session and clip code and the real SDK; the speech-to-text service and the AI are local servers (conftest), and the
app's own pieces (progress bar, session view, export text) are fed what the run really printed.
"""

import json
import shutil
from pathlib import Path

import pytest

from clipper import cli, clip_processor, export, session as session_mod, sources, transcribe
from clipper.gui import progress, sessions
from conftest import highlight
from media_helpers import first_frame_brightness, make_stepped_video, make_video, probe, rgb_of_luma, stepped_luma

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def one_word_a_second(request):
    """What a speech service says about 30 seconds of someone talking the whole time."""
    words = [{"word": f"word{n}", "start": float(n), "end": n + 0.8} for n in range(30)]
    return {"language": "english", "duration": 30.0, "words": words, "segments": [{"start": 0, "end": 30, "text": "x", "no_speech_prob": 0.0}]}


@pytest.fixture
def listening(fake_stt, monkeypatch):
    """CLIPPER set up to listen through the local service, 30 seconds at a time."""
    monkeypatch.setattr(transcribe, "API_CHUNK_SECONDS", 30)
    monkeypatch.setenv("CLIPPER_STT_API_KEY", "stt-key-1234")
    monkeypatch.setenv("CLIPPER_STT_BASE_URL", fake_stt.base_url)
    monkeypatch.setenv("CLIPPER_STT_MODEL", "whisper-test")
    fake_stt.respond = one_word_a_second
    return fake_stt


@pytest.fixture
def recording(tmp_path):
    """A one-minute stream recording with a name that says what is in it."""
    return make_video(tmp_path / "gta6 funny moments.mp4", seconds=60, size="320x180")


@pytest.fixture
def no_youtube(monkeypatch):
    """Asking YouTube anything about a file would be a bug."""

    def refuse(*args, **kwargs):
        raise AssertionError("YouTube was asked about a video file")

    monkeypatch.setattr(session_mod, "download_subtitle_only", refuse)
    monkeypatch.setattr(session_mod, "download_caption_words", refuse)
    monkeypatch.setattr(clip_processor, "download_video_section", refuse)


def ai(fake_llm):
    return {"api_key": "k", "base_url": fake_llm.base_url, "model": "qwen-plus"}


def find(video, out, fake_llm, logs=None):
    fake_llm.reply = json.dumps([highlight("00:00:10,000", "00:01:15,000", title="the big one", score=9)])
    return session_mod.find_highlights_only(
        url=video, num_clips=1, subtitle_language="en", output_dir=out, cookies_path="", ai=ai(fake_llm), log=(logs.append if logs is not None else lambda m: None)
    )


# --- finding the moments in a file ----------------------------------------------------------------------------------------------------


def test_a_video_file_becomes_a_session_by_listening_to_it(tmp_path, recording, listening, fake_llm, no_youtube):
    logs = []
    data = find(recording, tmp_path / "out", fake_llm, logs)

    on_disk = json.loads((Path(data["session_dir"]) / "session_data.json").read_text(encoding="utf-8"))
    assert on_disk["url"] == recording and on_disk["status"] == "highlights_found" and on_disk["caption_available"] is True
    assert on_disk["subtitle_language"] == "en" and on_disk["output_language_name"]
    assert on_disk["source"]["kind"] == "file" and on_disk["source"]["name"] == "gta6 funny moments.mp4"
    assert (on_disk["source"]["width"], on_disk["source"]["height"]) == (320, 180) and abs(on_disk["source"]["duration"] - 60) < 0.5
    assert on_disk["video_info"]["title"] == "gta6 funny moments" and on_disk["video_info"]["channel"] == ""

    words = json.loads((Path(data["session_dir"]) / "words.json").read_text(encoding="utf-8"))
    assert len(words) == 60 and words[0]["word"] == "word0" and words[59]["start"] == 59.0  # two pieces of 30 s, the second one placed after the first
    assert "word12" in on_disk["highlights"][0]["transcript_text"]  # what the AI picked is read back from what was heard
    prompt = " ".join(str(m["content"]) for m in fake_llm.requests[0]["body"]["messages"])
    assert "word12" in prompt and "gta6 funny moments" in prompt  # the AI was shown the transcript and the video's name
    assert any(line.startswith("Video file: gta6 funny moments.mp4 (1m00s, 320x180 at 30 fps") for line in logs)
    assert len(listening.requests) == 2 and all(r["auth"] == "Bearer stt-key-1234" for r in listening.requests)


def test_a_second_run_on_the_same_file_does_not_listen_again(tmp_path, recording, listening, fake_llm):
    find(recording, tmp_path / "out", fake_llm)
    sent = len(listening.requests)
    logs = []
    find(recording, tmp_path / "out", fake_llm, logs)
    assert len(listening.requests) == sent and any("Using the transcript saved" in line for line in logs)


def test_what_the_run_printed_drives_the_progress_bar(tmp_path, recording, listening, fake_llm):
    logs = []
    data = find(recording, tmp_path / "out", fake_llm, logs)
    state = progress.summarize(logs, "find")
    assert state["percent"] == 100 and state["session"] == Path(data["session_dir"]).name
    assert [(s["label"], s["state"]) for s in state["steps"]] == [("Listening to the video", "done"), ("Finding the best moments", "done")]
    # part-way through, it says which part of the video is being listened to
    until = next(i for i, line in enumerate(logs) if line.startswith("Transcribing 1/2 parts"))
    middle = progress.summarize(logs[: until + 1], "find")
    assert "Listening to the video" in middle["headline"] and "part 2 of 2" in middle["headline"] and 0 < middle["percent"] < 20
    assert [s["state"] for s in middle["steps"]] == ["active", "todo"]


def test_a_video_without_sound_is_refused_before_anything_is_made_or_paid_for(tmp_path, listening, fake_llm, no_youtube):
    silent = make_video(tmp_path / "silent.mp4", seconds=5, audio=False)
    with pytest.raises(sources.SourceError, match="no sound"):
        find(silent, tmp_path / "out", fake_llm)
    assert not (tmp_path / "out").exists() and listening.requests == [] and fake_llm.requests == []


def test_a_file_that_is_not_there_is_refused_in_plain_words(tmp_path, listening, fake_llm):
    with pytest.raises(sources.SourceError, match="can't find a video file at"):
        find(str(tmp_path / "gone.mp4"), tmp_path / "out", fake_llm)


def test_a_file_that_is_not_a_video_is_refused(tmp_path, listening, fake_llm):
    notes = tmp_path / "notes.mp4"
    notes.write_text("this is not a video", encoding="utf-8")
    with pytest.raises(sources.SourceError, match="isn't a video I can read"):
        find(str(notes), tmp_path / "out", fake_llm)


def test_with_nothing_to_listen_with_it_says_what_to_set_up_before_it_does_anything(tmp_path, recording, fake_llm, monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_API_KEY"):
        find(recording, tmp_path / "out", fake_llm)
    assert not (tmp_path / "out").exists() and fake_llm.requests == []


def test_a_drive_video_without_google_set_up_says_how_and_leaves_nothing_behind(tmp_path, listening, fake_llm):
    with pytest.raises(RuntimeError, match="Google Drive isn't set up yet.*CLIPPER_GOOGLE_CLIENT_ID"):
        find("drive:1AbCdEfGhIjKlMnOp", tmp_path / "out", fake_llm)
    assert not (tmp_path / "out").exists()


def test_a_drive_video_when_google_is_set_up_but_not_connected_says_to_connect(tmp_path, listening, fake_llm, fake_google):
    with pytest.raises(RuntimeError, match="Google Drive isn't connected"):
        find("drive:1AbCdEfGhIjKlMnOp", tmp_path / "out", fake_llm)
    assert fake_google.requests == [] and not (tmp_path / "out").exists()  # Google was not even asked


@pytest.mark.parametrize(
    "file_name, title",
    [("gta6 funny moments.mp4", "gta6 funny moments"), ("Friday_night_stream.mkv", "Friday night stream"), ("2026-11-20 14-33-02.mkv", ""),
     ("Replay 2026-11-20 14-33-02.mp4", ""), ("clip.mp4", ""), ("Elden Ring boss run 2.mp4", "Elden Ring boss run 2")],
)
def test_a_recordings_name_is_used_as_its_title_only_when_it_says_something(file_name, title):
    assert session_mod.readable_title(file_name) == title


# --- cutting the clips out of the file ----------------------------------------------------------------------------------------------


def render(tmp_path, video, options, start="00:00:05,000", end="00:00:12,000", lead_in=0, tail_out=0, session=None):
    session = session or tmp_path / "session"
    (session / "_temp").mkdir(parents=True, exist_ok=True)
    logs = []
    result = clip_processor.process_selected_highlights(
        video, [{"title": "Cut", "start_time": start, "end_time": end, "hook_text": "", "_highlight_index": 0}],
        str(session), options, {"clip_padding": {"lead_in": lead_in, "tail_out": tail_out}}, logs.append,
    )
    return session, result, logs


def test_a_clip_is_cut_straight_out_of_the_file_on_the_exact_frame(tmp_path, no_youtube):
    video = make_stepped_video(tmp_path / "stepped.mp4", seconds=12, keyframe_every=4)  # keyframes at 0, 4 and 8 s: a lazy cut at 5 s would start at 4 s
    session, result, logs = render(tmp_path, video, {"reframeMode": "original", "addCaptions": False, "addHook": False})
    master = session / "clips" / "clip_000" / "master.mp4"
    assert master.is_file() and result["total_clips"] == 1
    assert abs(probe(master)["duration"] - 7.0) < 0.2
    assert abs(first_frame_brightness(master) - rgb_of_luma(stepped_luma(5))) < 6  # the frame at 5 s, not the keyframe at 4 s
    assert any("Cutting video section 00:00:05,000 -> 00:00:12,000 from the file" in l for l in logs) and any("] Section cut:" in l for l in logs)
    assert any("] Timing: cut " in l for l in logs)
    data = json.loads((session / "clips" / "clip_000" / "data.json").read_text(encoding="utf-8"))
    assert data["start_time"] == "00:00:05,000" and data["has_captions"] is False


def test_the_words_that_were_heard_become_the_clips_captions(tmp_path, no_youtube):
    video = make_video(tmp_path / "talk.mp4", seconds=20, size="320x180")
    session = tmp_path / "session"
    session.mkdir()
    (session / "words.json").write_text(json.dumps([{"word": f"word{n}", "start": float(n), "end": n + 0.8} for n in range(20)]), encoding="utf-8")
    session, result, logs = render(tmp_path, video, {"reframeMode": "original", "addCaptions": True, "addHook": False}, session=session)
    data = json.loads((session / "clips" / "clip_000" / "data.json").read_text(encoding="utf-8"))
    assert data["has_captions"] is True and any("Caption generation complete (8 words)" in l for l in logs)  # the words from 5 s to 12 s
    assert (session / "clips" / "clip_000" / "master.mp4").stat().st_size > 0


def test_a_file_that_has_been_moved_away_is_reported_before_any_work(tmp_path, recording):
    gone = tmp_path / "moved.mp4"
    shutil.copy(recording, gone)
    path = str(gone)
    gone.unlink()
    with pytest.raises(sources.SourceError, match="can't find a video file at"):
        render(tmp_path, path, {"reframeMode": "original"})
    assert not (tmp_path / "session" / "clips" / "clip_000").exists()


def test_a_link_is_still_downloaded_not_cut(tmp_path, monkeypatch):
    seen = {}

    def download(url, start_time, end_time, output_path, log, max_height):
        seen["url"] = url
        Path(output_path).write_bytes(b"x")
        return output_path

    monkeypatch.setattr(clip_processor, "download_video_section", download)
    monkeypatch.setattr(clip_processor, "_run_portrait", lambda i, o, opts, log: i)
    session = tmp_path / "session"
    (session / "_temp").mkdir(parents=True)
    clip_processor.process_selected_highlights(
        "https://www.youtube.com/watch?v=abc123DEF45",
        [{"title": "T", "start_time": "00:01:00,000", "end_time": "00:02:10,000", "hook_text": "", "_highlight_index": 0}],
        str(session), {"reframeMode": "original"}, {}, lambda m: None,
    )
    assert seen["url"] == "https://www.youtube.com/watch?v=abc123DEF45"


# --- the command line --------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def ai_service(fake_llm, monkeypatch, tmp_path):
    monkeypatch.setenv("CLIPPER_API_KEY", "sk-test")
    monkeypatch.setenv("CLIPPER_BASE_URL", fake_llm.base_url)
    monkeypatch.setenv("CLIPPER_MODEL", "qwen-plus")
    monkeypatch.chdir(tmp_path)  # no .env and no cookies.txt here
    fake_llm.reply = json.dumps([highlight("00:00:10,000", "00:01:15,000", title="Great moment", score=8)])
    return fake_llm


def test_the_find_command_takes_a_video_file_and_asks_for_no_cookies(tmp_path, recording, listening, ai_service, capsys):
    assert not (tmp_path / "cookies.txt").exists()
    code = cli.main(["find", recording, "--clips", "1", "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Great moment" in out and "Video file: gta6 funny moments.mp4" in out and "Next:    clipper process" in out
    assert list((tmp_path / "out" / "sessions").glob("*/session_data.json"))


def test_the_find_command_still_needs_cookies_for_a_link(tmp_path, ai_service, capsys):
    code = cli.main(["find", "https://youtu.be/x", "--clips", "1", "--out", str(tmp_path / "out")])
    assert code == 1 and "cookies" in capsys.readouterr().err.lower()


def test_the_find_command_says_what_is_wrong_with_a_path_in_plain_words(tmp_path, ai_service, capsys):
    assert cli.main(["find", str(tmp_path / "nowhere.mp4"), "--out", str(tmp_path / "out")]) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: I can't find a video file at") and "Traceback" not in err
    assert cli.main(["find", str(tmp_path), "--out", str(tmp_path / "out")]) == 1
    assert "That is a folder" in capsys.readouterr().err


def file_session(tmp_path, video):
    folder = tmp_path / "out" / "sessions" / "20261120_101757"
    folder.mkdir(parents=True)
    (folder / "session_data.json").write_text(
        json.dumps({"url": video, "source": {"kind": "file", "name": Path(video).name}, "highlights": [highlight("00:00:05,000", "00:00:12,000", title="Cut", score=9)]}),
        encoding="utf-8",
    )
    return folder


def test_the_process_command_renders_a_file_session_without_any_cookies(tmp_path, recording, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    folder = file_session(tmp_path, recording)
    captured = {}

    def fake_process(**kwargs):
        captured.update(kwargs)
        return {"results": [{"output_path": str(folder / "clips" / "clip_000" / "master.mp4")}]}

    monkeypatch.setattr(clip_processor, "process_selected_highlights", fake_process)
    code = cli.main(["process", str(folder), "--top", "1", "--reframe", "centered", "--no-social"])
    assert code == 0, capsys.readouterr().err
    assert captured["url"] == recording


def test_the_process_command_stops_early_when_the_video_file_has_moved(tmp_path, recording, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    copy = tmp_path / "copy.mp4"
    shutil.copy(recording, copy)
    folder = file_session(tmp_path, str(copy))
    copy.unlink()
    monkeypatch.setattr(clip_processor, "process_selected_highlights", lambda **kw: pytest.fail("nothing should be rendered"))
    assert cli.main(["process", str(folder), "--top", "1", "--reframe", "centered", "--no-social"]) == 1
    assert "can't find a video file at" in capsys.readouterr().err


def test_the_setup_check_says_whether_videos_can_be_listened_to(listening, capsys):
    cli.main(["doctor"])
    assert "speech-to-text: whisper-test on 127.0.0.1" in capsys.readouterr().out


# --- what the app and the export text show -------------------------------------------------------------------------------------


def test_the_app_is_told_a_files_name_but_never_where_it_is(tmp_path, recording, listening, fake_llm):
    data = find(recording, tmp_path / "out", fake_llm)
    sid = Path(data["session_dir"]).name
    [card] = sessions.list_sessions(tmp_path / "out")
    detail = sessions.read_session(tmp_path / "out", sid)
    for view in (card, detail):
        assert view["url"] == "" and view["source"] == {"kind": "file", "name": "gta6 funny moments.mp4", "link": ""}
    assert card["title"] == "gta6 funny moments" and detail["video"]["title"] == "gta6 funny moments"
    assert str(tmp_path) not in json.dumps([card, detail])


def test_a_session_made_before_files_were_supported_still_opens_its_link(tmp_path):
    folder = tmp_path / "out" / "sessions" / "20260101_000000"
    folder.mkdir(parents=True)
    (folder / "session_data.json").write_text(json.dumps({"url": "https://youtu.be/abc", "video_info": {"title": "Old"}, "highlights": []}), encoding="utf-8")
    [card] = sessions.list_sessions(tmp_path / "out")
    assert card["url"] == "https://youtu.be/abc" and card["source"]["kind"] == "youtube" and card["title"] == "Old"


def test_the_exported_text_names_a_file_but_does_not_locate_it():
    session = {"url": "/Users/someone/Videos/stream.mkv", "source": {"kind": "file", "name": "stream.mkv"}}
    line = export._source_line(session, {"start_time": "00:01:00,000", "end_time": "00:02:00,000"})
    assert line == "Source:  stream.mkv at 00:01:00 - 00:02:00" and "someone" not in line
    drive = {"url": "drive:1AbCdEfGhIjKlMnOp", "source": {"kind": "drive", "name": "Friday stream.mp4"}}
    assert export._source_line(drive, {}) == "Source:  Friday stream.mp4"
