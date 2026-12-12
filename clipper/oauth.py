"""Signing in with Google, so CLIPPER can read videos from a person's Google Drive and publish clips to their YouTube channel.

Not part of upstream. This is OAuth 2.0's authorization-code flow with PKCE, the arrangement Google documents for apps that run on
the person's own computer ("Desktop app" clients, using a redirect to 127.0.0.1):

1. CLIPPER makes a random one-time ``state`` and a PKCE ``code_verifier``, and sends the browser to Google with only the hash of the
   verifier (the ``code_challenge``). The person signs in and ticks the Drive permission on Google's own page; CLIPPER never sees the
   password.
2. Google redirects the browser to ``http://127.0.0.1:<port>/oauth/google/callback?code=...&state=...``. The ``state`` has to match one
   that was just made here, and works once: a page that tricks the browser into visiting that address cannot connect an account.
3. CLIPPER swaps the code (with the verifier, which proves it is the program that started the sign-in) for an access token (about an
   hour) and a refresh token (long-lived). They are kept in ``.clipper/google_token.json``, readable only by the person, and the file is
   ignored by git.

Two things can be connected, and each is a ``Service`` with ONE permission and its own saved sign-in, so either can be removed without
touching the other: Google Drive asks only for ``drive.readonly`` (read and download files, never change or delete them), and YouTube
asks only for ``youtube.upload``. Google words that second one "Manage your YouTube videos" on its consent page; CLIPPER only ever
calls the upload method with it (a test checks that no other YouTube call is made).

``Logins`` is the part both ways of signing in share (the app's own web server, and ``clipper drive login`` / ``clipper youtube login``
which listen for the redirect themselves). Everything is plain functions over small objects, so it is tested against a stand-in Google
on this computer.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import os
import secrets
import tempfile
import threading
import time
import webbrowser
from dataclasses import asdict, dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import parse_qs, urlencode, urlparse

from . import google_http
from .google_http import GoogleHTTPError

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
ABOUT_URL = "https://www.googleapis.com/drive/v3/about?fields=user(emailAddress)"
DRIVE_READONLY = "https://www.googleapis.com/auth/drive.readonly"
YOUTUBE_UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
CALLBACK_PATH = "/oauth/google/callback"
PENDING_SECONDS = 600  # a sign-in that is not finished in ten minutes is forgotten
MAX_PENDING = 10
REFRESH_MARGIN = 120  # an access token this close to running out is replaced before it is used
LOGIN_TIMEOUT = 300


@dataclass(frozen=True)
class Service:
    """One thing CLIPPER can be allowed to do with a Google account: one permission, one saved sign-in, its own words for the person."""

    key: str
    label: str  # "Google Drive"
    scope: str  # the one permission it asks for
    token_file: str  # inside the data folder, so connecting one never replaces the other
    login_command: str  # what to run to connect it without the app
    permission: str  # finishes "allow CLIPPER to ...", for the messages
    asks: str  # said just before the browser opens
    ready: str  # shown in the browser when the sign-in has worked
    shows_email: bool  # whether this permission alone is enough to look up which account it is


DRIVE = Service(
    key="drive",
    label="Google Drive",
    scope=DRIVE_READONLY,
    token_file="google_token.json",
    login_command="clipper drive login",
    permission="see your Drive files",
    asks="Opening your browser so you can sign in to Google and allow CLIPPER to see your Drive videos...",
    ready="CLIPPER can now see your Drive videos",
    shows_email=True,
)
YOUTUBE = Service(
    key="youtube",
    label="YouTube",
    scope=YOUTUBE_UPLOAD,
    token_file="youtube_token.json",
    login_command="clipper youtube login",
    permission="upload videos to your YouTube channel",
    asks="Opening your browser so you can sign in to Google and allow CLIPPER to upload videos to your YouTube channel...",
    ready="CLIPPER can now upload clips to your YouTube channel when you tell it to",
    shows_email=False,  # the upload permission cannot read the account's details, and CLIPPER does not ask for more than it needs
)
SERVICES = (DRIVE, YOUTUBE)
TOKEN_FILE = DRIVE.token_file


def setup_help(service: Service = DRIVE) -> str:
    return (
        f"{service.label} isn't set up yet. In the Google Cloud console make an OAuth client of type 'Desktop app', then put its client ID and "
        "secret in the .env file as CLIPPER_GOOGLE_CLIENT_ID and CLIPPER_GOOGLE_CLIENT_SECRET (the README has the steps)."
    )


def not_connected(service: Service = DRIVE) -> str:
    return f"{service.label} isn't connected. Connect it first: `{service.login_command}`, or the Connect button in the app."


class GoogleAuthError(RuntimeError):
    """Signing in failed. The message is written for the person, so it is safe to show."""

    def __init__(self, message: str, *, signed_out: bool = False):
        super().__init__(message)
        self.signed_out = signed_out  # the saved sign-in is no good any more, whatever is tried next


class UnknownState(GoogleAuthError):
    """A redirect that doesn't match any sign-in started here. It is ignored, not treated as the end of the real sign-in."""


