# PyInstaller spec for ChurchClips Finder.app (macOS, Apple Silicon).
# Build with: uv run --group build --extra app python packaging/build_mac.py
# ruff: noqa
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src" / "churchclips"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]

datas = [
    (str(SRC / "web" / "templates"), "churchclips/web/templates"),
    (str(SRC / "web" / "static"), "churchclips/web/static"),
    (str(SRC / "finder" / "prompts"), "churchclips/finder/prompts"),
    (str(SRC / "builtin" / "catalog.json"), "churchclips/builtin"),
    (str(SRC / "vertical" / "models"), "churchclips/vertical/models"),
    (str(SRC / "core" / "migrations"), "churchclips/core/migrations"),
]
datas += collect_data_files("faster_whisper")  # the Silero VAD model
binaries = collect_dynamic_libs("ctranslate2")
hiddenimports = (
    collect_submodules("churchclips")
    + collect_submodules("uvicorn")
    + ["webview.platforms.cocoa"]
)

a = Analysis(
    [str(ROOT / "packaging" / "app_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # mlx-whisper (an optional extra) brings torch, numba, scipy and tiktoken; the app
    # transcribes with faster-whisper, so none of them belong in it.
    excludes=[
        "mlx", "mlx_whisper", "torch", "numba", "llvmlite", "scipy", "tiktoken",
        "tkinter", "matplotlib", "pytest", "IPython",
    ],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ChurchClips Finder",
    console=False,
    argv_emulation=False,
    target_arch="arm64",
)
coll = COLLECT(exe, a.binaries, a.datas, name="ChurchClips Finder")
app = BUNDLE(
    coll,
    name="ChurchClips Finder.app",
    icon=str(ROOT / "build" / "icon" / "ChurchClips.icns"),
    bundle_identifier="org.leavenlabs.churchclips-finder",
    version=VERSION,
    info_plist={
        "CFBundleDisplayName": "ChurchClips Finder",
        "CFBundleShortVersionString": VERSION,
        "LSMinimumSystemVersion": "14.0",
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "LSApplicationCategoryType": "public.app-category.video",
        "NSLocalNetworkUsageDescription": "ChurchClips Finder connects to LM Studio on "
        "another computer on your network, when you choose it to find clips.",
    },
)
