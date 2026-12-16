"""The plan: built from the profile with no network and no AI, honest about what it knows."""

import json
import re
from urllib.parse import urlparse

import pytest

from clipper import creator, plan

SECTION_IDS = ["setup", "clip", "post", "playbook", "week", "careful"]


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


def test_a_line_cites_a_page_if_and_only_if_its_basis_is_one_that_cites_a_page():
    p = build(platforms=["tiktok", "reels", "shorts"])
    platform_lines = [i for i in every_item(p) if i.basis == "platform"]
    # the hashtag rules of the three platforms, then YouTube's page on how it recommends (a Shorts line, read on a later date)
    assert [i.source for i in platform_lines] == ["tiktok", "instagram", "youtube", "recs"]
    assert set(plan.SOURCED) == {"platform", "team", "reported"}
    for item in every_item(p):
        assert bool(item.source) == (item.basis in plan.SOURCED), item.text
        if item.source:
            data = item.as_dict()
            source = plan.source_for(item.source)
            assert data["url"] == source["url"] and data["source"] == source["name"]


def test_platform_lines_exist_only_for_the_places_the_person_posts_to():
    only_tiktok = [i.source for i in every_item(build(platforms=["tiktok"])) if i.basis == "platform"]
    assert only_tiktok == ["tiktok"]
    reels_and_shorts = [i.source for i in every_item(build(platforms=["reels", "shorts"])) if i.basis == "platform"]
    assert reels_and_shorts == ["instagram", "youtube", "recs"]
    assert "recs" not in [i.source for i in every_item(build(platforms=["tiktok", "reels"]))]  # a YouTube page only for a YouTube poster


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


# --- what MrBeast is reported to do, and how sure that is ---------------------------------------------------------------------------------
# The user asked for his marketing approach and its sources. There is no published formula, so this section says what is reported,
# by whom, how firm each source is, and what CLIPPER does about it; and every "CLIPPER does X" is tied to the code that does X.


def playbook(**fields):
    return next(s for s in build(**fields).sections if s.id == "playbook")


def test_the_section_about_him_sits_between_the_posts_and_the_week_and_says_there_is_no_formula():
    p = build(platforms=["tiktok", "shorts"])
    ids = [s.id for s in p.sections]
    assert ids.index("post") + 1 == ids.index("playbook") and ids.index("playbook") + 1 == ids.index("week")
    section = playbook(platforms=["tiktok", "shorts"])
    assert "MrBeast" in section.title
    assert "There is no published MrBeast formula" in section.intro
    assert "about long videos" in section.intro and "CLIPPER's own step" in section.intro


def test_every_line_about_him_says_who_said_it_and_cites_the_page_unless_it_is_a_way_to_find_out():
    for item in playbook(platforms=["tiktok", "reels", "shorts"]).items:
        assert item.basis in {"reported", "team", "platform", "method"}, item.text
        assert bool(item.source) == (item.basis in plan.SOURCED), item.text
    by_basis: dict[str, list[str]] = {}
    for item in playbook(platforms=["shorts"]).items:
        by_basis.setdefault(item.basis, []).append(item.source)
    assert {basis: sorted(sources) for basis, sources in by_basis.items()} == {
        "reported": ["guide", "guide", "guide"],
        "method": [""],
        "team": ["interview", "interview"],
        "platform": ["recs"],
    }


def test_a_reported_line_is_never_presented_as_confirmed_or_as_proven_for_clips():
    section = playbook(platforms=["shorts"])
    for item in section.items:
        if item.basis == "reported":
            assert plan.BASES["reported"] == "Reported, not verified"
            quality = plan.REPORTS[item.source]["quality"]
            assert "not an official publication" in quality or "news site's account" in quality, item.source
    text = " ".join([section.intro, *(i.text for i in section.items)]).lower()
    for phrase in ("proves", "proven", "guarantee", "always", "secret"):
        assert phrase not in text, phrase


def test_the_numbers_to_look_for_in_a_short_are_hedged_because_youtubes_own_page_was_not_checked():
    items = [i for i in playbook(platforms=["shorts"]).items if i.basis == "method"]
    assert len(items) == 1 and not items[0].source
    text = items[0].text
    assert "swiping away" in text and "average view duration" in text and "average percentage viewed" in text
    assert "Names and places change" in text and "look for the closest" in text
    assert "your own last ten clips" in text


def test_nothing_is_quoted_from_a_page_that_could_not_be_opened():
    # the note promises this; the only quoted words in the section are CLIPPER's own label on a clip
    section = playbook(platforms=["shorts"])
    text = " ".join([section.intro, *(i.text for i in section.items)])
    assert re.findall(r'"([^"]+)"', text) == ["may over-promise"]
    for report in plan.REPORTS.values():
        assert '"' not in report["says"] and '"' not in report["quality"]


def test_the_reports_are_real_pages_that_say_what_they_say_and_how_far_to_trust_them():
    hosts = {"guide": "simonwillison.net", "interview": "blog.youtube", "recs": "support.google.com"}
    assert set(plan.REPORTS) == set(hosts)
    for key, report in plan.REPORTS.items():
        url = urlparse(report["url"])
        assert url.scheme == "https" and url.netloc == hosts[key]
        assert report["name"] and report["kind"] and report["says"] and report["quality"]
    # YouTube's own pages are the firm ones; the leaked document is the weakest, and the plan says so
    assert "YouTube's own" in plan.REPORTS["interview"]["kind"] and "Published by YouTube itself" in plan.REPORTS["interview"]["quality"]
    assert "platform's own words" in plan.REPORTS["recs"]["quality"]
    assert "leaked" in plan.REPORTS["guide"]["kind"] and "not an official publication" in plan.REPORTS["guide"]["quality"]
    assert "one blogger's summary" in plan.REPORTS["guide"]["quality"] and "has not seen it" in plan.REPORTS["guide"]["quality"]
    # the interview page does not mention Shorts or clips, and the plan says so rather than implying it does
    assert "does not mention Shorts or clips" in plan.REPORTS["interview"]["quality"]


