"""Listening to a video that has no captions: the settings, the chunking, both ways of transcribing, the cache and the files written.

The online service is a local server that answers like an OpenAI-compatible one (conftest.fake_stt); the local Whisper model is a stand-in
object, because the real one needs a model download this sandbox cannot make. Everything else (ffmpeg, the SDK, threads, files) is real.
"""

import json
import shutil
import sys
import types

import pytest

from clipper import srt_parser, transcribe
from conftest import default_stt_response
from media_helpers import make_video

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


# --- which way to listen ----------------------------------------------------------------------------------------------------------


def settings(env):
    return transcribe.load_settings(env)


def test_a_key_makes_it_use_the_online_service_with_the_models_default_for_that_host():
    s = settings({"CLIPPER_STT_API_KEY": "k"})
    assert (s.mode, s.model, s.base_url) == ("api", "whisper-1", "https://api.openai.com/v1")
    groq = settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_BASE_URL": "https://api.groq.com/openai/v1"})
    assert groq.model == "whisper-large-v3-turbo" and groq.where == "api.groq.com"
    assert settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_MODEL": "my-model"}).model == "my-model"


def test_another_service_has_to_name_its_model():
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_MODEL is not set"):
        settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_BASE_URL": "http://127.0.0.1:9000/v1"})
    assert settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_BASE_URL": "http://127.0.0.1:9000/v1", "CLIPPER_STT_MODEL": "m"}).model == "m"


def test_a_look_alike_host_does_not_get_a_default_model():
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_MODEL"):
        settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_BASE_URL": "https://groq.com.evil.example/v1"})


def test_without_a_key_it_listens_on_this_computer_if_whisper_is_installed(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: True)
    s = settings({})
    assert (s.mode, s.model, s.device, s.api_key) == ("local", "base", "auto", None)
    assert settings({"CLIPPER_STT_LOCAL_MODEL": "large-v3", "CLIPPER_STT_DEVICE": "CUDA"}).model == "large-v3"


