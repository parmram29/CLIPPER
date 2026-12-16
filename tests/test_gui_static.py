import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from clipper import cli

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "clipper" / "gui" / "static"
JS = (STATIC / "app.js").read_text(encoding="utf-8")
CSS = (STATIC / "style.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
LAUNCHER = ROOT / "CLIPPER.command"
PRIVACY_FIRST = re.search(r"const PRIVACY_CHOICES = \[\s*\[\"(\w+)\"", JS).group(1)


def test_the_page_loads_only_its_own_files_and_nothing_from_the_internet():
    for url in re.findall(r'(?:src|href)="([^"#][^"]*)"', HTML):
        assert url.startswith("/static/"), url
    assert "@import" not in CSS and not re.search(r"url\(\s*['\"]?(https?:)?//", CSS)
    assert not re.search(r"""(?:fetch|open|import|importScripts)\(\s*['"`]https?:""", JS)
    assert "<script>" not in HTML and not re.search(r"<script[^>]*>[^<]+</script>", HTML)  # no inline script


def test_the_script_never_builds_html_from_text_or_runs_text_as_code():
    for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setInterval(\"", "setTimeout(\""):
        assert banned not in JS, banned


def test_nothing_is_put_on_the_page_with_the_browsers_own_replaceChildren():
    """The browser writes a missing child (null) as the word "null". fill() in app.js skips it, and is the one place that calls it."""
    assert JS.count(".replaceChildren(") == 1 and "function fill(" in JS


def _calls_that_can_write_null(source: str) -> list[str]:
    """The text of every append()/prepend() call (even one that runs over several lines) that has null or undefined anywhere in it."""
    found = []
    for opening in re.finditer(r"\.(?:append|prepend)\(", source):
        depth, i = 1, opening.end()
        while i < len(source) and depth:
            depth += (source[i] == "(") - (source[i] == ")")
            i += 1
        arguments = source[opening.end() : i - 1]
        if re.search(r"\bnull\b|\bundefined\b", arguments):
            found.append(" ".join(arguments.split())[:100])
    return found


def test_a_missing_child_is_never_handed_to_append_or_prepend():
    """append() and prepend() write null as the word "null" (a screenshot of the publish block showed it). h() and fill() skip it."""
    assert _calls_that_can_write_null(JS) == []


def test_the_check_for_null_children_does_catch_the_bug_it_was_written_for():
    bug = 'box.append(\n  sent ? h("p", {}, "again") : null,\n  h("div", {}, "x"));\nbox.append(h("p", {}, "fine"));'
    assert len(_calls_that_can_write_null(bug)) == 1
    assert _calls_that_can_write_null('parent.prepend(h("div", {}, "x"), other);') == []


def test_the_page_never_needs_an_inline_style_which_the_security_policy_forbids():
    assert not re.search(r'style: "[^"]*:[^"]*"', JS)  # e.g. style: "margin-top:16px"
    assert " style=" not in HTML and "<style" not in HTML


def test_every_class_the_script_uses_has_a_style():
    used = set()
    for text in re.findall(r'class: "([^"]+)"', JS):
        used |= {name for name in text.split() if name}
    missing = sorted(name for name in used if not re.search(rf"\.{re.escape(name)}(?![\w-])", CSS))
    assert missing == [], f"classes used in app.js with no rule in style.css: {missing}"


def _names_that_hide_a_helper(source: str) -> list[tuple[int, str]]:
    """Every place inside a function that declares a name the page's own top-level helpers already use (fill, h, api, toast, ...)."""
    helpers = set(re.findall(r"^  (?:async )?function (\w+)\(", source, re.MULTILINE)) | set(re.findall(r"^  const (\w+) = ", source, re.MULTILINE))
    found = []
    for number, line in enumerate(source.splitlines(), 1):
        if not line.startswith("    "):  # the helpers themselves sit two spaces in, so only deeper lines are inside a function
            continue
        declared = re.findall(r"\b(?:const|let|var|function)\s+(\w+)", line)
        for group in re.findall(r"\b(?:const|let|var)\s*[{\[]([^}\]]*)[}\]]\s*=", line):  # const { key: local, other } = ...
            for part in group.split(","):
                local = part.split(":")[-1].split("=")[0].strip()  # the name after the colon is the one that gets declared
                declared += re.findall(r"^\w+$", local)
        for parameters in re.findall(r"function\s*\w*\s*\(([^)]*)\)", line) + re.findall(r"\(([^()]*)\)\s*=>", line):
            declared += [re.split(r"[=\s]", part.strip().lstrip("{[.").rstrip("}]"))[0] for part in parameters.split(",") if part.strip()]
        declared += re.findall(r"(?<![\w.)\]])(\w+)\s*=>", line)  # a single parameter without brackets: (x) was handled above, x => ... here
        found += [(number, name) for name in dict.fromkeys(declared) if name in helpers]
    return found


def test_no_local_name_hides_one_of_the_pages_own_helpers():
    """A local `const fill = ...` (the progress bar) once hid the fill() helper, so every job screen died with "fill is not a function".
    Nothing else noticed: the script only ever runs in a browser."""
    assert _names_that_hide_a_helper(JS) == []


def test_the_check_for_hidden_helpers_does_catch_the_bug_it_was_written_for():
    sample = (
        "(() => {\n  function fill(parent, ...kids) {}\n  const api = {};\n"
        "  function jobView(id) {\n    const fill = h(\"div\");\n    fill(view, card);\n    const go = (api) => 1;\n    const { api: x, fill: y } = z;\n  }\n})();\n"
    )
    assert [name for _, name in _names_that_hide_a_helper(sample)] == ["fill", "api"]
    assert _names_that_hide_a_helper("(() => {\n  function fill() {}\n  function f() {\n    const barFill = 1;\n    fill(barFill);\n  }\n})();\n") == []


@pytest.mark.skipif(not shutil.which("node"), reason="node isn't installed here; the script is also checked in a real browser by hand")
def test_the_script_is_valid_javascript():
    done = subprocess.run(["node", "--check", str(STATIC / "app.js")], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr


def test_the_page_has_the_basics():
    assert '<html lang="en">' in HTML and 'name="viewport"' in HTML and "<title>CLIPPER</title>" in HTML
    assert 'id="view"' in HTML and 'id="toast"' in HTML and 'role="status"' in HTML
    assert (STATIC / "icon.svg").read_text(encoding="utf-8").startswith("<svg")


def test_the_page_files_ship_inside_the_package():
    config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "clipper.gui" in config["tool"]["setuptools"]["packages"]
    assert config["tool"]["setuptools"]["package-data"]["clipper.gui"] == ["static/*"]
    assert {p.name for p in STATIC.iterdir()} == {"app.js", "style.css", "index.html", "icon.svg"}


def test_the_gui_command_exists_and_takes_no_way_to_expose_it_to_the_network():
    parser = cli.build_parser()
    args = parser.parse_args(["gui", "--port", "9000", "--no-browser"])
    assert (args.command, args.port, args.no_browser) == ("gui", 9000, True)
    assert not hasattr(args, "host")  # there is deliberately no option to listen on anything but this computer


# --- the double-click launcher --------------------------------------------------------------------------------------


def test_the_launcher_is_an_executable_shell_script_with_valid_syntax():
    assert LAUNCHER.is_file() and os.access(LAUNCHER, os.X_OK)
    text = LAUNCHER.read_text(encoding="utf-8")
    assert text.startswith("#!/bin/bash\n")
    assert subprocess.run(["bash", "-n", str(LAUNCHER)], capture_output=True).returncode == 0


@pytest.mark.skipif(not (ROOT / ".git").exists(), reason="not a git checkout")
def test_git_records_the_launcher_as_executable_so_a_fresh_checkout_can_be_double_clicked():
    listed = subprocess.run(["git", "ls-files", "-s", "CLIPPER.command"], cwd=ROOT, capture_output=True, text=True).stdout
    assert listed.startswith("100755 "), listed or "CLIPPER.command is not tracked by git yet"


def test_the_launcher_starts_the_app_from_its_own_folder_and_repairs_a_moved_environment():
    text = LAUNCHER.read_text(encoding="utf-8")
    assert 'dirname "$SOURCE"' in text and 'cd "$HERE"' in text  # works wherever the folder was moved to (tests/test_launcher.py runs it)
    assert '"$PY" -m clipper gui' in text  # not the .venv/bin/clipper launcher, whose path breaks when a folder is moved
    assert "clipper.gui.server" in text and "bash setup.sh" in text
    for risky in ("sudo", "rm -rf", "curl", "wget", "| sh", "| bash", "eval "):
        assert risky not in text, risky


# --- the "My plan" page ------------------------------------------------------------------------------------------------------------


def test_every_address_the_page_calls_is_one_the_server_answers():
    server_source = (ROOT / "clipper" / "gui" / "server.py").read_text(encoding="utf-8")
    called = set(re.findall(r'"(/api/[a-z/_-]+)"', JS))
    assert called, "the page calls no addresses at all?"
    for address in sorted(called):
        assert f'"{address}"' in server_source, f"the page calls {address} but the server has no route for it"


def test_the_addresses_built_for_each_google_service_exist_on_the_server():
    server_source = (ROOT / "clipper" / "gui" / "server.py").read_text(encoding="utf-8")
    services = set(re.findall(r'(?:connectButton|disconnectButton)\("(\w+)"', JS)) | set(re.findall(r'connectGoogle\([^)]*,\s*"(\w+)"\)', JS))
    assert services == {"google", "youtube"}, services
    for service in services:
        for verb in ("connect", "status", "disconnect"):
            assert f'"/api/{service}/{verb}"' in server_source, f"the page can call /api/{service}/{verb} but the server has no route for it"


def test_the_setup_page_has_a_youtube_card_after_the_google_drive_card():
    cards = JS[JS.index("fill(view, h(\"div\", {},\n      h(\"h1\", {}, \"Is everything ready?\")"):]
    assert cards.index("googleCard(refresh)") < cards.index("youtubeCard(refresh)") < cards.index("videosCard(refresh)")


def test_the_google_setup_says_where_to_go_and_why_and_serves_both_google_features():
    """"Go to Google Cloud" left a first-time user asking where that is and why they need it at all."""
    cards = JS[JS.index("function cloudConsoleLink("):JS.index("function videosCard(")]
    assert 'href: "https://console.cloud.google.com/"' in cards
    assert 'rel: "noopener noreferrer"' in cards and 'target: "_blank"' in cards  # outside links never get the page's window
    assert len(re.findall(r"(?<!function )cloudConsoleLink\(\)", cards)) == 2  # the Drive steps and the YouTube steps both link to it
    assert "Why you need this" in cards and "registered with Google" in cards
    assert "“Google Drive API”" in cards and "“YouTube Data API v3”" in cards  # one setup, both APIs
    assert "Follow the steps on the Google Drive card above" in cards  # someone who only wants YouTube is told where the steps are


def test_publishing_defaults_to_private_and_only_the_public_button_can_confirm():
    """The page is the only thing that can say "I meant public", so what it sends is pinned here (the server side is in test_gui_youtube.py)."""
    assert PRIVACY_FIRST == "private"
    assert JS.count("confirm_public") == 1
    assert re.search(r'if \(privacy === "public"\) body\.confirm_public = true;', JS)
    assert JS.count('kind: "youtube"') == 1  # one place starts an upload: the button under a made clip
    assert re.search(r"if \(sent\) body\.again = true;", JS)  # a second copy only for a clip that is already on the channel
    publish = JS[JS.index("function publishBlock("):JS.index("function socialBlock(")]
    assert 'sent || privacy === "public"' in publish and "twoStep(" in publish  # public, and a second copy, both take a second click


def test_the_choice_of_who_can_watch_is_never_remembered_between_visits():
    for line in JS.splitlines():
        if "localStorage" in line or "sessionStorage" in line:
            assert "privacy" not in line.lower() and "youtube" not in line.lower(), line


def test_the_plan_page_is_in_the_menu_and_has_a_route_and_talks_to_the_profile_address():
    assert 'href="#/plan"' in HTML and 'data-nav="plan"' in HTML
    assert re.search(r"\[/\^#\\/plan\$/, planView\]", JS), "no route for #/plan"
    plan_code = JS[JS.index("function planView("):]
    assert '"/api/creator"' in plan_code


def test_the_plan_page_shows_where_each_line_comes_from_and_the_links_it_cites():
    card = JS[JS.index("function planCard("):JS.index("const HASHTAG_CHOICES")]
    for field in ("basis_label", "item.url", "item.source", "plan.note", "source.says", "source.url"):  # the note carries the date it was checked
        assert field in card, field
    # the reports and interviews the lines about one creator cite, each with how far to trust it
    for field in ("plan.reports", "report.url", "report.name", "report.kind", "report.says", "report.quality"):
        assert field in card, field
    # and how CLIPPER read each one: in full, or only through a search summary because the page could not be opened
    for field in ("report.opened", "report.checked", "Opened and read in full on", "because the page could not be opened"):
        assert field in card, field
    assert 'rel: "noopener noreferrer"' in card and 'target: "_blank"' in card  # outside links never get the page's window


def test_a_page_that_has_no_reports_still_draws_the_plan():
    # an older server sends no "reports" at all; the page must not fail on it
    card = JS[JS.index("function planCard("):JS.index("const HASHTAG_CHOICES")]
    assert "plan.reports && plan.reports.length ?" in card


def test_the_plan_names_the_label_the_clip_card_really_shows():
    from clipper import plan

    section = next(s for s in plan.build(None).sections if s.id == "playbook")
    assert any('"may over-promise"' in item.text for item in section.items)
    assert '"may over-promise"' in JS


def test_a_hashtag_that_came_from_the_live_sources_is_marked_and_the_others_say_what_they_are_for():
    chip = JS[JS.index("const TAG_ROLES"):JS.index("function socialBlock")]
    for role in ("brand", "niche", "trend", "clip"):
        assert re.search(rf"\b{role}:", chip), role
    assert '"chip" + (role === "trend" ? " good" : "")' in chip
    assert "chip good" in CSS or ".chip.good" in CSS


def test_the_niche_picker_allows_no_more_than_the_limit_the_server_enforces():
    plan_code = JS[JS.index("function planView("):]
    assert "limits.niches" in plan_code, "the picker must read its limit from the server, which is the one that enforces it"


def test_a_clip_card_says_when_a_title_over_promises_and_when_a_clip_keeps_its_promise():
    card = JS[JS.index("function pickCard("):JS.index("async function sessionView(")]
    # the judge's promise score is 0-2: only the two ends get a chip, and a session judged before the score existed (null) gets neither
    assert 'pick.promise === 0 ? h("span", { class: "chip warn"' in card and '"may over-promise"' in card
    assert 'pick.promise === 2 ? h("span", { class: "chip good"' in card and '"keeps its promise"' in card
    assert "pick.promise !== null" not in card  # null must never be read as a score
    assert ".chip.warn" in CSS and ".chip.good" in CSS
