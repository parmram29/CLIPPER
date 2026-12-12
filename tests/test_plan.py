"""The plan: built from the profile with no network and no AI, honest about what it knows."""

import json
import re
from urllib.parse import urlparse

import pytest

from clipper import creator, plan

SECTION_IDS = ["setup", "clip", "post", "week", "careful"]


def build(**fields):
    return plan.build(creator.clean(fields))


def every_item(p):
    return [i for s in p.sections for i in s.items]


def test_a_plan_with_no_profile_is_the_general_one_and_says_so():
    p = plan.build(None)
    assert p.headline == "Your plan"
    assert [s.id for s in p.sections] == SECTION_IDS
    setup = " ".join(i.text for i in p.sections[0].items)
    assert "No niche chosen yet" in setup
    assert "No country is set" in setup and "United States" in setup
    assert plan.build(creator.Creator()) == p


def test_the_plan_is_the_same_every_time_for_the_same_person():
    fields = dict(niches=["gaming-funny"], topics="GTA 6", platforms=["tiktok", "reels"])
    assert build(**fields) == build(**fields)
    assert json.dumps(build(**fields).as_dict(), sort_keys=True) == json.dumps(build(**fields).as_dict(), sort_keys=True)


def test_it_is_specific_to_the_person():
    p = build(
        niches=["gaming-funny", "gaming-competitive"], topics="GTA 6, Fortnite", region="United Kingdom", platforms=["tiktok", "shorts"],
        hashtags=5, brand_tag="MyStream", call_to_action="Full stream on my channel", posts_per_week=9,
    )
    assert p.headline == "Your plan: Gaming: funny and wild moments / Gaming: competitive plays"
    text = " ".join(i.text for i in every_item(p))
    assert "GTA 6, Fortnite" in text
    assert "United Kingdom" in text and "No country is set" not in text
    assert "TikTok and YouTube Shorts" in text
    assert "5 hashtags" in text and "#MyStream".lower() in text.lower()
    assert "Full stream on my channel" in text
    assert "about 9 clips a week on each of your 2 platforms" in text
    assert "a sudden fail, glitch" in text.lower()  # a moment from the first pack
    assert "a clutch" in text.lower()  # a moment from the second pack


def test_a_person_with_their_own_words_but_no_pack_is_told_the_truth():
    p = build(about="medieval armour restoration")
    setup = p.sections[0].items[0].text
    assert "No ready-made niche matches it yet" in setup and "medieval armour restoration" in setup
    clip_section = p.sections[1]
    assert "Pick a niche above" in clip_section.intro
    assert len(clip_section.items) == 3  # the general moments


def test_every_line_says_how_sure_it_is():
    for item in every_item(build(niches=["music"], platforms=["tiktok", "reels", "shorts"])):
        assert item.basis in plan.BASES
        assert item.as_dict()["basis_label"] == plan.BASES[item.basis]


def test_only_a_platform_line_cites_a_platform_page_and_each_one_does():
    p = build(platforms=["tiktok", "reels", "shorts"])
    platform_lines = [i for i in every_item(p) if i.basis == "platform"]
    assert [i.source for i in platform_lines] == ["tiktok", "instagram", "youtube"]
    for item in every_item(p):
        assert bool(item.source) == (item.basis == "platform"), item.text
        if item.source:
            data = item.as_dict()
            assert data["url"] == plan.SOURCES[item.source]["url"] and data["source"] == plan.SOURCES[item.source]["name"]


def test_platform_lines_exist_only_for_the_places_the_person_posts_to():
    only_tiktok = [i.source for i in every_item(build(platforms=["tiktok"])) if i.basis == "platform"]
    assert only_tiktok == ["tiktok"]
    reels_and_shorts = [i.source for i in every_item(build(platforms=["reels", "shorts"])) if i.basis == "platform"]
    assert reels_and_shorts == ["instagram", "youtube"]


def test_the_sources_are_real_pages_on_the_platforms_own_domains_chosen_ones_first():
    hosts = {"tiktok": "newsroom.tiktok.com", "instagram": "creators.instagram.com", "youtube": "support.google.com"}
    for key, source in plan.SOURCES.items():
        url = urlparse(source["url"])
        assert url.scheme == "https" and url.netloc == hosts[key]
    p = build(platforms=["shorts"])
    assert [s["url"] for s in p.sources][0] == plan.SOURCES["youtube"]["url"]
    assert {s["url"] for s in p.sources} == {s["url"] for s in plan.SOURCES.values()}
    for s in p.sources:
        assert s["checked"] == plan.CHECKED_ON and s["says"]


