"""Small real videos for the tests that need ffmpeg: made with ffmpeg itself, so nothing is checked in."""

import json
import subprocess
from pathlib import Path


def run(cmd):
    subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *cmd], check=True)


def make_video(path, *, seconds=3, fps=30, size="640x360", audio=True, tracks=1, suffix_args=()):
    """A test-pattern video with a tone per audio track (``audio=False`` for none)."""
    cmd = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate={fps}"]
    if audio:
        for i in range(tracks):
            cmd += ["-f", "lavfi", "-i", f"sine=frequency={440 + 110 * i}:sample_rate=44100"]
    cmd += ["-t", str(seconds)]
    for i in range(tracks if audio else 0):
        cmd += ["-map", f"{i + 1}:a"]
    cmd += ["-map", "0:v", "-c:v", "libx264", "-g", "60", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac"]
    run([*cmd, *suffix_args, str(path)])
    return str(path)


STEP = 20


def stepped_luma(second, step=STEP):
    """The brightness (video luma) of the stepped video during one second of it."""
    return 16 + step * second


def make_stepped_video(path, *, seconds=8, fps=30, size="320x180", keyframe_every=2, step=STEP):
    """A video whose brightness steps up each second (``stepped_luma``), with a keyframe only every ``keyframe_every`` seconds, so a
    frame says what second of the source it came from and a cut that snaps back to the previous keyframe can be told from an exact
    one. Keep ``seconds`` below (240 / step), or the brightness would run past white."""
    assert 16 + step * (seconds - 1) <= 240, "the brightness would run past white"
    run(["-f", "lavfi", "-i", f"color=c=black:size={size}:rate={fps}", "-f", "lavfi", "-i", "sine=frequency=330:sample_rate=44100",
         "-t", str(seconds), "-vf", f"geq=lum='16+{step}*floor(T)':cb=128:cr=128", "-c:v", "libx264",
         "-g", str(fps * keyframe_every), "-keyint_min", str(fps * keyframe_every), "-sc_threshold", "0",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(path)])
    return str(path)


def make_audio_only(path, seconds=2):
    run(["-f", "lavfi", "-i", "sine=frequency=440", "-t", str(seconds), str(path)])
    return str(path)


def probe(path):
    """Width, height, fps, duration, codec and the number of audio streams of a file."""
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height,r_frame_rate,pix_fmt:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    data = json.loads(out)
    video = next(s for s in data["streams"] if s["codec_type"] == "video")
    num, den = video["r_frame_rate"].split("/")
    return {
        "width": video["width"], "height": video["height"], "fps": int(num) / int(den), "codec": video["codec_name"],
        "pix_fmt": video["pix_fmt"], "duration": float(data["format"]["duration"]),
        "audio_streams": sum(1 for s in data["streams"] if s["codec_type"] == "audio"),
    }


def rgb_of_luma(luma):
    """OpenCV shows video's limited-range luma as full-range RGB."""
    return (luma - 16) * 255 / 219


def first_frame_brightness(path):
    import cv2

    cap = cv2.VideoCapture(str(path))
    ok, frame = cap.read()
    cap.release()
    assert ok, f"no frame could be read from {path}"
    return float(frame.mean())


def write(path: Path, text: str = "") -> str:
    path.write_text(text, encoding="utf-8")
    return str(path)
