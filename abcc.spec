# PyInstaller spec for ABCC.app — build with:  bash build_app.sh
# -*- mode: python ; coding: utf-8 -*-

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [
    ("profanity_wordlist.txt", "."),
    ("assets/icon.png", "assets"),
    ("assets/logo_dark.png", "assets"),
]
datas += collect_data_files("whisper")          # mel_filters.npz, *.tiktoken
datas += collect_data_files("better_profanity") # its built-in word list
# MLX (Apple Silicon GPU transcription): no PyInstaller hook exists, so collect by hand.
# libmlx.dylib needs mlx.metallib (its GPU kernels) alongside it.
datas += collect_data_files("mlx", includes=["lib/*.metallib"])
datas += collect_data_files("mlx_whisper")       # mel_filters.npz, *.tiktoken
binaries = collect_dynamic_libs("mlx")

a = Analysis(
    ["abcc.py"],
    pathex=["."],
    datas=datas,
    binaries=binaries,
    hiddenimports=["aax_convert", "ab_cleaner", "abcc_gui", "progress", "whisper", "better_profanity",
                   *collect_submodules("mlx"), *collect_submodules("mlx_whisper")],
    excludes=["tkinter", "gradio", "matplotlib", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ABCC",
    console=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(exe, a.binaries, a.datas, name="ABCC")

app = BUNDLE(
    coll,
    name="ABCC.app",
    icon="build/ABCC.icns",
    bundle_identifier="local.abcc.app",
    version="1.0.0",
    info_plist={
        "CFBundleName": "ABCC",
        "CFBundleDisplayName": "ABCC",
        "CFBundleShortVersionString": "1.0.0",
        "NSHighResolutionCapable": True,
        "LSMinimumSystemVersion": "12.0",
        # Without these, macOS silently denies access to protected folders
        # instead of asking (the problem AB-CLEANER's AppleScript .app had).
        "NSDesktopFolderUsageDescription":   "ABCC reads audiobooks and writes converted/cleaned files in folders you choose.",
        "NSDocumentsFolderUsageDescription": "ABCC reads audiobooks and writes converted/cleaned files in folders you choose.",
        "NSDownloadsFolderUsageDescription": "ABCC reads audiobooks and writes converted/cleaned files in folders you choose.",
        "NSRemovableVolumesUsageDescription": "ABCC reads audiobooks and writes converted/cleaned files on external drives you choose.",
        "NSNetworkVolumesUsageDescription":   "ABCC reads audiobooks and writes converted/cleaned files on network drives you choose.",
    },
)
