"""``clipper youtube``: connect, preview and upload a finished clip as a Short.

Google is the stand-in on this computer (tests/fake_google_server.py). The point of most of these tests is what the command REFUSES to do:
nothing is posted unless this command is run for that clip, it is private unless the person says otherwise, public takes an extra flag,
and a clip that is already on the channel is not sent a second time by accident.
"""

import json
from urllib.parse import parse_qs, urlparse

import pytest

from clipper import cli, oauth, social, youtube
from fake_google_server import YOUTUBE_START, drive_error, random_bytes

SESSION = "20261212_120000"


@pytest.fixture
def folder(tmp_path):
    """A finished session with two moments, the first one made (its post copy written, its video on disk) and the second one not."""
    root = tmp_path / "out" / "sessions" / SESSION
    (root / "clips" / "clip_000").mkdir(parents=True)
    (root / "clips" / "clip_000" / "master.mp4").write_bytes(random_bytes(300_000, seed=3))
    (root / "session_data.json").write_text(
        json.dumps({"highlights": [{"title": "He drove into the ocean", "description": "A very wrong turn."}, {"title": "Second moment"}]})
    )
    social.save_social(
        root, 0,
        {"title": "He drove straight into the ocean", "caption": "Who else has done this?", "hashtags": ["gta6", "funny"], "keywords": ["gta 6 funny moments"]},
    )
    return root


@pytest.fixture
def google(fake_google, monkeypatch):
    """The stand-in Google, with CLIPPER's upload address pointed at it."""
    monkeypatch.setattr(youtube, "UPLOAD_URL", fake_google.base + YOUTUBE_START)
    return fake_google


@pytest.fixture
def connected(google):
    """A YouTube sign-in that was completed, saved where `clipper youtube` looks for it."""
    store = oauth.TokenStore(oauth.default_store_path(service=oauth.YOUTUBE))
    logins = oauth.Logins(oauth.load_client(service=oauth.YOUTUBE), store, service=oauth.YOUTUBE)
    address = logins.begin("http://127.0.0.1:1234" + oauth.CALLBACK_PATH)
    logins.finish({"code": google.issue_code(address), "state": parse_qs(urlparse(address).query)["state"][0]})
    return google


def run(capsys, *argv):
    code = cli.main(["youtube", *map(str, argv)])
    out = capsys.readouterr()
    return code, out.out, out.err


# --- before anything is set up ----------------------------------------------------------------------------------------------------


def test_status_without_a_client_says_how_to_set_one_up_and_needs_no_internet(capsys):
    code, out, _ = run(capsys, "status")
    assert code == 0 and "YouTube isn't set up yet" in out and "CLIPPER_GOOGLE_CLIENT_ID" in out


def test_status_with_a_client_but_no_sign_in(google, capsys):
    code, out, _ = run(capsys, "status")
    assert code == 0 and "YouTube is set up but not connected yet." in out
    assert google.requests == []


def test_upload_without_a_sign_in_says_to_connect_and_posts_nothing(google, folder, capsys):
    code, _, err = run(capsys, "upload", folder, "--clip", 1)
    assert code == 1 and "YouTube isn't connected" in err and "clipper youtube login" in err
    assert google.videos == [] and google.uploads == {}
    assert youtube.load_record(folder, 0) is None


def test_it_does_not_touch_the_drive_sign_in(connected, capsys):
    assert oauth.default_store_path(service=oauth.YOUTUBE) != oauth.default_store_path(service=oauth.DRIVE)
    assert "YouTube is connected" in run(capsys, "status")[1]
    drive_status = oauth.status(oauth.TokenStore(oauth.default_store_path(service=oauth.DRIVE)), service=oauth.DRIVE)
    assert drive_status["connected"] is False


# --- preview posts nothing ---------------------------------------------------------------------------------------------------------


