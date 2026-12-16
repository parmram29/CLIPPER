## Copyright

Original pipeline: Copyright (c) 2026 Aji Prakoso, MIT License (see LICENSE).
Additions and modifications: Copyright (c) 2026 Parmanand Ramcharran.

# CLIPPER

Turn a long video into vertical clips for TikTok, Reels and Shorts, from the command line or from a point-and-click app on your own computer.

Give it a YouTube link, a video file (a stream recording, say) or a video from your Google Drive. It reads or listens to what's said, asks an AI model which moments are worth clipping, cuts them to 9:16, adds word-by-word captions and a hook line, and writes a title, caption and hashtags for each clip. Tell it once what you make (**My plan**) and the moments it looks for, the hashtags, the trends it reads and a weekly posting plan fit you. When it's done, everything is in one folder you can AirDrop to your phone.

> **Built on top of an existing project.**
> CLIPPER isn't written from scratch. It's built on top of
> [yt-short-clipper](https://github.com/jipraks/yt-short-clipper) by Aji Prakoso
> ([@jipraks](https://github.com/jipraks)), which is MIT licensed. The core of the video pipeline is
> theirs: grabbing a section of a video, picking highlights with an AI model, face-tracked cropping,
> burned-in captions and hook text. The original is a Windows desktop app. This repo keeps its Python
> pipeline, drops the app, and adds a command line, long-video handling, a different clip-picking prompt,
> captions and hashtags, and ways to review and export the results. [Credits and license](#credits-and-license)
> spells out exactly what came from where.

## What happens when you run it

1. It gets the words. For a YouTube link that's the video's captions, with word timings. For a file or a Drive video it listens to the sound (speech-to-text).
2. An AI model reads the transcript and picks the best moments, each one to two minutes long, and scores how likely people are to watch, share and argue about them.
3. It downloads just those sections (not the whole video) and crops them to vertical.
4. It burns in word-by-word captions and a hook line at the start.
5. It writes a cover title, three caption options, hashtags, search keywords and a pinned comment for each clip.
6. If you ask, it copies the finished clips into one folder.

A YouTube link needs captions on YouTube; auto-generated ones are fine. A video file or a Drive video needs none, because CLIPPER listens to it: that needs a speech-to-text key or a free local model, see [Videos without captions](#videos-without-captions-files-and-google-drive). A YouTube link with no captions at all still fails: CLIPPER doesn't listen to those yet.

## Quick start

You need Python 3.11 or newer, and `ffmpeg` (with libass) on your PATH. On a Mac that's `brew install ffmpeg`.

```bash
git clone https://github.com/parmram29/CLIPPER
cd CLIPPER
bash setup.sh
source .venv/bin/activate
```

`setup.sh` makes a virtual environment, installs everything (prebuilt packages only, nothing is compiled), creates a `.env` file for you to fill in, and ends with a health check. Face tracking is optional, and the script skips it with a short note if your machine can't install it (more on that under [Troubleshooting](#troubleshooting)).

### Fill in `.env`

You need at least your AI key.

| Setting | What it's for |
|---|---|
| `CLIPPER_API_KEY` | Your Claude key from the [Claude Console](https://platform.claude.com/settings/keys). It starts with `sk-ant-`. Required. |
| `CLIPPER_MODEL` | Which Claude model. The default is `claude-opus-5-5`. `claude-sonnet-5-5` costs about half as much per token and `claude-haiku-5-5` about a fortieth. Optional. |
| `CLIPPER_EFFORT` | How hard Claude thinks before it answers: `low`, `medium`, `high`, `xhigh` or `max`. Optional. Left empty it uses the model's own default (`medium` on `claude-opus-5-5` and `claude-haiku-5-5`, `high` on most others). `low` makes Claude think less, which is quicker and cheaper; `high` and above think more. |
| `CLIPPER_MAX_FPS` | Frames per second a clip keeps. The default is `30`: 60 fps footage is thinned to 30, which halves the work. `off` keeps the source's rate. Optional. |
| `CLIPPER_MAX_HEIGHT` | The tallest video to download for a clip. The default is `720` for the centered layout and `1080` otherwise. Set `1080` for the sharpest centered clips. Optional. |
| `CLIPPER_NICHE` | What your account is about, like `reality TV drama`. Optional. Used for captions and for what the trend sources are asked about. Beats what you saved in **My plan** for one run. |
| `CLIPPER_REGION` | Where your audience is, like `United States`. Optional. Picks the country for Google Trends and news. Beats **My plan**'s country. |
| `CLIPPER_DATA_DIR` | Where CLIPPER keeps your Google sign-in and your **My plan** profile. Default `.clipper` in the project folder. Optional. |

The key is for Anthropic's API, which is billed separately from a Claude.ai subscription: make the key in the Console and add a few dollars of credit there. (Claude Max, Ultra and Team plans include monthly API credits that you claim by linking a Console organization to the plan; Free and Pro plans don't. See [API credits for subscribers](https://platform.claude.com/docs/en/about-claude/api-credits-for-subscribers).) Prices are per million tokens: `claude-opus-5-5` is $4 in and $20 out, `claude-sonnet-5-5` $2 and $10, `claude-haiku-5-5` $0.10 and $0.50 (for prompts up to 100,000 tokens), as listed on Anthropic's [pricing page](https://platform.claude.com/docs/en/about-claude/pricing) on 2026-11-20. Claude thinks before it answers, and that thinking is billed as output tokens. After every run CLIPPER prints the real token counts (`AI token usage`), so you can work out what a run cost.

### Your own key, what a run costs, and the $2.99 question

CLIPPER runs on your computer with **your own Claude key**: you pay Anthropic directly for what you use, and the key goes nowhere but to Anthropic. You can paste it into the app's **Setup** page instead of editing `.env`, and choose the model there.

What a run costs, for finding the moments and writing the captions of 8 clips. This is an **estimate, not a measurement**: Anthropic's prices from the page linked above, a made-up transcript of the stated length (random words at 150 a minute, cut into lines and windows by CLIPPER's own code, with its real prompt), 3.6 characters per token, and 2,000 thinking tokens per call. It has not been checked against a real bill.

| Video | Opus 5.5 (default) | Sonnet 5.5 | Haiku 5.5 |
|---|---|---|---|
| 1 hour | $1.01 | $0.50 | $0.03 |
| 3 hours | $1.61 | $0.80 | $0.04 |
| 6 hours | $2.50 | $1.25 | $0.06 |

If Claude thinks as long as CLIPPER lets it (12,000 tokens per call), 3 hours on Opus comes to about $4.81. Listening to a recording is billed separately by the speech service, or is free with local Whisper. After every run CLIPPER prints the real token counts, so you can check these numbers against your own usage. Sonnet and Haiku are cheaper but have **not** been tried on finding moments: run one video on each and compare before you trust them.

**A hosted plan ("$2.99 a month, no key needed") is not built.** Bring-your-own-key is what exists. A paid plan would need things this project doesn't have: accounts, a payment provider, a server that holds the key and counts each person's use, and caps. And the numbers above say the price would only work with a cheaper default model: one 3-hour stream costs about $1.61 on Opus (up to about $4.81), against $2.99 a month before payment fees and server costs, so a streamer who goes live a few times a week would cost many times the fee. On Haiku the AI cost would be pennies, but whether Haiku picks good moments is untested. (Card fees of about 2.9% plus 30 cents per charge are from memory, not checked.) The sensible order is to test Haiku and Sonnet on real streams first, then decide.

**Using a different AI service.** Any OpenAI-compatible service still works (Alibaba's Qwen, OpenAI, a local server). Put that service's own key in `CLIPPER_API_KEY`, and set `CLIPPER_BASE_URL` to its address and `CLIPPER_MODEL` to its model. For Alibaba (Singapore) that's `CLIPPER_BASE_URL=https://dashscope-intl.aliyuncs.com/compatible-mode/v1` and `CLIPPER_MODEL=qwen-plus`; Alibaba keys belong to a region, and a Beijing key needs `https://dashscope.aliyuncs.com/compatible-mode/v1`.

A Claude key is only ever sent to Anthropic. If `.env` still holds an address or model from another service and your key starts with `sk-ant-`, CLIPPER ignores those two lines, tells you so (in `clipper doctor` and at the start of a run), and uses Claude; you can delete the old lines. `CLIPPER_PROVIDER=anthropic` is only for pointing Claude at a gateway of your own.

### Add your YouTube cookies

YouTube may refuse to serve a video unless the request looks like it comes from a logged-in browser. So CLIPPER wants a `cookies.txt` exported from one. A browser extension such as "Get cookies.txt LOCALLY" can do it. Export for youtube.com only, not for all sites, and save the file as `cookies.txt` in the project folder.

That file is a copy of your logged-in session, so treat it like a password. It's git-ignored, but don't share it, and consider using a separate YouTube account for this.

### Check your setup

```bash
clipper doctor --check-ai
```

This checks ffmpeg, the Python libraries, your cookies, and your AI key (with one tiny test call). Anything marked `[FAIL]` needs fixing. `[WARN]` lines are optional extras.

### Make your first clips

```bash
clipper run "https://www.youtube.com/watch?v=..." --top 3 --export --open
```

That finds highlights, renders the best three, writes their captions and hashtags, copies the clips into a folder on your Desktop, and opens it. The clips are also kept under `out/sessions/<date-time>/clips/`.

### Or use the app (no typing)

Once it's set up you don't need the Terminal. In Finder, open the CLIPPER folder and double-click **`CLIPPER.command`**. A window opens (leave it open) and your browser shows the app:

1. Paste a YouTube link.
2. Pick a style (drama and fights, funny and wild, or podcasts), how many clips you want, or tick "Let me choose the moments myself" to see everything it found first.
3. Watch the progress. When it's done, each clip has a player, its captions and hashtags with Copy buttons, and (green) the hashtags that came from what's trending right now.
4. "Copy to Desktop folder" makes the folder you AirDrop from.

The first time, `CLIPPER.command` sets itself up (a few minutes, needs internet), and it repairs itself if you move the folder. If macOS says the file "can't be opened because Apple cannot check it", right-click it, choose Open, and confirm once. To stop CLIPPER, close that window. The **Setup** page checks that everything is ready and shows how each trend source is doing.

For a shortcut on the Desktop, right-click `CLIPPER.command`, choose **Make Alias**, and drag the alias there. A shortcut made with `ln -s` works too. A plain *copy* of the file can only find the app if the folder is `~/CLIPPER` (or `Documents`, `Desktop` or `Downloads`, or named in `CLIPPER_HOME`); otherwise it says so and stops.

Under the hood the app runs the same `clipper` commands, so it and the Terminal never disagree. It runs only on your computer (it listens on `127.0.0.1`, never the network), lets in only the browser tab the launcher opened, and needs nothing beyond what CLIPPER already uses. From a Terminal, `clipper gui` starts it too.

### Videos without captions: files and Google Drive

A YouTube link comes with captions. A recording on your computer, or a video in your Drive, doesn't, so CLIPPER listens to it. Pick one way:

| Way | Set up | Cost |
|---|---|---|
| A speech-to-text service (OpenAI or Groq) | Put its key in `CLIPPER_STT_API_KEY`, or in the app's **Setup** page, which fills in the address and model for you | Billed by that service. Their prices weren't reachable when this was written, so check them. |
| Whisper on your own computer | `pip install faster-whisper` (or `pip install "clipper[stt]"`) | Free, private, slower on a laptop. The first use downloads a model. |

Your Claude key is never sent to a speech service: it has its own key. A long recording is split into pieces and each finished piece is saved, so if it stops at 90% it carries on from there and you aren't charged twice. The finished transcript is kept for the next run on the same file.

```bash
clipper run ~/Movies/friday-stream.mp4 --top 5
clipper run drive:<file id> --top 5        # a file in your Google Drive (or paste its share link)
```

In the app, the **Video file** tab takes a recording from your computer and the **Google Drive** tab lists your Drive videos. A copy is kept under `out/uploads/`, so you can delete it from the Setup page when you're done.

The settings, all optional (full descriptions in `.env.example`): `CLIPPER_STT` (`auto`, `api`, `local` or `off`), `CLIPPER_STT_API_KEY`, `CLIPPER_STT_BASE_URL`, `CLIPPER_STT_MODEL`, `CLIPPER_STT_LOCAL_MODEL`, `CLIPPER_STT_DEVICE`, `CLIPPER_LANGUAGE` (the spoken language as a two-letter code like `en`, if it isn't detected correctly) and `CLIPPER_AUDIO_TRACK` (which sound track of a recording to listen to: 0 is the first, 1 the second, which is where some stream recordings keep your voice).

**Not checked:** I couldn't reach OpenAI's or Groq's documentation from where this was built. The service addresses and model names CLIPPER fills in (OpenAI `https://api.openai.com/v1` with `whisper-1`; Groq `https://api.groq.com/openai/v1` with `whisper-large-v3-turbo`) are from memory, and no real speech service was ever called: the listening code is tested against a stand-in. If one of them is wrong, the app shows the service's own error and you can type the right address in `.env`.

### Google Drive (optional)

Only needed if your recordings live in Drive, or if you want to send clips to YouTube (the setup below serves both). **Why you need a Google Cloud project at all:** Google lets a program sign in to an account only if the program is registered with Google first. CLIPPER runs on your own computer, so you register your own private copy (that is all these steps do). CLIPPER signs in the way Google documents for programs that run on your own computer (an OAuth "Desktop app" client, PKCE, a redirect back to `127.0.0.1`) and asks only to **view** your files (`drive.readonly`): it can't change or delete anything. It never sees your Google password, and the sign-in is kept in `.clipper/google_token.json`, readable only by you. You make the client once, about five minutes:

1. Go to [console.cloud.google.com](https://console.cloud.google.com) and make a project (any name).
2. APIs & Services, then Library: turn on **Google Drive API** (to pick videos from Drive) and **YouTube Data API v3** (to send clips to YouTube). Turn on only the one you want if you only want one.
3. OAuth consent screen: choose **External**, fill in the app name and your email, and under **Test users** add your own Google address (and a friend's, if they'll use it too).
4. Credentials, then Create credentials, then **OAuth client ID**, type **Desktop app**.
5. Put the client ID and secret in the app's **Setup** page (or `.env`: `CLIPPER_GOOGLE_CLIENT_ID` and `CLIPPER_GOOGLE_CLIENT_SECRET`).
6. Press **Connect** in the app, or run `clipper drive login`. Google says the app isn't verified, which is expected for your own app: choose Advanced, then Continue.

`clipper drive ls` lists your videos, `clipper drive get` downloads one, `clipper drive logout` disconnects and tells Google to forget the permission.

**What was and wasn't checked.** Checked: the sign-in code reproduces the worked example in RFC 7636 (the PKCE standard), the addresses and field names match Google's published discovery documents for sign-in and for the Drive API (both fetched), and the whole flow runs against a stand-in Google on this computer, including a refused sign-in, a stolen or repeated `state`, a refresh, and a download that breaks half-way and resumes. **Not checked:** a real sign-in, and the Cloud Console steps above and Google's rules (a "testing" app is limited to 100 test users and its sign-in expires after about a week; a published app that asks for `drive.readonly` needs Google's review). Those are from memory because Google's help pages weren't reachable from here.

### YouTube Shorts (optional)

Every clip CLIPPER makes is vertical and 58 to 120 seconds, and each one comes with a ready-made **YouTube Shorts title, description and tags** (copy buttons in the app, or `clipper youtube preview`). That needs no setup. If you also want CLIPPER to **send** the clip to your own channel, connect YouTube once:

1. Make the Google project and the client ID as in the Google Drive steps above (steps 1 to 5; in step 2 turn on **YouTube Data API v3**, and the Drive API too only if you want Drive). If you already did that for Drive, open APIs & Services, then Library, in the same project and turn on **YouTube Data API v3**.
2. On the OAuth consent screen, check that the Google account that owns your channel is under **Test users**. The same client ID and secret are used: there is nothing new to copy.
3. Press **Connect YouTube** on the app's Setup page, or run `clipper youtube login`. Google words the permission "Manage your YouTube videos". CLIPPER asks only for that one permission (`youtube.upload`), and the only YouTube call it makes with it is the upload (a test checks that).
4. Under a made clip, choose who can watch it and press **Send to YouTube**, or run `clipper youtube upload out/sessions/<session> --clip 1`.

The rules it keeps, because CLIPPER cannot take a post back from your channel:

- **Nothing is sent unless you press the button for that clip** (or run the command for it). No other part of CLIPPER can start an upload, and a test checks that too.
- **Private unless you choose otherwise.** Public needs a second click in the app and `--confirm-public` on the command line. The choice is never remembered for next time. Google's description of the API says a video uploaded with no privacy setting is public, so CLIPPER always sends one.
- **Your subscribers aren't notified** unless you add `--notify`.
- **A clip that was sent isn't sent again** unless you say so ("Send another copy" in the app, `--again` on the command line). A note of what was sent is kept in `out/sessions/<session>/youtube/clip_NNN.json`.
- **What YouTube says is what you see.** If YouTube makes a video private whatever was asked, CLIPPER shows that, not what it asked for.
- **It carries on after a dropped connection.** The video goes up in pieces, and a failed piece is asked about ("how much do you have?") and sent again from there.
- **Not set for you:** "made for kids" (Google says the channel owner designates that) and the altered or synthetic content label. The video starts private, so check Audience and the other details in YouTube Studio before you make it public.
- **The sign-in** is kept in `.clipper/youtube_token.json` (readable only by you, git-ignored), separate from Google Drive's, so either can be disconnected without touching the other. `clipper youtube logout` or the Disconnect button also tells Google to forget the permission.

```bash
clipper youtube login                                  # connect (opens your browser; --no-browser prints the address instead)
clipper youtube preview out/sessions/<session> --clip 1   # show the title, description and tags. Sends nothing.
clipper youtube upload  out/sessions/<session> --clip 1   # private by default; --privacy unlisted|public, --confirm-public, --notify, --again
```

**What was and wasn't checked.** Checked, from Google's own published description of the YouTube Data API (fetched on 12 December 2026, revision 20261210): the title (100 characters), description (5,000) and tags (500 in all, counted the way Google says, with no `<` or `>`) limits, the resumable upload address and steps, the wording of the `youtube.upload` permission, that no privacy setting means public, that videos from unverified projects are not forced private, and that a project is allowed 100 uploads a day by default. The whole path (sign-in, an upload in pieces, a dropped connection, a refused request, an expired sign-in, a quota refusal) is run against a stand-in YouTube on this computer, and in a real browser. **Not checked:** a real upload to a real channel was never run, and YouTube's own help pages weren't reachable from here. So these are from memory: the address that opens a video in YouTube Studio, that a clip of up to three minutes is shown as a Short (AutoClip's table of platform limits says so, YouTube's pages weren't read), the exact wording of YouTube's error reasons, the Cloud Console steps above, and that a project still in "testing" has to be reconnected about every seven days.

## Make it fit you: My plan

Open **My plan** in the app (or use `clipper me`). Tell CLIPPER once what you make and the rest of the app follows. All of it is optional and stays on your computer, in `.clipper/creator.json` (no secrets in it):

- **Up to three niches** from 14 ready-made ones: gaming (funny, competitive, story and horror), IRL and Just Chatting, reactions, podcasts, reality TV, comedy, sports, fitness, cooking, music, tech and education, business. Each is plain data in `clipper/niches.py`: what usually makes a good clip in that kind of content, a broad hashtag, how to set a caption up, what to be careful about, and which news feeds to read. They're CLIPPER's own judgment of common practice, labelled that way, not measured and not something a platform has published.
- **What you cover** (GTA 6, Fortnite): the news and search sources are asked about these, not only about the video's title (a stream's title rarely says what's in it).
- **Your country**, **your own hashtag** (put on every clip), **how you talk**, **words to never use**, **what your pinned comment points to**, **where you post** and **how many hashtags** (3 to 5, default 4).

What changes when you do: captions are written in your voice, with your tag and without the words you banned; the trend sources are asked about your topics and read the news feeds that fit your niche; the new-clips page starts on the style that suits your niche; and **My plan** shows a plan built from your answers: what to clip, how to write each post, a weekly routine, and what to be careful about. A flag or setting you give for one run (`--niche`, `CLIPPER_NICHE`, `--region`) still beats what's saved.

**Every line of the plan says how sure it is**: *Platform guidance* (something a platform said, with a link to the page), *Common practice* (what people who make this content repeat; nobody has proved it), *CLIPPER's starting point* (a number or choice made here so there's somewhere to start; no platform publishes an ideal number of hashtags or posts) or *A way to find out* (a method for learning what works on your own account, which is the part that matters most). The section about MrBeast adds two more: *Reported, not verified* (a blogger's write-up of a leaked document, which CLIPPER has not seen itself) and *Said by his team* (an interview YouTube published), each with a link, a note on how far to trust it and whether CLIPPER opened the page ([below](#what-mrbeast-is-reported-to-do-and-what-clipper-does-about-it)). The platform lines come from a web search's summary of three pages (TikTok's newsroom, Instagram for Creators and YouTube Help). **I couldn't open those pages from where this was built**, so the plan quotes no wording and links to each page: open them and check, because pages change. The same plan prints from the Terminal with `clipper plan`.

```bash
clipper me --niches gaming-funny --topics "GTA 6, Fortnite" --country "United States" --brand-tag MyStream --platforms tiktok,shorts
clipper me --list        # the niches you can pick
clipper plan
```

### Sharing it with a friend

There's no hosted CLIPPER and no CLIPPER account: each person runs their own copy on their own computer with their own keys, which also means their videos, their Google sign-in and their key stay on their computer. To set a friend up: they install it ([Quick start](#quick-start)), paste their own Claude key and a speech-to-text key on the Setup page, fill in **My plan**, and drop in their recordings. For Google Drive they either make their own client (the six steps above) or you add their Google address as a test user on yours and share its client ID and secret with them. Those two options are from memory of Google's rules, not checked here.

## Streamer guide: from one long recording to a week of posts

This is the routine CLIPPER is built around.

1. **Once:** fill in **My plan** (a minute). It decides what the rest of this uses.
2. **After every stream:** drop the recording into the **Video file** tab, or pick it from **Google Drive**, or run `clipper run path/to/stream.mp4 --top 5`. Long recordings are fine.
3. **The first few times, choose the moments yourself.** Tick "Let me choose the moments myself" to see everything it found with its reasons. Your taste decides; the AI's score is only an opinion.
4. **Copy each clip's three captions** (a tease, a question and a hot take), its few hashtags and its pinned comment, or use "Copy to Desktop folder" and AirDrop the clips to your phone.
5. **Spread the week.** Post about as many clips as your plan says, a few a day, rather than all at once.
6. **Once a week, look at your own numbers.** Compare each clip with your own last ten, not with other creators. Change one thing at a time (the tease caption on some clips, the question on others) and give each version five or more clips before deciding. One clip proves nothing.
7. **Feed what you learn back in.** Write it in the box that says what to look for ("more reactions, shorter setups"), or press "Fill in from my niche" to start from the moments your niche usually makes good.

## Commands

| Command | What it does |
|---|---|
| `clipper gui` | Opens the point-and-click app in your browser (same as double-clicking `CLIPPER.command`). |
| `clipper doctor` | Checks your setup. Add `--check-ai` to test the AI key. |
| `clipper me` / `clipper plan` | See or change who you are (niches, topics, country, hashtags) and print your plan. `clipper me --list` shows the niches. |
| `clipper drive login` / `ls` / `get` / `logout` / `status` | Connect Google Drive, list your videos, download one, disconnect. |
| `clipper youtube login` / `preview` / `upload` / `logout` / `status` | Connect YouTube, show or send a made clip as a Short (private unless you say), disconnect. |
| `clipper find URL` | Picks highlights and saves them as a session. `URL` can also be a video file, or `drive:<id>` for a file in your Drive. |
| `clipper process SESSION` | Renders clips from a saved session. |
| `clipper run URL` | `find` and `process` in one go. Takes the same kinds of source as `find`. |
| `clipper social SESSION` | Writes (or rewrites) titles, captions and hashtags. |
| `clipper export SESSION` | Copies finished clips into one folder, each with a matching `.txt` of its captions and hashtags. |
| `clipper check SESSION` | Checks that most of the picks are drama scenes (6 of 8 by default). Add `--rejudge` to score picks you already have. Exit status 1 if it fails. |
| `clipper review SESSION` | Writes a spreadsheet so you can rate the picks. |
| `clipper eval review.csv` | Compares your ratings with the AI's scores. |
| `clipper trends` | Shows the trends captions use. `--live` reads the live sources now and says how each went; `--init-sites` lets you add trend websites; `--diagnose` tests the AI web search. |

Options you'll probably want:

- `--direction "skip the intro; use 12:30 - 13:40"` steers the AI. A clock range you spell out is used exactly.
- `--clips 8` is how many highlights to ask for (default 5). `--top 3` is how many to render.
- `--pick 1,3-4` renders specific clips from a saved session. Clips that are already rendered are skipped on a re-run.
- `--reframe` controls how 16:9 becomes 9:16. `auto` (the default) uses face tracking if it's installed and a centered crop if not. You can also say `face`, `centered`, or `original` to keep the source framing. For centered clips, `--background blurred` (default) puts a blurred copy of the video behind it, and `black` gives plain bars.
- `--export`, `--export-to DIR` and `--open` copy the finished clips somewhere handy.
- `--no-captions`, `--no-hook` and `--no-social` skip those steps.

## How it picks clips

The default profile, `viral`, looks for the moments that stop a thumb: drama and beef, arguments, scandal and secrets, wild stories, WTF moments, funny punchlines, roasts and insults, spicy-but-appropriate moments (innuendo, getting caught, never explicit), and cliffhangers. Every clip has to contain a confrontation, an accusation or insult, someone being caught out, a shocking reveal, a WTF moment, or a punchline that lands, and it has to open on that line. Two people calmly talking about feelings or what they want in a partner is not a clip, however sweet. It steers clear of slurs aimed at groups, graphic violence, explicit sexual content, and private information.

Every pick gets a 1 to 10 score from a fixed rubric (hook, intensity, surprise, shareability, clean ending) and a category. The score is the AI's opinion. [Rating the picks](#rating-the-picks) shows how to find out whether its taste matches yours.

`--profile podcast` is the original prompt from yt-short-clipper, tuned for podcasts. `--prompt-file my-niche.txt` swaps in your own. It has to contain `{transcript}` and `{num_clips}`, and `clipper/viral_prompt.py` is a good place to start.

Clips come out around one to two minutes long. The original project only keeps picks of 58 to 120 seconds, and a few seconds of padding get added around each.

The AI is told to return 60 to 120 seconds, but smaller models often hand back just the moment itself, 10 to 40 seconds. On the first real episode it was tried on, all 21 picks were that short, and the run ended with "No valid highlights found". So CLIPPER now widens a short pick with the conversation around it, to roughly 70 to 80 seconds: at most 3 seconds go before the moment and the rest after it (the fallout), so the clip still opens on the line the AI chose as its hook, and both ends snap to the edge of a subtitle line so no sentence is cut in half. (An earlier version put about 15 seconds of set-up in front, which buried the opening.) The log says `Widened ...` for each one, and the AI's original times are kept in the session data as `model_start_time` and `model_end_time`. A time range you ask for yourself with `--direction` is never widened, and a pick that is too long is still skipped.

### The drama check: 6 of every 8 clips

This account is about drama, so "mostly drama" is a requirement, not a hope. Of the clips CLIPPER keeps, **at least 75% (6 of 8) must be drama scenes**. The rest may be anything, unless you say otherwise.

The AI that picks the clips also labels them, and on the first real episode it called calm dating talk "drama" (and one pick was a plea to subscribe). So the label is not trusted. Instead:

1. **A separate judgement.** One extra AI call scores every candidate for drama (0 to 10), for how strong its first ten seconds are (0 to 3) and for whether the clip keeps what its title and hook promise (0 to 2, see [below](#what-mrbeast-is-reported-to-do-and-what-clipper-does-about-it)), with a prompt that says plainly that most talk is calm. A pick counts as a drama scene at 6 or more.
2. **Drama comes first.** The candidates are ranked drama scenes first, then by how dramatic, how strong the opening is and whether the clip keeps its promise. All candidates are ranked, not just the first few the AI happened to list. `--top` uses the same order.
3. **A second look.** If the first pass finds too few drama scenes, CLIPPER searches the video again asking only for confrontations, accusations, insults, reveals and WTF moments, and judges those too. (It doesn't do this if you gave your own `--direction`.)
4. **The check.** `clipper find` and `clipper run` print a report: how many picks are drama scenes, the score and category of each, which ones fall short, which have a flat opening and which promise more than they show. `clipper check SESSION` prints it again and exits with status 1 if the bar isn't met. A pick that was never judged counts as not drama, so the check can't pass on the AI's own say-so.

Change the bar with `--drama-share 6/8`, `75%` or `0.75` (or `CLIPPER_DRAMA_SHARE` in `.env`): `1.0` means all drama, `0.5` allows a mixed account, `0` turns the whole thing off. `clipper check SESSION --rejudge` scores picks you already have and saves the scores. The check is on by default for the `viral` profile only; `--profile podcast` and your own `--prompt-file` don't get it unless you ask.

What this can and can't promise: the tests prove the rules (the bar, the ranking, the second look, the report). Whether the AI's taste in drama matches yours is something only the report and your own eyes can say, so look at the report, and rate a few clips with [`clipper review`](#rating-the-picks).

## What MrBeast is reported to do, and what CLIPPER does about it

There is no published MrBeast "algorithm". What exists is a handful of ideas, and they are about **long YouTube videos**. Using them for short clips is CLIPPER's own step, and nobody has shown that it works for every account. The table says where each idea comes from, how far to trust that source, and what CLIPPER does with it. The same list is in **My plan** (and `clipper plan`), with a link on every line.

**What I could read.** On 16 December 2026 I opened two of the pages and read them in full: [Simon Willison's blog post about the leaked document](https://simonwillison.net/2024/Sep/15/how-to-succeed-in-mrbeast-production/) and [YouTube's own write-up of a conversation with a member of his team](https://blog.youtube/creator-and-artist-stories/chucky-mrbeast-dynamic-thumbnails-video-ab-youtube-algorithm/). The words in quotation marks below are copied from those two pages, and each was checked against the page. I could not open the others (this computer's network blocks them), so [YouTube Help's page on recommendations](https://support.google.com/youtube/answer/16089387) and the other outlets' coverage of the leak were read only through web-search summaries. Nothing is quoted from those, and search summaries can be wrong: open the links and check.

The line from his team that sums it up, from YouTube's write-up (the speaker is Chucky, whom the page calls the head of virality behind the scenes at the MrBeast channel): "You really do need to think about your video and just make the experience the best for the viewer, every second." CLIPPER cannot measure that. What it can read from a transcript is whether a moment is dramatic, whether it opens on its hottest line and whether it keeps its title's promise, so those are the three things it checks. Whether they predict how a viewer feels is something only your own numbers can show.

| The idea | Where it comes from | How far to trust that | What CLIPPER does |
|---|---|---|---|
| **Start from the promise.** A video starts as a title and a thumbnail, and the video then has to deliver what they promise. | Simon Willison's post, summing up the leaked document: "The creative process for every video they produce starts with the title and thumbnail." And: "If a viewer feels their expectations are not being matched, they’ll click away - driving down the crucial Average View Duration". Other outlets covered the same leak ([Tubefilter](https://www.tubefilter.com/2024/09/17/mrbeast-internal-production-guide-leaked-key-points/), [Fortune](https://fortune.com/2024/09/26/youtube-mrbeast-jimmy-donaldson-leaked-business-handbook-advice/), [Sherwood News](https://www.sherwood.news/culture/mrbeast-youtube-leaked-internal-success-document)); I did not open those. | A leaked document is not an official publication, and I have not seen it: this is one blogger's summary of it, with quotes. It is about long videos. | A clip is cut from footage that already exists, so CLIPPER works the other way round. The highlight prompt says to write the title and hook from what the clip itself says (*Keep the promise*), and the judge reads both against the clip's opening, ending and text and scores it 0 to 2. A clip scored 0 is marked **may over-promise** and ranks below a clip that is equal on drama and opening. It is never dropped: you decide. |
| **The opening has to prove the promise.** | The same post: "The first minute captures the viewer’s attention and demonstrates that their expectations from the thumbnail will be met." It also describes a standout moment the document calls the "wow factor", with an example that puts it 30 seconds in. | Same as the first row | For a clip that means the first seconds. The default prompt asks for the hook line to be the clip's first sentence, and the judge scores the first ten seconds (this was already part of the drama check). |
| **Deliver right away.** | YouTube's write-up, Chucky: "It's important for us to deliver immediately on expectations" with a solid intro. | YouTube's own page, so firm for what was said in it. It is about long videos and does not mention Shorts or clips. | The hook line is on screen from the first frame (unless you pass `--no-hook`). |
| **Watch the numbers.** | Simon Willison's post singles out two numbers: "the Click Thru Rate (CTR) for the all-important video thumbnails" and "the crucial Average View Duration". It names no third. | Same as the first row | **My plan** says which numbers to look for in a Short's analytics (viewers who stayed instead of swiping away, average view duration, average percentage viewed, and the retention graph if there is one) and to compare with your own last ten clips. The names change, and they come from third-party guides, not a YouTube page I could read; the average percentage viewed is my addition, not something the post says. |
| **Test versions against each other, and read the result as a whole.** | YouTube's write-up: "The MrBeast channel is well known for A/B testing everywhere it can", and the writer's point that "If you focus on just thumbnails, just titles, just intros — or just a specific stat like clickthrough rate — you could be missing the benefits of seeing how it all comes together." | Firm for what was said in it. It is about thumbnails and titles on long videos, and it calls video tests upcoming. | Three captions per clip (a tease, a question and a hot take) and the weekly method: change one thing, five or more clips each way. |
| **There is no recipe to copy.** | [YouTube Help: How YouTube recommendations work](https://support.google.com/youtube/answer/16089387), read only through a search summary | The platform's own words | **My plan** says every line on it, this section included, is a starting guess until your own numbers back it. |

What this does **not** do. It copies nothing from his videos or from the document. The promise and opening scores are an AI's judgment, so the tests prove the rules (they are read, ranked, shown and reported correctly), not that they predict views: whether they do for your account is something only your own numbers can say. The new judge wording has not been tried on a live model yet, so look at the `promise` column in the report that `clipper find` prints.

Left out on purpose:
- running dozens of title and thumbnail versions per clip (the platforms do not offer that for clips);
- editing pace, because the sources I found on it were too thin to build on;
- the paid clipping marketplace reported to have launched in 2025 with his company's backing (Vyro, reported by [Tubefilter](https://www.tubefilter.com/2025/10/14/mrbeast-vyro-clipping-platform/)), which CLIPPER does not connect to;
- the one number in Simon Willison's post, that losing 21 million viewers in the first minute after 60 million initial clicks "is considered a reasonably good result": it is one example for one long video, and a Short is under a minute;
- a news report of a Colin and Samir podcast ([Sportskeeda](https://www.sportskeeda.com/us/reality-tv/you-almost-beg-mrbeast-difference-editing-styles-youtube-videos-beast-games)) that has him saying he must reassure viewers in the first seconds that the title and thumbnail are real. I could not open it, and YouTube's own page says much the same in his team's words, so the plan no longer uses it.

## Long videos and streams

A video longer than about 37 minutes isn't sent to the model in one piece. CLIPPER splits the transcript into overlapping 30-minute windows (`--window-minutes` and `--overlap-minutes` change that), asks for candidates in each window, and drops duplicates of the same moment. Then one last call scores all the survivors together, so a 7 from a quiet stretch means the same thing as a 7 from a busy one. `--no-rerank` skips that last call (it is ignored while the drama check is on, because that call is also what judges the drama). With the drama check off, shorter videos go through in a single call, like the original.

## Captions, hashtags and trends

Each clip gets a cover title, three caption options, a few hashtags (4 by default, 3 to 5 as you choose), a few search keywords, and a pinned comment. The three captions take different angles, a tease, a question and a hot take, so you can try them against each other. Each one is under 150 characters with the hook at the start and no spoilers. It all lands in `<session>/social/`, and `clipper export` gives every clip a matching `.txt` (same name as the video) with its captions and hashtags, plus a `captions.txt` holding all of them.

The thinking behind them comes from secondary sources, not TikTok itself (TikTok's own explanation wasn't reachable when this was built). Videos seem to spread when people watch to the end, replay, share and comment, and the first seconds matter a lot. Nobody outside TikTok knows the real weights, so there are no numbers in the prompt. A caption can't rescue a weak clip. It can set up the first seconds, add words people search for, and invite a reply. The length limits are this project's choices, not TikTok rules.

### Fewer, smarter hashtags

The AI proposes tags and CLIPPER decides which ones a clip gets (`choose_hashtags` in `clipper/social.py`):

- **4 per clip by default**, 3 to 5 as you choose in **My plan**. That number is CLIPPER's own choice: none of TikTok, Instagram or YouTube publishes an ideal number (the sources are linked in **My plan**), and tags that don't fit a clip can do more harm than good.
- **In this order:** your own tag (counted in the total), one tag about what happens in this clip, one broad tag for your niche, **at most one** tag from what's trending right now (only if the AI judged that it truly fits the clip), then more tags about the clip if there's room.
- **Dropped automatically:** `#fyp`, `#foryou`, `#foryoupage`, `#viral`, `#trending` and similar filler, anything on your "never use" list, and very long tags.
- **Honest labels.** In the app a green tag came from the live trend sources, and each tag says what it's for when you hover over it. A tag that's only on the source video is not called trending: the video's own tags are offered to the caption writer, but a tag counts as current only if another source also reports it or it matches something hot.

### Trends: what's hot right now, read on its own

Hashtags work best when they match what people are looking at *today*, so CLIPPER reads that itself, with nothing for you to do. Every few hours (and at the start of a run, if its copy is out of date) it checks a set of public sources, cross-checks them, and hands the caption writer what is hot and tied to your video:

| Source | What it tells us |
|---|---|
| Google Trends, Wikipedia's most-read pages, Bluesky and Mastodon trending, and news feeds that fit your niche (entertainment, gaming, sports, tech, music or food; a niche with no feeds, like fitness or business, skips this source) | what's hot for everyone |
| Google News and Bing News, Google and Bing search suggestions, YouTube's newest videos on the topic | what's being said and searched about *your niche and this video* |
| The video's own tags and hashtags | what the show or streamer already calls it |
| Websites you add (`clipper trends --init-sites`) | any trend or virality site you use |

Something that shows up in several independent sources ranks above something one source says, and something hot that is also about your topic ranks highest. The caption writer is told to use a trend only when it fits the clip, and to skip tags like #fyp; CLIPPER removes those itself afterwards, and news items older than three days are ignored when the feed says when they were published (an item with no date is kept). With **My plan** filled in, the sources are asked about what you cover, not only about the video's title.

**What this is not: it doesn't read TikTok.** TikTok publishes no trends feed. Its Creative Center shows an anonymous visitor only a few hashtags and has no public API, and reading the For You page automatically needs a logged-in session, which TikTok's terms forbid and which can get the account limited. CLIPPER never touches TikTok or your account. Hashtags also don't make a video spread by themselves: viewers watching to the end matters far more. TikTok's newsroom says tags like #FYP, #ForYou and #ForYouPage work like any other hashtag, so they don't necessarily improve a video's chances, and that more hashtags don't guarantee a wider reach ([TikTok Newsroom: 5 tips for TikTok creators](https://newsroom.tiktok.com/5-tips-for-tiktok-creators?lang=en)). I read a web search's summary of that page, not the page itself, because it wasn't reachable from where this was built, so open it to check the exact wording.

**Honest status: not yet checked against the live sites.** These sources couldn't be reached from where this was built, so they were tested against realistic samples, not the real feeds. Run `clipper trends --live` (or press "Check the trend sources" on the app's Setup page) to see in plain words how each source went on your computer. A source that fails is skipped, and nothing here can stop a run.

- **Add sites you trust:** `clipper trends --init-sites` makes `trend_sites.txt`. One address per line, with `{query}` replaced by your video's topic. Each page is read politely: CLIPPER says who it is, sends no login, obeys the site's robots.txt, and reads it at most every few hours. A page that needs a login, or fills itself in with JavaScript, gives nothing, and the check says so. A site can add hashtags and supporting text, but it can't put an invented trend at the top by itself.
- **Choose sources:** `CLIPPER_TREND_SOURCES=default,reddit` (Reddit is opt-in because it restricts automated access). `CLIPPER_LIVE_TRENDS=0` turns all of this off, and `--no-auto-trends` skips it for one run.
- **Your own list always wins:** run `clipper trends --init` and fill in `trends.txt`.
- **Country:** `CLIPPER_REGION` ("United States", "UK", ...) or the country in **My plan** picks the country for Google Trends and news.
- **Feeds I couldn't reach:** the sports, tech, music and food news feeds (ESPN, BBC Sport, CBS Sports, TechCrunch, The Verge, Ars Technica, Billboard, Rolling Stone, Pitchfork, Eater, Bon Appétit) were added from memory, and none of them was reachable from where this was built. A dead address is reported and skipped; it can't stop a run.

#### The older AI web research (experimental, off)

CLIPPER can also ask a search-enabled Qwen model what's trending on TikTok, keeping only findings that match a page the search really returned. On the one account it was tried on, Alibaba's search returned pages that were nearly all in Chinese and about TikTok in general, so it is off. `clipper trends --diagnose` shows what the search returns on your account; `CLIPPER_AUTO_TRENDS=1` turns it on, and `--refresh-trends` falls back to it when the live sources give nothing. It needs an OpenAI-compatible service with a web-search switch, so it does nothing when you use Claude; the live sources work with either.

- Without any trends, captions are written from the clip itself plus general best practice. That works fine.

## Getting clips onto your phone

```bash
clipper export out/sessions/<session> --open
```

This copies the finished clips into one folder (by default `~/Desktop/clipper-exports/<session>`), named like `01 - short-title.mp4`. Next to each one is a `01 - short-title.txt` with that clip's title, the hook text shown at its start, its captions, hashtags and pinned comment, and where in the source video it came from, so you can always tell which hashtags belong to which clip. A `captions.txt` holding all of them and the review spreadsheet go in too. On a Mac, select the clips in Finder and use Share > AirDrop. AirDrop can't be driven from a command line, so CLIPPER stops at the folder. `--to DIR` exports anywhere, for example a folder that syncs to your phone.

## Rating the picks

```bash
clipper review out/sessions/<session>
```

This writes `review.csv`, one row per pick. Import it into Google Sheets (File > Import > Upload), fill the `my_rating` column with a 1 to 10 for the clips you've judged, download it as a CSV, and run:

```bash
clipper eval review.csv
```

The report shows how closely the AI's ranking matches yours, how often its top picks are clips you rated well, and how it does in each category. Change a prompt, make new picks, rate them, and compare. That's how you tell whether a change actually helped. With fewer than about 20 rated clips the numbers are noisy, and the report says so.

## What works today

Checked by hand, on an Intel MacBook Air: setup, `doctor`, and one real episode taken from a YouTube link to a finished vertical clip, using `qwen-flash`.

Claude is covered by automated tests, and has not been tried on a live Anthropic account yet. The tests use the real `anthropic` library against a local stand-in server that answers with Anthropic's streaming format and error formats, and they check what is sent (no temperature, room to think, the key in one place), how replies and refusals are read, and what each error says. They can't show that Anthropic accepts every request, so the first real run is the real check: `clipper doctor --check-ai` makes one tiny call.

Covered by automated tests only, so not yet run on real videos with a live model: long-video windows and re-scoring, the `viral` prompt (and the promise score added to its judge), titles and captions, live trends, export, the review sheet, `eval`, and the app. The same goes for the newest parts, which have never touched a real Google account or a real speech service: sign-in and Drive downloads (tested against a stand-in Google), listening to a recording (tested with a fake transcriber and synthetic audio), the file upload, **My plan**, and the hashtag rules (tested on the code, not on how well the tags perform). The app's new pages were driven in a real headless Chromium against the stand-in pipeline, in light, dark and phone widths. The tests run against a small fake AI server and synthetic video, so they check the logic, not how good the AI's choices are. That's what `clipper eval` is for.

Known gaps:

- A YouTube link with no captions still fails. Speech-to-text is used for files and Drive videos only; sending a link's audio to it is not built.
- The app has been tried in a headless Chrome-style browser against a stand-in for the pipeline, not yet on a Mac in Safari with real videos. Clip playback uses the browser's own player, which I couldn't test here.
- The app takes a YouTube link, a Google Drive link, a file you upload, or a video picked from your Drive. Twitch and other sites aren't supported.
- There's no hosted version, no accounts and no payments (see [the $2.99 question](#your-own-key-what-a-run-costs-and-the-299-question)). Each person runs their own copy.
- Niches are the 14 ready-made ones plus your own words. CLIPPER doesn't build a new niche with AI, and the niche packs are its own judgment of common practice, not measured results.
- It doesn't read audio loudness or crowd noise to find hype moments; moments come from the words.
- Clip length is fixed at roughly one to two minutes.
- The live trend sources haven't been checked against the real sites yet, only against samples (see [Trends](#trends-whats-hot-right-now-read-on-its-own)); `clipper trends --live` shows how each one goes on your computer. The older AI web research doesn't return usable results.
- Posting is manual. TikTok's API only allows private posts until an app is audited.
- Only clip footage you have permission to use. YouTube's terms and copyright law apply to what you download and post.

## Troubleshooting

Run `clipper doctor` first. Most problems show up there.

**`clipper: command not found`**: activate the environment with `source .venv/bin/activate`. If you moved or renamed the project folder (dragging it to another folder in VS Code counts), that won't be enough: the environment remembers the folder it was built in, so its launchers and `activate` script still point at the old location. Open a terminal inside the project folder and rebuild it with `[ -f setup.sh ] && rm -rf .venv && bash setup.sh`. Your `.env`, clips and sessions aren't touched, because only the `.venv` folder is removed. Until then, `.venv/bin/python -m clipper ...` run from inside the project folder still works.

**`No subtitle available`**: the YouTube video has no captions, not even auto-generated ones. Try another video, or download it yourself and give CLIPPER the file: a file is listened to instead.

**"Nothing is set up to listen to videos"**: a video file has no captions to read, so CLIPPER needs a speech-to-text key (`CLIPPER_STT_API_KEY`, on the Setup page) or the free local option (`pip install faster-whisper`). See [Videos without captions](#videos-without-captions-files-and-google-drive).

**Google says the app is blocked, or access was denied**: your Google address has to be listed under **Test users** on the OAuth consent screen of your Cloud project (step 3 under [Google Drive](#google-drive-optional)). That's what I recall Google requiring for an app in testing mode; I couldn't check Google's pages from here. The app's Setup page shows Google's own reason when it has one.

**YouTube says 403 or the cookies are stale**: export a fresh `cookies.txt`.

**A clip fails with `Unable to handle request` or `FileNotFoundError`**: this is yt-dlp failing to start a download, before anything reaches YouTube. A missing certificate file produces exactly this message. CLIPPER keeps the clips it has already finished, tries the failing one once more with yt-dlp's full debug output, prints a `Diagnostics` block (where certifi's certificate file is and whether it exists, your cookies file, free disk space), and carries on with the remaining clips. Then run the same command again: finished clips are skipped, so only the missing ones are redone. If the diagnostics say the certificate file is missing, `pip install --force-reinstall certifi` fixes it. To see yt-dlp's full output for any download, set `CLIPPER_YTDLP_VERBOSE=1`.

**ffmpeg is missing, or `brew install ffmpeg` runs for hours (Intel Macs)**: Homebrew has stopped building ready-made packages for Intel Macs, so it compiles everything from source ([discussion](https://github.com/orgs/Homebrew/discussions/7044)). A prebuilt ffmpeg binary works fine. Download one (evermeet.cx publishes Intel builds), put it in `~/bin`, and add that folder to your PATH. `clipper doctor` should then say ffmpeg has libass.

**`pip` can't find `mediapipe` (Intel Macs)**: MediaPipe's current releases only ship Mac wheels for Apple Silicon, and the last release with Intel wheels covers Python 3.9 to 3.12 only ([PyPI files](https://pypi.org/project/mediapipe/#files)). `setup.sh` skips it, and CLIPPER uses a centered crop instead. For face tracking on an Intel Mac, make a fresh environment with Python 3.9 to 3.12 and run `pip install 'clipper[face]'`. On Debian or Ubuntu, face tracking also needs `sudo apt install libegl1 libgles2`.

**`CERTIFICATE_VERIFY_FAILED`**: some Python installs on macOS ship without a list of trusted certificates. CLIPPER switches to the one from `certifi` automatically. If it still fails, something on your network (a work or school network, a VPN, or security software) may be intercepting HTTPS connections.

**A clip takes many minutes to make**: after every clip CLIPPER prints a `Timing:` line (`cut`, `layout`, `hook`, `captions`) so you can see which step is slow. The work is video encoding, and the biggest single factor is whether your computer's own video encoder is used. `clipper doctor` has a `video encoder:` line that says which one will be: on a Mac it should say `h264_videotoolbox`, which every Mac has (Intel ones included); `libx264 on the CPU` means none worked, and the reason is on that line. The other two levers are `CLIPPER_MAX_FPS` and `CLIPPER_MAX_HEIGHT` (see the table above).

Measured, and what wasn't: 30 seconds of 60 fps 1080p test footage took 118 s for the four steps before this was changed and 33 s after, on a 4-core Linux machine using only the CPU encoder, and the old and new pictures compared at SSIM 0.996 / PSNR 43.5 dB (differences that small can't be seen). The old `download` step turned out to be re-encoding the whole section with ffmpeg's default (slow) settings: that is yt-dlp's documented behaviour when it is told to cut exactly, and it took 5 minutes for a 78-second section on a MacBook Air. The Mac hardware encoder was not measured, because it only exists on a Mac, so that part is expected to help rather than known to.

**"Anthropic rejected the API key (401)"**: `CLIPPER_API_KEY` in `.env` isn't a valid Claude key. It should start with `sk-ant-`, be on one line with nothing else, and come from the [Console](https://platform.claude.com/settings/keys). A key that was deleted or copied with a missing piece fails the same way. `clipper doctor --check-ai` shows the result of one call.

**"Your Anthropic account is out of credit"**: API use has its own balance, separate from a Claude.ai subscription. Add credit in the Console's [Billing page](https://platform.claude.com/settings/billing).

**"Anthropic does not know the model"**: the `CLIPPER_MODEL` line in `.env` names a model that doesn't exist or that your account can't use. Delete the line to get `claude-opus-5-5`, or use `claude-sonnet-5-5` or `claude-haiku-5-5`.

**"Claude ran out of room before it finished its reply"**: Claude spends part of its allowance thinking, and on a very long window it ran out. Run it again, add `CLIPPER_EFFORT=low` to `.env`, or use a shorter video.

**`AllocationQuota.FreeTierOnly` or "free quota has been exhausted"** (only if you use Alibaba): that's Alibaba refusing the request, not CLIPPER. It happens when a model's free allowance is used up and the "free quota only" switch is on, which stops Alibaba from billing you. Either turn the switch off for that model in the Alibaba console (their [docs](https://help.aliyun.com/en/model-studio/new-free-quota) say it can take about 30 minutes, and an account that isn't identity-verified has to verify and top up first), or use a model that still has free quota. Check prices before you switch to paying.

**Trends come back empty** (only if you turned them on): run `clipper trends --diagnose`. It sends each web-search request form on its own, shows whether Alibaba accepted or refused it (with the reason), lists the pages the search found, and prints what the model says when it isn't boxed into a strict format. If the pages are off-topic or in another language, the search engine just isn't finding what you need. Captions work without trends, so leaving them off is a fine answer.

## Keeping your accounts safe

This repo is public, so it's set up so that nothing private can end up in it.

- **Your key and cookies stay on your computer.** `.env` and cookie files are git-ignored, including the usual names (`cookies.txt`, `www.youtube.com_cookies.txt`, JSON exports) and private keys. `tests/test_repo_hygiene.py` fails if that stops being true, or if any file that isn't git-ignored contains something shaped like an API key, a private key or a cookie line.
- **Treat the cookies file like a password.** Whoever has it can use your YouTube login. Don't commit it, email it or paste it into a chat. If you've shared it anywhere, signing out of YouTube everywhere (or changing your Google password) makes it useless.
- **Where your data goes.** `yt-dlp` talks to YouTube, using your cookies. The transcript of each video goes to the AI service you set in `.env` (Anthropic's Claude by default). If MediaPipe is installed, its face model is downloaded once from Google. If you use a speech-to-text service, the audio of your recording goes to it (in pieces), with its own key; with local Whisper nothing leaves your computer. If you connect Google Drive, CLIPPER talks to Google from your computer, asks only to view files, and keeps the sign-in in `.clipper/google_token.json` (readable only by you, git-ignored); `clipper drive logout` or the Disconnect button also tells Google to forget it. If you connect YouTube, the same goes for the upload permission (`.clipper/youtube_token.json`), and a clip goes to your channel only when you press its button. Your **My plan** answers are saved in `.clipper/creator.json` and go nowhere except into the prompts sent to your AI service. CLIPPER itself sends nothing else anywhere and has no telemetry.
- **Dependencies are checked.** `pyproject.toml` only allows versions of its dependencies that had no known security advisory when they were last checked (the date is in the file), and `requirements.txt` pins the exact versions the tests pass on. To check your own install, run `pip install pip-audit` and then `pip-audit`. `setup.sh` installs prebuilt packages only, so no third-party package gets compiled or runs its own build script on your machine.

## Credits and license

**CLIPPER is built on top of [yt-short-clipper](https://github.com/jipraks/yt-short-clipper) by Aji Prakoso (jipraks), MIT licensed.** Thank you to them for releasing it openly. This project wouldn't exist without it.

The work is split like this:

| Part | Files | Where it came from |
|---|---|---|
| Subtitles, word timings, downloading a section | `subtitle_*.py`, `json3_parser.py`, `video_processor.py` | yt-short-clipper (small edit) |
| Picking highlights with the AI | `highlight_finder.py`, `prompts.py` | yt-short-clipper (one bug fixed, short picks widened) |
| Vertical crop (face tracking or centered), captions, hook text, GPU encoder detection | `portrait.py`, `caption_generator.py`, `hook_generator.py`, `gpu.py` | yt-short-clipper (face tracking made optional) |
| Small helpers: paths, constants, cookie check, subtitle parsing, watermark | `helpers.py`, `constants.py`, `cookies.py`, `srt_parser.py`, `watermark.py` | yt-short-clipper (comments only) |
| Session flow and rendering | `session.py`, `clip_processor.py` | yt-short-clipper (long-video windows plugged in) |
| Command line and settings | `cli.py`, `config.py`, `diagnostics.py` | added here |
| Long-video windows and re-scoring | `windowing.py` | added here |
| The `viral` prompt, profiles and the drama check | `viral_prompt.py`, `profiles.py`, `drama.py` | added here |
| Titles, captions, hashtags, trends | `social.py`, `trends.py`, `trend_research.py`, `llm.py` | added here |
| Review sheet, export, rating check | `review.py`, `export.py`, `evaluation.py` | added here |
| Videos from a file or Google Drive, speech-to-text, Google sign-in | `sources.py`, `local_media.py`, `transcribe.py`, `oauth.py`, `drive.py`, `google_http.py` | added here |
| YouTube Shorts: the post for a clip, and sending it to your channel | `youtube.py` (and `oauth.py`, which now signs in to Drive and YouTube separately) | added here |
| Niches, your profile, your plan | `niches.py`, `creator.py`, `plan.py` | added here |
| The point-and-click app | `gui/`, `CLIPPER.command` | added here |
| Setup script, config, pinned dependencies, tests | `setup.sh`, `pyproject.toml`, `requirements.txt`, `tests/` | added here |

What was dropped from the original: its desktop app, the in-app wallet, the Repliz uploader, and the Windows packaging. [UPSTREAM.md](UPSTREAM.md) has the full list of what was kept, dropped and changed, including every edit made to the original code.

One more thing for the record: the first commit in this repo imported a different MIT project, [Youtube-clipper-skill](https://github.com/op7418/Youtube-clipper-skill) by op7418, as a starting point. It was replaced by the yt-short-clipper pipeline in the next commit, and none of its code is in the current tree. It's only in the git history.

**AutoClip.** [zhouxiaoka/autoclip](https://github.com/zhouxiaoka/autoclip) (MIT, Copyright (c) 2024 AutoClip Team) was read to see what a more featureful clipper does. It is a different program (a FastAPI back end, a React front end and a Tauri shell, over a thousand Python files), so it can't be merged in as code, and **no AutoClip code is in this repo**. [UPSTREAM.md](UPSTREAM.md) says what was taken from it (one figure and a layout idea), what was left out and why, and what could be built next. If code from it is ever copied in, its MIT notice goes into LICENSE with it.

**License:** MIT. The original copyright notice from yt-short-clipper is kept in [LICENSE](LICENSE), as the license requires.

## Development

```bash
pip install -e ".[dev]"    # setup.sh already does this
pytest
```

The tests run against a small fake AI server on your own machine, so they need no API key and spend nothing. The face-tracking tests are skipped when MediaPipe isn't installed. When it is, the first run downloads a 4 MB face model.
