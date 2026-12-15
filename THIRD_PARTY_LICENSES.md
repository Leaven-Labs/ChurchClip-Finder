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
