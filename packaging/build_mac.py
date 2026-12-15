"""Build ChurchClips Finder.app and a .dmg on an Apple Silicon Mac.

    packaging/build_ffmpeg_mac.sh build/ffmpeg-mac      # once: the LGPL ffmpeg (~5 min)
    uv run --group build --extra app python packaging/build_mac.py

Output: dist/ChurchClips Finder.app and dist/ChurchClips-Finder-macOS.dmg. The app is
signed ad hoc (no Apple Developer account), so the first open needs right-click → Open.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"
FFMPEG = BUILD / "ffmpeg-mac"
APP = DIST / "ChurchClips Finder.app"
DMG = DIST / "ChurchClips-Finder-macOS.dmg"
CORAL = (212, 87, 42)


def draw_icon(size: int = 1024) -> Image.Image:
    """A coral rounded square with a white 9:16 frame and a play mark."""
    scale = 4  # draw large, then shrink: smooth edges
    s = size * scale
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    m = int(s * 0.09)  # macOS icon grid margin
    d.rounded_rectangle((m, m, s - m, s - m), radius=int(s * 0.19), fill=CORAL)
    h = int(s * 0.56)
    w = h * 9 // 16
    x0, y0 = (s - w) // 2, (s - h) // 2
    d.rounded_rectangle(
        (x0, y0, x0 + w, y0 + h), radius=int(s * 0.045), outline="white", width=int(s * 0.035)
    )
    t = int(w * 0.42)
    cx, cy = s // 2 + t // 8, s // 2
    d.polygon(
        [(cx - t // 2, cy - t // 2), (cx - t // 2, cy + t // 2), (cx + t // 2, cy)], fill="white"
    )
    return image.resize((size, size), Image.Resampling.LANCZOS)


def make_icns() -> Path:
    folder = BUILD / "icon"
    iconset = folder / "ChurchClips.iconset"
    shutil.rmtree(iconset, ignore_errors=True)
    iconset.mkdir(parents=True)
    big = draw_icon(1024)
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


def main() -> int:
    if sys.platform != "darwin":
        print("Build the Mac app on a Mac.", file=sys.stderr)
        return 1
    if not (FFMPEG / "ffmpeg").is_file():
        print(f"Build ffmpeg first: packaging/build_ffmpeg_mac.sh {FFMPEG}", file=sys.stderr)
        return 1
    make_icns()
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
