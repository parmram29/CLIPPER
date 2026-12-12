"""Typing a key into the app: it is checked, written into the project's .env without disturbing anything else, and never shown again.

The writer is tested on real files; the page's end of it is tested through the real server.
"""

import os
import stat
from pathlib import Path

import pytest
from dotenv import dotenv_values

from clipper.gui import settings
from clipper.gui.settings import SettingsError
from test_gui_server import App, app  # noqa: F401 - the same running app the server tests use

# Built from fragments, as tests/test_repo_hygiene.py does, so this file never holds a whole key-shaped string.
CLAUDE_KEY = "sk-" + "ant-api03-AbCdEfGhIjKlMnOpQrStUvWxYz0123456789_-wxyz"
OTHER_SERVICE_KEY = "sk-" + "proj-AbCdEfGhIjKlMnOpQrStUvWx"
STT_KEY = "gsk_AbCdEfGhIjKlMnOpQrStUvWxYz0123456789"
GOOGLE_ID = "1234567890-abcdefghijklmnop.apps.googleusercontent.com"


# --- what may be saved ------------------------------------------------------------------------------------------------------------------


def test_a_claude_key_is_checked_for_its_shape_and_tidied():
    assert settings.clean("CLIPPER_API_KEY", CLAUDE_KEY) == CLAUDE_KEY
    assert settings.clean("CLIPPER_API_KEY", f'  "{CLAUDE_KEY}"  ') == CLAUDE_KEY  # spaces and quote marks come along when a key is copied
    assert settings.clean("CLIPPER_API_KEY", f"'{CLAUDE_KEY}'") == CLAUDE_KEY


@pytest.mark.parametrize("blank", ["", "   ", None, '""', "''"])
def test_a_blank_value_means_take_the_setting_out(blank):
    assert settings.clean("CLIPPER_API_KEY", blank) is None


@pytest.mark.parametrize(
    "bad",
    [
        OTHER_SERVICE_KEY,  # another service's key must not be saved as the Claude key
        "AbCdEfGhIjKlMnOpQrStUvWxYz",
        CLAUDE_KEY + "\nCLIPPER_BASE_URL=https://evil.example",  # a second setting smuggled in on a new line
        CLAUDE_KEY + " CLIPPER_BASE_URL=x",
        CLAUDE_KEY + "#comment",
        CLAUDE_KEY + "$HOME",
        CLAUDE_KEY + '"',
        CLAUDE_KEY + "`id`",
        CLAUDE_KEY + "\\",
        "sk-ant-" + "a" * 500,
        "sk-ant-short",
    ],
)
def test_a_key_with_anything_odd_in_it_is_refused_so_it_can_never_change_how_the_file_reads(bad):
    with pytest.raises(SettingsError):
        settings.clean("CLIPPER_API_KEY", bad)


def test_the_other_settings_have_their_own_shapes():
    assert settings.clean("CLIPPER_MODEL", "claude-sonnet-5-5") == "claude-sonnet-5-5"
    for bad in ("gpt-4", "claude sonnet", "claude-x\nCLIPPER_API_KEY=y", "claude"):
        with pytest.raises(SettingsError):
            settings.clean("CLIPPER_MODEL", bad)
    assert settings.clean("CLIPPER_STT_BASE_URL", "https://api.groq.com/openai/v1") == "https://api.groq.com/openai/v1"
    for bad in ("http://api.groq.com/openai/v1", "ftp://x.example/v1", "api.groq.com", "https://a b.example/v1", "https://x.example/\nCLIPPER_API_KEY=1"):
        with pytest.raises(SettingsError):
            settings.clean("CLIPPER_STT_BASE_URL", bad)
    assert settings.clean("CLIPPER_STT", "local") == "local"
    with pytest.raises(SettingsError):
        settings.clean("CLIPPER_STT", "everywhere")
    assert settings.clean("CLIPPER_GOOGLE_CLIENT_ID", GOOGLE_ID) == GOOGLE_ID
    with pytest.raises(SettingsError, match="apps.googleusercontent.com"):
        settings.clean("CLIPPER_GOOGLE_CLIENT_ID", "1234567890-abcdefghijklmnop")
    assert settings.clean("CLIPPER_GOOGLE_CLIENT_SECRET", "GOCSPX-AbCdEfGh_12345") == "GOCSPX-AbCdEfGh_12345"
    assert settings.clean("CLIPPER_STT_API_KEY", STT_KEY) == STT_KEY


