# PyInstaller recipe for BurnIT, the same on Windows, macOS and Linux.
#
#     python -m PyInstaller --noconfirm BurnIT.spec
#
# Run it from a clean virtual environment with only requirements.txt installed (build.sh
# makes one): other packages the Python has, such as Anaconda's, can end up inside the app.
#
# Builds a folder app in dist/: dist/BurnIT/BurnIT.exe on Windows, dist/BurnIT.app on macOS,
# dist/BurnIT/BurnIT on Linux. PyInstaller can't cross-compile, so each system builds its
# own; .github/workflows/build.yml does all of them at once on GitHub.
#
# yt-dlp and Deno are not bundled: BurnIT fetches them on first run and keeps them up to
# date, because YouTube changes too often for a frozen copy to keep working.

import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))
from burnit import APP_NAME, __version__  # noqa: E402

datas = [(str(ROOT / "ui"), "ui"), (str(ROOT / "packaging" / "icon-512.png"), "packaging")]
datas += collect_data_files("imageio_ffmpeg", subdir="binaries")  # the bundled ffmpeg
datas += collect_data_files("certifi")

hidden = collect_submodules("burnit") + ["bottle"]
if sys.platform == "win32":
    hidden += ["win32com.client", "pythoncom", "pywintypes", "win32timezone"]
if sys.platform.startswith("linux"):
    hidden += ["qtpy", "PyQt6.QtWebEngineWidgets", "PyQt6.QtWebEngineCore", "PyQt6.QtWebChannel"]

excludes = ["tkinter", "matplotlib", "numpy", "pandas", "scipy", "PIL", "pytest", "playwright"]
if sys.platform.startswith("linux"):
    excludes += ["gi", "PySide6", "PyQt5"]  # the Linux build carries Qt 6 only
else:
    # Windows and macOS use the system's own web view. A Python with Qt installed (Anaconda
    # has it) would otherwise bundle it too: about 400 MB the app never uses.
    excludes += ["PyQt6", "PySide6", "PyQt5", "PySide2", "qtpy", "gi"]

a = Analysis(
    [str(ROOT / "main.py")],
    pathex=[str(ROOT)],
    datas=datas,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)

if sys.platform.startswith("linux"):
    # Qt brings everything it has (3D, multimedia, sensors, 50 MB of translations...). The
    # window only needs the web view and what it links to, so leave the rest out.
    import re

    KEEP_QT = {"Core", "DBus", "Gui", "Network", "OpenGL", "Positioning", "PrintSupport", "Qml", "QmlMeta",
               "QmlModels", "QmlWorkerScript", "Quick", "QuickWidgets", "WebChannel", "WebEngineCore",
               "WebEngineWidgets", "Widgets", "XcbQpa", "Svg", "Concurrent"}
    KEEP_QML = {"QtQml", "QtQuick", "QtWebEngine", "QtWebChannel", "QtPositioning", "QtCore"}

    def wanted(entry) -> bool:
        name = entry[0].replace("\\", "/")
        lib = re.search(r"libQt6([A-Za-z0-9]+)\.so", name)
        if lib:
            part = lib.group(1)
            return part in KEEP_QT or part.startswith(("Wayland", "EglFS", "Xcb"))
        mod = re.match(r"PyQt6/Qt([A-Za-z0-9]+)\.abi3\.so$", name)
        if mod:
            return mod.group(1) in KEEP_QT
        qml = re.match(r"PyQt6/Qt6/qml/([^/]+)/", name)
        if qml:
            return qml.group(1) in KEEP_QML
        if "/translations/" in name:
            return name.endswith(("en-US.pak", "en-GB.pak"))
        return True

    a.binaries = [e for e in a.binaries if wanted(e)]
    a.datas = [e for e in a.datas if wanted(e)]

pyz = PYZ(a.pure)

icon = {"win32": "icon.ico", "darwin": "icon.icns"}.get(sys.platform, "icon.png")
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    console=False,
    icon=str(ROOT / "packaging" / icon),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name=APP_NAME, upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=str(ROOT / "packaging" / "icon.icns"),
        bundle_identifier="app.burnit.desktop",
        version=__version__,
        info_plist={
            "CFBundleName": APP_NAME,
            "CFBundleDisplayName": APP_NAME,
            "CFBundleShortVersionString": __version__,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",  # imageio-ffmpeg's ffmpeg needs Monterey
            "NSHumanReadableCopyright": "Made with BurnIT",
        },
    )
