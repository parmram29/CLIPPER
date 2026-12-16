"""The saved profile of the person using CLIPPER: cleaning what they type, the file, and what the rest of CLIPPER asks of it."""

import json
import os
import stat

import pytest

from clipper import creator, niches


def good(**more):
    base = {
        "niches": ["gaming-funny"], "about": "GTA 6, funny and chaotic", "topics": "GTA 6, Fortnite", "region": "United States",
        "platforms": ["tiktok", "shorts"], "hashtags": 4, "brand_tag": "#MyStream", "voice": "dry and a little unhinged",
        "avoid": "politics, #Spoilers", "call_to_action": "Full stream on my channel", "posts_per_week": 7,
    }
    base.update(more)
    return base


# -- cleaning ------------------------------------------------------------------------------------------------


def test_good_input_is_cleaned_and_normalised():
    c = creator.clean(good())
    assert c.niches == ("gaming-funny",)
    assert c.topics == ("GTA 6", "Fortnite")
    assert c.platforms == ("tiktok", "shorts")
    assert c.brand_tag == "mystream"  # no #, lower case
    assert c.avoid == ("politics", "spoilers")  # tags lose their # and are lower case
    assert c.hashtags == 4 and c.posts_per_week == 7 and c.saved is True
    assert c.region == "United States"


def test_an_empty_form_gives_the_defaults_and_counts_as_saved():
    c = creator.clean({})
    assert c.is_empty() and c.saved
    assert c.platforms == creator.DEFAULT_PLATFORMS
    assert (c.hashtags, c.posts_per_week) == (creator.DEFAULT_HASHTAGS, creator.DEFAULT_POSTS_PER_WEEK)
    assert creator.Creator().saved is False


def test_whitespace_and_control_characters_are_flattened():
    c = creator.clean({"about": "  GTA\u0000 6 \n\n   chaos\t"})
    assert c.about == "GTA 6 chaos"


@pytest.mark.parametrize(
    "raw,fragment",
    [
        ({"niches": ["nope"]}, "don't know the niche"),
        ({"niches": ["gaming-funny", "gaming-competitive", "gaming-story", "podcast"]}, "at most 3"),
        ({"niches": 5}, "must be a list"),
        ({"niches": [123]}, "list of names"),
        ({"platforms": ["myspace"]}, "TikTok, Instagram Reels and YouTube Shorts"),
        ({"platforms": []}, "at least one"),
        ({"platforms": 3}, "must be a list"),
        ({"hashtags": 2}, "from 3 to 5"),
        ({"hashtags": 6}, "from 3 to 5"),
        ({"hashtags": "many"}, "from 3 to 5"),
        ({"hashtags": True}, "from 3 to 5"),
        ({"hashtags": "²"}, "from 3 to 5"),  # a superscript digit: str.isdigit() is True, int() refuses it
        ({"hashtags": "9" * 5000}, "from 3 to 5"),  # int() on a very long string raises in Python 3.11+
        ({"posts_per_week": 0}, "from 1 to 21"),
        ({"posts_per_week": 22}, "from 1 to 21"),
        ({"about": "x" * (creator.ABOUT_CHARS + 1)}, "too long"),
        ({"voice": "x" * (creator.VOICE_CHARS + 1)}, "too long"),
        ({"about": 5}, "must be text"),
        ({"topics": [f"t{i}" for i in range(creator.MAX_TOPICS + 1)]}, "at most"),
        ({"topics": ["x" * (creator.TOPIC_CHARS + 1)]}, "too long"),
        ({"avoid": [f"w{i}" for i in range(creator.MAX_AVOID + 1)]}, "at most"),
        ({"brand_tag": "my stream!"}, "letters, numbers and underscores"),
        ({"brand_tag": "x" * 31}, "letters, numbers and underscores"),
        ({"surprise": 1}, "don't know the setting"),
        ({"saved": True}, "don't know the setting"),
    ],
)
def test_strict_cleaning_refuses_with_a_sentence_a_person_can_read(raw, fragment):
    with pytest.raises(creator.CreatorError) as caught:
        creator.clean(raw)
    assert fragment in str(caught.value)
    assert not str(caught.value).startswith("Traceback")


