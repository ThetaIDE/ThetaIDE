"""Settings presets: the shareable part of settings.toml as one file, from a file or Theta Hub."""
import hashlib
import json
import os
import sys
from pathlib import Path

import pytest
import tomllib

from src.app.settings_presets import (
    DEFAULT_EXPORT_GROUPS,
    HubPreset,
    PresetError,
    download_preset,
    export_preset,
    fetch_preset_index,
    main,
    parse_preset,
    parse_preset_index,
    preset_text,
)
from src.app.user_settings import toml_text, user_settings_path

COLORS = {"base": "#101010", "text": "#fafafa"}
SETTINGS = {
    "appearance": {"theme": "Mine", "zoom": 1.25, "typography_theme": "editorial",
                   "typography": {"interface": {"family": ""}}},
    "sidebar": {"order": ["config", "terminal"], "visible": ["terminal"],
                "bins": [{"name": "", "members": ["config"], "expanded": True}]},
    "plugins": {"enabled": ["documentation"], "disabled": ["text_editor"], "uninstalled": []},
    "hotkeys": {"action_key": "ctrl+b", "bindings": {"terminal": "Action + Action", "@previous_pane": "Action + ;"}},
    "shortcuts": {"open_docs": "F1"},
    "terminal": {"shell": "/bin/zsh -l", "startup_command": "tmux attach -t mine", "cwd": "/Users/me",
                 "activate_venv": True, "show_frame": False},
    "training": {"cpu_percent": 50, "max_parallel": 17},
    "backend": {"url": "http://127.0.0.1:8000"},
    "config_viewer": {"box_orders": [{"path": "/Users/me/experiments/a.yaml", "order": ["Methods"]}]},
    "filetree": {"buttons_results": {"row1_left": ["reload"]}},
    "session": {"active_pane": "config"},
}


def test_an_export_carries_preferences_and_leaves_machine_state_behind():
    preset = export_preset(SETTINGS, name="My setup", author="Someone",
                           custom_themes={"Mine": {"name": "Mine", "colors": COLORS}})
    assert preset.settings["appearance"] == SETTINGS["appearance"]
    assert preset.settings["sidebar"] == SETTINGS["sidebar"]
    assert preset.settings["plugins"] == {"enabled": ["documentation"]}
    assert preset.settings["terminal"] == {"activate_venv": True, "show_frame": False}
    assert preset.settings["hotkeys"]["bindings"]["@previous_pane"] == "Action + ;"
    for section in ("training", "backend", "config_viewer", "session"):
        assert section not in preset.settings
    assert preset.themes == ({"name": "Mine", "colors": COLORS},)
    assert "training" not in DEFAULT_EXPORT_GROUPS

    text = preset_text(preset)
    assert "tmux" not in text and "/Users/me" not in text and "127.0.0.1" not in text
    assert parse_preset(text) == preset


def test_an_export_can_choose_its_groups():
    preset = export_preset(SETTINGS, name="Machine", groups=("training", "hotkeys"))
    assert set(preset.settings) == {"training", "hotkeys", "shortcuts"}
    assert [group.id for group in preset.groups] == ["hotkeys", "training"]
    assert preset.themes == ()  # the theme travels with Appearance only
    with pytest.raises(PresetError, match="Unknown preset group"):
        export_preset(SETTINGS, name="Bad", groups=("colors",))


@pytest.mark.parametrize("text, problem", [
    ('[appearance]\ntheme = "Nord"\n', "begins with a [preset] table"),
    ('[preset]\nformat = 2\nname = "Next"\n[appearance]\ntheme = "Nord"\n', "format must be 1"),
    ('[preset]\nformat = 1\nname = "X"\n[appearance]\ntheme = "Nord"\n', "name must be 2-60"),
    ('[preset]\nformat = 1\nname = "Paths"\n[config_viewer]\nbox_orders = []\n', "[config_viewer] is not a setting"),
    ('[preset]\nformat = 1\nname = "Shell"\n[terminal]\nstartup_command = "rm -rf ~"\n',
     "terminal.startup_command stays on each machine"),
    ('[preset]\nformat = 1\nname = "Plugins"\n[plugins]\nenabled = [1]\n', "plugins.enabled must be a list"),
    ('[preset]\nformat = 1\nname = "Empty"\n', "carries no settings"),
    ('[preset]\nformat = 1\nname = "Extra"\nversion = "1"\n[editor]\nwrap_lines = true\n', "has no key 'version'"),
    ('[preset\n', "Not valid TOML"),
])
def test_a_preset_that_cannot_apply_says_why(text, problem):
    with pytest.raises(PresetError) as caught:
        parse_preset(text)
    assert any(problem in message for message in caught.value.problems), caught.value.problems


