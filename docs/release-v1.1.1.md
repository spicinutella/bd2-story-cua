# MAA Story v1.1.1 · 快速探索与通关换章

本次更新让快速探索能处理更多主线弹窗。通关后，MAA Story 会尝试跳过无奖励的重玩，按章号寻找下一张可挑战困难或极难的剧情卡。

[下载 macOS App 与配套脚本](https://github.com/spicinutella/bd2-story-cua/releases/download/v1.1.1/MAA-Story-v1.1.1-macOS-arm64.zip) · [图文指南](https://github.com/spicinutella/bd2-story-cua/blob/v1.1.1/README.md#interface) · [部署 Skill](https://github.com/spicinutella/bd2-story-cua/releases/download/v1.1.1/bd2-story-cua-skill-v1.1.1.zip)

## 快速探索有什么变化

- **领取探索前核对战力。** 识别困难或极难主线弹窗后，比较当前与推荐战力。战力不足或数字读不清时，暂停交给玩家决定。
- **按当前画面定位按钮。** 用弹窗标题、正文和按钮文字复核「领取探索」与「立刻前往」。发现消费提示或按钮不明确时先等待。战败优先交给玩家处理。
- **通关后继续找下一章。** 等指南盖章结束再点「前往游戏卡珍藏集」。弹窗明确说明重玩不发奖励时，取消再次挑战。由助手打开剧情卡栏后，按章号和可挑战难度标签选择后续章节，遇到缺失的中间章号会等待核实。
- **减少加载时的重复点击。** 「自动进行」出现转圈时先等。对已核实的探索按钮，至少间隔 4 秒才允许重试一次，同一操作持续 15 秒仍未推进就暂停。进入战斗的灰黑加载页也会先核对加载标志。

## 如何启用

进入「任务设置 → 主线推图」，选择「自动跳过」和「自动战斗」，开启「快速探索」及「辅助功能 → OCR 快速识别」。需要 MFABD2 的 OCR 和模板资源。使用逐句阅读、手动战斗或关闭快速探索时，不会自动执行上述换章流程。

## 从 v1.1.0 升级

1. 停止当前任务并退出旧版 App，备份项目中的 `.env`、`runs/atlas/` 和已有的 `knowledge/learned_puzzles.json`。
2. 完整解压新版 ZIP，迁移自己的配置和图鉴。**请同时更新 Python 脚本**，主要改动在这里。通过 Git 更新的用户可以按 [README](https://github.com/spicinutella/bd2-story-cua/blob/v1.1.1/README.md#install) 重新构建。
3. 打开新版 `dist/MAAStory.app`，在设置中确认项目目录、Python 和模型，先点「仅检查」核对准星，再开始任务。

适用于 Apple Silicon Mac 和 macOS 14 及以上版本。App 采用本地临时签名，未经 Apple 公证。完整包已包含 Skill，游戏、PlayCover、Python 环境和视觉模型需另备。远程模型可能接收截图并产生费用。
