"""A video chosen in the app: it is copied to this computer, checked, and then named by an id, never by a path.

The app is the real server (started as in test_gui_server.py) and the video is a real one made with ffmpeg.
"""

import json
import shutil
import socket
from pathlib import Path
from urllib.parse import quote

import pytest

from clipper import sources
from clipper.gui import uploads
from clipper.gui import server as srv
from media_helpers import make_video
from test_gui_server import App, app  # noqa: F401 - the same running app the server tests use

pytestmark = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")

OCTET = {"Content-Type": "application/octet-stream"}


@pytest.fixture(scope="module")
def video_bytes(tmp_path_factory):
    return Path(make_video(tmp_path_factory.mktemp("clips") / "stream.mp4", seconds=2, size="160x90")).read_bytes()


def send(app, content, name="stream.mp4", headers=None, **kw):
    sent = {**OCTET, "X-Filename": quote(name), **(headers or {})}
    status, answer_headers, payload = app.request("POST", "/api/uploads", raw=content, headers=sent, **kw)
    return status, answer_headers, (json.loads(payload) if payload.startswith(b"{") else payload)


def folders(app):
    root = app.server.out_dir / "uploads"
    return sorted(p.name for p in root.iterdir()) if root.exists() else []


# --- a good upload ------------------------------------------------------------------------------------------------------------------


def test_a_video_is_copied_checked_and_named_by_an_id(app, video_bytes):
    status, _, info = send(app, video_bytes, "Friday stream (final).mp4")
    assert status == 201
    assert uploads.UPLOAD_ID.fullmatch(info["id"]) and info["name"] == "Friday stream (final).mp4" and info["size"] == len(video_bytes)
    assert info["duration"] == pytest.approx(2, abs=0.5) and (info["width"], info["height"]) == (160, 90)
    stored = app.server.out_dir / "uploads" / info["id"] / "Friday stream (final).mp4"
    assert stored.read_bytes() == video_bytes and [p.name for p in stored.parent.iterdir()] == [stored.name]  # no .part left
    assert str(app.server.out_dir) not in json.dumps(info)  # the page is told an id, not where the file is


def test_the_name_is_made_safe_whatever_the_browser_sends(app, video_bytes):
    _, _, info = send(app, video_bytes, "../../../etc/cron.d/evil.mp4")
    assert info["name"] == "evil.mp4" and (app.server.out_dir / "uploads" / info["id"] / "evil.mp4").is_file()
    _, _, info = send(app, video_bytes, "C:\\Users\\me\\Videos\\Stream 2.MKV")
    assert info["name"] == "Stream 2.mkv"
    assert sorted(p.name for p in app.server.out_dir.iterdir()) == ["uploads"]  # nothing was written anywhere else under the output folder
    assert not (app.home / "etc").exists()


# --- turned away --------------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, message",
    [("notes.txt", "doesn't look like a video"), ("archive.zip", "doesn't look like a video"), ("noextension", "doesn't look like a video"), ("", "no name")],
)
def test_only_video_file_names_are_taken(app, video_bytes, name, message):
    status, _, answer = send(app, video_bytes, name)
    assert status == 400 and message in answer["error"] and folders(app) == []


def test_a_missing_name_is_refused(app, video_bytes):
    status, _, answer = app.request("POST", "/api/uploads", raw=video_bytes, headers=OCTET)
    assert status == 400 and folders(app) == []


def test_something_that_is_not_a_video_is_turned_away_and_nothing_is_kept(app):
    status, _, answer = send(app, b"this is not a video" * 1000, "fake.mp4")
    assert status == 400 and answer["error"] and folders(app) == []


def test_a_video_with_no_sound_is_turned_away_with_the_reason(app, tmp_path):
    silent = Path(make_video(tmp_path / "silent.mp4", seconds=2, size="160x90", audio=False)).read_bytes()
    status, _, answer = send(app, silent, "silent.mp4")
    assert status == 400 and "sound" in answer["error"] and folders(app) == []


def test_an_empty_file_is_refused(app):
    status, _, answer = send(app, b"", "empty.mp4")
    assert status == 400 and "empty" in answer["error"]


