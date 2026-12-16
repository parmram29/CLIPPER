"""Publishing to YouTube from the app: connecting it beside Google Drive, the Shorts words for every moment, and sending a clip as a job.

The app is the real server and every job is the real command line (tests/gui_google_cli.py); only Google is the stand-in on this
computer (tests/fake_google_server.py), so a sent clip really goes through the sign-in, the upload and the note that records it.
"""

import json
import shutil
import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import oauth, youtube
from clipper.gui import sessions
from clipper.gui.server import ClipperServer
from fake_google_server import YOUTUBE_PIECES, YOUTUBE_START, drive_error
from test_gui_server import App

WRAPPER = Path(__file__).parent / "gui_google_cli.py"


@pytest.fixture
def yt(tmp_path, monkeypatch, fake_google, gui_real_run):
    """The real app on a copy of a finished session (clips 1 and 2 made, 3 and 4 not), with the stand-in Google behind it."""
    base, _, _ = gui_real_run
    home, project = tmp_path / "home", tmp_path / "project"
    home.mkdir()
    project.mkdir()
    shutil.copytree(base / "out", project / "out")
    sid = next((project / "out" / "sessions").iterdir()).name
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    monkeypatch.setenv("CLIPPER_API_KEY", "test-key-abcdefgh")
    monkeypatch.setenv("FAKE_GOOGLE_BASE", fake_google.base)  # read by the jobs, which are separate programs
    monkeypatch.setattr(youtube, "UPLOAD_URL", fake_google.base + YOUTUBE_START)
    server = ClipperServer(0, project_dir=project, out_dir="out", base_command=[sys.executable, "-u", str(WRAPPER)])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield SimpleNamespace(app=App(server, home), google=fake_google, sid=sid, folder=project / "out" / "sessions" / sid)
    server.shutdown()
    server.jobs.shutdown()
    server.server_close()
    thread.join(timeout=5)


def start(yt, service):
    """Press Connect on the Google Drive or YouTube card: the address the browser is sent to, and its query."""
    status, answer = yt.app.post(f"/api/{service}/connect")
    assert status == 200, answer
    return answer["url"], {k: v[0] for k, v in parse_qs(urlparse(answer["url"]).query).items()}


def come_back(yt, url, query):
    """A person says yes on Google's page and the browser returns to the app (a visit from another site: no cookie)."""
    code = yt.google.issue_code(url)
    return yt.app.request("GET", f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}", cookie=False)


def connect(yt, service):
    url, query = start(yt, service)
    status, _, page = come_back(yt, url, query)
    assert status == 200, page
    return page.decode()


def send(yt, clip=1, **extra):
    """Press the button under a clip. Returns the finished job."""
    status, answer = yt.app.post("/api/jobs", {"kind": "youtube", "session": yt.sid, "clip": clip, **extra})
    assert status == 201, answer
    return yt.app.wait(answer["id"])


# --- connecting it, beside Google Drive -------------------------------------------------------------------------------------------------


def test_the_state_the_page_reads_has_a_youtube_entry_that_is_separate_from_drive(yt):
    state = yt.app.get("/api/state")[1]
    assert state["youtube"] == {"configured": True, "connected": False, "email": "", "message": "YouTube is set up but not connected yet."}
    connect(yt, "youtube")
    state = yt.app.get("/api/state")[1]
    assert state["youtube"]["connected"] is True and state["google"]["connected"] is False
    assert yt.app.get("/api/youtube/status")[1]["connected"] is True and yt.app.get("/api/google/status")[1]["connected"] is False


def test_without_a_google_client_the_youtube_card_says_so(yt, monkeypatch):
    monkeypatch.delenv("CLIPPER_GOOGLE_CLIENT_ID")
    monkeypatch.delenv("CLIPPER_GOOGLE_CLIENT_SECRET")
    status, answer = yt.app.get("/api/youtube/status")
    assert status == 200 and answer["configured"] is False and "YouTube isn't set up yet" in answer["message"]
    status, answer = yt.app.post("/api/youtube/connect")
    assert status == 400 and "Desktop app" in answer["error"]


