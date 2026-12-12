"""YouTube Shorts: the post for a clip, and uploading it to a channel.

Google is the stand-in on this computer (tests/fake_google_server.py). It checks the limits from Google's YouTube Data API description,
that every piece but the last is a whole multiple of 256 KiB, the Content-Range of each piece and the size announced when the upload was
started, that the token is current and carries the upload permission, and that the privacy setting was sent. It can also drop a
connection, take only part of a piece, or answer with an error, which is how the retries and the resume are exercised here.
"""

import ast
import json
import re
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import oauth, youtube
from clipper.google_http import GoogleHTTPError
from clipper.youtube import ShortsPost, YouTubeError
from fake_google_server import YOUTUBE_PIECES, YOUTUBE_START, FakeGoogle, drive_error, random_bytes

UNIT = youtube.CHUNK_UNIT


# --- helpers ----------------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def signed_in(fake_google, monkeypatch, tmp_path):
    """The stand-in Google, a YouTube sign-in that was completed on it, and CLIPPER pointed at its upload address."""
    monkeypatch.setattr(youtube, "UPLOAD_URL", fake_google.base + YOUTUBE_START)
    store = oauth.TokenStore(tmp_path / "youtube_token.json")
    logins = oauth.Logins(oauth.load_client(), store, service=oauth.YOUTUBE)
    address = logins.begin("http://127.0.0.1:1234" + oauth.CALLBACK_PATH)
    logins.finish({"code": fake_google.issue_code(address), "state": parse_qs(urlparse(address).query)["state"][0]})
    return oauth.GoogleSession(oauth.load_client(), store, service=oauth.YOUTUBE)


def clip(tmp_path, size, name="master.mp4"):
    path = tmp_path / name
    path.write_bytes(random_bytes(size, seed=7))
    return path


def uploader(session, **kw):
    kw.setdefault("sleep", lambda seconds: None)  # no waiting: the waits themselves are checked where they matter
    kw.setdefault("chunk", UNIT)
    return youtube.Uploader(session, **kw)


POST = ShortsPost("The wildest finish", "He never saw it coming.\n\n#gaming #gta6", ("gaming", "gta 6"))


def pieces(fake):
    return [r for r in fake.requests if r["method"] == "PUT" and r["headers"].get("content-range", "").startswith("bytes ") and "*" not in r["headers"]["content-range"]]


def questions(fake):
    return [r for r in fake.requests if r["method"] == "PUT" and "*" in r["headers"].get("content-range", "")]


# --- the post ---------------------------------------------------------------------------------------------------------------------------


def test_a_post_follows_the_limits_in_googles_description():
    copy = {
        "title": "T" * 130,
        "caption": "word " * 2000,
        "hashtags": ["gaming", "gta6", "funny"],
        "keywords": ["gta 6 funny moments", "gameplay"],
    }
    post = youtube.shorts_post(copy, {}, 0)
    assert len(post.title) <= youtube.TITLE_MAX == 100
    assert len(post.description) <= youtube.DESCRIPTION_MAX == 5000
    assert sum(len(t) + (2 if " " in t else 0) for t in post.tags) + len(post.tags) - 1 <= youtube.TAGS_MAX == 500
    assert post.tags[:2] == ("gta 6 funny moments", "gameplay")  # the search keywords come first


def test_the_hashtags_end_the_description_and_shorts_is_not_added_for_the_person():
    post = youtube.shorts_post({"title": "Final boss", "caption": "Watch him panic.", "hashtags": ["#gaming", "gta6"], "keywords": []}, {}, 0)
    assert post.description == "Watch him panic.\n\n#gaming #gta6"
    assert "shorts" not in post.description.lower() and "shorts" not in [t.lower() for t in post.tags]
    assert post.tags == ("gaming", "gta6")  # hashtags are tags too, without the #


