"""What a video is: a link, a Drive file, or a file on this computer, and whether a file is something that can be clipped."""

import shutil

import pytest

from clipper import sources
from media_helpers import make_audio_only, make_video, write

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="ffmpeg not installed")


# --- links, Drive ids, paths -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, kind",
    [
        ("https://www.youtube.com/watch?v=abcdefghijk", "youtube"),
        ("http://youtu.be/abcdefghijk", "youtube"),
        ("www.youtube.com/watch?v=abcdefghijk", "youtube"),
        ("https://m.youtube.com/watch?v=abcdefghijk&t=99s", "youtube"),
        ("https://vimeo.com/12345", "url"),
        ("  https://example.com/video  ", "url"),
    ],
)
def test_links_are_told_apart_by_their_host(text, kind):
    assert sources.classify(text).kind == kind


def test_a_look_alike_host_is_not_youtube():
    assert sources.classify("https://youtube.com.evil.example/watch?v=abcdefghijk").kind == "url"
    assert sources.classify("https://notyoutube.com/watch?v=abcdefghijk").kind == "url"


@pytest.mark.parametrize("text", ["ftp://example.com/video.mp4", "file:///etc/passwd", "javascript://x"])
def test_only_web_links_are_accepted(text):
    # file:// and friends would let a link read a local file through the downloader; "://" with another scheme is refused outright
    with pytest.raises(sources.SourceError):
        sources.classify(text)


def test_a_drive_file_is_named_by_its_id():
    source = sources.classify("drive:1AbCdEfGhIjKlMnOpQ")
    assert (source.kind, source.ref) == ("drive", "1AbCdEfGhIjKlMnOpQ") and not source.needs_cookies and not source.is_file
    for bad in ("drive:", "drive:short", "drive:../../etc", "drive:abc def ghijk"):
        with pytest.raises(sources.SourceError, match="Drive"):
            sources.classify(bad)


@pytest.mark.parametrize("text", ["", "   ", None])
def test_nothing_to_clip_is_explained(text):
    with pytest.raises(sources.SourceError, match="Say which video"):
        sources.classify(text)


def test_a_file_is_found_by_its_path_even_if_quoted_or_relative(tmp_path, monkeypatch):
    video = write(tmp_path / "My Stream.mkv")
    for text in (video, f"'{video}'", f'"{video}"', f"  {video}  "):
        source = sources.classify(text)
        assert source.kind == "file" and source.ref == video and source.name == "My Stream.mkv" and source.is_file and not source.needs_cookies
    monkeypatch.chdir(tmp_path)
    assert sources.classify("My Stream.mkv").ref == video  # relative to where CLIPPER was started
    monkeypatch.setenv("HOME", str(tmp_path))
    assert sources.classify("~/My Stream.mkv").ref == video


def test_a_folder_or_a_missing_file_is_explained(tmp_path):
    with pytest.raises(sources.SourceError, match="folder, not a video"):
        sources.classify(str(tmp_path))
    with pytest.raises(sources.SourceError, match="can't find a video file"):
        sources.classify(str(tmp_path / "nope.mp4"))


def test_links_need_cookies_and_files_do_not():
    assert sources.classify("https://youtu.be/abcdefghijk").needs_cookies and sources.classify("https://vimeo.com/1").needs_cookies


@pytest.mark.parametrize(
    "given, expected",
    [
        ("My Stream (final).MKV", "My Stream (final).mkv"),
        ("C:\\Users\\me\\Videos\\run 3.mp4", "run 3.mp4"),
        ("../../etc/passwd", "passwd"),
        ("/abs/path/clip.mov", "clip.mov"),
        (".hidden.mp4", "hidden.mp4"),
        ("weird ✓ name.webm", "weird _ name.webm"),
        ("notes.txt", "notes"),  # not a video suffix: dropped, so it cannot be mistaken for another kind of file
        ("", "video"),
        ("...", "video"),
        ("x" * 300 + ".mp4", "x" * 100 + ".mp4"),
    ],
)
def test_file_names_are_made_safe(given, expected):
    assert sources.safe_filename(given) == expected


def test_video_suffixes_include_what_obs_writes():
    for name in ("a.mkv", "a.MP4", "a.flv", "a.mov", "a.ts"):
        assert sources.has_video_suffix(name)
    assert not sources.has_video_suffix("a.txt") and not sources.has_video_suffix("mp4")


# --- is it really a video? -------------------------------------------------------------------------------------------------------


@needs_ffmpeg
def test_probe_reports_what_is_in_a_real_video(tmp_path):
    info = sources.probe(make_video(tmp_path / "v.mp4", seconds=3, fps=25, size="640x360"))
    assert (info.width, info.height, round(info.fps)) == (640, 360, 25)
    assert 2.9 < info.duration < 3.2 and info.has_audio and info.video_codec == "h264" and info.size_bytes > 0
    assert "640x360 at 25 fps" in info.describe()
    sources.require_sound(info)  # no error


@needs_ffmpeg
def test_a_video_without_sound_is_refused_with_the_reason(tmp_path):
    info = sources.probe(make_video(tmp_path / "silent.mp4", audio=False))
    assert not info.has_audio
    with pytest.raises(sources.SourceError, match="no sound"):
        sources.require_sound(info)


@needs_ffmpeg
def test_a_sound_file_with_no_picture_is_refused(tmp_path):
    with pytest.raises(sources.SourceError, match="no picture"):
        sources.probe(make_audio_only(tmp_path / "song.mp3"))


@needs_ffmpeg
def test_a_file_that_is_not_a_video_is_refused(tmp_path):
    with pytest.raises(sources.SourceError, match="isn't a video"):
        sources.probe(write(tmp_path / "notes.mp4", "this is text, not a video"))
    with pytest.raises(sources.SourceError, match="isn't a video"):
        sources.probe(str(tmp_path / "missing.mp4"))


@needs_ffmpeg
def test_a_cut_off_recording_is_refused_or_read_as_far_as_it_goes(tmp_path):
    video = make_video(tmp_path / "full.mp4", seconds=4)
    data = open(video, "rb").read()
    cut = tmp_path / "cut.mp4"
    cut.write_bytes(data[: len(data) // 3])  # an mp4 whose index was never written, as after a crash
    try:
        info = sources.probe(str(cut))
    except sources.SourceError as exc:
        assert "damaged" in str(exc) or "isn't a video" in str(exc) or "how long" in str(exc)
    else:
        assert info.duration > 0  # some players can still read it; the point is it never crashes


def test_a_missing_ffprobe_says_how_to_fix_it(monkeypatch, tmp_path):
    def missing(*args, **kwargs):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(sources.subprocess, "run", missing)
    with pytest.raises(sources.SourceError, match="Install ffmpeg"):
        sources.probe(str(tmp_path / "x.mp4"))
