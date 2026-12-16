"""Niche packs: what a kind of account makes, what to clip from it, and where to look for what is hot.

Not part of upstream. A streamer, a podcaster and a cook have different good moments, different news
to follow and different tags, so "one prompt for everyone" gives all of them the same advice. A pack is
plain data, with no network and no AI, so it behaves the same every time and can be tested.

What a pack is, and how sure it is. Everything in a pack is CLIPPER's own judgment about what usually
makes a good short clip in that kind of content. It is common practice, not measured, and not something
a platform has published. The packs only steer: they pick which news to read, which broad tag to offer,
which clip style to start from and what the plan tells a person to look for. A person's own topics and
what the video itself says always come first.

``match`` turns the free text a person types ("gta 6 gaming", "valorant clutch plays") into the nearest
packs, so nobody has to know the pack names.
"""

from __future__ import annotations

from dataclasses import dataclass

from . import trend_rank

MAX_NICHES = 3


@dataclass(frozen=True)
class Niche:
    id: str
    label: str
    group: str
    blurb: str  # one line for the picker
    style: str  # the clip style to start from: "drama" | "wild" | "podcast" (see gui/commands.py STYLES)
    news: str  # which curated news feeds to read: a key of trend_sources.RSS_FEEDS, or "general" for none
    keywords: tuple[str, ...]  # words in what a person types (or a video title) that point here
    seeds: tuple[str, ...]  # what the topic-based trend sources may be asked about when nothing better is known
    tags: tuple[str, ...]  # broad hashtags for this kind of account, best first (one is used per clip)
    moments: tuple[str, ...]  # what is worth clipping
    angles: tuple[str, ...]  # how a caption can set the clip up without giving the ending away
    watch_out: tuple[str, ...]  # what commonly goes wrong in this kind of content (not legal advice)


def _n(id, label, group, blurb, style, news, keywords, seeds, tags, moments, angles, watch_out) -> Niche:
    return Niche(id, label, group, blurb, style, news, tuple(keywords), tuple(seeds), tuple(tags), tuple(moments), tuple(angles), tuple(watch_out))


MUSIC_WARNING = (
    "Songs playing in the background can get a clip muted, blocked or taken down on some platforms. "
    "Check the audio before you post, or use sound you have the rights to. This is a heads-up, not legal advice."
)