@pytest.mark.parametrize("raw", ["Big <b>win</b>", "5 > 3 and 2 < 4", "a\x00b\x07c"])
def test_what_the_api_refuses_never_reaches_it(raw):
    post = youtube.shorts_post({"title": raw, "caption": raw, "hashtags": [], "keywords": [raw]}, {}, 0)
    for text in (post.title, post.description, *post.tags):
        assert "<" not in text and ">" not in text and "\x00" not in text and "\x07" not in text


def test_limits_are_counted_the_way_that_gives_the_biggest_number():
    emoji = "\U0001F3AE" * 80  # one character each, but two UTF-16 units each: 160 units
    post = youtube.shorts_post({"title": emoji, "caption": "", "hashtags": [], "keywords": []}, {}, 0)
    assert len(post.title.encode("utf-16-le")) // 2 <= 100 and post.title == "\U0001F3AE" * 50


def test_tags_are_counted_the_way_googles_description_says():
    # "Tags can contain spaces ... each single-space separator between tags counts toward the limit, and tags containing spaces count
    # as wrapped in quotation marks, adding 2 characters ... tags longer than 100 characters, single-character ASCII or Latin-1 tags,
    # and duplicates are silently dropped."
    assert youtube.clean_tags(["a", "ab", "AB", "x" * 101, "gta 6", "é", "ñ"]) == ["ab", "gta 6"]
    assert youtube.clean_tags(["ab", "cd"], limit=5) == ["ab", "cd"]  # 2 + 1 separator + 2 = 5
    assert youtube.clean_tags(["ab", "cd"], limit=4) == ["ab"]
    # "c d" counts its 3 characters and 2 for the quotation marks, and 1 for the separator before it: 2 + 6 = 8
    assert youtube.clean_tags(["ab", "c d"], limit=8) == ["ab", "c d"]
    assert youtube.clean_tags(["ab", "c d"], limit=7) == ["ab"]
    # one that is too long for what is left is skipped, and a shorter one after it can still go in
    assert youtube.clean_tags(["one", "twelve-chars!", "two"], limit=9) == ["one", "two"]
    assert youtube.clean_tags([], limit=10) == []


def test_a_clip_with_no_post_copy_yet_still_gets_a_title_and_description():
    assert youtube.shorts_post(None, {"title": "Big moment", "description": "What happened next"}, 2) == ShortsPost("Big moment", "What happened next", ())
    assert youtube.shorts_post({}, {}, 4).title == "Clip 5"


def test_the_upload_details_always_carry_a_privacy_setting():
    for privacy in youtube.PRIVACY:
        assert POST.metadata(privacy)["status"] == {"privacyStatus": privacy}
    for bad in ("", "everyone", None, "PUBLICLY"):
        with pytest.raises(YouTubeError, match="private, unlisted or public"):
            POST.metadata(bad)
    assert youtube.DEFAULT_PRIVACY == "private"
    assert youtube.check_privacy(" Public ") == "public"
    assert "tags" not in ShortsPost("t", "d", ()).metadata("private")["snippet"]


# --- uploading --------------------------------------------------------------------------------------------------------------------------


def test_a_clip_goes_up_in_pieces_and_arrives_whole(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 4 * UNIT + 1234)
    logged = []
    result = uploader(signed_in).upload(video, POST, log=logged.append)
    assert len(fake_google.videos) == 1
    sent = fake_google.videos[0]
    assert sent["data"] == video.read_bytes()
    assert sent["snippet"] == {"title": POST.title, "description": POST.description, "tags": list(POST.tags)}
    assert sent["privacy"] == "private" and result.privacy == "private"
    assert result.video_id == sent["id"] and result.url == "https://www.youtube.com/watch?v=" + sent["id"]
    assert result.studio_url == f"https://studio.youtube.com/video/{sent['id']}/edit" and result.title == POST.title
    size = video.stat().st_size
    ranges = [r["headers"]["content-range"] for r in pieces(fake_google)]
    assert ranges == [f"bytes 0-{UNIT - 1}/{size}", f"bytes {UNIT}-{2 * UNIT - 1}/{size}", f"bytes {2 * UNIT}-{3 * UNIT - 1}/{size}",
                      f"bytes {3 * UNIT}-{4 * UNIT - 1}/{size}", f"bytes {4 * UNIT}-{size - 1}/{size}"]
    assert questions(fake_google) == []  # nothing went wrong, so nothing needed asking
    assert logged[0] == f'YouTube: uploading "{POST.title}" (1 MB) as private...' and logged[-1] == f"YouTube: uploaded {result.url}"
    percents = [int(line.split("%")[0].rsplit(" ", 1)[1]) for line in logged if "%" in line]
    assert percents == sorted(percents) and percents[-1] < 100 and len(percents) == 4


