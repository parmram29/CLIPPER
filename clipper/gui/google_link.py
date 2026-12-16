"""The app's side of Google: connecting a Google account, listing its videos, disconnecting.

Everything that has to be right about signing in is in ``oauth`` (shared with ``clipper drive login`` and ``clipper youtube login``) and
``drive``. This only keeps the pieces together for the web server: the sign-ins that have started (they live in memory, ten minutes at
most), and where the saved sign-in is. The app has one of these for each thing that can be connected (Google Drive, YouTube); the
settings are read fresh on every call, so a client ID typed into ``.env`` while the app is open is used at once.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from .. import drive, oauth


class GoogleLink:
    def __init__(self, project_dir: str | Path, read_env: Callable[[], Mapping[str, str]], service: oauth.Service = oauth.DRIVE):
        self.project_dir = Path(project_dir)
        self.read_env = read_env
        self.service = service
        self._logins: oauth.Logins | None = None
        self._lock = threading.Lock()

    def store(self, env: Mapping[str, str] | None = None) -> oauth.TokenStore:
        """Where the sign-in is kept. A relative folder means the project folder, which is also where every job runs from."""
        path = oauth.default_store_path(env if env is not None else self.read_env(), self.service)
        return oauth.TokenStore(path if path.is_absolute() else self.project_dir / path)

    def status(self) -> dict[str, Any]:
        """Settings and files only: this never calls Google."""
        env = self.read_env()
        return oauth.status(self.store(env), env, self.service)

    def begin(self, port: int) -> str:
        """The address to send the browser to. Raises ``oauth.GoogleAuthError`` when Google isn't set up."""
        env = self.read_env()
        client, store = oauth.load_client(env, self.service), self.store(env)
        with self._lock:
            if self._logins is None or self._logins.client != client or self._logins.store.path != store.path:
                self._logins = oauth.Logins(client, store, service=self.service)  # settings changed since the last start: the old sign-ins can't finish
            return self._logins.begin(f"http://127.0.0.1:{port}{oauth.CALLBACK_PATH}")

    def owns(self, state: str) -> bool:
        """Whether this is the link whose Connect button started the sign-in that ``state`` belongs to (it is not used up by asking)."""
        with self._lock:
            logins = self._logins
        return logins is not None and logins.owns(state)

    def finish(self, query: Mapping[str, str]) -> oauth.Tokens:
        with self._lock:
            logins = self._logins
        if logins is None:
            raise oauth.UnknownState("That sign-in link isn't valid any more (it was already used, or it took too long). Start connecting again.")
        return logins.finish(query)

    def disconnect(self) -> str:
        return oauth.disconnect(self.store(), self.service)

    def session(self) -> oauth.GoogleSession:
        """A valid sign-in for this service. Raises ``oauth.GoogleAuthError`` when it isn't set up or connected."""
        env = self.read_env()
        return oauth.GoogleSession(oauth.load_client(env, self.service), self.store(env), service=self.service)

    def videos(self, search: str = "", page_token: str = "") -> dict[str, Any]:
        """One page of the account's videos for the picker (Google Drive only). Raises ``oauth.GoogleAuthError`` or ``drive.DriveError``
        with plain-words messages."""
        files, next_page = drive.Drive(self.session()).list_videos(search, page_token)
        return {"files": [f.view() for f in files], "next": next_page}
