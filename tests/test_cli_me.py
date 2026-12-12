"""`clipper me` and `clipper plan`: the profile from the command line, and the profile steering a run."""

import json
import os
from pathlib import Path

import pytest

from clipper import cli, creator, niches

from test_cli_delivery import _ai_env, _session  # noqa: F401 (helpers)

REPLY = {
    "title": "She did what",
    "captions": [
        {"style": "tease", "text": "Wait for the glitch"},
        {"style": "question", "text": "Would you have survived?"},
        {"style": "hot take", "text": "This is the funniest bug of the year"},
    ],
    "hashtags": ["gta6", "glitch", "fyp", "gaming", "foryou", "unrelated", "politics"],
    "keywords": ["gta 6 glitch"],
    "pinned_comment": "Full stream on my channel if you want the rest",
}


def me(*args):
    return cli.main(["me", *args])


def test_me_with_nothing_saved_says_so_and_how_to_start(capsys):
    assert me() == 0
    out = capsys.readouterr().out
    assert "Nothing saved yet" in out and "clipper me --niches" in out
    assert "Niches:         none chosen" in out


def test_me_list_shows_every_niche_under_its_group(capsys):
    assert me("--list") == 0
    out = capsys.readouterr().out
    for n in niches.PACKS:
        assert n.id in out and n.label in out
    assert out.index("Gaming") < out.index("gaming-funny") < out.index("Live and talk")


def test_me_saves_what_it_is_given_and_shows_it_back(capsys):
    code = me("--niches", "gaming-funny", "--topics", "GTA 6, Fortnite", "--country", "United States", "--brand-tag", "#MyStream",
              "--hashtags", "5", "--cta", "Full stream on my channel", "--platforms", "tiktok,shorts", "--voice", "dry", "--avoid", "politics",
              "--posts-per-week", "9", "--about", "GTA 6 chaos")
    out = capsys.readouterr().out
    assert code == 0 and "Saved to" in out and str(Path(os.environ["CLIPPER_DATA_DIR"]) / "creator.json") in out
    assert "Gaming: funny and wild moments [gaming-funny]" in out and "GTA 6, Fortnite" in out
    assert "TikTok, YouTube Shorts" in out and "5, plus your own #mystream" in out and "Posts per week: 9" in out
    saved = creator.load()
    assert saved.niches == ("gaming-funny",) and saved.topics == ("GTA 6", "Fortnite") and saved.avoid == ("politics",)


def test_a_second_call_changes_only_what_it_names(capsys):
    me("--niches", "music", "--brand-tag", "me", "--topics", "guitar")
    capsys.readouterr()
    assert me("--hashtags", "3") == 0
    saved = creator.load()
    assert saved.hashtags == 3 and saved.niches == ("music",) and saved.brand_tag == "me" and saved.topics == ("guitar",)


def test_about_alone_picks_the_niche_it_matches_and_shows_which(capsys):
    assert me("--about", "valorant ranked clutch plays") == 0
    out = capsys.readouterr().out
    assert creator.load().niches == ("gaming-competitive",)
    assert "[gaming-competitive]" in out


def test_about_alone_does_not_overwrite_niches_already_chosen(capsys):
    me("--niches", "cooking")
    me("--about", "valorant ranked clutch plays")
    assert creator.load().niches == ("cooking",)


def test_about_a_niche_with_no_pack_still_saves_and_picks_nothing(capsys):
    assert me("--about", "knitting") == 0
    assert creator.load().niches == () and creator.load().about == "knitting"


@pytest.mark.parametrize(
    "args,fragment",
    [
        (["--niches", "nope"], "I don't know the niche 'nope'"),
        (["--hashtags", "9"], "from 3 to 5"),
        (["--hashtags", "lots"], "from 3 to 5"),
        (["--platforms", "myspace"], "TikTok, Instagram Reels and YouTube Shorts"),
        (["--brand-tag", "no good!"], "letters, numbers and underscores"),
        (["--posts-per-week", "0"], "from 1 to 21"),
        (["--niches", "music,sports,cooking,podcast"], "at most 3"),
    ],
)
def test_a_bad_value_is_one_clear_error_and_nothing_is_saved(args, fragment, capsys):
    assert me(*args) == 1
    err = capsys.readouterr().err
    assert err.startswith("error: ") and fragment in err and "Traceback" not in err
    assert not creator.path().exists()


