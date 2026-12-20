# skydive-RUA 中文指南

[English](../README.md) · [接口说明](../USAGE.md) · [评测与原始统计](robodojo/README.md) · [传输架构](transport.md)

RUA 让视觉模型在仿真机器人运动时继续看画面，提前给出下一条动作。执行器核对实际位姿后才放行候选指令。等待模型期间，仿真继续运行。

## 六个物体的抓取实测

Skydive 直接输出 JSON 动作，在六个布局中都将目标抬高了至少 **87.8 毫米**，最终抬升中位数为 **98.47 毫米**。仿真达到 **0.996 倍实时速度**。模型使用头部及双腕画面、机械臂状态和动作回执，全程没有调用手写抓取技能。

[![六局同步回放，赛车和闹钟达到任务要求](robodojo/six-lifts.webp)](robodojo/six-lifts.mp4)

[播放视频](robodojo/six-lifts.mp4) · 4 倍速，标注的是每局结束时物体相对初始位置的高度。先结束的画面保留末帧。

| 直接指令模式 | 抬升 100 毫米达标 | 最终抬升中位数 | 决策中位数 / P90 | 仿真倍速 |
| --- | ---: | ---: | ---: | ---: |
| Skydive 低思考 | **2/6** | 98.47 毫米 | 688 / 965 毫秒 | 0.996× |
| DeepSeek V4.1 Flash 1214 关闭思考 | 0/6 | 0.00 毫米 | 1,015 / 1,458 毫秒 | 0.998× |

赛车和闹钟通过了裁判。另四局由 Skydive 提前结束，其中剪刀停在 99.83 毫米。六个独立布局来自 RoboDojo 的同一项本地仿真任务，每种配置各跑一次。没有提交排行榜或测试真机。两组从来源画面到动作开始的中位数分别为 1.27 秒和 1.36 秒。

运行 `python docs/robodojo/summary.py` 可以复算本轮与上轮按钮控制的结果。统计文件共覆盖 24 局，包含失败和提前结束的案例。

## 先跑离线示例

需要 Python 3.10 及以上版本和可用的 OpenGL 环境。在仓库根目录的虚拟环境内运行以下命令。

```sh
python -m pip install -e ".[demo]"
rua local --name first --seed 23 --order red,blue
```

打开 `runs/first/result.json`，检查物理判分 `passed` 和结束指令 `finished_by_model`。再次运行时去掉 `--name first` 即可自动生成新目录。这个示例使用 MuJoCo 按压任务和本地颜色检测。RoboDojo 的 Isaac Sim 环境、资产与专用执行器需另行准备。

[离线回放](pads.mp4) · [在线回放](skydive.mp4) · [运动中改目标](steer.mp4)

## 接入模型和仿真器

- [直接动作](../USAGE.md#direct-actions)使用[示例配置](../examples/direct.json)。每次只接收一条指令，例如 `{"action":"close"}`。水平目标使用头部相机原图坐标，升降使用带正负号的毫米值。
- [单步提前预测](../USAGE.md#one-step-prediction)通过 `predict_next()` 提供当前运动的预计终点。只有执行成功且实际位姿通过校验才保留候选动作。合爪等依赖接触结果的操作后应重新观察。
- [视觉 API](../USAGE.md#backends)通过环境变量配置 `VISION_BASE_URL`、`VISION_MODEL` 和 `VISION_API_KEY`。其他 SDK 可使用 `VisionCallback`。跨进程接入见[本机 HTTP 接口](../USAGE.md#local-http-transport)。

## 使用 Skydive

```sh
python -m pip install -e ".[live]"
rua setup
rua doctor
rua skydive --use-codex-login --seed 23 --order red,blue --record
```

`rua setup` 下载并校验 Go 媒体程序。Skydive 是未公开接口文档的外部服务，仅限获得授权且符合服务条款时使用。显式指定登录选项后，客户端读取现有 Codex 登录文件。相机画面、任务、状态与回执会发送到远端并消耗额度。不要在提示词或仓库中存放密钥。程序不采集桌面。音轨默认静音。[语音接口](../USAGE.md#optional-duplex-voice) 需要从源码构建媒体程序。只有显式开启 --headset 才会采集麦克风，动作暂停期间仍会传音，停止本轮即可结束共享。在线失败不会回退到离线控制。

[软件许可](../LICENSE) · [第三方说明](../THIRD_PARTY_NOTICES.md)