def test_connect_asks_google_for_the_upload_permission_and_nothing_else(yt):
    url, query = start(yt, "youtube")
    assert (urlparse(url).netloc, urlparse(url).path) == ("accounts.google.com", "/o/oauth2/v2/auth")
    assert query["scope"] == oauth.YOUTUBE_UPLOAD == "https://www.googleapis.com/auth/youtube.upload"  # one permission, not Drive's, not "manage"
    assert query["redirect_uri"] == f"http://127.0.0.1:{yt.app.port}{oauth.CALLBACK_PATH}" and query["code_challenge_method"] == "S256"
    assert query["access_type"] == "offline" and "client_secret" not in query
    assert query["scope"] != start(yt, "google")[1]["scope"] == oauth.DRIVE_READONLY


def test_the_page_google_returns_to_says_which_thing_was_connected(yt):
    page = connect(yt, "youtube")
    assert "YouTube is connected" in page and "upload clips to your YouTube channel" in page and "Google Drive" not in page
    drive_page = connect(yt, "google")
    assert "Google Drive is connected" in drive_page and "YouTube" not in drive_page


def test_each_sign_in_is_saved_on_its_own_with_its_own_permission(yt):
    drive_url, drive_query = start(yt, "google")
    youtube_url, youtube_query = start(yt, "youtube")  # both are open at the same time, as in two browser tabs
    assert come_back(yt, youtube_url, youtube_query)[0] == 200  # finishing YouTube's must not use up or confuse Drive's
    assert yt.app.get("/api/youtube/status")[1]["connected"] is True and yt.app.get("/api/google/status")[1]["connected"] is False
    assert come_back(yt, drive_url, drive_query)[0] == 200
    assert yt.app.get("/api/google/status")[1]["connected"] is True
    youtube_file = oauth.default_store_path(service=oauth.YOUTUBE)
    drive_file = oauth.default_store_path(service=oauth.DRIVE)
    assert youtube_file != drive_file and youtube_file.is_file() and drive_file.is_file()
    scopes = sorted(yt.google.refresh_scopes.values())
    assert scopes == sorted([oauth.DRIVE_READONLY, oauth.YOUTUBE_UPLOAD])  # nothing was granted that wasn't asked for


def test_a_sign_in_cannot_be_finished_twice_or_by_a_made_up_state(yt):
    url, query = start(yt, "youtube")
    assert come_back(yt, url, query)[0] == 200
    assert come_back(yt, url, query)[0] != 200  # the code and state were used up
    status, _, _ = yt.app.request("GET", f"{oauth.CALLBACK_PATH}?code=x&state=made-up", cookie=False)
    assert status != 200 and yt.app.get("/api/youtube/status")[1]["connected"] is True


def test_disconnecting_youtube_leaves_google_drive_connected(yt):
    connect(yt, "youtube")
    connect(yt, "google")
    status, answer = yt.app.post("/api/youtube/disconnect")
    assert status == 200 and "YouTube" in answer["message"] and answer["status"]["connected"] is False
    assert yt.app.get("/api/google/status")[1]["connected"] is True
    assert not oauth.default_store_path(service=oauth.YOUTUBE).exists() and oauth.default_store_path(service=oauth.DRIVE).is_file()
    assert len(yt.google.calls("/revoke")) == 1  # Google was asked to forget the YouTube permission only


def test_a_youtube_only_sign_in_cannot_list_drive_files(yt):
    connect(yt, "youtube")
    status, answer = yt.app.get("/api/google/files")
    assert status == 409 and answer["signed_out"] is True
    assert yt.google.calls("/drive/v3/files") == []  # the YouTube sign-in was never even tried against Drive


def test_the_app_never_shows_the_youtube_tokens(yt):
    connect(yt, "youtube")
    tokens = json.loads(oauth.default_store_path(service=oauth.YOUTUBE).read_text())
    everything = b"".join(yt.app.request("GET", path)[2] for path in ("/api/state", "/api/youtube/status", f"/api/sessions/{yt.sid}")).decode()
    assert tokens["refresh_token"] not in everything and tokens["access_token"] not in everything and yt.google.client_secret not in everything


# --- what the page is given for each moment ---------------------------------------------------------------------------------------------