def test_preview_shows_exactly_what_would_be_sent_and_sends_nothing(connected, folder, capsys):
    code, out, _ = run(capsys, "preview", folder, "--clip", 1)
    assert code == 0
    assert "Title:       He drove straight into the ocean" in out
    assert "Who else has done this?" in out and "#gta6 #funny" in out
    assert "Tags:        gta 6 funny moments, gta6, funny" in out
    assert "Nothing was uploaded." in out
    assert connected.uploads == {} and connected.videos == [] and youtube.load_record(folder, 0) is None
    assert all("youtube" not in r["path"] for r in connected.requests)


def test_preview_works_for_a_clip_that_is_not_made_yet(connected, folder, capsys):
    code, out, _ = run(capsys, "preview", folder, "--clip", 2)
    assert code == 0 and "Title:       Second moment" in out


# --- the refusals, in the order they are checked ----------------------------------------------------------------------------------


@pytest.mark.parametrize("clip", [0, -1])
def test_clip_numbers_count_from_one(connected, folder, capsys, clip):
    code, _, err = run(capsys, "upload", folder, f"--clip={clip}")
    assert code == 1 and "--clip counts from 1" in err and connected.uploads == {}


def test_a_clip_that_is_not_made_yet_is_not_uploaded(connected, folder, capsys):
    code, _, err = run(capsys, "upload", folder, "--clip", 2)
    assert code == 1 and "Clip 2 isn't made yet" in err and "clipper process" in err
    assert connected.uploads == {}


def test_a_folder_that_is_not_a_session_is_refused_in_plain_words(connected, tmp_path, capsys):
    code, _, err = run(capsys, "upload", tmp_path / "nothing-here", "--clip", 1)
    assert code == 1 and err.startswith("error:") and connected.uploads == {}


def test_public_needs_the_confirm_flag_and_nothing_is_sent_without_it(connected, folder, capsys):
    code, _, err = run(capsys, "upload", folder, "--clip", 1, "--privacy", "public")
    assert code == 1 and "--confirm-public" in err and "private" in err
    assert connected.uploads == {} and youtube.load_record(folder, 0) is None


def test_an_unknown_privacy_is_refused_by_the_parser(connected, folder, capsys):
    with pytest.raises(SystemExit):
        cli.main(["youtube", "upload", str(folder), "--clip", "1", "--privacy", "everyone"])
    assert connected.uploads == {}
    assert "invalid choice" in capsys.readouterr().err


def test_the_confirm_flag_alone_does_not_make_anything_public(connected, folder, capsys):
    code, out, _ = run(capsys, "upload", folder, "--clip", 1, "--confirm-public")  # no --privacy: still private
    assert code == 0 and "Uploaded as private" in out
    assert connected.videos[0]["privacy"] == "private"


# --- a real upload -----------------------------------------------------------------------------------------------------------------


def test_an_upload_is_private_by_default_quiet_for_subscribers_and_leaves_a_note(connected, folder, capsys):
    code, out, err = run(capsys, "upload", folder, "--clip", 1)
    assert code == 0, err
    [video] = connected.videos
    assert video["privacy"] == "private"
    assert video["snippet"]["title"] == "He drove straight into the ocean"
    assert video["snippet"]["description"] == "Who else has done this?\n\n#gta6 #funny"
    assert video["snippet"]["tags"] == ["gta 6 funny moments", "gta6", "funny"]
    [start] = connected.calls(YOUTUBE_START, "POST")
    assert start["query"]["notifySubscribers"] == ["false"] and start["query"]["part"] == ["snippet,status"]
    record = youtube.load_record(folder, 0)
    assert record and record["privacy"] == "private" and record["url"] == f"https://www.youtube.com/watch?v={record['video_id']}"
    assert f"Uploaded as private: {record['url']}" in out
    assert record["studio_url"] in out  # a private upload tells the person where to review it
    assert "Title:       He drove straight into the ocean" in out  # what was sent is shown


