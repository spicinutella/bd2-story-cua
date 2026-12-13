# MAA Story v1.1.0 · macOS App 首次发布

我们发布了 **MAA Story 原生 macOS App**！现在可以在一个窗口里选剧情和战斗策略、检查模型、看每一步的落点，也可以按章节查找漏掉的宝箱。

[下载 App 与配套脚本](https://github.com/spicinutella/bd2-story-cua/releases/download/v1.1.0/MAA-Story-v1.1.0-macOS-arm64.zip) · [图文界面指南](https://github.com/spicinutella/bd2-story-cua/blob/v1.1.0/README.md#interface) · [单独下载部署 Skill](https://github.com/spicinutella/bd2-story-cua/releases/download/v1.1.0/bd2-story-cua-skill-v1.1.0.zip)

![MAA Story 主窗口与示例回放](https://raw.githubusercontent.com/spicinutella/bd2-story-cua/v1.1.0/docs/assets/maa-story.png)

## 这次可以做什么

- **主线推图**支持自动跳过或逐句阅读、自动战斗或暂停接管。宝箱拾取、快速探索、自动解谜可分别调整。
- **攻略寻宝**支持当前地图、指定章节和全部主线卡带。图鉴覆盖 20 章，按玩家档案保存进度。部分路线会受剧情限制。
- **模型与 API**可以选本地视觉模型或兼容 API，单独配置专家。App 手填密钥保存在 Mac 登录钥匙串。
- **历史回放**可以逐步查看标注图和动作理由。按 ⌃P 暂停或继续，按 ⌘. 停止。界面支持简体中文、繁體中文和 English。

## 第一次打开

1. 使用 Apple Silicon Mac 和 macOS 14 或更高版本。完整解压带 `macOS-arm64` 的 ZIP，保留项目文件夹并打开 `dist/MAAStory.app`。GitHub 自动生成的 Source code 包需自行编译。
2. 准备启用 MaaTools 的 PlayCover、Python 环境和可看图的模型。建议复用 MFABD2 的 Python 和 OCR 资源。下载包不含游戏、Python 运行时或模型权重。
3. 点「模型与 API」选好主模型，先点 **仅检查**。核对三步模拟的准星，再用默认的 15 步试跑。推图、盘点和寻宝会实际操作游戏。使用远程模型时，模拟也可能上传游戏截图并产生费用。

**想让 AI 帮忙安装？** 用能访问本地文件和终端的助手打开解压后的项目，把下面这段发给它。完整包已经包含 [部署 Skill](https://github.com/spicinutella/bd2-story-cua/tree/v1.1.0/skills/bd2-story-cua)。

> 请读取 skills/bd2-story-cua/SKILL.md，检测我的 Mac 并辅助配置 MAA Story。保留原配置，优先使用本机模型。完成测试、连接检查和三步模拟后核对准星，汇报结果。不要启动实际游戏操作，也不要在聊天中索取密钥。

App 使用本地临时签名，未经 Apple 公证，macOS 可能阻止打开。可按 [README](https://github.com/spicinutella/bd2-story-cua/blob/v1.1.0/README.md#install) 从源码构建。升级前请备份 `.env` 和整个 `runs/atlas/`，避免丢失玩家进度。
