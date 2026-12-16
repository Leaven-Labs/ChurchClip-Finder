"""Build ChurchClips Finder.app and a .dmg on an Apple Silicon Mac.

    packaging/build_ffmpeg_mac.sh build/ffmpeg-mac      # once: the LGPL ffmpeg (~5 min)
    uv run --group build --extra app python packaging/build_mac.py

Output: dist/ChurchClips Finder.app and dist/ChurchClips-Finder-macOS.dmg. The app is
signed ad hoc (no Apple Developer account), so the first open needs right-click → Open.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from importlib.metadata import distribution, version
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = Path(os.environ.get("CHURCHCLIPS_DIST", ROOT / "dist"))
"""Where the app and disk image go (CHURCHCLIPS_DIST: e.g. while a copy from dist/ is open)."""
OLDEST_MACOS = "14.0"
"""LSMinimumSystemVersion in ChurchClips-Finder.spec."""
FFMPEG = BUILD / "ffmpeg-mac"
APP = DIST / "ChurchClips Finder.app"
DMG = DIST / "ChurchClips-Finder-macOS.dmg"
ICON_SVG = ROOT / "src" / "churchclips" / "web" / "static" / "icon.svg"


def render_icon(size: int = 1024) -> Image.Image:
    """The app's icon.svg (also the sidebar's and the favicon), rendered by Quick Look,
    with everything outside its rounded square made transparent."""
    out = BUILD / "icon" / "render"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    subprocess.run(
        ["qlmanage", "-t", "-s", str(size), "-o", str(out), str(ICON_SVG)],
        check=True, capture_output=True,
    )  # fmt: skip
    image = Image.open(out / f"{ICON_SVG.name}.png").convert("RGBA").resize((size, size))
    # The square in icon.svg: x 8 to 248 of 256, corner radius 56. Drawn 4x, then
    # shrunk, for a smooth edge.
    big = size * 4
    unit = big / 256
    mask = Image.new("L", (big, big), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (8 * unit, 8 * unit, 248 * unit, 248 * unit), radius=56 * unit, fill=255
    )
    image.putalpha(mask.resize((size, size), Image.Resampling.LANCZOS))
    return image


def make_icns() -> Path:
    folder = BUILD / "icon"
    iconset = folder / "ChurchClips.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    big = render_icon(1024)
    for px in (16, 32, 128, 256, 512):
        big.resize((px, px), Image.Resampling.LANCZOS).save(iconset / f"icon_{px}x{px}.png")
        big.resize((px * 2, px * 2), Image.Resampling.LANCZOS).save(
            iconset / f"icon_{px}x{px}@2x.png"
        )
    icns = folder / "ChurchClips.icns"
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(icns)], check=True)
    return icns


def run(*args: str) -> None:
    print("+", " ".join(args), flush=True)
    subprocess.run(args, check=True)


def use_mlx_for_oldest_macos() -> None:
    """MLX comes as one build per macOS version, and uv installs the one for this Mac. The
    app must also run on older ones, so swap in the build for the oldest it supports."""
    packages = [f"{name}=={version(name)}" for name in ("mlx", "mlx-metal")]
    command = [
        "uv", "pip", "install", "--python", sys.executable, "--no-deps", "--reinstall",
        "--python-platform", "aarch64-apple-darwin", *packages,
    ]  # fmt: skip
    print("+", " ".join(command), flush=True)
    subprocess.run(
        command, check=True, env={**os.environ, "MACOSX_DEPLOYMENT_TARGET": OLDEST_MACOS}
    )
    tags = (distribution("mlx-metal").read_text("WHEEL") or "").split()
    wanted = OLDEST_MACOS.replace(".", "_")
    if not any(f"macosx_{wanted}_" in tag for tag in tags):
        raise SystemExit(f"MLX for macOS {OLDEST_MACOS} was not installed: {tags}")


def main() -> int:
    if sys.platform != "darwin":
        print("Build the Mac app on a Mac.", file=sys.stderr)
        return 1
    if not (FFMPEG / "ffmpeg").is_file():
        print(f"Build ffmpeg first: packaging/build_ffmpeg_mac.sh {FFMPEG}", file=sys.stderr)
        return 1
    make_icns()
    use_mlx_for_oldest_macos()
    run(
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
        "--distpath", str(DIST), "--workpath", str(BUILD / "pyinstaller"),
        str(ROOT / "packaging" / "ChurchClips-Finder.spec"),
    )  # fmt: skip

    resources = APP / "Contents" / "Resources" / "ffmpeg"
    resources.mkdir(parents=True, exist_ok=True)
    for f in FFMPEG.iterdir():
        shutil.copy2(f, resources / f.name)
    shutil.copy2(ROOT / "THIRD_PARTY_LICENSES.md", APP / "Contents" / "Resources")
    shutil.copy2(ROOT / "LICENSE", APP / "Contents" / "Resources" / "LICENSE-ChurchClips.txt")
    for tool in ("ffmpeg", "ffprobe"):
        run("codesign", "--force", "--sign", "-", "--timestamp=none", str(resources / tool))
    run("codesign", "--force", "--sign", "-", "--timestamp=none", str(APP))
    run("codesign", "--verify", "--strict", "--verbose=2", str(APP))

    staging = BUILD / "dmg"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir(parents=True)
    run("ditto", str(APP), str(staging / APP.name))
    (staging / "Applications").symlink_to("/Applications")
    DMG.unlink(missing_ok=True)
    run(
        "hdiutil", "create", "-volname", "ChurchClips Finder", "-srcfolder", str(staging),
        "-ov", "-format", "UDZO", str(DMG),
    )  # fmt: skip
    print(f"\nBuilt {APP}\n      {DMG}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
