# skydive-RUA 0.3

RUA 把仿真器相机画面持续发给视觉策略。Go 编写的 ruad 负责 WebRTC、视频传输和数据通道。Python 负责会话、动作检查、取消和执行回执。在线模式调用外部 Skydive 模型，无需 Freefall 客户端。离线模式使用本地颜色检测。

[在线实测回放](skydive.mp4) · [中途改指令](steer.mp4) · [架构与失败记录](transport.md) · [接口文档](../USAGE.md)

## 安装

在虚拟环境中进入仓库根目录。需要 Python 3.10 及以上版本和可用的 OpenGL 环境。

```sh
python -m pip install -e ".[live]"
rua setup
rua doctor
```

安装命令按平台下载和校验本仓库发布的 ruad。Windows x64 已实测。Linux x64 已交叉编译，未实测。也可以在 service 目录自行编译，设置 RUA_DAEMON 指向可信程序的绝对路径。

## 选择后端

```sh
rua local --seed 23 --order red,blue
rua skydive --use-codex-login --seed 23 --order red,blue --record
rua skydive --use-codex-login --seed 77 --order red,blue --retarget yellow,green
rua vision --seed 23 --order red,blue
```

- local 可以离线跑通任务。skydive 使用实时会话。vision 需要自行配置 VISION_BASE_URL、VISION_MODEL 以及按需提供的 VISION_API_KEY。在线失败时不会切换到颜色检测。
- Skydive 接口未公开文档，可能变更。仅在账号获准访问且符合服务条款时使用。显式指定 `--use-codex-login` 后，Python 从本机 Codex 登录文件读取现有会话，只向固定的 ChatGPT HTTPS 地址提交信令，不刷新或改写登录文件。会消耗账号额度。不要把密钥写进指令。
- 在线模式会发送合成相机面板、任务、状态和回执。服务不采集桌面和麦克风。每局在 runs 目录记录指令、动作、时间和结果。加 `--record` 才额外保存相机和决策画面。创建当局目录下的 STOP 文件可请求终止。
- `rua serve` 提供本机 HTTP 接口。设置随机的 RUA_TOKEN 并用 `--persistent` 可以连续运行多局。具体请求格式见[服务文档](../USAGE.md#local-http-transport)。

早期 RP1 控制器、私有资产与裁判不在公开仓库。上述回放均为仿真。采用 [GPL-3.0-only](../LICENSE)，第三方许可见[说明](../THIRD_PARTY_NOTICES.md)。