@pytest.mark.parametrize("name", ["CLIPPER_BASE_URL", "CLIPPER_PROVIDER", "PATH", "LD_PRELOAD", "PYTHONPATH", "HOME", "", "clipper_api_key", "CLIPPER_API_KEY ", "CLIPPER_API_KEY=x"])
def test_only_the_named_settings_can_be_written_and_the_ones_that_could_redirect_a_key_cannot(name):
    with pytest.raises(SettingsError, match="can't be changed from here"):
        settings.clean(name, "https://evil.example")
    with pytest.raises(SettingsError):
        settings.apply("/nonexistent-folder", {name: "x"})


def test_a_value_has_to_be_text():
    for bad in (123, 1.5, True, ["a"], {"a": 1}):
        with pytest.raises(SettingsError, match="has to be text"):
            settings.clean("CLIPPER_API_KEY", bad)


def test_every_preset_value_passes_the_same_checks_as_a_typed_one():
    for service, values in settings.STT_PRESETS.items():
        for name, value in values.items():
            assert settings.clean(name, value) == value, (service, name)
    for model in settings.CLAUDE_MODELS:
        assert settings.clean("CLIPPER_MODEL", model) == model


# --- writing the file -------------------------------------------------------------------------------------------------------------------


def env_file(folder):
    return Path(folder) / ".env"


def test_a_new_env_file_is_made_readable_by_this_person_only(tmp_path):
    assert settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY}) == ["CLIPPER_API_KEY"]
    path = env_file(tmp_path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert path.read_text() == f"{settings.HEADER}\nCLIPPER_API_KEY={CLAUDE_KEY}\n"
    assert [p.name for p in tmp_path.iterdir()] == [".env"]  # no temporary file left over


def test_what_the_person_wrote_is_left_exactly_as_it_was(tmp_path):
    original = (
        "# my settings\n\nCLIPPER_API_KEY=\n# CLIPPER_MODEL=claude-opus-5-5\nCLIPPER_NICHE=gta 6 gaming   # my topic\n\nCLIPPER_REGION=United States\n"
    )
    env_file(tmp_path).write_text(original)
    assert settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_MODEL": "claude-sonnet-5-5"}) == ["CLIPPER_API_KEY", "CLIPPER_MODEL"]
    expected = original.replace("CLIPPER_API_KEY=\n", f"CLIPPER_API_KEY={CLAUDE_KEY}\n") + f"\n{settings.HEADER}\nCLIPPER_MODEL=claude-sonnet-5-5\n"
    assert env_file(tmp_path).read_text() == expected  # the key went where its empty line was; the commented model line was not touched


def test_a_setting_that_is_in_the_file_more_than_once_ends_up_in_it_once(tmp_path):
    env_file(tmp_path).write_text("CLIPPER_API_KEY=old1\nOTHER=1\nexport CLIPPER_API_KEY=old2\n")
    settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY})
    assert env_file(tmp_path).read_text() == f"CLIPPER_API_KEY={CLAUDE_KEY}\nOTHER=1\n"


def test_a_setting_is_taken_out_with_none_and_only_its_active_lines_go(tmp_path):
    env_file(tmp_path).write_text(f"# CLIPPER_API_KEY=example\nCLIPPER_API_KEY={CLAUDE_KEY}\nKEEP=1\n")
    assert settings.apply(tmp_path, {"CLIPPER_API_KEY": None}) == ["CLIPPER_API_KEY"]
    assert env_file(tmp_path).read_text() == "# CLIPPER_API_KEY=example\nKEEP=1\n"
    before = env_file(tmp_path).stat().st_mtime_ns
    assert settings.apply(tmp_path, {"CLIPPER_API_KEY": None}) == []  # nothing to take out: the file is not even rewritten
    assert env_file(tmp_path).stat().st_mtime_ns == before


def test_windows_line_endings_stay_windows_line_endings(tmp_path):
    env_file(tmp_path).write_bytes(b"A=1\r\nCLIPPER_API_KEY=\r\n")
    settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_MODEL": "claude-haiku-5-5"})
    raw = env_file(tmp_path).read_bytes()
    assert b"\n" not in raw.replace(b"\r\n", b"") and raw.startswith(b"A=1\r\n")


