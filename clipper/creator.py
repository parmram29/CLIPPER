"""The person behind the account: what they make, where they post and how they like their posts written.

Not part of upstream. Everything else in CLIPPER used to be the same for everyone except one free-text
niche. This is what lets the same app give a GTA streamer, a podcaster and a cook different things to
clip, different news to read, different hashtags and a plan that fits their week.

It is a small JSON file in the data folder (``.clipper/creator.json``, or ``$CLIPPER_DATA_DIR``). It holds
no secrets. A command line option or ``CLIPPER_NICHE`` / ``CLIPPER_REGION`` still wins over it, so a
one-off run can say something different. Reading it never fails: a missing or damaged file is the same
as an empty one, and a bad value in a hand-edited file is dropped, not fatal.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Mapping

from . import niches

FILE_NAME = "creator.json"
PLATFORMS = {"tiktok": "TikTok", "reels": "Instagram Reels", "shorts": "YouTube Shorts"}

# How many hashtags a clip gets. No platform publishes an ideal number (see plan.py for what each says),
# so this is CLIPPER's own choice: few, because a tag that does not fit the clip does harm (see social.py).
MIN_HASHTAGS, DEFAULT_HASHTAGS, MAX_HASHTAGS = 3, 4, 5
DEFAULT_PLATFORMS = ("tiktok",)
DEFAULT_POSTS_PER_WEEK, MAX_POSTS_PER_WEEK = 5, 21

MAX_TOPICS, TOPIC_CHARS = 6, 40
MAX_AVOID, AVOID_CHARS = 10, 30
ABOUT_CHARS, VOICE_CHARS, CTA_CHARS, REGION_CHARS, BRAND_CHARS = 100, 200, 100, 40, 30

_CONTROL = re.compile(r"[\x00-\x1f\x7f]+")
_SPLIT = re.compile(r"[,\n;]+")


class CreatorError(ValueError):
    """A value that cannot be saved. The message is written for the person, so it is safe to show."""


@dataclass(frozen=True)
class Creator:
    niches: tuple[str, ...] = ()  # ids from niches.py, at most three
    about: str = ""  # free text about the account: "GTA 6, funny and chaotic"
    topics: tuple[str, ...] = ()  # the games, shows or people they cover: what the trend sources are asked about
    region: str = ""  # a country, as free text ("United States", "uk"); what is trending depends on it
    platforms: tuple[str, ...] = DEFAULT_PLATFORMS
    hashtags: int = DEFAULT_HASHTAGS  # per clip
    brand_tag: str = ""  # their own tag (a channel or stream name), put on every clip
    voice: str = ""  # how they talk, in a sentence, so captions sound like them
    avoid: tuple[str, ...] = ()  # words or tags that must never appear
    call_to_action: str = ""  # what a pinned comment can point to ("Full stream on my channel")
    posts_per_week: int = DEFAULT_POSTS_PER_WEEK
    # kept for the file's sake: which keys were present, so "never saved" is different from "saved the defaults"
    saved: bool = field(default=False, compare=False)

    # -- what the rest of CLIPPER asks for ------------------------------------------------------

    def packs(self) -> list[niches.Niche]:
        return niches.resolve(self.niches)

    def is_empty(self) -> bool:
        return not (self.niches or self.about or self.topics or self.brand_tag or self.voice or self.avoid or self.call_to_action or self.region)

    def niche_text(self) -> str:
        """The account's niche in words, for a caption prompt: what they wrote, else the names of the packs they picked."""
        return self.about or " / ".join(p.label for p in self.packs())

    def search_text(self) -> str:
        """What to search the news and search suggestions for when nothing about the video itself is known: what they wrote, their
        first topics, or else what the pack they picked suggests."""
        return self.about or ", ".join(self.topics[:2]) or next((p.seeds[0] for p in self.packs() if p.seeds), "")

    def direction_text(self) -> str:
        """The moments that suit their niches, written as a line they can put in the "what to look for" box. Offered, never
        applied on its own: a direction outranks everything else the highlight finder knows, so the person has to choose it."""
        moments: list[str] = []
        for pack in self.packs():
            for moment in pack.moments[:3]:
                if moment not in moments:
                    moments.append(moment)
        return ("Prefer these kinds of moments: " + "; ".join(moments[:5]) + ".")[:500] if moments else ""

    def news_category(self) -> str | None:
        """Which curated news feeds fit them, or None to decide from the words (see trend_sources.category_for)."""
        packs = self.packs()
        return packs[0].news if packs else None

    def suggested_style(self) -> str | None:
        packs = self.packs()
        return packs[0].style if packs else None

    def broad_tags(self) -> tuple[str, ...]:
        """The wide tags that suit their niches, best first, without repeats."""
        tags: list[str] = []
        for pack in self.packs():
            for tag in pack.tags:
                if tag not in tags:
                    tags.append(tag)
        return tuple(tags)

    def as_dict(self) -> dict[str, Any]:
        return {
            "niches": list(self.niches), "about": self.about, "topics": list(self.topics), "region": self.region,
            "platforms": list(self.platforms), "hashtags": self.hashtags, "brand_tag": self.brand_tag, "voice": self.voice,
            "avoid": list(self.avoid), "call_to_action": self.call_to_action, "posts_per_week": self.posts_per_week,
        }


