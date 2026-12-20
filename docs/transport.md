# RUA live service

```text
Simulator  →  RGB + state  →  Policy  →  1280 × 720 panel  →  ruad  →  WebRTC
    ↑                           ↓                               ↑         ↓
    └──── action + receipt ────┘  ←  action or click  ←  data channel ────┘
```

The diagram shows the Skydive path. VisionChat sends the observation panel over HTTPS instead. Both paths use the same action validation and receipt logic. See [direct commands](../USAGE.md#direct-actions) and [one-step prediction](../USAGE.md#one-step-prediction).

## Responsibilities

- [Python policy](../rua/policy.py) keeps one active action, timestamps camera input, binds a decision to a panel handed to the media track, checks dispatch expiry and optional local pixel changes, and records the executor's receipt. A local frame number cannot prove which image the model used.
- [Session controller](../rua/skydive.py) uses structured data channel events, deduplicates command IDs within each connection, bounds the virtual cursor and refuses keyboard or desktop actions. In direct mode, computer.text carries JSON data to the policy parser. In either mode, a pending prediction cannot execute until the executor verifies the previous action. A protocol acknowledgment means a virtual input was handled. The executor and task evaluator decide whether motion completed and the goal was reached.
- [Go media process](../service/main.go) owns Pion WebRTC, ICE, the ordered data channel and an FFmpeg encoder. The source build targets 24 fps H.264 and sends synthetic Opus silence by default. The pinned v0.3.0 release still targets 12 fps. Build from source below and set `RUA_DAEMON` for 24 fps. The encoder repeats the latest panel between updates. Camera sampling frequency is independent. The worker opens no devices. The latest RGB panel replaces pending video. Control events travel through a separate bounded queue. A new session starts a fresh process.
- [Duplex audio](../USAGE.md#optional-duplex-voice) requires a worker advertising opus-20ms. Upstream packets have an A prefix followed by a 20 ms Opus frame. Downstream JSON events carry base64 payload, RTP timestamp, sequence and codec. Python passes compressed bytes and metadata to a separate sink thread. Short queues can drop audio under load. Voice handles PCM conversion, local interruption and optional devices. The journal excludes audio samples.
- [Feedback](../rua/policy.py) pairs nonterminal executor results with the next eligible READY request after a fresh observation reaches the local video track. The feedback_panel journal entry identifies actions, panel and observation. Lookahead may delay this pairing. RTP and text remain separate. Delivery is not atomic and cannot prove which frame the model used. A fresh session receives recent text receipts. It cannot restore untranscribed speech.
- [Local service](../rua/serve.py) supports other simulators through an authenticated loopback HTTP interface. With `--persistent`, a client can reset after stop or completion. A stale episode ID cannot claim actions in the next run.

Go handles asynchronous I/O and worker lifetime in a cross-compiled executable. FFmpeg supplies native H.264 encoding. Python retains the simulation API and can use NumPy and MuJoCo directly. These choices trade an extra IPC boundary for independent dependency and process lifetimes. No language-level speedup was measured.

## Source and builds

From the service directory with Go 1.25+ installed:

```sh
go test ./...
go build -trimpath -buildvcs=false -ldflags="-s -w" -o ruad .
```

On Windows choose `-o ruad.exe`. Point `RUA_DAEMON` to the absolute path of your trusted build. This explicit override skips release digest verification. The published x86-64 builds use Go 1.27.4 with CGO disabled. They rely on a separately installed FFmpeg with libx264. Only Windows x86-64 has been tested against the remote model.

The Python client and ruad communicate over private pipes. The client sends a four-byte big-endian length and a payload of at most 16 MiB. A video payload starts with ASCII V, a big-endian 64-bit frame index, then JPEG data. Direct H.264 uses H with the same frame index. Audio uses A as above. Control messages use JSON. ruad returns newline-delimited JSON events. Use [the supported HTTP interface](../USAGE.md#local-http-transport) for simulator integration.

## Design references

- [Freefall v0.3.1](https://github.com/colonelpanic8/freefall/tree/c75629e1faadadfbb69471316d3f8ea57ed35209) documented the media and command formats. RUA implements its own Go peer and renderer-independent session loop. See the [upstream notice](../LICENSES/Freefall.txt).
- [OpenSky](https://github.com/saadkamal/opensky/blob/7667321e1c702a691489c7481dea411822f58c83/app/codex.js#L180) illustrates generation checks for async callbacks. RUA isolates reconnects by epoch and invalidates outstanding work.
- [Python Freefall](https://github.com/walidboulanouar/freefall/blob/027b9aa6bb363acadb06f3843113fe5f9ee093ae/src/freefall/brain/loop.py#L105) uses scene changes to trigger replanning. RUA checks an optional patch around a proposed target.
- [skydive2robot](https://github.com/Hooraydaydayup/skydive2robot/blob/1cf31d38a41c3aefdbe59c01a988fdbcec0d67f9/bridge/live.py#L124) separates observations from motion receipts. [Embodied Harness](https://github.com/VisionChengzhuo/skydive-embodied-harness/blob/4bd9571e7d201598d05c8bbef480e88f0eeeeae8/src/harness_loop.py#L1671) explores lookahead. RUA keeps one action in flight and continues observing until executor feedback.

## Development evidence

The two replay files show real Skydive sessions in a synthetic MuJoCo scene. The only data supplied to the model were the task, rendered panel, control instructions and feedback. These runs use one layout per scenario.

| Recording | Requested sequence | Physical contacts | Simulation time | Decisions |
| --- | --- | --- | ---: | ---: |
| [Seed 23](skydive.mp4) | Red, blue | Red, blue | 14.18 s | 7 |
| [Seed 77](steer.mp4) | Change red, blue to yellow, green during motion | Yellow, green | 19.62 s | 8 |

Both recorded runs passed the physical checks and produced a finish receipt. They were selected from nine development attempts with the Go service across two layouts and multiple code revisions. Three attempts passed. Three failed during early video negotiation or delivery, two failed to establish or restore a session, and one stalled after pressing yellow. The successful runs include a second seed 23 run that took 26.98 s. Several H.264 parameters changed together, so the source of the early disconnects is not isolated. A Freefall-based comparison on seed 23 took 14.02 s. This is too little evidence for a speed or reliability claim.

The remote service is experimental and may change or be unavailable. RUA does not host the model. Use only with authorized accounts and approved simulation inputs. No physical robot was used.


## Earlier RP1 experiment

A separate bottle-to-bin simulation used one development start and different prompts. A task-specific grasp routine passed once in seven attempts, including six earlier failures. Direct control timed out in its only attempt. The RP1 controller and assets are separate from this repository. The [RoboDojo trials](robodojo/README.md) used a different robot and task.


## Optional direct H.264 transport

Use a source build of ruad with the matching Python client. Install the optional codec in your environment with `python -m pip install -e ".[direct-video]"`. These PowerShell commands run from the repository root.

```powershell
Push-Location service
go build -trimpath -o ruad.exe .
Pop-Location
$env:RUA_DAEMON = (Resolve-Path service/ruad.exe).Path
$env:RUA_DIRECT_H264 = "1"
python -m rua.cli doctor
```

The client encodes one complete H.264 access unit per 1280 × 720 panel or repeat and sends it through the length-prefixed pipe. This removes the MJPEG conversion and the wait for the next access unit delimiter. Mode `1` uses 24 fps pacing. Mode `early` allows one fresh panel to take its next slot early, keeping repeated frames paced. Clear `RUA_DIRECT_H264` for the original FFmpeg transport. The pinned v0.3.0 binary only supports that original transport.

A frame notification still indicates local submission to the video track. The `peer_rtt` event reports the smoothed SCTP round-trip estimate in milliseconds. It includes acknowledgment behavior and cannot isolate model inference time. No changes to action validity or receipt handling are required.
