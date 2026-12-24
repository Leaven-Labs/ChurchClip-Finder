# Third-party licenses

Software bundled in this repository (not installed from a package index).
Python dependencies are listed in `pyproject.toml` and carry their own licenses.

## htmx 2.0.11

`src/churchclips/web/static/htmx.min.js` — https://htmx.org — Zero-Clause BSD

> Permission to use, copy, modify, and/or distribute this software for any
> purpose with or without fee is hereby granted.
>
> THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
> WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
> MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR ANY
> SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
> WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION
> OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN
> CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.

## Fraunces and Instrument Sans

`src/churchclips/web/static/fonts/` — the typefaces shared with the other Leaven Labs
apps. Both are under the SIL Open Font License 1.1; the full license texts are next to
the font files (`Fraunces-OFL.txt`, `InstrumentSans-OFL.txt`).

- Fraunces — Copyright 2020 The Fraunces Project Authors (github.com/undercasetype/Fraunces)
- Instrument Sans — Copyright 2022 The Instrument Sans Project Authors (github.com/Instrument/instrument-sans)

The same fonts are drawn into vertical clips' captions, titles and end cards (the OFL
permits using them in documents and videos).

## Caption look fonts

`src/churchclips/web/static/fonts/` — five more typefaces for the built-in caption looks,
from the Google Fonts collection (github.com/google/fonts, `ofl/`), shipped unchanged.
All are under the SIL Open Font License 1.1; the full license texts are next to the font
files (`Montserrat-OFL.txt`, `Anton-OFL.txt`, `BebasNeue-OFL.txt`, `Lora-OFL.txt`,
`AtkinsonHyperlegibleNext-OFL.txt`).

- Montserrat — Copyright 2024 The Montserrat.Git Project Authors (github.com/JulietaUla/Montserrat)
- Anton — Copyright 2020 The Anton Project Authors (github.com/googlefonts/AntonFont)
- Bebas Neue — Copyright 2010 Dharma Type; 2019 The Bebas Neue Project Authors (github.com/dharmatype/Bebas-Neue)
- Lora — Copyright 2011 The Lora Project Authors (github.com/cyrealtype/Lora-Cyrillic), with Reserved Font Name "Lora"
- Atkinson Hyperlegible Next — Copyright 2020-2024 The Atkinson Hyperlegible Next Project Authors (github.com/googlefonts/atkinson-hyperlegible-next)

## YuNet face detector

`src/churchclips/vertical/models/face_detection_yunet_2026may.onnx` — from the OpenCV
model zoo (github.com/opencv/opencv_zoo, `models/face_detection_yunet`), used to follow
the preacher in vertical clips. MIT License:

> Copyright (c) 2020 Shiqi Yu <shiqi.yu@gmail.com>
>
> Permission is hereby granted, free of charge, to any person obtaining a copy of this
> software and associated documentation files (the "Software"), to deal in the Software
> without restriction, including without limitation the rights to use, copy, modify,
> merge, publish, distribute, sublicense, and/or sell copies of the Software, and to
> permit persons to whom the Software is furnished to do so, subject to the following
> conditions:
>
> The above copyright notice and this permission notice shall be included in all copies
> or substantial portions of the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED,
> INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A
> PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE AUTHORS OR COPYRIGHT
> HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
> CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE
> OR THE USE OR OTHER DEALINGS IN THE SOFTWARE.

## ffmpeg (in the Mac app only)

The Mac app contains an ffmpeg 7.1.1 built from the unchanged sources at
https://ffmpeg.org/releases/ffmpeg-7.1.1.tar.xz by `packaging/build_ffmpeg_mac.sh`, with
no GPL or non-free parts (`--disable-autodetect`, no `--enable-gpl`). ffmpeg is licensed
under the GNU Lesser General Public License 2.1 or later; its license text is inside the
app at `Contents/Resources/ffmpeg/LICENSE-ffmpeg-LGPL-2.1.txt`. ChurchClips Finder runs
it as a separate program.

## ffmpeg, OpenH264 and zlib (in the Windows app only)

The Windows app contains an ffmpeg 7.1.1 cross-built by `packaging/build_ffmpeg_windows.sh` from
the unchanged sources of ffmpeg (LGPL 2.1 or later), Cisco's OpenH264 2.7.0 (BSD-2-Clause,
https://github.com/cisco/openh264) and zlib 1.3.1 (zlib license), with no GPL or non-free
parts. Their license texts are installed beside it, in `ffmpeg\`. On Windows, H.264 is
encoded with Windows' own Media Foundation encoder where it is present, else with OpenH264.

## pythonnet (in the Windows app only)

The Windows app window uses pythonnet (https://github.com/pythonnet/pythonnet), MIT License.

## pywebview (in the Mac and Windows apps)

The app window uses pywebview (github.com/r0x0r/pywebview), BSD 3-Clause License,
Copyright (c) 2014-2017, Roman Sirokov.

## Python packages in the Mac app

The app bundles the Python packages this project depends on (see `uv.lock`), each under
its own license, including faster-whisper and CTranslate2 (MIT), onnxruntime (MIT),
FastAPI and Starlette (MIT), Uvicorn (BSD-3-Clause), SQLAlchemy and Alembic (MIT),
Pydantic (MIT), keyring (MIT), Pillow (MIT-CMU), PyAV (BSD-3-Clause, with its own LGPL ffmpeg
libraries), and the Anthropic SDK (MIT).

## Parakeet TDT 0.6B v2 (downloaded, not bundled)

The default speech model. The app downloads it from Hugging Face
the first time it is needed; it is not in this repository or in the installers.

- "Parakeet TDT 0.6B V2" by NVIDIA (huggingface.co/nvidia/parakeet-tdt-0.6b-v2), licensed
  under Creative Commons Attribution 4.0 International
  (https://creativecommons.org/licenses/by/4.0/).
- Changed: on Apple Silicon Macs, converted to the MLX format by mlx-community
  (huggingface.co/mlx-community/parakeet-tdt-0.6b-v2); elsewhere, converted to ONNX at 8-bit
  precision by istupakov (huggingface.co/istupakov/parakeet-tdt-0.6b-v2-onnx). The app uses
  those copies as they are.

The Mac app includes the libraries that run it: parakeet-mlx
(github.com/senstella/parakeet-mlx, Apache License 2.0) and MLX
(github.com/ml-explore/mlx, MIT License, Copyright © 2023 Apple Inc.). The app carries
their license texts. The Windows app includes onnx-asr (github.com/istupakov/onnx-asr,
MIT License), with its license text, and runs it on ONNX Runtime.

## YouTube logo

`src/churchclips/web/static/youtube-logo-light.png` and `youtube-logo-dark.png` are the
full-color digital logos from https://brand.youtube/youtube-logo/, unchanged. YouTube and its
logo are trademarks of Google LLC. The MIT license doesn't cover them: use them only under the
YouTube API Services branding guidelines
(https://developers.google.com/youtube/terms/branding-guidelines). ChurchClips Finder isn't
made or endorsed by YouTube.
