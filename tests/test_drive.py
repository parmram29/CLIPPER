"""Google Drive: listing videos, and downloading one that is huge, interrupted, damaged or hostile in the ways a download can be.

Google is a stand-in on this computer (tests/fake_google_server.py) that serves real byte ranges, checks the bearer token, and can be
told to cut a download off, ignore a range, refuse a query, send an error or redirect to another host.
"""

import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import cli, drive, google_http, oauth, sources
from fake_google_server import FakeGoogle, drive_error, random_bytes
from media_helpers import make_video

FILE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123"
MB = 1 << 20


@pytest.fixture
def signed_in(fake_google):
    """A person who has connected Google: a saved sign-in (made through the real sign-in code) and a Drive that uses it."""
    store = oauth.TokenStore(oauth.default_store_path())
    logins = oauth.Logins(oauth.load_client(), store)
    address = logins.begin("http://127.0.0.1:8765" + oauth.CALLBACK_PATH)
    logins.finish({"code": fake_google.issue_code(address), "state": parse_qs(urlparse(address).query)["state"][0]})
    sleeps = []
    session = oauth.GoogleSession(oauth.load_client(), store)
    client = drive.Drive(session, sleep=sleeps.append)
    client.sleeps, client.store = sleeps, store
    return client


def stream(fake_google, size=3_000_000, file_id=FILE_ID, name="Friday stream.mp4", **kwargs):
    content = random_bytes(size)
    fake_google.add_file(file_id, name, content, duration_ms=5_400_000, **kwargs)
    return content


# --- looking through the videos -------------------------------------------------------------------------------------------------------


def test_a_file_is_read_into_plain_values():
    item = {"id": FILE_ID, "name": "a.mp4", "mimeType": "video/mp4", "size": "123456", "modifiedTime": "2026-11-20T10:00:00.000Z",
            "md5Checksum": "ABCDEF", "capabilities": {"canDownload": False}, "videoMediaMetadata": {"durationMillis": "90500", "width": 1280, "height": 720}}
    f = drive.parse_file(item)
    assert (f.size, f.duration, f.width, f.height, f.md5, f.can_download) == (123456, 90.5, 1280, 720, "abcdef", False)
    assert f.view() == {"id": FILE_ID, "name": "a.mp4", "size": 123456, "modified": "2026-11-20", "duration": 90.5, "width": 1280, "height": 720}
    bare = drive.parse_file({"id": "x"})
    assert (bare.name, bare.size, bare.duration, bare.can_download, bare.md5) == ("video", None, None, True, "")
    assert drive.parse_file({"id": "x", "size": "-5", "videoMediaMetadata": {"durationMillis": "soon"}}).size is None


def test_search_text_cannot_break_out_of_its_quotes():
    assert drive.quote("it's") == "it\\'s" and drive.quote("a\\b") == "a\\\\b"
    assert drive.quote("x' or name contains '") == "x\\' or name contains \\'"


def test_the_videos_are_listed_newest_first_with_what_the_picker_needs(signed_in, fake_google):
    fake_google.add_file("1" * 20, "old.mp4", b"x" * 10, modified="2026-01-01T00:00:00.000Z")
    fake_google.add_file("2" * 20, "new.mkv", b"x" * 10, mime="video/x-matroska", modified="2026-12-01T00:00:00.000Z", duration_ms=60_000)
    fake_google.add_file("3" * 20, "notes.pdf", b"x" * 10, mime="application/pdf")
    fake_google.add_file("4" * 20, "gone.mp4", b"x" * 10, trashed=True)
    files, more = signed_in.list_videos()
    assert [f.name for f in files] == ["new.mkv", "old.mp4"] and more == ""
    call = fake_google.calls("/drive/v3/files")[0]
    assert call["query"]["q"] == ["mimeType contains 'video/' and trashed = false"] and call["query"]["orderBy"] == ["modifiedTime desc"]
    assert "videoMediaMetadata" in call["query"]["fields"][0] and call["headers"]["authorization"].startswith("Bearer access-")