def test_refusals_are_value_errors_so_the_command_line_prints_them_as_errors():
    assert issubclass(creator.CreatorError, ValueError)


def test_not_strict_drops_what_is_bad_and_keeps_the_rest():
    c = creator.clean(
        {"niches": ["nope", "music", 5], "hashtags": 99, "platforms": ["myspace", "reels"], "brand_tag": "no good!", "about": 5,
         "topics": ["a", 3, "b"], "surprise": True},
        strict=False,
    )
    assert c.niches == ("music",)
    assert c.hashtags == creator.DEFAULT_HASHTAGS
    assert c.platforms == ("reels",)
    assert c.brand_tag == "" and c.about == ""
    assert c.topics == ("a", "b")


def test_not_strict_cuts_what_is_too_long_instead_of_refusing():
    c = creator.clean({"about": "x" * 500, "niches": ["music", "sports", "cooking", "podcast"]}, strict=False)
    assert len(c.about) == creator.ABOUT_CHARS
    assert len(c.niches) == niches.MAX_NICHES


def test_a_junk_document_is_the_same_as_an_empty_one():
    assert creator.clean(None, strict=False).is_empty()
    assert creator.clean([1, 2, 3], strict=False).is_empty()  # type: ignore[arg-type]
    assert creator.clean("text", strict=False).is_empty()  # type: ignore[arg-type]


def test_topics_are_deduplicated_ignoring_case_and_ordered():
    c = creator.clean({"topics": "GTA 6, gta 6; Fortnite\nfortnite"})
    assert c.topics == ("GTA 6", "Fortnite")


def test_hashtag_count_may_arrive_as_a_string_from_a_form():
    assert creator.clean({"hashtags": " 5 "}).hashtags == 5
    assert creator.clean({"hashtags": ""}).hashtags == creator.DEFAULT_HASHTAGS


# -- what the rest of CLIPPER asks of it ----------------------------------------------------------------------


def test_the_search_text_prefers_their_words_then_topics_then_the_pack():
    assert creator.clean(good()).search_text() == "GTA 6, funny and chaotic"
    assert creator.clean(good(about="")).search_text() == "GTA 6, Fortnite"
    assert creator.clean({"niches": ["cooking"]}).search_text() == niches.get("cooking").seeds[0]
    assert creator.clean({}).search_text() == ""


def test_the_niche_text_for_the_caption_prompt():
    assert creator.clean(good()).niche_text() == "GTA 6, funny and chaotic"
    assert creator.clean({"niches": ["music", "sports"]}).niche_text() == f"{niches.get('music').label} / {niches.get('sports').label}"


def test_the_direction_is_offered_text_built_from_the_chosen_packs_and_capped():
    text = creator.clean({"niches": ["gaming-funny", "gaming-competitive", "gaming-story"]}).direction_text()
    assert text.startswith("Prefer these kinds of moments: ") and text.endswith(".")
    assert len(text) <= 500
    assert niches.get("gaming-funny").moments[0] in text
    assert creator.clean({}).direction_text() == ""


def test_news_category_style_and_broad_tags_follow_the_first_pack():
    c = creator.clean({"niches": ["sports", "music"]})
    assert c.news_category() == "sports" and c.suggested_style() == "wild"
    assert c.broad_tags()[0] == niches.get("sports").tags[0]
    assert len(set(c.broad_tags())) == len(c.broad_tags())
    none = creator.clean({})
    assert none.news_category() is None and none.suggested_style() is None and none.broad_tags() == ()


def test_is_empty_ignores_the_defaults():
    assert creator.clean({"hashtags": 5, "posts_per_week": 3, "platforms": ["reels"]}).is_empty()
    for key, value in (("about", "x"), ("topics", "a"), ("brand_tag", "me"), ("voice", "v"), ("avoid", "w"), ("call_to_action", "c"),
                       ("region", "uk"), ("niches", ["music"])):
        assert not creator.clean({key: value}).is_empty(), key


# -- the file ---------------------------------------------------------------------------------------------------


