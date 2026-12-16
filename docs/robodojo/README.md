# RoboDojo pickup evaluation

[Project](../../README.md) · [Six synchronized replays](six-lifts.mp4) · [Episode records](episodes.csv) · [Decision timings](timings.csv) · [Summary script](summary.py)

**All six Skydive JSON trials ended with the target at least 87.8 mm above its initial position.** In all four misses the controller issued `done` before reaching the required height. The race car and alarm clock reached the required 100 mm and passed.

## Final lift by layout

The evaluator measures object displacement relative to the starting pose. The policy receives no object coordinates or evaluator feedback. Negative values mean the object ended below its initial position.

| Layout | Target | Skydive JSON | DeepSeek JSON | Skydive outcome |
| ---: | --- | ---: | ---: | --- |
| 0 | Scissors | 99.83 mm | 0.00 mm | Stopped 0.17 mm short |
| 1 | Shovel | 97.12 mm | 0.00 mm | Stopped early |
| 2 | Conch shell | 87.91 mm | 0.00 mm | Stopped early |
| 3 | Toy car | 87.81 mm | 0.00 mm | Stopped early |
| 4 | Race car | 101.04 mm | −0.01 mm | **Passed** |
| 5 | Alarm clock | 101.79 mm | −21.87 mm | **Passed** |

The [montage](six-lifts.mp4) aligns head-camera frames by elapsed control time and plays them at 4× speed. Labels show final heights throughout. The two wrist views were also available to the model. DeepSeek closed the gripper on all six layouts. The shovel reached 62.69 mm before falling back to the table.

## Timing and controls

| Backend | Interface | Passed | Valid decisions / requests | Decision P50 / P90 | Frame to execution P50 / P90 | Executed |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Skydive | JSON | 2/6 | 133/136 | 688 / 965 ms | 1,272 / 1,488 ms | 124 |
| Skydive | Buttons | 1/6 | 140/156 | 672 / 1,047 ms | 1,200 / 1,582 ms | 127 |
| DeepSeek | JSON | 0/6 | 178/205 | 1,015 / 1,458 ms | 1,357 / 1,797 ms | 162 |
| DeepSeek | Buttons | 0/6 | 224/243 | 883 / 1,199 ms | 1,204 / 1,516 ms | 163 |

The four configurations share **six distinct layouts**, each run once per configuration. These 24 trials are local simulation results from December 16, 2026. They cover one task and have no official leaderboard score or hardware validation. The button experiments ran earlier. Prompt wording, rendering, network load and error handling may differ. The sample does not isolate the effect of the action format or prediction.

- **Environment.** RoboDojo `general_pickup`, seed 0, layouts 0–5, simulated ARX X5 dual arms in Isaac Sim 5.1. Each episode had up to 1,500 control steps of 40 ms each. Images updated every four steps. The simulator ran during inference. Session startup and scene loading are excluded.
- **Action space.** The model selects an arm, orients the tool, rotates the wrist by 15°, opens or closes the fingers, moves horizontally by up to 120 mm toward a head-camera pixel, or changes height by ±3, ±10 or ±40 mm. A generic executor handles inverse kinematics and interpolation. No scripted pickup sequence runs.
- **Backends.** Skydive used continuous WebRTC video with low reasoning effort. DeepSeek V4.1 Flash 1214 used image chat with thinking disabled. The API returned zero reasoning tokens on all 205 JSON requests. The providers have different input and transport paths.
- **Decision latency.** Time from the invitation to a valid reply, including transport. Excludes discarded or missing replies. An executor may still reject a valid reply. Frame-to-execution time starts at the simulator step associated with the source frame and ends at the first control step applying the command. The exact frame processed by a remote model is unknown.
- **Lookahead.** For predictable moves, the executor provided the planned endpoint and verified it before dispatch. In the Skydive JSON runs, 71/77 advance requests produced an executed action. Only 3/77 arrived before the preceding receipt and were subsequently executed. Median decision latency did not improve over buttons.
- **Simulation speed.** The Skydive JSON group advanced 201.56 simulated seconds in 202.28 seconds of control time. Of 5,039 control steps, 3,833 held the previous pose. A running simulation can still spend substantial time waiting for the next command.

## Check the figures

From the repository root, run the following with Python 3.10 or later. No model, simulator or network is needed.

```sh
python docs/robodojo/summary.py
```

[episodes.csv](episodes.csv) contains evaluator outcomes, final and peak lift in millimetres, control-step counts and timing totals. [timings.csv](timings.csv) contains all 675 valid decisions. Blank execution times indicate decisions without a matching applied control step. The script pools valid decisions per configuration, computes inclusive percentiles and divides total simulated time by total control time. Pass counts come from the evaluator.

The files support verification of the summary statistics. Running new RoboDojo trials requires the external environment, assets and simulator adapter. The included [MuJoCo example](../../examples/pads.py) exercises the policy loop separately.