def test_with_neither_it_says_how_to_get_either(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_API_KEY.*faster-whisper"):
        settings({})


def test_choosing_a_way_that_is_not_available_says_what_is_missing(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    with pytest.raises(transcribe.STTError, match="pip install faster-whisper"):
        settings({"CLIPPER_STT": "local"})
    with pytest.raises(transcribe.STTError, match="CLIPPER_STT_API_KEY is not set"):
        settings({"CLIPPER_STT": "api"})
    with pytest.raises(transcribe.STTError, match="switched off"):
        settings({"CLIPPER_STT": "off", "CLIPPER_STT_API_KEY": "k"})
    with pytest.raises(transcribe.STTError, match="must be auto, api, local or off"):
        settings({"CLIPPER_STT": "magic"})


def test_a_key_wins_over_a_local_install_in_auto_mode(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: True)
    assert settings({"CLIPPER_STT_API_KEY": "k"}).mode == "api"
    assert settings({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT": "local"}).mode == "local"


def test_the_claude_key_is_never_used_for_listening(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    with pytest.raises(transcribe.STTError):  # a Claude key (or any CLIPPER_API_KEY) must not turn into a speech-to-text key
        settings({"CLIPPER_API_KEY": "sk-ant-test-1234", "ANTHROPIC_API_KEY": "sk-ant-test-1234", "OPENAI_API_KEY": "x"})


@pytest.mark.parametrize("env, message", [({"CLIPPER_AUDIO_TRACK": "x"}, "must be a number"), ({"CLIPPER_AUDIO_TRACK": "99"}, "between 0 and 15"),
                                           ({"CLIPPER_STT_API_KEY": "k", "CLIPPER_STT_BASE_URL": "ftp://x"}, "not a valid http")])
def test_bad_settings_are_explained(env, message):
    with pytest.raises(transcribe.STTError, match=message):
        settings(env)


def test_status_for_the_setup_check(monkeypatch):
    monkeypatch.setattr(transcribe, "local_available", lambda: False)
    assert transcribe.status({})["ok"] is False and "faster-whisper" in transcribe.status({})["message"]
    assert transcribe.status({"CLIPPER_STT_API_KEY": "k"}) == {"ok": True, "mode": "api", "message": "speech-to-text: whisper-1 on api.openai.com"}


@pytest.mark.parametrize(
    "name, code", [("spanish", "es"), ("Spanish", "es"), ("es", "es"), ("english", "en"), ("EN", "en"), ("german", "de"), ("portuguese", "pt"),
                   ("japanese", "ja"), ("yue", "yue"), ("klingon", "en"), ("", "en"), (None, "en")],
)
def test_language_names_become_codes(name, code):
    assert transcribe.language_code(name) == code


# --- words, lines and what the services send ----------------------------------------------------------------------------------------


def words_at(*spec):
    return [{"word": w, "start": s, "end": e} for w, s, e in spec]


def test_words_become_lines_at_pauses_and_sentence_ends():
    lines = transcribe.cues_from_words(words_at(("hello", 0.0, 0.4), ("there.", 0.5, 2.6), ("next", 2.7, 3.0), ("part", 3.1, 3.4), ("later", 9.0, 9.5)))
    assert [text for _, _, text in lines] == ["hello there.", "next part", "later"]  # a sentence end after two seconds, then a long pause
    assert lines[0][:2] == (0.0, 2.6)


def test_a_long_run_of_words_is_split_so_a_line_stays_short():
    long = words_at(*[(f"word{i}", i * 0.3, i * 0.3 + 0.25) for i in range(60)])
    lines = transcribe.cues_from_words(long)
    assert len(lines) > 3 and all(end - start <= transcribe.MAX_CUE_SECONDS + 0.5 and len(text) <= transcribe.MAX_CUE_CHARS + 12 for start, end, text in lines)
    assert " ".join(text for _, _, text in lines).split() == [w["word"] for w in long]  # nothing lost, nothing repeated


def test_the_subtitle_file_is_read_back_by_the_pipelines_own_parser(tmp_path):
    path = transcribe.write_srt(transcribe.cues_from_words(words_at(("hello", 61.5, 62.0), ("world.", 62.1, 64.4))), tmp_path / "a.srt")
    assert srt_parser.parse_srt(path) == "[00:01:01,500 - 00:01:04,400] hello world."
    assert srt_parser.extract_transcript_for_highlight(path, "00:01:00,000", "00:01:10,000") == "hello world."


def test_a_response_is_read_with_the_chunks_offset_added():
    response = default_stt_response({"filename": "part_00002.mp3"})
    words, language, length = transcribe.words_from_response(response, 1200.0)
    assert [w["word"] for w in words] == ["w20", "w21", "w22"] and words[0]["start"] == 1200.5 and words[2]["end"] == 1201.9
    assert (language, length) == ("english", 10.0)


def test_a_service_without_word_times_gets_its_lines_spread_over_their_time():
    response = {"language": "en", "duration": 5, "segments": [{"start": 1.0, "end": 3.0, "text": "four little words here", "no_speech_prob": 0.0}]}
    words, _, _ = transcribe.words_from_response(response, 10.0)
    assert [w["word"] for w in words] == ["four", "little", "words", "here"]
    assert words[0]["start"] == 11.0 and abs(words[-1]["end"] - 13.0) < 0.01 and all(a["end"] <= b["start"] + 1e-6 for a, b in zip(words, words[1:]))


def test_words_the_model_itself_says_are_not_speech_are_dropped():
    # Whisper writes "Thanks for watching!" into silence and music. It is dropped only when the model also reports no speech there.
    response = {
        "language": "en", "duration": 30,
        "segments": [
            {"start": 0, "end": 5, "text": "real", "no_speech_prob": 0.05, "avg_logprob": -0.3},
            {"start": 5, "end": 9, "text": "ghost", "no_speech_prob": 0.95, "avg_logprob": -0.2},
            {"start": 9, "end": 12, "text": "doubtful", "no_speech_prob": 0.7, "avg_logprob": -1.4},
            {"start": 12, "end": 15, "text": "quiet but sure", "no_speech_prob": 0.7, "avg_logprob": -0.3},
        ],
        "words": words_at(("real", 1, 2), ("Thanks", 6, 6.5), ("for", 6.5, 7), ("watching", 7, 8), ("doubtful", 10, 11), ("kept", 13, 14)),
    }
    words, _, _ = transcribe.words_from_response(response, 0)
    assert [w["word"] for w in words] == ["real", "kept"]


def test_odd_words_are_tidied():
    words, _, _ = transcribe.words_from_response({"words": [{"word": "  hi  ", "start": 1, "end": 1}, {"word": "  ", "start": 2, "end": 3}], "segments": []}, 0)
    assert len(words) == 1 and words[0]["word"] == "hi" and words[0]["end"] > words[0]["start"]


# --- the online service, with real ffmpeg chunking -----------------------------------------------------------------------------------


@pytest.fixture
def api(fake_stt, monkeypatch):
    monkeypatch.setattr(transcribe, "API_CHUNK_SECONDS", 10)
    return {"CLIPPER_STT_API_KEY": "stt-key-1234", "CLIPPER_STT_BASE_URL": fake_stt.base_url, "CLIPPER_STT_MODEL": "whisper-test"}


@needs_ffmpeg
def test_a_long_video_is_sent_in_pieces_and_the_times_line_up(tmp_path, fake_stt, api):
    video = make_video(tmp_path / "long.mp4", seconds=25)  # 3 pieces of up to 10 seconds
    logs = []
    result = transcribe.transcribe_media(video, cache_dir=tmp_path / "cache", settings=settings(api), log=logs.append, duration=25)

    assert len(fake_stt.requests) == 3
    first = fake_stt.requests[0]
    assert first["path"] == "/v1/audio/transcriptions" and first["auth"] == "Bearer stt-key-1234"
    assert first["fields"]["model"] == ["whisper-test"] and first["fields"]["response_format"] == ["verbose_json"]
    assert sorted(first["fields"]["timestamp_granularities[]"]) == ["segment", "word"]
    assert first["filename"].endswith(".mp3") and 0 < first["fields"]["file"]["size"] < 200_000  # a small mono mp3, never the video
    assert "language" not in first["fields"]
    # piece 0 starts at 0 s, piece 1 at 10 s, piece 2 at 20 s; each piece says three words 0.5 s apart
    assert [w["word"] for w in result.words] == [f"w{i}{n}" for i in range(3) for n in range(3)]
    assert [w["start"] for w in result.words] == [0.5, 1.0, 1.5, 10.5, 11.0, 11.5, 20.5, 21.0, 21.5]  # each piece's own times plus its start
    assert result.language == "english" and logs.count("Transcribing 3/3 parts") == 1 and any("Transcript ready: 9 words" in l for l in logs)


@needs_ffmpeg
def test_a_sliver_of_sound_at_the_end_is_not_sent(tmp_path, fake_stt, api):
    # 20.2 s in pieces of 10 s leaves 0.2 s for a third piece; the services answer "audio too short" to that, which would fail the whole video.
    fake_stt.respond = lambda request: (400, {"error": {"message": "Audio file is too short. Minimum audio length is 0.1 seconds."}}) if request["filename"].endswith("00002.mp3") else default_stt_response(request)
    result = transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=20.2), cache_dir=tmp_path / "c", settings=settings(api), log=lambda m: None)
    assert sorted(r["filename"] for r in fake_stt.requests) == ["part_00000.mp3", "part_00001.mp3"] and len(result.words) == 6


@needs_ffmpeg
def test_a_language_hint_is_passed_on(tmp_path, fake_stt, api):
    transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=4), cache_dir=tmp_path / "c", settings=settings({**api, "CLIPPER_LANGUAGE": "de"}), log=lambda m: None)
    assert fake_stt.requests[0]["fields"]["language"] == ["de"]


@needs_ffmpeg
def test_the_second_run_on_the_same_video_costs_nothing(tmp_path, fake_stt, api):
    video = make_video(tmp_path / "v.mp4", seconds=15)
    cache = tmp_path / "cache"
    first = transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=lambda m: None)
    sent = len(fake_stt.requests)
    logs = []
    second = transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=logs.append)
    assert len(fake_stt.requests) == sent and second.words == first.words
    assert any("saved from the last time" in l for l in logs)


