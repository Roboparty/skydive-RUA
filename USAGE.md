# Using RUA

[Overview](README.md) · [中文说明](docs/zh.md) · [Replay](docs/pads.mp4)

## Local simulation

Use Python 3.10+ and an isolated virtual environment. The example requires an OpenGL context for offscreen rendering. In a checkout, activate the environment and run the commands below. The core library can also be installed with `python -m pip install -e .` without MuJoCo.

```sh
python -m pip install -e ".[demo]"
python -m unittest discover -s tests -v
python -m examples.pads --preview preview.png --seed 23
python -m examples.pads --name first --seed 23 --order red,blue --record
python -m examples.report runs
```

On Windows, [run.ps1](run.ps1) launches the same demo with the local backend and a six-press sequence by default. It looks for `.venv\Scripts\python.exe` and otherwise uses Python on your path.

```powershell
.\run.ps1 -Seed 91 -Record
.\run.ps1 -Seed 77 -Order 'red,blue' -Retarget 'yellow,green'
```

The simulator advances in 2 ms steps. The stage updates at a target of 50 Hz and submits two views at about 10 Hz. Wall-clock scheduling can vary. The local detector uses color thresholds, fixed panel regions and a planar projection. It is specific to this demonstration. The evaluator reads pad joint displacements separately. A press crosses 5 mm of travel, and a pad must return within 2 mm to rearm. The press order must match exactly and the tool must retract.

### Records and cancellation

- Each new run writes task text, feedback, event timing, motion samples and the verdict under `runs/<name>/`. The directory must be new. Use only data appropriate for local storage.
- `--record` also saves the simulated camera pairs and decision panels. If FFmpeg with libx264 is on your path, run `python -m examples.replay first` to write `artifacts/replay/first.mp4`. Re-exporting replaces the video with that name.
- `python -m examples.report runs` writes `episodes.csv` and `actions.csv`. Click time includes backend and transport overhead. The records do not establish which frame an external model processed.
- To cancel, create an empty file called `STOP` in the active run directory. Completed motion cannot be undone. A change of goal cancels pending commands and requires fresh observations.

## Backends

The local demo needs no service credentials. The [optional image chat adapter](rua/providers.py) sends a rendered panel, the goal, profile instructions, actuator status and recent feedback to an endpoint you specify. Each request includes a JPEG. The backend expects a JSON object such as `{"x":420,"y":305}` in the message content, with integer coordinates on a 1280 × 720 panel.

Set `VISION_BASE_URL` including the API prefix, `VISION_MODEL` and, if required, `VISION_API_KEY` in the environment. The adapter appends `/chat/completions`. It accepts HTTPS or loopback HTTP. Only use services and observations you are authorized to use. Keep secrets out of task text and logs.

```sh
python -m examples.pads --provider vision --seed 23 --order red,blue
```

The standard profile has a 1.8 s observation lifetime. A slow model can cause stale clicks and timeouts. The included tests exercise the HTTP contract with a local stub. The optional adapter does not provide a Skydive account or reproduce the original service.

### Implement a backend

Subclass [Backend](rua/providers.py). Call the parent `connect` to initialize a new epoch. Receive rendered panels in `show`, and enqueue a `Click` in response to `ask(ticket, text, image)` using the active epoch, the host's monotonic time and the same ticket. Use `self.post` to deliver it. See [ColorBackend](examples/color.py) for a local implementation.

For a continuous transport, set `streaming = True`, update `last_encoded` when a frame has been accepted, and handle negative tickets as operator guidance. Signal a lost connection with `self.dead.set()`. Release transport resources in `close`. Match replies to tickets where possible. Untagged replies can be ambiguous after a timeout.

### Integrate a simulator

1. Define a [Profile](rua/types.py) with camera names, clickable views, supported controls and time limits. Construct `Policy(profile, backend)` and call `reset(goal)`.
2. Submit complete RGB observations with strictly increasing sequence numbers and capture timestamps from `time.monotonic()`. Continue submitting while the robot moves.
3. When idle, claim one action with `poll()`. Check `valid(action.id)` every control tick and cancel if it becomes false. The simulator owns reachability checks, motion limits and stopping.
4. Call `feedback(action.id, result, detail)` with `completed`, `failed`, `rejected` or `cancelled`. Acknowledge the finish command too. Keep the physical evaluator separate and close the policy when the episode ends.

The [stage implementation](examples/pads.py) shows the complete execution loop. This software is intended for simulation. It has not been validated for physical robot control.

### Local HTTP transport

The optional [local server](rua/serve.py) hosts one episode and uses the configured vision endpoint. Provide a random ASCII secret of at least 32 characters through `RUA_TOKEN` on the server and caller. Both must share a monotonic clock.

```sh
python -m rua.serve examples/stage.json --goal "Press red, then lift" --provider vision
```

Use the printed loopback port and episode ID. POST JSON to `/v1/<operation>` with the `episode` field and an `Authorization: Bearer <token>` header. Keep the listener on loopback. Treat communication loss as a reason to halt the simulated executor.

| Operation | Payload or result |
| --- | --- |
| `observe` | `seq`, `captured`, `images` keyed by camera with base64 JPEG or PNG, optional `status` |
| `action` | A single action or null |
| `valid` | Supply `id` to check the active action |
| `ack` | `id`, `result`, optional `detail` |
| `status` | Current phase, epoch, frame and stop state |
| `steer`, `hint` | Updated instruction in `text` |
| `pause`, `resume`, `stop` | No additional fields |
