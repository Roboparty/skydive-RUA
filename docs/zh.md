# skydive-RUA 中文说明

RUA 让视觉策略在仿真器持续运行时选择下一步动作。控制器执行动作时，相机继续提交新画面。每次只领取一个动作，执行器返回回执后，策略等待新观测再继续。任务是否完成由独立的物理判定器检查。

[演示视频](pads.mp4) · [英文首页](../README.md) · [接口和运行说明](../USAGE.md)

## 本地运行

在项目根目录使用 Python 3.10 或更高版本。MuJoCo 离屏渲染需要可用的 OpenGL 环境。建议使用虚拟环境。

```sh
python -m pip install -e ".[demo]"
python -m examples.pads --name first --seed 23 --order red,blue --record
python -m examples.pads --seed 77 --order red,blue --retarget yellow,green
python -m examples.report runs
```

第一局按红、蓝的顺序按键并抬起。第二局在第一次移动期间改成黄、绿。默认控制器通过颜色阈值寻找按钮，只适用于这个示例。它不需要账号，也不会向外部模型发送图片。

查看 `runs/first/result.json`。其中 `passed` 表示按键顺序与最终姿态通过物理检查，`finished_by_model` 表示收到后端的结束指令并完成确认。完整通过需要两项都为真。重复运行时更换名称，或省略 `--name` 自动生成。

每局会记录任务、动作、计时和结果。加 `--record` 才保存相机图与决策画面。装有支持 libx264 的 FFmpeg 时，运行 `python -m examples.replay first` 可导出回放。在当局目录新建空文件 `STOP` 可以请求停止。

## 接入视觉模型

显式选择 `--provider vision` 才会调用配置的图像对话服务。环境变量为 `VISION_BASE_URL`、`VISION_MODEL` 和按需设置的 `VISION_API_KEY`。面板画面、任务、状态和回执会发送到所选服务。连续视频后端可按 [Backend 接口](../rua/providers.py) 实现。

早期 RP1 仿真实验使用 Skydive 和专用全身控制器。公开版提供通用策略、视觉接口和可独立运行的 MuJoCo 按键任务。原在线服务适配器、RP1 专用控制程序、内部评测和资产未随仓库发布。以上示例仅验证仿真流程。

## 许可

采用 [GNU GPL 第 3 版](../LICENSE)，标识为 `GPL-3.0-only`。外部依赖见[第三方说明](../THIRD_PARTY_NOTICES.md)。