@needs_ffmpeg
def test_a_changed_file_or_model_is_listened_to_again(tmp_path, fake_stt, api):
    video = make_video(tmp_path / "v.mp4", seconds=8)
    cache = tmp_path / "cache"
    transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=lambda m: None)
    sent = len(fake_stt.requests)
    transcribe.transcribe_media(video, cache_dir=cache, settings=settings({**api, "CLIPPER_STT_MODEL": "another-model"}), log=lambda m: None)
    assert len(fake_stt.requests) > sent  # another model, another transcript
    sent = len(fake_stt.requests)
    make_video(tmp_path / "v.mp4", seconds=9)  # the same name, but a different recording
    transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=lambda m: None)
    assert len(fake_stt.requests) > sent


@needs_ffmpeg
def test_a_run_that_stops_halfway_resumes_without_paying_for_finished_pieces(tmp_path, fake_stt, api):
    video = make_video(tmp_path / "long.mp4", seconds=25)
    cache = tmp_path / "cache"
    refuse_piece_one = {"on": True}

    def respond(request):
        if refuse_piece_one["on"] and request["filename"].endswith("00001.mp3"):
            return 401, {"error": {"message": "invalid api key", "type": "invalid_request_error"}}
        return default_stt_response(request)

    fake_stt.respond = respond
    with pytest.raises(transcribe.STTError, match="rejected the speech-to-text key"):
        transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=lambda m: None)
    first_round = [r["filename"] for r in fake_stt.requests]
    assert any(name.endswith("00000.mp3") for name in first_round)

    refuse_piece_one["on"] = False
    fake_stt.requests.clear()
    logs = []
    result = transcribe.transcribe_media(video, cache_dir=cache, settings=settings(api), log=logs.append)
    second_round = sorted(r["filename"] for r in fake_stt.requests)
    assert len(second_round) < 3 and any(name.endswith("00001.mp3") for name in second_round)  # only what was missing
    assert len(result.words) == 9 and any("already done in an earlier run" in l for l in logs)