PACKS: tuple[Niche, ...] = (
    _n(
        "gaming-funny", "Gaming: funny and wild moments", "Gaming",
        "Fails, glitches, chaos and big reactions while you play", "wild", "gaming",
        ("gaming", "gamer", "gameplay", "gta", "gta 6", "gta vi", "fortnite", "minecraft", "roblox", "fall guys", "among us", "stream", "streamer",
         "streaming", "twitch", "lets play", "funny moments", "fails", "glitch", "glitches", "chaos", "trolling", "call of duty funny"),
        ("gaming news",),
        ("gaming", "gamer", "gameplay", "streamer"),
        ("a sudden fail, glitch or bit of chaos, and your reaction right after it",
         "a lucky escape, a close call or a clutch win",
         "a funny chat message, donation or bit with a viewer",
         "the moment before a big mistake, so people watch for it"),
        ("set up the chaos and hold back what happens", "ask what they would have done", "a one-line take on how bad it was"),
        (MUSIC_WARNING, "Some game publishers publish rules for streams and clips. Check the one for the game you play."),
    ),
    _n(
        "gaming-competitive", "Gaming: competitive plays", "Gaming",
        "Clutches, aces, comebacks, ranked and tournament moments", "wild", "gaming",
        ("valorant", "apex", "apex legends", "cs2", "csgo", "counter strike", "call of duty", "cod", "warzone", "overwatch", "league of legends",
         "league", "dota", "rocket league", "ranked", "rank", "esports", "clutch", "ace", "1v5", "1v3", "tournament", "scrims", "competitive",
         "fps", "shooter", "speedrun", "pro player"),
        ("esports news",),
        ("gaming", "esports", "clutch", "ranked"),
        ("a clutch (you against several) or an ace",
         "a comeback from far behind",
         "a hype or rage reaction right after a big play or a big loss",
         "a rank-up, a record or another milestone"),
        ("name the odds without the result", "ask whether it was skill or luck", "a bold claim about the play"),
        (MUSIC_WARNING, "Tournament and league footage can belong to the organiser. Clip your own screen and your own commentary."),
    ),
    _n(
        "gaming-story", "Story and horror games, first reactions", "Gaming",
        "Scares, plot twists, boss fights and blind playthroughs", "wild", "gaming",
        ("horror", "scary", "jumpscare", "jump scare", "story game", "first playthrough", "blind playthrough", "first time playing", "rpg",
         "boss fight", "boss", "resident evil", "elden ring", "dark souls", "zelda", "final fantasy", "walkthrough", "playthrough"),
        ("new game releases", "gaming news"),
        ("gaming", "horror", "firstplaythrough", "gamer"),
        ("a jump scare and the scream or laugh after it",
         "a plot twist and your honest reaction",
         "a boss you finally beat after many tries, or a rage quit",
         "a choice in the story that surprised you"),
        ("the moment of dread without the scare", "ask what they would choose", "your first reaction in one line"),
        (MUSIC_WARNING, "Spoilers are the clip: put the surprise in the video, not in the caption."),
    ),
    _n(
        "irl-chatting", "IRL and Just Chatting", "Live and talk",
        "Storytimes, rants, Q&A and real-life moments", "wild", "general",
        ("irl", "just chatting", "storytime", "story time", "storytimes", "vlog", "chatting", "q and a", "qna", "q&a", "rant", "ranting",
         "life updates"),
        ("trending today",),
        ("storytime", "justchatting", "irl", "relatable"),
        ("a story and its payoff (cut the long build-up, keep the turn)",
         "a hot take you say with a straight face",
         "a funny exchange with chat",
         "an honest, emotional moment that people will relate to"),
        ("start in the middle of the story", "ask whether it has happened to them too", "a strong opinion in one line"),
        ("Other people in a story (friends, exes, strangers) did not agree to be a clip. Leave out names, faces and details that identify them.",
         MUSIC_WARNING),
    ),
    _n(
        "reaction", "Reactions and commentary", "Live and talk",
        "Reacting to videos, news, clips and other creators", "wild", "entertainment",
        ("reaction", "reactions", "react", "reacting", "reacts", "commentary", "reviewing", "responds", "response video", "breakdown",
         "watching", "watch along", "watchalong"),
        ("viral videos this week",),
        ("reaction", "reacts", "commentary"),
        ("the second you react (face and voice), not the whole video you react to",
         "a take that people will disagree with",
         "the funniest or most shocking line you respond to"),
        ("the reaction without the thing", "ask whether they agree", "a one-line verdict"),
        ("The video you react to usually belongs to someone else. Keep your own reaction central and the other footage short, and check the rules of the platform and of the creator.",
         MUSIC_WARNING),
    ),
    _n(
        "podcast", "Podcasts and interviews", "Live and talk",
        "A strong opinion, a story or a surprising answer from a conversation", "podcast", "general",
        ("podcast", "podcasts", "interview", "interviews", "conversation", "guest", "episode", "talk show", "panel", "debate", "fireside"),
        ("podcast clips",),
        ("podcast", "podcastclips", "interview"),
        ("one clear opinion said in a few sentences",
         "a story with a turn or a punchline",
         "a surprising answer to a question",
         "a disagreement between two people that stays polite and interesting"),
        ("the question without the answer", "a one-line claim to argue with", "who said it, and what they risked saying"),
        ("Check that a guest is happy with a clip of what they said, especially if it is short enough to change the meaning.",),
    ),
    _n(
        "reality-tv", "Reality TV and pop-culture drama", "Entertainment",
        "Fights, reveals, reunions and the talk around them", "drama", "entertainment",
        ("reality tv", "reality show", "love island", "love is blind", "bachelor", "bachelorette", "real housewives", "big brother", "survivor",
         "drama", "gossip", "celebrity", "celebrities", "tea", "exposed", "beef", "feud", "reunion", "pop culture"),
        ("reality tv news", "celebrity news"),
        ("realitytv", "drama", "popculture", "tea"),
        ("a fight or a clash and the second it starts",
         "a reveal, a callout or a secret coming out",
         "a reaction shot that says everything",
         "a quote that people will repeat"),
        ("who is against whom, without how it ends", "ask whose side they are on", "say something big is exposed without saying what"),
        ("Stick to what is on screen and what is said: never add claims about real people that the clip does not show.",),
    ),
    _n(
        "comedy", "Comedy and skits", "Entertainment",
        "Bits, jokes, sketches, roasts and improv", "wild", "entertainment",
        ("comedy", "comedian", "stand up", "standup", "skit", "skits", "sketch", "improv", "jokes", "joke", "roast", "roasting", "bits", "parody",
         "impressions", "funny"),
        ("comedy clips",),
        ("comedy", "funny", "standup", "skit"),
        ("one joke with its setup, ending right after the laugh",
         "a bit that works without any context",
         "an improvised moment that goes somewhere unexpected"),
        ("set the bit up and leave the punchline out", "a question that makes people finish the joke", "the funniest line as a challenge"),
        ("A joke that needs the minute before it will not work as a clip. Start where the setup starts.", MUSIC_WARNING),
    ),
    _n(
        "sports", "Sports commentary and highlights", "Sports and fitness",
        "Big plays, hot takes, debates and reactions", "wild", "sports",
        ("sports", "sport", "nba", "nfl", "mlb", "nhl", "soccer", "football", "basketball", "baseball", "hockey", "ufc", "mma", "boxing", "wrestling",
         "wwe", "f1", "formula 1", "tennis", "golf", "fantasy football", "fantasy", "hot takes", "play of the game", "athlete"),
        ("sports news today",),
        ("sports", "highlights", "hottake"),
        ("a big play and your reaction to it",
         "a hot take that people will argue with",
         "a debate that gets heated",
         "a prediction, and later whether it came true"),
        ("the claim without the proof", "ask who is right", "the play without the result"),
        ("Broadcast footage and league highlights almost always belong to someone else. Stick to your own commentary, your own screen or footage you have the right to use.",
         MUSIC_WARNING),
    ),
    _n(
        "fitness", "Fitness and health", "Sports and fitness",
        "Lifts, form tips, myths busted and progress", "podcast", "general",
        ("fitness", "workout", "workouts", "gym", "lifting", "weightlifting", "bodybuilding", "running", "marathon", "yoga", "nutrition", "diet",
         "health", "wellness", "crossfit", "calisthenics", "weight loss", "exercise", "training"),
        ("fitness trends",),
        ("fitness", "gym", "workout", "health"),
        ("a record lift or another milestone",
         "a form tip said in one or two sentences",
         "a myth you bust, with the reason",
         "a before-and-after moment that is real"),
        ("the mistake most people make, without the fix", "ask what their routine is", "a number or a result as the hook"),
        ("Health claims can be wrong for someone else: say what you do and what worked for you, not what will work for everyone, and do not promise results.",),
    ),
    _n(
        "cooking", "Cooking and food", "Lifestyle",
        "Recipes, kitchen wins and fails, taste reactions", "podcast", "food",
        ("cooking", "recipe", "recipes", "chef", "food", "baking", "kitchen", "meal prep", "restaurant", "mukbang", "foodie", "taste test", "grilling"),
        ("viral recipes",),
        ("cooking", "recipe", "foodtok", "foodie"),
        ("the moment the dish comes together or falls apart",
         "a taste reaction you cannot fake",
         "one trick that saves time or money, said in a sentence",
         "a mistake and how you fixed it"),
        ("the dish without the secret", "ask whether they would try it", "the one ingredient that changes it"),
        ("Allergy and food-safety details matter. Say them out loud in the video if the recipe depends on them.",),
    ),
    _n(
        "music", "Music and performance", "Lifestyle",
        "Songs, covers, freestyles, beats and the moments around them", "wild", "music",
        ("music", "singer", "singing", "guitar", "piano", "drummer", "dj", "producer", "beat", "beats", "cover", "covers", "rap", "rapper",
         "freestyle", "concert", "band", "song", "songwriter", "live performance"),
        ("new music this week",),
        ("music", "livemusic", "cover", "freestyle"),
        ("the chorus, the drop or the line everyone knows",
         "a freestyle punchline",
         "a mistake you turn into a bit",
         "a first-time reaction to a song or a crowd"),
        ("the first line without the payoff", "ask which song is next", "a challenge to guess the track"),
        ("Covers and songs by other artists are often blocked or muted on some platforms. Your own music is the safest thing to post.",),
    ),
    _n(
        "education-tech", "Education and tech explainers", "Knowledge",
        "How things work, tutorials, reviews and explanations", "podcast", "tech",
        ("tutorial", "tutorials", "explain", "explained", "explainer", "learn", "learning", "coding", "programming", "developer", "python", "javascript",
         "ai", "tech", "technology", "science", "how to", "gadgets", "review", "reviews", "study", "education", "teacher"),
        ("tech news",),
        ("learnontiktok", "tech", "howto", "science"),
        ("one idea explained in under a minute",
         "a surprising fact and the reason behind it",
         "a common mistake and the fix",
         "a demo that shows the result first"),
        ("the surprising result without the explanation", "ask what they got wrong", "a question people think they know"),
        ("Do not state a fact you are unsure of as certain. A wrong clip spreads as fast as a right one.",),
    ),
    _n(
        "business", "Business, money and creator tips", "Knowledge",
        "Lessons, numbers, mistakes and advice from experience", "podcast", "general",
        ("business", "entrepreneur", "startup", "marketing", "finance", "money", "investing", "side hustle", "creator economy", "sales", "career",
         "freelance", "ecommerce", "growth"),
        ("business news",),
        ("business", "entrepreneur", "money", "sidehustle"),
        ("a lesson that cost you something, said plainly",
         "a number or a result that makes people stop",
         "a contrarian opinion with the reason",
         "a mistake you would not repeat"),
        ("the number without the story", "ask whether they agree", "what it cost, in one line"),
        ("Do not promise income or results. Say what happened to you, and that it may not happen to someone else.",),
    ),
)

