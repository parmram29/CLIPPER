"""Signing in to YouTube: the same arrangement as Google Drive (see test_oauth.py), but its own permission, its own saved sign-in, and its own words.

Google is the stand-in on this computer (tests/fake_google_server.py). What matters here is that the two things CLIPPER can be allowed to
do stay apart: the YouTube sign-in asks for the one upload permission and nothing else, is kept in its own file, never needs Drive to be
connected, and a sign-in that was started for one cannot be finished as the other.
"""

import json
import os
import stat
import time
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import oauth
from test_oauth import REDIRECT, get, simulated_browser

IS_POSIX = os.name == "posix"


def logins_for(service, tmp_path, clock=time.time):
    store = oauth.TokenStore(oauth.default_store_path(service=service))
    return oauth.Logins(oauth.load_client(service=service), store, clock, service=service), store


def sign_in(fake_google, logins, **override):
    address = logins.begin(REDIRECT)
    query = {k: v[0] for k, v in parse_qs(urlparse(address).query).items()}
    return logins.finish({"code": fake_google.issue_code(address), "state": query["state"], **override})


# --- what each service is ---------------------------------------------------------------------------------------------------------------


def test_each_service_asks_for_exactly_one_permission_and_keeps_its_own_file():
    assert oauth.SERVICES == (oauth.DRIVE, oauth.YOUTUBE)
    assert oauth.DRIVE.scope == "https://www.googleapis.com/auth/drive.readonly"
    assert oauth.YOUTUBE.scope == "https://www.googleapis.com/auth/youtube.upload"
    for service in oauth.SERVICES:
        assert service.scope.count(" ") == 0 and service.scope.startswith("https://www.googleapis.com/auth/")
    assert oauth.DRIVE.token_file != oauth.YOUTUBE.token_file
    assert oauth.default_store_path(service=oauth.DRIVE).name == "google_token.json"
    assert oauth.default_store_path(service=oauth.YOUTUBE).name == "youtube_token.json"
    assert oauth.default_store_path(service=oauth.DRIVE).parent == oauth.default_store_path(service=oauth.YOUTUBE).parent


def test_the_default_service_is_still_google_drive_so_nothing_that_existed_changed(fake_google, tmp_path):
    assert oauth.TOKEN_FILE == "google_token.json" and oauth.default_store_path().name == "google_token.json"
    logins = oauth.Logins(oauth.load_client(), oauth.TokenStore(tmp_path / "t.json"))
    assert parse_qs(urlparse(logins.begin(REDIRECT)).query)["scope"] == [oauth.DRIVE_READONLY]
    assert oauth.status(oauth.TokenStore(tmp_path / "none.json"))["message"] == "Google Drive is set up but not connected yet."


def test_each_services_messages_name_that_service(monkeypatch, tmp_path):
    monkeypatch.delenv("CLIPPER_GOOGLE_CLIENT_ID", raising=False)
    monkeypatch.delenv("CLIPPER_GOOGLE_CLIENT_SECRET", raising=False)
    with pytest.raises(oauth.GoogleAuthError, match="YouTube isn't set up yet"):
        oauth.load_client(service=oauth.YOUTUBE)
    with pytest.raises(oauth.GoogleAuthError, match="Google Drive isn't set up yet"):
        oauth.load_client(service=oauth.DRIVE)
    assert "clipper youtube login" in oauth.not_connected(oauth.YOUTUBE) and "clipper drive login" in oauth.not_connected(oauth.DRIVE)


# --- signing in -------------------------------------------------------------------------------------------------------------------------


def test_the_youtube_sign_in_asks_for_the_upload_permission_and_nothing_else(fake_google, tmp_path):
    logins, _ = logins_for(oauth.YOUTUBE, tmp_path)
    query = {k: v[0] for k, v in parse_qs(urlparse(logins.begin(REDIRECT)).query).items()}
    assert query["scope"] == "https://www.googleapis.com/auth/youtube.upload"
    assert query["code_challenge_method"] == "S256" and query["access_type"] == "offline" and query["response_type"] == "code"
    assert "client_secret" not in query and "drive" not in query["scope"]