@needs_ffmpeg
@pytest.mark.parametrize(
    "status, body, message",
    [(401, {"error": {"message": "bad key"}}, "rejected the speech-to-text key"), (413, {"error": {"message": "big"}}, "too large"),
     (402, {"error": {"message": "pay up"}}, "out of credit"), (429, {"error": {"message": "exceeded your current quota"}}, "out of credit")],
)
def test_service_errors_are_explained(tmp_path, fake_stt, api, status, body, message):
    fake_stt.respond = lambda request: (status, body)
    with pytest.raises(transcribe.STTError, match=message) as caught:
        transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=4), cache_dir=tmp_path / "c", settings=settings({**api, "CLIPPER_STT_API_KEY": "stt-key-1234"}), log=lambda m: None)
    assert "stt-key-1234" not in str(caught.value)


@needs_ffmpeg
def test_a_video_with_no_speech_is_explained(tmp_path, fake_stt, api):
    fake_stt.respond = lambda request: {"language": "en", "duration": 4, "words": [], "segments": []}
    with pytest.raises(transcribe.STTError, match="No speech was found"):
        transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=4), cache_dir=tmp_path / "c", settings=settings(api), log=lambda m: None)


@needs_ffmpeg
def test_a_sound_track_that_does_not_exist_is_explained(tmp_path, fake_stt, api):
    with pytest.raises(transcribe.STTError, match="no sound track number 4"):
        transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=3), cache_dir=tmp_path / "c", settings=settings({**api, "CLIPPER_AUDIO_TRACK": "3"}), log=lambda m: None)
    assert fake_stt.requests == []  # nothing was sent anywhere


@needs_ffmpeg
def test_the_chosen_sound_track_is_the_one_listened_to(tmp_path, fake_stt, api, monkeypatch):
    video = make_video(tmp_path / "two.mkv", seconds=3, tracks=2)
    seen = []
    real = transcribe.extract_chunks
    monkeypatch.setattr(transcribe, "extract_chunks", lambda media, work, seconds, track, log: seen.append(track) or real(media, work, seconds, track, log))
    transcribe.transcribe_media(video, cache_dir=tmp_path / "c", settings=settings({**api, "CLIPPER_AUDIO_TRACK": "1"}), log=lambda m: None)
    assert seen == [1]


def test_a_video_file_that_has_gone_is_explained(tmp_path, api):
    with pytest.raises(transcribe.STTError, match="no longer at"):
        transcribe.transcribe_media(str(tmp_path / "gone.mp4"), cache_dir=tmp_path / "c", settings=settings(api), log=lambda m: None)