def test_the_start_says_what_the_real_one_needs(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, UNIT + 5)
    uploader(signed_in).upload(video, POST)
    start = next(r for r in fake_google.requests if r["method"] == "POST" and r["path"] == YOUTUBE_START)
    assert start["query"] == {"uploadType": ["resumable"], "part": ["snippet,status"], "notifySubscribers": ["false"]}
    assert start["headers"]["x-upload-content-length"] == str(UNIT + 5) and start["headers"]["x-upload-content-type"] == "video/mp4"
    assert start["headers"]["content-type"].startswith("application/json")
    assert json.loads(start["body"])["status"] == {"privacyStatus": "private"}  # sent even though it is the default: Google's default is public
    assert all(r["headers"]["authorization"].startswith("Bearer ") for r in fake_google.requests if r["path"] in (YOUTUBE_START, YOUTUBE_PIECES))


def test_a_small_clip_goes_up_in_one_piece(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 3000)
    youtube.Uploader(signed_in, chunk=UNIT).upload(video, POST)
    assert len(pieces(fake_google)) == 1 and fake_google.videos[0]["data"] == video.read_bytes()


def test_public_is_only_sent_when_it_is_asked_for_and_subscribers_are_told_only_when_asked(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, UNIT)
    uploader(signed_in).upload(video, POST, privacy="public", notify=True)
    start = next(r for r in fake_google.requests if r["path"] == YOUTUBE_START)
    assert json.loads(start["body"])["status"]["privacyStatus"] == "public" and start["query"]["notifySubscribers"] == ["true"]
    assert fake_google.videos[0]["privacy"] == "public"


def test_what_youtube_says_the_privacy_is_wins_over_what_was_asked_for(signed_in, fake_google, tmp_path):
    fake_google.force_privacy = "private"  # for example a project that YouTube has not cleared to publish
    result = uploader(signed_in).upload(clip(tmp_path, UNIT), POST, privacy="public")
    assert result.privacy == "private"


def test_a_privacy_that_is_not_one_of_the_three_never_gets_as_far_as_google(signed_in, fake_google, tmp_path):
    with pytest.raises(YouTubeError, match="private, unlisted or public"):
        uploader(signed_in).upload(clip(tmp_path, UNIT), POST, privacy="friends")
    assert not fake_google.calls(YOUTUBE_START)


def test_a_file_that_is_missing_or_empty_is_refused_before_anything_is_sent(signed_in, fake_google, tmp_path):
    seen = len(fake_google.requests)
    with pytest.raises(YouTubeError, match="can't read that clip"):
        uploader(signed_in).upload(tmp_path / "nothing.mp4", POST)
    empty = tmp_path / "empty.mp4"
    empty.write_bytes(b"")
    with pytest.raises(YouTubeError, match="empty"):
        uploader(signed_in).upload(empty, POST)
    assert len(fake_google.requests) == seen


def test_the_size_of_a_piece_has_to_be_what_google_allows():
    with pytest.raises(ValueError, match="256 KiB"):
        youtube.Uploader(object(), chunk=100_000)
    with pytest.raises(ValueError):
        youtube.Uploader(object(), chunk=-UNIT)
    assert youtube.Uploader(object()).chunk == youtube.CHUNK and youtube.CHUNK % UNIT == 0


# --- when the connection or YouTube misbehaves -------------------------------------------------------------------------------------------


