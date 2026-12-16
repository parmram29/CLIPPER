"""A plan for one person: what to clip, how to write each post, what a week looks like, what to be careful about.

Not part of upstream. It is built from the saved profile (creator.py) and the niche packs (niches.py), with no network and no AI,
so it is the same every time for the same person and can be tested.

How each line is labelled, because they are not equally sure:

* ``platform``: something a platform has said on its own pages. Each carries the page it came from. These were taken from a web
  search's summary of those pages on ``CHECKED_ON``; the pages themselves could not be opened when this was written, so no
  wording is quoted and the person is pointed to the page to read it. Pages change.
* ``practice``: advice that is widely repeated by people who make this kind of content. Nobody has published proof, and a platform
  has not said it.
* ``default``: a number or a choice CLIPPER made, so it has something to start from. No platform publishes an ideal number of
  hashtags or of posts a week, and this plan never pretends one does.
* ``method``: a way to find out what works for the person's own account. This is the part that matters most.
* ``team``: something a creator's own team said in an interview that a platform published. Each carries the page.
* ``reported``: something a blogger or a news site reports about a leaked document or about how a creator works. Each carries
  the page it came from. CLIPPER has not seen the leaked document itself, and it is about long videos, so using it for short
  clips is CLIPPER's own step.

Every page about a creator is in ``REPORTS``, and each entry says whether it was opened and read in full on
``REPORTS_CHECKED_ON`` (``opened``) or, because it could not be opened, only read through a web search's summary. No wording is
quoted from any of them either way.

Nothing here claims to know how any platform decides what to show people. Nobody outside the platforms does.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from . import creator as creator_mod
from . import niches

CHECKED_ON = "12 December 2026"
REPORTS_CHECKED_ON = "16 December 2026"
BASES = {
    "platform": "Platform guidance",
    "practice": "Common practice",
    "default": "CLIPPER's starting point",
    "method": "A way to find out",
    "team": "Said by his team",
    "reported": "Reported, not verified",
}
# The bases whose lines cite a page. A line cites a page if and only if its basis is one of these.
SOURCED = frozenset({"platform", "team", "reported"})
SOURCES = {
    "tiktok": {
        "name": "TikTok Newsroom: 5 tips for TikTok creators",
        "url": "https://newsroom.tiktok.com/5-tips-for-tiktok-creators?lang=en",
        "says": "Tags like #FYP, #ForYou and #ForYouPage work like any other hashtag, so adding them does not necessarily improve a "
        "video's chances, and more hashtags do not guarantee a wider reach. Use tags that fit the video.",
    },
    "instagram": {
        "name": "Instagram for Creators: FAQ",
        "url": "https://creators.instagram.com/faq",
        "says": "Relevant trending hashtags can help a reel reach people interested in that topic; irrelevant ones can hurt engagement and "
        "so distribution. Put keywords and hashtags in the caption rather than the comments so a post can be found in Search.",
    },
    "youtube": {
        "name": "YouTube Help: Find playlists and videos using hashtags",
        "url": "https://support.google.com/youtube/answer/6390658",
        "says": "Hashtags go in the title or description. Up to three of the description's hashtags appear above the video's title. "
        "Hashtags that are not related to the video can get it removed.",
    },
}
PLATFORM_SOURCE = {"tiktok": "tiktok", "reels": "instagram", "shorts": "youtube"}

# What is reported about one creator's way of working, and where. "quality" says how far to trust the page, and "opened" says whether
# CLIPPER opened it and read it in full on REPORTS_CHECKED_ON (True) or could not and read it only through a web search's summary
# (False). Nothing is quoted from any of them (see the module docstring).
REPORTS: dict[str, dict[str, Any]] = {
    "guide": {
        "name": "Simon Willison: How to succeed in MrBeast production (leaked PDF)",
        "url": "https://simonwillison.net/2024/Sep/15/how-to-succeed-in-mrbeast-production/",
        "kind": "A blog post of 15 September 2024 about a leaked internal onboarding document",
        "says": "The post says that for every video the creative process starts with the title and thumbnail, which set what the viewer "
        "expects; that a viewer who feels those expectations are not met clicks away, which pulls down average view duration; and that "
        "the first minute has to capture attention and show that the thumbnail's promise will be met. It singles out two numbers, "
        "click-through rate and average view duration, and describes a standout moment the document calls the wow factor, with an "
        "example that puts it 30 seconds in.",
        "quality": "A leaked document is not an official publication, and CLIPPER has not seen it: this is one blogger's summary of it, "
        "with quotes. It is about the videos of a YouTube production company, so about long videos. Other outlets covered the leak "
        "too; those pages were not opened.",
        "opened": True,
    },
    "interview": {
        "name": "YouTube Blog: Chucky (MrBeast) on Dynamic Thumbnails, Video A/B, and the YouTube Algorithm",
        "url": "https://blog.youtube/creator-and-artist-stories/chucky-mrbeast-dynamic-thumbnails-video-ab-youtube-algorithm/",
        "kind": "YouTube's own write-up of a conversation, 7 December 2026",
        "says": "Chucky, whom the page calls the head of virality behind the scenes at the MrBeast channel, and YouTube's Distinguished "
        "Product Manager on Recommendations talk about Dynamic Thumbnails and title tests (video tests are called upcoming). Chucky "
        "says it is important to deliver on expectations immediately, with a solid intro, and the write-up says the point is to look "
        "at how thumbnail, title and intro come together and not at one number such as click-through rate alone.",
        "quality": "Published by YouTube itself, so it is a firm source for what was said in it. It is about long videos: it does not "
        "mention Shorts or clips.",
        "opened": True,
    },
    "recs": {
        "name": "YouTube Help: How YouTube recommendations work",
        "url": "https://support.google.com/youtube/answer/16089387",
        "kind": "A YouTube help page",
        "says": "YouTube says its recommendations are not a fixed recipe: they learn from many signals about what viewers watch and "
        "how they respond, including survey answers about satisfaction, and the weights are not published.",
        "quality": "The platform's own words. Pages change, so open it to read the wording.",
        "opened": False,
    },
}


def source_for(key: str) -> dict[str, Any]:
    """A source by key: one of the platforms' hashtag pages, or a report or interview about a creator."""
    return SOURCES[key] if key in SOURCES else REPORTS[key]


