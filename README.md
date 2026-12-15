# skydive-RUA

**Asynchronous visual control for simulated robots**

[![GitHub](https://img.shields.io/badge/GitHub-skydive--RUA-181717?logo=github&logoColor=white)](https://github.com/Roboparty/skydive-RUA)
[![Python](https://img.shields.io/badge/Python-3.10%2B-356C82?logo=python&logoColor=white)](pyproject.toml)
[![MuJoCo](https://img.shields.io/badge/MuJoCo-3.3.7-276749)](examples/pads.py)
[![License](https://img.shields.io/badge/License-GPL--3.0--only-255b86)](LICENSE)

[Watch the demo](docs/pads.mp4) · [Usage guide](USAGE.md) · [中文说明](docs/zh.md) · [Python API](rua/policy.py)

## News

- **December 16, 2026** · RoboParty released RUA 0.2 under GPLv3 with a local RGB controller, an optional vision chat adapter and a two-camera MuJoCo task.

## About

A robot can move while its vision model is still deciding where to click. RUA keeps receiving camera frames during motion, checks whether the requested action is still valid, and waits for the controller to report what happened before accepting the next command.

[![Overhead and side views of four spring-loaded pads. The right panel offers motion controls and a finish button.](docs/panel.png)](docs/pads.mp4)

*Figure 1. Press red, then blue, and lift the tool. The overhead view supplies the target pixel. The side view shows tool height. A separate evaluator measures how far each pad moved.*

The default example runs locally without credentials. A simple color detector chooses positions on the rendered panel and uses action feedback to decide when to lower and lift the tool. You can replace it with a vision model or implement a streaming backend.

## Code

### Install and run

Use Python 3.10 or newer with a working OpenGL context. From a fresh virtual environment, run the following commands.

```sh
git clone https://github.com/Roboparty/skydive-RUA.git
cd skydive-RUA
python -m pip install -e ".[demo]"
python -m examples.pads --name first --seed 23 --order red,blue
```

Open `runs/first/result.json`. A complete run has `passed` and `finished_by_model` set to `true`. The first field records the physical result. The second records the backend's finish command, including when the local controller is used. Choose a new run name each time, or omit `--name` to generate one.

### Change the goal during motion

```sh
python -m examples.pads --seed 77 --order red,blue --retarget yellow,green
python -m examples.report runs
```

The demo replaces the goal during the first move. The executor checks whether its current command has been revoked before continuing. The final contact sequence should be yellow, then green.

### Project structure

```text
rua/               Policy, camera panel, backend interface and local HTTP server
examples/color.py  Local RGB controller for the pad layout
examples/pads.py   MuJoCo simulation, execution and independent scoring
examples/          Replay, reporting and sample profile
tests/             Offline policy and transport tests
docs/              Demonstration media and Chinese guide
```

### Research context

RUA grew out of experiments with Skydive as a high-level visual policy. In an earlier RP1 simulation, the robot picked up a bottle and dropped it into a bin with a task-specific grasp routine. Direct commands timed out. The final comparison used **one development start** and different prompts. Including six earlier attempts, the skill condition passed 1 of 7 runs and direct control passed 0 of 1. These observations do not establish generalization or physical robot performance.

This release provides the simulator-independent control loop and a reproducible pad example. The original Skydive service integration, RP1 assets, robot controller and benchmark are outside the release. The included replay uses the local RGB controller. See [backend integration](USAGE.md#backends) to connect another model.

## License

Copyright © 2026 RoboParty. Released under the [GNU General Public License, version 3 only](LICENSE). See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
