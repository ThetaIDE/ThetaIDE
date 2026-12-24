"""Create a local ThetaIDE.app launcher around this checkout's virtualenv."""

from __future__ import annotations

import hashlib
import os
import plistlib
import subprocess
import sys
import sysconfig
from pathlib import Path
from tempfile import TemporaryDirectory

PROJECT_ROOT = Path(__file__).resolve().parents[1]
APP_PATH = PROJECT_ROOT / ".thetaide" / "ThetaIDE.app"
CONTENTS = APP_PATH / "Contents"
LAUNCHER_SOURCE = Path(__file__).with_name("macos_launcher.m")


def build_icon(destination: Path) -> None:
    sys.path.insert(0, str(PROJECT_ROOT))
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    from PyQt6.QtCore import Qt
    from PyQt6.QtGui import QGuiApplication
    from frontend.app_icon import macos_icon_image

    app = QGuiApplication([])
    destination.parent.mkdir(parents=True)
    image = macos_icon_image()
    with TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "ThetaIDE.iconset"
        iconset.mkdir()
        for points in (16, 32, 128, 256, 512):
            for scale, suffix in ((1, ""), (2, "@2x")):
                pixels = points * scale
                path = iconset / f"icon_{points}x{points}{suffix}.png"
                scaled = image.scaled(pixels, pixels, transformMode=Qt.TransformationMode.SmoothTransformation)
                if not scaled.save(str(path)):
                    raise RuntimeError(f"Could not write the ThetaIDE icon at {points} points ({scale}x)")
        subprocess.run(["/usr/bin/iconutil", "-c", "icns", "-o", str(destination), str(iconset)], check=True)
    app.quit()


def main() -> None:
    checkout_id = hashlib.sha256(os.fsencode(PROJECT_ROOT)).hexdigest()[:24]
    plist = {
        "CFBundleExecutable": "ThetaIDE",
        "CFBundleIdentifier": f"org.thetaide.ide.local.{checkout_id}",
        "CFBundleIconFile": "ThetaIDE.icns",
        "CFBundleURLTypes": [{
            "CFBundleURLName": "org.thetaide.ide.local.viewer",
            "CFBundleURLSchemes": ["thetaide"],
        }],
        "CFBundleName": "ThetaIDE",
        "CFBundleDisplayName": "ThetaIDE",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "0.1.0",
        "CFBundleVersion": "4",
        "LSUIElement": False,
        "LSBackgroundOnly": False,
        "NSPrincipalClass": "NSApplication",
        "NSHighResolutionCapable": True,
    }
    APP_PATH.parent.mkdir(parents=True, exist_ok=True)
    # Compile and sign a complete bundle before publishing its executable and metadata.
    with TemporaryDirectory(dir=APP_PATH.parent) as tmp:
        bundle = Path(tmp) / APP_PATH.name
        contents = bundle / "Contents"
        executable = contents / "MacOS" / plist["CFBundleExecutable"]
        executable.parent.mkdir(parents=True)
        framework = sysconfig.get_config_var("PYTHONFRAMEWORK")
        library = (Path(sys.base_prefix) / framework if framework else
                   Path(sysconfig.get_config_var("LIBDIR")) / sysconfig.get_config_var("LDLIBRARY"))
        subprocess.run(
            ["/usr/bin/clang", "-fobjc-arc", "-framework", "Cocoa", "-framework", "UserNotifications",
             "-I", sysconfig.get_path("include"), "-Wl,-export_dynamic",
             str(LAUNCHER_SOURCE), str(library), "-o", str(executable)],
            check=True,
        )
        icon = contents / "Resources" / plist["CFBundleIconFile"]
        build_icon(icon)
        (contents / "Info.plist").write_bytes(plistlib.dumps(plist))
        subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(bundle)], check=True)
        if APP_PATH.is_dir():
            (CONTENTS / "MacOS").mkdir(parents=True, exist_ok=True)
            (contents / "Info.plist").replace(CONTENTS / "Info.plist")
            executable.replace(CONTENTS / "MacOS" / executable.name)
            (CONTENTS / "Resources").mkdir(exist_ok=True)
            icon.replace(CONTENTS / "Resources" / icon.name)
            (CONTENTS / "_CodeSignature").mkdir(exist_ok=True)
            (contents / "_CodeSignature" / "CodeResources").replace(CONTENTS / "_CodeSignature" / "CodeResources")
            # Refresh the bundle timestamp so Launch Services notices the new resources on launch.
            APP_PATH.touch()
        else:
            bundle.rename(APP_PATH)

    print(f"Created {APP_PATH}")
    print(f"Launch with: open -n {APP_PATH}")


if __name__ == "__main__":
    main()
