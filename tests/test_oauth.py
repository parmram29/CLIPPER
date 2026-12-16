"""Signing in with Google: the PKCE and state rules, what is kept and how, refreshing, disconnecting, and the command-line sign-in.

Google is a stand-in on this computer (tests/fake_google_server.py) that checks what the real one checks: the PKCE verifier, the client
secret, the return address, one-use codes, revoked refresh tokens and expired access tokens. The PKCE test uses the example in RFC 7636
(Appendix B), so the hash is checked against the standard rather than against this code's own idea of it.
"""

import http.client
import json
import os
import re
import stat
import threading
import time
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import google_http, oauth

IS_POSIX = os.name == "posix"


def client_and_store(fake_google, tmp_path, clock=time.time):
    store = oauth.TokenStore(tmp_path / "data" / "google_token.json")
    return oauth.Logins(oauth.load_client(), store, clock), store


REDIRECT = "http://127.0.0.1:8765" + oauth.CALLBACK_PATH


def sign_in(fake_google, logins, redirect=REDIRECT, **override):
    """What happens in the browser: send the person to Google, they approve, Google redirects back. Returns the tokens."""
    address = logins.begin(redirect)
    query = {k: v[0] for k, v in parse_qs(urlparse(address).query).items()}
    return logins.finish({"code": fake_google.issue_code(address), "state": query["state"], **override})


# --- PKCE, state and the sign-in address -----------------------------------------------------------------------------------------


