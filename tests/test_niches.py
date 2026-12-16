"""The niche packs: plain data, so the checks are about the data being usable, and about matching what a person types."""

import re

import pytest

from clipper import niches, social, trend_sources
from clipper.gui import commands


def test_every_pack_is_complete_and_usable():
    ids = [n.id for n in niches.PACKS]
    assert len(ids) == len(set(ids)), "two packs share an id"
    for n in niches.PACKS:
        assert re.fullmatch(r"[a-z]+(-[a-z]+)*", n.id), n.id
        assert n.label and n.group and n.blurb
        assert n.style in niches.STYLES and n.style in commands.STYLES, f"{n.id}: style {n.style!r} is not one the app knows"
        assert n.news == "general" or n.news in trend_sources.RSS_FEEDS, f"{n.id}: no curated feeds called {n.news!r}"
        for what in ("keywords", "seeds", "tags", "moments", "angles", "watch_out"):
            assert getattr(n, what), f"{n.id} has no {what}"


def test_pack_tags_are_broad_valid_hashtags_that_the_hashtag_filter_would_keep():
    for n in niches.PACKS:
        assert len(n.tags) == len(set(n.tags)), n.id
        for tag in n.tags:
            assert re.fullmatch(r"[a-z0-9_]+", tag), f"{n.id}: {tag!r} is not a plain lower-case tag"
            assert len(tag) <= social.TAG_MAX_CHARS
            assert tag not in social.GENERIC_TAGS, f"{n.id}: #{tag} is a generic tag that CLIPPER drops everywhere else"
            assert social.normalize_hashtags([tag]) == [tag], f"{n.id}: #{tag} would be rejected by normalize_hashtags"


def test_no_pack_promises_a_result_or_claims_to_know_what_a_platform_rewards():
    # The packs steer; they must not say a platform "will push" a clip or that something "goes viral".
    banned = ("guarantee", "go viral", "goes viral", "will blow up", "algorithm will", "the algorithm loves", "always works")
    for n in niches.PACKS:
        text = " ".join([n.blurb, *n.moments, *n.angles, *n.watch_out]).lower()
        for phrase in banned:
            assert phrase not in text, f"{n.id}: {phrase!r}"


def test_niches_where_music_is_likely_warn_about_audio_rights():
    for niche_id in ("music", "gaming-funny", "gaming-competitive", "gaming-story", "irl-chatting"):
        lines = " ".join(niches.get(niche_id).watch_out).lower()
        assert any(word in lines for word in ("song", "audio")), niche_id
    assert niches.MUSIC_WARNING in niches.get("gaming-funny").watch_out
    assert "not legal advice" in niches.MUSIC_WARNING


@pytest.mark.parametrize(
    "text,first",
    [
        ("gta 6 gaming", "gaming-funny"),
        ("GTA 6 funny moments", "gaming-funny"),
        ("valorant ranked clutch plays", "gaming-competitive"),
        ("apex legends 1v3 clutch", "gaming-competitive"),
        ("resident evil first playthrough jumpscare", "gaming-story"),
        ("just chatting storytime", "irl-chatting"),
        ("love is blind reunion drama", "reality-tv"),
        ("my podcast interview clips", "podcast"),
        ("stand up comedy sketches", "comedy"),
        ("nba highlights", "sports"),
        ("home workout and gym tips", "fitness"),
        ("easy dinner recipes", "cooking"),
        ("guitar covers and new songs", "music"),
        ("learn python coding tutorials", "education-tech"),
        ("startup founder advice", "business"),
    ],
)
def test_match_finds_the_pack_a_person_means(text, first):
    found = niches.match(text)
    assert found, text
    assert found[0].id == first, [n.id for n in found]


@pytest.mark.parametrize("text", ["knitting", "", "   ", None, "asdf qwerty", "the and of"])
def test_match_returns_nothing_for_a_niche_it_has_no_pack_for(text):
    assert niches.match(text) == []


def test_match_needs_whole_words():
    assert niches.match("an ace in ranked")  # "ace" and "ranked" are keywords
    assert not niches.match("space and faces")  # "ace" is inside those words, which is not a match
    assert not niches.match("gamble")  # "game" is not a keyword and "gamble" must not borrow from "gaming"


def test_a_longer_phrase_outranks_a_single_word():
    # "love island" (two words) must beat the single word "drama", which also appears in other packs.
    found = niches.match("love island drama")
    assert found[0].id == "reality-tv"


def test_match_is_stable_and_case_insensitive():
    assert [n.id for n in niches.match("GTA 6 Gaming")] == [n.id for n in niches.match("gta 6 gaming")]
    assert [n.id for n in niches.match("gta 6 gaming")] == [n.id for n in niches.match("gta 6 gaming")]


def test_get_resolve_and_the_limit():
    assert niches.get("gaming-funny").id == "gaming-funny"
    assert niches.get("  GAMING-FUNNY ").id == "gaming-funny"
    assert niches.get("nope") is None
    assert niches.get(None) is None
    some = [n.id for n in niches.PACKS[:6]]
    assert [n.id for n in niches.resolve(some)] == some[: niches.MAX_NICHES]
    assert [n.id for n in niches.resolve(["nope", "music", "music", "sports"])] == ["music", "sports"]
    assert niches.resolve(None) == [] and niches.resolve([]) == []


def test_the_catalogue_is_what_the_picker_needs():
    rows = niches.catalogue()
    assert [r["id"] for r in rows] == [n.id for n in niches.PACKS]
    for row in rows:
        assert set(row) == {"id", "label", "group", "blurb", "style"}
        assert all(isinstance(v, str) and v for v in row.values())


def test_groups_are_contiguous_so_the_picker_headings_do_not_repeat():
    groups = [n.group for n in niches.PACKS]
    seen: list[str] = []
    for g in groups:
        if not seen or seen[-1] != g:
            assert g not in seen, f"group {g!r} is split into two runs"
            seen.append(g)
