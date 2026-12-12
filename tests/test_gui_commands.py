import pytest

from clipper import cli
from clipper.gui import commands as c

VID = "dQw4w9WgXcQ"
CANON = f"https://www.youtube.com/watch?v={VID}"


@pytest.mark.parametrize(
    "given",
    [
        CANON,
        f"{CANON}&list=PLxyz&t=30s&index=4",  # the playlist and the time are dropped
        f"https://youtu.be/{VID}?si=abc",
        f"youtu.be/{VID}",
        f"www.youtube.com/watch?v={VID}",  # no https:// typed
        f"https://m.youtube.com/watch?v={VID}&feature=share",
        f"https://music.youtube.com/watch?v={VID}",
        f"https://www.youtube.com/live/{VID}?feature=share",
        f"https://www.youtube.com/shorts/{VID}",
        f"   {CANON}   ",
    ],
)
def test_every_normal_way_of_pasting_a_video_becomes_the_same_address(given):
    assert c.normalize_youtube_url(given) == CANON


@pytest.mark.parametrize(
    "given",
    [
        "", "   ", None, "not a link", "https://vimeo.com/123456",
        f"https://evil.example/watch?v={VID}",
        f"https://youtube.com.evil.example/watch?v={VID}",  # looks like youtube at a glance
        f"https://youtube.com@evil.example/watch?v={VID}",  # the real host is after the @
        "https://www.youtube.com/playlist?list=PL123",  # a playlist is not one video
        "https://www.youtube.com/watch?v=short",
        f"https://www.youtube.com/watch?v={VID}x",
        "https://www.youtube.com/",
        "javascript:alert(1)",
        f"ftp://www.youtube.com/watch?v={VID}",
    ],
)
def test_anything_that_is_not_one_youtube_video_is_refused_with_a_sentence(given):
    with pytest.raises(c.RequestError) as caught:
        c.normalize_youtube_url(given)
    assert caught.value.args[0].endswith(".")


DRIVE_ID = "1AbCdEfGhIjKlMnOpQrStUvWxYz"


@pytest.mark.parametrize(
    "given",
    [
        f"https://drive.google.com/file/d/{DRIVE_ID}/view?usp=sharing",
        f"https://drive.google.com/file/d/{DRIVE_ID}/view?usp=drive_link",
        f"https://drive.google.com/file/d/{DRIVE_ID}/edit",
        f"https://drive.google.com/open?id={DRIVE_ID}",
        f"https://drive.google.com/uc?id={DRIVE_ID}&export=download",
        f"drive.google.com/file/d/{DRIVE_ID}/view",  # no https:// typed
        f"   https://drive.google.com/file/d/{DRIVE_ID}/view   ",
    ],
)
def test_every_normal_way_of_sharing_a_drive_video_becomes_drive_and_its_id(given):
    assert c.normalize_source(given) == f"drive:{DRIVE_ID}"


def test_a_youtube_link_is_still_made_canonical_through_the_general_door():
    assert c.normalize_source(f"https://youtu.be/{VID}?si=abc") == CANON


@pytest.mark.parametrize(
    "given, message",
    [
        (None, "Paste a link first."),
        ("", "Paste a link first."),
        ("   ", "Paste a link first."),
        ("not a link", "doesn't look like a YouTube or Google Drive link"),
        ("https://vimeo.com/123456", "doesn't look like a YouTube or Google Drive link"),
        (f"https://drive.google.com.evil.example/file/d/{DRIVE_ID}/view", "doesn't look like a YouTube or Google Drive link"),
        (f"https://drive.google.com@evil.example/file/d/{DRIVE_ID}/view", "doesn't look like a YouTube or Google Drive link"),
        (f"https://docs.google.com/document/d/{DRIVE_ID}/edit", "doesn't look like a YouTube or Google Drive link"),  # a Google Doc is not a video
        (f"https://drive.google.com/drive/folders/{DRIVE_ID}", "folder"),
        ("https://drive.google.com/file/d/short/view", "isn't a link to one video file"),
        ("https://drive.google.com/", "isn't a link to one video file"),
        ("https://drive.google.com/open?id=", "isn't a link to one video file"),
        ("https://drive.google.com/file/d/" + "x" * 129 + "/view", "isn't a link to one video file"),
    ],
)
def test_anything_that_is_not_one_youtube_or_drive_video_is_refused_with_a_sentence(given, message):
    with pytest.raises(c.RequestError, match=message) as caught:
        c.normalize_source(given)
    assert caught.value.args[0].endswith(".")


