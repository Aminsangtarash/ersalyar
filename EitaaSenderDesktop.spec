# -*- mode: python ; coding: utf-8 -*-
# Developer-only release build. Run via build_release.cmd
from pathlib import Path

from PyInstaller.utils.hooks import collect_all

ROOT = Path(SPECPATH).resolve() if SPECPATH else Path.cwd()

_playwright_datas, _playwright_bins, _playwright_hidden = collect_all("playwright")
_jd_datas, _jd_bins, _jd_hidden = collect_all("jdatetime")

a = Analysis(
    [str(ROOT / "desktop.py")],
    pathex=[str(ROOT)],
    binaries=_playwright_bins + _jd_bins,
    datas=[
        (str(ROOT / "app.ico"), "."),
        (str(ROOT / "fonts"), "fonts"),
        (str(ROOT / "phone-list-template.xlsx"), "."),
        (str(ROOT / "phone-list-template.csv"), "."),
    ]
    + _playwright_datas
    + _jd_datas,
    hiddenimports=[
        "licensing",
        "licensing.client",
        "licensing.config",
        "licensing.dpapi",
        "licensing.verify",
        "accounts",
        "core",
        "openpyxl",
    ]
    + _playwright_hidden
    + _jd_hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="EitaaSenderDesktop",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(ROOT / "app.ico"),
)