# ---------------------------------------------------------------------------
# Cleaning what a person typed
# ---------------------------------------------------------------------------


def _line(value: Any, limit: int, what: str, *, strict: bool) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        if strict:
            raise CreatorError(f"{what} must be text.")
        return ""
    text = " ".join(_CONTROL.sub(" ", value).split())
    if len(text) > limit:
        if strict:
            raise CreatorError(f"{what} is too long: keep it under {limit} characters.")
        text = text[:limit].rstrip()
    return text


def _items(value: Any, limit: int, chars: int, what: str, *, strict: bool, lower: bool = False) -> tuple[str, ...]:
    if value is None or value == "":
        return ()
    if isinstance(value, str):
        value = _SPLIT.split(value)
    if not isinstance(value, (list, tuple)):
        if strict:
            raise CreatorError(f"{what} must be a list.")
        return ()
    out: list[str] = []
    for raw in value:
        text = _line(raw, chars, what, strict=strict)
        if lower:
            text = text.lstrip("#").lower()
        if text and text.lower() not in (o.lower() for o in out):
            out.append(text)
    if len(out) > limit:
        if strict:
            raise CreatorError(f"{what}: add at most {limit}.")
        out = out[:limit]
    return tuple(out)


def _whole(value: Any, low: int, high: int, default: int, what: str, *, strict: bool) -> int:
    if value is None or value == "":
        return default
    number: int | None = None
    if isinstance(value, int) and not isinstance(value, bool):
        number = value
    elif isinstance(value, str):
        text = value.strip()
        # isdecimal, not isdigit: "²" is a digit that int() refuses. The length cap keeps int() away from absurd input.
        if text.isdecimal() and len(text) <= 6:
            number = int(text)
    if number is None or not low <= number <= high:
        if strict:
            raise CreatorError(f"{what} must be a whole number from {low} to {high}.")
        return default
    return number


def _tag(value: Any, *, strict: bool) -> str:
    text = _line(value, 80, "Your own hashtag", strict=strict).lstrip("#").lower()
    if text and not re.fullmatch(r"\w{2,%d}" % BRAND_CHARS, text):
        if strict:
            raise CreatorError(f"Your own hashtag can only be letters, numbers and underscores, up to {BRAND_CHARS} of them.")
        return ""
    return text