def test_a_connection_that_drops_resumes_from_what_youtube_holds(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 4 * UNIT + 77)
    fake_google.queue("piece", {}), fake_google.queue("piece", {"drop": "before"})  # the second piece never arrives
    result = uploader(signed_in).upload(video, POST)
    assert fake_google.videos[0]["data"] == video.read_bytes() and result.video_id == fake_google.videos[0]["id"]
    assert len(questions(fake_google)) == 1
    assert questions(fake_google)[0]["headers"]["content-range"] == f"bytes */{video.stat().st_size}"


def test_a_piece_that_arrived_but_was_never_answered_is_not_sent_twice(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 3 * UNIT + 5)
    fake_google.queue("piece", {"drop": "after"})
    uploader(signed_in).upload(video, POST)
    assert fake_google.videos[0]["data"] == video.read_bytes()  # a repeated piece would have been refused or doubled
    starts = [r["headers"]["content-range"].split(" ")[1].split("-")[0] for r in pieces(fake_google)]
    assert starts == ["0", str(UNIT), str(2 * UNIT), str(3 * UNIT)]


def test_if_the_last_piece_was_taken_but_not_answered_the_question_finds_the_finished_video(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, UNIT + 10)
    fake_google.queue("piece", {}), fake_google.queue("piece", {"drop": "after"})  # the last piece is in; the answer is lost
    result = uploader(signed_in).upload(video, POST)
    assert len(fake_google.videos) == 1 and result.video_id == fake_google.videos[0]["id"]
    assert len(questions(fake_google)) == 1 and len(pieces(fake_google)) == 2


def test_a_server_error_is_waited_out_and_tried_again(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 2 * UNIT + 9)
    for _ in range(3):
        fake_google.queue("piece", {"status": 503})
    waits = []
    uploader(signed_in, sleep=waits.append).upload(video, POST)
    assert fake_google.videos[0]["data"] == video.read_bytes()
    assert waits == [1.0, 2.0, 4.0]  # a second, then twice as long each time


def test_a_failure_that_does_not_end_gives_up_with_a_clear_message(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 2 * UNIT)
    for _ in range(40):
        fake_google.queue("piece", {"status": 503})
    waits = []
    with pytest.raises(YouTubeError, match="kept failing"):
        uploader(signed_in, sleep=waits.append).upload(video, POST)
    assert len(waits) == youtube.RETRIES and max(waits) <= 60 and fake_google.videos == []


def test_the_start_is_tried_again_too_and_gives_up_in_the_end(signed_in, fake_google, tmp_path):
    fake_google.queue("start", drive_error(503, "backendError", "Backend Error")), fake_google.queue("start", drive_error(500, "backendError", "Backend Error"))
    uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
    assert len(fake_google.videos) == 1
    for _ in range(20):
        fake_google.queue("start", drive_error(503, "backendError", "Backend Error"))
    with pytest.raises(YouTubeError, match="isn't answering"):
        uploader(signed_in).upload(clip(tmp_path, UNIT, "again.mp4"), POST)


def test_a_piece_that_is_only_partly_taken_is_sent_again_from_where_it_stopped(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 3 * UNIT + 40)
    fake_google.queue("piece", {"keep": 100_000})  # the first piece: only 100,000 of its bytes are kept
    uploader(signed_in).upload(video, POST)
    assert fake_google.videos[0]["data"] == video.read_bytes()
    second = pieces(fake_google)[1]["headers"]["content-range"]
    assert second.startswith("bytes 100000-")


def test_being_told_to_go_on_without_taking_anything_more_ends_in_a_clear_message(signed_in, fake_google, tmp_path):
    for _ in range(40):
        fake_google.queue("piece", {"keep": 0})
    with pytest.raises(YouTubeError, match="without taking more"):
        uploader(signed_in).upload(clip(tmp_path, 2 * UNIT), POST)


def test_an_upload_that_youtube_has_forgotten_says_so(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 3 * UNIT)
    fake_google.queue("piece", {}), fake_google.queue("piece", {"drop": "before", "forget": True})  # the 2nd piece is lost, and so is the upload
    with pytest.raises(YouTubeError, match="no longer has this upload"):
        uploader(signed_in).upload(video, POST)


