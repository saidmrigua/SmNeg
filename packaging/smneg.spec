# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Said Mrigua
# PyInstaller spec:  pyinstaller packaging/smneg.spec --noconfirm
import sys
from pathlib import Path

root = Path(SPECPATH).parent
assets = root / "src" / "smneg" / "assets"
icon = str(assets / ("icon.icns" if sys.platform == "darwin" else "icon.ico"))
version = "0.2.2"
version_numbers = tuple(int(part) for part in (version.split(".") + ["0"] * 4)[:4])   # Windows file version

# python-gphoto2 finds its camera drivers next to its package (gphoto2/libgphoto2/camlibs, iolibs): ship it whole.
gphoto2_datas, gphoto2_binaries, gphoto2_hidden = [], [], []
if sys.platform != "win32":
    from PyInstaller.utils.hooks import collect_all
    try:
        gphoto2_datas, gphoto2_binaries, gphoto2_hidden = collect_all("gphoto2")
        # the camera and port drivers are plug-ins libgphoto2 opens by name (CAMLIBS / IOLIBS): nothing imports
        # them, so they are named here, or the built app answers "Error loading a library" to every camera
        import gphoto2
        drivers = Path(gphoto2.__file__).parent / "libgphoto2"
        have = {Path(source).resolve() for source, _target in gphoto2_binaries}
        for kind in ("camlibs", "iolibs"):
            for plugin in sorted((drivers / kind).glob("*.so")):
                if plugin.resolve() not in have:
                    gphoto2_binaries.append((str(plugin), f"gphoto2/libgphoto2/{kind}"))
    except Exception:
        print("python-gphoto2 not installed: the app will use the gphoto2 command-line program for tethering")

analysis = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root / "src")],
    binaries=gphoto2_binaries,
    datas=[(str(assets), "smneg/assets")] + [
        (str(root / name), "smneg/licenses")
        for name in ("LICENSE", "NOTICE", "THIRD_PARTY_LICENSES.md")
    ] + gphoto2_datas,
    hiddenimports=gphoto2_hidden + ["smneg.camera_helper"],
    excludes=["tkinter"],
)
pyz = PYZ(analysis.pure)
version_info = None
if sys.platform == "win32":
    from PyInstaller.utils.win32.versioninfo import (
        FixedFileInfo, StringFileInfo, StringStruct, StringTable,
        VarFileInfo, VarStruct, VSVersionInfo,
    )
    version_info = VSVersionInfo(
        ffi=FixedFileInfo(filevers=version_numbers, prodvers=version_numbers,
                          mask=0x3f, flags=0, OS=0x40004, fileType=1, subtype=0, date=(0, 0)),
        kids=[StringFileInfo([StringTable("040904B0", [
            StringStruct("CompanyName", "Said Mrigua"),
            StringStruct("FileDescription", "SMneg — Film Negative Inversion"),
            StringStruct("FileVersion", version),
            StringStruct("ProductName", "SMneg"),
            StringStruct("ProductVersion", version),
            StringStruct("LegalCopyright", "Copyright 2026 Said Mrigua"),
            StringStruct("OriginalFilename", "SMneg.exe"),
        ])]), VarFileInfo([VarStruct("Translation", [1033, 1200])])],
    )
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="SMneg", console=False, icon=icon, version=version_info)
collected = COLLECT(exe, analysis.binaries, analysis.datas, name="SMneg")
if sys.platform == "darwin":
    app = BUNDLE(
        collected, name="SMneg.app", icon=icon, bundle_identifier="com.saidmrigua.smneg",
        info_plist={
            "CFBundleShortVersionString": version,
            "CFBundleVersion": version,
            "NSHighResolutionCapable": True,
            "NSHumanReadableCopyright": "Copyright 2026 Said Mrigua",
        },
    )