@dataclass(frozen=True)
class Item:
    text: str
    basis: str  # a key of BASES
    source: str = ""  # a key of SOURCES or REPORTS, for the bases in SOURCED and for no others

    def as_dict(self) -> dict[str, str]:
        out = {"text": self.text, "basis": self.basis, "basis_label": BASES[self.basis]}
        if self.source:
            out.update(source=source_for(self.source)["name"], url=source_for(self.source)["url"])
        return out


@dataclass(frozen=True)
class Section:
    id: str
    title: str
    intro: str
    items: tuple[Item, ...]


@dataclass(frozen=True)
class Plan:
    headline: str
    sections: tuple[Section, ...]
    sources: tuple[dict[str, str], ...]
    note: str  # how sure the plan is, and what it does not know
    reports: tuple[dict[str, Any], ...] = ()  # the reports and interviews the lines about one creator cite, with how far to trust each

    def as_dict(self) -> dict[str, object]:
        return {
            "headline": self.headline,
            "sections": [{"id": s.id, "title": s.title, "intro": s.intro, "items": [i.as_dict() for i in s.items]} for s in self.sections],
            "sources": list(self.sources),
            "reports": list(self.reports),
            "note": self.note,
            "checked_on": CHECKED_ON,
        }

    def as_text(self) -> str:
        lines = [self.headline, ""]
        for section in self.sections:
            lines += [section.title.upper(), section.intro] if section.intro else [section.title.upper()]
            for item in section.items:
                where = f" ({source_for(item.source)['name']}: {source_for(item.source)['url']})" if item.source else ""
                lines.append(f"  - {item.text}  [{BASES[item.basis]}]{where}")
            lines.append("")
        lines += ["HOW SURE IS THIS", self.note, ""]
        lines += [f"  - {s['name']}: {s['url']}" for s in self.sources]
        if self.reports:
            lines += ["", "REPORTS AND INTERVIEWS, AND HOW FAR TO TRUST THEM"]
            for r in self.reports:
                read = "opened and read in full" if r["opened"] else "read through a web search's summary, because the page could not be opened"
                lines += [
                    f"  - {r['name']} ({r['kind']}): {r['url']}",
                    f"    {r['says']}",
                    f"    How far to trust it: {r['quality']}",
                    f"    How CLIPPER read it: {read}, on {r['checked']}.",
                ]
        return "\n".join(lines).rstrip() + "\n"


