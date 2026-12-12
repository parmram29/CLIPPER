"""The app's side of Google: connecting a Google account, listing its videos, disconnecting.

Everything that has to be right about signing in is in ``oauth`` (shared with ``clipper drive login``) and ``drive``. This only keeps
the pieces together for the web server: the sign-ins that have started (they live in memory, ten minutes at most), and where the
saved sign-in is. The settings are read fresh on every call, so a client ID typed into ``.env`` while the app is open is used at once.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any, Callable, Mapping

from .. import drive, oauth


class GoogleLink:
    def __init__(self, project_dir: str | Path, read_env: Callable[[], Mapping[str, str]]):
        self.project_dir = Path(project_dir)
        self.read_env = read_env
        self._logins: oauth.Logins | None = None
        self._lock = threading.Lock()

    def store(self, env: Mapping[str, str] | None = None) -> oauth.TokenStore:
        """Where the sign-in is kept. A relative folder means the project folder, which is also where every job runs from."""
        path = oauth.default_store_path(env if env is not None else self.read_env())
        return oauth.TokenStore(path if path.is_absolute() else self.project_dir / path)

    def status(self) -> dict[str, Any]:
        """Settings and files only: this never calls Google."""
        env = self.read_env()
        return oauth.status(self.store(env), env)

    def begin(self, port: int) -> str:
        """The address to send the browser to. Raises ``oauth.GoogleAuthError`` when Google isn't set up."""
        env = self.read_env()
        client, store = oauth.load_client(env), self.store(env)
        with self._lock:
            if self._logins is None or self._logins.client != client or self._logins.store.path != store.path:
                self._logins = oauth.Logins(client, store)  # settings changed since the last start: the old sign-ins can't finish
            return self._logins.begin(f"http://127.0.0.1:{port}{oauth.CALLBACK_PATH}")

    def finish(self, query: Mapping[str, str]) -> oauth.Tokens:
        with self._lock:
            logins = self._logins
        if logins is None:
            raise oauth.UnknownState("That sign-in link isn't valid any more (it was already used, or it took too long). Start connecting again.")
        return logins.finish(query)

    def disconnect(self) -> str:
        return oauth.disconnect(self.store())

    def videos(self, search: str = "", page_token: str = "") -> dict[str, Any]:
        """One page of the account's videos for the picker. Raises ``oauth.GoogleAuthError`` or ``drive.DriveError`` with plain-words messages."""
        env = self.read_env()
        client, store = oauth.load_client(env), self.store(env)
        files, next_page = drive.Drive(oauth.GoogleSession(client, store)).list_videos(search, page_token)
        return {"files": [f.view() for f in files], "next": next_page}
