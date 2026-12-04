# XR Workflow

面向当前 `lerobot` 仓库的本地网页工作流，默认用于 WSL + 局域网访问场景。

## 启动方式

推荐直接在 `lerobot/` 根目录使用语义化启动脚本：

```bash
cd <lerobot-root>
bash ./xr-workflow/scripts/install_xr_workflow_deps.sh
source ./xr-workflow/scripts/load_env.sh
bash ./xr-workflow/restart.sh
```

停止整套网页服务：

```bash
cd <lerobot-root>
bash ./xr-workflow/scripts/stop_xr_console.sh
```

这会后台同时启动：

- `xr-workflow/scripts/start_xr_console_api.sh`
- `xr-workflow/scripts/start_xr_console_web.sh`

推荐优先使用 `xr-workflow/restart.sh`，它会先停止旧占用，再拉起 API 和 Web，并做基础可用性检查。

默认访问：

- 网页控制台：`http://localhost:4173/`
- 后端接口：`http://localhost:8002/`
- 接口文档：`http://localhost:8002/docs`

日志与 PID 文件会写到：

- `xr-workflow/runtime/console/launcher-api.log`
- `xr-workflow/runtime/console/launcher-web.log`
- `xr-workflow/runtime/console/launcher-api.pid`
- `xr-workflow/runtime/console/launcher-web.pid`

## 部署依赖

请参考 [网页工作流简易操作手册.md](./网页工作流简易操作手册.md) 中的“系统依赖安装”与“创建虚拟环境”部分。所有的底层依赖安装与环境初始化已收敛为一行自动化指令。

## 环境变量说明

当前 `XR SO101` 产品默认会把运行数据隔离到产品目录：

- `XR_DEVICE_PROFILE_ID=xr_so101`
- `LEROBOT_DATA_ROOT=<lerobot-root>/data/xr_so101`
- `LEROBOT_OUTPUT_ROOT=<lerobot-root>/outputs/xr_so101`

这样录制数据、训练输出和后续产品扩展不会混在同一层目录里。

## 端口配置 (可选)

默认访问：

```text
网页前端：http://localhost:4173/
后端接口：http://localhost:8002/docs
```

如果需要覆盖默认端口，可以在启动时设置环境变量：

```bash
cd <lerobot-root>
XR_CONSOLE_API_PORT=8010 XR_CONSOLE_WEB_PORT=4174 bash ./xr-workflow/restart.sh
```

## 当前已覆盖

- 设备
- 遥操作
- 录制
- 训练
- 模型

## 当前关键行为

- 相机预览默认关闭，手动打开时走 `ffmpeg MJPEG` 连续流
- 录制任务启动后，会自动切换为录制共享流
- “开始当前”只负责从共享流保存数据，不再重复接管相机设备
- 录制过程中可用“保存当前”结束当前集，或用“废弃当前”直接丢弃当前集
- 录制结束后，共享流会自动关闭，页面恢复为手动预览模式
- 执行阶段继续沿用原有相机链路，不和录制预览逻辑混用
- 录制模式支持 `wrist / external / dual`

## 当前约束

- 当前是第一版控制台，底层仍复用 `xr-workflow/scripts` 与 LeRobot 现有能力
- 设备检测页当前提供“查看设备 + 手动写入运行时缓存”
- 物理角色确认现在统一建议在网页首页完成主从机检测
- 正式采集前仍建议先做遥操作验证和 1 到 2 集小样本验收
- 如果发现动作异常，优先排查校准一致性，再判断是否需要重录旧数据
- 训练默认固定：
  - `wandb=false`
  - `push_to_hub=false`
  - `policy.device=cuda`

## 文档定位

- 本文件用于说明当前工作流的启动方式、页面范围和关键行为
- 具体的全流程操作（环境部署、数据采集、模型训练、模型推送），请查阅 [网页工作流简易操作手册.md](./网页工作流简易操作手册.md)


