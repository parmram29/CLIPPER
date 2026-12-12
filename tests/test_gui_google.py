"""Connecting Google Drive from the app: the sign-in that ends on the app's own address, the video list, disconnecting.

The app is the real server; Google is the stand-in on this computer (tests/fake_google_server.py), which checks the PKCE proof, the
client secret, the return address, and that a code works once.
"""

import json
import stat
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import pytest

from clipper import oauth, transcribe
from fake_google_server import drive_error
from test_gui_server import App, app  # noqa: F401 - the same running app the server tests use


def start(app, fake_google):
    """Press Connect: the address the browser is sent to, and what a person who says yes on Google's page brings back."""
    status, answer = app.post("/api/google/connect")
    assert status == 200, answer
    query = {k: v[0] for k, v in parse_qs(urlparse(answer["url"]).query).items()}
    return answer["url"], query


def come_back(app, query, **kw):
    """Google redirects the browser to the app: a visit from another site, so no cookie is sent with it."""
    return app.request("GET", f"{oauth.CALLBACK_PATH}?{query}", cookie=False, **kw)


def connect(app, fake_google):
    url, query = start(app, fake_google)
    code = fake_google.issue_code(url)
    status, headers, page = come_back(app, f"code={code}&state={query['state']}")
    assert status == 200, page
    return page


# --- before anything is set up --------------------------------------------------------------------------------------------------------


def test_without_a_google_client_the_app_says_how_to_set_one_up(app):
    status, answer = app.get("/api/google/status")
    assert status == 200 and answer["configured"] is False and answer["connected"] is False and "CLIPPER_GOOGLE_CLIENT_ID" in answer["message"]
    status, answer = app.post("/api/google/connect")
    assert status == 400 and "Desktop app" in answer["error"]
    status, answer = app.get("/api/google/files")
    assert status == 400 and answer["signed_out"] is False and "isn't set up yet" in answer["error"]


def test_with_a_client_but_no_sign_in_the_app_says_to_connect(app, fake_google):
    assert app.get("/api/google/status")[1] == {"configured": True, "connected": False, "email": "", "message": "Google Drive is set up but not connected yet."}
    status, answer = app.get("/api/google/files")
    assert status == 409 and answer["signed_out"] is True and "isn't connected" in answer["error"]
    assert fake_google.requests == []  # none of this needed Google


# --- the sign-in ----------------------------------------------------------------------------------------------------------------------


def test_connect_sends_the_browser_to_google_with_this_apps_own_return_address(app, fake_google):
    url, query = start(app, fake_google)
    parts = urlparse(url)
    assert (parts.scheme, parts.netloc, parts.path) == ("https", "accounts.google.com", "/o/oauth2/v2/auth")
    assert query["client_id"] == fake_google.client_id and query["response_type"] == "code" and query["scope"] == oauth.DRIVE_READONLY
    assert query["redirect_uri"] == f"http://127.0.0.1:{app.port}{oauth.CALLBACK_PATH}"  # this app, on the loopback address Google allows
    assert query["code_challenge_method"] == "S256" and len(query["code_challenge"]) == 43 and len(query["state"]) >= 40
    assert query["access_type"] == "offline" and "client_secret" not in query


def test_a_person_who_says_yes_comes_back_connected_without_any_cookie(app, fake_google):
    page = connect(app, fake_google).decode()
    assert "Google Drive is connected" in page and "streamer@example.com" in page and 'href=/' in page
    status, answer = app.get("/api/google/status")
    assert answer["connected"] is True and answer["email"] == "streamer@example.com" and "streamer@example.com" in answer["message"]


def test_the_page_google_returns_to_is_a_page_the_browser_will_show_under_the_apps_policy(app, fake_google):
    url, query = start(app, fake_google)
    status, headers, page = come_back(app, f"code={fake_google.issue_code(url)}&state={query['state']}")
    policy = headers["content-security-policy"]
    assert headers["content-type"].startswith("text/html") and "default-src 'none'" in policy and "unsafe-inline" not in policy
    assert b"<script" not in page and b"/static/style.css" in page and headers["referrer-policy"] == "no-referrer" and headers["cache-control"] == "no-store"


def test_the_sign_in_is_saved_for_this_person_only_and_the_app_never_shows_the_tokens(app, fake_google):
    connect(app, fake_google)
    saved = Path(oauth.default_store_path())
    assert saved.is_file() and stat.S_IMODE(saved.stat().st_mode) == 0o600 and stat.S_IMODE(saved.parent.stat().st_mode) == 0o700
    tokens = json.loads(saved.read_text())
    everything = b"".join(
        app.request("GET", path)[2] for path in ("/api/state", "/api/google/status", "/api/sessions", "/api/uploads")
    ).decode()
    assert tokens["refresh_token"] not in everything and tokens["access_token"] not in everything and fake_google.client_secret not in everything


