# PyInstaller spec for ChurchClips Finder: ChurchClips Finder.app on a Mac (Apple Silicon),
# a "ChurchClips Finder" program folder on Windows (installer.iss packs it).
# Mac:     uv run --group build --extra app python packaging/build_mac.py
# Windows: .github/workflows/release.yml
# ruff: noqa
import sys
import tomllib
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules, copy_metadata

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
    (str(SRC / "CHANGELOG.md"), "churchclips"),
]
datas += copy_metadata("keyring")  # it finds its keychains by its package's entry points
datas += collect_data_files("faster_whisper")  # the Silero VAD model
binaries = collect_dynamic_libs("ctranslate2")
if sys.platform == "darwin":  # Parakeet runs on MLX, whose GPU code is a data file
    datas += copy_metadata("mlx") + copy_metadata("parakeet-mlx")  # with their licenses
    datas += collect_data_files("mlx", includes=["**/*.metallib"])
    binaries += collect_dynamic_libs("mlx")
if sys.platform == "win32":  # there it runs on ONNX Runtime
    datas += copy_metadata("onnx-asr") + collect_data_files("onnx_asr")
hiddenimports = (
    collect_submodules("churchclips")
    + collect_submodules("uvicorn")
    + collect_submodules("keyring.backends")
    + (collect_submodules("mlx") + collect_submodules("parakeet_mlx") if sys.platform == "darwin" else [])
    + (collect_submodules("onnx_asr") if sys.platform == "win32" else [])
    + (["webview.platforms.cocoa"] if sys.platform == "darwin" else [])
    + (["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"] if sys.platform == "win32" else [])
)
if sys.platform == "win32":
    datas += collect_data_files("tzdata")  # Windows has no time zone list of its own
    datas += collect_data_files("webview")  # the WebView2 loader and pywebview's JavaScript
    binaries += collect_dynamic_libs("webview")

a = Analysis(
    [str(ROOT / "packaging" / "app_main.py")],
    pathex=[str(ROOT / "src")],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # mlx-whisper (an optional extra) brings torch, numba, scipy and tiktoken; the app
    # transcribes with Parakeet or faster-whisper, so none of them belong in it.
    excludes=[
        "mlx_whisper", "torch", "numba", "llvmlite", "scipy", "tiktoken",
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
    target_arch="arm64" if sys.platform == "darwin" else None,
    icon=str(ROOT / "packaging" / "icon.ico") if sys.platform == "win32" else None,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ChurchClips Finder")
if sys.platform == "darwin":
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