def test_every_moment_comes_with_the_post_that_would_be_sent_and_no_upload_record_yet(yt):
    data = yt.app.get(f"/api/sessions/{yt.sid}")[1]
    assert len(data["picks"]) == 4
    for pick in data["picks"]:
        assert set(pick["shorts"]) == {"title", "description", "tags"} and pick["shorts"]["title"] and pick["youtube"] is None
        assert len(pick["shorts"]["title"]) <= youtube.TITLE_MAX and len(pick["shorts"]["description"]) <= youtube.DESCRIPTION_MAX
        assert "<" not in pick["shorts"]["title"] + pick["shorts"]["description"] and ">" not in pick["shorts"]["title"] + pick["shorts"]["description"]
    first = data["picks"][0]
    assert first["social"]["hashtags"] == ["drama", "realitytv", "fyp"]
    assert first["shorts"]["description"].endswith("#drama #realitytv #fyp")  # the hashtags go last in the description
    assert yt.google.requests == []  # reading a session never calls Google


# --- sending a clip ---------------------------------------------------------------------------------------------------------------------


def test_a_clip_is_sent_as_a_private_job_and_the_session_then_says_where_it_went(yt):
    connect(yt, "youtube")
    snap = send(yt, clip=1)
    assert snap["status"] == "done" and snap["kind"] == "youtube" and snap["session"] == yt.sid, snap
    assert [s["label"] for s in snap["progress"]["steps"]] == ["Sending the clip to YouTube"] and snap["progress"]["steps"][0]["state"] == "done"
    assert snap["progress"]["percent"] == 100
    [video] = yt.google.videos
    assert video["privacy"] == "private" and video["notify"] == ["false"]
    assert video["snippet"]["title"] == yt.app.get(f"/api/sessions/{yt.sid}")[1]["picks"][0]["shorts"]["title"]
    assert video["data"] == (yt.folder / "clips" / "clip_000" / "master.mp4").read_bytes()  # the clip's own file, whole
    picks = yt.app.get(f"/api/sessions/{yt.sid}")[1]["picks"]
    record = picks[0]["youtube"]
    assert record["video_id"] == video["id"] and record["privacy"] == "private"
    assert record["url"] == f"https://www.youtube.com/watch?v={video['id']}" and record["studio_url"].startswith("https://studio.youtube.com/video/")
    assert picks[1]["youtube"] is None  # only that clip was sent
    assert len(yt.google.calls(YOUTUBE_START, "POST")) == 1 and yt.google.calls(YOUTUBE_PIECES, "PUT")
    assert all(r["path"] in ("/token", YOUTUBE_START, YOUTUBE_PIECES) for r in yt.google.requests)  # nothing else was asked of Google


def test_the_progress_screen_can_follow_the_upload(yt):
    connect(yt, "youtube")
    status, answer = yt.app.post("/api/jobs", {"kind": "youtube", "session": yt.sid, "clip": 2})
    assert status == 201
    yt.app.wait(answer["id"])
    log = "\n".join(yt.app.get(f"/api/jobs/{answer['id']}?since=0")[1]["lines"])
    assert 'YouTube: uploading "' in log and "as private" in log and "YouTube: uploaded https://www.youtube.com/watch?v=" in log


def test_public_is_refused_before_any_job_starts_unless_the_page_says_the_person_confirmed(yt):
    connect(yt, "youtube")
    asked = len(yt.google.requests)  # the sign-in itself
    for extra in ({}, {"confirm_public": False}, {"confirm_public": "true"}, {"confirm_public": 1}, {"confirm_public": None}):
        status, answer = yt.app.post("/api/jobs", {"kind": "youtube", "session": yt.sid, "clip": 1, "privacy": "public", **extra})
        assert status == 400 and "confirmation" in answer["error"], (extra, answer)
    assert yt.google.videos == [] and len(yt.google.requests) == asked  # not even a job ran
    snap = send(yt, clip=1, privacy="public", confirm_public=True)
    assert snap["status"] == "done" and yt.google.videos[0]["privacy"] == "public"