def test_the_state_the_page_reads_includes_google_and_the_speech_setup(app, fake_google, monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    state = app.get("/api/state")[1]
    assert state["google"]["configured"] is True and state["stt"]["ok"] is False and "Nothing is set up to listen" in state["stt"]["message"]
    monkeypatch.setenv("CLIPPER_STT_API_KEY", "stt-key-1234567890")
    assert app.get("/api/state")[1]["stt"] == {"ok": True, "mode": "api", "message": "speech-to-text: whisper-1 on api.openai.com"}
    connect(app, fake_google)
    assert app.get("/api/state")[1]["google"]["connected"] is True


# --- a visit to the return address that is not a real sign-in -------------------------------------------------------------------------


def test_a_visit_with_an_unknown_state_is_refused_and_connects_nothing(app, fake_google):
    status, _, page = come_back(app, "code=anything&state=not-a-real-state")
    assert status == 400 and b"isn&#x27;t valid" in page
    assert app.get("/api/google/status")[1]["connected"] is False and fake_google.calls("/token") == []


def test_a_stray_visit_does_not_spoil_the_real_sign_in(app, fake_google):
    url, query = start(app, fake_google)
    assert come_back(app, "code=x&state=guess")[0] == 400
    status, _, _ = come_back(app, f"code={fake_google.issue_code(url)}&state={query['state']}")
    assert status == 200 and app.get("/api/google/status")[1]["connected"] is True


def test_a_sign_in_works_once_a_replayed_return_is_refused(app, fake_google):
    url, query = start(app, fake_google)
    code = fake_google.issue_code(url)
    assert come_back(app, f"code={code}&state={query['state']}")[0] == 200
    assert come_back(app, f"code={code}&state={query['state']}")[0] == 400
    assert len(fake_google.calls("/token")) == 1  # the second visit never reached Google


def test_a_person_who_says_no_is_told_so_and_nothing_is_saved(app, fake_google):
    _, query = start(app, fake_google)
    status, _, page = come_back(app, f"error=access_denied&state={query['state']}")
    assert status == 400 and b"didn" in page and b"allow CLIPPER" in page
    assert app.get("/api/google/status")[1]["connected"] is False and not Path(oauth.default_store_path()).exists()


def test_what_arrives_on_the_address_is_never_put_into_the_page_as_markup(app, fake_google):
    _, query = start(app, fake_google)
    status, _, page = come_back(app, f"error=%3Cscript%3Ealert(1)%3C/script%3E%3Cimg%20src=x&state={query['state']}")
    assert status == 400 and b"<script>" not in page and b"<img" not in page and b"&lt;script&gt;" in page


def test_the_return_address_answers_only_to_this_apps_own_name(app, fake_google):
    _, query = start(app, fake_google)
    for host in ("evil.example", f"evil.example:{app.port}", "127.0.0.1"):
        assert come_back(app, f"code=x&state={query['state']}", host=host)[0] == 403, host
    assert app.request("POST", oauth.CALLBACK_PATH, {}, cookie=False)[0] == 403  # only a visit (GET) is the way back from Google


def test_changing_the_client_after_pressing_connect_makes_the_old_sign_in_unusable(app, fake_google, monkeypatch):
    url, query = start(app, fake_google)
    monkeypatch.setenv("CLIPPER_GOOGLE_CLIENT_ID", "another-client.apps.googleusercontent.com")
    start(app, fake_google)  # a new start with the new client replaces what was waiting
    assert come_back(app, f"code={fake_google.issue_code(url)}&state={query['state']}")[0] == 400


def test_google_refusing_the_code_is_explained(app, fake_google):
    url, query = start(app, fake_google)
    status, _, page = come_back(app, f"code=a-code-google-never-issued&state={query['state']}")
    assert status == 400 and b"no longer accepts" in page and app.get("/api/google/status")[1]["connected"] is False


def test_google_not_giving_a_long_lasting_sign_in_is_explained(app, fake_google):
    fake_google.omit_refresh = True
    url, query = start(app, fake_google)
    status, _, page = come_back(app, f"code={fake_google.issue_code(url)}&state={query['state']}")
    assert status == 400 and b"long-lasting" in page


# --- the list of videos ---------------------------------------------------------------------------------------------------------------


def test_the_connected_accounts_videos_are_listed_for_the_picker(app, fake_google):
    fake_google.add_file("1" * 25, "Old.mp4", b"x" * 10, modified="2026-01-01T00:00:00.000Z")
    fake_google.add_file("2" * 25, "Friday stream.mkv", b"x" * 3000, mime="video/x-matroska", modified="2026-12-01T00:00:00.000Z", duration_ms=5_400_000)
    fake_google.add_file("3" * 25, "notes.pdf", b"x", mime="application/pdf")
    connect(app, fake_google)
    status, answer = app.get("/api/google/files")
    assert status == 200 and answer["next"] == ""
    assert [f["name"] for f in answer["files"]] == ["Friday stream.mkv", "Old.mp4"]
    assert answer["files"][0] == {"id": "2" * 25, "name": "Friday stream.mkv", "size": 3000, "modified": "2026-12-01", "duration": 5400.0, "width": 1920, "height": 1080}


def test_the_list_can_be_searched(app, fake_google):
    for n in range(5):
        fake_google.add_file(f"{n}" * 25, f"Stream {n}.mp4" if n % 2 == 0 else f"Other {n}.mp4", b"x", modified=f"2026-11-0{n + 1}T00:00:00.000Z")
    connect(app, fake_google)
    assert [f["name"] for f in app.get("/api/google/files?search=stream")[1]["files"]] == ["Stream 4.mp4", "Stream 2.mp4", "Stream 0.mp4"]
    assert app.get("/api/google/files?search=it%27s%20%5C")[0] == 200  # quotes and backslashes in a search are only text
    assert len(app.get("/api/google/files")[1]["files"]) == 5


def test_a_page_token_that_is_not_one_is_refused_before_google_is_asked(app, fake_google):
    connect(app, fake_google)
    before = len(fake_google.requests)
    for bad in ("a b", "x" * 600, "<script>", "a'b", "a;b", "a&b=c", "a\x00b", "100%"):
        assert app.get(f"/api/google/files?page={quote(bad, safe='')}")[0] == 400, bad
    assert len(fake_google.requests) == before  # not one of them reached Google
    assert app.get("/api/google/files?page=0")[0] == 200  # a token as Google writes them goes through


def test_googles_complaints_about_the_list_reach_the_page_in_plain_words(app, fake_google):
    connect(app, fake_google)
    fake_google.queue("list", drive_error(403, "accessNotConfigured", "Google Drive API has not been used in project 1 before or it is disabled."))
    status, answer = app.get("/api/google/files")
    assert status == 400 and "not switched on for your Google Cloud project" in answer["error"]
    fake_google.queue("list", drive_error(503, "backendError", "Backend Error"))
    status, answer = app.get("/api/google/files")
    assert status == 502 and "having trouble" in answer["error"]


def test_a_sign_in_google_has_withdrawn_is_forgotten_and_the_page_is_told_to_connect_again(app, fake_google):
    connect(app, fake_google)
    fake_google.refresh_tokens.clear()  # the person removed CLIPPER from their Google account's connected apps
    fake_google.expire_access_tokens()
    status, answer = app.get("/api/google/files")
    assert status == 409 and answer["signed_out"] is True and "no longer accepts" in answer["error"]
    assert app.get("/api/google/status")[1]["connected"] is False and not Path(oauth.default_store_path()).exists()


# --- disconnecting ----------------------------------------------------------------------------------------------------------------------


def test_disconnecting_tells_google_and_forgets_the_sign_in(app, fake_google):
    connect(app, fake_google)
    refresh = json.loads(Path(oauth.default_store_path()).read_text())["refresh_token"]
    status, answer = app.post("/api/google/disconnect")
    assert status == 200 and "Google has been told to forget" in answer["message"] and answer["status"]["connected"] is False
    assert [c["body"]["token"] for c in fake_google.calls("/revoke")] == [refresh] and not Path(oauth.default_store_path()).exists()
    assert app.post("/api/google/disconnect")[1]["message"] == "Google Drive was not connected."


# --- who may do any of this ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/api/google/status", "/api/google/files", "/api/uploads"])
def test_the_google_and_upload_pages_need_the_cookie(app, fake_google, path):
    assert app.request("GET", path, cookie=False)[0] == 403
    assert app.request("GET", path, cookie="nope")[0] == 403


@pytest.mark.parametrize("path", ["/api/google/connect", "/api/google/disconnect", "/api/uploads/delete", "/api/settings"])
@pytest.mark.parametrize("kw", [dict(cookie=False), dict(headers={"X-Requested-With": "other"}), dict(headers={"Origin": "http://evil.example"}), dict(post_ok=False)])
def test_changing_anything_about_google_or_keys_needs_the_same_protections_as_every_other_change(app, fake_google, path, kw):
    assert app.post(path, {}, **kw)[0] == 403
    assert fake_google.requests == []


def test_the_connect_button_starts_nothing_a_hostile_page_could_finish(app, fake_google):
    """A page in another tab can't press Connect (no cookie, no header), and can't finish a sign-in it didn't start (no state)."""
    assert app.request("POST", "/api/google/connect", {}, cookie=False)[0] == 403
    assert come_back(app, "code=x&state=")[0] == 400
    assert app.get("/api/google/status")[1]["connected"] is False
