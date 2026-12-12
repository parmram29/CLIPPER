"""The real ``clipper`` command line, with Google replaced by the stand-in Google on this computer.

The app runs each job as its own process, so a test that wants a job to talk to the stand-in Google can't patch anything in memory: this
is the program that job runs. It reads the stand-in's address from FAKE_GOOGLE_BASE, points the few Google addresses CLIPPER uses at it,
and then runs the command exactly as ``python -m clipper`` would. Used by tests/test_gui_youtube.py as the app's ``base_command``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from clipper import cli, drive, oauth, youtube  # noqa: E402

base = os.environ["FAKE_GOOGLE_BASE"]
oauth.TOKEN_URL = base + "/token"
oauth.REVOKE_URL = base + "/revoke"
oauth.ABOUT_URL = base + "/drive/v3/about?fields=user(emailAddress)"
drive.API = base + "/drive/v3"
youtube.UPLOAD_URL = base + "/resumable/upload/youtube/v3/videos"

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:]))