def test_a_long_list_comes_in_pages(signed_in, fake_google):
    for n in range(5):
        fake_google.add_file(f"{n}" * 20, f"v{n}.mp4", b"x", modified=f"2026-11-0{n + 1}T00:00:00.000Z")
    first, token = signed_in.list_videos(page_size=2)
    second, token2 = signed_in.list_videos(page_size=2, page_token=token)
    third, token3 = signed_in.list_videos(page_size=2, page_token=token2)
    assert [f.name for f in first + second + third] == ["v4.mp4", "v3.mp4", "v2.mp4", "v1.mp4", "v0.mp4"] and token3 == ""


def test_searching_by_name_escapes_what_was_typed(signed_in, fake_google):
    fake_google.add_file("1" * 20, "It's the final boss.mp4", b"x")
    fake_google.add_file("2" * 20, "Cooking stream.mp4", b"x")
    assert [f.name for f in signed_in.list_videos(search="IT'S the")[0]] == ["It's the final boss.mp4"]
    sent = fake_google.calls("/drive/v3/files")[-1]["query"]["q"][0]
    assert sent.endswith("and name contains 'IT\\'S the'")
    assert signed_in.list_videos(search="x' or name contains '")[0] == []  # it stayed one search term, and matched nothing
    assert "name contains 'x\\' or name contains \\''" in fake_google.calls("/drive/v3/files")[-1]["query"]["q"][0]


def test_if_google_refuses_the_query_the_longer_form_is_tried(signed_in, fake_google):
    fake_google.add_file("1" * 20, "a.mp4", b"x")
    fake_google.add_file("2" * 20, "b.mkv", b"x", mime="video/x-matroska")
    fake_google.reject_contains = True
    assert sorted(f.name for f in signed_in.list_videos()[0]) == ["a.mp4", "b.mkv"]
    sent = [c["query"]["q"][0] for c in fake_google.calls("/drive/v3/files")]
    assert "contains" in sent[0] and "mimeType = 'video/mp4'" in sent[1] and "mimeType contains" not in sent[1]


@pytest.mark.parametrize(
    "answer, message",
    [(drive_error(403, "accessNotConfigured", "Google Drive API has not been used in project 123 before or it is disabled."), "not switched on for your Google Cloud project"),
     (drive_error(403, "rateLimitExceeded", "Rate Limit Exceeded"), "asking too often"),
     (drive_error(403, "insufficientPermissions", "Insufficient Permission"), "doesn't have permission to read your Drive files"),
     ((403, {"error": {"code": 403, "message": "Google Drive API has not been used in project 9 before or it is disabled.", "errors": []}}), "not switched on"),
     (drive_error(503, "backendError", "Backend Error"), "having trouble"),
     (drive_error(400, "badRequest", "Something odd"), "refused the request \\(400\\)")],
)
def test_googles_complaints_are_put_in_plain_words(signed_in, fake_google, answer, message):
    fake_google.queue("list", answer)
    if answer[0] == 400:
        fake_google.queue("list", answer)  # the longer form is refused too
    with pytest.raises(drive.DriveError, match=message):
        signed_in.list_videos()
    assert len(fake_google.calls("/drive/v3/files")) == (2 if answer[0] == 400 else 1)  # only a refused question is asked a second way


def test_a_token_that_google_refuses_is_replaced_once_and_the_call_repeated(signed_in, fake_google):
    fake_google.add_file("1" * 20, "a.mp4", b"x")
    fake_google.expire_access_tokens()
    assert [f.name for f in signed_in.list_videos()[0]] == ["a.mp4"]
    refreshes = [c for c in fake_google.calls("/token") if c["body"]["grant_type"] == "refresh_token"]
    assert len(refreshes) == 1 and len(fake_google.calls("/drive/v3/files")) == 2


def test_a_sign_in_google_keeps_refusing_says_to_connect_again(signed_in, fake_google):
    fake_google.queue("list", drive_error(401, "authError", "Invalid Credentials"))
    fake_google.queue("list", drive_error(401, "authError", "Invalid Credentials"))
    with pytest.raises(drive.DriveError, match="keeps refusing CLIPPER's sign-in"):
        signed_in.list_videos()


