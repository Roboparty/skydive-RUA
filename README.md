# skydive-RUA

**Asynchronous visual control for simulated robots** &nbsp;·&nbsp; Python policy, Go WebRTC service

[中文说明](docs/zh.md) · [Quick start](#quick-start) · [Robot API](USAGE.md#direct-actions) · [Evaluation data](docs/robodojo/README.md) · [Architecture](docs/transport.md) · [GPL-3.0-only](LICENSE)

RUA lets a vision model watch a robot move and propose the next action before the current one finishes. The simulator keeps running. The executor checks the actual endpoint before it releases the next command.

## Six objects, three cameras, one action at a time

With Skydive issuing direct JSON commands, **all six targets ended at least 87.8 mm above their starting heights**. Median final lift was **98.47 mm**. The simulator ran at **0.996× real time** with no pauses for inference and no task-specific grasp routine.

[![Recorded head-camera views of six RoboDojo layouts. The race car and alarm clock pass the 100 mm lift requirement.](docs/robodojo/six-lifts.webp)](docs/robodojo/six-lifts.mp4)

[Watch the MP4](docs/robodojo/six-lifts.mp4) · **4× playback** · Labels show final object displacement. Each view holds its last frame when the episode ends.

**2/6 passed the 100 mm task.** The race car and alarm clock cleared the threshold. Skydive ended the other four runs early, including the scissors at 99.83 mm. The evaluator measured object height independently. The policy saw the head and wrist cameras, arm state and executor feedback.

| Direct JSON policy | Task passes | Median final lift | Decision P50 / P90 | Simulation speed |
| --- | ---: | ---: | ---: | ---: |
| Skydive · low | **2/6** | **98.47 mm** | 688 / 965 ms | 0.996× |
| DeepSeek V4.1 Flash 1214 · thinking off | 0/6 | 0.00 mm | 1,015 / 1,458 ms | 0.998× |

These are local RoboDojo `general_pickup` results on six paired layouts, one run per policy per layout. The simulation clock ran at 25 control steps per simulated second. Model decisions took longer. Median source-frame-to-execution time was 1.27 s for Skydive and 1.36 s for DeepSeek.

[Inspect all 24 trials, including the earlier button controls](docs/robodojo/README.md) · [Recompute the numbers](docs/robodojo/summary.py)

## Quick start

Run the included **MuJoCo pad task** offline with Python 3.10+ and a working OpenGL context. The demo uses a local color controller and needs no account.

```sh
git clone https://github.com/Roboparty/skydive-RUA.git
cd skydive-RUA
python -m pip install -e ".[demo]"
rua local --name first --seed 23 --order red,blue
```

Open `runs/first/result.json`. Look for both `passed` and `finished_by_model`. The first records physical success and the second records the controller's finish command. Omit `--name` for a fresh run ID on repeat runs.

[Offline replay](docs/pads.mp4) · [Skydive replay](docs/skydive.mp4) · [Change the goal mid-motion](docs/steer.mp4) · [Camera panel](docs/panel.png)

The RoboDojo evaluation used a separate Isaac Sim environment and executor. This repository includes the RUA framework, the pad demo, an example direct-action profile and the evaluation records. It does not bundle RoboDojo assets or a turnkey RoboDojo runner.

## Connect a model

| Backend | Input and output | Start here |
| --- | --- | --- |
| Skydive | Continuous WebRTC video, JSON text events or panel clicks | [Access and setup](USAGE.md#live-service) |
| VisionChat | JPEG panel and text via an OpenAI-compatible endpoint | [Configure the API](USAGE.md#backends) |
| VisionCallback | Your SDK receives the prompt, turn and panel on a worker thread | [SDK integration](USAGE.md#one-step-prediction) |

For Skydive, install the live dependencies and the pinned Go worker. Use only with authorized access. This experimental external service receives the simulation images, task and feedback and consumes account quota.

```sh
python -m pip install -e ".[live]"
rua setup
rua doctor
rua skydive --use-codex-login --seed 23 --order red,blue --record
```

[Optional duplex voice](USAGE.md#optional-duplex-voice) supports recorded instructions and explicit headset access with a matching source worker. Audio defaults to silence.

[Continuous checks and streaming segments](USAGE.md#continuous-motion-checks-and-streamed-action-segments) add optional visual cancellation and verified overlap of short X5 programs.

## Connect a simulator

Start with the [direct-action profile](examples/direct.json). A model sends one command per turn, for example `{"action":"move_z","mm":-10}`. The simulator owns inverse kinematics, motion limits and the task judge.

1. **Observe.** Submit fresh frames throughout motion. A new frame can replace an unsent one.
2. **Predict.** While an action runs, pass its planned endpoint to `predict_next()`. RUA can buffer one candidate. Skip this when the next choice depends on contact.
3. **Verify.** Check the measured pose and return a receipt. Only a completed, verified move can release the prediction. The executor can cancel stale work.

[Python loop](USAGE.md#integrate-a-simulator) · [HTTP protocol](USAGE.md#local-http-transport) · [Tests and source builds](docs/transport.md#source-and-builds) · [Development history](docs/transport.md#development-evidence)

## License

Copyright © 2026 RoboParty. Source code is released under [GPL-3.0-only](LICENSE). See [NOTICE](NOTICE) and [third-party notices](THIRD_PARTY_NOTICES.md).