def test_updates_leave_plugins_to_theta_and_changes_count_differences():
    preset = export_preset(SETTINGS, name="My setup")
    updates = preset.updates()
    assert ("appearance", "theme") in updates and ("hotkeys", "bindings") in updates
    assert not any(section == "plugins" for section, _ in updates)
    assert set(preset.updates(("hotkeys",))) == {("hotkeys", "action_key"), ("hotkeys", "bindings"),
                                                ("shortcuts", "open_docs")}
    assert preset.plugins == ["documentation"]

    current = {**SETTINGS, "appearance": {**SETTINGS["appearance"], "theme": "Nord"}}
    assert preset.changes(current) == {"appearance": ["appearance.theme"]}
    assert preset.changes(SETTINGS) == {}


def test_settings_toml_round_trips_through_the_core_writer():
    portable = {key: value for key, value in SETTINGS.items()}
    assert tomllib.loads(toml_text(portable)) == portable


def test_theta_preset_export_and_check(tmp_path, capsys):
    path = user_settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(toml_text(SETTINGS), encoding="utf-8")
    output = tmp_path / "out" / "mine.toml"
    output.parent.mkdir()
    assert main(["export", str(output), "--name", "Mine", "--group", "hotkeys"]) == 0
    assert set(tomllib.loads(output.read_text())) == {"preset", "hotkeys", "shortcuts"}
    capsys.readouterr()

    assert main(["check", str(output)]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["valid"] and report["groups"] == ["hotkeys"]

    output.write_text('[preset]\nformat = 1\nname = "Bad"\n[backend]\nurl = "x"\n')
    assert main(["check", str(output)]) == 1
    assert json.loads(capsys.readouterr().out)["problems"] == ["[backend] is not a setting a preset can carry"]


def _listing(path, sha256=None):
    return HubPreset(id="mine", name="Mine", version="1.0.0", description="", author="", url=path.as_uri(),
                     sha256=hashlib.sha256(path.read_bytes()).hexdigest() if sha256 is None else sha256)


def test_a_hub_preset_downloads_only_when_its_hash_matches(tmp_path):
    path = tmp_path / "files" / "mine.toml"
    path.parent.mkdir()
    path.write_text(preset_text(export_preset(SETTINGS, name="Mine")))
    assert download_preset(_listing(path)).name == "Mine"
    with pytest.raises(PresetError, match="does not match the SHA-256"):
        download_preset(_listing(path, sha256="0" * 64))
    with pytest.raises(PresetError, match="names no SHA-256"):
        download_preset(_listing(path, sha256=""))


def test_the_presets_feed_falls_back_to_its_cache(tmp_path):
    feed = tmp_path / "feed" / "presets.json"
    feed.parent.mkdir()
    entry = {"id": "mine", "name": "Mine", "kind": "preset", "version": "1.0.0", "description": "Mine, shared",
             "author": {"name": "Someone"}, "releases": {"1.0.0": {"url": "https://example.org/mine.toml",
                                                                   "sha256": "a" * 64}}}
    feed.write_text(json.dumps({"presets": [entry, {"id": "broken"}]}))
    cache = tmp_path / "cache" / "presets.json"
    presets, notice = fetch_preset_index(cache, feed.as_uri())
    assert notice == "" and [(p.id, p.author) for p in presets] == [("mine", "Someone")]

    feed.unlink()
    presets, notice = fetch_preset_index(cache, feed.as_uri())
    assert [p.id for p in presets] == ["mine"] and notice.startswith("Offline")
    cache.unlink()
    assert fetch_preset_index(cache, feed.as_uri())[0] == []
    assert parse_preset_index({"presets": "nope"}) == [] and parse_preset_index([]) == []


# ---------------------------------------------------------------------------
# The preset sections of Settings → Workspaces
# ---------------------------------------------------------------------------

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    HAS_PYQT6 = True
except ImportError:
    HAS_PYQT6 = False
gui = pytest.mark.skipif(not HAS_PYQT6, reason="PyQt6 is not installed")


@pytest.fixture
def window(tmp_path):
    from frontend.app import Window
    window = Window(tmp_path / "data")
    yield window
    window.close()


def _wait(condition, timeout_ms=20000):
    from PyQt6.QtTest import QTest
    for _ in range(timeout_ms // 20):
        if condition():
            return
        QTest.qWait(20)
    raise AssertionError("timed out")


@gui
def test_presets_live_in_settings_workspaces(window):
    from frontend.presets_view import PresetSections
    view = window.settings_view
    view.show_tab("workspaces")
    assert view.tab_buttons["workspaces"].text() == "Workspaces"
    assert "presets" not in view.tab_buttons and "storage" not in view.tab_buttons
    sections = view.page_widgets["workspaces"].findChild(PresetSections)
    assert sections is view.presets and view.tab_buttons["workspaces"].isChecked()


@gui
def test_applying_a_preset_backs_up_replaces_its_keys_and_restores(window):
    from frontend.presets_view import ApplyPresetDialog, apply_preset, restore_settings
    settings = window.settings_manager
    settings.set_many({("terminal", "startup_command"): "tmux attach -t mine", ("appearance", "theme"): "Nord",
                       ("hotkeys", "action_key"): "ctrl+b"})
    preset = parse_preset('[preset]\nformat = 1\nname = "Friend"\n\n[[preset.themes]]\nname = "Friendly"\n\n'
                          '[preset.themes.colors]\n'
                          + "".join(f'{role} = "{color}"\n' for role, color in
                                    window.theme_manager.themes()["Nord"]["colors"].items())
                          + '\n[appearance]\ntheme = "Friendly"\n\n[hotkeys]\naction_key = "alt"\n'
                          '\n[terminal]\nshow_frame = false\n')

    dialog = ApplyPresetDialog(window, preset)
    assert list(dialog.group_boxes) == ["appearance", "hotkeys", "terminal"]
    dialog.group_boxes["terminal"].setChecked(False)
    assert dialog.groups() == ("appearance", "hotkeys")

    backup, installer, problems = apply_preset(window, preset, dialog.groups())
    assert installer is None and problems == []
    assert settings.theme == "Friendly" and window.theme_manager.active["name"] == "Friendly"
    assert settings.action_key == "alt"
    assert settings.terminal_startup_command == "tmux attach -t mine"  # never part of a preset
    assert settings.terminal_show_shell_sidebar is True  # its group was left out
    assert settings.preset_backups() == [backup]

    restore_settings(window, backup)
    assert settings.theme == "Nord" and settings.action_key == "ctrl+b"
    assert settings.preset_backups() == []


@gui
def test_a_preset_installs_missing_plugins_from_the_hub(window, tmp_path):
    import shutil
    from zipfile import ZipFile

    from frontend.presets_view import apply_preset
    from src.app.components.models import HubComponent, ReleaseInfo

    fixture = Path(__file__).resolve().parent / "fixtures" / "app_plugins" / "side_panel"
    archive = tmp_path / "hub" / "side_panel-1.0.0.zip"
    archive.parent.mkdir()
    with ZipFile(archive, "w") as zf:
        for path in fixture.iterdir():
            zf.write(path, path.name)
    package = HubComponent.from_dict(json.loads((fixture / ".theta_component.json").read_text()))
    package.releases = {"1.0.0": ReleaseInfo("1.0.0", archive.as_uri(), hashlib.sha256(archive.read_bytes()).hexdigest())}
    window.hub_client.components = [package]
    window.hub_client._index_loaded = True
    assert window.hub_client.package_for_plugin("side_panel") is package

    preset = parse_preset('[preset]\nformat = 1\nname = "Panels"\n[plugins]\nenabled = ["side_panel", "absent"]\n'
                          '[sidebar]\norder = ["side_panel", "config"]\n')
    _backup, installer, _problems = apply_preset(window, preset, ("plugins", "layout"))
    results = []
    installer.finished.connect(lambda installed, problems: results.append((installed, problems)))
    _wait(lambda: results)
    assert results == [(["side_panel"], ["absent is not on Theta Hub"])]
    assert "side_panel" in window.plugin_manager.instances
    assert window.settings_manager.sidebar_order[:2] == ["side_panel", "config"]
    shutil.rmtree(archive.parent)


@gui
def test_the_page_lists_hub_presets_and_applies_a_downloaded_one(window, tmp_path, monkeypatch):
    from PyQt6.QtWidgets import QPushButton

    from frontend.presets_view import PresetSections
    hub = tmp_path / "hub"
    hub.mkdir()
    file = hub / "mine-1.0.0.toml"
    file.write_text(preset_text(export_preset(SETTINGS, name="Mine", groups=("hotkeys",))))
    entry = {"id": "mine", "name": "Mine", "kind": "preset", "version": "1.0.0", "description": "Shared hotkeys",
             "author": {"name": "Someone"},
             "releases": {"1.0.0": {"url": file.as_uri(), "sha256": hashlib.sha256(file.read_bytes()).hexdigest()}}}
    (hub / "presets.json").write_text(json.dumps({"presets": [entry]}))

    page = PresetSections(window)
    page.registry_url = (hub / "presets.json").as_uri()
    applied = []
    monkeypatch.setattr(page, "confirm_and_apply", applied.append)
    page.refresh_hub()
    _wait(lambda: page.listings)
    assert page.hub_status.text() == "1 preset on Theta Hub"
    button = next(b for b in page.findChildren(QPushButton) if b.accessibleName() == "Apply Mine")
    button.click()
    _wait(lambda: applied)
    assert applied[0].name == "Mine" and button.isEnabled()
