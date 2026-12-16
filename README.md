# skydive-RUA

**Real-time visual control for simulated robots with Skydive, Go and Python**

[![GitHub](https://img.shields.io/badge/GitHub-skydive--RUA-181717?logo=github&logoColor=white)](https://github.com/Roboparty/skydive-RUA)
[![Python](https://img.shields.io/badge/Python-3.10%2B-356C82?logo=python&logoColor=white)](pyproject.toml)
[![MuJoCo](https://img.shields.io/badge/MuJoCo-3.3.7-276749)](examples/pads.py)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-255b86)](LICENSE)

[Skydive replay](docs/skydive.mp4) · [Change the goal mid-motion](docs/steer.mp4) · [Architecture](docs/transport.md) · [Usage guide](USAGE.md) · [中文说明](docs/zh.md) · [Python API](rua/policy.py)

## News

- **December 16, 2026** · [RUA 0.3](https://github.com/Roboparty/skydive-RUA/releases/tag/v0.3.0) adds the ruad Go service, continuous WebRTC video, a Skydive backend and multi-episode HTTP control.
- **December 16, 2026** · RoboParty released RUA 0.2 under GPLv3 with a local RGB controller, an optional vision chat adapter and a two-camera MuJoCo task.

## About

A robot can move while its vision model is still deciding where to click. RUA keeps receiving camera frames during motion, checks whether the requested action is still valid, and waits for the controller to report what happened before accepting the next command.

[![Overhead and side views of four spring-loaded pads. The right panel offers motion controls and a finish button.](docs/panel.png)](docs/skydive.mp4)

*Figure 1. Press red, then blue, and lift the tool. The overhead view supplies the target pixel. The side view shows tool height. A separate evaluator measures how far each pad moved.*

The [Go service](service/main.go) sends the simulated panel over WebRTC. The [Python controller](rua/skydive.py) turns structured model commands into bounded actions. No Freefall executable is required. In the [second replay](docs/steer.mp4), the operator changes the goal during motion. The robot cancels its first move, presses yellow and green, then lifts clear. See [development results, including failed runs](docs/transport.md#development-evidence).

## Direct actions

Enable [JSON commands](USAGE.md#direct-actions) to remove the buttons. The model can select a named action, specify a camera target or choose a signed height change. The same one-step prediction and executor checks apply to Skydive and vision chat.

## Asynchronous control

Python and loopback HTTP support [optional one-step prediction](USAGE.md#one-step-prediction). While one motion runs, the model can propose the next action. The executor verifies the actual endpoint before releasing the candidate. Connect Skydive, an OpenAI-compatible vision chat endpoint, or a provider SDK through `VisionCallback`.

## Code

### Install and run

Use Python 3.10 or newer with a working OpenGL context. From a fresh virtual environment, run the following commands.

```sh
git clone https://github.com/Roboparty/skydive-RUA.git
cd skydive-RUA
python -m pip install -e ".[live]"
rua setup
rua doctor
rua local --name first --seed 23 --order red,blue
```

Open `runs/first/result.json`. A complete run has `passed` and `finished_by_model` set to `true`. The first field records the physical result. The second records the backend's finish command, including when the local controller is used. Choose a new run name each time, or omit `--name` to generate one.

### Run Skydive

The live mode uses an undocumented external service. Use it only with authorized access. The following flag explicitly selects your existing file-based Codex login. The task, camera panel and feedback go to the remote service and use account quota. See [access and privacy](USAGE.md#live-service) first.

```sh
rua skydive --use-codex-login --seed 23 --order red,blue --record
rua skydive --use-codex-login --seed 77 --order red,blue --retarget yellow,green
```

Use `rua serve` for the [loopback robot API](USAGE.md#local-http-transport), `rua vision` for a compatible image chat model or `rua local` for the [offline RGB baseline](docs/pads.mp4). Live modes never fall back to local color detection.

### Change the goal offline

```sh
python -m examples.pads --seed 77 --order red,blue --retarget yellow,green
python -m examples.report runs
```

The demo replaces the goal during the first move. The executor checks whether its current command has been revoked before continuing. The final contact sequence should be yellow, then green.

### Project structure

```text
service/           Go media process, Pion WebRTC and H.264 transport
rua/               Policy, camera panel, backend interface and local HTTP server
examples/color.py  Local RGB controller for the pad layout
examples/pads.py   MuJoCo simulation, execution and independent scoring
examples/          Replay, reporting and sample profile
tests/             Offline policy and transport tests
docs/              Demonstration media and Chinese guide
```

### Research context

RUA grew out of experiments with Skydive as a high-level visual policy. In an earlier RP1 simulation, the robot picked up a bottle and dropped it into a bin with a task-specific grasp routine. Direct commands timed out. The final comparison used **one development start** and different prompts. Including six earlier attempts, the skill condition passed 1 of 7 runs and direct control passed 0 of 1. These observations do not establish generalization or physical robot performance.

The live Skydive transport and pad task are included. The RP1 controller, assets and benchmark remain separate. See [backend integration](USAGE.md#backends) to connect another model.

## License

Copyright © 2026 RoboParty. Released under the [GNU General Public License, version 3 only](LICENSE). See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
