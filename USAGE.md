# Using RUA

[Overview](README.md) · [中文说明](docs/zh.md) · [Replay](docs/pads.mp4)

## Live service

Install with `python -m pip install -e ".[live]"` from an activated environment in the checkout. Run `rua setup` to fetch the matching ruad executable from this project's GitHub release and verify its SHA-256. Run `rua doctor` to check the worker and encoder offline. A previously downloaded binary can be supplied with `rua setup --file PATH`. See [building from source](docs/transport.md#source-and-builds) for alternatives.

```sh
rua skydive --use-codex-login --seed 23 --order red,blue --record
rua skydive --use-codex-login --seed 77 --order red,blue --retarget yellow,green
```

Skydive is an external, undocumented service. This independent client requires authorized access and uses account quota. Review applicable terms first. With `--use-codex-login`, [Python](rua/signaling.py) reads the existing file-based login under CODEX_HOME or the default Codex home. It never changes or refreshes the file. Without that flag, the connector requires an explicitly supplied RUA_ACCESS_TOKEN and optionally RUA_ACCOUNT_ID. Do not put credentials in a prompt, a repository or an issue.

Signaling uses a fixed HTTPS destination on chatgpt.com without redirects. The service receives simulation images, instructions, state and action feedback. Audio defaults to silence. Only share authorized data. The service rejected Linux session creation in the December 21 test. Windows worked. macOS needs a source worker and remains untested.

### Optional duplex voice

Build the matching worker. The pinned v0.3.0 download lacks audio IPC.

```powershell
python -m pip install -e ".[live,voice]"
Push-Location service
go build -trimpath -o ../ruad.exe .
Pop-Location
$env:RUA_DAEMON = (Resolve-Path ./ruad.exe).Path
$env:RUA_DIRECT_H264 = "early"
python -m rua.cli doctor
```

For a device-free test, supply a mono 24 kHz PCM16 WAV up to 30 seconds saying “Press yellow then green, lift and finish”. The demo sends it during the first move. Only the physics judge uses the new colors in --retarget. The demo gives a generic reminder to follow the recording and resumes after the clip. Check stopped_actions, contacts, passed and finished_by_model.

```powershell
python -m rua.cli skydive --use-codex-login --seed 23 --order red,blue --voice-wav order.wav --retarget yellow,green --record
```