def test_a_file_is_looked_up_by_id_and_a_bad_id_never_reaches_google(signed_in, fake_google):
    stream(fake_google)
    assert signed_in.get(FILE_ID).name == "Friday stream.mp4"
    before = len(fake_google.requests)
    for bad in ("", "short", "../../etc/passwd", "a" * 200, "has space in id12345"):
        with pytest.raises(drive.DriveError, match="doesn't look right"):
            signed_in.get(bad)
    assert len(fake_google.requests) == before
    with pytest.raises(drive.DriveError, match="can't find that file"):
        signed_in.get("9" * 30)
    fake_google.add_file("8" * 30, "bin.mp4", b"x", trashed=True)
    with pytest.raises(drive.DriveError, match="Drive's bin"):
        signed_in.get("8" * 30)


# --- downloading ---------------------------------------------------------------------------------------------------------------------


def test_a_video_is_downloaded_whole_and_checked_against_googles_checksum(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    logs = []
    path = signed_in.download(FILE_ID, tmp_path / "uploads", logs.append)
    assert path == tmp_path / "uploads" / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4" and path.read_bytes() == content
    assert [p.name for p in path.parent.iterdir()] == ["Friday stream.mp4"]  # no .part left behind
    assert logs[0] == 'Google Drive: downloading "Friday stream.mp4" (3 MB)...' and logs[-1] == f"Google Drive: downloaded to {path}"
    percents = [int(m.group(1)) for line in logs if (m := re.match(r"Google Drive: (\d+)% ", line))]
    assert percents == sorted(percents) and percents[-1] == 100 and len(percents) >= 2  # steady progress that ends at the whole file
    [media] = fake_google.media_calls()
    assert media["headers"]["authorization"].startswith("Bearer access-") and "range" not in media["headers"]


def test_a_file_that_is_already_here_and_intact_is_not_downloaded_again(signed_in, fake_google, tmp_path):
    stream(fake_google)
    signed_in.download(FILE_ID, tmp_path, lambda m: None)
    logs = []
    signed_in.download(FILE_ID, tmp_path, logs.append)
    assert len(fake_google.media_calls()) == 1 and logs == ["Google Drive: 'Friday stream.mp4' is already on this computer"]


def test_a_copy_that_is_damaged_is_downloaded_again(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    path = signed_in.download(FILE_ID, tmp_path, lambda m: None)
    path.write_bytes(content[:-1] + b"X")  # the right size, one byte wrong
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content and len(fake_google.media_calls()) == 2


def test_a_stopped_download_carries_on_from_where_it_reached(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    part = tmp_path / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(content[:MB])
    logs = []
    path = signed_in.download(FILE_ID, tmp_path, logs.append)
    assert path.read_bytes() == content
    assert fake_google.media_calls()[0]["headers"]["range"] == f"bytes={MB}-" and any("resuming at 34%" in line for line in logs)


def test_a_server_that_ignores_the_range_does_not_double_up_the_start(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.ignore_range = True
    part = tmp_path / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(content[:MB])
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content


def test_a_download_that_was_complete_but_never_renamed_is_finished_off(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    part = tmp_path / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(content)  # Google answers the range with 416 (nothing left): the file is simply checked and kept
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content and not part.exists()
    assert [c["headers"]["range"] for c in fake_google.media_calls()] == [f"bytes={len(content)}-"]  # asked once, and nothing was fetched again


def test_a_leftover_longer_than_the_file_is_started_again(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    part = tmp_path / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(content + b"extra bytes that cannot belong to it")
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content
    assert [c["headers"].get("range") for c in fake_google.media_calls()] == [None]  # no range was even tried


def test_a_chunked_download_that_is_cut_off_is_picked_up_again(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.chunked = True  # no length up front: a broken connection shows up as a broken piece
    fake_google.cut_after[FILE_ID] = [1_500_000]
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content
    ranges = [c["headers"].get("range") for c in fake_google.media_calls()]
    assert ranges[0] is None and len(ranges) == 2 and 0 < int(ranges[1].removeprefix("bytes=").removesuffix("-")) <= 1_500_000 and signed_in.sleeps == [2]


def test_a_connection_that_drops_part_way_is_picked_up_again_by_itself(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.cut_after[FILE_ID] = [1_500_000]  # the first attempt ends at 1.5 MB
    path = signed_in.download(FILE_ID, tmp_path, lambda m: None)
    assert path.read_bytes() == content
    ranges = [c["headers"].get("range") for c in fake_google.media_calls()]
    assert ranges == [None, "bytes=1500000-"] and signed_in.sleeps == [2]  # one pause before the second try


def test_a_connection_that_keeps_dropping_gives_up_and_keeps_what_arrived(signed_in, fake_google, tmp_path):
    stream(fake_google)
    fake_google.cut_after[FILE_ID] = [100_000] * 10
    with pytest.raises(drive.DriveError, match="dropped at 13%.*carry on from there"):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)
    part = tmp_path / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4.part"
    assert part.stat().st_size == 400_000 and signed_in.sleeps == [2, 4, 8]
    fake_google.cut_after.clear()  # when the connection is back, the next run carries on from the 400 kB
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).stat().st_size == 3_000_000
    assert fake_google.media_calls()[-1]["headers"]["range"] == "bytes=400000-"


def test_a_busy_google_is_waited_for(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.queue("media", (503, {}), key=FILE_ID)
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content and signed_in.sleeps == [2]


def test_bytes_that_do_not_match_googles_checksum_are_thrown_away(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.files[FILE_ID].corrupt = b"X" + content[1:]
    with pytest.raises(drive.DriveError, match="doesn't match Google's checksum"):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)
    assert list((tmp_path / f"drive-{FILE_ID[:10]}").iterdir()) == []  # neither the video nor a .part is left to be used by mistake


def test_a_file_with_no_checksum_is_still_checked_for_size(signed_in, fake_google, tmp_path):
    content = stream(fake_google, checksum=False)
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content
    fake_google.add_file("2" * 30, "Long.mp4", content, checksum=False).corrupt = content + b"more than Google said"
    with pytest.raises(drive.DriveError, match="More bytes arrived than Google says"):
        signed_in.download("2" * 30, tmp_path, lambda m: None)
    assert list((tmp_path / f"drive-{'2' * 10}").iterdir()) == []  # not kept to be clipped by mistake


def test_a_refused_token_during_the_download_is_replaced_and_the_download_goes_on(signed_in, fake_google, tmp_path):
    content = stream(fake_google)
    fake_google.queue("media", drive_error(401, "authError", "Invalid Credentials"), key=FILE_ID)
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content
    media = fake_google.media_calls()
    assert len(media) == 2 and media[0]["headers"]["authorization"] != media[1]["headers"]["authorization"]


@pytest.mark.parametrize(
    "answer, message",
    [(drive_error(403, "downloadQuotaExceeded", "The download quota for this file has been exceeded."), "downloaded too many times"),
     (drive_error(403, "cannotDownloadFile", "The user does not have sufficient permissions"), "turned off downloading"),
     (drive_error(403, "cannotDownloadAbusiveFile", "This file has been identified as malware or spam"), "flagged that file"),
     (drive_error(404, "notFound", "File not found"), "can't find that file")],
)
def test_reasons_google_will_not_hand_over_a_file_are_put_in_plain_words_and_not_retried(signed_in, fake_google, tmp_path, answer, message):
    stream(fake_google)
    fake_google.queue("media", answer, key=FILE_ID)
    with pytest.raises(drive.DriveError, match=message):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)
    assert len(fake_google.media_calls()) == 1 and signed_in.sleeps == []


def test_an_owner_who_has_switched_off_downloads_is_noticed_before_anything_is_fetched(signed_in, fake_google, tmp_path):
    stream(fake_google, can_download=False)
    with pytest.raises(drive.DriveError, match="turned off downloading"):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)
    assert fake_google.media_calls() == []


def test_things_that_are_not_videos_are_refused_before_anything_is_fetched(signed_in, fake_google, tmp_path):
    fake_google.add_file("1" * 30, "Plan", b"x", mime="application/vnd.google-apps.document")
    fake_google.add_file("2" * 30, "notes.pdf", b"x", mime="application/pdf")
    for file_id, message in (("1" * 30, "Google Docs, Sheets or Slides"), ("2" * 30, "doesn't look like a video")):
        with pytest.raises(drive.DriveError, match=message):
            signed_in.download(file_id, tmp_path, lambda m: None)
    fake_google.add_file("3" * 30, "Raid night.mkv", b"x" * 10, mime="application/octet-stream")  # Drive often labels these unknown
    assert signed_in.download("3" * 30, tmp_path, lambda m: None).name == "Raid night.mkv"
    assert len(fake_google.media_calls()) == 1


def test_a_file_name_cannot_write_outside_its_folder(signed_in, fake_google, tmp_path):
    fake_google.add_file(FILE_ID, "../../../etc/cron.d/evil.mp4", b"abc")
    path = signed_in.download(FILE_ID, tmp_path / "uploads", lambda m: None)
    assert path.parent == tmp_path / "uploads" / f"drive-{FILE_ID[:10]}" and path.name == "evil.mp4"


def test_a_video_that_will_not_fit_is_refused_before_it_is_downloaded(tmp_path, fake_google):
    stream(fake_google)
    store = oauth.TokenStore(oauth.default_store_path())
    logins = oauth.Logins(oauth.load_client(), store)
    address = logins.begin("http://127.0.0.1:8765" + oauth.CALLBACK_PATH)
    logins.finish({"code": fake_google.issue_code(address), "state": parse_qs(urlparse(address).query)["state"][0]})
    small = drive.Drive(oauth.GoogleSession(oauth.load_client(), store), free_bytes=lambda folder: 2_000_000)
    with pytest.raises(drive.DriveError, match="isn't room for that video on this computer: it needs about 0.5 GB and 2 MB is free"):
        small.download(FILE_ID, tmp_path, lambda m: None)
    assert fake_google.media_calls() == []


# --- where a download may be sent -----------------------------------------------------------------------------------------------------


@pytest.fixture
def second_host(fake_google, monkeypatch):
    """Another server that the first one can redirect to (a different port is a different host)."""
    other = FakeGoogle()
    yield other
    other.shutdown()
    other.server_close()


def test_a_redirect_to_a_google_host_is_followed_without_the_sign_in_token(signed_in, fake_google, second_host, tmp_path, monkeypatch):
    content = stream(fake_google)
    second_host.add_file(FILE_ID, "Friday stream.mp4", content)
    monkeypatch.setattr(google_http, "REDIRECT_DOMAINS", ["127.0.0.1"])  # stands in for googleusercontent.com
    fake_google.redirect_media_to = f"{second_host.base}/download/{FILE_ID}"
    assert signed_in.download(FILE_ID, tmp_path, lambda m: None).read_bytes() == content
    assert fake_google.media_calls()[0]["headers"]["authorization"].startswith("Bearer ")
    [landed] = [r for r in second_host.requests if r["path"].startswith("/download/")]
    assert "authorization" not in landed["headers"]  # the token stayed with the host it was made for


def test_a_redirect_to_anywhere_else_is_refused(signed_in, fake_google, second_host, tmp_path):
    stream(fake_google)
    second_host.add_file(FILE_ID, "x.mp4", b"abc")
    fake_google.redirect_media_to = f"{second_host.base}/download/{FILE_ID}"  # 127.0.0.1 is not one of Google's hosts
    with pytest.raises(drive.DriveError, match="does not follow"):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)
    assert [r for r in second_host.requests if r["path"].startswith("/download/")] == []


@pytest.mark.parametrize(
    "target",
    ["http://evil.example/steal", "ftp://127.0.0.1/x", "file:///etc/passwd", "https://evil.example/steal", "https://googleusercontent.com.evil.example/x",
     "http://www.googleapis.com/drive/v3/files/x", "http://doc-0s-abc.googleusercontent.com/download/x"],  # the last two are Google's, but not private
)
def test_a_redirect_to_another_site_or_to_plain_http_is_refused(signed_in, fake_google, tmp_path, target):
    stream(fake_google)
    fake_google.redirect_media_to = target
    with pytest.raises(drive.DriveError, match="does not follow"):
        signed_in.download(FILE_ID, tmp_path, lambda m: None)


def test_the_redirect_rule_in_isolation_keeps_the_token_on_the_same_host_only():
    import urllib.request

    handler = google_http.SafeRedirect()
    request = urllib.request.Request("https://www.googleapis.com/drive/v3/files/x?alt=media", headers={"Authorization": "Bearer secret", "Range": "bytes=5-"})
    same = handler.redirect_request(request, None, 307, "Temporary Redirect", {}, "https://www.googleapis.com/other/path")
    assert same.get_header("Authorization") == "Bearer secret" and same.get_header("Range") == "bytes=5-"
    moved = handler.redirect_request(request, None, 307, "Temporary Redirect", {}, "https://doc-0s-abc-docs.googleusercontent.com/download/x")
    assert moved.get_header("Authorization") is None and moved.get_header("Range") == "bytes=5-"
    with pytest.raises(Exception, match="not Google's"):
        handler.redirect_request(request, None, 302, "Found", {}, "https://googleusercontent.com.evil.example/x")


# --- the command line and the pipeline ---------------------------------------------------------------------------------------------------


def run_cli(*args):
    return cli.main(list(args))


def test_the_drive_commands_say_where_things_stand_without_the_internet(capsys, fake_google, tmp_path):
    assert run_cli("drive", "status") == 0
    assert "not connected yet" in capsys.readouterr().out
    assert fake_google.requests == []


def test_listing_downloading_and_disconnecting_from_the_command_line(signed_in, fake_google, tmp_path, capsys):
    content = stream(fake_google)
    fake_google.add_file("2" * 25, "Another.mp4", b"x" * 100, modified="2026-01-01T00:00:00.000Z")
    assert run_cli("drive", "ls") == 0
    listing = capsys.readouterr().out
    assert FILE_ID in listing and "Friday stream.mp4" in listing and "1h30m" in listing and "3 MB" in listing and "clipper run drive:<id>" in listing
    assert listing.index("Friday stream.mp4") < listing.index("Another.mp4")  # newest first

    assert run_cli("drive", "ls", "--search", "nothing like this") == 0
    assert "No videos found" in capsys.readouterr().out

    link = f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing"
    assert run_cli("drive", "get", link, "--out", str(tmp_path / "out")) == 0
    out = capsys.readouterr().out
    saved = Path(out.split("Saved: ")[1].splitlines()[0])
    assert saved.read_bytes() == content and saved.parent.parent == tmp_path / "out" / "uploads" and "clipper run" in out

    assert run_cli("drive", "status") == 0
    assert "connected as streamer@example.com" in capsys.readouterr().out
    assert run_cli("drive", "logout") == 0
    assert "told to forget" in capsys.readouterr().out
    assert run_cli("drive", "ls") == 1  # no longer signed in
    assert "isn't connected" in capsys.readouterr().err


def test_get_accepts_a_bare_id_and_refuses_anything_else(signed_in, fake_google, tmp_path, capsys):
    stream(fake_google)
    assert run_cli("drive", "get", FILE_ID, "--out", str(tmp_path)) == 0
    assert run_cli("drive", "get", "https://youtu.be/abc", "--out", str(tmp_path)) == 1
    assert "isn't a Google Drive file" in capsys.readouterr().err


def test_login_from_the_command_line_hands_over_to_the_browser_flow(fake_google, monkeypatch, capsys):
    seen = {}

    def fake_login(logins, *, open_url, log, **kwargs):
        seen["opened"] = open_url("https://accounts.google.com/x")
        seen["client"] = logins.client.client_id
        return oauth.Tokens("a", "r", 1.0, oauth.DRIVE_READONLY, logins.client.client_id, "streamer@example.com")

    monkeypatch.setattr(oauth, "login_in_browser", fake_login)
    monkeypatch.setattr("webbrowser.open", lambda address: True)
    assert run_cli("drive", "login") == 0 and seen == {"opened": True, "client": fake_google.client_id}
    assert "Connected as streamer@example.com" in capsys.readouterr().out
    assert run_cli("drive", "login", "--no-browser") == 0 and seen["opened"] is False


def test_the_setup_check_mentions_google_drive_as_optional(capsys, monkeypatch):
    run_cli("doctor")
    assert "Google Drive: not set up (optional" in capsys.readouterr().out


def test_a_drive_link_means_the_same_as_its_id():
    for link in (f"https://drive.google.com/file/d/{FILE_ID}/view?usp=sharing", f"https://drive.google.com/file/d/{FILE_ID}/preview",
                 f"https://drive.google.com/open?id={FILE_ID}", f"https://drive.google.com/uc?export=download&id={FILE_ID}"):
        source = sources.classify(link)
        assert (source.kind, source.ref) == ("drive", FILE_ID) and not source.needs_cookies


@pytest.mark.parametrize(
    "link, message",
    [(f"https://drive.google.com/drive/folders/{FILE_ID}", "is a folder"), ("https://drive.google.com/", "isn't a link to one video file"),
     ("https://drive.google.com/file/d/short/view", "isn't a link to one video file"), ("https://drive.google.com/open?id=", "isn't a link to one video file")],
)
def test_a_drive_link_that_is_not_one_video_is_explained(link, message):
    with pytest.raises(sources.SourceError, match=message):
        sources.classify(link)


def test_a_video_in_drive_becomes_a_session_like_any_file(tmp_path, signed_in, fake_google, fake_stt, fake_llm, monkeypatch):
    from clipper import session as session_mod, transcribe
    from conftest import highlight

    video = make_video(tmp_path / "made.mp4", seconds=60, size="320x180")
    fake_google.add_file(FILE_ID, "Friday stream.mp4", Path(video).read_bytes(), duration_ms=60_000)
    monkeypatch.setattr(transcribe, "API_CHUNK_SECONDS", 30)
    monkeypatch.setenv("CLIPPER_STT_API_KEY", "stt-key")
    monkeypatch.setenv("CLIPPER_STT_BASE_URL", fake_stt.base_url)
    monkeypatch.setenv("CLIPPER_STT_MODEL", "whisper-test")
    words = [{"word": f"word{n}", "start": float(n), "end": n + 0.8} for n in range(30)]
    fake_stt.respond = lambda request: {"language": "english", "duration": 30.0, "words": words, "segments": []}
    fake_llm.reply = json.dumps([highlight("00:00:10,000", "00:01:15,000", title="the big one", score=9)])
    logs = []
    data = session_mod.find_highlights_only(
        url=f"https://drive.google.com/file/d/{FILE_ID}/view", num_clips=1, subtitle_language="en", output_dir=tmp_path / "out", cookies_path="",
        ai={"api_key": "k", "base_url": fake_llm.base_url, "model": "m"}, log=logs.append,
    )
    local = tmp_path / "out" / "uploads" / f"drive-{FILE_ID[:10]}" / "Friday stream.mp4"
    assert local.is_file() and data["url"] == str(local)
    assert data["source"]["kind"] == "drive" and data["source"]["drive_id"] == FILE_ID and data["source"]["name"] == "Friday stream.mp4"
    assert data["video_info"]["title"] == "Friday stream" and data["caption_available"] is True and data["highlights"][0]["title"] == "the big one"
    assert any(line.startswith('Google Drive: downloading "Friday stream.mp4"') for line in logs) and any(line.startswith("Video file:") for line in logs)
    from clipper.gui import progress, sessions

    state = progress.summarize(logs, "find")
    assert state["percent"] == 100 and [s["label"] for s in state["steps"]][0] == "Listening to the video"
    view = sessions.read_session(tmp_path / "out", Path(data["session_dir"]).name)
    assert view["source"] == {"kind": "drive", "name": "Friday stream.mp4", "link": ""} and str(tmp_path) not in json.dumps(view)


def test_a_drive_video_is_refused_before_anything_is_downloaded_if_nothing_can_listen(tmp_path, signed_in, fake_google, fake_llm, monkeypatch):
    from clipper import session as session_mod, transcribe

    stream(fake_google)
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_API_KEY"):
        session_mod.find_highlights_only(
            url=f"drive:{FILE_ID}", num_clips=1, subtitle_language="en", output_dir=tmp_path / "out", cookies_path="",
            ai={"api_key": "k", "base_url": fake_llm.base_url, "model": "m"}, log=lambda m: None,
        )
    assert fake_google.media_calls() == [] and not (tmp_path / "out").exists()
