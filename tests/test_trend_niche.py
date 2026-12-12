"""Trends that follow the person: their topics, their kind of account, news that is still fresh, and a video's own tags kept apart from what is hot."""

from datetime import datetime, timezone
from email.utils import formatdate

import pytest

from clipper import niches, trend_feeds as feeds, trend_sources as src
from clipper.trend_net import FeedError
from test_trend_feeds import NOW, Net, no_youtube, read

def rfc(hours_ago):
    return formatdate(NOW - hours_ago * 3600, usegmt=True)


def iso(hours_ago):
    return datetime.fromtimestamp(NOW - hours_ago * 3600, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


DATED_RSS = f"""<rss><channel><title>t</title>
<item><title>Fresh one - Some Pub</title><pubDate>{rfc(3)}</pubDate></item>
<item><title>Last week's one - Some Pub</title><pubDate>{rfc(240)}</pubDate></item>
<item><title>Undated one</title></item>
<item><title>Unreadable date</title><pubDate>sometime last week</pubDate></item>
<item><title>Edge: just inside</title><pubDate>{rfc(71)}</pubDate></item>
<item><title>Edge: just outside</title><pubDate>{rfc(73)}</pubDate></item>
<item><title>Dublin Core fresh</title><dc:date>{iso(2)}</dc:date></item>
<item><title>Dublin Core old</title><dc:date>{iso(1000)}</dc:date></item>
</channel></rss>"""
ATOM = f"""<feed><title>Atom feed</title>
<entry><title>Atom fresh</title><updated>{iso(4)}</updated></entry>
<entry><title>Atom old</title><published>{iso(400)}</published></entry>
<entry><title>Atom undated</title></entry></feed>"""
CUTOFF = NOW - src.FRESH_HOURS * 3600


def ctx(**kw):
    base = dict(niche="a niche", geo="US", now=NOW, seeds=("a niche",))
    base.update(kw)
    return src.Ctx(**base)


# -- fresh news only -------------------------------------------------------------------------------------------


def test_an_item_older_than_the_window_is_left_out_and_one_with_no_readable_date_is_kept():
    titles = src.parse_rss_titles(DATED_RSS, newer_than=CUTOFF)
    assert titles == ["Fresh one", "Undated one", "Unreadable date", "Edge: just inside", "Dublin Core fresh"]


def test_atom_dates_count_too():
    assert src.parse_rss_titles(ATOM, newer_than=CUTOFF) == ["Atom fresh", "Atom undated"]


def test_without_a_cutoff_nothing_is_dropped():
    assert len(src.parse_rss_titles(DATED_RSS)) == 8 and len(src.parse_rss_titles(ATOM)) == 3


def test_the_window_is_three_days():
    assert src.FRESH_HOURS == 72


def test_the_news_sources_apply_the_window_using_the_clock_they_were_given():
    for source_id, key in (("google_news", "news.google.com"), ("bing_news", "bing.com/news")):
        items, _ = (src.BY_ID[source_id].run(ctx(), lambda url: DATED_RSS), None)
        assert "Last week's one" not in items.texts and "Fresh one" in items.texts, source_id
    later = ctx(now=NOW + 30 * 24 * 3600)  # a month on, everything dated has gone stale; only the undated remain
    items = src.BY_ID["google_news"].run(later, lambda url: DATED_RSS)
    assert items.texts == ["Undated one", "Unreadable date"]


# -- news that suits the account ----------------------------------------------------------------------------------


@pytest.mark.parametrize("category", ["entertainment", "gaming", "sports", "tech", "music", "food"])
def test_each_curated_category_reads_its_own_feeds_and_only_those(category):
    seen = []

    def fetch(url):
        seen.append(url)
        return DATED_RSS

    items = src.BY_ID["news_feeds"].run(ctx(category=category), fetch)
    assert sorted(seen) == sorted(src.RSS_FEEDS[category])
    assert "Fresh one" in items.texts and "Last week's one" not in items.texts


def test_an_account_with_no_curated_feeds_skips_the_source_instead_of_reading_entertainment_news():
    seen = []
    with pytest.raises(src.Skipped) as caught:
        src.BY_ID["news_feeds"].run(ctx(category="general"), lambda url: seen.append(url) or DATED_RSS)
    assert seen == [] and "no curated news feeds" in str(caught.value)


def test_the_source_is_labelled_for_the_niche_not_for_entertainment():
    assert src.BY_ID["news_feeds"].label == "News feeds for your niche"


def test_every_curated_feed_is_on_the_sources_list_of_hosts():
    from urllib.parse import urlparse

    allowed = set(src.BY_ID["news_feeds"].hosts)
    for category, urls in src.RSS_FEEDS.items():
        for url in urls:
            assert urlparse(url).hostname in allowed, (category, url)
            assert urlparse(url).scheme == "https"


@pytest.mark.parametrize(
    "text,category",
    [
        ("gta 6 gaming", "gaming"),
        ("apex legends clutch", "gaming"),
        ("love is blind reunion", "entertainment"),
        ("football highlights", "sports"),
        ("meal prep recipes", "food"),
        ("new phone review and coding", "tech"),
        ("guitar covers", "music"),
        ("business podcast", "general"),
        ("knitting", "entertainment"),
        ("", "entertainment"),
    ],
)
def test_the_news_category_follows_the_words_and_the_best_matching_niche(text, category):
    assert src.category_for(text) == category


def test_every_niche_packs_category_is_one_the_news_source_understands():
    for pack in niches.PACKS:
        assert pack.news == "general" or pack.news in src.RSS_FEEDS


def test_a_chosen_category_decides_which_feeds_a_full_read_asks_for(tmp_path):
    _, net, logs = read(tmp_path, category="sports")
    assert any("espn.com" in u for u in net.calls) and not any("variety.com" in u for u in net.calls)
    _, net, logs = read(tmp_path / "other", category="general")
    assert not any(u for u in net.calls if any(h in u for h in ("espn.com", "variety.com", "techcrunch.com", "eater.com")))
    assert any("no curated news feeds" in line for line in logs)
    assert any("Google News" in line and "headlines" in line for line in logs), "the other sources still run"


def test_the_category_is_part_of_what_is_remembered_so_switching_niche_does_not_show_the_old_news(tmp_path):
    _, net, _ = read(tmp_path, category="gaming")
    calls = len(net.calls)
    read(tmp_path, net, category="gaming")
    assert len(net.calls) == calls  # the same account reads from the saved copy
    read(tmp_path, net, category="sports")
    assert len(net.calls) > calls  # a different kind of account is read afresh, though the words are the same
    assert feeds._cache_file("x", "US", ("x",), tmp_path, "gaming") != feeds._cache_file("x", "US", ("x",), tmp_path, "sports")


# -- what the sources are asked about -----------------------------------------------------------------------------


def test_the_persons_topics_come_first_then_the_videos_subject_then_the_niche():
    video = {"title": "Love Is Blind Season 9 | Reunion | Netflix"}
    assert feeds.video_seeds(video, "reality tv", ("GTA 6", "Fortnite", "Roblox")) == ("GTA 6", "Fortnite", "Love Is Blind Season 9")
    assert feeds.video_seeds(video, "reality tv") == ("Love Is Blind Season 9", "reality tv")
    assert feeds.video_seeds(None, None, ()) == ()
    assert feeds.video_seeds(None, "gaming", ("GTA 6",)) == ("GTA 6", "gaming")
    assert feeds.video_seeds(None, "GTA 6", ("gta 6",)) == ("gta 6",)  # no repeats, whatever the case


def test_there_are_never_more_than_three_things_asked_about():
    assert len(feeds.video_seeds({"title": "Something Else Entirely"}, "niche", ("a", "b", "c"))) == feeds.MAX_SEEDS == 3


def test_a_full_read_asks_the_topic_sources_about_the_topics(tmp_path):
    _, net, _ = read(tmp_path, niche="gaming", topics=["GTA 6", "Fortnite"])
    asked = [u for u in net.calls if "news.google.com" in u]
    assert any("q=GTA+6+when%3A7d" in u for u in asked) and any("q=Fortnite+when%3A7d" in u for u in asked)
    assert any("q=gaming+when%3A7d" in u for u in asked)


def test_the_apps_status_describes_the_copy_a_run_would_use(tmp_path):
    read(tmp_path, niche="gaming", topics=["GTA 6"], category="gaming")
    seen = feeds.status("gaming", "United States", cache_dir=tmp_path, now=NOW, topics=["GTA 6"], category="gaming")
    assert seen["updated"] and seen["sources"] >= 5
    other = feeds.status("gaming", "United States", cache_dir=tmp_path, now=NOW, topics=["Fortnite"], category="gaming")
    assert other["updated"] is None and other["due"] is True  # different topics, so a different saved copy
    other_news = feeds.status("gaming", "United States", cache_dir=tmp_path, now=NOW, topics=["GTA 6"], category="sports")
    assert other_news["updated"] is None


# -- a video's own tags are not "trending" ---------------------------------------------------------------------------


def test_the_videos_own_tags_are_kept_apart_from_tags_that_are_hot():
    from clipper.trends import Trends

    assert Trends(path=None, text="", age_days=0, hashtags=(), stale=False, truncated=False).video_tags == ()


def test_a_tag_only_the_video_has_is_offered_but_not_called_trending(tmp_path):
    video = {"title": "GTA 6 funniest glitch", "tags": ["gta6glitch", "funnyglitch"], "channel": "Me"}
    result, _, _ = read(tmp_path, video_info=video, niche="gta 6 gaming")
    assert result is not None
    assert {"gta6glitch", "funnyglitch"} <= set(result.hashtags)  # still offered to the caption writer
    assert set(result.video_tags) == {"gta6glitch", "funnyglitch"}  # but marked as the video's own, not as hot


def test_a_tag_the_sources_also_report_is_hot_and_is_not_listed_as_video_only(tmp_path):
    video = {"title": "Love Is Blind Season 9 | Reunion", "tags": ["love is blind"], "channel": "Netflix"}
    result, _, _ = read(tmp_path, video_info=video)
    assert "loveisblind" in result.hashtags and "loveisblind" not in result.video_tags


def test_an_unreachable_internet_still_yields_nothing_rather_than_a_crash(tmp_path):
    result, _, logs = read(tmp_path, net=Net(fail=FeedError("couldn't connect (no network)")), ytdlp=no_youtube, category="sports")
    assert result is None
    assert any("News feeds for your niche" in line and "couldn't connect" in line for line in logs)