def test_each_report_says_whether_it_was_opened_and_the_note_and_the_text_agree():
    # Simon Willison's post and YouTube's blog were opened and read in full on REPORTS_CHECKED_ON; YouTube Help's page was not (blocked)
    assert {key: r["opened"] for key, r in plan.REPORTS.items()} == {"guide": True, "interview": True, "recs": False}
    assert all(isinstance(r["opened"], bool) for r in plan.REPORTS.values())
    note = plan.build(None).note
    assert "Two of the pages were opened and read in full" in note and plan.REPORTS_CHECKED_ON in note
    assert "read through a web search's summary, because CLIPPER could not open it" in note
    assert "has not seen the leaked document itself" in note
    text = build(platforms=["shorts"]).as_text()
    assert text.count("opened and read in full, on") == 2
    assert text.count("read through a web search's summary, because the page could not be opened, on") == 1
    # and the plan carries the flag to the page that draws it
    assert [r["opened"] for r in build(platforms=["shorts"]).as_dict()["reports"]] == [True, True, False]


def test_the_lines_do_not_claim_what_the_pages_do_not_say():
    # Simon Willison's post (opened and read in full) names click-through rate and average view duration, and never an average
    # percentage viewed, so no line or report attributed to it may claim that third number. It says the first minute has to
    # capture attention and show the thumbnail's promise will be met; it does not say the first minute is where viewers decide.
    section = playbook(platforms=["shorts"])
    cited_to_guide = [i for i in section.items if i.source == "guide"]
    for text in [*(i.text for i in cited_to_guide), plan.REPORTS["guide"]["says"]]:
        lowered = text.lower()
        assert "percentage" not in lowered and "share of the video" not in lowered, text
        assert "decide" not in lowered, text
    numbers = next(i for i in cited_to_guide if "click-through rate" in i.text)
    assert "average view duration" in numbers.text
    opening = next(i for i in cited_to_guide if "first minute" in i.text)
    assert "capture the viewer's attention" in opening.text and "what the thumbnail promised will be met" in opening.text
    # the average percentage viewed is CLIPPER's own suggestion of what to look at in YouTube Studio, labelled as a way to find out
    method = next(i for i in section.items if i.basis == "method")
    assert "average percentage viewed" in method.text and not method.source


def test_the_plan_lists_exactly_the_reports_its_lines_cite():
    shorts = build(platforms=["shorts"])
    assert [r["url"] for r in shorts.reports] == [plan.REPORTS[k]["url"] for k in ("guide", "interview", "recs")]
    assert all(r["checked"] == plan.REPORTS_CHECKED_ON for r in shorts.reports)
    no_shorts = build(platforms=["tiktok"])
    assert [r["url"] for r in no_shorts.reports] == [plan.REPORTS[k]["url"] for k in ("guide", "interview")]  # no YouTube help page
    data = shorts.as_dict()
    assert json.loads(json.dumps(data)) == data and [r["name"] for r in data["reports"]] == [r["name"] for r in shorts.reports]


def test_the_note_explains_the_new_labels_and_that_nothing_is_quoted_and_it_is_about_long_videos():
    note = plan.build(None).note
    assert "Reported, not verified" in note and "Said by his team" in note
    assert "Nothing is quoted from any of them" in note
    assert "long videos, not for clips" in note and "untested on your account" in note
    # the platforms' hashtag pages were still not opened, and the note still says so
    assert "could not open those pages itself" in note and "it quotes no wording" in note


def test_what_the_section_says_clipper_does_is_what_it_does():
    from clipper import cli, drama, hook_generator, profiles, social
    from clipper.viral_prompt import VIRAL_HIGHLIGHT_PROMPT

    text = " ".join(i.text for i in playbook(platforms=["shorts"]).items)
    # "marked 'may over-promise' and ranks below a clip that is equal on drama and opening"
    assert "equal on drama and opening" in text
    kept = {"title": "k", "drama_score": 7, "opening_score": 2, "promise_score": 2, "virality_score": 5}
    broken = {**kept, "title": "b", "promise_score": 0, "virality_score": 9}  # a higher generic score does not rescue it
    assert drama.rank_key(kept) > drama.rank_key(broken)
    assert drama.over_promises(broken) and not drama.over_promises(kept)
    # "in the default style CLIPPER asks for the hook line to be the clip's first sentence"
    assert profiles.DEFAULT_PROFILE == "viral" and "hook_text must be that opening line" in VIRAL_HIGHLIGHT_PROMPT
    # "its judge scores each clip's first ten seconds"
    assert drama.OPENING_SECONDS == 10.0
    # "puts the hook line on screen from the first frame, unless you turn the hook off"
    assert "from t=0" in hook_generator.generate_hook.__doc__
    assert cli.build_parser().parse_args(["run", "video.mp4", "--no-hook"]).no_hook is True
    # "CLIPPER writes three captions for each clip"
    assert "THREE variants" in social._PROMPT


def test_the_text_version_lists_the_section_and_the_reports_with_how_far_to_trust_each():
    text = build(platforms=["shorts"]).as_text()
    assert "WHAT MRBEAST IS REPORTED TO DO" in text and "[Reported, not verified]" in text and "[Said by his team]" in text
    assert "REPORTS AND INTERVIEWS, AND HOW FAR TO TRUST THEM" in text
    for report in plan.REPORTS.values():
        assert report["url"] in text and report["quality"] in text