def test_a_sign_in_that_runs_out_mid_upload_is_renewed_and_the_upload_goes_on(signed_in, fake_google, tmp_path):
    video = clip(tmp_path, 3 * UNIT + 3)
    expired = []

    def log(line):
        if "%" in line and not expired:
            expired.append(True)
            fake_google.expire_access_tokens()  # an hour has gone by

    uploader(signed_in).upload(video, POST, log=log)
    assert expired and fake_google.videos[0]["data"] == video.read_bytes()
    refreshes = [r for r in fake_google.calls("/token", "POST") if r["body"].get("grant_type") == "refresh_token"]
    assert len(refreshes) == 1


def test_a_sign_in_that_is_refused_even_when_renewed_ends_the_upload(signed_in, fake_google, tmp_path):
    for _ in range(2):
        fake_google.queue("piece", {"status": 401, "reason": "authError", "message": "Invalid Credentials"})
    with pytest.raises(YouTubeError, match="Connect YouTube again") as caught:
        uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
    assert caught.value.signed_out is True


def test_a_google_account_that_was_disconnected_is_told_to_connect_again(signed_in, fake_google, tmp_path):
    fake_google.expire_access_tokens()
    fake_google.refresh_tokens.clear()
    with pytest.raises(YouTubeError, match="Connect") as caught:
        uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
    assert caught.value.signed_out is True and fake_google.videos == []


# --- what Google says when it refuses ---------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "answer, wanted, signed_out",
    [
        (drive_error(403, "accessNotConfigured", "YouTube Data API v3 has not been used in project 1 before or it is disabled."), "not switched on for your Google Cloud project", False),
        ((403, {"error": {"code": 403, "message": "YouTube Data API v3 has not been used in project 9 before or it is disabled.", "errors": []}}), "not switched on", False),
        (drive_error(403, "quotaExceeded", "The request cannot be completed because you have exceeded your quota."), "100 uploads a day", False),
        (drive_error(403, "uploadLimitExceeded", "The user has exceeded the number of videos they may upload."), "reached the number of videos", False),
        (drive_error(401, "youtubeSignupRequired", "Unauthorized"), "has no YouTube channel", False),
        (drive_error(403, "forbidden", "Forbidden"), "doesn't have permission to upload", False),
        (drive_error(403, "insufficientPermissions", "Insufficient Permission"), "doesn't have permission to upload", True),
        (drive_error(400, "invalidTitle", "The request metadata specifies an invalid or empty video title."), "didn't accept the video or its details: The request metadata specifies an invalid", False),
        (drive_error(401, "authError", "Invalid Credentials"), "no longer accepts CLIPPER's sign-in", True),
        (drive_error(404, "notFound", "Not Found"), "refused the upload (404): Not Found", False),
        (drive_error(429, "rateLimitExceeded", "Too many requests"), "asking too often", False),
        ((418, {}), "refused the upload (418): no reason given", False),
    ],
)
def test_a_refusal_is_explained_in_plain_words(signed_in, fake_google, tmp_path, answer, wanted, signed_out):
    fake_google.queue("start", answer)
    if answer[0] == 401:
        fake_google.queue("start", answer)  # the renewed token is refused too
    with pytest.raises(YouTubeError, match=re.escape(wanted)) as caught:  # the text has brackets and dots in it: it is not a pattern
        uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
    assert caught.value.signed_out is signed_out and caught.value.status == answer[0]
    assert pieces(fake_google) == [] and fake_google.videos == []  # a refused start sends none of the video


def test_a_refusal_in_the_middle_of_an_upload_is_explained_too(signed_in, fake_google, tmp_path):
    fake_google.queue("piece", {}), fake_google.queue("piece", {"status": 403, "reason": "quotaExceeded", "message": "quota"})
    with pytest.raises(YouTubeError, match="100 uploads a day"):
        uploader(signed_in).upload(clip(tmp_path, 3 * UNIT), POST)