def test_public_goes_up_public_when_it_is_asked_for_and_confirmed(connected, folder, capsys):
    code, out, _ = run(capsys, "upload", folder, "--clip", 1, "--privacy", "public", "--confirm-public")
    assert code == 0 and "Uploaded as public" in out and connected.videos[0]["privacy"] == "public"
    assert "Check it, and make it public" not in out  # already public: nothing left to review first


def test_subscribers_are_told_only_when_asked(connected, folder, capsys):
    run(capsys, "upload", folder, "--clip", 1, "--notify")
    [start] = connected.calls(YOUTUBE_START, "POST")
    assert start["query"]["notifySubscribers"] == ["true"]


def test_if_youtube_makes_it_private_anyway_the_note_and_the_message_say_so(connected, folder, capsys):
    connected.force_privacy = "private"
    code, out, _ = run(capsys, "upload", folder, "--clip", 1, "--privacy", "public", "--confirm-public")
    assert code == 0 and "YouTube made it private, not public." in out
    assert youtube.load_record(folder, 0)["privacy"] == "private"


def test_a_clip_already_on_the_channel_is_not_sent_again_without_again(connected, folder, capsys):
    assert run(capsys, "upload", folder, "--clip", 1)[0] == 0
    code, _, err = run(capsys, "upload", folder, "--clip", 1)
    assert code == 1 and "already uploaded" in err and "--again" in err and len(connected.videos) == 1
    code, _, _ = run(capsys, "upload", folder, "--clip", 1, "--again")
    assert code == 0 and len(connected.videos) == 2
    assert youtube.load_record(folder, 0)["video_id"] == connected.videos[1]["id"]  # the note follows the newest copy


def test_a_failed_upload_says_why_in_plain_words_and_leaves_no_note(connected, folder, capsys):
    connected.queue("start", drive_error(403, "quotaExceeded", "The request cannot be completed because you have exceeded your quota."))
    code, _, err = run(capsys, "upload", folder, "--clip", 1)
    assert code == 1 and "100 uploads a day" in err
    assert youtube.load_record(folder, 0) is None and connected.videos == []


def test_logout_forgets_only_the_youtube_sign_in(connected, folder, capsys):
    code, out, _ = run(capsys, "logout")
    assert code == 0 and "YouTube" in out
    assert oauth.status(oauth.TokenStore(oauth.default_store_path(service=oauth.YOUTUBE)), service=oauth.YOUTUBE)["connected"] is False
    assert any(r["path"] == "/revoke" for r in connected.requests)  # Google was told to forget the permission
    code, _, err = run(capsys, "upload", folder, "--clip", 1)
    assert code == 1 and "isn't connected" in err


# --- the setup check and the parser ------------------------------------------------------------------------------------------------


def test_the_setup_check_mentions_youtube_as_optional(capsys, monkeypatch):
    monkeypatch.setenv("CLIPPER_API_KEY", "test-key-abcdefgh")
    cli.main(["doctor"])
    out = capsys.readouterr().out
    assert "YouTube: not set up (optional, for publishing clips to your channel as Shorts; the README has the steps)" in out


def test_the_setup_check_says_when_youtube_is_connected(connected, capsys, monkeypatch):
    monkeypatch.setenv("CLIPPER_API_KEY", "test-key-abcdefgh")
    cli.main(["doctor"])
    assert "YouTube is connected." in capsys.readouterr().out


def test_every_youtube_action_is_known_to_the_parser():
    parser = cli.build_parser()
    for words in (["login"], ["login", "--no-browser"], ["logout"], ["status"], ["preview", "folder", "--clip", "1"], ["upload", "folder", "--clip", "1"]):
        assert parser.parse_args(["youtube", *words]).command == "youtube"
    args = parser.parse_args(["youtube", "upload", "folder", "--clip", "2"])
    assert (args.privacy, args.confirm_public, args.notify, args.again, args.clip) == ("private", False, False, False, 2)