def test_text_is_one_tidy_line_with_a_limit():
    assert c.clean_text("  a\n\tb\x00c  ", 50) == "a b c"
    assert c.clean_text("x" * 600, 500) == "x" * 500
    assert c.clean_text(None, 10) == ""


def make_session(tmp_path, sid="20261105_130426"):
    folder = tmp_path / "out" / "sessions" / sid
    folder.mkdir(parents=True)
    (folder / "session_data.json").write_text("{}", encoding="utf-8")
    return folder


def test_only_real_session_folders_can_be_named(tmp_path):
    folder = make_session(tmp_path)
    assert c.session_path(tmp_path / "out", "20261105_130426") == folder
    for bad in ("../../etc", "20261105_13042", "2026110513042x", "", None, "20261105_130426/../x", "２０２６１１０５_１３０４２６"):  # last: full-width digits
        with pytest.raises(c.RequestError):
            c.session_path(tmp_path / "out", bad)
    with pytest.raises(c.RequestError, match="can't find"):
        c.session_path(tmp_path / "out", "20261106_000000")


def test_the_run_command_is_exactly_what_a_person_would_type(tmp_path):
    out = tmp_path / "out"
    argv = c.build_command("run", {"url": CANON, "style": "drama", "top": 3, "niche": "reality tv", "direction": "skip the intro"}, out)
    assert argv == ["run", CANON, "--clips=8", "--profile=viral", f"--out={out}", "--direction=skip the intro", "--top=3",
                    "--background=blurred", "--niche=reality tv", "--export"]


def test_each_style_maps_to_a_profile_and_the_drama_rule(tmp_path):
    out = tmp_path / "out"
    assert "--drama-share=0" in c.build_command("find", {"url": CANON, "style": "wild"}, out)  # funny/wild: no drama rule
    drama = c.build_command("find", {"url": CANON, "style": "drama"}, out)
    assert "--profile=viral" in drama and not any(a.startswith("--drama-share") for a in drama)
    assert "--profile=podcast" in c.build_command("find", {"url": CANON, "style": "podcast"}, out)
    assert c.build_command("find", {"url": CANON}, out)[3] == "--profile=viral"  # the default style
    with pytest.raises(c.RequestError):
        c.build_command("find", {"url": CANON, "style": "bogus"}, out)


def test_find_looks_for_enough_candidates_to_choose_from(tmp_path):
    out = tmp_path / "out"
    assert "--clips=8" in c.build_command("find", {"url": CANON}, out)
    assert "--clips=20" in c.build_command("find", {"url": CANON, "find": 20}, out)
    assert "--clips=10" in c.build_command("run", {"url": CANON, "top": 10, "find": 2}, out)  # never fewer than it must make


def test_process_and_export_need_a_real_session(tmp_path):
    folder = make_session(tmp_path)
    out = tmp_path / "out"
    argv = c.build_command("process", {"session": "20261105_130426", "picks": [3, 1, 3], "captions": False, "hook": False, "background": "black", "export": False}, out)
    assert argv == ["process", str(folder), "--pick=1,3", "--no-captions", "--no-hook", "--background=black"]
    assert c.build_command("export", {"session": "20261105_130426"}, out) == ["export", str(folder)]
    with pytest.raises(c.RequestError):
        c.build_command("process", {"session": "20261105_999999", "picks": [1]}, out)


@pytest.mark.parametrize(
    "params",
    [
        {"url": CANON, "top": 0}, {"url": CANON, "top": 11}, {"url": CANON, "top": "x"}, {"url": CANON, "top": True}, {"url": CANON, "top": [3]},
        {"url": CANON, "find": 21}, {"url": CANON, "captions": "yes"}, {"url": CANON, "background": "red"}, {"url": CANON, "export": 1},
    ],
)
def test_out_of_range_or_wrong_type_values_are_refused(tmp_path, params):
    with pytest.raises(c.RequestError):
        c.build_command("run", params, tmp_path / "out")