def test_a_video_that_will_not_fit_is_refused_before_it_is_sent_and_the_connection_is_closed(app, video_bytes):
    app.server.uploads.free_bytes = lambda folder: 1000
    status, headers, answer = send(app, video_bytes, "big.mp4")
    assert status == 507 and "isn't room" in answer["error"] and headers["connection"] == "close" and folders(app) == []


def test_a_file_bigger_than_the_limit_is_refused_from_its_declared_size(app, monkeypatch):
    monkeypatch.setattr(uploads, "MAX_UPLOAD", 1000)
    status, headers, answer = send(app, b"x" * 2000, "huge.mp4")
    assert status == 413 and headers["connection"] == "close" and folders(app) == []


def test_an_upload_that_stops_part_way_leaves_nothing_behind(app, video_bytes):
    # The video check is replaced by one that accepts anything, so it is the count of bytes alone that has to turn this away
    # (half of a real video is often still something a video check can read).
    app.server.uploads.probe = lambda path: sources.MediaInfo(
        duration=2.0, width=160, height=90, fps=30.0, has_audio=True, size_bytes=1, video_codec="h264", container="mp4"
    )
    with socket.create_connection(("127.0.0.1", app.port), timeout=10) as conn:
        head = (
            f"POST /api/uploads HTTP/1.1\r\nHost: 127.0.0.1:{app.port}\r\nCookie: {srv.COOKIE_NAME}={app.token}\r\nX-Requested-With: clipper\r\n"
            f"Content-Type: application/octet-stream\r\nX-Filename: half.mp4\r\nContent-Length: {len(video_bytes)}\r\n\r\n"
        )
        conn.sendall(head.encode() + video_bytes[: len(video_bytes) // 2])
        conn.shutdown(socket.SHUT_WR)  # the browser went away
        reply = b""
        while chunk := conn.recv(4096):
            reply += chunk
    assert reply.startswith(b"HTTP/1.1 400") and b"stopped part-way" in reply
    assert folders(app) == []
    assert app.get("/api/state")[0] == 200  # and the server carries on


# --- who may upload -----------------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kw",
    [
        dict(cookie=False),
        dict(cookie="not-the-token"),
        dict(headers={"X-Requested-With": "other"}),
        dict(headers={"Origin": "http://evil.example"}),
        dict(headers={"Origin": "null"}),
        dict(headers={"Content-Type": "application/json"}),
        dict(headers={"Content-Type": "text/plain"}),
        dict(host="evil.example"),
    ],
)
def test_an_upload_needs_the_cookie_the_custom_header_a_same_origin_request_and_the_right_type(app, video_bytes, kw):
    status, headers, _ = send(app, video_bytes, **kw)
    assert status == 403 and folders(app) == []
    assert status != 403 or headers.get("connection") == "close"


def test_a_same_origin_upload_with_an_origin_header_is_accepted(app, video_bytes):
    status, _, _ = send(app, video_bytes, headers={"Origin": f"http://127.0.0.1:{app.port}"})
    assert status == 201


def test_a_length_that_is_not_a_number_is_refused(app, video_bytes):
    status, _, _ = send(app, video_bytes, headers={"Content-Length": "abc"})
    assert status in (400, 411) and folders(app) == []


# --- listing, using and removing ------------------------------------------------------------------------------------------------------


def test_uploaded_videos_are_listed_with_their_size_and_removed_by_id(app, video_bytes):
    _, _, first = send(app, video_bytes, "one.mp4")
    _, _, second = send(app, video_bytes, "two.mp4")
    status, listing = app.get("/api/uploads")
    assert status == 200 and {u["name"] for u in listing["uploads"]} == {"one.mp4", "two.mp4"}
    item = next(u for u in listing["uploads"] if u["name"] == "one.mp4")
    assert item["id"] == first["id"] and item["size"] == len(video_bytes) and item["kind"] == "upload" and item["sessions"] == []
    assert "path" not in item and str(app.server.out_dir) not in json.dumps(listing)

    assert app.post("/api/uploads/delete", {"id": first["id"]}) == (200, {"removed": True})
    assert [u["name"] for u in app.get("/api/uploads")[1]["uploads"]] == ["two.mp4"]
    assert app.post("/api/uploads/delete", {"id": first["id"]}) == (200, {"removed": False})  # already gone
    assert (app.server.out_dir / "uploads" / second["id"] / "two.mp4").is_file()


@pytest.mark.parametrize("bad", ["", "..", "../uploads", "x" * 12 + "/..", "drive-../../..", "short", "has space 12", None, 7, ["a"], "a" * 13])
def test_only_ids_this_program_made_can_be_removed(app, video_bytes, bad):
    _, _, info = send(app, video_bytes, "keep.mp4")
    sentinel = app.server.out_dir / "sentinel.txt"
    sentinel.write_text("do not delete")
    status, answer = app.post("/api/uploads/delete", {"id": bad})
    assert status == 200 and answer == {"removed": False}
    assert sentinel.is_file() and (app.server.out_dir / "uploads" / info["id"] / "keep.mp4").is_file()


def test_a_listed_video_says_which_sessions_were_made_from_it(app, video_bytes):
    _, _, info = send(app, video_bytes, "stream.mp4")
    path = app.server.uploads.path_for(info["id"])
    session = app.server.out_dir / "sessions" / "20261120_101757"
    session.mkdir(parents=True)
    (session / "session_data.json").write_text(json.dumps({"url": str(path), "highlights": []}), encoding="utf-8")
    item = app.get("/api/uploads")[1]["uploads"][0]
    assert item["sessions"] == ["20261120_101757"]


def test_downloads_from_google_drive_are_listed_and_removable_too(app, video_bytes):
    folder = app.server.out_dir / "uploads" / "drive-1AbCdEfGhI"
    folder.mkdir(parents=True)
    (folder / "Friday stream.mp4").write_bytes(video_bytes)
    (folder / "Other.mp4.part").write_bytes(b"x")
    listing = app.get("/api/uploads")[1]["uploads"]
    assert [(u["id"], u["kind"], u["name"]) for u in listing] == [("drive-1AbCdEfGhI", "drive", "Friday stream.mp4")]
    assert app.post("/api/uploads/delete", {"id": "drive-1AbCdEfGhI"}) == (200, {"removed": True}) and not folder.exists()


def test_an_uploaded_video_can_be_the_source_of_a_job_and_the_command_names_its_path_not_the_page(app, video_bytes):
    _, _, info = send(app, video_bytes, "stream.mp4")
    path = app.server.uploads.path_for(info["id"])
    status, started = app.post("/api/jobs", {"kind": "find", "source": {"type": "upload", "id": info["id"]}, "style": "drama"})
    assert status == 201
    command = app.server.jobs.get(started["id"]).command
    assert command[command.index("find") + 1] == str(path)
    assert app.wait(started["id"])["status"] == "done"


@pytest.mark.parametrize("source", [{"type": "upload", "id": "nope12345678"}, {"type": "upload", "id": "../../etc/passwd"}, {"type": "upload"}, {"type": "upload", "id": "/etc/passwd"}])
def test_an_upload_id_that_this_program_did_not_make_cannot_start_a_job(app, source):
    status, answer = app.post("/api/jobs", {"kind": "find", "source": source})
    assert status == 400 and "isn't on this computer any more" in answer["error"]


def test_a_path_cannot_be_given_as_a_link(app):
    for url in ("/etc/passwd", "file:///etc/passwd", "~/Movies/stream.mp4", "C:\\video.mp4"):
        status, answer = app.post("/api/jobs", {"kind": "find", "url": url})
        assert status == 400 and "YouTube or Google Drive link" in answer["error"], url


def test_leftovers_of_a_stopped_program_are_swept_but_never_a_drive_download_in_progress(tmp_path, video_bytes):
    root = tmp_path / "uploads"
    (root / "abcdefghijkl").mkdir(parents=True)
    (root / "abcdefghijkl" / "half.mp4.part").write_bytes(b"x")
    (root / "mnopqrstuvwx").mkdir()
    (root / "mnopqrstuvwx" / "done.mp4").write_bytes(video_bytes)
    (root / "drive-1AbCdEfGhI").mkdir()
    (root / "drive-1AbCdEfGhI" / "big.mp4.part").write_bytes(b"x")  # carried on from next time
    uploads.Uploader(root).sweep()
    assert sorted(p.name for p in root.iterdir()) == ["drive-1AbCdEfGhI", "mnopqrstuvwx"]