BY_ID = {n.id: n for n in PACKS}
STYLES = ("drama", "wild", "podcast")  # tests/test_niches.py checks that every pack uses one of these, and that the ids are unique


def get(niche_id: str) -> Niche | None:
    return BY_ID.get(str(niche_id or "").strip().lower())


def match(text: str | None) -> list[Niche]:
    """The packs that fit free text, best first. Empty when nothing fits (a niche CLIPPER has no pack for).

    A keyword counts when it appears as whole words: "ace" matches "an ace in ranked" but not "space". A
    longer phrase counts for more than one word, so "love island" outranks the single word "drama".
    """
    haystack = trend_rank.normalize(text or "")
    if not haystack:
        return []
    scored: list[tuple[int, int, Niche]] = []
    for order, niche in enumerate(PACKS):
        score = 0
        for keyword in niche.keywords:
            key = trend_rank.normalize(keyword)
            if key and trend_rank.mentions(key, haystack):
                score += 1 + key.count(" ")
        if score:
            scored.append((-score, order, niche))
    return [niche for _, _, niche in sorted(scored)]


def resolve(ids: list[str] | tuple[str, ...] | None) -> list[Niche]:
    """The packs for a saved list of ids, in order, without repeats; an id that no longer exists is dropped."""
    found: list[Niche] = []
    for niche_id in ids or ():
        niche = get(niche_id)
        if niche and niche not in found:
            found.append(niche)
    return found[:MAX_NICHES]


def catalogue() -> list[dict[str, str]]:
    """What the app shows when a person picks their niches."""
    return [{"id": n.id, "label": n.label, "group": n.group, "blurb": n.blurb, "style": n.style} for n in PACKS]