def test_confirming_does_not_make_a_private_or_unlisted_clip_public(yt):
    connect(yt, "youtube")
    send(yt, clip=1, privacy="unlisted", confirm_public=True)
    send(yt, clip=2, confirm_public=True)
    assert [v["privacy"] for v in yt.google.videos] == ["unlisted", "private"]


def test_a_bad_request_never_becomes_a_job(yt):
    connect(yt, "youtube")
    asked = len(yt.google.requests)
    for body in (
        {"clip": 0}, {"clip": -3}, {"clip": "x"}, {"clip": 100000}, {}, {"clip": 1, "privacy": "everyone"}, {"clip": 1, "privacy": ["public"]},
        {"clip": 1, "session": "../../etc"}, {"clip": 1, "session": "20200101_000000"},
    ):
        payload = {"kind": "youtube", "session": yt.sid, **body}
        status, answer = yt.app.post("/api/jobs", payload)
        assert status in (400, 404), (body, status, answer)
    assert len(yt.google.requests) == asked and yt.google.videos == []


def test_a_clip_that_is_not_made_yet_fails_in_plain_words(yt):
    connect(yt, "youtube")
    snap = send(yt, clip=3)
    assert snap["status"] == "failed" and "isn't made yet" in snap["error"], snap
    assert yt.google.videos == []


def test_sending_a_clip_that_is_already_on_the_channel_needs_an_explicit_again(yt):
    connect(yt, "youtube")
    assert send(yt, clip=1)["status"] == "done"
    snap = send(yt, clip=1)
    assert snap["status"] == "failed" and "already uploaded" in snap["error"] and len(yt.google.videos) == 1
    assert send(yt, clip=1, again=True)["status"] == "done" and len(yt.google.videos) == 2
    assert yt.app.get(f"/api/sessions/{yt.sid}")[1]["picks"][0]["youtube"]["video_id"] == yt.google.videos[1]["id"]


def test_sending_without_a_connection_fails_in_plain_words_and_posts_nothing(yt):
    snap = send(yt, clip=1)
    assert snap["status"] == "failed" and "YouTube isn't connected" in snap["error"], snap
    assert yt.google.videos == [] and yt.google.calls(YOUTUBE_START) == []


def test_a_refusal_from_youtube_reaches_the_page_in_plain_words(yt):
    connect(yt, "youtube")
    yt.google.queue("start", drive_error(403, "quotaExceeded", "The request cannot be completed because you have exceeded your quota."))
    snap = send(yt, clip=1)
    assert snap["status"] == "failed" and "100 uploads a day" in snap["error"]
    assert yt.app.get(f"/api/sessions/{yt.sid}")[1]["picks"][0]["youtube"] is None  # nothing was recorded as sent


def test_only_one_job_runs_at_a_time_so_a_second_send_is_refused_until_the_first_ends(yt):
    connect(yt, "youtube")
    yt.google.queue("start", drive_error(503, "backendError", "Backend Error"))  # the first send has to wait a moment before it tries again
    status, first = yt.app.post("/api/jobs", {"kind": "youtube", "session": yt.sid, "clip": 1})
    assert status == 201
    status, answer = yt.app.post("/api/jobs", {"kind": "youtube", "session": yt.sid, "clip": 2})
    assert status == 409 and "still working" in answer["error"]
    assert yt.app.wait(first["id"])["status"] == "done"
    assert send(yt, clip=2)["status"] == "done" and len(yt.google.videos) == 2  # and then the next one goes


def test_sessions_read_back_a_record_only_if_it_looks_right(yt):
    note = youtube.record_path(yt.folder, 0)
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(json.dumps({"video_id": "../../x", "privacy": "public", "url": "https://evil.example/", "studio_url": "javascript:alert(1)"}))
    assert sessions.read_session(yt.folder.parent.parent, yt.sid)["picks"][0]["youtube"] is None
    note.write_text(json.dumps({"video_id": "abcDEF12345", "privacy": "public", "url": "https://evil.example/", "studio_url": "javascript:alert(1)"}))
    record = sessions.read_session(yt.folder.parent.parent, yt.sid)["picks"][0]["youtube"]
    assert record["url"] == "https://www.youtube.com/watch?v=abcDEF12345" and record["studio_url"].startswith("https://studio.youtube.com/video/abcDEF12345")
