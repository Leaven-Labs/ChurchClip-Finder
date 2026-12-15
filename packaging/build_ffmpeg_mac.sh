#!/bin/bash
# Build the LGPL ffmpeg shipped inside ChurchClips Finder.app, from the unchanged ffmpeg
# sources (the same pinned version as ChurchRadio Studio). Run on an Apple Silicon Mac:
#   packaging/build_ffmpeg_mac.sh OUT_DIR
# No GPL or non-free parts: H.264 is encoded with Apple's VideoToolbox (the app picks it
# when x264 isn't there), AAC with ffmpeg's own encoder. Nothing from Homebrew is linked
# in (--disable-autodetect); only macOS's own frameworks and zlib (PNG needs it).
set -euo pipefail

FFMPEG_VERSION="7.1.1"
FFMPEG_SHA256="733984395e0dbbe5c046abda2dc49a5544e7e0e1e2366bba849222ae9e3a03b1"
export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-14.0}"

out=${1:?usage: $0 OUT_DIR}
mkdir -p "$out"
out=$(cd "$out" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

curl -fsSL --retry 5 -o ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz"
printf '%s  %s\n' "$FFMPEG_SHA256" ffmpeg.tar.xz | shasum -a 256 -c -
tar -xJf ffmpeg.tar.xz
cd "ffmpeg-$FFMPEG_VERSION"

./configure \
  --prefix="$work/prefix" \
  --disable-autodetect --disable-debug --disable-doc --disable-ffplay \
  --disable-network --disable-indevs --disable-outdevs \
  --enable-videotoolbox --enable-audiotoolbox --enable-zlib \
  --enable-pthreads --extra-cflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET" \
  --extra-ldflags="-mmacosx-version-min=$MACOSX_DEPLOYMENT_TARGET"
make -j"$(sysctl -n hw.ncpu)"
make install

bin="$work/prefix/bin"
conf=$("$bin/ffmpeg" -hide_banner -buildconf)
if grep -q -- "--enable-gpl" <<<"$conf" || grep -q -- "--enable-nonfree" <<<"$conf"; then
  echo "This ffmpeg build is GPL or non-free; not shipping it." >&2; exit 1
fi
# Read each list once: `cmd | grep -q` under pipefail fails when grep stops early.
encoders=$("$bin/ffmpeg" -hide_banner -encoders)
filters=$("$bin/ffmpeg" -hide_banner -filters)
decoders=$("$bin/ffmpeg" -hide_banner -decoders)
demuxers=$("$bin/ffmpeg" -hide_banner -demuxers)
grep -q " h264_videotoolbox " <<<"$encoders" || { echo "no h264_videotoolbox" >&2; exit 1; }
grep -qE " aac +AAC" <<<"$encoders" || { echo "no aac encoder" >&2; exit 1; }
for f in overlay crop scale loudnorm sendcmd tpad afade apad fps; do
  grep -qE "^ [.A-Z]{2,3} $f " <<<"$filters" || { echo "missing filter $f" >&2; exit 1; }
done
grep -qE " png " <<<"$decoders" || { echo "no PNG decoder" >&2; exit 1; }
grep -qE " concat " <<<"$demuxers" || { echo "no concat demuxer" >&2; exit 1; }

cp "$bin/ffmpeg" "$bin/ffprobe" "$out/"
cp COPYING.LGPLv2.1 "$out/LICENSE-ffmpeg-LGPL-2.1.txt"
cp LICENSE.md "$out/LICENSE-ffmpeg.md"
printf '%s\n' \
  "ffmpeg is free software licensed under the GNU Lesser General Public License (LGPL) 2.1 or later." \
  "This copy was built for ChurchClips Finder from the unchanged sources of ffmpeg $FFMPEG_VERSION" \
  "(https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz), with no GPL or non-free parts." \
  "The build steps are in packaging/build_ffmpeg_mac.sh of ChurchClips Finder." \
  "ChurchClips Finder runs ffmpeg as a separate program; it is not changed." > "$out/README-ffmpeg.txt"
echo "ffmpeg $FFMPEG_VERSION (LGPL) built into $out"