@pytest.mark.parametrize("picks", [None, [], "1,2", [0], [51], ["1"], [True], [1.5], [None]])
def test_picks_must_be_a_list_of_sensible_whole_numbers(tmp_path, picks):
    make_session(tmp_path)
    with pytest.raises(c.RequestError):
        c.build_command("process", {"session": "20261105_130426", "picks": picks}, tmp_path / "out")


def test_unknown_kinds_are_refused(tmp_path):
    for kind in ("", "rm", "doctor", None, "RUN"):
        with pytest.raises(c.RequestError):
            c.build_command(kind, {}, tmp_path)


# --- where the video comes from ---------------------------------------------------------------------------


def test_the_old_url_field_still_works_and_a_source_object_wins_over_nothing(tmp_path):
    assert c.resolve_source({"url": CANON}) == CANON
    assert c.resolve_source({"source": {"type": "link", "url": f"youtu.be/{VID}"}}) == CANON
    with pytest.raises(c.RequestError, match="Paste a link first"):
        c.resolve_source({})


def test_a_drive_source_is_the_drive_id_and_nothing_else():
    assert c.resolve_source({"source": {"type": "drive", "id": DRIVE_ID}}) == f"drive:{DRIVE_ID}"


@pytest.mark.parametrize("bad", [None, "", "short", "a b" * 5, "x" * 129, "../../etc/passwd", "id;rm -rf ~", DRIVE_ID + "/", 12345678901, ["a" * 12]])
def test_a_drive_source_with_an_odd_id_is_refused(bad):
    with pytest.raises(c.RequestError, match="Google Drive video isn't valid"):
        c.resolve_source({"source": {"type": "drive", "id": bad}})


def test_an_upload_is_named_by_the_id_the_server_gave_and_never_by_a_path(tmp_path):
    video = tmp_path / "up" / "abc123" / "stream.mp4"
    seen = []

    def lookup(upload_id):
        seen.append(upload_id)
        return video if upload_id == "abc123" else None

    assert c.resolve_source({"source": {"type": "upload", "id": "abc123"}}, lookup) == str(video)
    assert seen == ["abc123"]
    # an id the server does not know, a path pretending to be an id, and "no lookup at all" are all the same refusal
    for given in ("nope", "/etc/passwd", "../x", "", None):
        with pytest.raises(c.RequestError, match="isn't on this computer any more"):
            c.resolve_source({"source": {"type": "upload", "id": given}}, lookup)
    with pytest.raises(c.RequestError, match="isn't on this computer any more"):
        c.resolve_source({"source": {"type": "upload", "id": "abc123"}})


@pytest.mark.parametrize("source", ["https://youtu.be/x", ["link"], 5, True, {"type": "ftp"}, {"type": None}, {}, {"url": CANON}])
def test_a_source_that_is_not_one_of_the_three_kinds_is_refused(source):
    with pytest.raises(c.RequestError):
        c.resolve_source({"source": source})


def test_a_link_source_runs_the_same_checks_as_a_pasted_link():
    with pytest.raises(c.RequestError, match="doesn't look like a YouTube or Google Drive link"):
        c.resolve_source({"source": {"type": "link", "url": "https://vimeo.com/1"}})
    with pytest.raises(c.RequestError, match="Paste a link first"):
        c.resolve_source({"source": {"type": "link"}})


def test_find_and_run_take_a_drive_or_upload_source_as_the_first_argument(tmp_path):
    out = tmp_path / "out"
    video = tmp_path / "up" / "abc123" / "stream.mp4"
    lookup = lambda upload_id: video if upload_id == "abc123" else None  # noqa: E731
    drive = c.build_command("find", {"source": {"type": "drive", "id": DRIVE_ID}}, out)
    assert drive[:2] == ["find", f"drive:{DRIVE_ID}"]
    upload = c.build_command("run", {"source": {"type": "upload", "id": "abc123"}, "style": "wild", "top": 2}, out, lookup)
    assert upload[:2] == ["run", str(video)] and "--drama-share=0" in upload and "--top=2" in upload
    with pytest.raises(c.RequestError, match="isn't on this computer any more"):
        c.build_command("find", {"source": {"type": "upload", "id": "abc123"}}, out)  # no lookup given to the builder