# --- the client (who CLIPPER is to Google) and PKCE ------------------------------------------------------------------------------


def _clean(value: object) -> str:
    text = str(value or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()
    return text


@dataclass(frozen=True)
class Client:
    client_id: str
    client_secret: str


def load_client(env: Mapping[str, str] | None = None, service: Service = DRIVE) -> Client:
    """The one OAuth client both services share (one Google Cloud project, one client ID and secret in ``.env``)."""
    env = os.environ if env is None else env
    client_id, secret = _clean(env.get("CLIPPER_GOOGLE_CLIENT_ID")), _clean(env.get("CLIPPER_GOOGLE_CLIENT_SECRET"))
    if not client_id or not secret:
        raise GoogleAuthError(setup_help(service))
    if not client_id.endswith(".apps.googleusercontent.com"):
        raise GoogleAuthError(
            "CLIPPER_GOOGLE_CLIENT_ID should end with .apps.googleusercontent.com. Copy it again from Credentials in the Google Cloud console."
        )
    return Client(client_id, secret)


def challenge_for(verifier: str) -> str:
    """The PKCE ``S256`` code challenge: base64url (no padding) of the SHA-256 of the verifier (RFC 7636, section 4.2)."""
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")


def pkce_pair() -> tuple[str, str]:
    """``(verifier, challenge)``. The verifier is 86 characters from the unreserved set, within the 43 to 128 RFC 7636 allows."""
    verifier = secrets.token_urlsafe(64)
    return verifier, challenge_for(verifier)


# --- what is kept ---------------------------------------------------------------------------------------------------------------------


@dataclass
class Tokens:
    access_token: str
    refresh_token: str
    expires_at: float  # seconds since 1970
    scope: str
    client_id: str  # the sign-in belongs to the client that made it; another client cannot refresh it
    email: str = ""


def default_store_path(env: Mapping[str, str] | None = None, service: Service = DRIVE) -> Path:
    """Beside the project's ``.env``: ``$CLIPPER_DATA_DIR`` if set, else ``.clipper`` in the folder CLIPPER runs from."""
    env = os.environ if env is None else env
    folder = Path(_clean(env.get("CLIPPER_DATA_DIR")) or ".clipper").expanduser()
    return folder / service.token_file


class TokenStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> Tokens | None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return Tokens(**{k: data[k] for k in ("access_token", "refresh_token", "expires_at", "scope", "client_id")}, email=str(data.get("email") or ""))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def save(self, tokens: Tokens) -> None:
        folder = self.path.parent
        fresh = not folder.exists()
        folder.mkdir(parents=True, exist_ok=True)
        if fresh:
            try:
                os.chmod(folder, 0o700)
            except OSError:
                pass
        handle, temporary = tempfile.mkstemp(dir=folder, prefix=".token-")  # created readable only by this person
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(asdict(tokens), out)
            os.replace(temporary, self.path)
        except BaseException:
            try:
                os.unlink(temporary)
            except OSError:
                pass
            raise

    def clear(self) -> None:
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass


# --- talking to Google ------------------------------------------------------------------------------------------------------------------

def _reasons(service: Service) -> dict[str, str]:
    return {
        "access_denied": f"You didn't allow CLIPPER to {service.permission}, so nothing was connected.",
        "invalid_client": "Google doesn't recognise CLIPPER_GOOGLE_CLIENT_ID and CLIPPER_GOOGLE_CLIENT_SECRET. Copy them again from Credentials in the Google Cloud console.",
        "redirect_uri_mismatch": "Google refused CLIPPER's return address. Make the OAuth client in the Google Cloud console as type 'Desktop app', not 'Web application'.",
        "invalid_grant": "Google no longer accepts CLIPPER's sign-in (the permission was removed, or it expired). Connect again.",
        "invalid_scope": f"Google refused the permission CLIPPER asked for to {service.permission}.",
        "org_internal": "Your Google Cloud project only allows accounts inside its organisation. Add this account as a test user, or make the app External.",
    }


def _explain(exc: GoogleHTTPError, service: Service = DRIVE) -> GoogleAuthError:
    reasons = _reasons(service)
    if exc.reason in reasons:
        return GoogleAuthError(reasons[exc.reason], signed_out=exc.reason == "invalid_grant")
    return GoogleAuthError(f"Google refused the sign-in: {str(exc)[:200]}")


def _post(url: str, data: Mapping[str, str], service: Service = DRIVE) -> dict[str, Any]:
    try:
        return google_http.request_json(url, data=data)
    except GoogleHTTPError as exc:
        if exc.status is None:  # could not reach Google at all: the message already says so
            raise GoogleAuthError(str(exc)) from None
        raise _explain(exc, service) from None


def _email_of(access_token: str) -> str:
    try:
        reply = google_http.request_json(ABOUT_URL, headers={"Authorization": f"Bearer {access_token}"})
    except GoogleHTTPError:
        return ""  # only for showing which account is connected
    user = reply.get("user")
    return str(user.get("emailAddress") or "") if isinstance(user, Mapping) else ""


# --- starting and finishing a sign-in --------------------------------------------------------------------------------------


@dataclass
class _Pending:
    verifier: str
    redirect_uri: str
    created: float


class Logins:
    """Sign-ins that have started and not finished. Each has its own one-time ``state`` and PKCE verifier."""

    def __init__(self, client: Client, store: TokenStore, clock: Callable[[], float] = time.time, *, service: Service = DRIVE):
        self.client, self.store, self.clock, self.service = client, store, clock, service
        self._pending: dict[str, _Pending] = {}
        self._lock = threading.Lock()

    def owns(self, state: str) -> bool:
        """Whether a sign-in with this ``state`` is waiting here. Looking does not use it up: the app has one of these for each
        service, and the single return address needs to know which one a redirect belongs to."""
        with self._lock:
            pending = self._pending.get(state) if state else None
        return pending is not None and self.clock() - pending.created <= PENDING_SECONDS

    def begin(self, redirect_uri: str) -> str:
        """The address to send the browser to. ``redirect_uri`` must be on this computer's loopback address (RFC 8252, section 7.3)."""
        parts = urlparse(redirect_uri)
        try:
            fine = parts.scheme == "http" and parts.hostname == "127.0.0.1" and bool(parts.port) and parts.path == CALLBACK_PATH
        except ValueError:  # a port that is not a number or is out of range
            fine = False
        if not fine:
            raise GoogleAuthError("The return address for signing in has to be http://127.0.0.1:<port>" + CALLBACK_PATH)
        verifier, challenge = pkce_pair()
        state = secrets.token_urlsafe(32)
        now = self.clock()
        with self._lock:
            for old in [s for s, p in self._pending.items() if now - p.created > PENDING_SECONDS]:
                del self._pending[old]
            while len(self._pending) >= MAX_PENDING:  # somebody is starting sign-ins and never finishing them: forget the oldest
                del self._pending[min(self._pending, key=lambda s: self._pending[s].created)]
            self._pending[state] = _Pending(verifier, redirect_uri, now)
        return AUTH_URL + "?" + urlencode(
            {
                "client_id": self.client.client_id,
                "redirect_uri": redirect_uri,
                "response_type": "code",
                "scope": self.service.scope,
                "state": state,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
                "access_type": "offline",  # a refresh token, so the sign-in lasts longer than an hour
                "prompt": "consent",  # Google gives a refresh token only when it asks again, so a reconnect gets one too
            }
        )

    def finish(self, query: Mapping[str, str]) -> Tokens:
        """Complete the sign-in from what Google put on the redirect (``code``/``error`` and ``state``)."""
        state = str(query.get("state") or "")
        with self._lock:
            pending = self._pending.pop(state, None) if state else None  # one use only, whatever happens next
        if pending is None or self.clock() - pending.created > PENDING_SECONDS:
            raise UnknownState("That sign-in link isn't valid any more (it was already used, or it took too long). Start connecting again.")
        error = str(query.get("error") or "")
        if error:
            raise GoogleAuthError(_reasons(self.service).get(error, f"Google did not connect the account ({error[:60]})."))
        code = str(query.get("code") or "")
        if not code:
            raise GoogleAuthError("Google sent nothing to sign in with. Start connecting again.")
        reply = _post(
            TOKEN_URL,
            {
                "code": code,
                "client_id": self.client.client_id,
                "client_secret": self.client.client_secret,
                "redirect_uri": pending.redirect_uri,
                "grant_type": "authorization_code",
                "code_verifier": pending.verifier,
            },
            self.service,
        )
        access, refresh = str(reply.get("access_token") or ""), str(reply.get("refresh_token") or "")
        granted = str(reply.get("scope") or "")
        if not access:
            raise GoogleAuthError("Google did not hand over a sign-in. Start connecting again.")
        if self.service.scope not in granted.split():
            raise GoogleAuthError(f"CLIPPER needs the permission to {self.service.permission}, and its box was not ticked. Connect again and leave it ticked.")
        if not refresh:
            raise GoogleAuthError(
                "Google did not give CLIPPER a long-lasting sign-in. Remove CLIPPER from the apps connected to your Google account, then connect again."
            )
        email = _email_of(access) if self.service.shows_email else ""
        tokens = Tokens(access, refresh, self.clock() + float(reply.get("expires_in") or 3600), granted, self.client.client_id, email)
        self.store.save(tokens)
        return tokens


class GoogleSession:
    """A valid access token for one service (Drive or YouTube), replaced when it is about to run out."""

    def __init__(self, client: Client, store: TokenStore, clock: Callable[[], float] = time.time, *, service: Service = DRIVE):
        self.client, self.store, self.clock, self.service = client, store, clock, service
        self._lock = threading.Lock()

    def _saved(self) -> Tokens:
        tokens = self.store.load()
        if tokens is None or tokens.client_id != self.client.client_id:
            raise GoogleAuthError(not_connected(self.service), signed_out=True)
        return tokens

    def token(self) -> str:
        with self._lock:
            tokens = self._saved()
            if tokens.expires_at - REFRESH_MARGIN > self.clock():
                return tokens.access_token
            return self._refresh(tokens)

    def refresh(self) -> str:
        """Replace the access token now (Google said the one in use was refused)."""
        with self._lock:
            return self._refresh(self._saved())

    def _refresh(self, tokens: Tokens) -> str:
        try:
            reply = _post(
                TOKEN_URL,
                {"client_id": self.client.client_id, "client_secret": self.client.client_secret, "refresh_token": tokens.refresh_token, "grant_type": "refresh_token"},
                self.service,
            )
        except GoogleAuthError as exc:
            if exc.signed_out:
                self.store.clear()  # it can never work again, so don't keep it
            raise
        access = str(reply.get("access_token") or "")
        if not access:
            raise GoogleAuthError("Google did not hand over a new sign-in. Connect again.", signed_out=True)
        tokens.access_token = access
        tokens.expires_at = self.clock() + float(reply.get("expires_in") or 3600)
        tokens.scope = str(reply.get("scope") or tokens.scope)  # a refresh does not send a new refresh token: the old one stays
        self.store.save(tokens)
        return access


def disconnect(store: TokenStore, service: Service = DRIVE) -> str:
    """Tell Google to forget the permission, then forget it here. Returns what to tell the person."""
    tokens = store.load()
    if tokens is None:
        return f"{service.label} was not connected."
    try:
        google_http.request_json(REVOKE_URL, data={"token": tokens.refresh_token or tokens.access_token})
        told_google = True
    except GoogleHTTPError as exc:
        # An answer below 500 (such as "that token is not valid") means Google holds no live permission to take back.
        told_google = exc.status is not None and exc.status < 500
    store.clear()
    if told_google:
        return f"{service.label} is disconnected, and Google has been told to forget the permission."
    return (
        f"{service.label} is disconnected here, but Google could not be reached to take the permission back. Remove CLIPPER from the apps "
        "connected to your Google account to be sure."
    )


def status(store: TokenStore, env: Mapping[str, str] | None = None, service: Service = DRIVE) -> dict[str, Any]:
    """For the setup check and the app. Reads files and settings only: it never calls Google."""
    try:
        client = load_client(env, service)
    except GoogleAuthError as exc:
        return {"configured": False, "connected": False, "email": "", "message": str(exc)}
    tokens = store.load()
    if tokens is None or tokens.client_id != client.client_id:
        return {"configured": True, "connected": False, "email": "", "message": f"{service.label} is set up but not connected yet."}
    who = f" as {tokens.email}" if tokens.email else ""
    return {"configured": True, "connected": True, "email": tokens.email, "message": f"{service.label} is connected{who}."}


# --- signing in from the command line --------------------------------------------------------------------------------------------


def result_page(title: str, message: str) -> bytes:
    """The small page shown in the browser when the sign-in ends. Anything that came from the address is escaped."""
    return (
        "<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
        f"<title>{html.escape(title)}</title>"
        "<style>body{font:16px/1.5 system-ui,sans-serif;max-width:32rem;margin:15vh auto;padding:0 1rem;color:#222}</style>"
        f"<h1>{html.escape(title)}</h1><p>{html.escape(message)}</p>"
    ).encode()


def login_in_browser(
    logins: Logins,
    *,
    open_url: Callable[[str], Any] = webbrowser.open,
    log: Callable[[str], None] = print,
    timeout: float = LOGIN_TIMEOUT,
    port: int = 0,
) -> Tokens:
    """Sign in without the app open: listen for Google's redirect on a free port of this computer, send the browser to Google, wait."""
    outcome: dict[str, Any] = {}
    finished = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - http.server API
            parts = urlparse(self.path)
            host = (self.headers.get("Host") or "").lower()
            if parts.path != CALLBACK_PATH or host != f"127.0.0.1:{self.server.server_port}":
                return self._send(404, "Not here", "Nothing to see at this address.")
            query = {k: v[0] for k, v in parse_qs(parts.query).items()}
            try:
                outcome["tokens"] = logins.finish(query)
            except UnknownState as exc:
                return self._send(400, "Not valid", str(exc))  # a stray request: keep waiting for the real one
            except GoogleAuthError as exc:
                outcome["error"] = exc
                self._send(400, "Not connected", str(exc))
            else:
                self._send(200, f"{logins.service.label} is connected", "You can close this tab and go back to CLIPPER.")
            finished.set()

        def _send(self, status: int, title: str, message: str) -> None:
            body = result_page(title, message)
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)  # threaded, so a browser's idle pre-connection cannot hold up the real one
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        address = logins.begin(f"http://127.0.0.1:{server.server_port}{CALLBACK_PATH}")
        log(logins.service.asks)
        if not open_url(address):
            log("If it did not open, paste this address into your browser:\n" + address)
        if not finished.wait(timeout):
            raise GoogleAuthError("Nothing came back from Google in five minutes. Run it again when you are ready to sign in.")
    finally:
        server.shutdown()
        server.server_close()
    if "error" in outcome:
        raise outcome["error"]
    return outcome["tokens"]
