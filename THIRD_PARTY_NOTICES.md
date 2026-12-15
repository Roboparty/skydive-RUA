# Third-party software and media

The project source, documentation, and original demonstration materials in this repository are distributed under [GPL-3.0-only](LICENSE). The following packages and tools are installed separately and retain their own licenses.

| Component | Use | Upstream terms |
| --- | --- | --- |
| [Python](https://www.python.org/) 3.10+ | Runtime | [PSF license and notices](https://docs.python.org/3/license.html) |
| [Setuptools](https://setuptools.pypa.io/) 77.0.3+ | Package build | [MIT](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| [NumPy](https://numpy.org/) 1.26+ | Arrays, geometry and RGB processing | [BSD-3-Clause and bundled component notices](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| [Pillow](https://python-pillow.org/) 10.1+ | Image encoding, drawing and decoding | [MIT-CMU and notices](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| [MuJoCo](https://github.com/google-deepmind/mujoco) 3.3.7 | Optional physics demo | [Apache-2.0](https://github.com/google-deepmind/mujoco/blob/3.3.7/LICENSE) |
| [FFmpeg](https://ffmpeg.org/) with [libx264](https://www.videolan.org/developers/x264.html) | Optional MP4 export | [FFmpeg build-dependent licensing](https://ffmpeg.org/legal.html) |

Consult the exact distribution and its bundled notices when redistributing dependencies. The wheel contains only the RUA Python package and its metadata and license files.

The pad scene is constructed procedurally in [examples/pads.py](examples/pads.py). The example images and video were rendered from that scene. The panel uses available system fonts with a Pillow fallback. This repository ships no font files, model weights, external robot assets or service clients other than the generic HTTP adapter in the source tree.

The name Skydive refers to the research context. RoboParty maintains this independent project. Access to external model services is governed by the selected provider's terms.