def test_a_drive_only_sign_in_cannot_upload(fake_google, monkeypatch, tmp_path):
    monkeypatch.setattr(youtube, "UPLOAD_URL", fake_google.base + YOUTUBE_START)
    store = oauth.TokenStore(tmp_path / "google_token.json")  # the Drive sign-in, which holds the other permission
    logins = oauth.Logins(oauth.load_client(), store)
    address = logins.begin("http://127.0.0.1:1234" + oauth.CALLBACK_PATH)
    logins.finish({"code": fake_google.issue_code(address), "state": parse_qs(urlparse(address).query)["state"][0]})
    with pytest.raises(YouTubeError, match="doesn't have permission to upload") as caught:
        uploader(oauth.GoogleSession(oauth.load_client(), store)).upload(clip(tmp_path, UNIT), POST)
    assert caught.value.signed_out and fake_google.videos == []


# --- keeping the token with Google ---------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("where", ["http://evil.example/upload?upload_id=x", "https://evil.example/upload?upload_id=x", "ftp://127.0.0.1/x", "https://googleapis.com.evil.example/x"])
def test_the_token_is_not_sent_to_an_address_that_is_not_googles(signed_in, fake_google, tmp_path, where):
    fake_google.location_override = where
    with pytest.raises(YouTubeError, match="isn't Google's|only talk to Google over https"):
        uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
    assert not [r for r in fake_google.requests if r["method"] == "PUT"]


def test_a_redirect_is_never_followed(signed_in, fake_google, tmp_path):
    other = FakeGoogle()
    try:
        fake_google.queue("start", (302, b"", {"Location": other.base + "/steal"}))
        with pytest.raises(YouTubeError, match="refused the upload \\(302\\)"):
            uploader(signed_in).upload(clip(tmp_path, UNIT), POST)
        assert other.requests == []
    finally:
        other.shutdown()
        other.server_close()


def test_the_upload_address_has_to_be_https_or_this_computer():
    with pytest.raises(GoogleHTTPError, match="https"):
        youtube.Uploader(object(), url="http://upload.example/videos")
    assert youtube.UPLOAD_URL.startswith("https://www.googleapis.com/resumable/upload/youtube/v3/videos")


def test_only_the_scope_that_uploads_is_ever_asked_for_and_nothing_but_the_upload_is_called(signed_in, fake_google, tmp_path):
    uploader(signed_in).upload(clip(tmp_path, UNIT + 1), POST)
    paths = {(r["method"], r["path"]) for r in fake_google.requests}
    assert paths <= {("POST", "/token"), ("POST", YOUTUBE_START), ("PUT", YOUTUBE_PIECES)}  # no list, update, delete, comment or channel call
    assert oauth.YOUTUBE.scope == "https://www.googleapis.com/auth/youtube.upload"


# --- what was done is written down ------------------------------------------------------------------------------------------------------


def test_an_upload_is_recorded_and_the_links_come_from_the_id_alone(tmp_path):
    result = youtube.Upload("abcDEF12345", "private", "My clip", "2026-12-12T10:00:00Z")
    path = youtube.save_record(tmp_path, 3, result)
    assert path == tmp_path / "youtube" / "clip_003.json" and not [p for p in path.parent.iterdir() if p.name.startswith(".")]
    assert youtube.load_record(tmp_path, 3) == {
        "video_id": "abcDEF12345", "privacy": "private", "title": "My clip", "uploaded_at": "2026-12-12T10:00:00Z",
        "url": "https://www.youtube.com/watch?v=abcDEF12345", "studio_url": "https://studio.youtube.com/video/abcDEF12345/edit",
    }
    path.write_text(json.dumps({"video_id": "abcDEF12345", "url": "javascript:alert(1)", "studio_url": "https://evil.example/", "privacy": "public"}))
    again = youtube.load_record(tmp_path, 3)
    assert again["url"] == "https://www.youtube.com/watch?v=abcDEF12345" and again["studio_url"].startswith("https://studio.youtube.com/")
    assert youtube.load_record(tmp_path, 4) is None  # no record for another clip


