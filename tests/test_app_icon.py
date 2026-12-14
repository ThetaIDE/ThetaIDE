"""Application icon setup (frontend/app_icon.py): Windows taskbar ID and the Linux desktop entry."""
import sys
from unittest import mock

import pytest

from frontend import app_icon


def test_logo_file_exists():
    assert app_icon.ICON_PATH.is_file() and app_icon.ICON_PATH.suffix == ".svg"


def test_windows_app_id_is_skipped_elsewhere():
    with mock.patch.object(app_icon.sys, "platform", "linux"):
        assert app_icon.set_windows_app_id() is False


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_windows_app_id_is_set():
    with mock.patch("ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID", return_value=0) as call:
        assert app_icon.set_windows_app_id() is True
    assert call.call_args.args[0].value == app_icon.WINDOWS_APP_ID


def test_desktop_entry_matches_the_app():
    text = app_icon.desktop_entry("/usr/bin/python3", "/home/me/Theta-IDE")
    lines = dict(line.split("=", 1) for line in text.splitlines()[1:])
    assert text.startswith("[Desktop Entry]\n")
    assert lines["Exec"] == '"/usr/bin/python3" -m frontend' and lines["Path"] == "/home/me/Theta-IDE"
    assert lines["Icon"] == app_icon.ICON_NAME
    assert lines["StartupWMClass"] == app_icon.DESKTOP_FILE_NAME


def test_install_desktop_entry(tmp_path):
    entry, icon = app_icon.install_desktop_entry(data_home=tmp_path, python="/opt/venv/bin/python")
    # The file name must equal QApplication.setDesktopFileName so Wayland compositors find the icon.
    assert entry == tmp_path / "applications" / f"{app_icon.DESKTOP_FILE_NAME}.desktop"
    assert icon == tmp_path / "icons" / "hicolor" / "scalable" / "apps" / f"{app_icon.ICON_NAME}.svg"
    assert icon.read_bytes() == app_icon.ICON_PATH.read_bytes()
    assert 'Exec="/opt/venv/bin/python" -m frontend' in entry.read_text(encoding="utf-8")
    assert f"Path={app_icon.ICON_PATH.parents[2]}" in entry.read_text(encoding="utf-8")


def test_macos_icon_sits_on_apples_icon_grid():
    # A full-bleed tile draws larger than every other app in the Dock; Apple's grid insets it 100/1024,
    # and the margin holds the shadow other Dock icons cast.
    pytest.importorskip("PyQt6.QtSvg")
    image = app_icon.macos_icon_image(1024)
    pixel = image.pixelColor
    assert pixel(512, 512).alpha() == 255
    for inside in ((512, 105), (105, 512), (918, 512), (512, 918)):
        assert pixel(*inside).alpha() == 255
    assert pixel(512, 40).alpha() == 0 and pixel(40, 512).alpha() < 8
    assert 0 < pixel(512, 945).alpha() < 255  # the shadow beneath the tile
    assert pixel(512, 110).lightness() > pixel(512, 900).lightness()  # lit from the top