def test_the_code_challenge_matches_the_example_in_rfc_7636():
    # RFC 7636, Appendix B: this verifier must produce this S256 challenge.
    assert oauth.challenge_for("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"


def test_every_verifier_is_new_long_enough_and_made_of_allowed_characters():
    pairs = [oauth.pkce_pair() for _ in range(5)]
    assert len({v for v, _ in pairs}) == 5
    for verifier, challenge in pairs:
        assert 43 <= len(verifier) <= 128 and re.fullmatch(r"[A-Za-z0-9\-._~]+", verifier)  # RFC 7636, section 4.1
        assert challenge == oauth.challenge_for(verifier) and re.fullmatch(r"[A-Za-z0-9_-]{43}", challenge)


def test_the_sign_in_address_asks_for_what_it_should_and_nothing_more(fake_google, tmp_path):
    logins, _ = client_and_store(fake_google, tmp_path)
    address = logins.begin(REDIRECT)
    parts = urlparse(address)
    assert f"{parts.scheme}://{parts.netloc}{parts.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    query = {k: v[0] for k, v in parse_qs(parts.query).items()}
    assert query["client_id"] == fake_google.client_id and query["redirect_uri"] == REDIRECT and query["response_type"] == "code"
    assert query["scope"] == "https://www.googleapis.com/auth/drive.readonly"  # read and download, never change or delete
    assert query["code_challenge_method"] == "S256" and re.fullmatch(r"[A-Za-z0-9_-]{43}", query["code_challenge"])
    assert query["access_type"] == "offline" and query["prompt"] == "consent"
    assert len(query["state"]) >= 40
    assert "client_secret" not in address and "code_verifier" not in address  # the secret and the verifier never go in the address
    assert parse_qs(urlparse(logins.begin(REDIRECT)).query)["state"][0] != query["state"]


@pytest.mark.parametrize(
    "redirect",
    ["https://evil.example/oauth/google/callback", "http://localhost:8765/oauth/google/callback",  # RFC 8252, section 8.3: use 127.0.0.1
     "http://127.0.0.1/oauth/google/callback", "http://127.0.0.1:99999/oauth/google/callback", "http://127.0.0.1:8765/elsewhere",
     "http://evil.example:8765/oauth/google/callback", "javascript:alert(1)", ""],
)
def test_only_this_computers_loopback_address_is_accepted_as_the_return_address(fake_google, tmp_path, redirect):
    logins, _ = client_and_store(fake_google, tmp_path)
    with pytest.raises(oauth.GoogleAuthError, match="return address"):
        logins.begin(redirect)


# --- the client settings -----------------------------------------------------------------------------------------------------------


def test_the_client_settings_are_checked_and_cleaned():
    with pytest.raises(oauth.GoogleAuthError, match="OAuth client of type 'Desktop app'"):
        oauth.load_client({})
    with pytest.raises(oauth.GoogleAuthError, match="CLIPPER_GOOGLE_CLIENT_SECRET"):
        oauth.load_client({"CLIPPER_GOOGLE_CLIENT_ID": "abc.apps.googleusercontent.com"})
    with pytest.raises(oauth.GoogleAuthError, match="should end with .apps.googleusercontent.com"):
        oauth.load_client({"CLIPPER_GOOGLE_CLIENT_ID": "abc", "CLIPPER_GOOGLE_CLIENT_SECRET": "s"})
    client = oauth.load_client({"CLIPPER_GOOGLE_CLIENT_ID": ' "abc.apps.googleusercontent.com" ', "CLIPPER_GOOGLE_CLIENT_SECRET": "'s3cret'"})
    assert (client.client_id, client.client_secret) == ("abc.apps.googleusercontent.com", "s3cret")


# --- finishing a sign-in --------------------------------------------------------------------------------------------------------------


def test_a_sign_in_that_is_approved_is_saved_and_google_was_shown_the_proof(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    tokens = sign_in(fake_google, logins)
    assert tokens.access_token.startswith("access-") and tokens.refresh_token.startswith("refresh-") and tokens.email == "streamer@example.com"
    assert store.load() == tokens and tokens.scope == oauth.DRIVE_READONLY and tokens.client_id == fake_google.client_id
    [call] = fake_google.calls("/token")
    assert call["body"]["grant_type"] == "authorization_code" and call["body"]["redirect_uri"] == REDIRECT
    assert call["body"]["client_secret"] == fake_google.client_secret and len(call["body"]["code_verifier"]) >= 43
    assert call["headers"]["content-type"] == "application/x-www-form-urlencoded"
    assert oauth.status(store)["message"] == "Google Drive is connected as streamer@example.com."


@pytest.mark.skipif(not IS_POSIX, reason="file modes are a Unix thing")
def test_the_saved_sign_in_can_be_read_only_by_its_owner(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    sign_in(fake_google, logins)
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    assert stat.S_IMODE(store.path.parent.stat().st_mode) == 0o700
    assert [p.name for p in store.path.parent.iterdir()] == ["google_token.json"]  # no half-written leftovers


def test_a_wrong_proof_is_refused_by_google_and_nothing_is_saved(fake_google, tmp_path, monkeypatch):
    logins, store = client_and_store(fake_google, tmp_path)
    address = logins.begin(REDIRECT)
    query = {k: v[0] for k, v in parse_qs(urlparse(address).query).items()}
    other_challenge = oauth.challenge_for("a-verifier-that-was-not-used-to-start-this-sign-in-xxxx")
    code = fake_google.issue_code(address.replace(query["code_challenge"], other_challenge))
    with pytest.raises(oauth.GoogleAuthError, match="no longer accepts"):
        logins.finish({"code": code, "state": query["state"]})
    assert store.load() is None


def test_a_sign_in_works_once_and_a_stranger_cannot_use_it_again(fake_google, tmp_path):
    logins, _ = client_and_store(fake_google, tmp_path)
    address = logins.begin(REDIRECT)
    state = parse_qs(urlparse(address).query)["state"][0]
    code = fake_google.issue_code(address)
    logins.finish({"code": code, "state": state})
    with pytest.raises(oauth.UnknownState, match="isn't valid any more"):
        logins.finish({"code": code, "state": state})  # a replayed redirect
    assert len(fake_google.calls("/token")) == 1  # and Google was not troubled with it


@pytest.mark.parametrize("state", ["", "never-made-here", "x" * 64])
def test_a_redirect_that_was_not_started_here_is_refused_without_calling_google(fake_google, tmp_path, state):
    logins, store = client_and_store(fake_google, tmp_path)
    with pytest.raises(oauth.UnknownState):
        logins.finish({"code": "anything", "state": state})
    assert fake_google.calls("/token") == [] and store.load() is None


def test_a_sign_in_that_took_too_long_is_forgotten(fake_google, tmp_path):
    now = [1000.0]
    logins, _ = client_and_store(fake_google, tmp_path, clock=lambda: now[0])
    address = logins.begin(REDIRECT)
    state = parse_qs(urlparse(address).query)["state"][0]
    now[0] += oauth.PENDING_SECONDS + 1
    with pytest.raises(oauth.UnknownState):
        logins.finish({"code": fake_google.issue_code(address), "state": state})


def test_unfinished_sign_ins_cannot_pile_up(fake_google, tmp_path):
    logins, _ = client_and_store(fake_google, tmp_path)
    states = [parse_qs(urlparse(logins.begin(REDIRECT)).query)["state"][0] for _ in range(oauth.MAX_PENDING + 3)]
    with pytest.raises(oauth.UnknownState):
        logins.finish({"code": "c", "state": states[0]})  # the oldest were forgotten
    assert len(logins._pending) <= oauth.MAX_PENDING


def test_saying_no_on_googles_page_is_explained_and_uses_up_the_state(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    state = parse_qs(urlparse(logins.begin(REDIRECT)).query)["state"][0]
    with pytest.raises(oauth.GoogleAuthError, match="didn't allow CLIPPER"):
        logins.finish({"error": "access_denied", "state": state})
    with pytest.raises(oauth.UnknownState):
        logins.finish({"error": "access_denied", "state": state})
    assert store.load() is None and fake_google.calls("/token") == []


def test_leaving_the_drive_box_unticked_is_noticed(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    fake_google.granted_scope = "openid"
    with pytest.raises(oauth.GoogleAuthError, match="box was not ticked"):
        sign_in(fake_google, logins)
    assert store.load() is None


def test_a_sign_in_without_a_refresh_token_is_not_kept_half_working(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    fake_google.omit_refresh = True
    with pytest.raises(oauth.GoogleAuthError, match="long-lasting sign-in"):
        sign_in(fake_google, logins)
    assert store.load() is None


@pytest.mark.parametrize(
    "answer, message",
    [((401, {"error": "invalid_client", "error_description": "The OAuth client was not found."}), "doesn't recognise CLIPPER_GOOGLE_CLIENT_ID"),
     ((400, {"error": "redirect_uri_mismatch"}), "'Desktop app', not 'Web application'"),
     ((400, {"error": "org_internal"}), "inside its organisation"),
     ((503, {"error": "backendError"}), "refused the sign-in")],
)
def test_googles_own_complaints_are_put_in_plain_words(fake_google, tmp_path, answer, message):
    logins, store = client_and_store(fake_google, tmp_path)
    fake_google.queue("token", answer)
    with pytest.raises(oauth.GoogleAuthError, match=message):
        sign_in(fake_google, logins)
    assert store.load() is None


def test_google_being_unreachable_is_explained(fake_google, tmp_path, monkeypatch):
    logins, _ = client_and_store(fake_google, tmp_path)
    monkeypatch.setattr(oauth, "TOKEN_URL", "http://127.0.0.1:9/token")  # nothing listens here
    with pytest.raises(oauth.GoogleAuthError, match="Could not reach Google"):
        sign_in(fake_google, logins)


def test_the_account_name_is_only_for_show(fake_google, tmp_path, monkeypatch):
    logins, store = client_and_store(fake_google, tmp_path)
    monkeypatch.setattr(oauth, "ABOUT_URL", fake_google.base + "/nowhere")  # the lookup fails: the sign-in still works
    assert sign_in(fake_google, logins).email == "" and store.load() is not None
    assert oauth.status(store)["message"] == "Google Drive is connected."


# --- using and refreshing the sign-in -------------------------------------------------------------------------------------------------


def test_a_fresh_token_is_used_as_it_is_and_one_about_to_run_out_is_replaced(fake_google, tmp_path):
    now = [1000.0]
    logins, store = client_and_store(fake_google, tmp_path, clock=lambda: now[0])
    first = sign_in(fake_google, logins)
    session = oauth.GoogleSession(logins.client, store, clock=lambda: now[0])
    assert session.token() == first.access_token and fake_google.calls("/token", "POST")[-1]["body"]["grant_type"] == "authorization_code"
    now[0] += 3600 - oauth.REFRESH_MARGIN + 1  # inside the margin before it expires
    renewed = session.token()
    assert renewed != first.access_token
    call = fake_google.calls("/token")[-1]["body"]
    assert call["grant_type"] == "refresh_token" and call["refresh_token"] == first.refresh_token
    saved = store.load()
    assert saved.access_token == renewed and saved.refresh_token == first.refresh_token  # Google sends no new refresh token: the old stays
    assert saved.expires_at > now[0] + 3000


def test_a_token_refused_by_google_can_be_replaced_on_demand(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    first = sign_in(fake_google, logins)
    session = oauth.GoogleSession(logins.client, store)
    assert session.refresh() != first.access_token and len(fake_google.calls("/token")) == 2


def test_two_threads_asking_at_once_cause_one_refresh(fake_google, tmp_path):
    now = [1000.0]
    logins, store = client_and_store(fake_google, tmp_path, clock=lambda: now[0])
    sign_in(fake_google, logins)
    session = oauth.GoogleSession(logins.client, store, clock=lambda: now[0])
    now[0] += 4000  # long expired
    answers = []
    threads = [threading.Thread(target=lambda: answers.append(session.token())) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(set(answers)) == 1 and len([c for c in fake_google.calls("/token") if c["body"]["grant_type"] == "refresh_token"]) == 1


def test_a_sign_in_that_google_has_revoked_is_cleared_and_says_to_connect_again(fake_google, tmp_path):
    now = [1000.0]
    logins, store = client_and_store(fake_google, tmp_path, clock=lambda: now[0])
    tokens = sign_in(fake_google, logins)
    fake_google.refresh_tokens.discard(tokens.refresh_token)  # removed in the Google account's settings
    now[0] += 4000
    with pytest.raises(oauth.GoogleAuthError, match="no longer accepts CLIPPER's sign-in") as caught:
        oauth.GoogleSession(logins.client, store, clock=lambda: now[0]).token()
    assert caught.value.signed_out and store.load() is None
    assert oauth.status(store)["connected"] is False


def test_nothing_is_used_without_a_sign_in_for_this_client(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    with pytest.raises(oauth.GoogleAuthError, match="isn't connected") as caught:
        oauth.GoogleSession(logins.client, store).token()
    assert caught.value.signed_out
    sign_in(fake_google, logins)
    other = oauth.Client("another-client.apps.googleusercontent.com", "secret")  # the client ID was changed in .env
    with pytest.raises(oauth.GoogleAuthError, match="isn't connected"):
        oauth.GoogleSession(other, store).token()
    assert oauth.status(store, {"CLIPPER_GOOGLE_CLIENT_ID": other.client_id, "CLIPPER_GOOGLE_CLIENT_SECRET": "s"})["connected"] is False


# --- disconnecting and the saved file -----------------------------------------------------------------------------------------------


def test_disconnecting_tells_google_to_forget_and_removes_the_file(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    tokens = sign_in(fake_google, logins)
    message = oauth.disconnect(store)
    assert "Google has been told to forget" in message and not store.path.exists()
    assert fake_google.calls("/revoke")[0]["body"] == {"token": tokens.refresh_token} and tokens.refresh_token not in fake_google.refresh_tokens
    assert oauth.disconnect(store) == "Google Drive was not connected."


def test_disconnecting_still_removes_the_file_when_google_cannot_be_reached(fake_google, tmp_path, monkeypatch):
    logins, store = client_and_store(fake_google, tmp_path)
    sign_in(fake_google, logins)
    monkeypatch.setattr(oauth, "REVOKE_URL", "http://127.0.0.1:9/revoke")
    message = oauth.disconnect(store)
    assert "could not be reached" in message and "Remove CLIPPER" in message and not store.path.exists()


def test_disconnecting_an_already_revoked_sign_in_is_not_an_alarm(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    tokens = sign_in(fake_google, logins)
    fake_google.refresh_tokens.discard(tokens.refresh_token)
    assert "could not be reached" not in oauth.disconnect(store) and not store.path.exists()


def test_a_missing_or_damaged_file_is_simply_not_connected(tmp_path):
    store = oauth.TokenStore(tmp_path / "nothing" / "google_token.json")
    assert store.load() is None
    store.clear()  # clearing what is not there is fine
    store.path.parent.mkdir()
    for text in ("", "{not json", "[]", json.dumps({"access_token": "a"})):
        store.path.write_text(text, encoding="utf-8")
        assert store.load() is None


def test_the_setup_check_never_calls_google(tmp_path, fake_google):
    store = oauth.TokenStore(tmp_path / "t.json")
    assert oauth.status(store, {})["configured"] is False
    ready = {"CLIPPER_GOOGLE_CLIENT_ID": fake_google.client_id, "CLIPPER_GOOGLE_CLIENT_SECRET": "s"}
    state = oauth.status(store, ready)
    assert state["configured"] and not state["connected"] and "not connected yet" in state["message"]
    assert fake_google.requests == []


def test_the_sign_in_file_lives_beside_the_project_and_is_ignored_by_git(tmp_path, monkeypatch):
    monkeypatch.delenv("CLIPPER_DATA_DIR")
    assert oauth.default_store_path({}).parts[-2:] == (".clipper", "google_token.json")
    assert oauth.default_store_path({"CLIPPER_DATA_DIR": str(tmp_path)}) == tmp_path / "google_token.json"
    ignored = (os.path.dirname(os.path.dirname(__file__)) + "/.gitignore")
    assert ".clipper/" in open(ignored, encoding="utf-8").read().split()


# --- the HTTP layer's rules -----------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("url", ["http://accounts.google.com/token", "http://example.com/x", "ftp://127.0.0.1/x", "file:///etc/passwd", "https://", ""])
def test_google_is_only_ever_spoken_to_over_https(url):
    with pytest.raises(google_http.GoogleHTTPError, match="only talk to Google over https"):
        google_http.check_url(url)


@pytest.mark.parametrize("url", ["https://oauth2.googleapis.com/token", "http://127.0.0.1:8765/x", "http://localhost:9/x"])
def test_https_and_this_computers_loopback_are_allowed(url):
    assert google_http.check_url(url) == url


def test_error_bodies_in_both_of_googles_shapes_are_understood():
    assert google_http.error_from(400, {"error": "invalid_grant", "error_description": "Bad Request"}) == ("invalid_grant", "Bad Request")
    drive_style = {"error": {"code": 403, "message": "Quota", "errors": [{"reason": "downloadQuotaExceeded"}], "status": "PERMISSION_DENIED"}}
    assert google_http.error_from(403, drive_style) == ("downloadQuotaExceeded", "Quota")
    assert google_http.error_from(500, {}) == ("", "")


# --- signing in from the command line --------------------------------------------------------------------------------------------------


def simulated_browser(fake_google, then=None, delay=0.0):
    """Stands in for the browser: 'opens' the sign-in address, the person approves, Google redirects to the local listener."""
    seen = {}

    def open_url(address):
        seen["address"] = address

        def go():
            time.sleep(delay)
            query = {k: v[0] for k, v in parse_qs(urlparse(address).query).items()}
            redirect = urlparse(query["redirect_uri"])
            seen["port"] = redirect.port
            if then:
                then(seen, query, fake_google.issue_code(address))
        threading.Thread(target=go, daemon=True).start()
        return True

    return open_url, seen


def get(port, path, host=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    connection.request("GET", path, headers={"Host": host or f"127.0.0.1:{port}"})
    response = connection.getresponse()
    body = response.read().decode()
    headers = dict(response.getheaders())
    connection.close()
    return response.status, body, headers


def test_signing_in_from_the_command_line_listens_for_googles_redirect(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    results = {}

    def approve(seen, query, code):
        results["reply"] = get(seen["port"], f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}")

    open_url, seen = simulated_browser(fake_google, approve)
    logged = []
    tokens = oauth.login_in_browser(logins, open_url=open_url, log=logged.append, timeout=20)
    assert tokens.email == "streamer@example.com" and store.load() == tokens
    status, body, headers = results["reply"]
    assert status == 200 and "Google Drive is connected" in body and headers["Cache-Control"] == "no-store"
    assert "default-src 'none'" in headers["Content-Security-Policy"] and headers["Referrer-Policy"] == "no-referrer"
    assert urlparse(seen["address"]).netloc == "accounts.google.com" and any("Opening your browser" in line for line in logged)


def test_stray_visits_to_the_listener_do_not_end_the_wait(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    replies = []

    def approve(seen, query, code):
        port = seen["port"]
        replies.append(get(port, f"{oauth.CALLBACK_PATH}?code=guess&state=made-up"))  # someone else's redirect
        replies.append(get(port, "/favicon.ico"))
        replies.append(get(port, f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}", host="evil.example"))  # DNS rebinding
        replies.append(get(port, f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}"))  # the real one

    open_url, _ = simulated_browser(fake_google, approve)
    assert oauth.login_in_browser(logins, open_url=open_url, log=lambda m: None, timeout=20).refresh_token
    assert [r[0] for r in replies] == [400, 404, 404, 200] and store.load() is not None


def test_a_refusal_ends_the_wait_with_googles_reason_and_shows_it_safely(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    shown = {}

    def refuse(seen, query, code):
        shown["reply"] = get(seen["port"], f"{oauth.CALLBACK_PATH}?error=%3Cscript%3Ealert(1)%3C/script%3E&state={query['state']}")

    open_url, _ = simulated_browser(fake_google, refuse)
    with pytest.raises(oauth.GoogleAuthError, match="did not connect the account"):
        oauth.login_in_browser(logins, open_url=open_url, log=lambda m: None, timeout=20)
    status, body, _ = shown["reply"]
    assert status == 400 and "<script>" not in body and "&lt;script&gt;" in body  # what came from the address is escaped
    assert store.load() is None


def test_if_the_browser_cannot_be_opened_the_address_is_shown(fake_google, tmp_path):
    logins, _ = client_and_store(fake_google, tmp_path)
    logged = []

    def approve(seen, query, code):
        get(seen["port"], f"{oauth.CALLBACK_PATH}?code={code}&state={query['state']}")

    open_url, seen = simulated_browser(fake_google, approve)
    oauth.login_in_browser(logins, open_url=lambda address: open_url(address) and False, log=logged.append, timeout=20)
    assert any(seen["address"] in line for line in logged)


def test_nothing_coming_back_is_given_up_on(fake_google, tmp_path):
    logins, store = client_and_store(fake_google, tmp_path)
    with pytest.raises(oauth.GoogleAuthError, match="Nothing came back from Google"):
        oauth.login_in_browser(logins, open_url=lambda address: True, log=lambda m: None, timeout=0.3)
    assert store.load() is None
