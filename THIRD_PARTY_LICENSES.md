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

## pywebview (in the Mac app only)

The app window uses pywebview (github.com/r0x0r/pywebview), BSD 3-Clause License,
Copyright (c) 2014-2017, Roman Sirokov.

## Python packages in the Mac app

The app bundles the Python packages this project depends on (see `uv.lock`), each under
its own license, including faster-whisper and CTranslate2 (MIT), onnxruntime (MIT),
FastAPI and Starlette (MIT), Uvicorn (BSD-3-Clause), SQLAlchemy and Alembic (MIT),
Pydantic (MIT), Pillow (MIT-CMU), PyAV (BSD-3-Clause, with its own LGPL ffmpeg
libraries), and the Anthropic SDK (MIT).
