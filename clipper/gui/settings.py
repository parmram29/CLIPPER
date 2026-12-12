"""Saving a person's own keys and choices from the app into the project's ``.env`` file.

``.env`` is where CLIPPER has always read its settings from. This lets someone who has never opened a text editor type their key into
the page instead. A key is a secret, so:

* Only the settings named in ``FIELDS`` can be written, and each value is checked for its shape. A value is one plain token (no spaces,
  quotes, ``$`` or ``#``), so it can never change how the rest of the file is read.
* A key is never sent back to the page, only its last four characters.
* The file is replaced in one step (a crash cannot leave half a file) and made readable by this person only.
* Everything else in the file (comments, other settings, the order) stays exactly as it was.
* If the computer's own settings already define the same name, those win over ``.env`` (that is how CLIPPER reads settings), so the
  page is told, rather than saying a key is saved and then not using it.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from .. import claude_client, config

ENV_FILE = ".env"
HEADER = "# Added by the CLIPPER app"


class SettingsError(ValueError):
    """A value that cannot be saved. The message is written for the person, so it is safe to show."""


def _token(pattern: str, message: str, low: int = 1, high: int = 400) -> Callable[[str], str]:
    regex = re.compile(pattern)

    def check(value: str) -> str:
        if not low <= len(value) <= high or not regex.fullmatch(value):
            raise SettingsError(message)
        return value

    return check


def _claude_key(value: str) -> str:
    if not value.startswith(config.ANTHROPIC_KEY_PREFIX):
        raise SettingsError(
            f"That doesn't look like a Claude key: they start with {config.ANTHROPIC_KEY_PREFIX}. Make one at platform.claude.com "
            "(Settings, API keys)."
        )
    return _token(r"[A-Za-z0-9_-]+", "A Claude key has only letters, numbers, - and _. Copy it again without any spaces.", 20, 400)(value)


def _claude_model(value: str) -> str:
    if not value.startswith("claude-"):
        raise SettingsError("Pick a Claude model.")
    return _token(r"[a-z0-9][a-z0-9.\-]*", "That isn't a model name.", 3, 60)(value)


def _https_address(value: str) -> str:
    parts = urlparse(value)
    if parts.scheme != "https" or not parts.netloc or not re.fullmatch(r"[A-Za-z0-9._~:/?&=%+@\-]{8,300}", value):
        raise SettingsError("That isn't a web address that starts with https://")
    return value


def _one_of(*allowed: str) -> Callable[[str], str]:
    def check(value: str) -> str:
        if value not in allowed:
            raise SettingsError(f"That has to be one of: {', '.join(allowed)}.")
        return value

    return check


@dataclass(frozen=True)
class Field:
    name: str
    secret: bool
    check: Callable[[str], str]


FIELDS: dict[str, Field] = {
    f.name: f
    for f in (
        Field("CLIPPER_API_KEY", True, _claude_key),
        Field("CLIPPER_MODEL", False, _claude_model),
        Field("CLIPPER_STT_API_KEY", True, _token(r"[A-Za-z0-9._\-]+", "A speech-to-text key has only letters, numbers, . - and _.", 16, 300)),
        Field("CLIPPER_STT_BASE_URL", False, _https_address),
        Field("CLIPPER_STT_MODEL", False, _token(r"[A-Za-z0-9._\-/]+", "That isn't a model name.", 2, 80)),
        Field("CLIPPER_STT", False, _one_of("auto", "api", "local", "off")),
        Field("CLIPPER_GOOGLE_CLIENT_ID", False, _token(r"[A-Za-z0-9._\-]+\.apps\.googleusercontent\.com", "A Google client ID ends with .apps.googleusercontent.com.", 30, 200)),
        Field("CLIPPER_GOOGLE_CLIENT_SECRET", True, _token(r"[A-Za-z0-9_\-]+", "A Google client secret has only letters, numbers, - and _.", 8, 200)),
    )
}

# Services whose address and model the page can fill in. The addresses are the services' own OpenAI-compatible ones.
STT_PRESETS = {
    "openai": {"CLIPPER_STT_BASE_URL": "https://api.openai.com/v1", "CLIPPER_STT_MODEL": "whisper-1"},
    "groq": {"CLIPPER_STT_BASE_URL": "https://api.groq.com/openai/v1", "CLIPPER_STT_MODEL": "whisper-large-v3-turbo"},
}
CLAUDE_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")

_LINE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=")


def clean(name: str, value: Any) -> str | None:
    """The value to store: checked and tidy, or None for "take this setting out". Raises ``SettingsError`` for anything else."""
    field = FIELDS.get(name)
    if field is None:
        raise SettingsError("That setting can't be changed from here.")
    if value is None:
        return None
    if not isinstance(value, str):
        raise SettingsError("A setting has to be text.")
    text = value.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "\"'":
        text = text[1:-1].strip()  # quote marks come along when a key is copied out of a document
    if not text:
        return None
    return field.check(text)


def _hint(value: str) -> str:
    return "…" + value[-4:] if len(value) > 8 else "set"


def describe(env: Mapping[str, str]) -> dict[str, dict[str, Any]]:
    """What the page may know about each setting: whether it is set, a short hint (never a whole key), and whether the computer's own
    settings are the ones in use. ``env`` is the real environment over ``.env``, the way every job reads it."""
    out: dict[str, dict[str, Any]] = {}
    for name, field in FIELDS.items():
        value = str(env.get(name) or "").strip()
        out[name] = {
            "set": bool(value),
            "hint": (_hint(value) if field.secret else value) if value else "",
            "from_computer": bool(os.environ.get(name, "").strip()),  # then a value saved in .env is ignored: the page says so
        }
    return out


def _read(path: Path) -> tuple[list[str], str]:
    """The file's lines and the line ending it uses. Read as bytes: reading it as text would turn Windows line endings into plain ones
    before they could be noticed, and ``splitlines`` would also break a line at characters that are not line ends in a .env file."""
    try:
        text = path.read_bytes().decode("utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return [], "\n"
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = re.split(r"\r\n|\n", text)
    if lines and lines[-1] == "":
        lines.pop()  # the last line ending does not start another line
    return lines, newline


def _replace(lines: list[str], name: str, value: str | None) -> tuple[list[str], bool]:
    """``lines`` with the setting set where its first line stood (or taken out, for None), and whether it was in the file at all."""
    out: list[str] = []
    found = False
    for line in lines:
        match = _LINE.match(line)
        if match and match.group(1) == name:
            if not found and value is not None:
                out.append(f"{name}={value}")
            found = True  # a repeat of the same setting is dropped, so the file never disagrees with itself
            continue
        out.append(line)
    return out, found


def apply(project_dir: str | Path, changes: Mapping[str, str | None]) -> list[str]:
    """Write ``changes`` (name -> checked value, or None to remove) into ``<project>/.env``. Returns the names that changed."""
    for name in changes:
        if name not in FIELDS:
            raise SettingsError("That setting can't be changed from here.")
    path = (Path(project_dir) / ENV_FILE).resolve()  # a .env that is a link is changed where it really lives, not replaced by a copy
    lines, newline = _read(path)
    changed: list[str] = []
    appended: list[str] = []
    for name, value in changes.items():
        lines, found = _replace(lines, name, value)
        if value is not None and not found:
            appended.append(f"{name}={value}")
        if found or value is not None:
            changed.append(name)
    if not changed:
        return []
    if appended:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append(HEADER)
        lines.extend(appended)
    _write(path, newline.join(lines) + newline)
    return changed


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".env-")  # made readable by this person only
    try:
        with os.fdopen(handle, "w", encoding="utf-8", errors="surrogateescape", newline="") as out:
            out.write(text)
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