def test_process_and_export_never_look_at_a_source(tmp_path):
    make_session(tmp_path)
    out = tmp_path / "out"
    # the session already holds its video, so a stray source in the request changes nothing and is not even read
    argv = c.build_command("process", {"session": "20261105_130426", "picks": [1], "source": {"type": "bogus"}}, out)
    assert argv[0] == "process" and "bogus" not in " ".join(argv)


# --- the contract with the real command line ------------------------------------------------------------


def parse(argv):
    return cli.build_parser().parse_args(argv)


def test_the_real_parser_reads_a_run_command_as_intended(tmp_path):
    args = parse(c.build_command("run", {"url": CANON, "style": "wild", "top": 4, "niche": "gta 6", "direction": "only the crashes",
                                        "captions": False, "hook": False, "background": "black"}, tmp_path / "out"))
    assert (args.command, args.url, args.top, args.profile, args.drama_share) == ("run", CANON, 4, "viral", "0")
    assert (args.niche, args.direction, args.background) == ("gta 6", "only the crashes", "black")
    assert args.no_captions and args.no_hook and args.export and args.clips == 8 and args.out == str(tmp_path / "out")


def test_the_real_parser_reads_find_process_and_export_as_intended(tmp_path):
    folder = make_session(tmp_path)
    out = tmp_path / "out"
    found = parse(c.build_command("find", {"url": CANON, "style": "podcast", "find": 12}, out))
    assert (found.command, found.profile, found.clips) == ("find", "podcast", 12) and found.drama_share is None
    made = parse(c.build_command("process", {"session": "20261105_130426", "picks": [2, 4]}, out))
    assert (made.command, made.session_dir, made.pick, made.top, made.export) == ("process", str(folder), "2,4", None, True)
    assert parse(c.build_command("export", {"session": "20261105_130426"}, out)).session_dir == str(folder)


@pytest.mark.parametrize("text", ["--help", "-h", "--top=99", "; rm -rf ~", "$(whoami)", "`id`", "'quoted'", '"double"'])
def test_odd_text_stays_text_and_never_becomes_an_option_or_a_command(tmp_path, text):
    argv = c.build_command("run", {"url": CANON, "direction": text, "niche": text}, tmp_path / "out")
    args = parse(argv)  # parse_args would exit on a real --help, or choke on a stray option
    assert args.direction == text and args.niche == text and args.top == 3
    assert not any(a.startswith(("--help", "-h")) for a in argv if not a.startswith("--direction=") and not a.startswith("--niche="))



def test_the_real_parser_reads_a_drive_or_upload_source_as_the_video_to_clip(tmp_path):
    video = tmp_path / "up" / "abc123" / "my stream (final).mp4"
    lookup = lambda upload_id: video  # noqa: E731
    drive = parse(c.build_command("find", {"source": {"type": "drive", "id": DRIVE_ID}, "find": 5}, tmp_path / "out"))
    assert (drive.command, drive.url, drive.clips) == ("find", f"drive:{DRIVE_ID}", 5)
    upload = parse(c.build_command("run", {"source": {"type": "upload", "id": "abc123"}, "top": 2}, tmp_path / "out", lookup))
    assert (upload.command, upload.url, upload.top) == ("run", str(video), 2)  # spaces and brackets in the name stay one argument


def test_a_file_name_that_looks_like_an_option_cannot_become_one(tmp_path):
    # the server chooses the folder, so the path starts with the data directory; this is the belt to that pair of braces
    video = tmp_path / "-rf" / "--help.mp4"
    argv = c.build_command("find", {"source": {"type": "upload", "id": "abc123"}}, tmp_path / "out", lambda upload_id: video)
    assert argv[1] == str(video) and argv[1].startswith("/")
    assert parse(argv).url == str(video)


