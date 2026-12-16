"""The app's "My plan" page and what is behind it: saving the profile, the plan, and the places the profile steers.

Run through the real server, like the other app tests.
"""

import json
import os
from pathlib import Path

import pytest

from clipper import creator as creator_mod, niches
from clipper.gui import server as srv
from clipper.gui import sessions
from test_gui_server import App, app  # noqa: F401 - the same running app the server tests use

PROFILE = {
    "niches": ["gaming-funny"], "about": "GTA 6, funny and chaotic", "topics": ["GTA 6", "Fortnite"], "region": "United States",
    "platforms": ["tiktok", "shorts"], "hashtags": 4, "brand_tag": "MyStream", "voice": "dry and a little unhinged",
    "avoid": ["politics"], "call_to_action": "Full stream on my channel", "posts_per_week": 7,
}


def saved_file():
    return Path(os.environ["CLIPPER_DATA_DIR"]) / "creator.json"


# -- reading ---------------------------------------------------------------------------------------------------


def test_before_anything_is_saved_the_page_gets_an_empty_unsaved_profile_and_everything_it_needs(app):
    status, data = app.get("/api/creator")
    assert status == 200
    assert data["creator"]["saved"] is False and data["creator"]["niches"] == []
    assert [n["id"] for n in data["niches"]] == [n.id for n in niches.PACKS]
    assert set(data["platforms"]) == {"tiktok", "reels", "shorts"}
    assert data["limits"]["niches"] == niches.MAX_NICHES and data["limits"]["hashtags"] == [3, 5]
    assert [s["id"] for s in data["plan"]["sections"]] == ["setup", "clip", "post", "playbook", "week", "careful"]
    assert not saved_file().exists(), "reading must not create the file"


def test_the_plan_has_its_own_address_and_checked_date_and_sources(app):
    status, data = app.get("/api/plan")
    assert status == 200 and data["checked_on"] and len(data["sources"]) == 3 and "could not open" in data["note"]
    # the reports and interviews the section about MrBeast cites come with the plan, each with how far to trust it
    assert data["reports"] and all(r["url"].startswith("https://") and r["quality"] and r["checked"] for r in data["reports"])


# -- saving ----------------------------------------------------------------------------------------------------


def test_saving_stores_the_profile_answers_with_it_and_a_new_plan_and_the_next_read_agrees(app):
    status, data = app.post("/api/creator", PROFILE)
    assert status == 200
    assert data["creator"]["saved"] is True and data["creator"]["brand_tag"] == "mystream"
    assert data["creator"]["labels"] == [niches.get("gaming-funny").label]
    assert data["creator"]["style"] == "wild" and data["creator"]["direction"].startswith("Prefer these kinds of moments")
    assert data["creator"]["broad_tags"][0] == niches.get("gaming-funny").tags[0]
    assert data["plan"]["headline"] == "Your plan: " + niches.get("gaming-funny").label
    assert json.loads(saved_file().read_text(encoding="utf-8"))["brand_tag"] == "mystream"
    assert app.get("/api/creator")[1]["creator"] == data["creator"]
    assert creator_mod.load(os.environ).niches == ("gaming-funny",)


def test_the_saved_profile_changes_what_the_home_page_is_told(app):
    before = app.get("/api/state")[1]
    assert before["creator"]["saved"] is False and before["niche"] == ""
    app.post("/api/creator", PROFILE)
    after = app.get("/api/state")[1]
    assert after["creator"]["saved"] is True and after["creator"]["style"] == "wild"
    assert after["niche"] == "GTA 6, funny and chaotic"  # their own words are what the trend sources are asked about


def test_an_explicit_niche_setting_still_beats_the_profile(app, monkeypatch):
    app.post("/api/creator", PROFILE)
    monkeypatch.setenv("CLIPPER_NICHE", "reality tv")
    assert app.get("/api/state")[1]["niche"] == "reality tv"


@pytest.mark.parametrize(
    "body,fragment",
    [
        ({**PROFILE, "niches": ["nope"]}, "don't know the niche"),
        ({**PROFILE, "niches": ["music", "sports", "cooking", "podcast"]}, "at most 3"),
        ({**PROFILE, "hashtags": 12}, "from 3 to 5"),
        ({**PROFILE, "platforms": []}, "at least one"),
        ({**PROFILE, "brand_tag": "not a tag!"}, "letters, numbers and underscores"),
        ({**PROFILE, "about": "x" * 500}, "too long"),
        ({**PROFILE, "sneaky": "yes"}, "don't know the setting"),
        ({**PROFILE, "saved": False}, "don't know the setting"),
    ],
)
def test_a_bad_profile_is_a_400_with_a_sentence_and_nothing_is_written(app, body, fragment):
    status, data = app.post("/api/creator", body)
    assert status == 400 and fragment in data["error"]
    assert not saved_file().exists()


