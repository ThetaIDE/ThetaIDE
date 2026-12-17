"""The ThetaIDE logo as the application icon: title bars, the Windows taskbar, the macOS Dock and Linux launchers.

- Windows groups taskbar buttons by AppUserModelID. Without one, ThetaIDE is grouped under python.exe and
  shows Python's icon; with its own ID the taskbar shows the window icon (the logo). Notifications are
  headed by that ID's registered display name and icon, which register_windows_app_identity() writes
  (otherwise Windows shows the raw ID).
- macOS: QApplication.setWindowIcon also sets the Dock icon while the app runs. Dock icons follow Apple's
  icon grid, the tile inset from the canvas edge, so window_icon() insets the logo the same way; a full-bleed
  tile draws larger than every other app in the Dock.
- Linux: X11 window managers read the window icon. Wayland compositors (and launchers) look up the icon
  through a .desktop file named after the app's desktop-file name, which install_desktop_entry() writes.
"""
import os
import sys
from pathlib import Path

ICON_PATH = Path(__file__).resolve().parent / "icons" / "theta_bracket_icon.svg"
ICON_PNG_PATH = ICON_PATH.with_suffix(".png")  # 256 px: Windows notifications can't use the SVG
DESKTOP_FILE_NAME = "ThetaIDE"  # QApplication.setDesktopFileName; the Linux .desktop file must match it
WINDOWS_APP_ID = "ThetaIDE.ResearchWorkspace"
WINDOWS_APP_NAME = "ThetaIDE"  # the name notifications are headed with
ICON_NAME = "thetaide"  # icon-theme name used by the .desktop entry
# Apple's macOS icon grid: on a 1024 px canvas the tile is 824 px, inset 100 px on every side.
MACOS_TILE_FRACTION = 824 / 1024


def set_windows_app_id(app_id=WINDOWS_APP_ID):
    """Give the process its own taskbar identity. Must run before the first window is shown."""
    if sys.platform != "win32":
        return False
    import ctypes

    try:
        return ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p(app_id)) == 0
    except (AttributeError, OSError):
        return False


def register_windows_app_identity(app_id=WINDOWS_APP_ID, name=WINDOWS_APP_NAME, icon=ICON_PNG_PATH, registry=None):
    """Give `app_id` a display name and icon, so notifications read "ThetaIDE" with the logo.

    Writes HKEY_CURRENT_USER\\Software\\Classes\\AppUserModelId\\<app_id> (DisplayName, IconUri): the current
    user only, no admin rights. Values already in place are left alone, so most starts write nothing.
    Returns True when the key holds them afterwards.
    """
    if sys.platform != "win32" and registry is None:
        return False
    if registry is None:
        import winreg as registry
    wanted = {"DisplayName": name}
    if Path(icon).is_file():
        wanted["IconUri"] = str(Path(icon).resolve())
    try:
        with registry.CreateKeyEx(registry.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{app_id}", 0,
                                  registry.KEY_READ | registry.KEY_WRITE) as key:
            for value_name, value in wanted.items():
                try:
                    current, _ = registry.QueryValueEx(key, value_name)
                except OSError:
                    current = None
                if current != value:
                    registry.SetValueEx(key, value_name, 0, registry.REG_SZ, value)
        return True
    except OSError:
        return False


def app_icon():
    """The logo as a QIcon (SVG, so every size the platform asks for is sharp)."""
    from PyQt6.QtGui import QIcon

    return QIcon(str(ICON_PATH))