def test_a_folder_that_cannot_be_written_is_an_error_line_not_a_traceback(monkeypatch, capsys):
    def boom(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(creator, "save", boom)
    assert me("--niches", "music") == 1
    err = capsys.readouterr().err
    assert "could not save" in err and "Permission denied" in err


def test_clear_forgets_the_profile_and_says_when_there_was_none(capsys):
    me("--niches", "music")
    capsys.readouterr()
    assert me("--clear") == 0 and "Forgot everything saved." in capsys.readouterr().out
    assert not creator.path().exists()
    assert me("--clear") == 0 and "Nothing was saved." in capsys.readouterr().out


def test_plan_prints_the_plan_for_the_saved_profile(capsys):
    me("--niches", "gaming-funny", "--brand-tag", "MyStream", "--platforms", "tiktok")
    capsys.readouterr()
    assert cli.main(["plan"]) == 0
    out = capsys.readouterr().out
    assert "Your plan: Gaming: funny and wild moments" in out
    assert "WHAT TO CLIP" in out and "HOW SURE IS THIS" in out and "newsroom.tiktok.com" in out
    assert "#mystream" in out


def test_plan_with_no_profile_prints_the_general_plan(capsys):
    assert cli.main(["plan"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Your plan\n") and "No niche chosen yet" in out


# -- the profile steering a run ---------------------------------------------------------------------------------


def test_the_niche_and_country_come_from_the_flag_then_the_setting_then_the_profile():
    me_ = creator.clean({"niches": ["gaming-funny"], "topics": "GTA 6, Fortnite", "region": "Canada"})
    assert cli.resolve_niche(None, {}, me_) == "GTA 6, Fortnite"
    assert cli.resolve_niche(None, {"CLIPPER_NICHE": "from env"}, me_) == "from env"
    assert cli.resolve_niche("flag", {"CLIPPER_NICHE": "from env"}, me_) == "flag"
    assert cli.resolve_niche(None, {}, creator.clean({})) is None
    assert cli.resolve_region(None, {}, me_) == "Canada"
    assert cli.resolve_region(None, {"CLIPPER_REGION": "UK"}, me_) == "UK"
    assert cli.resolve_region("US", {"CLIPPER_REGION": "UK"}, me_) == "US"
    assert cli.resolve_region(None, {}, None) is None


def test_captions_for_a_saved_profile_use_their_tag_their_voice_and_at_most_the_number_of_hashtags_they_chose(tmp_path, fake_llm, monkeypatch, capsys):
    _ai_env(monkeypatch, fake_llm)
    fake_llm.reply = json.dumps(REPLY)
    session = _session(tmp_path)
    assert me("--niches", "gaming-funny", "--brand-tag", "MyStream", "--voice", "dry and a little unhinged", "--avoid", "politics",
              "--cta", "Full stream on my channel", "--hashtags", "4") == 0
    capsys.readouterr()

    assert cli.main(["social", str(session), "--top", "1"]) == 0
    prompt = fake_llm.requests[0]["body"]["messages"][-1]["content"]
    assert "dry and a little unhinged" in prompt and "Full stream on my channel" in prompt
    assert "#politics" in prompt or "politics" in prompt  # told what never to use

    copy = json.loads((session / "social" / "clip_000.json").read_text(encoding="utf-8"))
    tags = copy["hashtags"]
    assert len(tags) == 4 and tags[0] == "mystream"  # their own tag first, and counted
    assert not {"fyp", "foryou", "politics"} & set(tags)  # filler and anything they said to avoid are gone
    assert copy["hashtag_roles"]["mystream"] == "brand"
    assert "niche" in copy["hashtag_roles"].values()  # a broad tag for the niche is always there


def test_without_a_profile_captions_still_get_fewer_tags_than_before(tmp_path, fake_llm, monkeypatch, capsys):
    _ai_env(monkeypatch, fake_llm)
    fake_llm.reply = json.dumps(REPLY)
    session = _session(tmp_path)
    assert cli.main(["social", str(session), "--top", "1"]) == 0
    copy = json.loads((session / "social" / "clip_000.json").read_text(encoding="utf-8"))
    assert len(copy["hashtags"]) == 4 and "fyp" not in copy["hashtags"]


def test_a_flag_beats_the_profile_for_one_run(tmp_path, fake_llm, monkeypatch, capsys):
    _ai_env(monkeypatch, fake_llm)
    fake_llm.reply = json.dumps(REPLY)
    session = _session(tmp_path)
    me("--about", "GTA 6 chaos", "--niches", "gaming-funny")
    capsys.readouterr()
    assert cli.main(["social", str(session), "--top", "1", "--niche", "reality tv drama"]) == 0
    prompt = fake_llm.requests[0]["body"]["messages"][-1]["content"]
    assert "Account niche: reality tv drama" in prompt and "GTA 6 chaos" not in prompt