# --- sending a clip to YouTube -------------------------------------------------------------------------------------------------------


def test_the_youtube_command_is_private_and_asks_for_nothing_more_by_default(tmp_path):
    folder = make_session(tmp_path)
    argv = c.build_command("youtube", {"session": "20261105_130426", "clip": 2}, tmp_path / "out")
    assert argv == ["youtube", "upload", str(folder), "--clip=2", "--privacy=private"]
    args = parse(argv)
    assert (args.command, args.youtube_action, args.session_dir, args.clip) == ("youtube", "upload", str(folder), 2)
    assert (args.privacy, args.confirm_public, args.notify, args.again) == ("private", False, False, False)


def test_public_is_only_built_when_the_page_says_the_person_confirmed_it(tmp_path):
    make_session(tmp_path)
    ask = {"session": "20261105_130426", "clip": 1, "privacy": "public"}
    for confirm in (None, False, "true", "yes", 1, 0, [], {}, "True"):
        with pytest.raises(c.RequestError, match="needs your confirmation"):
            c.build_command("youtube", {**ask, "confirm_public": confirm}, tmp_path / "out")
    with pytest.raises(c.RequestError, match="needs your confirmation"):
        c.build_command("youtube", ask, tmp_path / "out")
    args = parse(c.build_command("youtube", {**ask, "confirm_public": True}, tmp_path / "out"))
    assert (args.privacy, args.confirm_public) == ("public", True)


def test_confirming_does_not_change_a_private_or_unlisted_upload(tmp_path):
    make_session(tmp_path)
    for privacy in ("private", "unlisted"):
        argv = c.build_command("youtube", {"session": "20261105_130426", "clip": 1, "privacy": privacy, "confirm_public": True}, tmp_path / "out")
        assert f"--privacy={privacy}" in argv and "--confirm-public" not in argv


def test_a_second_copy_is_only_asked_for_with_again_true(tmp_path):
    make_session(tmp_path)
    base = {"session": "20261105_130426", "clip": 1}
    assert "--again" not in c.build_command("youtube", base, tmp_path / "out")
    assert "--again" in c.build_command("youtube", {**base, "again": True}, tmp_path / "out")
    assert parse(c.build_command("youtube", {**base, "again": True}, tmp_path / "out")).again is True


@pytest.mark.parametrize(
    "params",
    [{}, {"clip": 0}, {"clip": -1}, {"clip": "x"}, {"clip": 1.5}, {"clip": 100000}, {"clip": 1, "privacy": "everyone"}, {"clip": 1, "privacy": ""}, {"clip": 1, "privacy": ["public"]},
     {"clip": 1, "privacy": "--help"}, {"clip": 1, "privacy": "private --confirm-public"}],
)
def test_a_youtube_job_with_odd_values_is_refused_before_it_is_built(tmp_path, params):
    make_session(tmp_path)
    try:
        argv = c.build_command("youtube", {"session": "20261105_130426", **params}, tmp_path / "out")
    except c.RequestError:
        return
    # a few odd values are harmless once tidied (an empty privacy means the default): they still have to read back as private and one clip
    args = parse(argv)
    assert args.privacy == "private" and args.clip >= 1 and "--confirm-public" not in argv


def test_a_youtube_job_names_a_session_that_exists_and_nothing_else(tmp_path):
    make_session(tmp_path)
    for bad in ("../../etc", "", None, "20261105_130426/../x", "20261106_000000"):
        with pytest.raises(c.RequestError):
            c.build_command("youtube", {"session": bad, "clip": 1}, tmp_path / "out")
    # nothing in the request can name a file: the clip is a number inside that session
    argv = c.build_command("youtube", {"session": "20261105_130426", "clip": 1, "file": "/etc/passwd", "path": "../x", "video": "/tmp/a.mp4"}, tmp_path / "out")
    assert "/etc/passwd" not in " ".join(argv) and "../x" not in " ".join(argv) and "/tmp/a.mp4" not in " ".join(argv)