def test_a_bad_save_does_not_damage_a_good_one(app):
    app.post("/api/creator", PROFILE)
    app.post("/api/creator", {**PROFILE, "hashtags": 99})
    assert creator_mod.load(os.environ).hashtags == 4


def test_a_folder_that_cannot_be_written_is_a_500_with_a_sentence_not_a_crash(app, monkeypatch):
    def boom(*_a, **_k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(creator_mod, "save", boom)
    status, data = app.post("/api/creator", PROFILE)
    assert status == 500 and "couldn't save" in data["error"] and "Permission denied" in data["error"]
    assert "Traceback" not in json.dumps(data)


def test_saving_needs_the_same_proof_as_every_other_change(app):
    assert app.post("/api/creator", PROFILE, cookie=False)[0] == 403
    assert app.request("POST", "/api/creator", PROFILE, post_ok=False)[0] in (400, 403)
    assert app.request("POST", "/api/creator", raw=b"not json")[0] == 400
    assert app.request("POST", "/api/creator", raw=b"[1, 2]")[0] == 400  # JSON, but not an object
    assert not saved_file().exists()


def test_a_relative_data_folder_means_the_project_folder_the_same_way_jobs_see_it(app, monkeypatch):
    monkeypatch.setenv("CLIPPER_DATA_DIR", "mydata")
    assert app.post("/api/creator", PROFILE)[0] == 200
    assert (app.server.project_dir / "mydata" / "creator.json").is_file()
    assert app.get("/api/creator")[1]["creator"]["saved"] is True


def test_the_answer_never_contains_a_key_or_a_path_to_the_home_folder(app):
    text = json.dumps(app.post("/api/creator", PROFILE)[1])
    assert "test-key-abcdefgh" not in text and str(app.home) not in text


# -- what the profile steers -----------------------------------------------------------------------------------


def test_the_trend_status_asks_about_what_the_person_covers_and_where(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(srv.trend_feeds, "status", lambda niche, region, **kw: seen.update(niche=niche, region=region, **kw) or {})
    me = creator_mod.clean({"niches": ["sports"], "topics": "Lakers, NBA", "region": "Canada"})
    srv.trend_status({"CLIPPER_LIVE_TRENDS": "1"}, me)
    assert seen == {"niche": "Lakers, NBA", "region": "Canada", "topics": ("Lakers", "NBA"), "category": "sports"}
    seen.clear()
    srv.trend_status({"CLIPPER_NICHE": "mine", "CLIPPER_REGION": "UK"}, me)
    assert seen["niche"] == "mine" and seen["region"] == "UK"  # the settings someone typed on purpose win
    seen.clear()
    srv.trend_status({}, None)
    assert seen == {"niche": None, "region": None, "topics": (), "category": None}


def test_the_trend_check_reads_with_the_profile_it_will_be_used_with(app, monkeypatch):
    app.post("/api/creator", PROFILE)
    seen = {}
    real = srv.trend_status
    monkeypatch.setattr(srv, "trend_status", lambda env, me=None: seen.update(me=me) or real(env, me))
    assert app.post("/api/trends/check", {})[0] == 200
    assert seen["me"].topics == ("GTA 6", "Fortnite")


# -- sessions: which hashtags are what ---------------------------------------------------------------------------


def test_a_clips_social_copy_tells_the_page_what_each_hashtag_is_for():
    raw = {"hashtags": ["mystream", "gta6", "gaming", "glitch"], "hashtag_roles": {"mystream": "brand", "gta6": "clip", "gaming": "niche",
                                                                                     "glitch": "trend"}}
    view = sessions._social_view(raw)
    assert view["tag_roles"] == {"mystream": "brand", "gta6": "clip", "gaming": "niche", "glitch": "trend"}


def test_roles_from_an_older_session_or_a_hand_edit_are_made_safe():
    view = sessions._social_view({"hashtags": ["a", "b", "c", "d"], "hashtag_roles": {"a": "trend", "b": "<script>", "zzz": "brand", "c": 5, "d": ["x"]}})
    assert view["tag_roles"] == {"a": "trend"}  # an unknown role, or a role for a tag the clip does not have, is dropped
    older = sessions._social_view({"hashtags": ["a", "b"], "trend_tags_used": ["b"]})
    assert older["tag_roles"] == {} and older["trend_tags"] == ["b"]  # the page still marks the current tag from trend_tags
    assert sessions._social_view({"hashtags": ["a"], "hashtag_roles": ["not", "a", "map"]})["tag_roles"] == {}
