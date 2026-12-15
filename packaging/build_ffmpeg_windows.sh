#!/bin/bash
# Build the LGPL ffmpeg shipped with ChurchClips Finder on Windows, cross-built on Ubuntu
# with mingw-w64 from unchanged, pinned sources (the same ffmpeg version as the Mac build):
#   packaging/build_ffmpeg_windows.sh OUT_DIR
# Needs: gcc-mingw-w64-x86-64 g++-mingw-w64-x86-64 nasm make pkg-config (release.yml installs them).
#
# H.264 without GPL parts: Media Foundation (h264_mf, the encoder that comes with Windows,
# patents licensed by Microsoft) first; Cisco's OpenH264 (BSD) for Windows editions without
# Media Foundation ("N" editions, servers). The app tries h264_mf once and falls back.
# zlib is built in for PNG (captions and titles are PNG overlays). ffmpeg.exe and ffprobe.exe
# need no DLLs beside them.
set -euo pipefail

FFMPEG_VERSION="7.1.1"
FFMPEG_SHA256="733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"
OPENH264_VERSION="2.7.0"
OPENH264_SHA256="5178775c8b440073e70920e97d195efff721c0e56d0a78cc82c919e95d54924d"
ZLIB_VERSION="1.3.1"
ZLIB_SHA256="9a93b2b7dfdac77ceba5a558a580e74667dd6fede4585b91eefb60f03b72df23"

out=${1:?usage: $0 OUT_DIR}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
src="$work/src" pre="$work/prefix"
mkdir -p "$src" "$pre"
jobs=$(nproc)
host=x86_64-w64-mingw32

cd "$src"
curl -fsSL --retry 5 -o ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" ||
    curl -fsSL --retry 5 -o ffmpeg.tar.xz \
        "http://archive.ubuntu.com/ubuntu/pool/universe/f/ffmpeg/ffmpeg_$FFMPEG_VERSION.orig.tar.xz"
curl -fsSL --retry 5 -o openh264.tar.gz \
    "https://github.com/cisco/openh264/archive/refs/tags/v$OPENH264_VERSION.tar.gz"
curl -fsSL --retry 5 -o zlib.tar.gz "https://zlib.net/fossils/zlib-$ZLIB_VERSION.tar.gz"
# Stop if a download is not the file that is expected.
printf '%s  %s\n' "$FFMPEG_SHA256" ffmpeg.tar.xz "$OPENH264_SHA256" openh264.tar.gz \
    "$ZLIB_SHA256" zlib.tar.gz | sha256sum -c -
tar -xJf ffmpeg.tar.xz && tar -xzf openh264.tar.gz && tar -xzf zlib.tar.gz

# zlib (static)
cd "zlib-$ZLIB_VERSION"
make -f win32/Makefile.gcc PREFIX="$host-" -j"$jobs" libz.a
mkdir -p "$pre/lib" "$pre/include"
cp libz.a "$pre/lib/" && cp zlib.h zconf.h "$pre/include/"

# OpenH264 (static)
cd "../openh264-$OPENH264_VERSION"
make -j"$jobs" OS=mingw_nt ARCH=x86_64 CC="$host-gcc" CXX="$host-g++" AR="$host-ar" \
    PREFIX="$pre" install-static

# ffmpeg
cd "../ffmpeg-$FFMPEG_VERSION"
# --disable-autodetect: nothing from the build system is linked in except what is named here.
# All decoders, encoders, muxers and filters are kept (the app writes MP4, WAV, JPEG stills
# and raw frames, and uses many filters); lavfi makes the tiny clip that tests h264_mf.
PKG_CONFIG_PATH="$pre/lib/pkgconfig" ./configure \
    --target-os=mingw32 --arch=x86_64 --cross-prefix="$host-" --pkg-config=pkg-config \
    --pkg-config-flags=--static --prefix="$pre" \
    --disable-autodetect --disable-debug --disable-doc --disable-ffplay --disable-network \
    --disable-devices --enable-indev=lavfi \
    --enable-mediafoundation --enable-libopenh264 --enable-zlib \
    --extra-cflags="-I$pre/include" --extra-ldflags="-L$pre/lib -static" \
    --extra-libs="-lstdc++ -lpthread"
make -j"$jobs" && make install

# release.yml checks on Windows that the build is not GPL and that it encodes H.264.
cp "$pre/bin/ffmpeg.exe" "$pre/bin/ffprobe.exe" "$out/"
cp COPYING.LGPLv2.1 "$out/LICENSE-ffmpeg-LGPL-2.1.txt"
cp LICENSE.md "$out/LICENSE-ffmpeg.md"
cp "../openh264-$OPENH264_VERSION/LICENSE" "$out/LICENSE-openh264-BSD-2.txt"
cp "../zlib-$ZLIB_VERSION/LICENSE" "$out/LICENSE-zlib.txt" 2>/dev/null ||
    sed -n '/Copyright/,/jloup/p' "../zlib-$ZLIB_VERSION/README" > "$out/LICENSE-zlib.txt"
printf '%s\n' \
    "ffmpeg is free software licensed under the GNU Lesser General Public License (LGPL) 2.1 or later." \
    "This copy was built for ChurchClips Finder from the unchanged sources of ffmpeg $FFMPEG_VERSION" \
    "(https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz), OpenH264 $OPENH264_VERSION (BSD-2-Clause," \
    "https://github.com/cisco/openh264) and zlib $ZLIB_VERSION (zlib license), with no GPL or" \
    "non-free parts. The build steps are in packaging/build_ffmpeg_windows.sh of ChurchClips Finder." \
    "ChurchClips Finder runs ffmpeg as a separate program; it is not changed." > "$out/README-ffmpeg.txt"
ls -l "$out"