def test_a_profile_survives_a_round_trip(tmp_path):
    env = {"CLIPPER_DATA_DIR": str(tmp_path)}
    wrote = creator.save(creator.clean(good()), env)
    assert wrote == tmp_path / "creator.json"
    again = creator.load(env)
    assert again == creator.clean(good())
    assert again.saved is True


def test_nothing_saved_loads_as_an_empty_unsaved_profile(tmp_path):
    c = creator.load({"CLIPPER_DATA_DIR": str(tmp_path)})
    assert c.is_empty() and c.saved is False


@pytest.mark.parametrize("content", ["", "not json", "[1, 2]", "null", '{"niches": "nope", "hashtags": "x"}', "��"])
def test_a_damaged_file_never_raises_and_loads_what_it_can(tmp_path, content):
    (tmp_path / "creator.json").write_text(content, encoding="utf-8")
    c = creator.load({"CLIPPER_DATA_DIR": str(tmp_path)})
    assert c.niches == () and c.hashtags == creator.DEFAULT_HASHTAGS


def test_a_binary_file_never_raises(tmp_path):
    (tmp_path / "creator.json").write_bytes(b"\xff\xfe\x00\x01 not text")
    assert creator.load({"CLIPPER_DATA_DIR": str(tmp_path)}).is_empty()


def test_a_hand_edit_with_one_bad_value_keeps_the_good_ones(tmp_path):
    (tmp_path / "creator.json").write_text(json.dumps({"niches": ["music"], "hashtags": 99, "brand_tag": "me"}), encoding="utf-8")
    c = creator.load({"CLIPPER_DATA_DIR": str(tmp_path)})
    assert c.niches == ("music",) and c.brand_tag == "me" and c.hashtags == creator.DEFAULT_HASHTAGS


def test_saving_writes_whole_files_only_and_leaves_no_temporary_behind(tmp_path):
    env = {"CLIPPER_DATA_DIR": str(tmp_path / "data")}
    creator.save(creator.clean(good()), env)
    creator.save(creator.clean(good(about="second")), env)
    names = sorted(p.name for p in (tmp_path / "data").iterdir())
    assert names == ["creator.json"]
    assert json.loads((tmp_path / "data" / "creator.json").read_text(encoding="utf-8"))["about"] == "second"


def test_the_saved_file_holds_no_secrets_and_is_private_to_the_owner(tmp_path):
    env = {"CLIPPER_DATA_DIR": str(tmp_path)}
    target = creator.save(creator.clean(good()), env)
    assert set(json.loads(target.read_text(encoding="utf-8"))) == set(creator.clean({}).as_dict())
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) & 0o077 == 0


def test_a_failed_save_leaves_the_old_file_and_no_temporary(tmp_path, monkeypatch):
    env = {"CLIPPER_DATA_DIR": str(tmp_path)}
    creator.save(creator.clean(good(about="first")), env)

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(creator.os, "replace", boom)
    with pytest.raises(OSError):
        creator.save(creator.clean(good(about="second")), env)
    assert json.loads((tmp_path / "creator.json").read_text(encoding="utf-8"))["about"] == "first"
    assert [p.name for p in tmp_path.iterdir()] == ["creator.json"]


def test_a_relative_data_folder_is_relative_to_the_base_when_one_is_given(tmp_path):
    assert creator.path({}, tmp_path) == tmp_path / ".clipper" / "creator.json"
    assert creator.path({"CLIPPER_DATA_DIR": "mine"}, tmp_path) == tmp_path / "mine" / "creator.json"
    assert creator.path({"CLIPPER_DATA_DIR": str(tmp_path / "abs")}, "/elsewhere") == tmp_path / "abs" / "creator.json"
    creator.save(creator.clean(good()), {}, tmp_path)
    assert creator.load({}, tmp_path).niches == ("gaming-funny",)


def test_forget_deletes_the_file_and_is_fine_when_there_is_none(tmp_path):
    env = {"CLIPPER_DATA_DIR": str(tmp_path)}
    assert creator.forget(env) is False
    creator.save(creator.clean(good()), env)
    assert creator.forget(env) is True
    assert not (tmp_path / "creator.json").exists()
    assert creator.load(env).saved is False
