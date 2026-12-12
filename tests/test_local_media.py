"""Cutting a clip out of a video file on this computer, with the real ffmpeg."""

import shutil

import pytest

from clipper import encoding, local_media
from media_helpers import first_frame_brightness, make_stepped_video, make_video, probe, rgb_of_luma, stepped_luma

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def test_the_cut_starts_exactly_where_asked_not_at_the_keyframe_before_it(tmp_path):
    """The captions are timed from the first frame of the cut. This source has a keyframe only every 2 seconds, so a cut that snaps
    back to the previous keyframe would start at second 2 instead of second 3 and every caption would be a second late."""
    source = make_stepped_video(tmp_path / "source.mp4", seconds=8)
    out = local_media.cut_local_section(source, "00:00:03,000", "00:00:05,000", str(tmp_path / "cut.mp4"))
    info = probe(out)
    assert abs(info["duration"] - 2.0) < 0.25 and info["codec"] == "h264" and info["pix_fmt"] == "yuv420p"
    seen = first_frame_brightness(out)
    assert abs(seen - rgb_of_luma(stepped_luma(3))) < 5, f"the cut starts at brightness {seen}, not at second 3"
    assert abs(seen - rgb_of_luma(stepped_luma(2))) > 15, "the cut starts at the keyframe before the one asked for"


def test_a_cut_deep_into_a_long_file_is_exact_too(tmp_path):
    source = make_stepped_video(tmp_path / "source.mp4", seconds=12, keyframe_every=4)  # keyframes at 0, 4 and 8 seconds
    out = local_media.cut_local_section(source, "00:00:09,000", "00:00:11,500", str(tmp_path / "cut.mp4"))
    seen = first_frame_brightness(out)
    assert abs(seen - rgb_of_luma(stepped_luma(9))) < 5 and abs(seen - rgb_of_luma(stepped_luma(8))) > 15
    assert abs(probe(out)["duration"] - 2.5) < 0.25


def test_a_tall_source_is_scaled_down_while_it_is_cut_and_a_short_one_is_left_alone(tmp_path):
    source = make_video(tmp_path / "hd.mp4", size="1280x720", seconds=2)
    small = probe(local_media.cut_local_section(source, "00:00:00,000", "00:00:01,500", str(tmp_path / "a.mp4"), max_height=360))
    assert (small["width"], small["height"]) == (640, 360)
    same = probe(local_media.cut_local_section(source, "00:00:00,000", "00:00:01,500", str(tmp_path / "b.mp4"), max_height=1080))
    assert (same["width"], same["height"]) == (1280, 720)  # never enlarged


def test_an_odd_sized_source_still_gives_an_even_width(tmp_path):
    source = make_video(tmp_path / "odd.mp4", size="854x480", seconds=2)  # 16:9 at 480p: scaling to 300 lines gives a width that is not even
    out = probe(local_media.cut_local_section(source, "00:00:00,000", "00:00:01,000", str(tmp_path / "o.mp4"), max_height=300))
    assert out["height"] == 300 and out["width"] % 2 == 0


def test_only_the_first_sound_track_is_kept_so_the_clip_has_one(tmp_path):
    # OBS can record the game and the microphone as separate tracks; the player and the next steps expect one audio stream
    source = make_video(tmp_path / "tracks.mkv", tracks=2, seconds=2)
    assert probe(source)["audio_streams"] == 2
    assert probe(local_media.cut_local_section(source, "00:00:00,000", "00:00:01,500", str(tmp_path / "c.mp4")))["audio_streams"] == 1


def test_a_recording_without_sound_is_cut_without_it(tmp_path):
    source = make_video(tmp_path / "silent.mp4", audio=False, seconds=2)
    assert probe(local_media.cut_local_section(source, "00:00:00,000", "00:00:01,000", str(tmp_path / "c.mp4")))["audio_streams"] == 0


def test_a_cut_past_the_end_is_just_shorter(tmp_path):
    source = make_video(tmp_path / "short.mp4", seconds=3)
    out = local_media.cut_local_section(source, "00:00:02,000", "00:00:09,000", str(tmp_path / "c.mp4"))
    assert 0.8 < probe(out)["duration"] < 1.3


def test_the_cut_uses_the_fast_encoder_settings_and_seeks_before_the_input():
    command = local_media.cut_command("ffmpeg", "in.mkv", 12.5, 20.0, "out.mp4", 720)
    assert command.index("-ss") < command.index("-i")  # fast seek; exact because the video is re-encoded
    assert all(part in command for part in encoding.CUT_ARGS)
    assert command[command.index("-t") + 1] == "7.500"
    assert "-map" in command and "0:v:0" in command and "0:a:0?" in command and "-sn" in command
    assert "scale=-2:'min(ih,720)'" in command
    assert "-vf" not in local_media.cut_command("ffmpeg", "in.mkv", 0, 5, "o.mp4", None)


def test_problems_are_explained(tmp_path):
    with pytest.raises(RuntimeError, match="no longer at"):
        local_media.cut_local_section(str(tmp_path / "gone.mp4"), "00:00:00,000", "00:00:02,000", str(tmp_path / "o.mp4"))
    source = make_video(tmp_path / "v.mp4")
    with pytest.raises(RuntimeError, match="would end .* before it starts"):
        local_media.cut_local_section(source, "00:00:02,000", "00:00:01,000", str(tmp_path / "o.mp4"))
    bad = tmp_path / "bad.mp4"
    bad.write_text("not a video")
    with pytest.raises(RuntimeError, match="Could not cut"):
        local_media.cut_local_section(str(bad), "00:00:00,000", "00:00:01,000", str(tmp_path / "o2.mp4"))


def test_the_output_folder_is_created(tmp_path):
    source = make_video(tmp_path / "v.mp4")
    out = tmp_path / "a" / "b" / "cut.mp4"
    assert local_media.cut_local_section(source, "00:00:00,000", "00:00:01,000", str(out)) == str(out) and out.is_file()
