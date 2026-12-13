# MAA Story 命令行指南

[回到 App 安装和界面指南](../README.md) · [部署 Skill](../skills/bd2-story-cua/SKILL.md)

从项目根目录执行。先确认游戏窗口可见，没有其他脚本、MFABD2 任务或 App 任务在操作它。命令行直接读取项目配置和环境变量。通过 App 保存到钥匙串的模型设置不会自动提供给终端。

## 准备解释器

```bash
python3 skills/bd2-story-cua/scripts/detect_env.py
```

检测结果显示 MFABD2 内置解释器可用时，按实际安装路径设置变量。例如安装在用户的 Applications 目录时执行下行。

```bash
PY="$HOME/Applications/MFABD2/python/bin/python3"
```

只跑主线又没有 MFABD2 时，可以创建独立环境。寻宝还需要 MFABD2 的本地 OCR 和模板资源。

```bash
python3 -m venv .venv
PY="$PWD/.venv/bin/python3"
"$PY" -m pip install -r requirements.txt maafw
```

已有配置请保留。新项目可用 `cp -n .env.example .env` 创建配置。参照[模板](../.env.example)填写实际的 `OMLX_BASE_URL`、`OMLX_MODEL` 和 `PLAYCOVER_ADDRESS`。服务不支持思考参数时设 `OMLX_SEND_THINKING_KWARG=false`。使用本地模型且不需要专家时将示例密钥留空，带上 `--no-expert`。该参数不会阻止远程主模型收到截图。

## 只检查，不点击

按顺序执行。任一步失败都先排查再继续。使用专家时，两条命令要一致移除 `--no-expert`。若切到寻宝，请给两条命令都加上计划使用的范围、动作和档案参数。

```bash
"$PY" -m unittest discover -s tests -v
"$PY" main.py --check --no-expert
"$PY" main.py --dry-run --max-steps 3 --no-expert
```

核对模型、截屏尺寸和新生成的 `runs/<时间戳>/trace.jsonl`。打开三步中带动作的 `step_*.jpg`，确认准星落在预期目标上。三步都要是模拟状态，至少有一个可核对的动作。若三步全在等待或重复动作触发暂停，请换到主线交互画面重试。仅凭退出码无法判断校准是否成功。

## 实际操作游戏

以下命令每次只选一条，在对应配置校准通过后执行。按 Ctrl+P 暂停或继续，按 Ctrl+C 停止。命令行不指定步数时默认不限。

```bash
# 逐句推进剧情，战斗前接管
"$PY" main.py --story-mode read --battle-mode pause --no-expert --max-steps 15

# 盘点第 3 章。会实际切换游戏界面
"$PY" main.py --collect-map chapter --chapter 3 --survey-only --atlas-profile default --no-expert --max-steps 15

# 在当前地图寻找缺失的宝箱
"$PY" main.py --collect-map current --hunt-chests --atlas-profile default --no-expert --max-steps 15
```

`--collect-map all` 覆盖已解锁主线卡带。`--survey-only` 只支持 `all` 或 `chapter`。若同意寻宝专家看图，在寻宝命令中用 `--hunt-expert` 替换 `--no-expert`，重新检查后再运行。盘点和寻宝都不联网搜索。

单独执行 `"$PY" main.py --init-atlas --atlas-profile default` 只初始化或读取本地图鉴，不连接游戏。档案 ID 最多 48 位，以小写字母或数字开头，也允许下划线和连字符。不要在不同账号之间混用同一个档案。

## 常用命令行参数

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--check` | `False` | 仅执行三路连通性自检后退出 |
| `--dry-run` | `False` | 校准模式：只输出带准星的截图和日志，不真实点击游戏 |
| `--story-mode {skip,read}` | `skip` | `skip` 尽量点右上角跳过剧情；`read` 缓慢推进对话不强跳 |
| `--battle-mode {auto,pause}` | `auto` | `auto` 普通小怪自动开打，战败自动暂停；`pause` 一进布阵立刻交由人工 |
| `--no-expert` | `False` | 禁用专家模型和搜索。主视觉模型仍使用配置的服务 |
| `--hunt-chests` | `False` | 搭配 `--collect-map current`（当前地图）、`--collect-map chapter --chapter N`（第 1–20 章）或 `--collect-map all`（全部已解锁主线卡带）。例如 `"$PY" main.py --hunt-chests --collect-map chapter --chapter 8 --no-expert --max-steps 30` |
| `--no-field-chests` | `False` | 跳过地图宝箱，保留主线与机关交互 |
| `--no-quick-explore` | `False` | 关闭快速探索入口和「自动进行」，普通战斗仍遵循战斗模式 |
| `--no-auto-puzzle` | `False` | 识别到解谜场景时暂停，交给玩家 |
| `--puzzle-thinking` / `--no-puzzle-thinking` | 沿用环境配置 | 开启或关闭解谜时的深度思考 |
| `--no-knowledge-base` | `False` | 停用本地攻略库 |
| `--no-guide-learning` | `False` | 关闭新攻略写入，仍可查表。模拟运行始终不写入 |
| `--no-web-search` | `False` | 关闭联网搜索，仍可单独使用专家模型看图 |
| `--save-wait-screenshots` | `False` | 快速识别的等待步骤也保留截图 |
| `--no-fast-path` | `False` | 禁用本地 PaddleOCR 快路径，每步全走视觉模型 |
| `--dual-frame {adaptive,always,off}` | `adaptive` | 常规只发当前帧，解谜或疑似停滞时附上前帧。可强制双图或单图 |
| `--always-dual-frame` | `False` | 等同 `--dual-frame always` |
| `--no-dual-frame` | `False` | 禁用上一帧+当前帧双图对比，仅发当前帧 |
| `--max-steps N` | `0` | 最大步数限制（`0` 为不限，随时 `Ctrl+C` 安全中止） |
| `--keep-screenshots N` | `50` | 滚动保留最近 N 张截图。快路径纯等待默认只写轨迹，`image` 为 `null` |