def clean(raw: Mapping[str, Any] | None, *, strict: bool = True) -> Creator:
    """A ``Creator`` from what a form or a file holds. Strict (the app saving): the first bad value raises
    ``CreatorError``. Not strict (reading a file): a bad value is dropped and the rest is kept."""
    raw = raw if isinstance(raw, Mapping) else {}
    unknown = [k for k in raw if k not in Creator.__dataclass_fields__ or k == "saved"]
    if unknown and strict:
        raise CreatorError(f"I don't know the setting {str(unknown[0])[:40]!r}.")

    ids = raw.get("niches")
    if ids is None:
        ids = []
    if isinstance(ids, str):
        ids = _SPLIT.split(ids)
    if not isinstance(ids, (list, tuple)):
        if strict:
            raise CreatorError("The niches must be a list.")
        ids = []
    chosen: list[str] = []
    for item in ids:
        if not isinstance(item, str):
            if strict:
                raise CreatorError("The niches must be a list of names.")
            continue
        niche_id = item.strip().lower()
        if not niche_id:
            continue
        if niches.get(niche_id) is None:
            if strict:
                raise CreatorError(f"I don't know the niche {niche_id[:40]!r}.")
            continue
        if niche_id not in chosen:
            chosen.append(niche_id)
    if len(chosen) > niches.MAX_NICHES:
        if strict:
            raise CreatorError(f"Pick at most {niches.MAX_NICHES} niches.")
        chosen = chosen[: niches.MAX_NICHES]

    platforms_raw = raw.get("platforms")
    if isinstance(platforms_raw, str):
        platforms_raw = [part for part in _SPLIT.split(platforms_raw) if part.strip()]
    elif platforms_raw is not None and not isinstance(platforms_raw, (list, tuple)):
        if strict:
            raise CreatorError("The places you post to must be a list.")
        platforms_raw = None
    platforms: list[str] = []
    for item in platforms_raw or []:
        key = item.strip().lower() if isinstance(item, str) else ""
        if key not in PLATFORMS:
            if strict:
                raise CreatorError("The places you post to can be TikTok, Instagram Reels and YouTube Shorts.")
            continue
        if key not in platforms:
            platforms.append(key)
    if not platforms:
        if strict and platforms_raw is not None:
            raise CreatorError("Pick at least one place you post to.")
        platforms = list(DEFAULT_PLATFORMS)

    return Creator(
        niches=tuple(chosen),
        about=_line(raw.get("about"), ABOUT_CHARS, "What your account is about", strict=strict),
        topics=_items(raw.get("topics"), MAX_TOPICS, TOPIC_CHARS, "Topics", strict=strict),
        region=_line(raw.get("region"), REGION_CHARS, "Your country", strict=strict),
        platforms=tuple(platforms),
        hashtags=_whole(raw.get("hashtags"), MIN_HASHTAGS, MAX_HASHTAGS, DEFAULT_HASHTAGS, "Hashtags per clip", strict=strict),
        brand_tag=_tag(raw.get("brand_tag"), strict=strict),
        voice=_line(raw.get("voice"), VOICE_CHARS, "How you talk", strict=strict),
        avoid=_items(raw.get("avoid"), MAX_AVOID, AVOID_CHARS, "Words to avoid", strict=strict, lower=True),
        call_to_action=_line(raw.get("call_to_action"), CTA_CHARS, "Your call to action", strict=strict),
        posts_per_week=_whole(raw.get("posts_per_week"), 1, MAX_POSTS_PER_WEEK, DEFAULT_POSTS_PER_WEEK, "Posts per week", strict=strict),
        saved=True,
    )


# ---------------------------------------------------------------------------
# The file
# ---------------------------------------------------------------------------


def path(env: Mapping[str, str] | None = None, base: str | Path | None = None) -> Path:
    """Where it lives: ``$CLIPPER_DATA_DIR`` if set, else ``.clipper``. A relative folder is relative to ``base`` when given
    (the app passes its project folder, which is where every job runs from), else to the folder CLIPPER runs from."""
    env = os.environ if env is None else env
    folder = Path(" ".join(str(env.get("CLIPPER_DATA_DIR") or "").split()) or ".clipper").expanduser()
    if base is not None and not folder.is_absolute():
        folder = Path(base) / folder
    return folder / FILE_NAME


def load(env: Mapping[str, str] | None = None, base: str | Path | None = None) -> Creator:
    """The saved profile, or an empty one. Never raises."""
    try:
        data = json.loads(path(env, base).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return Creator()
    return clean(data if isinstance(data, Mapping) else {}, strict=False)


def save(creator: Creator, env: Mapping[str, str] | None = None, base: str | Path | None = None) -> Path:
    """Write it, replacing the old file in one step so a crash cannot leave half a profile."""
    target = path(env, base)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".creator-", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(replace(creator, saved=True).as_dict(), handle, indent=2, ensure_ascii=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target


def forget(env: Mapping[str, str] | None = None, base: str | Path | None = None) -> bool:
    """Delete the saved profile. True if there was one; nothing to delete is fine."""
    try:
        path(env, base).unlink()
    except FileNotFoundError:
        return False
    return True