def test_bytes_the_person_wrote_that_are_not_utf8_survive_the_rewrite(tmp_path):
    env_file(tmp_path).write_bytes(b"# caf\xe9 notes\nCLIPPER_API_KEY=\n")
    settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY})
    assert env_file(tmp_path).read_bytes().startswith(b"# caf\xe9 notes\n")


def test_a_loose_env_file_is_tightened_not_loosened(tmp_path):
    env_file(tmp_path).write_text("A=1\n")
    os.chmod(env_file(tmp_path), 0o644)
    settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY})
    assert stat.S_IMODE(env_file(tmp_path).stat().st_mode) == 0o600


def test_an_env_file_that_is_a_link_is_changed_where_it_really_lives(tmp_path):
    real = tmp_path / "elsewhere" / "settings.env"
    real.parent.mkdir()
    real.write_text("A=1\n")
    env_file(tmp_path).symlink_to(real)
    settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY})
    assert env_file(tmp_path).is_symlink() and f"CLIPPER_API_KEY={CLAUDE_KEY}" in real.read_text()


def test_what_is_written_reads_back_the_same_through_the_reader_every_job_uses(tmp_path):
    values = {
        "CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_MODEL": "claude-sonnet-5-5", "CLIPPER_STT_API_KEY": STT_KEY,
        "CLIPPER_STT_BASE_URL": "https://api.groq.com/openai/v1?x=1&y=2", "CLIPPER_STT_MODEL": "whisper-large-v3-turbo",
        "CLIPPER_STT": "api", "CLIPPER_GOOGLE_CLIENT_ID": GOOGLE_ID, "CLIPPER_GOOGLE_CLIENT_SECRET": "GOCSPX-AbCdEfGh_12345",
    }
    settings.apply(tmp_path, values)
    assert dict(dotenv_values(env_file(tmp_path))) == values