def _blurred(image, radius):
    """A soft blur of `image`: scaled down and back up smoothly, twice."""
    from PyQt6.QtCore import Qt

    step = max(1, round(radius / 2))
    w, h = image.width(), image.height()
    for _ in range(2):
        small = image.scaled(max(1, w // step), max(1, h // step), Qt.AspectRatioMode.IgnoreAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
        image = small.scaled(w, h, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return image


def macos_icon_image(size=1024):
    """The logo on Apple's icon grid, lit like other Dock icons.

    The tile is scaled to MACOS_TILE_FRACTION of a transparent `size` canvas, with a soft shadow beneath it
    in the margin, a sheen fading down from the top and a thin highlight along the top edge.
    """
    from PyQt6.QtCore import QPointF, QRectF, Qt
    from PyQt6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen
    from PyQt6.QtSvg import QSvgRenderer

    unit = size / 1024
    tile = size * MACOS_TILE_FRACTION
    inset = (size - tile) / 2
    rect = QRectF(inset, inset, tile, tile)
    radius = tile * 190 / 1024  # the SVG tile's corner radius, scaled with it
    shape = QPainterPath()
    shape.addRoundedRect(rect, radius, radius)

    def canvas():
        image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
        image.fill(Qt.GlobalColor.transparent)
        return image

    # Shadows: the tile's silhouette in black, blurred: a wide soft one and a tight one where it meets the Dock.
    silhouette = canvas()
    painter = QPainter(silhouette)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.fillPath(shape, QColor(0, 0, 0))
    painter.end()

    image = canvas()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    for offset, blur, opacity in ((12, 28, 0.32), (2, 4, 0.22)):
        painter.setOpacity(opacity)
        painter.drawImage(QPointF(0, offset * unit), _blurred(silhouette, blur * unit))
    painter.setOpacity(1.0)

    QSvgRenderer(str(ICON_PATH)).render(painter, rect)

    # Sheen: light at the top fading out by the middle, a little shade toward the bottom.
    painter.save()
    painter.setClipPath(shape)
    sheen = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    sheen.setColorAt(0.0, QColor(255, 255, 255, 56))
    sheen.setColorAt(0.5, QColor(255, 255, 255, 0))
    sheen.setColorAt(1.0, QColor(0, 0, 0, 28))
    painter.fillRect(rect, sheen)

    # Edge highlight: a hairline inside the tile, bright at the top and gone by a third of the way down.
    edge = QLinearGradient(rect.topLeft(), rect.bottomLeft())
    edge.setColorAt(0.0, QColor(255, 255, 255, 110))
    edge.setColorAt(0.33, QColor(255, 255, 255, 0))
    width = max(1.0, 3 * unit)
    inner = QPainterPath()
    half = width / 2
    inner.addRoundedRect(rect.adjusted(half, half, -half, -half), radius - half, radius - half)
    painter.setPen(QPen(edge, width))
    painter.drawPath(inner)
    painter.restore()
    painter.end()
    return image


def macos_icon_png(size=1024):
    """macos_icon_image() as PNG bytes, for AppKit."""
    from PyQt6.QtCore import QBuffer, QIODevice

    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    macos_icon_image(size).save(buffer, "PNG")
    return bytes(buffer.data())


def window_icon():
    """The icon for windows. On macOS that is the Dock icon, so it sits on Apple's icon grid; elsewhere app_icon()."""
    if sys.platform != "darwin":
        return app_icon()
    from PyQt6.QtGui import QIcon, QPixmap

    return QIcon(QPixmap.fromImage(macos_icon_image()))


def desktop_entry(python, repo_root):
    """Text of the Linux .desktop entry that launches ThetaIDE from `repo_root` with `python`."""
    return (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=ThetaIDE\n"
        "Comment=General-purpose machine-learning research IDE\n"
        f'Exec="{python}" -m frontend\n'
        f"Path={repo_root}\n"
        f"Icon={ICON_NAME}\n"
        f"StartupWMClass={DESKTOP_FILE_NAME}\n"
        "Terminal=false\n"
        "Categories=Development;Science;\n"
    )


def install_desktop_entry(data_home=None, python=sys.executable):
    """Install the .desktop entry and the logo for the current user (Linux, freedesktop.org layout).

    Writes $XDG_DATA_HOME/applications/ThetaIDE.desktop and
    $XDG_DATA_HOME/icons/hicolor/scalable/apps/thetaide.svg (XDG_DATA_HOME defaults to ~/.local/share).
    Returns the two paths.
    """
    data_home = Path(data_home or os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    icon = data_home / "icons" / "hicolor" / "scalable" / "apps" / f"{ICON_NAME}.svg"
    entry = data_home / "applications" / f"{DESKTOP_FILE_NAME}.desktop"
    icon.parent.mkdir(parents=True, exist_ok=True)
    entry.parent.mkdir(parents=True, exist_ok=True)
    icon.write_bytes(ICON_PATH.read_bytes())
    entry.write_text(desktop_entry(python, ICON_PATH.parents[2]), encoding="utf-8")
    return entry, icon