@needs_ffmpeg
def test_everything_the_pipeline_reads_is_written(tmp_path, fake_stt, api):
    fake_stt.respond = lambda request: {**default_stt_response(request), "language": "spanish"}
    video = make_video(tmp_path / "v.mp4", seconds=4)
    session, temp = tmp_path / "session", tmp_path / "session" / "_temp"
    session.mkdir()
    srt, words, language = transcribe.transcribe_to_files(video, session_dir=session, temp_dir=temp, cache_dir=tmp_path / "c", log=lambda m: None, env=api)
    assert language == "es" and srt.endswith("source.es.srt") and words == str(session / "words.json")
    assert srt_parser.parse_srt(srt).startswith("[00:00:00,500 - ")
    assert [w["word"] for w in json.loads((session / "words.json").read_text())] == ["w00", "w01", "w02"]


# --- Whisper on this computer ---------------------------------------------------------------------------------------------------------


@pytest.fixture
def fake_whisper(monkeypatch):
    """A stand-in for faster-whisper: records how it was built and called, and says three words per piece."""
    made, calls = [], []

    class Word:
        def __init__(self, word, start, end):
            self.word, self.start, self.end = word, start, end

    class Segment:
        def __init__(self, words):
            self.words = words

    class Model:
        def __init__(self, name, device, compute_type):
            made.append({"model": name, "device": device, "compute_type": compute_type})

        def transcribe(self, path, **kwargs):
            calls.append({"path": str(path), **kwargs})
            n = len(calls)
            return iter([Segment([Word(f" local{n}a", 0.2, 0.6), Word(f"local{n}b", 0.7, 1.1)])]), types.SimpleNamespace(language="en", duration=9.0)

    module = types.ModuleType("faster_whisper")
    module.WhisperModel = Model
    monkeypatch.setitem(sys.modules, "faster_whisper", module)
    monkeypatch.setattr(transcribe, "local_available", lambda: True)
    monkeypatch.setattr(transcribe, "LOCAL_CHUNK_SECONDS", 10)
    return made, calls


@needs_ffmpeg
def test_local_whisper_is_built_once_and_asked_for_word_times_on_each_piece(tmp_path, fake_whisper):
    made, calls = fake_whisper
    logs = []
    result = transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=25), cache_dir=tmp_path / "c", settings=settings({}), log=logs.append)
    assert made == [{"model": "base", "device": "cpu", "compute_type": "int8"}]  # one model for all three pieces
    assert len(calls) == 3 and all(c["word_timestamps"] is True and c["vad_filter"] is True and c["language"] is None for c in calls)
    assert [w["word"] for w in result.words] == ["local1a", "local1b", "local2a", "local2b", "local3a", "local3b"]
    assert [w["start"] for w in result.words] == [0.2, 0.7, 10.2, 10.7, 20.2, 20.7]  # each piece's own time plus its offset
    assert result.backend == "local" and logs.count("Transcribing 3/3 parts") == 1


@needs_ffmpeg
def test_local_whisper_uses_the_graphics_card_when_there_is_one(tmp_path, fake_whisper, monkeypatch):
    made, _ = fake_whisper
    ctranslate2 = types.ModuleType("ctranslate2")
    ctranslate2.get_cuda_device_count = lambda: 1
    monkeypatch.setitem(sys.modules, "ctranslate2", ctranslate2)
    transcribe.transcribe_media(make_video(tmp_path / "v.mp4", seconds=4), cache_dir=tmp_path / "c", settings=settings({"CLIPPER_STT_LOCAL_MODEL": "small"}), log=lambda m: None)
    assert made == [{"model": "small", "device": "cuda", "compute_type": "float16"}]


@needs_ffmpeg
def test_a_finished_local_transcript_is_not_run_again(tmp_path, fake_whisper):
    made, calls = fake_whisper
    video, cache = make_video(tmp_path / "v.mp4", seconds=4), tmp_path / "c"
    transcribe.transcribe_media(video, cache_dir=cache, settings=settings({}), log=lambda m: None)
    transcribe.transcribe_media(video, cache_dir=cache, settings=settings({}), log=lambda m: None)
    assert len(made) == 1 and len(calls) == 1