def test_a_failed_write_leaves_the_old_file_and_no_leftovers(tmp_path, monkeypatch):
    env_file(tmp_path).write_text("A=1\n")

    def boom(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(settings.os, "replace", boom)
    with pytest.raises(OSError):
        settings.apply(tmp_path, {"CLIPPER_API_KEY": CLAUDE_KEY})
    assert env_file(tmp_path).read_text() == "A=1\n" and [p.name for p in tmp_path.iterdir()] == [".env"]


def test_what_the_page_may_know_about_a_setting_never_includes_a_whole_key(monkeypatch):
    monkeypatch.delenv("CLIPPER_STT_API_KEY", raising=False)
    monkeypatch.setenv("CLIPPER_API_KEY", CLAUDE_KEY)
    shown = settings.describe({"CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_STT_BASE_URL": "https://api.groq.com/openai/v1", "CLIPPER_STT_API_KEY": "short"})
    assert shown["CLIPPER_API_KEY"] == {"set": True, "hint": "…wxyz", "from_computer": True}
    assert shown["CLIPPER_STT_BASE_URL"] == {"set": True, "hint": "https://api.groq.com/openai/v1", "from_computer": False}  # not a secret: shown whole
    assert shown["CLIPPER_STT_API_KEY"]["hint"] == "set"  # too short to show any of it
    assert shown["CLIPPER_MODEL"] == {"set": False, "hint": "", "from_computer": False}
    assert CLAUDE_KEY not in repr(shown)


# --- through the app ------------------------------------------------------------------------------------------------------------------


@pytest.fixture
def reads_env_file(monkeypatch):
    """The test suite switches reading .env off so a real one can never leak in. These tests are about reading the one they write."""
    monkeypatch.delenv("CLIPPER_SKIP_DOTENV", raising=False)
    monkeypatch.delenv("CLIPPER_API_KEY", raising=False)


def test_a_key_typed_into_the_page_is_saved_used_and_never_sent_back(app, reads_env_file):
    status, answer = app.post("/api/settings", {"changes": {"CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_MODEL": "claude-sonnet-5-5"}})
    assert status == 200 and answer["changed"] == ["CLIPPER_API_KEY", "CLIPPER_MODEL"] and answer["shadowed"] == []
    assert answer["keys"]["CLIPPER_API_KEY"] == {"set": True, "hint": "…wxyz", "from_computer": False}
    assert answer["keys"]["CLIPPER_MODEL"]["hint"] == "claude-sonnet-5-5"
    assert f"CLIPPER_API_KEY={CLAUDE_KEY}" in (app.server.project_dir / ".env").read_text()
    state = app.get("/api/state")[1]
    assert state["ai"]["configured"] is True and state["ai"]["hint"] == "...wxyz" and state["ai"]["model"] == "claude-sonnet-5-5"
    everywhere = b"".join(app.request("GET", p)[2] for p in ("/api/state", "/api/sessions", "/api/uploads", "/api/google/status")) + str(answer).encode()
    assert CLAUDE_KEY.encode() not in everywhere


def test_a_key_the_computer_already_sets_wins_so_the_page_says_so(app, monkeypatch):
    monkeypatch.setenv("CLIPPER_API_KEY", "sk-" + "ant-the-key-already-in-the-computers-settings-0000")
    status, answer = app.post("/api/settings", {"changes": {"CLIPPER_API_KEY": CLAUDE_KEY}})
    assert status == 200 and answer["shadowed"] == ["CLIPPER_API_KEY"] and answer["keys"]["CLIPPER_API_KEY"]["from_computer"] is True


def test_removing_a_key_from_the_page_takes_it_out_of_the_file(app, reads_env_file):
    app.post("/api/settings", {"changes": {"CLIPPER_API_KEY": CLAUDE_KEY}})
    status, answer = app.post("/api/settings", {"changes": {"CLIPPER_API_KEY": ""}})
    assert status == 200 and answer["changed"] == ["CLIPPER_API_KEY"] and answer["keys"]["CLIPPER_API_KEY"]["set"] is False
    assert "CLIPPER_API_KEY" not in (app.server.project_dir / ".env").read_text()
    assert app.get("/api/state")[1]["ai"]["configured"] is False


@pytest.mark.parametrize(
    "body, message",
    [
        ({}, "nothing to save"), ({"changes": {}}, "nothing to save"), ({"changes": []}, "nothing to save"), ({"changes": "CLIPPER_API_KEY=x"}, "nothing to save"),
        ({"changes": {"CLIPPER_API_KEY": OTHER_SERVICE_KEY}}, "start with sk-ant-"),
        ({"changes": {"CLIPPER_BASE_URL": "https://evil.example"}}, "can't be changed from here"),
        ({"changes": {"CLIPPER_API_KEY": 5}}, "has to be text"),
        ({"changes": {"CLIPPER_API_KEY": CLAUDE_KEY, "CLIPPER_MODEL": "gpt-4"}}, "Pick a Claude model"),
        ({"changes": {f"X{n}": "1" for n in range(30)}}, "nothing to save"),
    ],
)
def test_a_bad_request_is_refused_with_a_reason_and_nothing_is_written(app, body, message):
    status, answer = app.post("/api/settings", body)
    assert status == 400 and message in answer["error"]
    assert not (app.server.project_dir / ".env").exists()  # not even the valid half of a mixed request


@pytest.mark.skipif(os.geteuid() == 0, reason="running as root, which can write anywhere")
def test_a_folder_that_cannot_be_written_is_explained(app):
    os.chmod(app.server.project_dir, 0o500)
    try:
        status, answer = app.post("/api/settings", {"changes": {"CLIPPER_API_KEY": CLAUDE_KEY}})
    finally:
        os.chmod(app.server.project_dir, 0o700)
    assert status == 500 and "couldn't write the .env file" in answer["error"]


def test_the_state_offers_the_services_and_models_the_page_can_fill_in(app):
    presets = app.get("/api/state")[1]["presets"]
    assert presets["models"] == ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"]
    assert presets["stt"]["groq"]["CLIPPER_STT_MODEL"] == "whisper-large-v3-turbo" and presets["stt"]["openai"]["CLIPPER_STT_BASE_URL"] == "https://api.openai.com/v1"
    keys = app.get("/api/state")[1]["keys"]
    assert keys["CLIPPER_API_KEY"]["hint"] == "…efgh" and "test-key-abcdefgh" not in str(keys)  # the key the test app runs with: only its end is shown