@pytest.mark.parametrize("content", ["", "not json", "[]", '{"video_id": ""}', '{"video_id": "no spaces allowed"}', '{"video_id": "../../etc"}', '{"video_id": 5}'])
def test_a_record_that_does_not_look_right_counts_as_none(tmp_path, content):
    path = youtube.record_path(tmp_path, 0)
    path.parent.mkdir(parents=True)
    path.write_text(content)
    assert youtube.load_record(tmp_path, 0) is None


def test_the_clip_and_its_post_are_found_from_a_session(tmp_path):
    session = tmp_path / "session"
    (session / "clips" / "clip_001").mkdir(parents=True)
    (session / "clips" / "clip_001" / "master.mp4").write_bytes(b"x")
    (session / "social").mkdir()
    (session / "session_data.json").write_text(json.dumps({"highlights": [{"title": "zero"}, {"title": "One", "description": "second"}]}))
    assert youtube.clip_file(session, 1) == session / "clips" / "clip_001" / "master.mp4"
    assert youtube.clip_post(session, 1) == ShortsPost("One", "second", ())  # no post copy written yet: the clip's own text
    (session / "social" / "clip_001.json").write_text(json.dumps({"title": "Better title", "caption": "cap", "hashtags": ["a1"], "keywords": ["kw one"]}))
    assert youtube.clip_post(session, 1) == ShortsPost("Better title", "cap\n\n#a1", ("kw one", "a1"))
    assert youtube.clip_post(session, 9).title == "Clip 10"  # a number with no highlight behind it still gets something


def _builds_the_youtube_uploader(source):
    """Whether this code calls ``Uploader`` from clipper/youtube.py, however it was imported (``youtube.Uploader(...)``,
    ``yt.Uploader(...)``, ``from .youtube import Uploader as Send`` and ``Send(...)``)."""
    tree = ast.parse(source)
    modules, direct = set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[-1] == "youtube":
            direct |= {a.asname or a.name for a in node.names if a.name == "Uploader"}
        elif isinstance(node, ast.ImportFrom):
            modules |= {a.asname or a.name for a in node.names if a.name == "youtube"}
        elif isinstance(node, ast.Import):
            modules |= {a.asname or a.name for a in node.names if a.name.split(".")[-1] == "youtube" and a.name != "youtube"} | {
                a.asname for a in node.names if a.name == "youtube" and a.asname
            }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr == "Uploader" and isinstance(f.value, ast.Name) and f.value.id in modules:
                return True
            if isinstance(f, ast.Name) and f.id in direct:
                return True
    return False


def test_the_guard_below_really_finds_an_uploader_however_it_is_imported():
    assert _builds_the_youtube_uploader("from . import oauth, youtube as yt\nyt.Uploader(1)")
    assert _builds_the_youtube_uploader("from .. import youtube\nx = youtube.Uploader(session)")
    assert _builds_the_youtube_uploader("from .youtube import Uploader as Send\nSend(1)")
    assert _builds_the_youtube_uploader("import clipper.youtube as y\ny.Uploader()")
    assert not _builds_the_youtube_uploader("from . import uploads\nuploads.Uploader(1)")  # the file-upload one is another class
    assert not _builds_the_youtube_uploader("from . import youtube\nyoutube.shorts_post({})")


def test_nothing_but_the_youtube_command_can_start_an_upload():
    """The promise at the top of youtube.py: no other part of CLIPPER builds its Uploader, so nothing is posted by accident. (The app
    publishes by running that command as a job, and reads what was posted without being able to post.)"""
    root = Path(__file__).resolve().parent.parent / "clipper"
    users = sorted(str(p.relative_to(root)) for p in root.rglob("*.py") if p.name != "youtube.py" and _builds_the_youtube_uploader(p.read_text(encoding="utf-8")))
    assert users == ["cli.py"]
