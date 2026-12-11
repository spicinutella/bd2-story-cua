# BD2 Story CUA (`bd2-story-cua`)

**《棕色尘埃2 (Brown Dust 2)》本地视觉大模型 + 云端联网专家 混合主线剧情 CUA（Computer-Use Agent）与跨 Agent 自动部署 Skill**

> **开源生态致谢**：本项目站在开源社区巨人的肩膀上构建——深度复用 **[MFABD2 (`sunyink/MFABD2`)](https://github.com/sunyink/MFABD2)** 的内置运行时与本地 PaddleOCR 模型，在 Apple Silicon Mac 上依托 **[PlayCover MAA / MaaTools 定制版 (`hguandl/PlayCover`)](https://github.com/hguandl/PlayCover)** 与 **[MaaFramework (`MaaXYZ/MaaFramework`)](https://github.com/MaaXYZ/MaaFramework)** 实现原生零模拟器操控。详见文末 [致谢与开源生态定位](#致谢与开源生态定位)。

---

## 为什么需要「大模型 CUA」来推 BD2 主线？（对比传统模板脚本）

像 [MFABD2](https://github.com/sunyink/MFABD2) 这样基于传统图像模板 + OCR 状态机的脚本，在**日常收菜、定点采集、重复扫荡**上速度极快、零幻觉、无可替代；但《棕色尘埃2》的**主线剧情与箱庭地图**充满了**一次性场景**：

- 每一章地图结构、NPC 站位、浮动交互气泡（`◆ 魔石?`、`◆ 调查`）都在动态变化；
- 中途会突然插入**只出现一次的新手/天赋技能教学弹窗**；
- 不少主线卡点会直接提示 **「无法自动进行的探索」**，游戏自带自动寻路彻底失效；
- 还有像 **「依次启动魔力装置（三猫雕像）」** 这类需要观察亮灯反馈、记住错误分支并前缀回溯的**顺序机关解谜**。

助手先用本地图标与 OCR 识别确定的操作，其他画面交给本地视觉模型，遇到难题可按需请教云端专家。

## 功能介绍

默认以 `--story-mode skip --battle-mode auto` 推进主线。MaaTools 直接读取游戏窗口并执行触控，常见按钮由本地模板或 OCR 定位，未识别的画面再交给视觉模型。

| 游戏里看到什么 | 助手怎么处理 |
| --- | --- |
| 剧情工具栏、台词或「跳过对话」弹窗 | 跳过模式先找快进图标，出现确认框后核对标题再点「确认」。可识别的底部对白没有快进时，点击台词翻页。`--story-mode read` 保留剧情，按页推进。 |
| 箱庭地图、主线任务栏和 NPC | 要寻路时，读取「主线」下方的任务文字并点击实际文字框。出现「自动移动中」就等待。到达目标且同时看到金标姓名和亮起的感叹号时，点交互键。 |
| 路旁宝箱 | 优先于快速探索处理当前地图可见的箱子。先点箱体走近，再核对箱体和亮起的手掌才开箱。现有模板覆盖矿井和室内两种外观，收集范围是当前路线。 |
| 困难或极难探索详情 | 地图出现「进行快速探索」时可打开详情。右下写「自动进行」就点该文字；写「战斗」时改读当前和推荐战力。自动战斗模式下，当前战力达到推荐值才点「战斗」，低于推荐或数字读不清就暂停。阅读或手动战斗模式会关闭快速探索入口。 |
| 自动战斗、胜利或战败 | 「自动战斗中」出现后等待结算。胜利标题与「离开」按钮都已识别时，点击「离开」文字中心。战败时保留画面让玩家调整队伍。`--battle-mode pause` 可在开战前接管。 |
| 奖励页或道具说明 | 看到 `REWARD` 和「点击画面即可返回」时点右下空白，避开中央奖励。若已打开钻石等道具说明，先关说明层，再退出奖励页。 |
| 顺序机关、错误提示或卡住的地图 | 解谜时保留最近 40 步和已确认的机关顺序，利用交互前后画面判断激活或重置。普通走位用快速推理，选择下一机关时可深度推理。可用 `--no-expert` 关闭云端求助。 |
| 临时接管、误点或想复盘 | 在助手终端按 **Ctrl+P** 暂停，手动操作后按 **Ctrl+P** 或 **Enter** 继续。每步写入 `runs/<本轮目录>/trace.jsonl`，点击保留准星截图，纯等待默认只记轨迹。 |

## 推荐推图阵容

这套**物理为主、魔法补伤**的五人队用于本项目的困难和极难主线实测。神圣悠丝缇亚负责一次打到多个敌人，马莫尼勒负责补伤害。启动助手前，在游戏内保存编队和技能顺序，助手开战时会沿用游戏里的配置。

![实机探索详情页的五个队员头像，从左到右为鲁、黎维塔、泰瑞丝、神圣悠丝缇亚和马莫尼勒](docs/assets/story-team.png)

| 从左到右 | 角色与服装 | 在这套队伍里的作用 |
| --- | --- | --- |
| 1 | 鲁 · 小红帽 | 给全队加能量护盾和暴击增益。如果第一轮没有清场，护盾可以吸收敌方反击的伤害。 |
| 2 | 黎维塔 · 暗黑圣女 | 回复技能点（SP），提高队友的攻击力和暴击率，为主力的范围技作准备。 |
| 3 | 泰瑞丝 · 海滨天使 | 给队伍增伤，条件是被攻击敌人的连携数在 5 或以下，适合配合神圣悠丝缇亚的第一击。 |
| 4 | 神圣悠丝缇亚 · 找回的命运 | 物理主力。同一招命中的目标越多，伤害越高，优先瞄准能覆盖多名敌人的位置。 |
| 5 | 马莫尼勒 · 玄夜 | 水属性魔法副输出。变身后打出八段按自身最大生命力计算的魔法伤害，适合收掉物理范围技后剩下的敌人。 |

设置自动战斗顺序时，建议先放辅助，再让神圣悠丝缇亚清场，最后由马莫尼勒补刀。两人打同一目标时，这个顺序能让物理主力吃到泰瑞丝的低连携增伤。首轮 SP 紧张时，优先留够神圣悠丝缇亚的技能费用。[服装技能图鉴](https://browndust2-db.souseha.com/cn/costumes) · [海滨天使的连携条件](https://browndust2-db.souseha.com/cn/characters/Teresse?costume=3) · [玄夜的技能说明](https://browndust2-db.souseha.com/en/characters/Mamonir)

## 性能与实测

在 96 张留有截图的实机跳过确认后续帧中，54 张是过渡灰幕。旧版本在这 54 帧上调用本地模型共耗时 77.36 秒。相同截图回放时，新版本全部识别为短等，其余 42 帧的本地识别结果保持一致。这项测量覆盖转场决策，游戏加载和整章通关时间需另计。

### 早期版本运行数据（16 轮共 923 步真实主线轨迹）

| 指标 | 实测结果 | 说明 |
| :--- | :--- | :--- |
| **本地 VLM 接管率** | **96.3%**（889 / 923 步） | 本机 oMLX 运行 4-bit 视觉大模型（如 `Qwen4-35B-A3B`），零 API 费用 |
| **云端专家升级率** | **3.3%**（30 / 923 步） | 仅在陌生教学界面、自动寻路失效或低置信度时按需请教 DeepSeek Flash |
| **安全护栏触发** | **0.4%**（4 / 923 步） | 抽卡/商店/高风险界面硬拦截、防原地连击死循环、防冷却超限 |
| **常规单步推理耗时** | **中位数 4.43s**（P90 5.54s） | 常规对话/跑图关闭长思维链，兼顾双图对比与快节奏推进 |
| **连续无人值守记录** | **单轮 442 步连续推图** | 跨对话、箱庭探索、多场战斗结算与防卡死自动脱困 |
| **纯本地顺序解谜** | **13 步零云端费用通关** | 动态开启深度思考 + 前缀回溯 + 绿圈 `⭕` 检测，自主解开「三猫雕像」机关 |

---

## 实测准星截图：大模型 CUA 的四大核心优势

> 调试图准星图例：**红色准星** = 本地视觉模型决策（零成本），**蓝色准星** = 云端 DeepSeek Flash 专家升级破局，**绿色标记** = 复用 MFABD2 本地 PaddleOCR 毫秒级快路径。

### 优势 1：零模板泛化——自由识别任意章节的 2.5D 箱庭互动、剧情跳过与战斗布阵

不需要为每一章地图手工裁切模板图，视觉模型直接理解屏幕语义并以归一化 `[0, 1000]` 坐标精准落点：

| 动态识别箱庭浮动主线交互（`◆ 魔石?`） | 精准命中右上角剧情 `SKIP` 按钮 | 自主识别战斗布阵并点击开打 / 开启 `AUTO` |
| :---: | :---: | :---: |
| ![箱庭主线浮动交互](docs/assets/01_quest_map_interact.jpg) | ![剧情 SKIP](docs/assets/02_dialogue_skip.jpg) | ![战斗布阵开打](docs/assets/03_battle_prep.jpg) |

---

### 实例 2：识别一次性主线教学弹窗

主线推进途中突然插入「炼金术天赋技能（临时同行）」一次性教学界面。本地模型识别到陌生界面且置信度偏低后，**自动升级给云端 DeepSeek Flash**：
- 云端专家一眼锁定带金色高亮框和手指提示的卡片，精准点击 `(810, 790)`（蓝色准星）；
- 当前版本只在解谜场景保留机关攻略。教学或战斗按钮重新按本帧定位，临时建议的坐标不会写入攻略库。

![云端专家解决一次性主线教学弹窗](docs/assets/04_cloud_expert_tutorial.jpg)

---

### 优势 3：游戏自带「自动寻路失效」时——视觉理解场景自主探索破局

当主线任务要求「解除魔力屏障」且游戏弹出 **「无法自动进行的探索。」** 时，传统依赖右上角寻路或固定坐标的脚本会直接卡死。本工具通过视觉感知直接定位场景中的发光蓝色魔力水晶球（蓝色准星 `(652, 490)`），指挥角色逐个击破机关：

![游戏自动寻路失效时自主识别发光水晶机关](docs/assets/05_cloud_expert_no_autopath.jpg)

---

### 优势 4：纯本地逻辑推理——动态思考链 + 前缀回溯自主破解顺序机关谜题

面对「依次启动魔力装置（白猫 / 紫猫 / 灰猫三雕像）」顺序机关：
1. **按需解谜推理**：走位、点击交互和普通翻页使用快速推理。选择机关顺序、收到激活或重置信号、低置信或停滞时启用深度推理。常规保留最近 8 步，解谜保留最近 40 步和跨步机关备忘。
2. **绿圈 `⭕` / 红叉 `❌` 瞬时视觉差分检测**：点击交互键 `(683, 785)` 后在 `0.35s / 0.75s` 抓拍前后帧色彩差分，防止闪现的激活成功绿圈被错过；
3. **密码锁式前缀回溯**：在 `puzzle_state` 中持久化记录「已知正确前缀」与「失败排除分支」，点错重置后自动重放已验证前缀，绝不原地死循环。

| 触发「顺序好像错了 + 红叉 ❌」后立即回溯重放白猫 | 识别白猫头顶绿圈 `⭕` 已激活，精准按下 `(683,785)` 激活下一只 |
| :---: | :---: |
| ![解谜点错重置并自动前缀回溯](docs/assets/06_puzzle_reset_backtrack.jpg) | ![识别绿圈已激活并点击交互键](docs/assets/07_puzzle_green_circle_interact.jpg) |

<details>
<summary>点击查看实测轨迹：纯本地 Qwen4-35B-A3B 仅用 13 步（0 次云端调用）解开三猫雕像完整思考记录</summary>

1. `Step 001–002`：走向白猫雕像 → 点 `(683,785)` 激活 → 检测到白猫头顶绿圈 `⭕` → 记录 `已知正确前缀=[白猫]`。
2. `Step 003–006`：走向紫猫雕像 → 点 `(683,785)` 尝试 `白猫 → 紫猫`。
3. `Step 007`：捕获紫猫红叉 `❌` 与「顺序好像错了」重置 → 更新 `失败排除=[白猫→紫猫]`，按前缀回溯规则立刻走回白猫准备重放第 1 只！
4. `Step 008–010`：重放激活白猫 `⭕` → 转向左下角灰猫 → 点 `(683,785)` 激活灰猫 → 检测到双绿圈 `⭕`，更新 `已知正确前缀=[白猫, 灰猫]`。
5. `Step 011–013`：走向最后一只紫猫 → 点 `(683,785)` 激活第 3 只 → 触发黑屏转场加载 → 魔力屏障解除，自动跳过过场剧情继续推进主线！

</details>

---

## 系统架构

```mermaid
flowchart TD
    A["PlayCover MAA (MaaTools 127.0.0.1:1717)<br/>截屏 + 归一化坐标触控"] --> B["StuckGuardrail<br/>64x36 灰度 MSE 停滞检测 / 同点连击检测"]
    B --> C["本地像素、模板与 OCR<br/>识别黑屏、剧情跳过、自动移动及战斗状态"]
    C -- "命中高频状态" --> G["执行动作 / 安全暂停"]
    C -- "其余画面" --> D["本地 oMLX Qwen4<br/>当前帧 960px；解谜或停滞时附上 480px 前帧<br/>紧凑 JSON 与按需解谜推理"]
    D -- "正常高置信度" --> F["安全硬拦截<br/>严禁抽卡/商店/消费点击"]
    D -- "低置信度 / 陌生教学 / 连续卡死" --> E["DeepSeek Flash 云端专家<br/>视觉判断与联网查攻略<br/>解谜时可记录机关线索"]
    E --> F
    F --> G
    G --> H["逐步记录 trace.jsonl，滚动保留 50 张截图<br/>快路径纯等待默认略过截图；暂停时保存求助包"]
```

---

## 打包为跨 Agent Skill：让你的 AI 助手按电脑配置一键部署

本仓库已按通用 Agent Skill 规范内置了 [`skills/bd2-story-cua/SKILL.md`](skills/bd2-story-cua/SKILL.md) 及零依赖环境探测脚本 [`skills/bd2-story-cua/scripts/detect_env.py`](skills/bd2-story-cua/scripts/detect_env.py)。

无论你使用的是 **Antigravity、Claude Code、OpenAI Codex、Cursor 还是 OpenClaw**，都可以直接把本仓库或 Skill 交给你的 AI 助手，它会先运行 `detect_env.py` 自动识别你电脑的芯片、内存/显存、本机已启动的模型服务与游戏环境，再量身定制部署方案：

### 使用方式

- **方式 A（克隆仓库后直接对话）**：克隆本仓库并用你的 AI 编程助手打开根目录（已配置 [`AGENTS.md`](AGENTS.md)），直接说：
  > 「请按照 `skills/bd2-story-cua/SKILL.md` 检测我的电脑配置，帮我部署并校准 BD2 Story CUA。」
- **方式 B（安装为全局 Skill）**：将 `skills/bd2-story-cua/` 目录复制到你的 Agent Skill 目录（如 `~/.gemini/config/skills/`、`~/.claude/skills/` 或 `~/.codex/skills/`）。

### AI 助手会自动完成的硬件分档适配

| 你的电脑配置 | AI 自动推荐的主视觉后端 | 游戏操控层 |
| :--- | :--- | :--- |
| **Apple Silicon Mac (≥ 32GB 内存)** | 本机 **oMLX** + 30B–35B MoE 4-bit VLM（如 Qwen4-35B-A3B），纯本地高速零费用 | 开箱即用 **PlayCover MAA** (`MaaTools`) |
| **Apple Silicon Mac (16–24GB 内存)** | 本机 **oMLX / Ollama** + 7B–9B VLM + 开启云端 DeepSeek Flash 专家兜底 | 开箱即用 **PlayCover MAA** (`MaaTools`) |
| **Windows / Linux + NVIDIA GPU** | 本机 **vLLM / Ollama / LM Studio**（OpenAI 兼容接口） | 按 [适配指南](skills/bd2-story-cua/references/adaptation-guide.md) 将 `controller.py` 切换为 MaaFramework `Win32Controller` 或 `AdbController` |
| **轻薄本 / 无独显** | 任意公网 OpenAI 兼容云端 VLM（OpenRouter / 百炼 Qwen-VL / 硅基流动 / DeepSeek 等，自动继承系统代理） | PlayCover / Win32 / ADB 皆可 |

---

## 手动快速开始（Apple Silicon Mac + PlayCover MAA）

运行中需要自己操作时，先切到助手终端按 **Ctrl+P**。看到「已暂停」后即可切回游戏接管。操作完成后，回到同一终端再按 **Ctrl+P** 或 **Enter**，助手会从当前画面继续。游戏内战斗和动画在此期间仍可推进。**Ctrl+C** 退出助手。

### 1. 前置准备

1. **安装 PlayCover MAA 定制版**：下载并安装 **[`hguandl/PlayCover`](https://github.com/hguandl/PlayCover)**，导入《棕色尘埃2》iOS 客户端（`com.neowizgames.game.browndust2ios`）。
2. **开启 `MaaTools`**：右键游戏 → **设置 → 绕过**，勾选 `启用 PlayChain`、`绕过越狱检测`、`插入内省库` 和 **`MaaTools`**，重启游戏确认窗口标题栏末尾出现 `[127.0.0.1:1717]`。
3. **游戏内设置**：
   - 语言设为 **简体中文**；
   - 开启 **点击地面 / 触摸移动**；
   - 运行期间保持游戏窗口可见。若准星截图含有 macOS 标题栏、左侧大片白边或缺少右上方的主线栏，先将游戏切到全屏，再干跑核对截图。此时即使 MaaTools 报告 1280×720，窗口偏移也会改变看到的内容和触控落点。
4. **（推荐）安装 MFABD2**：若本机已安装 **[`sunyink/MFABD2`](https://github.com/sunyink/MFABD2)**（默认 `~/Applications/MFABD2`），脚本会自动复用其内置 Python（自带 `maafw`）与本地 PaddleOCR 模型，免去单独配环境。

### 2. 配置 `.env`

```bash
git clone https://github.com/spicinutella/bd2-story-cua.git
cd bd2-story-cua
cp .env.example .env
# 按你的本地 VLM（oMLX/Ollama）或云端 API 修改 .env
```

### 3. 三步安全验证后再启动

```bash
# 解释器优先复用 MFABD2 内置 Python；若使用独立 venv，替换为 .venv/bin/python3
PY=~/Applications/MFABD2/python/bin/python3

# 1) 跑单元测试（验证坐标映射、消费拦截护栏、代理分流、绿圈检测）
$PY -m unittest discover -s tests -v

# 2) 三路连通性自检（主 VLM + 可选 DeepSeek + PlayCover 截屏）
$PY main.py --check

# 3) Dry-Run 准星校准（只截屏画准星，绝不发送真实点击）
$PY main.py --dry-run --max-steps 3
# 在 runs/<本轮目录>/ 中打开点击步骤的 JPEG，核对准星。三步全是等待时，换到有按钮的画面再干跑。

# 4) 正式运行（也可以直接双击 run_cua.command）
$PY main.py --max-steps 30
```

### 常用命令行参数

| 参数 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `--check` | `False` | 仅执行三路连通性自检后退出 |
| `--dry-run` | `False` | 校准模式：只输出带准星的截图和日志，不真实点击游戏 |
| `--story-mode {skip,read}` | `skip` | `skip` 尽量点右上角跳过剧情；`read` 缓慢推进对话不强跳 |
| `--battle-mode {auto,pause}` | `auto` | `auto` 普通小怪自动开打，战败自动暂停；`pause` 一进布阵立刻交由人工 |
| `--no-expert` | `False` | 禁用云端 DeepSeek 专家，纯本地零费用运行 |
| `--no-fast-path` | `False` | 禁用本地 PaddleOCR 快路径，每步全走视觉模型 |
| `--dual-frame {adaptive,always,off}` | `adaptive` | 常规只发当前帧，解谜或疑似停滞时附上前帧。可强制双图或单图 |
| `--always-dual-frame` | `False` | 等同 `--dual-frame always` |
| `--no-dual-frame` | `False` | 禁用上一帧+当前帧双图对比，仅发当前帧 |
| `--max-steps N` | `0` | 最大步数限制（`0` 为不限，随时 `Ctrl+C` 安全中止） |
| `--keep-screenshots N` | `50` | 滚动保留最近 N 张截图。快路径纯等待默认只写轨迹，`image` 为 `null` |

---

## 安全红线与防翻车设计

- **绝对防误消费护栏**：在 `vlm_client.py` 的 `parse_decision_json()` 中硬编码拦截 `shop_or_gacha` 场景——只要模型识别出抽卡、商店、钻石消耗或装备分解界面，**无论模型输出什么动作都强制覆写为 `pause_for_human`**。
- **自动停滞与死循环保护**：64×36 灰度帧 MSE 连续停滞或同半径连击 3 次自动触发专家破局，仍无效则暂停并保存 `runs/latest_help.png` + `runs/latest_help.json`，同时弹出 macOS 系统横幅通知与提示音。
- **代理自动分流**：本机回环地址（`127.0.0.1` / `localhost`）自动关闭系统代理避免 `Direct IP access is not allowed`，公网 API 自动保留系统代理。

---

## 项目结构

```text
bd2-story-cua/
├── main.py                      # 混合 CUA 主循环、解谜状态机与绿圈瞬时抓拍
├── config.py                    # 集中配置、.env 解析与统一 ActionDecision 数据结构
├── controller.py                # MaaFramework PlayCoverController 封装与 [0,1000] 归一化映射
├── vlm_client.py                # OpenAI 兼容主视觉客户端（双图对比、动态思考链、消费硬拦截）
├── deepseek_expert.py           # 云端 DeepSeek Flash 视觉专家与联网攻略搜索（含费用/冷却上限）
├── fast_path.py                 # 复用 MFABD2 本地 PaddleOCR 模型的毫秒级自动战斗/战败快路径
├── guardrails.py                # MSE 停滞护栏、绿圈⭕/红叉❌差分检测、准星标注图与求助包导出
├── run_cua.command              # macOS 一键双击启动脚本（自动探测 Python 环境）
├── tests/test_cua_core.py       # 核心逻辑离线单元测试套件
├── docs/assets/                 # 实测带准星效果展示截图
├── AGENTS.md                    # 仓库级 AI Agent 入口指引
└── skills/bd2-story-cua/        # 跨 Agent 标准 Skill 包
    ├── SKILL.md                 # AI 自动探测、适配、校验、运行全流程说明
    ├── scripts/detect_env.py    # 零第三方依赖硬件与本机服务探测脚本
    └── references/adaptation-guide.md  # PlayCover/Win32/ADB 与多 VLM 后端适配文档
```

---

## 致谢与开源生态定位

本项目的诞生离不开以下优秀的开源项目，向各位作者与社区贡献者致以诚挚感谢：

1. **[MFABD2 (`sunyink/MFABD2`)](https://github.com/sunyink/MFABD2)** & **[`MFABD2-Resource`](https://github.com/sunyink/MFABD2-Resource)**
   - 《棕色尘埃2》最成熟好用的 MaaFramework 开源日常自动化工具。
   - **本仓库与其为互补关系**：日常刷取与固定活动请直接使用 MFABD2；本仓库专注解决 MFABD2 难以覆盖的非固定主线探索、一次性教学与顺序解谜，并直接复用 MFABD2 的内嵌 Python 运行时和本地 PaddleOCR 模型，避免重复造轮子。
2. **[PlayCover MAA / MaaTools 定制版 (`hguandl/PlayCover`)](https://github.com/hguandl/PlayCover)** & 上游 **[PlayCover (`PlayCover/PlayCover`)](https://github.com/PlayCover/PlayCover)**
   - 感谢 `hguandl` 维护的集成 **MaaTools** 协议的 PlayCover 分支，让 Apple Silicon Mac 能够原生、低延迟、免模拟器运行并控制 iOS 端游戏。
3. **[MaaFramework (`MaaXYZ/MaaFramework`)](https://github.com/MaaXYZ/MaaFramework)**
   - 提供强大统一的跨平台控制器接口（`PlayCoverController` / `AdbController` / `Win32Controller`）与高性能 C++ OCR 推理能力。

## 免责声明与协议

- 本项目采用 **[MIT License](LICENSE)** 免费开源，仅供个人学习计算机视觉代理（VLM Computer-Use Agent）、多模态推理与自动化工程架构之用，**严禁用于任何商业牟利或付费售卖**。
- 使用自动化脚本存在一定账号风险，请合理使用并自行承担相关责任，尊重游戏官方服务条款。