For a live single episode, configure RUA_TOKEN as described under [HTTP transport](#local-http-transport). **The --headset flag opens the default microphone and output device and streams audio while connected, even when motion pauses.** Stop the episode to end sharing. Use headphones to limit feedback. PortAudio and 24 kHz mono device support are required. The remote model can return actions without sending any audio.

```powershell
python -m rua.cli serve examples/stage.json --provider skydive --use-codex-login --goal "Press red and lift" --headset
```

Four loud 20 ms blocks pause the policy. Eighteen quiet blocks end speech detection. Noise may trigger this threshold. Check valid every tick, stop revoked motion, acknowledge cancellation and keep sending frames. Check status.speaking before resume. If status.needs_instruction is true, repeat the instruction on the new connection or send a text correction with steer before resume. Interrupting an outstanding request can require a fresh session. Speech history cannot be restored.

For SDK use, create one Voice from rua.voice per episode. Pass voice.receive as audio_output to Skydive. Feed voice.push(policy, pcm) 960 bytes of mono PCM16 every 20 ms and call voice.read(backend) for playout. Alternatively enter voice.headset(policy) after connection. For raw Opus use Skydive(audio=True) and send_audio(frame), or supply audio_output(payload, metadata) for both directions. One single-frame 20 ms packet per call. This lower-level API omits speech detection. Success only confirms local queue admission.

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

The local demo needs no service credentials. The [optional image chat adapter](rua/providers.py) sends a rendered panel, the goal, profile instructions, actuator status and recent feedback to an endpoint you specify. Each request includes a JPEG. In button mode the backend expects a JSON object such as `{"x":420,"y":305}` in the message content, with integer coordinates on a 1280 × 720 panel. For named commands use [direct actions](#direct-actions).

Set `VISION_BASE_URL` including the API prefix, `VISION_MODEL` and, if required, `VISION_API_KEY` in the environment. The adapter appends `/chat/completions`. It accepts HTTPS or loopback HTTP. Only use services and observations you are authorized to use. Keep secrets out of task text and logs.

```sh
python -m examples.pads --provider vision --seed 23 --order red,blue
```

The standard profile has a 1.8 s observation lifetime. A slow model can cause stale clicks and timeouts. The included tests exercise the HTTP contract with a local stub. The optional adapter does not provide a Skydive account or reproduce the original service.

### Implement a backend

Subclass [Backend](rua/providers.py). Call the parent `connect` to initialize a new epoch. Receive rendered panels in `show`, and enqueue a `Command` in direct mode or a `Click` in button mode in response to `ask(ticket, text, image)` using the active epoch, the host's monotonic time and the same ticket. Use `self.post` to deliver it. See [ColorBackend](examples/color.py) for a local implementation.

For a continuous transport, set `streaming = True`, update `last_encoded` when a frame has been accepted, and handle negative tickets as operator guidance. Signal a lost connection with `self.dead.set()`. Release transport resources in `close`. Match replies to tickets where possible. Untagged replies can be ambiguous after a timeout.

### Integrate a simulator

1. Define a [Profile](rua/types.py) with camera names, clickable views, supported controls and time limits. Construct `Policy(profile, backend)` and call `reset(goal)`.
2. Submit complete RGB observations with strictly increasing sequence numbers and capture timestamps from `time.monotonic()`. Continue submitting while the robot moves.
3. When idle, claim one action with `poll()`. Check `valid(action.id)` every control tick and cancel if it becomes false. The simulator owns reachability checks, motion limits and stopping.
4. Call `feedback(action.id, result, detail)` with `completed`, `failed`, `rejected` or `cancelled`. Acknowledge the finish command too. Keep the physical evaluator separate and close the policy when the episode ends.

#### Dispatch between camera frames

A camera callback that calls `poll()` only on arrival adds up to one camera interval of waiting on a regular stream. A single executor can wake on camera input, receipts and dispatchable decisions. Pass the same event to the camera producer and policy.

```python
from threading import Event
from rua import Policy

wake = Event()
with Policy(profile, backend, lookahead=True, wakeup=wake) as policy:
    policy.reset(goal)
    while not policy.stop_event.is_set():
        wake.wait(timeout=servo_period)
        wake.clear()  # Clear before draining so concurrent arrivals stay visible.
        drain_inputs(policy)  # Submit images and verify motion receipts.
        if executor.idle:
            action = policy.poll()
            if action is not None:
                if policy.valid(action.id):
                    executor.start(action)
                else:
                    policy.feedback(action.id, "cancelled")
        executor.tick(policy)  # Recheck valid(), stop on revocation, send feedback.
    executor.stop()
```

This sketch assumes a nonblocking executor. Its producer enqueues input before setting `wake`. Keep servo timing independent of camera cadence. A signal can also mean cancellation or shutdown. Only `poll()` claims a command. A prediction stays buffered until a verified receipt releases it. If a claimed command cannot start, send a cancelled receipt. Stop any active motion on loop exit.

For a separate process, use one outstanding `action` request with `wait_ms` while idle, on a connection separate from observations and receipts. A timeout returns null. Never block a servo tick on a network request. A streaming request that outlives its source image while new images keep arriving triggers a reconnect within the configured budget.

The [stage implementation](examples/pads.py) shows the complete execution loop. This software is intended for simulation. It has not been validated for physical robot control.

### Direct actions

Set `direct=True` on a Python profile or use the [example HTTP profile](examples/direct.json). The camera view has no interactive buttons in this mode. The default profile still expects clicks.

```python
from rua import Control, Policy, Profile, VisionChat

profile = Profile(
    cameras=("head", "left", "right"),
    controls=(Control("open", "Open fingers"), Control("close", "Close fingers")),
    help="Target the head image. Positive Z moves up. Units are millimetres.",
    clickable=("head",),
    direct=True,
    z_steps_mm=(-40, -10, -3, 3, 10, 40),
)
policy = Policy(profile, VisionChat(), lookahead=True)
```

Each READY accepts one JSON object. Use the same executor loop as below. The simulator implements the named actions, validates reachability and owns motion limits.

| Model output | Executor contract |
| --- | --- |
| `{"action":"close"}` | A name declared in controls, without extra fields |
| `{"action":"move_xy","x":220,"y":180}` | `action.xy` gives integer pixels in the original target camera, with origin at the top left. Set one target in `clickable` to enable it. |
| `{"action":"move_z","mm":-10}` | `action.mm` is a signed integer from the configured allowlist. Omit the list to disable Z commands. |
| `{"action":"done"}` | Request termination after observation. The task judge decides success. |
| `{"action":"cancel"}` | Invalidate ongoing motion and pending work. |

A speculative command must pass the same checks. A predicted finish is discarded until a fresh decision. The profile rejects action arrays, unknown names, duplicate JSON keys, extra arguments and out-of-bounds coordinates. The HTTP action result includes `mm` only for a height change.

Vision chat requests one JSON object. A `VisionCallback` in direct mode returns a dictionary or JSON string. A custom backend posts `Command(epoch, at, payload, ticket)`. Skydive uses the text event as a data channel. The adapter never forwards that text to a desktop, keyboard or shell.

### One-step prediction

Prediction is opt-in. The executor supplies a planned endpoint while the current action is moving and verifies the measured outcome before it accepts the next command.

```python
from rua import Policy, VisionChat

backend = VisionChat(options={"thinking": {"type": "disabled"}, "max_tokens": 48})
policy = Policy(profile, backend, lookahead=True, settle_seconds=0.02)
# After reset(), submit() and a successful poll(), while action is moving
policy.predict_next(action.id, "Right arm will reach XYZ [80, 50, 120] mm")
# Keep submitting observations and checking valid() on each control tick.
# When the executor has completed the motion and checked the actual pose
policy.feedback(action.id, "completed", endpoint_ok=pose_matches)
next_action = policy.poll()  # May still be None
```

Keep the endpoint description within 240 characters. Skip prediction when you need a fresh observation of grip or contact. The executor defines the tolerances. A single buffered candidate or outstanding request survives only a completed receipt with an explicit boolean `endpoint_ok=True`. A failed check discards the candidate and invalidates late replies. Expiry, steering and cancellation still apply.

For vision chat, set `VISION_BASE_URL`, `VISION_MODEL` and `VISION_API_KEY`. Optional `VISION_OPTIONS` takes a JSON object of provider parameters. Python `options` takes precedence. Only use options the provider supports. Chat sends a single JPEG panel and reuses HTTP connections when available.

For other SDKs use `VisionCallback(predict)`. The callback receives the full task prompt, current turn text and a PIL panel. Return a JSON action in direct mode or an integer pixel pair in button mode. Set an SDK timeout, as worker calls may overlap after a timeout. Streaming integrations can subclass `Backend`.

Trace predictions using `parent` in invite and decision events. A forecast_check event with `buffered=true` means a reply arrived before feedback. Check dispatch and executor logs for actual use.

### Relative travel feedback for lift tasks

Use measured fingertip height at the completed close receipt. Start with an empty dictionary each episode. Pass an action name only once per successful receipt. This example uses integer millimetres and an upward Z axis.

```python
closed_at = {}

def tip_status(side, z_mm, completed=None):
    if completed == "close":
        closed_at[side] = z_mm
    elif completed == "open":
        closed_at.pop(side, None)
    if side not in closed_at:
        return ""
    return f" | tip dZ {z_mm - closed_at[side]:+d} mm"
```

Append this to the observation status within its 120-character limit. Explain in the profile that this measures fingertip travel since closing. Ask the model to check the grasp visually and allow for slip within operating limits. The object may move less than the fingers or remain on the table. Keep evaluator measurements outside the policy.

### Local HTTP transport

The [local server](rua/serve.py) hosts one active episode at a time with either Skydive or VisionChat. Provide a random ASCII secret of at least 32 characters through `RUA_TOKEN` on the server and caller. Both must share a monotonic clock.

```sh
rua serve examples/stage.json --goal "Press red, then lift" --provider skydive --use-codex-login --persistent
```

Use the printed loopback port and episode ID. POST JSON to `/v1/<operation>` with the `episode` field and an `Authorization: Bearer <token>` header. Keep the listener on loopback. Treat communication loss as a reason to halt the simulated executor.

| Operation | Payload or result |
| --- | --- |
| `observe` | `seq`, `captured`, `images` keyed by camera with base64 JPEG or PNG, optional `status` |
| `action` | One action or null. Optional integer `wait_ms` from 0 to 1000, default 0. Other requests can run during the wait. |
| `valid` | Supply `id` to check the active action |
| `predict` | Enable `--lookahead`, then pass active `id` and an `expected` endpoint description |
| `ack` | `id`, `result`, optional `detail` and `endpoint_ok` (default false) |
| `status` | Backend, connection, phase, epoch, frame, latest media index, action count, last receipt and stop state |
| `reset` | With `--persistent`, pass the current episode ID and a new `goal` after completion or stop. Use the returned episode ID on all subsequent requests. |
| `steer`, `hint` | Updated instruction in `text` |
| `pause`, `resume`, `stop` | No additional fields |

### Absolute heights and idle recovery

For a simulation that can follow Cartesian targets, enable absolute Z in a direct profile. The existing relative `move_z` interface stays available only when `z_steps_mm` is configured.

```python
profile = Profile(
    cameras=("head", "left", "right"),
    controls=(Control("close", "Close"), Control("open", "Open")),
    clickable=("head",),
    direct=True,
    target_z_mm=(3, 240),
    idle_seconds=2.0,
    help="Z is absolute fingertip height above the table, in millimetres.",
)
```

The model can issue `{"action":"target_z","mm":130}`. The executor receives `action.name == "target_z"` and `action.mm == 130`. A fingertip starting at 5 mm should travel 125 mm. Reject targets outside the configured bounds and validate the entire path before moving. [Cartesian interpolation](examples/cartesian.py) illustrates waypoint IK with a fixed orientation, smooth timing and forward-kinematics checks for a simulated X5. Supply an IK solver and workspace predicate for your environment. The executor must independently enforce motion and scene limits, monitor tracking, check the motion lease and acknowledge the result.

For a streaming backend, `idle_seconds` enables one reinspection hint on a pending request after an interval without successful feedback. Twice that interval triggers a fresh connection within the reconnect budget. Source expiry can trigger a reconnect earlier. Recovery only runs with fresh input, while READY and without a motion in flight. It never repeats an actuator command. The default is disabled.

### Wrist feedback in the simulated X5

Install the optional `wrist` extra and create one [WristTrack](examples/wrist_track.py) per arm per episode. Pass an unannotated 640 × 480 RGB wrist image, measured fingertip Z in mm, normalized jaw opening and any newly completed gripper receipt. Keep this information out of the evaluator.

```python
from examples.wrist_track import WristTrack

tracks = {side: WristTrack() for side in ("left", "right")}
# On each observation, completed is "open", "close", or None.
estimate = tracks[side].update(wrist_rgb, height_mm, gap, completed)
```

After closure the tracker compares four textured patches between the fingers at several scales. Offsets are camera-relative pixels. Stable appearance during upward travel with a residual jaw gap suggests a held object. Repeated changes or a collapsed gap can indicate an empty grasp or slip. Low texture and occlusion can leave the estimate uncertain. The travel proxy assumes no slip and cannot certify a task. Use fresh frames after gripper changes and invalidate predictions on suspected loss.

### Optional RGB-D surface tracking

[Depth servo example](examples/depth_servo.py) uses the same optional OpenCV dependency as the wrist tracker. It consumes optical-axis depth in metres, a 3 × 3 intrinsic matrix and a 4 × 4 OpenCV camera-to-world transform. A model-selected image location first gives an approximate XY point on a known horizontal table. The estimator searches around that point for a compact horizontal patch. It has no access to object labels or reward signals.

```python
from examples.depth_servo import VisualServo, locate

# Start a new tracker for each horizontal command, with XY in metres.
track = VisualServo(hint_xy, mode="loop")
track.update(locate(depth, hint_xy, K, camera_to_world, table_z))
initial = track.goal.copy()
# Plan towards initial. On each fresh observation during this motion:
status = track.update(locate(new_depth, hint_xy, K, camera_to_world, table_z))
offset = track.correction(initial, previous_setpoint_xy, measured_xy)
```

Apply the offset to the original path sample, never cumulatively. Solve IK and validate workspace, joint increments, Cartesian increments and tracking error before sending the result. The example uses a 17 mm search acceptance distance, a 1 mm per-update estimate limit and a 4 mm correction cap. These are simulation settings. With no initial detection the hint remains unchanged. When visibility is lost after a lock, the filter retains its last accepted estimate. Use `snap` for a single initial estimate without ongoing corrections.

Designed for compact flat surfaces like block tops. A visible patch can be biased by partial occlusion. The module does not handle general object pose, contact or slip. Measure wall-clock update rate separately from simulation steps.

### Object memory and simulated contact planning

[Object memory](examples/object_memory.py) contains optional research examples for two RoboDojo tasks. Install the `wrist` extra. Create one Scene per reset with calibrated intrinsics, camera-to-world pose, and table height in metres. Use matching 640×480 RGB and optical-axis depth captures with strictly increasing simulation ticks.

* For conveyor matching, call `scene.belt(depth, rgb, tick)` and associate components using appearance, size and predicted motion. Keep the first template across occlusions. Use `scene.predict(tick, horizon)` for a freshness-checked estimate. A matching track ID can still refer to a distractor. Recheck identity and velocity before committing to an approach.
* `follow_path` samples a moving grasp at 25 simulation steps per second. Its input velocity is metres per simulation step. It requires an already open, downward gripper near the intercept line at 70 mm. It predicts forward during descent and closure, then lifts. It does not perform perception during the committed path. Validate every sample with the environment's IK, workspace, collision and tracking checks.
* For pushing, call `scene.push(depth, rgb, tick)` to fit a red T and a stationary gray pad. Only plan with a recent `scene.fresh` tick, a visible piece and a known pad. `push_plan` uses position and wrapped heading error to choose an offset contact. Reobserve after each push. This heuristic does not guarantee convergence.

These are task-specific simulation helpers. They use a known tabletop calibration, limited camera regions and target geometry. They do not enable new robot actions by default. For the X5 experiment the model chose a high-level action and the simulator adapter performed the local trajectory. The independent [Skydive-Research reference algorithms](https://github.com/leezhuuuuu/Skydive-Research/blob/3bf7737aed07f5311fb63a82eecd0b18ce322088/docs/04-clean-room-replication/reference-algorithms.md) informed the freshness checks. The tracking and control code here is independent of that desktop design.

### Model-composed primitive batches

[Composer](examples/composer.py) is an opt-in streaming simulation adapter. The same [primitive interpreter](examples/primitives.py) is used for every goal. There is no task dispatcher or automatic sequence. The old single-action API remains available separately.

```python
from examples.composer import Composer, profile
from examples.primitives import Program
from examples.object_memory import Scene
from rua import Policy

backend = Composer(use_codex_login=True)
policy = Policy(profile(), backend, lookahead=False, settle_seconds=0.02)
scene = Scene(K, camera_to_world, table_z, auto_reference=False)
# After reset, observations, and a valid run action from policy.poll()
program = Program(backend.claim(action))
```

The model emits a JSON object with action `run` and an array `ops`. At most 16 primitives and 512 characters are accepted. Operation names and integer operands are checked before execution. No code evaluation is used.

| Group | Operations | Meaning |
|---|---|---|
| Arm | left, right, down, cw, ccw, home | Select arm, point down, twist, or return |
| Position | xy, pixel, z | Absolute table XY in mm, head image point, or absolute height in mm |
| Jaw and timing | open, close, wait | Change jaw state or wait 1–100 ticks |
| Memory | remember, match | Store an observed ID and select a later matching track |
| Motion | lead, cross, follow | Move to a predicted line crossing, wait and latch velocity, or execute one synchronized XYZ and jaw segment |

Supply calibrated 640 × 480 RGB-D observations to the scene tracker. Report visible IDs, measured control state and any visual poses to the model. The example's tracking model still assumes a tabletop and uses specialized visual features for the T and pad. It does not perform general object recognition.

The simulator owns the low-level adapter. Call `program.step(servo, scene, state, tick, kin)` once per tick before consuming the next setpoint. The adapter supplies a selected side, command dictionary, remaining setpoints and a start method. The kin module supplies measured pose, IK, FK, table height and pixel projection. Check the policy lease, tracking error, workspace and collision constraints independently on every tick. On rejection, cancellation, timeout, disconnect or motion error, discard the unexecuted suffix, stop the simulator motion and send exactly one feedback receipt. Return completed only after the last setpoint has been acknowledged. Do not resume a previous batch on a new connection.

Follow interpolates only the requested height and jaw opening while moving at the selected velocity. A cross latch lasts at most 60 ticks. Match and cross have bounded waits. No automatic grasp, lift, push strategy or home action is appended. Validate all platform-specific constraints before use. This example has only been exercised in simulation.

### Continuous motion checks and streamed action segments

Use `SegmentComposer` to generate one to four X5 primitives per invitation. The model receives new observations for each segment. An oversized program is rejected in full. A confirmed endpoint can release one buffered successor. A contact-dependent choice should wait for a fresh decision. A segment is the smallest dispatch unit. The Skydive data channel delivers whole commands and exposes no token deltas.

```python
from examples.composer import SegmentComposer, profile, segment_profile
from examples.stream_control import ContinuousControl
from rua import Policy

backend = SegmentComposer(use_codex_login=True)
with Policy(segment_profile(profile()), backend, lookahead=True,
            monitor_seconds=2.0, settle_seconds=0.02) as policy:
    policy.reset(goal)
    loop = ContinuousControl(policy, kin.measured, kin.TABLE)
    # Within your camera and executor loop, call these for every new image set.
    loop.update(packet, images, status, captured=capture_monotonic)
    action = policy.poll()
    if action and policy.valid(action.id) and action.name == "run":
        ops = backend.claim(action)
        # Submit ops to the bounded simulator interpreter described above.
```

This fragment shows the camera side. Continue running the simulator and check valid every tick. Use the endpoint packet below plus `n` for the integer tick, `stamp` for increasing simulator-side monotonic seconds and `ack` for a receipt dictionary or null. An acknowledgement carries id, result and optional detail. The helper submits images, handles matching receipts and offers safe predictions automatically. Do not acknowledge the same movement through another path. Handle done, rejection and cancellation separately. Recreate the helper on reset.

Motion checks request a visual reinspection only on new locally transmitted panels during motion. The only allowed intervention is cancellation. Monitoring cannot start a move or extend a lease. Disable it by omitting `monitor_seconds`. It requires a direct streaming backend and can consume extra service quota.

The HTTP variant uses the same local bearer token setup described above.

```sh
rua serve x5 --provider skydive --use-codex-login --goal "Stack the blocks" --segments --lookahead --monitor-seconds 2
```

The action response includes `ops` for a run. HTTP executors supply `predict` and `ack` with measured endpoint verification. The x5 profile uses head, left and right cameras. No robot drivers are included.

For SDKs exposing text deltas, `DeltaComposer(generate)` accepts a callable with task, turn and panel arguments. Yield text chunks containing one compact JSON line per request. The adapter closes the iterator at the first complete line, validates the full segment and discards malformed records. Set an SDK deadline. This callback uses still images and supports lookahead. Use it without the video-only motion check option.

### Reachability, contact and replanning

Use `RecoveryComposer` instead of `SegmentComposer` to request a changed plan after a failed, rejected or cancelled segment. The backend remembers only the claimed segment for the current session. `Policy.feedback` notifies it after checking the action ID. A repeated failed segment is rejected, except a single `match` that can become valid on a later frame. `rua serve x5 --provider skydive --segments --recover --lookahead` enables this planning path for the authenticated loopback API. The simulator must still implement motion and return measured feedback.

For the X5 simulator adapter, create one `Feedback` and one `TargetHistory` per episode. Run the following in the existing executor, keeping the servo tick independent of model latency.

```python
from examples.feedback import Feedback
from examples.tracking import TargetHistory
from examples.primitives import Program

feedback, history = Feedback(), TargetHistory()

# Every tick, after updating the calibrated scene from current RGB-D
history.observe(scene, tick)
feedback.observe(scene, tick, depth)
if servo.side and new_wrist_frame:
    feedback.wrist(servo.side, wrist_image, state, kin)

# Once for a newly dispatched run
ops = backend.claim(action)
program = Program(ops, history=history, feedback=feedback)
history.begin(program.ops, action.frame, kin.world, scene.eye, kin.TABLE)

# On every active tick, after verifying tracking, collision limits and the lease
finished = program.step(servo, scene, state, tick, kin)
status = feedback.status(servo.side, scene)
events = feedback.drain()
```

Here depth is optical-axis depth in metres, sampled on the same tick, and wrist_image is the current 640 × 480 RGB PIL image for the selected arm. Append status to the observation. On a planning exception stop the simulator, clear remaining setpoints and discard the whole unexecuted suffix. Use `feedback.failed(error)` to obtain a short hint and include it and the reason in the failed receipt. A fresh observation is required before replanning. Do not retry the failed program locally. The adapter remains responsible for validating and applying each setpoint, stopping on tracking errors or revocation, and acknowledging each segment exactly once.

The planner checks horizontal paths before publishing them. A failed high transit can use a lower approach with the jaw open and no recorded grasp. An upward clearance move can be shortened when unloaded. Before an explicit open, a recent unique support can raise the release point by at most 25 mm. The velocity estimate uses recent samples of the same visual track. Interception checks arrival time and downstream reach. A matching wait times out after 120 simulation ticks when this option is enabled. A model can then request a new observation and another match. Timing remains subject to the wall-clock lease.

These are simulation heuristics. Jaw opening, lift travel and wrist features estimate contact and can disagree. Wrist motion alone does not establish loss. No force measurement, collision certificate or physical success is inferred. The task judge stays separate. Use the original program without feedback to reproduce the previous execution path.

### Overlap two batches and track a moving surface

This opt-in simulation example has three modes. Use the original Composer with
lookahead disabled for A. For B, enable lookahead and add an
[endpoint window](examples/stream_control.py). For C, also add
[RGB-D tracking](examples/tracking.py). One complete Skydive command contains
a batch. The next batch can arrive while the last motion is running.
The transport does not expose partial JSON tokens.

```python
from examples.stream_control import EndpointWindow
from examples.tracking import TargetHistory

# Create both objects after each reset. Use Policy(..., lookahead=True).
window = EndpointWindow()
history = TargetHistory()

# Every tick, including idle ticks, before polling for another action.
scene.belt(depth, rgb, tick)
history.observe(scene, tick)

# When policy.poll() returns a validated run action, once per batch.
program = history.program(backend.claim(action), action.frame, kin, scene.eye)
# In B, use Program(backend.claim(action)) instead.
```

Use the same tick identifiers for history and policy observations. The last
150 ticks are retained. A missing source frame rejects the batch. Measure
the simulated tip position in metres and rotation as a 3×3 matrix, both
NumPy arrays. During execution, after the ordinary lease and error checks,
the adapter can request a successor as follows.

```python
complete = program.step(servo, scene, state, tick, kin)
packet = {
    "side": servo.side, "state": state, "active": action.id,
    "tail": program.tail, "remaining": len(servo.remaining),
    "target": servo.remaining[-1] if servo.remaining else None,
}
window.observe(tick, capture_time_seconds)
if not complete:
    window.offer(policy, action.id, packet, kin.measured, kin.TABLE)
    # Apply one checked setpoint and get a new observation.
else:
    verified = window.verify(action.id, "completed", packet, kin.measured)
    policy.feedback(action.id, "completed", endpoint_ok=verified)
```

On failure, call `window.verify` with the failure status to clear the
prediction before sending the failure receipt. A prediction is admitted
only for the same action and arm, within 6 mm and 4° of the predicted
endpoint. Contact success still requires a fresh observation.

Tracking binds a unique nearby surface at the source frame and checks
its identity again when the movement starts. Unbound coordinates retain
their original meaning. A lost bound target rejects dispatch. In free
space a small correction can be blended into the remaining joint path,
with all setpoints checked before replacement. Occlusion during transit
leaves the existing path unchanged. Inspect `program.tracking_log` for
bindings, changes and rejections. This example inherits the fixed
tabletop region and shape assumptions of Scene. Run it separately from
numerical refinement. The simulator adapter remains responsible for
collision checks, limits and cancellation.

### Optional numerical refinement

Use `Program(backend.claim(action), optimize_parameters=True)` with the [primitive executor](examples/primitives.py) to opt in. Keep the default off for a control run. The same batch format, topic-independent interpreter and action limits apply. Each attempted operation adds a `(tick, original, proposed)` entry to `program.revisions`. Compare that log with the submitted prefix and the executor receipts to distinguish proposals from completed motions.

The [optimizer](examples/physics.py) ranks a bounded set of candidate values using the measured tool pose, jaw state, RGB-D surface height, target velocity, planar pose error and IK feasibility. It has no access to task names or evaluator state. It can adjust only these fields.

| Primitive | Adjustable parameters | Constraints |
|---|---|---|
| xy | planar endpoint | local line of action, direction, reach and displacement |
| z | downward height | measured surface, jaw clearance and deviation from request |
| lead | crossing X | arrival time, reach and downstream travel |
| follow | height and ticks | velocity, approach depth and closure time |

Jaw commands, arm choice, object IDs, all other operations and ordering stay fixed. The optimizer runs at operation start. When no useful feasible position is found the original command still has to pass normal execution checks. An error stops the batch. The local contact model is a heuristic calibrated for this simulated gripper. It does not simulate forces or certify a safe trajectory. A selected arm can still be unable to reach the object in time.

To evaluate a change, compare independent live requests and separately replay previously recorded model programs with their original release ticks. Report blocked or delayed operations and unsuccessful trials. A replay cannot establish live policy success.
