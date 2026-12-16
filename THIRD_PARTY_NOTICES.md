# Third-party software and media

The project source, documentation, and original demonstration materials in this repository are distributed under [GPL-3.0-only](LICENSE). The following packages and tools are installed separately and retain their own licenses.

| Component | Use | Upstream terms |
| --- | --- | --- |
| [Python](https://www.python.org/) 3.10+ | Runtime | [PSF license and notices](https://docs.python.org/3/license.html) |
| [Setuptools](https://setuptools.pypa.io/) 77.0.3+ | Package build | [MIT](https://github.com/pypa/setuptools/blob/main/LICENSE) |
| [NumPy](https://numpy.org/) 1.26+ | Arrays, geometry and RGB processing | [BSD-3-Clause and bundled component notices](https://github.com/numpy/numpy/blob/main/LICENSE.txt) |
| [Pillow](https://python-pillow.org/) 10.1+ | Image encoding, drawing and decoding | [MIT-CMU and notices](https://github.com/python-pillow/Pillow/blob/main/LICENSE) |
| [MuJoCo](https://github.com/google-deepmind/mujoco) 3.3.7 | Optional physics demo | [Apache-2.0](https://github.com/google-deepmind/mujoco/blob/3.3.7/LICENSE) |
| [FFmpeg](https://ffmpeg.org/) with [libx264](https://www.videolan.org/developers/x264.html) | Live H.264 encoding and MP4 export | [FFmpeg build-dependent licensing](https://ffmpeg.org/legal.html) |

Consult the exact distribution and its bundled notices when redistributing dependencies. The wheel includes the Python SDK, examples, metadata and notices. The Go worker is distributed separately.

## Transport

- The Go service uses [Pion WebRTC](https://github.com/pion/webrtc) v4.2.30 under the MIT license. The [module list](service/go.mod) pins the dependencies. The Go runtime and dependency license texts are reproduced in [ruad-dependencies.txt](LICENSES/ruad-dependencies.txt).
- The session and command implementation was informed by [Freefall](https://github.com/colonelpanic8/freefall/tree/c75629e1faadadfbb69471316d3f8ea57ed35209), copyright 2026 Ivan Malison. See the [MIT notice](LICENSES/Freefall.txt). RUA uses its own peer and does not ship Freefall executables.
- The live extra installs [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg) as an encoder fallback. Its platform wheels may include an FFmpeg build. Refer to the installed distribution for component terms.

The pad scene is constructed procedurally in [examples/pads.py](examples/pads.py). The example images and video were rendered from that scene. The panel uses available system fonts with a Pillow fallback. This repository ships no font files, model weights, external robot assets or credentials.

The name Skydive refers to the research context. RoboParty maintains this independent project. Access to external model services is governed by the selected provider's terms.