def test_the_note_says_the_pages_could_not_be_opened_and_nothing_is_quoted():
    note = plan.build(None).note
    assert "could not open those pages" in note
    assert "quotes no wording" in note
    assert "nobody outside the platforms" in note.lower()
    assert plan.CHECKED_ON in note
    assert "published an ideal number" in note or "no platform publishes an ideal number" in note


def test_the_tiktok_line_says_what_the_newsroom_said_and_no_more():
    line = next(i for i in every_item(build(platforms=["tiktok"])) if i.basis == "platform")
    assert "work like any other hashtag" in line.text
    assert "more hashtags do not guarantee more reach" in line.text
    # An earlier draft said TikTok "advises against" these tags. That was stronger than what the page says.
    assert "advises against" not in line.text and "don't help" not in line.text and "do not help" not in line.text


def test_nothing_in_the_plan_promises_reach_or_claims_to_know_a_feed():
    # "do not guarantee more reach" is the platform's own caution and is fine; a promise is not.
    banned = ("guaranteed", "guarantees", "go viral", "goes viral", "will blow up", "the algorithm rewards", "the algorithm favors", "the algorithm favours",
              "the algorithm loves", "boost your reach", "10x", "secret")
    for p in (plan.build(None), build(niches=["gaming-funny", "music", "sports"], platforms=["tiktok", "reels", "shorts"])):
        text = " ".join([p.headline, p.note, *(i.text for i in every_item(p)), *(s.intro for s in p.sections)]).lower()
        for phrase in banned:
            assert phrase not in text, phrase


def test_numbers_that_are_a_choice_are_labelled_as_a_choice():
    p = build(hashtags=4, posts_per_week=5)
    for item in every_item(p):
        if re.search(r"\b(4 hashtags|use 4|about 5 clips)\b", item.text):
            assert item.basis == "default", item.text


def test_the_method_lines_tell_the_person_how_to_find_out_for_themselves():
    methods = [i.text for i in every_item(build()) if i.basis == "method"]
    assert any("analytics" in m for m in methods)
    assert any("one thing at a time" in m.lower() for m in methods)
    assert any("one clip proves nothing" in m.lower() for m in methods)


def test_a_call_to_action_is_offered_when_there_is_none_and_used_when_there_is():
    without = " ".join(i.text for i in every_item(build()))
    assert "Add a call to action" in without
    with_cta = " ".join(i.text for i in every_item(build(call_to_action="Link in bio")))
    assert "Link in bio" in with_cta and "Add a call to action" not in with_cta


def test_the_careful_section_carries_the_niche_warnings_and_a_not_legal_advice_note():
    p = build(niches=["music"])
    careful = next(s for s in p.sections if s.id == "careful")
    text = " ".join(i.text for i in careful.items)
    assert "other artists" in text  # the music pack's own warning
    assert "not legal advice" in text
    default_text = " ".join(i.text for i in next(s for s in plan.build(None).sections if s.id == "careful").items)
    assert "Songs playing in the background" in default_text


def test_the_hashtag_line_matches_what_the_caption_writer_really_does():
    # The plan promises: generic tags are dropped, and words to avoid are dropped. social.py is where that happens.
    from clipper import social

    text = " ".join(i.text for i in every_item(build()))
    assert "fyp-style tags" in text
    tags, _ = social.choose_hashtags(["fyp", "foryou", "ForYouPage", "gaming", "politics"], count=4, avoid=["#Politics"])
    assert tags == ["gaming"]


def test_as_dict_is_plain_json_with_the_date_it_was_checked():
    data = build(niches=["cooking"], platforms=["reels"]).as_dict()
    assert json.loads(json.dumps(data)) == data
    assert data["checked_on"] == plan.CHECKED_ON
    assert [s["id"] for s in data["sections"]] == SECTION_IDS
    for section in data["sections"]:
        assert section["items"], section["id"]
        for item in section["items"]:
            assert set(item) >= {"text", "basis", "basis_label"}


def test_as_text_is_readable_in_a_terminal_and_keeps_the_links():
    text = build(niches=["sports"], platforms=["tiktok", "shorts"]).as_text()
    for heading in ("YOUR SETUP", "WHAT TO CLIP", "WRITING EACH POST", "YOUR WEEK", "BE CAREFUL ABOUT", "HOW SURE IS THIS"):
        assert heading in text
    assert plan.SOURCES["tiktok"]["url"] in text and plan.SOURCES["youtube"]["url"] in text
    assert "[Platform guidance]" in text and "[CLIPPER's starting point]" in text
    assert text.endswith("\n") and not text.endswith("\n\n")


@pytest.mark.parametrize("posts", [1, 7, 21])
def test_the_week_follows_the_number_of_posts(posts):
    text = " ".join(i.text for i in every_item(build(posts_per_week=posts)))
    assert f"about {posts} clips a week" in text and f"keep the best {posts}" in text