def _list(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _setup(c: creator_mod.Creator) -> Section:
    packs = c.packs()
    items: list[Item] = []
    if packs:
        items.append(Item("You make: " + " / ".join(p.label for p in packs) + ".", "default"))
    elif c.about:
        items.append(Item(f"You make: {c.about}. No ready-made niche matches it yet, so CLIPPER works from your own words.", "default"))
    else:
        items.append(Item("No niche chosen yet. Pick up to three above and this plan becomes specific to you.", "default"))
    if c.topics:
        items.append(Item("What you cover: " + ", ".join(c.topics) + ". CLIPPER asks the news and search sources about these, not about the video's title alone.", "default"))
    items.append(Item("You post to " + _list([creator_mod.PLATFORMS[k] for k in c.platforms]) + ".", "default"))
    extra = f", plus your own #{c.brand_tag} on every clip" if c.brand_tag else ""
    items.append(Item(f"Each clip gets {c.hashtags} hashtags{extra}.", "default"))
    if not c.region:
        items.append(Item("No country is set, so trends are read for the United States. Set yours and CLIPPER reads what is hot where you are.", "default"))
    else:
        items.append(Item(f"Trends are read for: {c.region}.", "default"))
    return Section("setup", "Your setup", "", tuple(items))


def _what_to_clip(c: creator_mod.Creator) -> Section:
    packs = c.packs()
    seen: list[str] = []
    for pack in packs:
        for moment in pack.moments:
            if moment not in seen:
                seen.append(moment)
    if not seen:
        seen = [
            "a moment that makes sense without the minute before it",
            "a clear start, a turn and a payoff, in under a minute",
            "something a person would send to a friend",
        ]
    intro = "These usually make the best clips in your kind of content. CLIPPER looks for strong moments on its own; to steer it, use the box that says what to look for."
    if not packs:
        intro = "Pick a niche above for moments that fit your content. Until then, these hold for almost anything."
    return Section("clip", "What to clip", intro, tuple(Item(m[0].upper() + m[1:] + ".", "practice") for m in seen[:8]))


def _each_post(c: creator_mod.Creator) -> Section:
    packs = c.packs()
    own = f"your own tag (#{c.brand_tag})" if c.brand_tag else ""
    mix = [own] if own else []
    mix += ["one or two about what actually happens in the clip", "one broad tag for your niche" + (f" (like #{c.broad_tags()[0]})" if c.broad_tags() else "")]
    mix.append("at most one current tag, and only when it really fits")
    items = [
        Item("Make the first second count: start on the payoff or the clash, not the lead-in. CLIPPER writes a hook line for the opening seconds.", "practice"),
        Item("Put the hook at the start of the caption: only the first line or two shows before \"more\", and how much depends on the app and the screen.", "practice"),
        Item(f"Hashtags: use {c.hashtags}: " + _list(mix) + ". CLIPPER drops #fyp-style tags and any word you asked it to avoid.", "default"),
    ]
    for key in c.platforms:
        source = PLATFORM_SOURCE[key]
        if key == "tiktok":
            items.append(Item("TikTok says #FYP, #ForYou and #ForYouPage work like any other hashtag, and that more hashtags do not guarantee more reach, so use tags that fit the video.", "platform", source))
        elif key == "reels":
            items.append(Item("Instagram says to put keywords and hashtags in the caption, not the comments, so the post can be found in Search, and that irrelevant hashtags can hurt a post's distribution.", "platform", source))
        else:
            items.append(Item("YouTube shows up to three of a video's hashtags above its title, and says hashtags unrelated to the video can get it removed.", "platform", source))
    items.append(Item("CLIPPER writes three captions for each clip (a tease, a question and a hot take). Use them as an experiment, not a coin toss: see the week below.", "method"))
    if c.call_to_action:
        items.append(Item(f"Your pinned comment can point to: \"{c.call_to_action}\". CLIPPER words it as an invitation, not an order.", "default"))
    else:
        items.append(Item("Add a call to action on this page (for example \"Full stream on my channel\") and CLIPPER will work it into the pinned comment.", "default"))
    if packs:
        angles: list[str] = []
        for pack in packs:
            angles += [a for a in pack.angles if a not in angles]
        items.append(Item("Caption angles that suit your niche: " + "; ".join(angles[:5]) + ".", "practice"))
    return Section("post", "Writing each post", "", tuple(items))


def _playbook(c: creator_mod.Creator) -> Section:
    """What MrBeast is reported to do, and what CLIPPER does about each point.

    Every line cites the page it came from and says how sure it is. Nothing is quoted: the lines say what the pages say, in
    CLIPPER's own words (see the module docstring).
    """
    items = [
        Item(
            "Start from the promise. A blog post about a leaked production guide says each of his videos starts as a title and a "
            "thumbnail, which set what the viewer expects, and that a viewer who feels those expectations are not met clicks away, "
            "which pulls down average view duration. A clip is cut from footage that already exists, so CLIPPER works the other way "
            "round: it writes the title and the hook, then has a judge read them against the clip. A clip whose title says more than "
            "it shows is marked \"may over-promise\" and ranks below a clip that is equal on drama and opening.",
            "reported",
            "guide",
        ),
        Item(
            "The opening has to prove the promise. The same post says the first minute has to capture the viewer's attention and show that "
            "what the thumbnail promised will be met, and it describes a standout moment the guide calls the wow factor, with an "
            "example that puts it 30 seconds in. For a clip that is the first seconds, so in the default style CLIPPER asks for the "
            "hook line to be the clip's first sentence, and its judge scores each clip's first ten seconds.",
            "reported",
            "guide",
        ),
        Item(
            "Deliver right away. In an interview YouTube published, a member of his team says it is important to deliver on "
            "expectations immediately, with a solid intro. CLIPPER puts the hook line on screen from the first frame, unless you turn "
            "the hook off.",
            "team",
            "interview",
        ),
        Item(
            "Watch the numbers, not just a feeling. The post singles out two: click-through rate (how many of the people who see a "
            "video click it) and average view duration (how long they watch on average).",
            "reported",
            "guide",
        ),
        Item(
            "For a Short, look in YouTube Studio's analytics for the nearest numbers: how many viewers stayed instead of swiping away, "
            "the average view duration and the average percentage viewed. Names and places change, so look for the closest. If there is "
            "a retention graph, find the second where it drops and fix that in the next clip. Compare with your own last ten clips, "
            "not with his.",
            "method",
        ),
        Item(
            "Test versions against each other, and read the result as a whole. In the same interview his team member talks about "
            "testing thumbnails and titles against each other with YouTube's tools, and the write-up says the point is to look at how "
            "thumbnail, title and intro come together, not at one number such as click-through rate alone. CLIPPER writes three "
            "captions for each clip so you can run the same kind of test; the week below says how.",
            "team",
            "interview",
        ),
    ]
    if "shorts" in c.platforms:
        items.append(
            Item(
                "Nobody outside YouTube has a formula to hand you. YouTube says its recommendations are not a fixed recipe: they learn "
                "from many signals about what viewers watch and how they respond, and the weights are not published. Every line on this "
                "page, these included, is a starting guess until your own numbers back it.",
                "platform",
                "recs",
            )
        )
    intro = (
        "There is no published MrBeast formula. These are the ideas that keep coming up in a blogger's write-up of a production guide "
        "of his that leaked in 2024 and in an interview a member of his team gave YouTube. They are about long videos; using them "
        "for short clips is CLIPPER's own step, and nobody has shown that it works for every account."
    )
    return Section("playbook", "What MrBeast is reported to do", intro, tuple(items))


def _week(c: creator_mod.Creator) -> Section:
    n = c.posts_per_week
    platforms = len(c.platforms)
    where = f" on each of your {platforms} platforms" if platforms > 1 else ""
    items = [
        Item(f"Aim for about {n} clips a week{where}. No platform publishes an ideal number; pick one you can keep up for months.", "default"),
        Item(f"Work in one sitting: after a stream, run CLIPPER on the video, look at what it found, keep the best {n}, and spread them across the week.", "method"),
        Item("Once a week, open each platform's own analytics and look at views, how long people watched, and shares. Compare each clip with your own last ten, not with other creators.", "method"),
        Item("Test one thing at a time. Post the tease version on some clips and the question version on others, then compare watch time over five or more clips each. One clip proves nothing.", "method"),
        Item("After a few weeks, write what you learned into the box that says what to look for (for example: \"more reactions, shorter setups\") so the next run follows it.", "method"),
    ]
    return Section("week", "Your week", "A routine you can keep beats a perfect plan you drop.", tuple(items))


def _careful(c: creator_mod.Creator) -> Section:
    items: list[Item] = []
    for pack in c.packs():
        for line in pack.watch_out:
            if line not in (i.text for i in items):
                items.append(Item(line, "practice"))
    if not items:
        items.append(Item(niches.MUSIC_WARNING, "practice"))
    items.append(Item("Never let a caption claim something the clip does not show, or call something trending that is not. CLIPPER's captions are written under that rule; check them before you post.", "default"))
    items.append(Item("These are heads-ups, not legal advice. Each platform and each game or show has its own rules.", "default"))
    return Section("careful", "Be careful about", "", tuple(items))


def build(creator: creator_mod.Creator | None = None) -> Plan:
    """The plan for this person. With no profile it is the general one, and says so."""
    c = creator or creator_mod.Creator()
    used = [PLATFORM_SOURCE[k] for k in c.platforms]
    sources = tuple(
        {"name": SOURCES[k]["name"], "url": SOURCES[k]["url"], "says": SOURCES[k]["says"], "checked": CHECKED_ON}
        for k in dict.fromkeys([*used, *(k for k in SOURCES if k not in used)])
    )
    note = (
        f"Lines marked \"{BASES['platform']}\" come from the platform's own pages, as a web search summarised them on {CHECKED_ON}. "
        "CLIPPER could not open those pages itself, so it quotes no wording; open the link to read it for yourself, because pages change. "
        f"\"{BASES['practice']}\" is advice people who make this kind of content repeat; nobody has proved it. "
        f"\"{BASES['default']}\" is a number or choice CLIPPER made so it has somewhere to start: no platform publishes an ideal number of "
        "hashtags or posts. Nobody outside the platforms knows how their feeds decide what to show, and this plan does not claim to. "
        "The way to find out what works for you is the weekly check. "
        f"Lines marked \"{BASES['reported']}\" or \"{BASES['team']}\" are about one creator, MrBeast. Two of the pages were opened and "
        f"read in full on {REPORTS_CHECKED_ON}: a blog post about a production guide of his that leaked in 2024 and YouTube's own "
        "write-up of an interview with a member of his team. CLIPPER has not seen the leaked document itself, only the blog's account "
        "of it. The YouTube help page on recommendations was read through a web search's summary, because CLIPPER could not open it. "
        "Nothing is quoted from any of them. They say what he does for long videos, not for clips: using them on clips is CLIPPER's "
        "own step, and it is untested on your account."
    )
    headline = "Your plan"
    packs = c.packs()
    if packs:
        headline += ": " + " / ".join(p.label for p in packs)
    sections = (_setup(c), _what_to_clip(c), _each_post(c), _playbook(c), _week(c), _careful(c))
    cited = dict.fromkeys(i.source for s in sections for i in s.items if i.source in REPORTS)
    reports = tuple({**REPORTS[key], "checked": REPORTS_CHECKED_ON} for key in cited)
    return Plan(headline=headline, sections=sections, sources=sources, note=note, reports=reports)