def test_signing_in_saves_the_tokens_in_the_youtube_file_without_asking_google_who_the_person_is(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    tokens = sign_in(fake_google, logins)
    assert tokens.scope == oauth.YOUTUBE_UPLOAD and tokens.refresh_token and tokens.email == ""
    assert store.path.name == "youtube_token.json" and store.load() == tokens
    assert fake_google.calls("/drive/v3/about") == []  # the upload permission can't see the account's details, and CLIPPER does not ask for more
    assert not oauth.default_store_path(service=oauth.DRIVE).exists()
    if IS_POSIX:
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_the_google_drive_sign_in_still_looks_up_the_email(fake_google, tmp_path):
    logins, _ = logins_for(oauth.DRIVE, tmp_path)
    assert sign_in(fake_google, logins).email == "streamer@example.com" and len(fake_google.calls("/drive/v3/about")) == 1


def test_both_can_be_connected_at_once_and_each_keeps_its_own_tokens(fake_google, tmp_path):
    drive_logins, drive_store = logins_for(oauth.DRIVE, tmp_path)
    youtube_logins, youtube_store = logins_for(oauth.YOUTUBE, tmp_path)
    drive_tokens, youtube_tokens = sign_in(fake_google, drive_logins), sign_in(fake_google, youtube_logins)
    assert drive_tokens.refresh_token != youtube_tokens.refresh_token and drive_tokens.scope != youtube_tokens.scope
    assert drive_store.load() == drive_tokens and youtube_store.load() == youtube_tokens
    assert oauth.status(drive_store, service=oauth.DRIVE)["message"] == "Google Drive is connected as streamer@example.com."
    assert oauth.status(youtube_store, service=oauth.YOUTUBE)["message"] == "YouTube is connected."


def test_if_the_upload_box_is_not_ticked_nothing_is_saved_and_the_person_is_told(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    fake_google.granted_scope = "https://www.googleapis.com/auth/userinfo.email"  # Google answered, but without the permission
    with pytest.raises(oauth.GoogleAuthError, match="upload videos to your YouTube channel, and its box was not ticked"):
        sign_in(fake_google, logins)
    assert store.load() is None


def test_a_drive_permission_is_not_accepted_as_a_youtube_permission(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    fake_google.granted_scope = oauth.DRIVE_READONLY
    with pytest.raises(oauth.GoogleAuthError, match="box was not ticked"):
        sign_in(fake_google, logins)
    assert store.load() is None


def test_saying_no_on_googles_page_is_reported_in_youtubes_words(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    address = logins.begin(REDIRECT)
    state = parse_qs(urlparse(address).query)["state"][0]
    with pytest.raises(oauth.GoogleAuthError) as caught:
        logins.finish({"error": "access_denied", "state": state})
    assert str(caught.value) == "You didn't allow CLIPPER to upload videos to your YouTube channel, so nothing was connected."
    assert store.load() is None


# --- which service a returning browser belongs to ----------------------------------------------------------------------------------------


def test_a_state_belongs_to_the_service_that_started_it_and_asking_does_not_use_it_up(fake_google, tmp_path):
    drive_logins, _ = logins_for(oauth.DRIVE, tmp_path)
    youtube_logins, _ = logins_for(oauth.YOUTUBE, tmp_path)
    state = parse_qs(urlparse(youtube_logins.begin(REDIRECT)).query)["state"][0]
    assert youtube_logins.owns(state) and youtube_logins.owns(state)  # looking is not using
    assert not drive_logins.owns(state)
    assert not youtube_logins.owns("") and not youtube_logins.owns("made-up")


def test_a_used_or_old_state_is_no_longer_owned(fake_google, tmp_path):
    now = [1000.0]
    logins, _ = logins_for(oauth.YOUTUBE, tmp_path, clock=lambda: now[0])
    address = logins.begin(REDIRECT)
    state = parse_qs(urlparse(address).query)["state"][0]
    logins.finish({"code": fake_google.issue_code(address), "state": state})
    assert not logins.owns(state)  # used
    other = parse_qs(urlparse(logins.begin(REDIRECT)).query)["state"][0]
    now[0] += oauth.PENDING_SECONDS + 1
    assert not logins.owns(other)  # forgotten after ten minutes


def test_a_sign_in_started_for_drive_cannot_be_finished_as_youtube(fake_google, tmp_path):
    drive_logins, _ = logins_for(oauth.DRIVE, tmp_path)
    youtube_logins, youtube_store = logins_for(oauth.YOUTUBE, tmp_path)
    address = drive_logins.begin(REDIRECT)
    state = parse_qs(urlparse(address).query)["state"][0]
    with pytest.raises(oauth.UnknownState):
        youtube_logins.finish({"code": fake_google.issue_code(address), "state": state})
    assert youtube_store.load() is None and drive_logins.owns(state)  # and Drive's own sign-in is still waiting


# --- using, ending and the command line --------------------------------------------------------------------------------------------------


def test_a_session_for_one_service_will_not_use_the_other_ones_sign_in(fake_google, tmp_path):
    drive_logins, _ = logins_for(oauth.DRIVE, tmp_path)
    sign_in(fake_google, drive_logins)
    youtube_store = oauth.TokenStore(oauth.default_store_path(service=oauth.YOUTUBE))
    session = oauth.GoogleSession(oauth.load_client(), youtube_store, service=oauth.YOUTUBE)
    with pytest.raises(oauth.GoogleAuthError, match="YouTube isn't connected") as caught:
        session.token()
    assert caught.value.signed_out is True and "Connect it first" in str(caught.value) and "clipper youtube login" in str(caught.value)


def test_a_youtube_session_hands_out_a_token_that_has_only_the_upload_permission(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    sign_in(fake_google, logins)
    token = oauth.GoogleSession(oauth.load_client(), store, service=oauth.YOUTUBE).token()
    assert fake_google.access_scopes[token] == oauth.YOUTUBE_UPLOAD


def test_disconnecting_youtube_asks_google_to_forget_it_and_names_youtube(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    sign_in(fake_google, logins)
    message = oauth.disconnect(store, oauth.YOUTUBE)
    assert message == "YouTube is disconnected, and Google has been told to forget the permission."
    assert store.load() is None and len(fake_google.calls("/revoke")) == 1
    assert oauth.disconnect(store, oauth.YOUTUBE) == "YouTube was not connected."


def test_signing_in_from_the_command_line_says_what_it_asks_for_in_youtubes_words(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    results, logged = {}, []

    def approve(seen, query, code):
        results["reply"] = get(seen["port"], f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}")

    open_url, seen = simulated_browser(fake_google, approve)
    tokens = oauth.login_in_browser(logins, open_url=open_url, log=logged.append, timeout=20)
    assert tokens.scope == oauth.YOUTUBE_UPLOAD and store.load() == tokens
    assert any("allow CLIPPER to upload videos to your YouTube channel" in line for line in logged)
    status, body, _ = results["reply"]
    assert status == 200 and "YouTube is connected" in body and "Drive" not in body
    assert parse_qs(urlparse(seen["address"]).query)["scope"] == [oauth.YOUTUBE_UPLOAD]


def test_the_saved_youtube_sign_in_file_holds_what_it_should_and_nothing_about_the_clips(fake_google, tmp_path):
    logins, store = logins_for(oauth.YOUTUBE, tmp_path)
    sign_in(fake_google, logins)
    saved = json.loads(store.path.read_text())
    assert set(saved) == {"access_token", "refresh_token", "expires_at", "scope", "client_id", "email"}
    assert saved["scope"] == oauth.YOUTUBE_UPLOAD and saved["client_id"] == fake_google.client_id
